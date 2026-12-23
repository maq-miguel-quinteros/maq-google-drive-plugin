#!/usr/bin/env python3
"""Two-way sync between a local folder and Google Drive, built on rclone bisync.

The Omarchy shell plugin (Panel.qml / Service.qml) drives this helper. It keeps
its own JSON config and state so the QML side never has to parse rclone output
and so the same commands work from a terminal.

Commands:
  status                 Print a JSON snapshot (config, state, log tail).
  config set [options]   Update and validate the config.
  sync [--force]         One normal bisync run (requires a prior resync).
  resync [--mode M]      One bisync --resync run (first run / recovery).

Exit codes used by the UI:
  0 success, 2 bad config, 3 needs resync, 4 busy, 5 rclone failed.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

APP = "maq-gdrive-sync"
DEFAULT_LOCAL = "~/GoogleDrive"
DEFAULT_REMOTE = "gdrive:Backup"
DEFAULT_INTERVAL = 300
DEFAULT_MAX_DELETE = 50
DEFAULT_RESYNC_MODE = "newer"
RESYNC_MODES = ("newer", "path1", "path2", "older", "larger", "smaller")
DEFAULT_EXCLUDES = [
    ".DS_Store",
    "Thumbs.db",
    "desktop.ini",
    "*.tmp",
    "*.partial",
    ".~lock.*",
    "~$*",
]

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
REMOTE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*:.*$")
URL_RE = re.compile(r"https?://[^\s]+")
LOG_LIMIT = 2 * 1024 * 1024

_STOP = False


# --------------------------------------------------------------------------- paths


def _home() -> Path:
    return Path(os.path.expanduser("~"))


def config_dir() -> Path:
    override = os.environ.get("MAQ_GDS_CONFIG")
    if override:
        return Path(override).expanduser().parent
    base = os.environ.get("XDG_CONFIG_HOME") or (_home() / ".config")
    return Path(base).expanduser() / APP


def config_path() -> Path:
    override = os.environ.get("MAQ_GDS_CONFIG")
    if override:
        return Path(override).expanduser()
    return config_dir() / "config.json"


def state_dir() -> Path:
    override = os.environ.get("MAQ_GDS_STATE_DIR")
    if override:
        return Path(override).expanduser()
    base = os.environ.get("XDG_STATE_HOME") or (_home() / ".local" / "state")
    return Path(base).expanduser() / APP


def state_path() -> Path:
    return state_dir() / "state.json"


def log_path() -> Path:
    return state_dir() / "sync.log"


def lock_path() -> Path:
    return state_dir() / "sync.lock"


def login_url_path() -> Path:
    return state_dir() / "login-url.txt"


def login_pid_path() -> Path:
    return state_dir() / "login-pid.json"


def bisync_dir() -> Path:
    return state_dir() / "bisync"


# --------------------------------------------------------------------------- json


def _read_json(path: Path, fallback):
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
        return value if isinstance(value, type(fallback)) else fallback
    except (OSError, ValueError):
        return fallback


def _atomic_write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _now() -> int:
    return int(time.time())


# --------------------------------------------------------------------------- config


DEFAULT_ENTRY_ID = "entry-0"


def default_entry(entry_id: str = DEFAULT_ENTRY_ID, index: int = 0) -> dict:
    return {
        "id": entry_id,
        "local": DEFAULT_LOCAL if index == 0 else "",
        "remote": DEFAULT_REMOTE if index == 0 else "",
        "intervalSec": DEFAULT_INTERVAL,
        "enabled": False,
        "resyncMode": DEFAULT_RESYNC_MODE,
        "maxDeletePercent": DEFAULT_MAX_DELETE,
        "excludes": list(DEFAULT_EXCLUDES),
        "email": "",
        "remoteId": "",
        "driveRoot": False,
    }


def default_config() -> dict:
    return {
        "version": 1,
        "configured": False,
        "intervalSec": DEFAULT_INTERVAL * 60,
        "syncOnStart": True,
        "entries": [],
    }


def load_config() -> dict:
    config = default_config()
    stored = _read_json(config_path(), {})
    if isinstance(stored, dict):
        for key in config:
            if key in stored:
                config[key] = stored[key]
    return config


def _normalize_local(value) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError("local folder is empty")
    expanded = os.path.abspath(os.path.expanduser(os.path.expandvars(text)))
    real = os.path.realpath(expanded)
    home = os.path.realpath(str(_home()))
    forbidden = [
        "/",
        home,
        os.path.realpath(str(config_dir())),
        os.path.realpath(str(state_dir())),
        os.path.realpath(str(_home() / ".config")),
        os.path.realpath(str(_home() / ".local")),
    ]
    for blocked in forbidden:
        if real == blocked:
            raise ValueError("local folder cannot be %s" % blocked)
        if blocked.startswith(real.rstrip("/") + os.sep) and real != "/":
            raise ValueError("local folder cannot contain %s" % blocked)
    return expanded


def _normalize_remote(value) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError("remote path is empty")
    if not REMOTE_RE.match(text):
        raise ValueError("remote path must look like remote:folder")
    remote_path = text.split(":", 1)[1]
    parts = [part for part in remote_path.replace("\\", "/").split("/") if part]
    if any(part == ".." for part in parts):
        raise ValueError("remote path cannot contain ..")
    return text


def validate_config(config: dict) -> dict:
    clean = default_config()
    stored_entries = config.get("entries")
    entries: list = []
    if isinstance(stored_entries, list):
        for item in stored_entries:
            if not isinstance(item, dict):
                continue
            index = len(entries)
            entry_id = str(item.get("id") or ("entry-%d" % index))
            entry = default_entry(entry_id, index)
            for key in ("local", "remote", "intervalSec", "enabled", "resyncMode", "maxDeletePercent", "excludes", "email", "remoteId", "driveRoot"):
                if key in item:
                    entry[key] = item[key]
            try:
                entry["local"] = _normalize_local(entry["local"])
                entry["remote"] = _normalize_remote(entry["remote"])
                entry["intervalSec"] = max(60, min(86400, int(entry["intervalSec"])))
                entry["maxDeletePercent"] = max(0, min(100, int(entry["maxDeletePercent"])))
                entry["enabled"] = bool(entry["enabled"])
                entry["driveRoot"] = bool(entry.get("driveRoot"))
                mode = str(entry["resyncMode"])
                entry["resyncMode"] = mode if mode in RESYNC_MODES else DEFAULT_RESYNC_MODE
                excludes = entry["excludes"]
                if not isinstance(excludes, list):
                    excludes = list(DEFAULT_EXCLUDES)
                entry["excludes"] = [str(item)[:200] for item in excludes if str(item).strip()]
            except (ValueError, TypeError):
                continue
            entries.append(entry)
    # An explicit empty list means the person removed every shared folder.
    # Only a config that never had the field gets the first-run default back.
    if stored_entries is None:
        entries = [default_entry()]
    clean["entries"] = entries
    clean["configured"] = bool(config.get("configured"))
    try:
        clean["intervalSec"] = max(60, min(86400, int(config.get("intervalSec") or DEFAULT_INTERVAL * 60)))
    except (ValueError, TypeError):
        clean["intervalSec"] = DEFAULT_INTERVAL * 60
    clean["syncOnStart"] = config.get("syncOnStart") is not False
    return clean


def save_config(config: dict) -> dict:
    clean = validate_config(config)
    # The default config validates too, so remember that a person chose these
    # values. With no folders left the app is unconfigured again and the panel
    # shows the setup form instead of a phantom default folder.
    clean["configured"] = bool(config.get("configured")) and bool(clean.get("entries"))
    _atomic_write_json(config_path(), clean)
    return clean


def config_lock_path() -> Path:
    return config_path().parent / "config.lock"


@contextmanager
def locked_config():
    """Exclusive flock around a whole config read-modify-write cycle.

    Every engine invocation is a separate process, so last-writer-wins on
    config.json is only avoided if all writers serialize through this lock.
    """
    config_path().parent.mkdir(parents=True, exist_ok=True)
    handle = config_lock_path().open("a+")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


def _find_entry(config: dict, entry_id: str = DEFAULT_ENTRY_ID):
    entries = config.get("entries") if isinstance(config, dict) else None
    entries = entries if isinstance(entries, list) else []
    for entry in entries:
        if isinstance(entry, dict) and entry.get("id") == entry_id:
            return entry
    return None


# --------------------------------------------------------------------------- state


def default_state(entry_id: str = DEFAULT_ENTRY_ID) -> dict:
    state = {
        "version": 1,
        "running": False,
        "phase": "idle",
        "pid": 0,
        "startedAt": 0,
        "finishedAt": 0,
        "lastRunAt": 0,
        "lastSuccessAt": 0,
        "lastExitCode": None,
        "lastError": "",
        "summary": "",
        "initialized": False,
        "initializedAt": 0,
        "local": "",
        "remote": "",
        "bytes": 0,
        "totalBytes": 0,
        "transfers": 0,
        "totalTransfers": 0,
        "deletes": 0,
        "errors": 0,
        "speed": 0,
        "eta": 0,
        "elapsed": 0,
        "progress": 0,
    }
    state["entryId"] = entry_id
    return state


def load_states() -> dict:
    stored = _read_json(state_path(), {})
    states: dict = {}
    if isinstance(stored, dict):
        nested = stored.get("states")
        if isinstance(nested, dict):
            for key, value in nested.items():
                if isinstance(value, dict):
                    states[str(key)] = value
        elif "phase" in stored or "initialized" in stored or "lastRunAt" in stored:
            # Migration from the flat single-entry state file.
            states[DEFAULT_ENTRY_ID] = stored
    return states


def load_state(entry_id: str = DEFAULT_ENTRY_ID) -> dict:
    states = load_states()
    state = states.get(entry_id) or default_state(entry_id)
    if not isinstance(state, dict) or not state:
        state = default_state(entry_id)
    state["entryId"] = entry_id
    return state


def save_state(state: dict, entry_id: str = DEFAULT_ENTRY_ID) -> None:
    states = load_states()
    states[entry_id] = state
    _atomic_write_json(state_path(), {"version": 1, "states": states})


def delete_state(entry_id: str) -> None:
    states = load_states()
    if entry_id not in states:
        return
    del states[entry_id]
    _atomic_write_json(state_path(), {"version": 1, "states": states})


def _pid_alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def effective_initialized(entry: dict, state: dict) -> bool:
    return bool(
        state.get("initialized")
        and state.get("local") == entry.get("local")
        and state.get("remote") == entry.get("remote")
    )


# --------------------------------------------------------------------------- log


def _strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text or "")


def _trim(text: str, limit: int = 500) -> str:
    value = _strip_ansi(str(text or "")).replace("\r", " ").strip()
    value = re.sub(r"\s+", " ", value)
    return value if len(value) <= limit else value[: limit - 1] + "…"


def log_line(message: str) -> None:
    try:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > LOG_LIMIT:
            backup = path.with_name(path.name + ".1")
            try:
                if backup.exists():
                    backup.unlink()
                path.rename(backup)
            except OSError:
                pass
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with path.open("a", encoding="utf-8") as handle:
            handle.write("[%s] %s\n" % (stamp, _trim(message, 800)))
    except OSError:
        pass


def log_tail(lines: int = 10) -> list:
    try:
        text = log_path().read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    rows = text.splitlines()[-max(1, min(40, lines)):]
    return [_trim(row, 320) for row in rows]


# --------------------------------------------------------------------------- rclone


def rclone_binary() -> str:
    found = shutil.which("rclone")
    if found:
        return found
    # A graphical session does not always inherit ~/.local/bin.
    fallback = Path(os.path.expanduser("~/.local/bin/rclone"))
    if fallback.is_file() and os.access(fallback, os.X_OK):
        return str(fallback)
    return ""


def rclone_version() -> str:
    binary = rclone_binary()
    if not binary:
        return ""
    cache = state_dir() / "rclone-version.txt"
    try:
        if cache.exists() and time.time() - cache.stat().st_mtime < 7 * 86400:
            return cache.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    try:
        result = subprocess.run(
            [binary, "version"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
        version = (result.stdout.splitlines() or [""])[0].strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if version:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(version + "\n", encoding="utf-8")
        except OSError:
            pass
    return version


def rclone_path_exists(path: str) -> bool:
    binary = rclone_binary()
    if not binary or not path:
        return False
    try:
        result = subprocess.run(
            [binary, "lsd", path],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def atomic_write_private(path: Path, text: str) -> bool:
    """Write with 0600 from creation into a private dir, replacing atomically."""
    tmp = None
    fd = None
    try:
        directory = path.parent
        directory.mkdir(parents=True, exist_ok=True)
        if directory.is_symlink() or not directory.is_dir():
            return False
        os.chmod(directory, 0o700)
        tmp = directory / ("%s.tmp.%d" % (path.name, os.getpid()))
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = None
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(str(tmp), str(path))
        os.chmod(path, 0o600)
        return True
    except OSError:
        return False
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass


def write_login_url(url: str) -> None:
    atomic_write_private(login_url_path(), url.strip() + "\n")


def read_login_url() -> str:
    try:
        path = login_url_path()
        if path.is_symlink():
            return ""
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def clear_login_url() -> None:
    try:
        login_url_path().unlink()
    except OSError:
        pass


def auth_port_busy(port: int = 53682) -> bool:
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", port))
        return False
    except OSError:
        return True
    finally:
        sock.close()


def _proc_start_time(pid: int) -> int:
    try:
        stat = Path("/proc/%d/stat" % pid).read_text(encoding="utf-8")
        return int(stat[stat.rfind(")") + 2:].split()[19])
    except (OSError, ValueError, IndexError):
        return 0


def _proc_is_rclone_login(pid: int) -> bool:
    try:
        entry = Path("/proc/%d" % pid)
        exe = os.path.realpath(str(entry / "exe"))
        cmd = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
    except OSError:
        return False
    parts = cmd.split()
    if os.path.basename(exe).lower() != "rclone" and (not parts or os.path.basename(parts[0]).lower() != "rclone"):
        return False
    return len(parts) >= 3 and parts[1] == "config" and parts[2] in ("create", "reconnect")


def read_login_pid() -> dict:
    try:
        path = login_pid_path()
        if path.is_symlink():
            return {}
        value = _read_json(path, {})
        return value if isinstance(value, dict) else {}
    except OSError:
        return {}


def write_login_pid(pid: int) -> None:
    start = 0
    for _ in range(10):
        start = _proc_start_time(pid)
        if start:
            break
        time.sleep(0.05)
    atomic_write_private(login_pid_path(), json.dumps({"pid": int(pid), "start": start}) + "\n")


def clear_login_pid() -> None:
    try:
        login_pid_path().unlink()
    except OSError:
        pass


def stop_owned_login_pid() -> bool:
    """Cancel only the OAuth child this plugin started and can still verify."""
    info = read_login_pid()
    clear_login_pid()
    try:
        pid = int(info.get("pid") or 0)
        start = int(info.get("start") or 0)
    except (TypeError, ValueError):
        return False
    if pid <= 0 or pid == os.getpid() or start <= 0:
        return False
    if _proc_start_time(pid) != start or not _proc_is_rclone_login(pid):
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return False
    deadline = time.time() + 5
    while time.time() < deadline:
        if not _pid_alive(pid) and not auth_port_busy():
            break
        time.sleep(0.2)
    return True


def rclone_mkdir(path: str) -> bool:
    binary = rclone_binary()
    if not binary or not path:
        return False
    try:
        result = subprocess.run(
            [binary, "mkdir", path],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


_ACCOUNT_CACHE = {"at": 0.0, "names": []}


def rclone_drive_accounts(max_age: float = 5.0) -> list:
    """Drive remotes with an OAuth token, i.e. a signed-in Google account."""
    global _ACCOUNT_CACHE
    now = time.time()
    if _ACCOUNT_CACHE["at"] and now - _ACCOUNT_CACHE["at"] < max_age:
        return list(_ACCOUNT_CACHE["names"])
    names = []
    binary = rclone_binary()
    if binary:
        try:
            result = subprocess.run(
                [binary, "config", "dump"],
                check=False, capture_output=True, text=True, timeout=30,
            )
            if result.returncode == 0:
                data = json.loads(result.stdout)
                if isinstance(data, dict):
                    names = sorted(
                        str(name) for name, cfg in data.items()
                        if isinstance(cfg, dict)
                        and str(cfg.get("type") or "") == "drive"
                        and str(cfg.get("token") or "").strip()
                    )
        except (OSError, subprocess.TimeoutExpired, ValueError):
            pass
    _ACCOUNT_CACHE = {"at": now, "names": names}
    return list(names)


def account_email_path() -> Path:
    return state_dir() / "account-email.json"


def _drive_access_token(remote: str) -> str:
    binary = rclone_binary()
    if not binary:
        return ""
    try:
        dump = subprocess.run(
            [binary, "config", "dump"],
            check=False, capture_output=True, text=True, timeout=30,
        )
        if dump.returncode != 0:
            return ""
        cfg = json.loads(dump.stdout).get(remote)
        token = json.loads(str((cfg or {}).get("token") or "{}"))
        return str(token.get("access_token") or "")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return ""


def _drive_about_email(access_token: str) -> str:
    request = urllib.request.Request(
        "https://www.googleapis.com/drive/v3/about?fields=user",
        headers={"Authorization": "Bearer " + access_token})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            user = json.loads(response.read().decode("utf-8")).get("user") or {}
        return str(user.get("emailAddress") or "")
    except urllib.error.HTTPError as error:
        if error.code == 401:
            raise
        return ""
    except (OSError, ValueError):
        return ""


def fetch_drive_email(remote: str) -> str:
    """Best-effort email of the Google account behind an rclone drive remote."""
    if not remote:
        return ""
    access = _drive_access_token(remote)
    if not access:
        return ""
    try:
        return _drive_about_email(access)
    except urllib.error.HTTPError:
        pass
    # Expired token: any rclone call makes it refresh and persist the new one.
    binary = rclone_binary()
    if binary:
        try:
            subprocess.run(
                [binary, "about", "%s:" % remote],
                check=False, capture_output=True, text=True, timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""
    access = _drive_access_token(remote)
    if not access:
        return ""
    try:
        return _drive_about_email(access)
    except urllib.error.HTTPError:
        return ""


def account_email(remote: str) -> str:
    """Email for the account behind `remote`, cached for an hour."""
    path = account_email_path()
    cached = {}
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    if cached.get("remote") == remote:
        ttl = 3600 if cached.get("email") else 300
        if time.time() - float(cached.get("at") or 0) < ttl:
            return str(cached.get("email") or "")
    email = fetch_drive_email(remote)
    try:
        state_dir().mkdir(parents=True, exist_ok=True)
        atomic_write_private(path, json.dumps({
            "remote": remote, "email": email, "at": time.time(),
        }) + "\n")
    except OSError:
        pass
    return email


def rclone_drive_remotes() -> list:
    """Remote names of type drive in rclone's config file."""
    binary = rclone_binary()
    if not binary:
        return []
    try:
        result = subprocess.run(
            [binary, "config", "dump"],
            check=False, capture_output=True, text=True, timeout=30,
        )
        if result.returncode != 0:
            return []
        data = json.loads(result.stdout)
        if not isinstance(data, dict):
            return []
        return sorted(
            str(name) for name, cfg in data.items()
            if isinstance(cfg, dict) and str(cfg.get("type") or "") == "drive"
        )
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return []


