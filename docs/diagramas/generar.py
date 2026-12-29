"""Draw the seven diagrams of litreview as PNG, next to this file."""

import sys
from pathlib import Path

from lienzo import COLORS, PROBLEMS, Canvas, Sequence

HERE = Path(__file__).parent
USER, MODEL, NET, FILES = (COLORS[k][1] for k in ("usuario", "modelo", "internet", "archivo"))
GREEN = COLORS["programa"][1]


def use_cases_skill():
    """Draw what the user asks and what Claude does."""
    c = Canvas(1400, 970, "Casos de uso: revisión con la skill de Claude",
               "El usuario conversa y Claude maneja el programa")
    c.frame(230, 90, 930, 810, "Revisión literaria con la skill", "programa", fill="#FBFDFB")
    mine = [(170, "Pedir la revisión con una frase"), (260, "Aceptar o cambiar las palabras clave"),
            (350, "Elegir qué documentos se leen"), (440, "Preguntar por los resultados")]
    his = [(560, "Proponer palabras clave y filtros"), (655, "Lanzar litreview"),
           (750, "Mostrar la lista de documentos"), (845, "Resumir el resultado")]
    for y, _ in mine:
        c.line([(142, 300), (290, y)], USER)
    for y, _ in his:
        c.line([(142, 700), (290, y)], GREEN)
    engine = [(330, "Buscar en fuentes académicas"), (470, "Filtrar, leer y comprobar artículos"),
              (610, "Redactar informe y tabla")]
    for y, _ in engine:
        c.line([(571, 655), (790, y)], dashed=True, head="open")
    c.text(556, 508, 80, 20, "«include»", 13, italic=True)
    # The list is only shown when the user wants to choose
    c.line([(430, 719), (430, 687)], dashed=True, head="open")
    c.text(440, 693, 80, 20, "«extend»", 13, align="left", italic=True)
    c.line([(1070, 330), (1250, 330)], NET)
    c.line([(1070, 465), (1250, 345)], NET)
    c.line([(1070, 475), (1250, 600)], MODEL)
    c.line([(1070, 610), (1250, 610)], MODEL)
    for y, text in mine:
        c.oval(430, y, 284, 70, text, "usuario")
    for y, text in his:
        c.oval(430, y, 284, 62, text)
    for y, text in engine:
        c.oval(930, y, 284, 74, text)
    c.actor(120, 300, "Usuario")
    c.actor(120, 700, "Claude\n(skill)", "programa")
    c.actor(1275, 330, "Fuentes académicas", "internet")
    c.actor(1275, 610, "Ollama", "modelo")
    c.text(720, 760, 420, 90, "Claude no lee los artículos: solo lanza el programa y lee la visión de "
           "conjunto del informe. Así gasta pocos tokens.", 13, align="left", color="#5F6B7A", italic=True)
    c.legend(30, 930, ("usuario", "programa", "modelo", "internet"))
    c.save(HERE / "1a-casos-de-uso-skill.png")


