# Cómo funciona `litreview-assistant`

`litreview-assistant` hace revisiones literarias. Su comando es `litreview`. Le das un tema y busca artículos en 11 fuentes académicas, descarta los que no sirven, lee los relevantes y entrega un informe, una tabla comparativa y las referencias.

La lectura y la redacción las hace un modelo de inteligencia artificial local (Ollama), en tu computadora. Por eso no gasta tokens de Claude en leer artículos.

## Qué problema resuelve

Comparar decenas de artículos a mano toma mucho tiempo, y un modelo de lenguaje puede inventar datos. `litreview` automatiza el trabajo, pero **cada dato extraído debe traer la frase del artículo que lo respalda**, y el programa comprueba que esa frase exista. Si no la encuentra, el dato se marca "sin verificar" y no se usa para redactar.

## Dos formas de usarlo

| | Skill de Claude | Interfaz |
|---|---|---|
| Cómo se usa | Se lo pides a Claude con una frase | Ventana con campos y botones |
| Palabras clave | Claude las propone y espera tu respuesta | Las escribes o pulsas "Sugerir" |
| Elegir documentos | Claude te muestra la lista | Pestaña "Vista previa" |
| Resultado | Claude lo resume en la conversación | Tabla e informe en la ventana |
| Quién lee los artículos | Ollama | Ollama |

Las dos usan el mismo motor, así que los mismos datos de entrada siguen el mismo proceso.

## El proceso, paso a paso

1. **Buscar.** Ollama escribe consultas en español, inglés y portugués. El programa las envía a la vez a las fuentes elegidas y une los duplicados.
2. **Filtrar.** Primero se aplican tus filtros. Después se quitan los documentos que no nombran el cultivo del tema, y Ollama da a cada uno una nota de 0 a 3. Siguen los que tienen 2 o 3.
3. **Leer.** El programa busca la versión abierta de cada artículo. Si no la hay, usa el resumen y lo indica. Ollama lo clasifica como estudio o review y extrae los datos con su cita.
4. **Redactar.** Ollama escribe cada sección solo con datos de cita localizada. El programa quita las frases cuyas citas o cifras no coinciden con las fichas.

### Modos

| | Parcial | Completa |
|---|---|---|
| Documentos que lee | Hasta 10, fijo | Todos los relevantes, o el máximo que elijas |
| Búsqueda | Rápida | Más consultas, y agrega trabajos citados por varios relevantes |

Si agregas más de 10 documentos propios, la parcial los lee todos. Cada documento tarda unos 45 segundos.

### Modo sistemática (PRISMA 2020)

Es un proceso aparte, en el que el modelo propone y una persona decide: apruebas el protocolo, decides por título y resumen y decides por texto completo. No hay máximo de documentos, se guarda todo registro con su motivo y se dibuja el diagrama PRISMA. Ver el diagrama 5.

### Filtros (todos opcionales)

- **Palabras clave:** orientan la búsqueda y ponen primero los documentos que las mencionan. No descartan.
- **Debe mencionar:** descarta lo que no mencione ninguna en el título o el resumen. El punto y coma añade otra condición.
- **Excluir:** descarta lo que tenga alguna en el título.

Lo descartado queda en la tabla con su motivo.

## Análisis de un investigador

Es un módulo aparte (`litreview-autor`, pestaña «Investigador» o la skill `analisis-investigador`). El nombre es obligatorio y el ORCID opcional. Se busca en OpenAlex y ORCID, **el usuario elige** entre los homónimos y el programa:

1. Descarga sus publicaciones de OpenAlex, añade las que solo estén en ORCID, filtra por año y palabras clave y une preprint y artículo. El modelo local resume cada una y escribe a qué se dedica.
2. Descarga las obras que citan y cuenta sus primeros autores.
3. Suma dónde publica y dónde se publicó lo que cita.
4. Describe las 10 primeras revistas y conferencias con datos de OpenAlex, sin texto del modelo.

## Qué entrega

Cada revisión tiene su carpeta en `~/Documentos/revisiones/`:

| Archivo | Contenido |
|---|---|
| `informe.md` | Análisis general, limitaciones y trabajos futuros declarados por los autores, reviews aparte y una ficha por artículo |
| `tabla.xlsx` | Una fila por artículo con su DOI. Otras hojas guardan las citas de respaldo, los no incluidos, los descartados y la búsqueda |
| `referencias.bib` | Referencias para Zotero, Mendeley o LaTeX |
| `articulos/` | Documentos de acceso abierto descargados |
| `estado.json` | Avance guardado, para continuar si se interrumpe |

## Los diagramas

Los colores significan lo mismo en todos: azul, usuario; verde, programa; naranja, modelo local; morado, internet; amarillo, archivos.

### 1a. Casos de uso con la skill

![Casos de uso con la skill](diagramas/1a-casos-de-uso-skill.png)