def rclone_config_disconnect(name: str) -> bool:
    binary = rclone_binary()
    if not binary or not name:
        return False
    try:
        result = subprocess.run(
            [binary, "config", "disconnect", "%s:" % name],
            check=False, capture_output=True, text=True, timeout=60,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def rclone_config_delete(name: str) -> bool:
    binary = rclone_binary()
    if not binary or not name:
        return False
    try:
        result = subprocess.run(
            [binary, "config", "delete", name],
            check=False, capture_output=True, text=True, timeout=30,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _remote_is_root(value) -> bool:
    text = str(value or "").strip()
    if ":" not in text:
        return False
    return str(text.split(":", 1)[1]).strip().strip("/") == ""


def rclone_list_dirs(path: str) -> list:
    binary = rclone_binary()
    if not binary or not path:
        return []
    try:
        result = subprocess.run(
            [binary, "lsjson", path, "--dirs-only"],
            check=False,
            capture_output=True,
            text=True,
            timeout=90,
        )
        if result.returncode != 0:
            return []
        payload = json.loads(result.stdout)
        return payload if isinstance(payload, list) else []
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return []


def resolve_root_remote(entry: dict, create: bool = True) -> tuple:
    """Turn a root remote (/) into a folder named after the local folder.

    Returns (status, remote, remote_id, error) where status is one of
    "unchanged", "resolved" or "error".
    """
    remote = str(entry.get("remote") or "")
    if entry.get("driveRoot") or not _remote_is_root(remote):
        return "unchanged", remote, str(entry.get("remoteId") or ""), ""
    name = Path(str(entry.get("local") or "")).name.strip()
    if not name:
        return "error", remote, "", "cannot resolve a root remote without a local folder name"
    remote_name = remote.split(":", 1)[0]
    root = "%s:" % remote_name
    target = "%s:/%s" % (remote_name, name)
    matches = [
        item for item in rclone_list_dirs(root)
        if isinstance(item, dict)
        and str(item.get("Name") or "") == name
        and item.get("IsDir") is True
    ]
    if matches:
        if len(matches) > 1:
            log_line("[engine] WARN %d folders named '%s' in %s, using the most recently modified" % (len(matches), name, root))
        matches.sort(key=lambda item: str(item.get("ModTime") or ""))
        chosen = matches[-1]
        remote_id = str(chosen.get("ID") or "")
        log_line("[engine] resolved root remote to %s (id %s)" % (target, remote_id or "unknown"))
        return "resolved", target, remote_id, ""
    if not create:
        return "resolved", target, "", ""
    if not rclone_mkdir(target):
        return "error", remote, "", "cannot create remote folder: %s" % target
    remote_id = ""
    for item in rclone_list_dirs(root):
        if isinstance(item, dict) and str(item.get("Name") or "") == name and item.get("IsDir") is True:
            remote_id = str(item.get("ID") or "")
            break
    log_line("[engine] created and resolved root remote to %s (id %s)" % (target, remote_id or "unknown"))
    return "resolved", target, remote_id, ""


def _drive_root_excludes(config: dict, own_id: str) -> list:
    """Remote folders owned by other entries must not be mirrored too."""
    patterns = []
    for item in config.get("entries") or []:
        if str(item.get("id")) == str(own_id) or item.get("driveRoot"):
            continue
        remote = str(item.get("remote") or "")
        if not remote.startswith("gdrive:"):
            continue
        path = remote.split(":", 1)[1].strip().strip("/")
        if not path:
            continue
        patterns.append("/" + path)
        patterns.append("/" + path + "/**")
    return patterns


def _entry_guard_now(entry_id: str, local: str, remote: str) -> str:
    """Guard for launch/cancel: 'gone' when the entry was removed or its
    local/remote pair changed (entry-N ids are reusable), 'unknown' when the
    config cannot be read, otherwise 'ok'."""
    try:
        config = validate_config(load_config())
    except ValueError:
        return "unknown"
    entry = _find_entry(config, entry_id)
    if entry is None:
        return "gone"
    if str(entry.get("local") or "") != local or str(entry.get("remote") or "") != remote:
        return "gone"
    return "ok"


def save_resolved_remote(entry_id: str, remote: str, remote_id: str, expect_local: str = "", expect_remote: str = "") -> bool:
    """Persist a resolved root remote unless the entry's destination changed
    or the entry was removed while the lookup was running. Returns False when
    the write was dropped."""
    try:
        with locked_config():
            config = validate_config(load_config())
            entries = [dict(item) for item in (config.get("entries") or [])]
            found = False
            for item in entries:
                if str(item.get("id")) == entry_id:
                    found = True
                    if (expect_local or expect_remote) and (
                        str(item.get("local") or "") != expect_local
                        or str(item.get("remote") or "") != expect_remote
                    ):
                        return False
                    item["remote"] = remote
                    item["remoteId"] = remote_id
            if not found:
                return False
            config["entries"] = entries
            clean = validate_config(config)
            clean["configured"] = True
            save_config(clean)
            return True
    except (OSError, ValueError, TypeError):
        return False


def build_command(entry: dict, resync: bool, force: bool, dry_run: bool, mode: str) -> list:
    binary = rclone_binary()
    cmd = [
        binary,
        "bisync",
        entry.get("local") or "",
        entry.get("remote") or "",
        "--workdir",
        str(bisync_dir()),
        "--use-json-log",
        "--log-level",
        "INFO",
        "--stats",
        "2s",
        "--stats-log-level",
        "NOTICE",
        "--max-lock",
        "10m",
        "--create-empty-src-dirs",
        "--fast-list",
        "--transfers",
        "4",
        "--checkers",
        "8",
        "--drive-use-trash=true",
        "--drive-skip-gdocs",
        "--conflict-resolve",
        "none",
        "--conflict-loser",
        "num",
    ]
    if resync:
        cmd += ["--resync", "--resync-mode", mode]
    else:
        cmd += ["--resilient", "--recover"]
    max_delete = int(entry.get("maxDeletePercent") or 0)
    if not force and 0 < max_delete <= 100:
        cmd += ["--max-delete", str(max_delete)]
    for pattern in entry.get("excludes") or []:
        cmd += ["--exclude", pattern]
    if entry.get("driveRoot"):
        cmd += ["--exclude", "/%s" % pc_root_name(), "--exclude", "/%s/**" % pc_root_name()]
    if dry_run:
        cmd.append("--dry-run")
    return cmd


# --------------------------------------------------------------------------- run


class Lock:
    def __init__(self):
        self.handle = None

    def acquire(self) -> bool:
        lock_path().parent.mkdir(parents=True, exist_ok=True)
        self.handle = lock_path().open("a+")
        try:
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.handle.close()
            self.handle = None
            return False

    def release(self) -> None:
        if self.handle is not None:
            try:
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            finally:
                self.handle.close()
                self.handle = None


def _install_signals(proc_holder: dict) -> None:
    def handler(signum, frame):
        global _STOP
        _STOP = True
        proc = proc_holder.get("proc")
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, handler)
        except (OSError, ValueError):
            pass


def _stats_update(state: dict, stats: dict) -> None:
    total = int(stats.get("totalBytes") or 0)
    done = int(stats.get("bytes") or 0)
    state["bytes"] = done
    state["totalBytes"] = total
    state["progress"] = round(done / total, 4) if total > 0 else 0
    state["transfers"] = int(stats.get("transfers") or 0)
    state["totalTransfers"] = int(stats.get("totalTransfers") or 0)
    state["deletes"] = int(stats.get("deletes") or 0)
    state["errors"] = int(stats.get("errors") or 0)
    state["speed"] = float(stats.get("speed") or 0)
    eta = stats.get("eta")
    state["eta"] = float(eta) if isinstance(eta, (int, float)) else 0
    state["elapsed"] = float(stats.get("elapsedTime") or 0)


def _entry_enabled_now(entry_id: str) -> bool:
    """Persisted enabled flag, re-read while an auto sync is running."""
    try:
        config = validate_config(load_config())
    except ValueError:
        return True
    entry = _find_entry(config, entry_id)
    return bool(entry and entry.get("enabled"))


def _bisync_session_name(local_path: str, remote_target: str) -> str:
    """Mirror rclone's bisync session-name encoding (bilib.CanonicalPath)."""

    def canon(path: str) -> str:
        return re.sub(r"[\s\\/:?*]", "_", path.strip("/\\"))

    remote_name, _, remote_root = remote_target.partition(":")
    return "%s..%s" % (canon(local_path), canon("%s:%s" % (remote_name, remote_root)))


def _clear_stale_bisync_locks(local_path: str, remote_target: str, attempt_pid: int = 0) -> None:
    """Remove this attempt's leftover bisync lock after confirming its owner exited."""
    lock_path = bisync_dir() / (_bisync_session_name(local_path, remote_target) + ".lck")
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return
    owner_pid = data.get("PID") if isinstance(data, dict) else data
    try:
        owner_pid = int(str(owner_pid or "0"))
    except ValueError:
        return
    if owner_pid and owner_pid == attempt_pid and not _pid_alive(owner_pid):
        try:
            lock_path.unlink()
        except OSError:
            pass


def run_bisync(resync: bool, force: bool, dry_run: bool, mode: str, enable: bool = False, entry_id: str = DEFAULT_ENTRY_ID, expect: dict = None, auto: bool = False) -> tuple:
    """Run one bisync pass. Returns (exit_code, payload)."""
    config = validate_config(load_config())
    entry = _find_entry(config, entry_id)
    if entry is None:
        return 2, {"ok": False, "error": "no folder configured for %s" % entry_id}
    if auto and not entry.get("enabled"):
        # Timer-driven syncs must not run after the user paused the folder.
        log_line("[engine] auto sync skipped: %s is disabled" % entry_id)
        return 0, {"ok": True, "skipped": True}
    if expect:
        # The caller confirmed specific folders; refuse to run if the entry
        # now points somewhere else (edited, removed and re-added, ...).
        try:
            exp_local = _normalize_local(expect.get("local"))
            exp_remote = _normalize_remote(expect.get("remote"))
        except (ValueError, TypeError):
            return 2, {"ok": False, "error": "sync request dropped: folder config changed"}
        if exp_local != str(entry.get("local") or "") or exp_remote != str(entry.get("remote") or ""):
            return 2, {"ok": False, "error": "sync request dropped: folder config changed"}
    if enable and not entry.get("enabled"):
        try:
            with locked_config():
                latest = validate_config(load_config())
                entries = [dict(item) for item in (latest.get("entries") or [])]
                target = _find_entry({"entries": entries}, entry_id) or entry
                target["enabled"] = True
                latest["entries"] = entries
                latest = validate_config(latest)
                latest["configured"] = True
                save_config(latest)
            entry["enabled"] = True
        except (OSError, ValueError, TypeError):
            pass

    binary = rclone_binary()
    if not binary:
        return 5, {"ok": False, "error": "rclone is not installed"}

    state = load_state(entry_id)
    if state.get("running") and _pid_alive(state.get("pid")):
        return 4, {"ok": False, "busy": True, "error": "a sync is already running"}

    lock = Lock()
    if not lock.acquire():
        return 4, {"ok": False, "busy": True, "error": "a sync is already running"}

    orig_local = str(entry.get("local") or "")
    orig_remote = str(entry.get("remote") or "")
    # Stable identity for launch/cancel checks: entry-N ids are reusable, so
    # the local/remote pair is what actually identifies this sync's target.
    ident_local = orig_local
    ident_remote = orig_remote
    pending_resolve = None
    if not dry_run:
        # Resolve without creating: remote folder creation happens later in
        # the remote_missing block, after the Pause re-checks. The resolved
        # destination is only persisted after the folder is confirmed.
        resolved, new_remote, new_id, resolve_error = resolve_root_remote(entry, create=False)
        if resolved == "error":
            lock.release()
            return 5, {"ok": False, "error": resolve_error}
        if resolved == "resolved":
            pending_resolve = (new_remote, new_id)
            entry["remote"] = new_remote
            entry["remoteId"] = new_id

    if auto and not _entry_enabled_now(entry_id):
        lock.release()
        log_line("[engine] auto sync skipped: %s was paused" % entry_id)
        return 0, {"ok": True, "skipped": True}

    remote_target = str(entry.get("remote") or "")
    remote_missing = (
        not dry_run
        and remote_target
        and not _remote_is_root(remote_target)
        and not rclone_path_exists(remote_target)
    )
    if remote_missing:
        # The existence probe can take a while; re-check Pause and the
        # destination before mutating the remote.
        if auto and not _entry_enabled_now(entry_id):
            lock.release()
            log_line("[engine] auto sync skipped: %s was paused" % entry_id)
            return 0, {"ok": True, "skipped": True}
        if _entry_guard_now(entry_id, ident_local, ident_remote) == "gone":
            lock.release()
            log_line("[engine] sync dropped: folder config changed during remote resolution")
            return 2, {"ok": False, "error": "sync request dropped: folder config changed"}
        if not rclone_mkdir(remote_target):
            lock.release()
            return 5, {"ok": False, "error": "cannot create remote folder: %s" % remote_target}
        log_line("[engine] created missing remote folder: %s" % remote_target)

    if pending_resolve is not None and not save_resolved_remote(
        entry_id, pending_resolve[0], pending_resolve[1], orig_local, orig_remote
    ):
        lock.release()
        log_line("[engine] sync dropped: folder config changed during remote resolution")
        return 2, {"ok": False, "error": "sync request dropped: folder config changed"}
    if pending_resolve is not None:
        ident_remote = pending_resolve[0]

    initialized = effective_initialized(entry, state)
    if not resync and not initialized:
        lock.release()
        state.update(
            {
                "running": False,
                "phase": "resync-needed",
                "lastError": "first sync requires a resync",
                "finishedAt": _now(),
            }
        )
        save_state(state, entry_id)
        return 3, {"ok": False, "needsResync": True, "error": "first sync requires a resync"}

    if auto and not _entry_enabled_now(entry_id):
        lock.release()
        log_line("[engine] auto sync skipped: %s was paused" % entry_id)
        return 0, {"ok": True, "skipped": True}

    try:
        Path(entry.get("local") or "").mkdir(parents=True, exist_ok=True)
    except OSError as error:
        lock.release()
        return 2, {"ok": False, "error": "cannot create local folder: %s" % error}

    cmd_entry = entry
    if entry.get("driveRoot"):
        cmd_entry = dict(entry)
        cmd_entry["excludes"] = list(entry.get("excludes") or []) + _drive_root_excludes(config, entry_id)
    cmd = build_command(cmd_entry, resync, force, dry_run, mode)
    log_line("[engine] %s" % ("resync" if resync else "sync") + (" (dry run)" if dry_run else ""))
    log_line("[engine] %s" % " ".join(cmd))

    if auto and not _entry_enabled_now(entry_id):
        lock.release()
        log_line("[engine] auto sync skipped: %s was paused" % entry_id)
        return 0, {"ok": True, "skipped": True}
    if _entry_guard_now(entry_id, ident_local, ident_remote) == "gone":
        lock.release()
        log_line("[engine] sync dropped: %s was removed or changed" % entry_id)
        return 2, {"ok": False, "error": "sync request dropped: folder was removed or changed"}

    started = time.time()
    state.update(
        {
            "running": True,
            "phase": "resync" if resync else "syncing",
            "pid": os.getpid(),
            "startedAt": _now(),
            "finishedAt": 0,
            "lastRunAt": _now(),
            "lastExitCode": None,
            "lastError": "",
            "summary": "",
            "bytes": 0,
            "totalBytes": 0,
            "progress": 0,
            "transfers": 0,
            "totalTransfers": 0,
            "deletes": 0,
            "errors": 0,
            "speed": 0,
            "eta": 0,
            "elapsed": 0,
        }
    )
    save_state(state, entry_id)

    holder = {}
    _install_signals(holder)
    proc = None
    success = False
    resync_needed = False
    errors = []
    last_stats = {}
    auto_disabled = False
    entry_removed = False
    last_enabled_check = 0.0
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=False,
        )
        holder["proc"] = proc
        assert proc.stdout is not None
        # Non-blocking reads with a 0.2s tick keep the enabled re-check
        # time-driven even when rclone stays silent for a long stretch
        # (big listings, quiet phases), instead of only running it when
        # output arrives.
        fd = proc.stdout.fileno()
        os.set_blocking(fd, False)
        pending = b""
        while True:
            if _STOP:
                break
            if time.time() - last_enabled_check > 5:
                last_enabled_check = time.time()
                if _entry_guard_now(entry_id, ident_local, ident_remote) == "gone":
                    entry_removed = True
                    log_line("[engine] sync stopped: %s was removed or changed" % entry_id)
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    break
                if auto and not auto_disabled and not _entry_enabled_now(entry_id):
                    auto_disabled = True
                    log_line("[engine] auto sync stopped: %s was paused" % entry_id)
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    break
            try:
                chunk = os.read(fd, 65536)
            except BlockingIOError:
                chunk = None
            except OSError:
                chunk = b""
            if chunk == b"":
                if b"\n" not in pending:
                    break
            elif chunk:
                pending += chunk
            if b"\n" not in pending:
                if proc.poll() is not None:
                    break
                time.sleep(0.2)
                continue
            raw_b, pending = pending.split(b"\n", 1)
            line = raw_b.decode("utf-8", "replace")
            try:
                event = json.loads(line)
            except ValueError:
                event = None
            if not isinstance(event, dict):
                if line.strip():
                    log_line(line)
                continue
            message = _strip_ansi(str(event.get("msg") or ""))
            level = str(event.get("level") or "")
            stats = event.get("stats")
            if isinstance(stats, dict):
                last_stats = stats
                _stats_update(state, stats)
                state["lastError"] = _trim(stats.get("lastError") or state.get("lastError") or "")
                save_state(state, entry_id)
                if stats.get("fatalError"):
                    resync_needed = resync_needed or bool(stats.get("retryError"))
                continue
            if level in ("error", "critical", "fatal"):
                clean = _trim(message)
                if clean:
                    errors.append(clean)
                    state["lastError"] = clean
                    save_state(state, entry_id)
                log_line("ERROR %s" % message)
                lowered = message.lower()
                if "must run --resync" in lowered or "cannot find prior" in lowered:
                    resync_needed = True
                continue
            if level in ("warning", "notice"):
                log_line("WARN %s" % message)
            elif message.strip():
                log_line("INFO %s" % message)
            lowered = message.lower()
            if "bisync successful" in lowered:
                success = True
            if "must run --resync" in lowered or "cannot find prior" in lowered:
                resync_needed = True
            if "checking for diffs" in lowered or "building path" in lowered:
                state["phase"] = "checking"
                save_state(state, entry_id)
            elif "copying path" in lowered or "applying" in lowered:
                state["phase"] = "syncing"
                save_state(state, entry_id)
        try:
            exit_code = proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            exit_code = proc.wait()
    except OSError as error:
        exit_code = 5
        errors.append("cannot run rclone: %s" % error)
    finally:
        holder["proc"] = None

    if exit_code != 0:
        _clear_stale_bisync_locks(str(entry.get("local") or ""), remote_target, proc.pid if proc else 0)

    if _STOP and exit_code == 0:
        exit_code = 130

    elapsed = max(0.0, time.time() - started)
    if last_stats:
        _stats_update(state, last_stats)
    if not state.get("elapsed"):
        state["elapsed"] = round(elapsed, 2)

    if exit_code == 0 and not errors:
        success = True

    state["running"] = False
    state["pid"] = 0
    state["finishedAt"] = _now()
    state["lastExitCode"] = exit_code

    if auto_disabled or entry_removed:
        state["phase"] = "idle"
        state["lastError"] = ""
        state["lastExitCode"] = exit_code
        payload = {"ok": True, "skipped": True}
    elif success and not _STOP:
        state["phase"] = "idle"
        state["lastSuccessAt"] = _now()
        state["lastError"] = ""
        state["initialized"] = True
        state["initializedAt"] = state.get("initializedAt") or _now()
        state["local"] = entry.get("local") or ""
        state["remote"] = entry.get("remote") or ""
        state["summary"] = "%d transferred, %d deleted" % (
            int(state.get("transfers") or 0),
            int(state.get("deletes") or 0),
        )
        log_line("[engine] %s" % state["summary"])
        payload = {"ok": True, "summary": state["summary"]}
    elif resync_needed:
        state["phase"] = "resync-needed"
        state["lastError"] = state.get("lastError") or "bisync requires a resync"
        payload = {"ok": False, "needsResync": True, "error": state["lastError"]}
    elif _STOP:
        state["phase"] = "error"
        state["lastError"] = "sync interrupted"
        payload = {"ok": False, "interrupted": True, "error": state["lastError"]}
    else:
        state["phase"] = "error"
        if errors:
            state["lastError"] = errors[0]
        elif not state.get("lastError"):
            state["lastError"] = "rclone exited with code %s" % exit_code
        payload = {"ok": False, "error": state["lastError"], "exitCode": exit_code}

    save_state(state, entry_id)
    log_line("[engine] finished: %s" % payload.get("error", "ok"))
    lock.release()
    if auto_disabled or entry_removed:
        return 0, payload
    if success and not _STOP:
        return 0, payload
    if resync_needed:
        return 3, payload
    return 5, payload


