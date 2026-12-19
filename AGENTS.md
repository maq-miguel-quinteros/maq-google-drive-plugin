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
