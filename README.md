<img src="docs/logo.svg" alt="" width="120">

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

Las dos skills (revisión literaria y análisis de un investigador) usan estos comandos, así que instala primero el programa. Después cópialas a tu carpeta de skills:

```bash
mkdir -p ~/.claude/skills
cp -r skills/revision-literaria skills/analisis-investigador ~/.claude/skills/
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

## Revisión sistemática (PRISMA 2020)

```bash
litreview "tema" --modo sistematica --desde 2018
```

El modelo propone y tú decides. El programa se detiene tres veces; después de cada una, repite el mismo comando (en la ventana, «Continuar revisión»).

| Pausa | Archivo | Qué haces |
|---|---|---|
| Protocolo | `protocolo.md` | Corriges la pregunta, los criterios y las cadenas de búsqueda, y escribes «Aprobado: sí» |
| Título y resumen | `cribado.xlsx` | Escribes «incluir» o «excluir» en **Tu decisión** para cada registro |
| Texto completo | `elegibilidad.xlsx` | Decides otra vez; si excluyes, indicas el criterio. Para un texto que no se recuperó, puedes dar la ruta de tu PDF |

Entrega además `prisma.svg` (diagrama de flujo), `registros.csv` (cada registro y por qué quedó fuera) y una sección de métodos en el informe.

- El cribado puede tener cientos de registros. Las sugerencias usan un modelo local y se equivocan: revisa también las exclusiones.
- Busca en OpenAlex, Scopus, Repositorio ESPOL, LA Referencia, PubMed, DOAJ y arXiv con cadenas booleanas, y en la Revista Tecnológica ESPOL con palabras sueltas. AmeliCA, Redalyc y SciELO, Crossref y Semantic Scholar quedan fuera porque su búsqueda no es reproducible.
- **No cumple por sí solo los 27 ítems de PRISMA:** hay un solo revisor, no evalúa riesgo de sesgo ni certeza, no hace metaanálisis y no registra el protocolo.

## Análisis de un investigador

Aparte de las revisiones: qué publicó un investigador, a quién cita y dónde se publica en su área.

```bash
litreview-autor "Michael Estrada Santana"                                  # lista quiénes tienen ese nombre
litreview-autor "Michael Estrada Santana" --orcid 0009-0001-9644-8322      # el nombre es obligatorio; el ORCID, opcional
litreview-autor "Michael Estrada Santana" --orcid 0009-0001-9644-8322 --claves "deep learning" --desde 2021
```

Con solo el nombre se busca en OpenAlex y en ORCID, y cada candidato muestra su ORCID si lo tiene. El identificador tiene que corresponder al nombre.

En la ventana es la pestaña «Investigador»; con Claude, por ejemplo, "analiza las publicaciones de Michael Estrada Santana".

| Opción | Para qué |
|---|---|
| `--orcid ORCID` | Su ORCID, número o enlace |
| `--id ID` | ID de OpenAlex, para elegir entre homónimos |
| `--claves "pheno"` | Solo sus publicaciones con alguna en el título o el resumen; vale una raíz |
| `--solo-titulo` | Busca las claves solo en el título: menos falsos positivos («pheno» también está en *phenomena*) |
| `--desde AÑO` | Año mínimo |
| `--max N\|todos` | Publicaciones más recientes que se analizan (100 si no se indica) |

Entrega `informe.md` y `tabla.xlsx` con: un resumen (a qué se dedica, cargos, formación, temas y trabajos más citados), sus publicaciones con una síntesis, los primeros autores que cita, el ranking de revistas y conferencias y el perfil de las 10 primeras (editorial, web, temas, índice h, acceso abierto y APC).

Los datos salen de OpenAlex y del registro público de ORCID (que añade trabajos que falten en OpenAlex); el modelo local resume cada publicación y redacta el párrafo de resumen. OpenAlex puede unir a homónimos en un mismo perfil, así que revisa la lista de publicaciones.

## Origen

Este proyecto partió de [local-deep-researcher](https://github.com/langchain-ai/local-deep-researcher) (licencia MIT), cuyo código ya no se incluye.
