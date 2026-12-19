# Enfoques para sincronizar “todo Mi unidad” sin duplicar carpetas ya sincronizadas

Fecha: 2026-12-07  
Estado: investigación (sin cambios en la app)

## Objetivo

Tener una copia local de todo **Mi unidad** (`gdrive:`) pero sin volver a descargar/sincronizar las carpetas que este equipo ya sincroniza por separado.

## Base (hecho confirmado)

- El plugin sincroniza contra rutas normales de **Mi unidad** (`gdrive:<ruta>`) con `rclone bisync`.
- La sección web **“Computadoras”** la crea Google Drive para computadoras; rclone no registra equipos ahí. Se puede acceder a carpetas dentro de “Computadoras” con `--drive-root-folder-id`, pero con limitaciones (IDs no descubribles por API, niveles superiores de solo lectura). No es equivalente al cliente oficial.
- El plugin hoy identifica por **ruta**; guarda `remoteId` solo al resolver un remoto raíz y **no lo usa** en la sync.
- Regla crítica: **no solapar** el mismo contenido en dos `bisync` activos.

## Enfoques (ordenados de más a menos recomendado)

| # | Enfoque | Viable | Recomendación | Motivo breve |
|---|---|---:|---|---|
| 1 | Carpeta por equipo en Mi unidad (`gdrive:<host>/...`) + mirror que la excluye | Sí | **Recomendado** | Resuelve solapamiento con una regla fija; estructura clara |
| 2 | Enumerar por ID y sincronizar por ítem con `--drive-root-folder-id` | Sí | Posible (avanzado) | ID-seguro; requiere varios jobs/orquestación |
| 3 | Excluir por ruta resuelta (ID para identificar, filtro por ruta) | Sí | Posible | Mejor que nombre puro; el filtro real sigue siendo por ruta |
| 4 | Excluir por ruta/nombre en un mirror de raíz | Sí | Solo si nombres únicos | Simple, pero ambiguo ante duplicados |
| 5 | Symlinks dentro del árbol sincronizado + `--copy-links` | Con riesgos | **Descartar** como diseño base | Frágil (bucles/solapes/bisync sensible) |

---

## Esquema por enfoque

### 1) Carpeta por equipo en Mi unidad (RECOMENDADO)

Idea: mover todo lo sincronizado desde este PC bajo una sola carpeta padre de Mi unidad.

```text
Mi unidad (Drive)
└── mary-jane/                 <- carpeta del equipo (ruta fija)
    ├── Documentos/            <- sync A (bisync)
    └── Fotos/                 <- sync B (bisync)

PC local
├── ~/Documentos  <==bisync==> gdrive:mary-jane/Documentos
├── ~/Fotos       <==bisync==> gdrive:mary-jane/Fotos
└── ~/DriveMirror <==sync/copy== gdrive:  (TODO Mi unidad)
                     EXCEPTO /mary-jane/**

Resultado: el mirror descarga todo Mi unidad menos /mary-jane/, por eso no duplica A ni B.
```

- Pros: una exclusión fija y estable; sin ambigüedad; separa equipos.
- Contras: requiere migrar rutas remotas existentes (re-resync con cuidado); sigue en Mi unidad (no “Computadoras”).

### 2) Enumerar por ID y sincronizar por ítem (ID-seguro)

Idea: listar hijos de la raíz, comparar IDs con los ya sincronizados y sincronizar solo los no excluidos, apuntando por ID.

```text
rclone lsjson gdrive: --dirs-only  -> [ {id:A,name:"Documentos"}, {id:B,name:"Fotos"}, {id:C,name:"Otros"} ]
IDs ya sincronizados = {A, B}

Para cada ID no excluido (C):
  rclone sync/copy gdrive: ~/DriveMirror/Otros --drive-root-folder-id C

(archivos sueltos de raíz: job aparte sobre gdrive: con filtros)

Resultado: selección por ID exacto (sin confundir nombres duplicados).
```

- Pros: robusto ante nombres duplicados.
- Contras: muchos jobs/orquestación; hay que cubrir archivos en raíz; más complejo.

### 3) Excluir por ruta resuelta (híbrido ID -> ruta)

Idea: usar el ID para identificar la carpeta correcta, resolver su ruta y excluir esa ruta.

```text
ID conocido (A) --resolver--> ruta real "Documentos"
mirror: gdrive: -> ~/DriveMirror
        --exclude "/Documentos/**"

Resultado: evita elegir la carpeta equivocada al construir la exclusión.
```

- Pros: más seguro que nombre “a ciegas”.
- Contras: el filtro que aplica rclone sigue siendo por ruta; no es exclusión por ID nativa.

### 4) Excluir por ruta/nombre (simple)

```text
mirror: gdrive: -> ~/DriveMirror
        --exclude "/Documentos/**" --exclude "/Fotos/**"

Resultado: funciona si los nombres/rutas son únicos y estables.
```

- Pros: simple, un job.
- Contras: ambiguo si hay carpetas con el mismo nombre; mantener lista manual.

### 5) Symlinks dentro del árbol sincronizado (DESCARTAR como base)

Idea: dentro de la carpeta sincronizada poner un symlink a otra carpeta del equipo y usar `--copy-links`.

```text
~/SyncRoot/
├── Documentos/                (real)
└── Fotos -> /mnt/otro/Fotos   (symlink)

rclone bisync ~/SyncRoot gdrive:Algo -L
  -L sigue el symlink y sube el contenido de /mnt/otro/Fotos

Riesgo: bucles/solapes/cambios de tipo; bisync sensible.
```

- Pros: parece cómodo.
- Contras: frágil (ciclos, duplicación, solapamiento con otros jobs), sensible en `bisync`; `.lnk` de Windows no es symlink Linux. Mejor declarar la carpeta real como entrada explícita.

## Nota sobre “descargar todo Mi unidad”

- Si el destino local es solo espejo, preferir `copy/sync` **unidireccional** sobre `bisync` (menos riesgo). `bisync` solo si se necesita bidireccional real.
- Cualquier opción debe garantizar que el “mirror” **no solape** con las carpetas ya gestionadas por otros jobs.