def use_cases_window():
    """Draw what the user does in the window."""
    c = Canvas(1400, 1060, "Casos de uso: revisión con la interfaz",
               "El usuario controla cada opción desde la ventana")
    c.frame(230, 90, 930, 900, "Revisión literaria (ventana)", "programa", fill="#FBFDFB")
    rows = [160, 255, 350, 445, 540, 635, 730, 825, 920]
    mine = ["Escribir el tema * y elegir las fuentes *", "Elegir modo: parcial, completa o sistemática",
            "Definir palabras clave y filtros", "Agregar documentos propios", "Iniciar la revisión",
            "Revisar la lista antes de leer", "Detener y continuar después",
            "Consultar la tabla y el informe", "Abrir una revisión anterior"]
    side = {255: "Elegir el máximo (solo en completa)", 350: "Sugerir palabras clave",
            825: "Abrir el artículo o su DOI"}
    engine = [(475, "Buscar en fuentes académicas"), (585, "Filtrar, leer y comprobar artículos"),
              (695, "Redactar informe y tabla")]
    for y in rows:
        c.line([(142, 520), (290, y)], USER)
    for y in side:
        c.line([(790, y), (572, y)], dashed=True, head="open", label="«extend»", size=13)
    for y, _ in engine:
        c.line([(572, 540), (790, y)], dashed=True, head="open")
    c.text(590, 478, 90, 20, "«include»", 13, italic=True)
    c.line([(430, 600), (430, 576)], dashed=True, head="open")
    c.text(440, 577, 80, 20, "«extend»", 13, align="left", italic=True)
    c.line([(1070, 475), (1250, 475)], NET)
    c.line([(1070, 580), (1250, 488)], NET)
    c.line([(1070, 350), (1215, 350), (1215, 705), (1250, 705)], MODEL)
    c.line([(1070, 590), (1250, 700)], MODEL)
    c.line([(1070, 700), (1250, 712)], MODEL)
    for y, text in zip(rows, mine):
        c.oval(430, y, 284, 70, text, "usuario")
    for y, text in side.items():
        c.oval(930, y, 284, 70, text, "usuario" if y != 350 else "programa")
    for y, text in engine:
        c.oval(930, y, 284, 74, text)
    c.actor(120, 520, "Usuario")
    c.actor(1275, 475, "Fuentes académicas", "internet")
    c.actor(1275, 710, "Ollama", "modelo")
    c.text(240, 962, 900, 22, "* Obligatorio. Todo lo demás es opcional o ya trae un valor.", 13,
           align="left", color="#5F6B7A", italic=True)
    c.legend(30, 1022, ("usuario", "programa", "modelo", "internet"))
    c.save(HERE / "1b-casos-de-uso-interfaz.png")


ENGINE = [("m", "Motor", "pipeline.py", "programa"), ("f", "Fuentes", "11 buscadores", "internet"),
          ("o", "Ollama", "modelo local", "modelo"), ("a", "Archivos", "carpeta de la revisión", "archivo")]


def search_steps(s):
    """Add the shared search stage, whose detail is in the flow diagram."""
    s.open("ref", "Buscar y filtrar (detalle en el diagrama de flujo, columnas 1 y 2)", "m", "a")
    s.send("m", "o", "Pide consultas en español, inglés y portugués")
    s.send("m", "f", "Consulta en paralelo")
    s.send("f", "m", "Documentos encontrados", True)
    s.send("m", "o", "Pide una nota de 0 a 3 para cada documento")
    s.send("m", "a", "Guarda los relevantes en estado.json")
    s.close()


def reading_steps(s):
    """Add the shared reading of every paper."""
    s.send("m", "f", "Busca el texto abierto")
    s.send("m", "o", "Clasifica y extrae datos, cada uno con su cita")
    s.send("m", "m", "Comprueba que la cita exista")
    s.send("m", "a", "Guarda el documento y el avance")


def sequence_skill():
    """Conversation with Claude."""
    s = Sequence("Secuencia: revisión con la skill de Claude",
                 "La interacción es una conversación; el programa trabaja en segundo plano",
                 [("i", "Usuario", "", "usuario"), ("c", "Claude", "SKILL.md", "programa"),
                  ("r", "litreview", "cli.py", "programa"), *ENGINE])
    s.send("i", "c", "Pide la revisión con una frase")
    s.send("c", "i", "Propone palabras clave y filtros, todos opcionales", True)
    s.send("i", "c", "Acepta, cambia o dice «sin filtros»")
    s.send("c", "r", "litreview \"tema\" con las opciones, en segundo plano")
    s.send("r", "m", "Inicia la revisión")
    search_steps(s)
    s.open("opt", "Si el usuario quiere elegir los documentos (--vista-previa)", "i", "a")
    s.send("m", "r", "Entrega la lista y se detiene", True)
    s.send("r", "a", "Escribe candidatos.md")
    s.send("r", "c", "VISTA PREVIA: ruta", True)
    s.send("c", "i", "Muestra la lista numerada", True)
    s.send("i", "c", "«Quita el 1 y el 3»")
    s.send("c", "r", "Mismo comando, con\n--quitar 1,3")
    s.send("r", "m", "Continúa desde estado.json")
    s.close()
    s.open("loop", "Por cada artículo, hasta el máximo (columna 3 del flujo)", "m", "a")
    reading_steps(s)
    s.close()
    s.send("m", "o", "Redacta cada sección con los datos comprobados")
    s.send("m", "a", "Escribe informe.md, tabla.xlsx y referencias.bib")
    s.send("m", "r", "Carpeta terminada", True)
    s.send("r", "c", "LISTO: ruta", True)
    s.send("c", "a", "Lee solo la visión de conjunto del informe")
    s.send("c", "i", "Resume hallazgos con citas, avisos y rutas", True)
    s.draw(HERE / "2a-secuencia-skill.png")


