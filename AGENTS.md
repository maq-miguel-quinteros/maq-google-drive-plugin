# Notas para agentes

- No hacer `git push` ni abrir issues/PRs en repos externos sin consultar
  primero al usuario. Los commits locales se pueden hacer, el push siempre
  se pregunta.

## Ideas pendientes (discutidas con el usuario)

- Botón para abrir el log del plugin en la terminal:
  `xdg-terminal-exec tail -f ~/.local/state/maq-gdrive-sync/sync.log`.
  Falta exponer `logPath` en el JSON de `status` (o resolverlo en QML vía
  XDG_STATE_HOME) y agregar el botón en Panel.qml (candidato: header de la
  sección Actividad o controles del header).
- Filtros de exclusión editables por el usuario (patrones rclone `--exclude`
  por entrada y/o globales en Ajustes). El engine ya guarda `entry.excludes`
  (hoy solo `DEFAULT_EXCLUDES`) y los pasa a bisync, pero no hay UI. Casos
  pedidos: carpetas llamadas `transcripciones` en cualquier nivel
  (`**/transcripciones/**`), extensiones (`*.flac`) y dotfiles (`.*`,
  riesgoso: es simétrico e invisible para bisync). Al cambiar excludes hay
  que marcar la entrada como `resync-needed`.
- Botón "Verificar integridad" por carpeta: correr `rclone check <local>
  <remote> --checksum` una sola vez bajo demanda (por ejemplo tras una
  migración por pendrive o si se sospecha corrupción). NO activar
  `--checksum` en el bisync de rutina: hashea todo el árbol local en cada
  sync y con el intervalo corto es costo permanente innecesario. Mismo
  patrón de acción que sync/force (proceso en actionProcess).