**Qué muestra:** qué puede pedir el usuario y qué hace Claude por él.

**Cómo leerlo:** cada figura es un participante y cada óvalo, algo que se puede hacer. «include» señala un paso que siempre ocurre y «extend», uno opcional.

**Para explicarlo:** el usuario solo conversa. Claude propone palabras, lanza el programa y resume. La búsqueda la hacen las fuentes y la lectura, Ollama.

### 1b. Casos de uso con la interfaz

![Casos de uso con la interfaz](diagramas/1b-casos-de-uso-interfaz.png)

**Qué muestra:** todo lo que se puede hacer desde la ventana.

**Cómo leerlo:** igual que el anterior. Aquí no hay intermediario: el usuario maneja cada opción.

**Para explicarlo:** solo el tema y las fuentes son obligatorios (\*). Al iniciar, el programa siempre busca, lee y redacta; revisar la lista antes es opcional.

### 2a. Secuencia con la skill

![Secuencia con la skill](diagramas/2a-secuencia-skill.png)

**Qué muestra:** el orden de los mensajes cuando la revisión se pide a Claude.

**Cómo leerlo:** el tiempo avanza hacia abajo. La flecha continua es una petición y la punteada, una respuesta. Los recuadros indican pasos opcionales (`opt`), repetidos (`loop`) o detallados en otro diagrama (`ref`).

**Para explicarlo:** Claude espera tu visto bueno antes de buscar. Si quieres elegir los documentos, el programa se detiene, muestra la lista y continúa con el mismo comando. Al final, Claude lee solo la visión de conjunto del informe.

### 2b. Secuencia con la interfaz

![Secuencia con la interfaz](diagramas/2b-secuencia-interfaz.png)

**Qué muestra:** qué ocurre desde que se completa la ventana hasta que aparece el informe.

**Cómo leerlo:** como el anterior. `break` indica que el proceso se corta ahí.

**Para explicarlo:** el trabajo corre en un hilo aparte, así que la ventana no se congela y la tabla se llena artículo por artículo. Al pulsar "Detener" no se pierde lo leído: al iniciar la misma revisión, continúa.

### 3. Flujo de una revisión

![Flujo de una revisión](diagramas/3-flujo.png)

**Qué muestra:** el proceso completo de los modos parcial y completa, igual para la skill y la interfaz.

**Cómo leerlo:** por columnas, de izquierda a derecha. Los rombos son decisiones. La tercera columna se repite con cada artículo.

**Para explicarlo:** lo importante está en la tercera columna, donde se comprueba la cita de cada dato. Las cajas amarillas son los puntos en que se guarda el avance.

### 4. Componentes

![Componentes](diagramas/4-componentes.png)

**Qué muestra:** las partes del software y quién usa a quién.

**Cómo leerlo:** arriba están las formas de uso; en el centro, el motor; debajo, los módulos que hacen cada tarea. El recuadro morado es lo que está fuera de tu equipo.

**Para explicarlo:** el motor (`pipeline.py`) dirige y cada módulo tiene una sola tarea. Para agregar una fuente basta un conector nuevo en `sources/`. A las fuentes salen los términos de búsqueda y los DOI, no el análisis. Con la skill, Claude también recibe la conversación y la visión de conjunto del informe.

### 5. Revisión sistemática

![Revisión sistemática](diagramas/5-sistematica.png)

**Qué muestra:** el modo sistemática y sus tres pausas.

**Cómo leerlo:** de arriba abajo. A la izquierda lo que hace el programa; en azul, lo que decide la persona.

**Para explicarlo:** el modelo nunca decide qué entra. Cada registro descartado queda anotado con su etapa y su motivo, y de ahí salen los números del diagrama PRISMA.

### 6. Análisis de un investigador

![Análisis de un investigador](diagramas/6-investigador.png)

## Límites que conviene mencionar

- **"Cita localizada" no significa "correcto".** Significa que la frase existe en el documento. Revisa el original antes de citar.
- **Parcial y completa no son revisiones sistemáticas:** traen hasta 100 resultados por consulta y fuente.
- **La sistemática no cumple sola PRISMA:** un revisor, sin riesgo de sesgo, certeza, metaanálisis ni registro.
- **Artículos de pago:** sin versión abierta, solo se analiza el resumen. Puedes descargarlos con tu acceso institucional y agregarlos.
- **Limitaciones y trabajos futuros:** se extraen de lo que declaran los autores, pero puede colarse alguna frase que critica a otros métodos.
- **Versiones repetidas:** un preprint y su artículo publicado, con otro título y otro DOI, pueden aparecer como dos trabajos.

## Regenerar los diagramas

Si cambia el programa, edita `docs/diagramas/generar.py` y ejecuta desde la carpeta del proyecto:

```bash
env -u PYTHONPATH QT_QPA_PLATFORM=offscreen uv run --extra app python docs/diagramas/generar.py
```