def sequence_window():
    """Conversation with the window."""
    s = Sequence("Secuencia: revisión con la interfaz",
                 "La ventana responde siempre, porque el trabajo ocurre en un hilo aparte",
                 [("i", "Usuario", "", "usuario"), ("v", "Ventana", "app.py", "programa"),
                  ("h", "Hilo de trabajo", "Worker", "programa"), *ENGINE])
    s.open("opt", "Si pulsa «Sugerir»", "i", "o")
    s.send("i", "v", "Pide palabras clave")
    s.send("v", "o", "Pregunta por el tema, en otro hilo (Suggester)")
    s.send("o", "v", "Palabras en tres idiomas", True)
    s.send("v", "i", "Las muestra para editarlas", True)
    s.close()
    s.send("i", "v", "Completa tema\u00a0* y fuentes\u00a0*, y pulsa «Iniciar revisión»")
    s.open("break", "Si falta un campo obligatorio", "i", "v")
    s.send("v", "i", "Explica qué falta y no inicia", True)
    s.close()
    s.send("v", "h", "Inicia con las opciones elegidas")
    s.send("h", "m", "Inicia la revisión")
    search_steps(s)
    s.open("opt", "Si está marcada «Revisar la lista antes de leer»", "i", "m")
    s.send("m", "h", "Entrega la lista y espera", True)
    s.send("h", "v", "Lista de documentos", True)
    s.send("v", "i", "Abre la pestaña «Vista previa»", True)
    s.send("i", "v", "Desmarca y pulsa «Comenzar lectura»")
    s.send("v", "h", "Documentos quitados")
    s.send("h", "m", "Continúa")
    s.close()
    s.open("loop", "Por cada artículo, hasta el máximo (columna 3 del flujo)", "i", "a")
    reading_steps(s)
    s.send("m", "v", "Avance y datos del artículo, a través del hilo", True)
    s.send("v", "i", "Agrega la fila a la tabla", True)
    s.close()
    s.open("break", "Si pulsa «Detener», en cualquier momento", "i", "m")
    s.send("i", "v", "Detener")
    s.send("v", "m", "Pide parar al terminar el paso actual")
    s.send("m", "v", "Se detiene; el avance ya está en estado.json", True)
    s.send("v", "i", "Al iniciar lo mismo, continúa donde quedó", True)
    s.close()
    s.send("m", "o", "Redacta cada sección con los datos comprobados")
    s.send("m", "a", "Escribe informe.md, tabla.xlsx y referencias.bib")
    s.send("m", "v", "Revisión terminada, a través del hilo", True)
    s.send("v", "a", "Abre informe.md")
    s.send("v", "i", "Muestra el informe y activa los botones para abrir archivos", True)
    s.draw(HERE / "2b-secuencia-interfaz.png")


