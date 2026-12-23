#!/usr/bin/env python3
"""Integration tests for gdrive_sync.py.

They use a local rclone remote instead of Google Drive, so they never touch
real Drive data. Run with:

    python3 tests/test_engine.py
"""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
ENGINE = ROOT / "gdrive_sync.py"


def rclone_binary():
    return shutil.which("rclone")


@unittest.skipUnless(rclone_binary(), "rclone is not installed")
class EngineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gds-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.local = self.tmp / "local"
        self.remote_root = self.tmp / "remote-root"
        self.remote = self.remote_root / "drive"
        self.local.mkdir(parents=True)
        self.remote.mkdir(parents=True)
        (self.remote_root / "drive2").mkdir(parents=True)
        self.rclone_conf = self.tmp / "rclone.conf"
        self.rclone_conf.write_text(
            "[test]\ntype = local\n[testroot]\ntype = alias\nremote = %s\n" % self.remote_root,
            encoding="utf-8",
        )
        self.env = dict(os.environ)
        self.env.update({
            "MAQ_GDS_CONFIG": str(self.tmp / "config" / "config.json"),
            "MAQ_GDS_STATE_DIR": str(self.tmp / "state"),
            "RCLONE_CONFIG": str(self.rclone_conf),
        })
        self.remote_path = "test:" + str(self.remote)

    # -- helpers -----------------------------------------------------------

    def engine_module(self):
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        import gdrive_sync
        return gdrive_sync

    def run_engine(self, *args, timeout=180):
        result = subprocess.run(
            [sys.executable, str(ENGINE), *args],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=timeout,
        )
        payload = {}
        text = (result.stdout or "").strip()
        if text:
            try:
                payload = json.loads(text.splitlines()[-1])
            except json.JSONDecodeError:
                self.fail("engine printed invalid JSON: %r" % text)
        return result.returncode, payload

    def configure(self, local=None, remote=None, interval=300, mode="newer"):
        code, payload = self.run_engine(
            "config", "set",
            "--local", str(local or self.local),
            "--remote", str(remote or self.remote_path),
            "--interval", str(interval),
            "--mode", mode,
        )
        self.assertEqual(code, 0, payload)
        return payload

    def resync(self, *extra):
        return self.run_engine("resync", *extra)

    def sync(self, *extra):
        return self.run_engine("sync", *extra)

    def write(self, base, name, text):
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def names(self, base):
        return sorted(
            str(path.relative_to(base))
            for path in base.rglob("*")
            if path.is_file()
        )

    # -- tests -------------------------------------------------------------

    def test_status_is_unconfigured_until_saved(self):
        code, payload = self.run_engine("status")
        self.assertEqual(code, 0, payload)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["configured"])
        self.assertEqual(payload["entries"], [])

        self.configure()
        code, payload = self.run_engine("status")
        self.assertEqual(code, 0, payload)
        self.assertTrue(payload["configured"])
        self.assertEqual(len(payload["entries"]), 1)
        self.assertEqual(payload["entries"][0]["id"], "entry-0")
        self.assertFalse(payload["entries"][0]["enabled"])
        self.assertFalse(payload["entries"][0]["initialized"])

    def test_first_sync_needs_resync_then_merges(self):
        self.write(self.local, "local.txt", "from local")
        self.write(self.remote, "remote.txt", "from remote")
        self.configure()

        code, payload = self.sync()
        self.assertEqual(code, 3, payload)
        self.assertTrue(payload.get("needsResync"), payload)

        code, payload = self.resync()
        self.assertEqual(code, 0, payload)
        self.assertTrue(payload.get("ok"), payload)
        self.assertEqual(self.names(self.local), ["local.txt", "remote.txt"])
        self.assertEqual(self.names(self.remote), ["local.txt", "remote.txt"])

        code, status = self.run_engine("status")
        self.assertEqual(code, 0, status)
        self.assertTrue(status["initialized"])
        self.assertEqual(status["state"]["phase"], "idle")

    def test_changes_propagate_both_ways(self):
        self.write(self.local, "seed.txt", "seed")
        self.configure()
        self.assertEqual(self.resync()[0], 0)

        self.write(self.local, "nested/new.txt", "new local")
        self.write(self.remote, "other.txt", "new remote")
        code, payload = self.sync()
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.names(self.local), ["nested/new.txt", "other.txt", "seed.txt"])
        self.assertEqual(self.names(self.remote), ["nested/new.txt", "other.txt", "seed.txt"])

        self.write(self.local, "other.txt", "edited local")
        code, payload = self.sync()
        self.assertEqual(code, 0, payload)
        self.assertEqual((self.remote / "other.txt").read_text(encoding="utf-8"), "edited local")

    def test_local_delete_propagates(self):
        self.write(self.local, "keep.txt", "keep")
        self.write(self.local, "drop.txt", "drop")
        self.configure()
        self.assertEqual(self.resync()[0], 0)
        self.assertIn("drop.txt", self.names(self.remote))

        (self.local / "drop.txt").unlink()
        code, payload = self.sync()
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.names(self.local), ["keep.txt"])
        self.assertEqual(self.names(self.remote), ["keep.txt"])

    def test_delete_guard_blocks_then_force_allows(self):
        for index in range(10):
            self.write(self.local, "file-%02d.txt" % index, "data %d" % index)
        self.configure()
        self.assertEqual(self.resync()[0], 0)

        code, _ = self.run_engine("config", "set", "--max-delete-percent", "10")
        self.assertEqual(code, 0)
        (self.local / "file-00.txt").unlink()
        (self.local / "file-01.txt").unlink()

        code, payload = self.sync()
        self.assertNotEqual(code, 0, payload)
        self.assertFalse(payload.get("ok"), payload)
        self.assertRegex(payload.get("error", ""), r"(?i)too many deletes|max-delete")
        self.assertIn("file-00.txt", self.names(self.remote))

        code, payload = self.sync("--force")
        self.assertEqual(code, 0, payload)
        self.assertNotIn("file-00.txt", self.names(self.remote))
        self.assertNotIn("file-01.txt", self.names(self.remote))

    def test_validation_rejects_dangerous_paths(self):
        for local in ("~", "/", str(Path.home())):
            code, payload = self.run_engine("config", "set", "--local", local)
            self.assertEqual(code, 2, (local, payload))
            self.assertFalse(payload.get("ok"), (local, payload))

        code, payload = self.run_engine("config", "set", "--remote", "Backup")
        self.assertEqual(code, 2, payload)
        self.assertFalse(payload.get("ok"), payload)

        code, payload = self.run_engine("config", "set", "--remote", "gdrive:../escape")
        self.assertEqual(code, 2, payload)

    def test_resync_enable_starts_automatic_sync(self):
        self.write(self.local, "seed.txt", "seed")
        self.configure()
        code, payload = self.resync("--enable")
        self.assertEqual(code, 0, payload)

        code, status = self.run_engine("status")
        self.assertEqual(code, 0, status)
        self.assertTrue(status["entries"][0]["enabled"])
        self.assertTrue(status["entries"][0]["initialized"])
        self.assertGreater(status["entries"][0]["nextRunAt"], 0)

    def test_stop_reports_idle(self):
        code, payload = self.run_engine("stop")
        self.assertEqual(code, 0, payload)
        self.assertTrue(payload.get("ok"), payload)
        self.assertFalse(payload.get("stopped"), payload)

    def test_multiple_entries(self):
        self.write(self.local, "one.txt", "one")
        self.write(self.local.parent / "local2", "two", "two")
        self.configure(local=self.local, remote=self.remote_path)
        code, payload = self.resync()
        self.assertEqual(code, 0, payload)

        code, added = self.run_engine("entries", "add", "--local", str(self.local.parent / "local2"), "--remote", "test:" + str(self.remote_root / "drive2"))
        self.assertEqual(code, 0, added)
        self.assertEqual(len(added["entries"]), 2)

        code, payload = self.resync("--entry", "entry-1")
        self.assertEqual(code, 0, payload)

        code, payload = self.sync("--entry", "entry-1")
        self.assertEqual(code, 0, payload)
        self.assertEqual(self.names(self.local.parent / "local2"), ["two"])

        code, status = self.run_engine("status")
        self.assertEqual(code, 0, status)
        self.assertEqual(len(status["entries"]), 2)
        self.assertEqual(status["entries"][0]["id"], "entry-0")
        self.assertEqual(status["entries"][1]["id"], "entry-1")

    def test_first_added_folder_is_entry_zero(self):
        code, payload = self.run_engine("entries", "add",
                                       "--local", str(self.local),
                                       "--remote", self.remote_path)
        self.assertEqual(code, 0, payload)
        self.assertEqual(len(payload["entries"]), 1)
        self.assertEqual(payload["entries"][0]["id"], "entry-0")

        code, status = self.run_engine("status")
        self.assertEqual(code, 0, status)
        self.assertTrue(status["configured"])

    def test_status_reports_google_account(self):
        self.rclone_conf.write_text(
            self.rclone_conf.read_text(encoding="utf-8")
            + '[gdrive]\ntype = drive\ntoken = {"access_token": "fake"}\n',
            encoding="utf-8",
        )
        state_dir = self.tmp / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        link_file = state_dir / "login-url.txt"
        link_file.write_text("http://127.0.0.1:53682/auth?state=old\n", encoding="utf-8")

        code, status = self.run_engine("status")
        self.assertEqual(code, 0, status)
        self.assertTrue(status["accountConnected"])
        self.assertIn("gdrive", status["accountRemotes"])
        self.assertEqual(status["loginUrl"], "")
        self.assertFalse(link_file.exists())

    def test_sync_drops_stale_expected_folders(self):
        self.configure()
        code, payload = self.run_engine(
            "sync",
            "--expect-local", str(self.tmp / "other"),
            "--expect-remote", "test:whatever",
        )
        self.assertEqual(code, 2, payload)
        self.assertIn("folder config changed", payload["error"])

        code, payload = self.run_engine(
            "sync",
            "--expect-local", str(self.local),
            "--expect-remote", self.remote_path,
        )
        self.assertEqual(code, 3, payload)
        self.assertTrue(payload["needsResync"])

    def test_auto_sync_skips_disabled_entry(self):
        self.configure()
        code, _ = self.run_engine("config", "set", "--entry", "entry-0", "--enabled", "false")
        self.assertEqual(code, 0)
        code, payload = self.run_engine("sync", "--auto")
        self.assertEqual(code, 0, payload)
        self.assertTrue(payload["skipped"])
        code, payload = self.run_engine("sync")
        self.assertEqual(code, 3, payload)
        self.assertTrue(payload["needsResync"])

    def test_bisync_session_name_matches_rclone_encoding(self):
        engine = self.engine_module()
        session = engine._bisync_session_name(
            "/mnt/Datos/Documentos/00_drive_maq.miguel.quinteros",
            "gdrive:mary-jane/00_drive_maq.miguel.quinteros",
        )
        self.assertEqual(
            session,
            "mnt_Datos_Documentos_00_drive_maq.miguel.quinteros..gdrive_mary-jane_00_drive_maq.miguel.quinteros",
        )
        self.assertEqual(
            engine._bisync_session_name("/tmp/Mi carpeta", "gdrive:"),
            "tmp_Mi_carpeta..gdrive_",
        )

    def test_clear_stale_locks_only_removes_dead_owner_lock(self):
        engine = self.engine_module()
        bisync = self.tmp / "state" / "bisync"
        bisync.mkdir(parents=True)
        session = engine._bisync_session_name("/tmp/local dir", "gdrive:remote dir")
        lock_path = bisync / (session + ".lck")
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        other_dead = subprocess.Popen([sys.executable, "-c", "pass"])
        other_dead.wait()
        lock_path.write_text(json.dumps({"PID": str(dead.pid)}), encoding="utf-8")
        other_lock = bisync / "other_session.lck"
        other_lock.write_text(json.dumps({"PID": "1"}), encoding="utf-8")
        with mock.patch.dict(os.environ, {"MAQ_GDS_STATE_DIR": str(self.tmp / "state")}):
            # A dead PID that is not this attempt's child must be kept.
            engine._clear_stale_bisync_locks("/tmp/local dir", "gdrive:remote dir", other_dead.pid)
            self.assertTrue(lock_path.exists())
            engine._clear_stale_bisync_locks("/tmp/local dir", "gdrive:remote dir", dead.pid)
        self.assertFalse(lock_path.exists())
        self.assertTrue(other_lock.exists())

    def test_save_resolved_remote_requires_matching_destination(self):
        engine = self.engine_module()
        self.configure()
        with mock.patch.dict(os.environ, self.env):
            local = str(self.local)
            remote = self.remote_path
            # Stale expectation: the write must be dropped and config untouched.
            self.assertFalse(engine.save_resolved_remote("entry-0", "test:/new", "id1", local, "test:/stale"))
            entry = engine._find_entry(engine.load_config(), "entry-0")
            self.assertEqual(entry["remote"], remote)
            # Matching expectation: the resolved destination is persisted.
            self.assertTrue(engine.save_resolved_remote("entry-0", "test:/new", "id1", local, remote))
            entry = engine._find_entry(engine.load_config(), "entry-0")
            self.assertEqual(entry["remote"], "test:/new")
            self.assertEqual(entry["remoteId"], "id1")
            # Entry removed while the lookup ran: the write must be dropped.
            code, _ = self.run_engine("entries", "remove", "--id", "entry-0")
            self.assertEqual(code, 0)
            self.assertFalse(engine.save_resolved_remote("entry-0", "test:/other", "id2", local, "test:/new"))

    def test_only_owned_login_process_is_cancelled(self):
        engine = self.engine_module()
        state_dir = self.tmp / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])

        def cleanup():
            if unrelated.poll() is None:
                unrelated.kill()
            unrelated.wait()
        self.addCleanup(cleanup)

        (state_dir / "login-pid.json").write_text(
            json.dumps({"pid": unrelated.pid, "start": engine._proc_start_time(unrelated.pid)}),
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"MAQ_GDS_STATE_DIR": str(state_dir)}):
            self.assertFalse(engine.stop_owned_login_pid())
        self.assertIsNone(unrelated.poll())
        self.assertFalse((state_dir / "login-pid.json").exists())

    def test_login_link_write_is_private_and_does_not_follow_symlink(self):
        engine = self.engine_module()
        state_dir = self.tmp / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        outside = self.tmp / "outside.txt"
        link = state_dir / "login-url.txt"
        link.symlink_to(outside)

        with mock.patch.dict(os.environ, {"MAQ_GDS_STATE_DIR": str(state_dir)}):
            engine.write_login_url("http://127.0.0.1:53682/auth?state=probe")
        self.assertFalse(outside.exists())
        self.assertFalse(link.is_symlink())
        self.assertEqual(link.read_text(encoding="utf-8").strip(), "http://127.0.0.1:53682/auth?state=probe")
        self.assertEqual(stat.S_IMODE(link.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(state_dir.stat().st_mode), 0o700)

    def test_login_answers_rclone_prompts_and_exposes_link(self):
        bindir = self.tmp / "bin"
        bindir.mkdir()
        script = bindir / "rclone"
        script.write_text(
            "#!/bin/sh\n"
            "if [ \"$1\" = config ] && [ \"$2\" = dump ]; then echo '{}'; exit 0; fi\n"
            "if [ \"$1\" = config ] && [ \"$2\" = create ]; then\n"
            "  read first\n"
            "  read second\n"
            "  [ \"$first\" = y ] && [ \"$second\" = y ] || exit 1\n"
            "  echo 'If your browser does not open automatically go to the following link: http://127.0.0.1:53682/auth?state=test'\n"
            "  exit 1\n"
            "fi\n"
            "exit 0\n",
            encoding="utf-8",
        )
        script.chmod(0o755)
        env = dict(self.env)
        env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
        result = subprocess.run(
            [sys.executable, str(ENGINE), "login"],
            capture_output=True, text=True, env=env, timeout=30,
        )
        self.assertEqual(result.returncode, 5, result.stdout + result.stderr)
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["url"], "http://127.0.0.1:53682/auth?state=test")

        code, status = self.run_engine("status")
        self.assertEqual(code, 0, status)
        self.assertEqual(status["loginUrl"], "http://127.0.0.1:53682/auth?state=test")

    def test_status_exposes_login_link_and_disconnect_clears_it(self):
        state_dir = self.tmp / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        link = "http://127.0.0.1:53682/auth?state=abc"
        (state_dir / "login-url.txt").write_text(link + "\n", encoding="utf-8")

        code, status = self.run_engine("status")
        self.assertEqual(code, 0, status)
        self.assertEqual(status["loginUrl"], link)

        code, payload = self.run_engine("disconnect")
        self.assertEqual(code, 0, payload)
        self.assertFalse((state_dir / "login-url.txt").exists())

    def test_disconnect_clears_app_but_keeps_files(self):
        self.write(self.local, "keep.txt", "keep")
        self.configure()
        self.assertEqual(self.resync()[0], 0)
        self.rclone_conf.write_text(
            self.rclone_conf.read_text(encoding="utf-8")
            + "[gdrive]\ntype = drive\nscope = drive\n",
            encoding="utf-8",
        )

        code, status = self.run_engine("status")
        self.assertEqual(code, 0, status)
        self.assertTrue(status["configured"])
        self.assertTrue(status["entries"][0]["initialized"])

        code, payload = self.run_engine("disconnect")
        self.assertEqual(code, 0, payload)
        self.assertTrue(payload["ok"])
        self.assertIn("gdrive", payload["deletedRemotes"])
        conf = self.rclone_conf.read_text(encoding="utf-8")
        self.assertNotIn("[gdrive]", conf)
        self.assertIn("[test]", conf)

        code, status = self.run_engine("status")
        self.assertEqual(code, 0, status)
        self.assertFalse(status["configured"])
        self.assertFalse(status["accountConnected"])
        self.assertEqual(status["entries"], [])
        self.assertEqual(status["intervalSec"], 300 * 60)
        self.assertEqual(self.names(self.local), ["keep.txt"])
        self.assertIn("keep.txt", self.names(self.remote))

        states = json.loads((self.tmp / "state" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(states["states"], {})
        self.assertFalse((self.tmp / "state" / "bisync").exists())

    def test_remove_all_entries_leaves_app_unconfigured(self):
        self.configure(local=self.local, remote=self.remote_path)
        code, added = self.run_engine("entries", "add",
                                      "--local", str(self.local.parent / "local2"),
                                      "--remote", "test:" + str(self.remote_root / "drive2"))
        self.assertEqual(code, 0, added)
        self.assertEqual(len(added["entries"]), 2)

        for entry_id in ("entry-0", "entry-1"):
            code, payload = self.run_engine("entries", "remove", "--id", entry_id)
            self.assertEqual(code, 0, payload)
        self.assertEqual(payload["entries"], [])

        code, status = self.run_engine("status")
        self.assertEqual(code, 0, status)
        self.assertFalse(status["configured"])
        self.assertEqual(status["entries"], [])

        # Syncing with no folders must not resurrect the default folder.
        code, payload = self.sync()
        self.assertEqual(code, 2, payload)
        self.assertFalse(payload.get("ok"), payload)
        self.assertRegex(payload.get("error", ""), r"(?i)no folder configured")

        # The setup form can create the first folder again.
        self.configure()
        code, status = self.run_engine("status")
        self.assertEqual(code, 0, status)
        self.assertTrue(status["configured"])
        self.assertEqual(len(status["entries"]), 1)
        self.assertEqual(status["entries"][0]["id"], "entry-0")

    def test_set_all_enabled(self):
        self.configure(local=self.local, remote=self.remote_path)
        code, added = self.run_engine("entries", "add",
                                      "--local", str(self.local.parent / "local2"),
                                      "--remote", "test:" + str(self.remote_root / "drive2"))
        self.assertEqual(code, 0, added)

        code, payload = self.run_engine("entries", "set-all", "--enabled", "true")
        self.assertEqual(code, 0, payload)
        self.assertTrue(all(item["enabled"] for item in payload["entries"]))

        code, payload = self.run_engine("entries", "set-all", "--enabled", "false")
        self.assertEqual(code, 0, payload)
        self.assertTrue(all(not item["enabled"] for item in payload["entries"]))

        code, status = self.run_engine("status")
        self.assertEqual(code, 0, status)
        self.assertTrue(all(not item["enabled"] for item in status["entries"]))

    def test_root_remote_resolves_to_local_folder_name(self):
        existing = self.local.name
        (self.remote_root / existing).mkdir(exist_ok=True)
        code, payload = self.run_engine(
            "config", "set",
            "--local", str(self.local),
            "--remote", "testroot:",
            "--interval", "300",
            "--mode", "newer",
        )
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["entries"][0]["remote"], "testroot:/" + existing)

        other = self.local.parent / "local_root_probe"
        other.mkdir()
        code, payload = self.run_engine(
            "config", "set",
            "--local", str(other),
            "--remote", "testroot:",
            "--interval", "300",
            "--mode", "newer",
        )
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["entries"][0]["remote"], "testroot:/local_root_probe")
        self.assertTrue((self.remote_root / "local_root_probe").is_dir())

    def test_global_settings(self):
        code, payload = self.run_engine("settings", "set", "--interval", "7", "--sync-on-start", "false")
        self.assertEqual(code, 0, payload)
        self.assertEqual(payload["intervalSec"], 7 * 60)
        self.assertFalse(payload["syncOnStart"])

        code, status = self.run_engine("status")
        self.assertEqual(code, 0, status)
        self.assertEqual(status["intervalSec"], 7 * 60)
        self.assertFalse(status["syncOnStart"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