# --------------------------------------------------------------------------- commands


def cmd_install_rclone(_args) -> int:
    """Install rclone through pacman, asking for elevation via pkexec."""
    if rclone_binary():
        print(json.dumps({
            "ok": True, "alreadyInstalled": True, "version": rclone_version(),
        }, ensure_ascii=False))
        return 0
    pacman = shutil.which("pacman")
    pkexec = shutil.which("pkexec")
    if not pacman or not pkexec:
        print(json.dumps({
            "ok": False,
            "error": "automatic install needs pacman and pkexec; install rclone manually",
        }, ensure_ascii=False))
        return 5
    log_line("[engine] installing rclone via pacman")
    try:
        result = subprocess.run(
            [pkexec, pacman, "-S", "--needed", "--noconfirm", "rclone"],
            check=False,
            capture_output=True,
            text=True,
            timeout=600,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        print(json.dumps({
            "ok": False, "error": "cannot run package install: %s" % error,
        }, ensure_ascii=False))
        return 5
    if result.returncode != 0:
        output = (result.stderr or result.stdout or "").strip()
        tail = _trim(output.splitlines()[-1]) if output else "pacman exited with code %s" % result.returncode
        log_line("[engine] rclone install failed: %s" % tail)
        print(json.dumps({"ok": False, "error": tail}, ensure_ascii=False))
        return 5
    # Drop the cached version so status reports the fresh binary.
    try:
        (state_dir() / "rclone-version.txt").unlink()
    except OSError:
        pass
    if not rclone_binary():
        print(json.dumps({"ok": False, "error": "pacman finished but rclone is still not on PATH"}, ensure_ascii=False))
        return 5
    print(json.dumps({
        "ok": True, "version": rclone_version(),
    }, ensure_ascii=False))
    return 0


def cmd_status(_args) -> int:
    config = load_config()
    config_error = ""
    entries: list = []
    configured = False
    try:
        config = validate_config(config)
        configured = bool(config.get("configured")) and len(config.get("entries") or []) > 0
        for entry in config.get("entries") or []:
            state = load_state(entry["id"])
            running = bool(state.get("running") and _pid_alive(state.get("pid")))
            if state.get("running") and not running:
                state["running"] = False
                state["pid"] = 0
                if state.get("phase") in ("syncing", "resync", "checking"):
                    state["phase"] = "error"
                    state["lastError"] = state.get("lastError") or "previous run did not finish"
                save_state(state, entry["id"])
            initialized = effective_initialized(entry, state)
            next_run = 0
            if entry.get("enabled") and initialized and state.get("lastRunAt"):
                next_run = int(state["lastRunAt"]) + int(config.get("intervalSec") or DEFAULT_INTERVAL * 60)
            entries.append({
                "id": str(entry.get("id") or ""),
                "local": entry.get("local") or "",
                "remote": entry.get("remote") or "",
                "remoteId": str(entry.get("remoteId") or ""),
                "intervalSec": int(entry.get("intervalSec") or DEFAULT_INTERVAL),
                "enabled": bool(entry.get("enabled")),
                "resyncMode": str(entry.get("resyncMode") or DEFAULT_RESYNC_MODE),
                "maxDeletePercent": int(entry.get("maxDeletePercent") or DEFAULT_MAX_DELETE),
                "excludes": list(entry.get("excludes") or DEFAULT_EXCLUDES),
                "email": str(entry.get("email") or ""),
                "driveRoot": bool(entry.get("driveRoot")),
                "error": str(config_error or ""),
                "initialized": bool(initialized),
                "running": bool(running),
                "nextRunAt": int(next_run),
                "state": state,
            })
    except ValueError as error:
        config_error = str(error)

    accounts = rclone_drive_accounts()
    email = account_email(accounts[0]) if accounts else ""
    login_url = read_login_url()
    if accounts and login_url:
        clear_login_url()
        login_url = ""
    payload = {
        "ok": True,
        "app": APP,
        "rcloneInstalled": bool(rclone_binary()),
        "rcloneVersion": rclone_version(),
        "accountConnected": bool(accounts),
        "accountRemotes": accounts,
        "loginUrl": login_url,
        "configured": bool(configured) and not config_error,
        "configError": str(config_error),
        "intervalSec": int(config.get("intervalSec") or DEFAULT_INTERVAL * 60),
        "syncOnStart": bool(config.get("syncOnStart") is not False),
        "entries": entries,
        "logTail": log_tail(),
    }
    if entries:
        first = entries[0]
        payload["local"] = first["local"]
        payload["remote"] = first["remote"]
        payload["config"] = {
            "local": first["local"],
            "remote": first["remote"],
            "remoteId": str(first.get("remoteId") or ""),
            "intervalSec": first["intervalSec"],
            "enabled": first["enabled"],
            "resyncMode": first["resyncMode"],
            "maxDeletePercent": first["maxDeletePercent"],
            "excludes": first["excludes"],
            "email": str(first.get("email") or "") or email,
        }
        payload["initialized"] = first["initialized"]
        payload["running"] = first["running"]
        payload["nextRunAt"] = first["nextRunAt"]
        payload["state"] = first["state"]
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def cmd_settings_set(args) -> int:
    with locked_config():
        return _cmd_settings_set(args)


def _cmd_settings_set(args) -> int:
    config = load_config()
    try:
        config = validate_config(config)
    except ValueError as error:
        print(json.dumps({"ok": False, "error": str(error)}))
        return 2
    if args.interval is not None:
        config["intervalSec"] = max(60, min(86400, int(args.interval) * 60))
    if args.sync_on_start is not None:
        config["syncOnStart"] = args.sync_on_start == "true"
    clean = validate_config(config)
    clean["configured"] = True
    for item in clean.get("entries") or []:
        item["intervalSec"] = clean["intervalSec"]
    save_config(clean)
    print(json.dumps({
        "ok": True,
        "intervalSec": clean["intervalSec"],
        "syncOnStart": clean["syncOnStart"],
    }, ensure_ascii=False))
    return 0


def cmd_config_set(args) -> int:
    with locked_config():
        return _cmd_config_set(args)


def _cmd_config_set(args) -> int:
    config = load_config()
    try:
        config = validate_config(config)
    except ValueError as error:
        print(json.dumps({"ok": False, "error": str(error)}))
        return 2
    entry_id = str(getattr(args, "entry", None) or DEFAULT_ENTRY_ID)
    updates = {}
    if args.local is not None:
        updates["local"] = args.local
    if args.remote is not None:
        updates["remote"] = args.remote
    if args.interval is not None:
        updates["intervalSec"] = args.interval
    if args.mode is not None:
        updates["resyncMode"] = args.mode
    if args.max_delete is not None:
        updates["maxDeletePercent"] = args.max_delete
    if args.email is not None:
        updates["email"] = str(args.email)
    if args.enabled is not None:
        updates["enabled"] = args.enabled == "true"
    if updates:
        config["entries"] = [dict(item) for item in (config.get("entries") or [])]
        entry = _find_entry(config, entry_id)
        if entry is None:
            # With no folders left, the setup form creates the first one again.
            if not any(key in updates for key in ("local", "remote")):
                print(json.dumps({"ok": False, "error": "entry not found"}))
                return 2
            entry = default_entry(entry_id)
            config["entries"].append(entry)
        for key, value in updates.items():
            entry[key] = value
        try:
            entry["local"] = _normalize_local(entry["local"])
            entry["remote"] = _normalize_remote(entry["remote"])
            entry["intervalSec"] = int(entry["intervalSec"])
            entry["maxDeletePercent"] = int(entry["maxDeletePercent"])
            entry["enabled"] = bool(entry["enabled"])
            mode = str(entry["resyncMode"])
            entry["resyncMode"] = mode if mode in RESYNC_MODES else DEFAULT_RESYNC_MODE
            excludes = entry["excludes"]
            if not isinstance(excludes, list):
                excludes = list(DEFAULT_EXCLUDES)
            entry["excludes"] = [str(item)[:200] for item in excludes if str(item).strip()]
        except (ValueError, TypeError) as error:
            print(json.dumps({"ok": False, "error": str(error)}))
            return 2
        resolved, new_remote, new_id, resolve_error = resolve_root_remote(entry)
        if resolved == "error":
            print(json.dumps({"ok": False, "error": resolve_error}))
            return 2
        if resolved == "resolved":
            entry["remote"] = new_remote
            entry["remoteId"] = new_id
        config["entries"] = [dict(item) for item in (config.get("entries") or [])]
        for item in config["entries"]:
            if item.get("id") == entry_id:
                item.update(entry)
        config = validate_config(config)
        config["configured"] = True
        save_config(config)
        state = load_state(entry_id)
        if state.get("local") != entry.get("local") or state.get("remote") != entry.get("remote"):
            state = default_state(entry_id)
            state["initialized"] = False
            state["initializedAt"] = 0
            state["phase"] = "resync-needed"
            state["lastError"] = ""
            save_state(state, entry_id)
    print(json.dumps({"ok": True, "entries": config.get("entries") or [], "config": config}, ensure_ascii=False))
    return 0


def pc_root_name() -> str:
    """Folder in My Drive that groups everything synced from this computer."""
    name = socket.gethostname().strip()
    return name or "pc"


def _entries_add(local, remote, interval, mode, max_delete, email, drive_root=False):
    with locked_config():
        return _entries_add_impl(local, remote, interval, mode, max_delete, email, drive_root)


def _entries_add_impl(local, remote, interval, mode, max_delete, email, drive_root=False):
    config = load_config()
    try:
        config = validate_config(config)
    except ValueError as error:
        return 2, {"ok": False, "error": str(error)}
    entries = [dict(item) for item in (config.get("entries") or [])]
    numbers = [int(str(item.get("id") or "0").split("-")[-1]) for item in entries if str(item.get("id") or "").startswith("entry-")]
    new_id = "entry-%d" % (max(numbers) + 1 if numbers else 0)
    entry = default_entry(new_id)
    try:
        entry["local"] = _normalize_local(local)
        entry["remote"] = _normalize_remote(remote)
    except (ValueError, TypeError) as error:
        return 2, {"ok": False, "error": str(error)}
    entry["intervalSec"] = int(interval if interval is not None else (config.get("intervalSec") or DEFAULT_INTERVAL * 60))
    entry["resyncMode"] = mode or DEFAULT_RESYNC_MODE
    entry["maxDeletePercent"] = int(max_delete if max_delete is not None else DEFAULT_MAX_DELETE)
    entry["email"] = str(email or "")
    entry["driveRoot"] = bool(drive_root)
    resolved, new_remote, new_id, resolve_error = resolve_root_remote(entry)
    if resolved == "error":
        return 2, {"ok": False, "error": resolve_error}
    if resolved == "resolved":
        entry["remote"] = new_remote
        entry["remoteId"] = new_id
    entries.append(entry)
    config["entries"] = entries
    clean = validate_config(config)
    clean["configured"] = True
    save_config(clean)
    return 0, {"ok": True, "entries": clean.get("entries") or []}


def cmd_entries_add(args) -> int:
    code, payload = _entries_add(
        args.local, args.remote, args.interval, args.mode,
        args.max_delete, args.email,
    )
    print(json.dumps(payload, ensure_ascii=False))
    return code


def cmd_quick_add(args) -> int:
    """Mirror all of My Drive into a local folder, both ways."""
    local = str(getattr(args, "local", "") or "").strip()
    if not local:
        print(json.dumps({"ok": False, "error": "local folder is empty"}))
        return 2
    code, payload = _entries_add(local, "gdrive:", None, "newer", 50, "", drive_root=True)
    print(json.dumps(payload, ensure_ascii=False))
    return code


def cmd_entries_set_all(args) -> int:
    with locked_config():
        return _cmd_entries_set_all(args)


def _cmd_entries_set_all(args) -> int:
    config = load_config()
    try:
        config = validate_config(config)
    except ValueError as error:
        print(json.dumps({"ok": False, "error": str(error)}))
        return 2
    enabled = args.enabled == "true"
    entries = [dict(item) for item in (config.get("entries") or [])]
    for item in entries:
        item["enabled"] = enabled
    config["entries"] = entries
    clean = validate_config(config)
    clean["configured"] = True
    save_config(clean)
    print(json.dumps({"ok": True, "entries": clean.get("entries") or []}, ensure_ascii=False))
    return 0


def cmd_entries_remove(args) -> int:
    with locked_config():
        return _cmd_entries_remove(args)


def _cmd_entries_remove(args) -> int:
    config = load_config()
    try:
        config = validate_config(config)
    except ValueError as error:
        print(json.dumps({"ok": False, "error": str(error)}))
        return 2
    entries = [dict(item) for item in (config.get("entries") or [])]
    kept = [item for item in entries if item.get("id") != str(args.id)]
    if len(kept) == len(entries):
        print(json.dumps({"ok": False, "error": "entry not found"}))
        return 2
    config["entries"] = kept
    clean = validate_config(config)
    clean["configured"] = True
    save_config(clean)
    delete_state(str(args.id))
    print(json.dumps({"ok": True, "entries": clean.get("entries") or []}, ensure_ascii=False))
    return 0


def cmd_entries_list(_args) -> int:
    config = load_config()
    try:
        config = validate_config(config)
    except ValueError:
        config = default_config()
    print(json.dumps({"ok": True, "entries": config.get("entries") or []}, ensure_ascii=False))
    return 0


def stop_running_syncs() -> bool:
    """Terminate every sync owned by this app and wait for them to finish."""
    stopped = False
    for state in load_states().values():
        if state.get("running") and _pid_alive(state.get("pid")):
            try:
                os.kill(int(state.get("pid")), signal.SIGTERM)
                stopped = True
            except (OSError, TypeError, ValueError):
                pass
    deadline = time.time() + 20
    while time.time() < deadline:
        alive = False
        for state in load_states().values():
            if state.get("running") and _pid_alive(state.get("pid")):
                alive = True
        if not alive:
            break
        time.sleep(0.2)
    return stopped


def cmd_stop(_args) -> int:
    stopped = stop_running_syncs()
    print(json.dumps({"ok": True, "stopped": stopped}, ensure_ascii=False))
    return 0


def cmd_disconnect(_args) -> int:
    """Sign out of Google: clear the app and remove Drive remotes from rclone."""
    stopped = stop_running_syncs()
    stop_owned_login_pid()
    clear_login_pid()

    with locked_config():
        config = load_config()
        try:
            config = validate_config(config)
        except ValueError:
            config = default_config()
        clean = default_config()
        clean["configured"] = False
        clean["intervalSec"] = config.get("intervalSec") or DEFAULT_INTERVAL * 60
        clean["syncOnStart"] = config.get("syncOnStart") is not False
        _atomic_write_json(config_path(), clean)
    _atomic_write_json(state_path(), {"version": 1, "states": {}})
    clear_login_url()
    try:
        shutil.rmtree(bisync_dir())
    except OSError:
        pass

    revoked = []
    deleted = []
    for name in rclone_drive_remotes():
        if rclone_config_disconnect(name):
            revoked.append(name)
        if rclone_config_delete(name):
            deleted.append(name)
        log_line("[engine] removed rclone Drive remote: %s" % name)
    log_line("[engine] Google account disconnected; browser sign-in required")
    print(json.dumps({
        "ok": True,
        "stopped": stopped,
        "entries": [],
        "revokedRemotes": revoked,
        "deletedRemotes": deleted,
    }, ensure_ascii=False))
    return 0


def cmd_login(args) -> int:
    """Open rclone's browser OAuth flow to sign in with Google."""
    binary = rclone_binary()
    if not binary:
        print(json.dumps({"ok": False, "error": "rclone is not installed"}))
        return 5
    remote = str(getattr(args, "remote", None) or "gdrive").split(":", 1)[0].strip()
    if not remote:
        print(json.dumps({"ok": False, "error": "remote name is empty"}))
        return 2

    if stop_owned_login_pid():
        log_line("[engine] cancelled previous sign-in attempt owned by this plugin")
    clear_login_url()
    port_busy = auth_port_busy()
    if port_busy:
        log_line("[engine] WARN authorization port 53682 is busy; leaving that process running")

    if remote in rclone_drive_remotes():
        cmd = [binary, "config", "reconnect", "%s:" % remote]
    else:
        cmd = [binary, "config", "create", remote, "drive"]
    log_line("[engine] browser sign-in: %s" % " ".join(cmd))

    url = ""
    errors = []
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        assert proc.stdout is not None and proc.stdin is not None
        write_login_pid(proc.pid)
        # rclone asks whether to keep its shared Google client_id and, on
        # reconnect, whether to use the browser. Without answers it reads EOF
        # and aborts before printing the authorization link.
        try:
            proc.stdin.write("y\ny\n")
            proc.stdin.flush()
            proc.stdin.close()
        except (OSError, ValueError):
            pass
        for raw in proc.stdout:
            line = _trim(raw)
            if not line:
                continue
            log_line(line)
            lowered = line.lower()
            if "address already in use" in lowered:
                errors.append("El puerto de autorización de rclone (53682) está ocupado.")
            if not url and "link" in lowered and "redirect" not in lowered:
                match = URL_RE.search(line)
                if match:
                    url = match.group(0).rstrip(".,)")
                    write_login_url(url)
                    log_line("[engine] login link available in panel")
        code = proc.wait()
    except OSError as error:
        print(json.dumps({"ok": False, "error": "cannot run rclone: %s" % error}))
        return 5
    finally:
        clear_login_pid()

    if code != 0:
        error = errors[0] if errors else (
            "El puerto de autorización de rclone (53682) está ocupado por otro proceso." if port_busy
            else "rclone sign-in exited with code %s" % code
        )
        print(json.dumps({
            "ok": False, "error": error, "url": url,
            "exitCode": code, "portBusy": port_busy,
        }, ensure_ascii=False))
        return 5
    clear_login_url()
    try:
        account_email_path().unlink()
    except OSError:
        pass
    print(json.dumps({
        "ok": True, "remote": "%s:" % remote, "url": url, "portBusy": port_busy,
    }, ensure_ascii=False))
    return 0


def _expect_from_args(args) -> dict:
    local = getattr(args, "expect_local", None)
    remote = getattr(args, "expect_remote", None)
    if local is None and remote is None:
        return None
    return {"local": local, "remote": remote}


def cmd_sync(args) -> int:
    entry_id = str(getattr(args, "entry", None) or DEFAULT_ENTRY_ID)
    code, payload = run_bisync(False, args.force, args.dry_run, DEFAULT_RESYNC_MODE, entry_id=entry_id, expect=_expect_from_args(args), auto=getattr(args, "auto", False))
    print(json.dumps(payload, ensure_ascii=False))
    return code


def cmd_resync(args) -> int:
    mode = args.mode or str(DEFAULT_RESYNC_MODE)
    entry_id = str(getattr(args, "entry", None) or DEFAULT_ENTRY_ID)
    code, payload = run_bisync(True, args.force, args.dry_run, mode, getattr(args, "enable", False), entry_id=entry_id, expect=_expect_from_args(args))
    print(json.dumps(payload, ensure_ascii=False))
    return code


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Google Drive two-way sync helper")
    sub = parser.add_subparsers(dest="command", required=True)

    status = sub.add_parser("status")
    status.set_defaults(func=cmd_status)

    install = sub.add_parser("install-rclone")
    install.set_defaults(func=cmd_install_rclone)

    config = sub.add_parser("config")
    config_sub = config.add_subparsers(dest="action", required=True)
    config_set = config_sub.add_parser("set")
    config_set.add_argument("--entry")
    config_set.add_argument("--local")
    config_set.add_argument("--remote")
    config_set.add_argument("--interval", type=int)
    config_set.add_argument("--mode", choices=RESYNC_MODES)
    config_set.add_argument("--max-delete-percent", type=int, dest="max_delete")
    config_set.add_argument("--email")
    config_set.add_argument("--enabled", choices=("true", "false"))
    config_set.set_defaults(func=cmd_config_set)

    entries = sub.add_parser("entries")
    entries_sub = entries.add_subparsers(dest="action", required=True)
    add_parser = entries_sub.add_parser("add")
    add_parser.add_argument("--local", required=True)
    add_parser.add_argument("--remote", required=True)
    add_parser.add_argument("--interval", type=int)
    add_parser.add_argument("--mode", choices=RESYNC_MODES)
    add_parser.add_argument("--max-delete", type=int, dest="max_delete")
    add_parser.add_argument("--email")
    add_parser.set_defaults(func=cmd_entries_add)
    quick_add = entries_sub.add_parser("quick-add")
    quick_add.add_argument("--local", required=True)
    quick_add.set_defaults(func=cmd_quick_add)
    remove_parser = entries_sub.add_parser("remove")
    remove_parser.add_argument("--id", required=True)
    remove_parser.set_defaults(func=cmd_entries_remove)
    list_parser = entries_sub.add_parser("list")
    list_parser.set_defaults(func=cmd_entries_list)
    set_all = entries_sub.add_parser("set-all")
    set_all.add_argument("--enabled", choices=("true", "false"), required=True)
    set_all.set_defaults(func=cmd_entries_set_all)

    settings = sub.add_parser("settings")
    settings_sub = settings.add_subparsers(dest="action", required=True)
    settings_set = settings_sub.add_parser("set")
    settings_set.add_argument("--interval", type=int)
    settings_set.add_argument("--sync-on-start", choices=("true", "false"), dest="sync_on_start")
    settings_set.set_defaults(func=cmd_settings_set)

    stop = sub.add_parser("stop")
    stop.set_defaults(func=cmd_stop)

    disconnect = sub.add_parser("disconnect")
    disconnect.set_defaults(func=cmd_disconnect)

    login = sub.add_parser("login")
    login.add_argument("--remote", default="gdrive")
    login.set_defaults(func=cmd_login)

    sync = sub.add_parser("sync")
    sync.add_argument("--entry")
    sync.add_argument("--force", action="store_true")
    sync.add_argument("--dry-run", action="store_true", dest="dry_run")
    sync.add_argument("--expect-local")
    sync.add_argument("--expect-remote")
    sync.add_argument("--auto", action="store_true")
    sync.set_defaults(func=cmd_sync)

    resync = sub.add_parser("resync")
    resync.add_argument("--entry")
    resync.add_argument("--mode", choices=RESYNC_MODES)
    resync.add_argument("--force", action="store_true")
    resync.add_argument("--dry-run", action="store_true", dest="dry_run")
    resync.add_argument("--enable", action="store_true")
    resync.add_argument("--expect-local")
    resync.add_argument("--expect-remote")
    resync.set_defaults(func=cmd_resync)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