def flow():
    """Whole process, one column per stage."""
    c = Canvas(1900, 1230, "Flujo de una revisión",
               "Modos parcial y completa, iguales en la skill y la interfaz. Se lee por columnas")
    width, gap, left = 440, 20, 30
    middle = [left + width / 2 + i * (width + gap) for i in range(4)]
    for i, title in enumerate(("1. Buscar", "2. Filtrar", "3. Leer cada artículo", "4. Redactar y entregar")):
        c.frame(left + i * (width + gap), 88, width, 1080, title, "neutro", fill="#FCFCFD", size=17)

    def step(column, y, text, kind="programa", h=58, w=330, dx=0):
        x = middle[column] + dx
        c.box(x - w / 2, y, w, h, text, kind)

    def down(column, *spots, dx=0):
        for a, b in spots:
            c.line([(middle[column] + dx, a), (middle[column] + dx, b)], head="full")

    def join(column, bottom):
        """Go from the end of a column to the top of the next one."""
        x, edge = middle[column], left + (column + 1) * (width + gap) - gap / 2
        c.line([(x, bottom), (x, 1148), (edge, 1148), (edge, 128), (middle[column + 1], 128),
                (middle[column + 1], 146)], GREEN, head="full", width=2)

    # 1. Search
    x = middle[0]
    c.dot(x, 136)
    down(0, (146, 170), (238, 262), (372, 416), (484, 512), (580, 608), (676, 704), (762, 790))
    step(0, 170, "Tema, fuentes, modo y año.\nOpcional: palabras clave, filtros y documentos propios", "usuario", 68, 360)
    c.diamond(x, 317, 300, 110, "¿Hay una revisión igual sin terminar?")
    c.text(x + 8, 374, 40, 20, "No", 13, True, "left")
    c.line([(x + 150, 317), (x + 190, 317), (x + 190, 939), (x + 165, 939)], FILES, dashed=True, head="full")
    c.text(x + 146, 294, 36, 20, "Sí", 13, True)
    step(0, 416, "Ollama prepara consultas en español, inglés y portugués", "modelo", 68)
    step(0, 512, "Consulta en paralelo las fuentes elegidas (hasta 11)", "internet", 68)
    step(0, 608, "Une duplicados: mismo DOI o mismo título", h=68)
    step(0, 704, "Quita los anteriores al año pedido")
    step(0, 790, "Guarda en estado.json", "archivo", 44)
    c.box(x - 165, 902, 330, 74, "Continúa donde quedó", "archivo", 14,
          note="Cada paso se guarda, así que salta a la etapa pendiente")
    c.line([(x - 165, 812), (x - 195, 812), (x - 195, 1148), (x, 1148)], GREEN, width=2)
    join(0, 1148)

    # 2. Filter
    x = middle[1]
    down(1, (214, 238), (306, 330), (388, 412), (480, 524), (740, 764), (822, 842))
    step(1, 146, "Aplica tus filtros: «Excluir» en el título y «Debe mencionar»", h=68)
    step(1, 238, "Completa los resúmenes que faltan y repite el filtro", "internet", 68)
    step(1, 330, "Si el tema tiene un cultivo, quita los que no lo nombran")
    step(1, 412, "Ollama da una nota de 0 a 3; siguen los que tienen 2 o 3", "modelo", 68)
    c.diamond(x, 569, 220, 90, "¿Modo completa?")
    c.line([(x, 614), (x, 672)], head="full")
    c.text(x + 8, 616, 40, 20, "Sí", 13, True, "left")
    step(1, 672, "Agrega trabajos citados por varios relevantes y los filtra igual", "internet", 68)
    c.line([(x + 110, 569), (x + 195, 569), (x + 195, 793), (x + 165, 793)], head="full")
    c.text(x + 116, 547, 40, 20, "No", 13, True, "left")
    step(1, 764, "Ordena: los tuyos, la nota y tus palabras clave")
    c.diamond(x, 892, 250, 100, "¿Vista previa activada?")
    c.line([(x, 942), (x, 984)], head="full")
    c.text(x + 8, 946, 40, 20, "Sí", 13, True, "left")
    step(1, 984, "Quitas los que no quieras leer", "usuario")
    c.line([(x + 125, 892), (x + 195, 892), (x + 195, 1090), (x + 6, 1090)], head="full")
    c.text(x + 130, 870, 40, 20, "No", 13, True, "left")
    c.line([(x, 1042), (x, 1090)])
    join(1, 1090)

    # 3. Read
    x = middle[2]
    c.diamond(x, 208, 330, 124, "¿Quedan artículos y no se llegó al máximo? (10 en parcial; en completa, el tuyo o todos)", 12)
    down(2, (270, 300), (368, 392), (502, 526), (594, 616), (684, 704), (1014, 1040))
    c.text(x + 8, 273, 40, 20, "Sí", 13, True, "left")
    step(2, 300, "Busca el texto abierto; si no hay, usa el resumen", "internet", 68)
    c.diamond(x, 447, 310, 110, "¿Sirve? No retractado, no repetido, con texto y cumple tus filtros", 12)
    c.text(x + 8, 506, 40, 20, "Sí", 13, True, "left")
    step(2, 526, "Ollama lo clasifica: estudio o review; si no es ninguno, queda fuera", "modelo", 68)
    step(2, 616, "Ollama extrae los datos, cada uno con su cita textual", "modelo", 68)
    c.diamond(x, 759, 300, 110, "¿La cita y sus cifras están en el documento?")
    c.line([(x - 150, 759), (x - 166, 759), (x - 166, 836), (x - 100, 836), (x - 100, 846)], head="full")
    c.line([(x + 150, 759), (x + 166, 759), (x + 166, 836), (x + 100, 836), (x + 100, 846)], head="full")
    c.text(x - 180, 738, 30, 20, "Sí", 13, True)
    c.text(x + 150, 738, 34, 20, "No", 13, True)
    step(2, 846, "Cita localizada", h=44, w=170, dx=-100)
    step(2, 846, "Sin verificar", "neutro", 44, 170, 100)
    c.line([(x - 100, 890), (x - 100, 908), (x, 908), (x, 926)], head="full")
    c.line([(x + 100, 890), (x + 100, 908), (x, 908)])
    step(2, 926, "Reúne limitaciones y trabajos futuros, solo los que declaran los autores", "modelo", 88, 300)
    step(2, 1040, "Guarda el documento abierto y el avance", "archivo", 58)
    # Back to the top of the loop
    c.line([(x - 165, 1069), (x - 203, 1069), (x - 203, 208), (x - 165, 208)], head="full")
    c.text(x + 158, 425, 34, 20, "No", 13, True)
    c.line([(x + 155, 447), (x + 203, 447), (x + 203, 1120), (x - 203, 1120), (x - 203, 1069)])
    c.text(x - 150, 1122, 320, 22, "Si no sirve, lo anota en «No incluidos» con el motivo", 12, color="#5F6B7A")
    edge = left + 3 * (width + gap) - gap / 2
    c.line([(x + 165, 208), (edge, 208), (edge, 128), (middle[3], 128), (middle[3], 146)], GREEN,
           head="full", width=2)
    c.text(x + 166, 186, 40, 20, "No", 13, True, "left")

    # 4. Write
    x = middle[3]
    down(3, (214, 244), (332, 362), (430, 460), (528, 558), (626, 656), (820, 862))
    step(3, 146, "Agrupa los estudios por línea de investigación", "modelo", 68)
    step(3, 244, "Ollama redacta cada sección solo con los datos de cita localizada", "modelo", 88)
    step(3, 362, "Quita las frases con citas o cifras que no coinciden", h=68)
    step(3, 460, "Analiza los reviews en una sección aparte", "modelo", 68)
    step(3, 558, "Guarda cada sección en estado.json", "archivo", 68)
    c.box(x - 165, 656, 330, 164, "Entrega", "archivo", 15,
          note="informe.md: análisis y fichas\ntabla.xlsx: comparación con DOI\nreferencias.bib: para Zotero o LaTeX\narticulos/: documentos abiertos")
    c.dot(x, 878, final=True)
    c.legend(30, 1192)
    c.save(HERE / "3-flujo.png")


