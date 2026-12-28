# litreview-assistant

Revisiones literarias con fuentes académicas y un modelo local de Ollama. Busca, filtra, lee y compara artículos, y entrega un informe, una tabla en Excel, las referencias en BibTeX y los documentos de acceso abierto.

**[Cómo funciona, con diagramas](docs/como-funciona.md)**

## Instalación

Necesitas [uv](https://docs.astral.sh/uv/), [Ollama](https://ollama.com) con el modelo `glm-4.7-flash` y `pdftotext` (paquete `poppler-utils`). Desde esta carpeta:

```bash
uv tool install --python 3.12 ".[app]"
litreview --diagnostico      # comprueba Ollama y cada fuente
```

Las claves de Scopus, OpenAlex y Semantic Scholar van en `~/.config/litreview/.env`.
El programa crea ese archivo la primera vez que se ejecuta. También puedes partir de [`.env.example`](.env.example), que indica dónde pedir cada clave:

```bash
mkdir -p ~/.config/litreview
cp -n .env.example ~/.config/litreview/.env   # -n no reemplaza el que ya tengas
chmod 600 ~/.config/litreview/.env
```

### Skill

La skill usa el comando `litreview`, así que instala primero el programa. Después cópiala a tu carpeta de skills:

```bash
mkdir -p ~/.claude/skills
cp -r skills/revision-literaria ~/.claude/skills/
```

## Uso

**Con Claude:** pídelo con una frase, por ejemplo "haz una revisión literaria parcial sobre Sigatoka negra en banano con imágenes".

**Con la interfaz:** abre "Revisión literaria" en el menú de aplicaciones, o ejecuta `litreview-app`.

**En la terminal:**

```bash
litreview "detección de Sigatoka negra en banano con imágenes" --desde 2018   # parcial: hasta 10 documentos
litreview "..." --modo completa              # todos los relevantes
litreview "..." --modo completa --max 80     # los que elijas
```

| Opción | Para qué |
|---|---|
| `--claves "imágenes, images"` | Orienta la búsqueda y el orden de lectura, sin descartar |
| `--debe-mencionar "imágenes, images; mazorca, pod"` | Descarta lo que no mencione ninguna; `;` añade otra condición |
| `--excluir "fungicida"` | Descarta lo que tenga alguna en el título |
| `--agregar ARCHIVO` | Incluye un PDF, BIB, RIS, CSV de Scopus, enlace o DOI tuyo |
| `--vista-previa` | Se detiene después de filtrar y guarda la lista |
| `--quitar 3,7-9` | Repite el comando y continúa sin esos números |

Si se interrumpe, repite el mismo comando y continúa donde quedó.

## Origen

Este proyecto partió de [local-deep-researcher](https://github.com/langchain-ai/local-deep-researcher) (licencia MIT), cuyo código ya no se incluye.