def systematic_flow():
    """Systematic mode: what the program does and what the person decides."""
    c = Canvas(1200, 1010, "Revisión sistemática (PRISMA 2020)",
               "El programa se detiene tres veces; repetir el mismo comando continúa")
    left, right = 320, 880
    steps = [
        (110, left, "Ollama propone la pregunta, los criterios y las cadenas", "modelo"),
        (200, right, "1. Corriges y apruebas protocolo.md", "usuario"),
        (290, left, "Busca todo con cada cadena, une duplicados y aplica los años", "internet"),
        (380, left, "Ollama sugiere incluir, excluir o duda por título y resumen", "modelo"),
        (470, right, "2. Decides cada registro en cribado.xlsx", "usuario"),
        (560, left, "Descarga los textos completos abiertos", "internet"),
        (650, left, "Ollama sugiere una decisión por cada texto", "modelo"),
        (740, right, "3. Decides en elegibilidad.xlsx y agregas tus PDF", "usuario"),
        (830, left, "Extrae datos de los incluidos y redacta", "modelo"),
        (920, left, "informe.md, tabla.xlsx, prisma.svg y registros.csv", "archivo"),
    ]
    for y, x, text, kind in steps:
        c.box(x - 220, y, 440, 62, text, kind, 15)
    for (y, x, *_), (next_y, next_x, *_) in zip(steps, steps[1:]):
        if x == next_x:
            c.line([(x, y + 62), (x, next_y)], head="full")
        elif next_x > x:
            c.line([(x + 220, y + 31), (next_x, y + 31), (next_x, next_y)], head="full")
        else:
            c.line([(x, y + 62), (x, next_y + 31), (next_x + 220, next_y + 31)], head="full")
    c.legend(30, 992, ("usuario", "modelo", "internet", "archivo"))
    c.save(HERE / "5-sistematica.png")


def author_flow():
    """Analysis of one researcher."""
    c = Canvas(900, 830, "Análisis de un investigador",
               "Los datos salen de OpenAlex y ORCID; repetir el mismo análisis lo continúa")
    steps = [
        (110, "Escribes el nombre y, si lo sabes, el ORCID", "usuario"),
        (200, "OpenAlex y ORCID listan quiénes pueden ser", "internet"),
        (290, "Eliges cuál es, y palabras clave, año y máximo", "usuario"),
        (380, "Descarga sus publicaciones y une versiones repetidas", "internet"),
        (470, "Ollama resume cada publicación y a qué se dedica", "modelo"),
        (560, "Descarga las obras citadas y cuenta primeros autores", "internet"),
        (650, "Ordena revistas y describe las 10 primeras", "internet"),
        (740, "informe.md y tabla.xlsx", "archivo"),
    ]
    for y, text, kind in steps:
        c.box(230, y, 440, 62, text, kind, 15)
    for (y, *_), (next_y, *_) in zip(steps, steps[1:]):
        c.line([(450, y + 62), (450, next_y)], head="full")
    c.legend(30, 815, ("usuario", "modelo", "internet", "archivo"))
    c.save(HERE / "6-investigador.png")


def components():
    """Parts of the software and what each one talks to."""
    c = Canvas(1640, 1120, "Componentes: cómo está organizado el software",
               "Las dos formas de uso comparten el mismo motor. Las flechas indican quién usa a quién")
    c.frame(30, 90, 1580, 780, "En tu computadora", "neutro", fill="#FCFCFD", size=16)
    c.frame(60, 130, 1520, 150, "Formas de uso", "usuario", fill="#F7FBFF")
    c.box(110, 172, 280, 84, "Skills de Claude", "programa", 15, note="SKILL.md: lanzan los comandos. Claude funciona en internet")
    c.box(560, 172, 280, 84, "Comandos", "programa", 15, note="cli.py: litreview. author.py: litreview-autor")
    c.box(1010, 172, 280, 84, "Interfaz", "programa", 15, note="app.py y app_author.py: ventana (Qt)")
    c.line([(390, 214), (560, 214)], head="open", label="ejecuta", size=13)
    c.box(560, 330, 520, 78, "Motor de la revisión", "programa", 17,
          note="pipeline.py y systematic.py; author.py: análisis de un investigador")
    c.line([(700, 256), (700, 330)], head="open")
    c.line([(1080, 256), (1080, 300), (960, 300), (960, 330)], head="open")
    c.box(110, 330, 260, 78, "Configuración", "programa", 15, note="config.py: claves, modelo y carpeta")
    c.line([(560, 369), (370, 369)], head="open")

    c.frame(60, 460, 1520, 160, "Módulos", "programa", fill="#FAFDFB")
    modules = [("Documentos propios", "userinput.py: PDF, BIB, RIS, CSV y enlaces"),
               ("Buscadores", "sources/: un conector por fuente"),
               ("Texto completo", "fulltext.py: busca y lee la versión abierta"),
               ("Duplicados", "dedupe.py: DOI, título y texto"),
               ("Análisis", "analyze.py: filtros, extracción y citas"),
               ("Redacción", "synthesize.py: secciones con citas"),
               ("Exportación", "report.py: informe, tabla y BibTeX")]
    xs = [84 + i * 212 for i in range(7)]
    c.line([(820, 408), (820, 440)])
    c.line([(xs[0] + 98, 440), (xs[6] + 98, 440)])
    for x, (name, note) in zip(xs, modules):
        c.line([(x + 98, 440), (x + 98, 500)], head="open")
        c.box(x, 500, 196, 100, name, "programa", 14, note=note)

    c.box(932, 680, 408, 70, "Conexión con el modelo", "programa", 15, note="ollama.py: preguntas con formato fijo y reintentos")
    c.line([(xs[4] + 98, 600), (xs[4] + 98, 680)], head="open")
    c.line([(xs[5] + 98, 600), (xs[5] + 98, 680)], head="open")
    c.box(932, 786, 408, 62, "Ollama", "modelo", 16, note="glm-4.7-flash en tu tarjeta gráfica")
    c.line([(1136, 750), (1136, 786)], head="open")
    c.box(1372, 680, 208, 168, "Carpeta de la revisión", "archivo", 14,
          note="estado.json\ninforme.md\ntabla.xlsx\nreferencias.bib\narticulos/")
    c.line([(xs[6] + 98, 600), (xs[6] + 98, 680)], head="open")
    c.line([(1080, 369), (1594, 369), (1594, 764), (1580, 764)], FILES, head="open",
           label="guarda el avance", at=(1340, 369), size=13)
    c.box(84, 680, 300, 70, "Claves y ajustes", "archivo", 15, note="~/.config/litreview/.env")
    c.line([(110, 380), (44, 380), (44, 715), (84, 715)], FILES, head="open")

    c.frame(30, 900, 1580, 150, "Internet", "internet", fill="#FDFAFE", size=16)
    c.box(110, 942, 760, 88, "Fuentes académicas", "internet", 15,
          note="OpenAlex, Scopus, Crossref, PubMed, DOAJ, Semantic Scholar, arXiv, LA Referencia, "
               "Repositorio ESPOL, Revista Tecnológica ESPOL; AmeliCA, Redalyc y SciELO")
    c.box(930, 942, 410, 88, "Versiones abiertas de los artículos", "internet", 15, note="PDF y páginas web")
    c.line([(xs[1] + 60, 600), (xs[1] + 60, 660), (430, 660), (430, 942)], NET, head="open")
    c.line([(xs[2] + 98, 600), (xs[2] + 98, 890), (1000, 890), (1000, 942)], NET, head="open")
    c.text(440, 780, 170, 60, "Salen los términos de búsqueda y los DOI, no el análisis", 12, align="left", color=NET, italic=True)
    c.text(640, 690, 250, 130, "models.py define el artículo (Paper) y lo comparten todos. Se omiten "
           "usos menores, como que «Documentos propios» consulta un DOI en OpenAlex.", 12,
           align="left", color="#5F6B7A", italic=True)
    c.legend(30, 1080)
    c.save(HERE / "4-componentes.png")


def main() -> int:
    """Draw everything; fail if some text does not fit."""
    for draw in (use_cases_skill, use_cases_window, sequence_skill, sequence_window, flow, systematic_flow,
                 author_flow, components):
        draw()
    for problem in PROBLEMS:
        print("REVISAR:", problem)
    return 1 if PROBLEMS else 0


if __name__ == "__main__":
    sys.exit(main())
