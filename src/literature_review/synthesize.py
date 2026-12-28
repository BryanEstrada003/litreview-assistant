"""Write the overall analysis from the verified fields only."""

import re
from typing import Callable

from literature_review.analyze import (
    MISSING,
    REVIEW,
    REVIEW_FIELDS,
    STATED,
    STUDY_FIELDS,
    UNVERIFIED,
    VERIFIED,
    numbers,
)
from literature_review.models import BadAnswer, fold, split_name
from literature_review.ollama import Ollama

MAX_PROMPT = 65_000
MAX_CARDS = 25  # a longer list is written in parts, or the model skips papers
MAX_STATED_CARDS = 12  # these answers are lists, longer than prose
MAX_POINTS = 40
ASSIGN = 10
MIN_GROUP = 3
OTHERS = "Otros estudios"
ALONE = (
    "Solo hay una ficha. Describe ese único documento en 80 a 150 palabras, sin compararlo con "
    "otros ni mencionar otros estudios o revisiones."
)
# Lists of statements are passed whole: a cut one would end up as half a sentence
MAX_STATED = 4000
CITATION = re.compile(r"\[\d+(?:\s*(?:[,;y–-]|\s)\s*\d+)*\]")
# "Mora et al. (2020)" or "Paz y Ruiz (2018)"; the year may follow the names later
AUTHOR = re.compile(r"([A-ZÁÉÍÓÚÑ][\w'’-]+)(?: et al\.?| [ye] [A-ZÁÉÍÓÚÑ][\w'’-]+)?,? \((?:19|20)\d\d\)")
EMPTY_RANGE = re.compile(r"entre (?:el |la |los )?(\d[\d.,]*)\s?%? y (?:el |la |los )?\1(?![\d.,]*\d)")
STUDY_SECTIONS = (
    (
        "Panorama general",
        ("objetivo_o_problema", "tipo_de_muestra", "resultados_clave"),
        "Describe qué problemas se estudian, en qué cultivos, materiales y lugares, y agrupa los "
        "estudios por línea de investigación.",
    ),
    (
        "Datos, equipos y métodos",
        ("tipo_de_dato", "equipo_usado", "adquisicion_de_datos", "preprocesamiento", "metodologia"),
        "Compara los tipos de dato, equipos, formas de adquisición, preprocesamiento y métodos. "
        "Señala qué es común, qué es distinto y qué consecuencias tiene para comparar estudios.",
    ),
    (
        "Coincidencias y contradicciones",
        ("objetivo_o_problema", "metodologia", "resultados_clave"),
        "Contrasta los resultados con sus cifras. Indica en qué coinciden y en qué difieren. Si "
        "las cifras no son comparables porque cambian los datos o las métricas, dilo.",
    ),
    (
        "Limitaciones reportadas por los autores",
        ("limitaciones",),
        "Sintetiza las limitaciones que declaran los autores, agrupando las que sean del mismo tipo "
        "(datos, equipo, condiciones de campo, modelo...).",
    ),
    (
        "Trabajos futuros propuestos por los autores",
        ("trabajos_futuros",),
        "Sintetiza los trabajos futuros que proponen los autores, agrupando los que sean del mismo "
        "tipo.",
    ),
)


def cite(record: dict) -> str:
    """Return 'Surname et al. (year)'."""
    paper = record["paper"]
    names = [split_name(a)[0] for a in paper["authors"] if a.strip()]
    who = names[0] if names else "Autor no indicado"
    who += " et al." if len(names) > 2 else f" y {names[1]}" if len(names) == 2 else ""
    return f"{who} ({paper['year'] or 's. f.'})"


def _cards(records: list[dict], names, labels) -> dict[int, str]:
    cards = {}
    for record in records:
        lines = [f"[{record['n']}] {cite(record)}. {record['paper']['title']}"]
        for name in names:
            row = record["fields"].get(name)
            if row and row["estado"] == VERIFIED:
                lines.append(f"- {labels[name][0]}: {row['valor'][: MAX_STATED if name in STATED else 600]}")
        if len(lines) > 1:
            cards[record["n"]] = "\n".join(lines)
    return cards


def split_cards(cards: dict[int, str], most: int = MAX_CARDS) -> list[dict[int, str]]:
    """Share the cards among even groups that fit in one prompt, leaving none out."""
    numbers_, parts = list(cards), max(1, -(-len(cards) // most))
    while True:
        size, extra = divmod(len(numbers_), parts)
        groups, start = [], 0
        for i in range(parts):
            end = start + size + (i < extra)
            groups.append({n: cards[n] for n in numbers_[start:end]})
            start = end
        fits = all(sum(len(c) + 2 for c in g.values()) <= MAX_PROMPT for g in groups)
        if fits or parts >= len(numbers_):
            return groups
        parts += 1


def ground(text: str, cards: dict[int, str], strict: bool = False) -> tuple[str, int]:
    """Drop sentences whose references or figures are not in the cards; count them.

    A model asked to compare may invent other studies, so every sentence is checked
    against the cards it cites, or against all of them when it cites none. In strict mode
    a sentence without a citation is dropped too.
    """
    dropped = 0
    blocks = []
    for block in re.split(r"\n\s*\n", text.strip()):
        kept = []
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÑ¿¡«\"])", " ".join(block.split())):
            cited = {int(n) for m in CITATION.findall(sentence) for n in re.findall(r"\d+", m)}
            valid = cited & cards.keys()
            source = " ".join(cards[n] for n in (valid or cards))
            figures = {n for n in numbers(CITATION.sub("", sentence)) if len(n) > 1}
            # A result credited to the authors of another paper is worse than no sentence
            people = " ".join(cards[n].split("\n")[0] for n in (valid or cards))
            strangers = [a for a in AUTHOR.findall(sentence) if fold(a) not in fold(people)]
            if (
                ((cited or strict) and not valid)
                or figures - numbers(source)
                or strangers
                or EMPTY_RANGE.search(sentence)
            ):
                dropped += 1
                continue
            kept.append(CITATION.sub(lambda m: _repair(m.group(0), valid), sentence))
        if kept:
            block = " ".join(kept)
            if len(block) > 200 and not CITATION.search(block):
                block += " *(párrafo sin cita: interpretación del modelo)*"
            blocks.append(block)
    return "\n\n".join(blocks), dropped


def _repair(reference: str, valid: set[int]) -> str:
    kept = sorted({int(n) for n in re.findall(r"\d+", reference)} & valid)
    return f"[{', '.join(map(str, kept))}]" if kept else ""


def sort_by_theme(
    llm: Ollama, topic: str, lines: list[str], most: int, tick, what: str
) -> list[tuple[str, list[int]]]:
    """Share numbered lines among themes the model proposes; every line ends up in one."""
    schema = {
        "type": "object",
        "properties": {"temas": {"type": "array", "items": {"type": "string", "maxLength": 80},
                                 "minItems": 2, "maxItems": most}},
        "required": ["temas"],
    }
    room = max(60, MAX_PROMPT // max(len(lines), 1) - 2)
    tick()
    try:
        names = llm.chat(
            f"Organizas {what} de una revisión literaria. Propón de 2 a {most} temas que los "
            "repartan bien: distintos entre sí, concretos y con nombres breves en español. Evita "
            "temas que sirvan para casi todos.",
            f"TEMA DE LA REVISIÓN: {topic}\n\n" + "\n".join(f"- {x[: min(room, 200)]}" for x in lines),
            schema,
        )["temas"]
    except BadAnswer:
        return [(OTHERS, list(range(len(lines))))]
    names = list(dict.fromkeys(n.strip().rstrip(".:") for n in names if n.strip()))
    home: dict[int, int] = {}
    menu = "\n".join(f"tema {i}: {name}" for i, name in enumerate(names))
    for start in range(0, len(lines), ASSIGN):
        batch = lines[start : start + ASSIGN]
        row = {
            "type": "object",
            "properties": {"id": {"type": "integer"},
                           "tema": {"type": "integer", "enum": list(range(len(names)))}},
            "required": ["id", "tema"],
        }
        tick()
        try:
            rows = llm.chat(
                f"Asignas cada elemento ({what}) al tema que mejor le corresponde.",
                f"TEMAS:\n{menu}\n\nELEMENTOS:\n"
                + "\n".join(f"id {i}: {x[:300]}" for i, x in enumerate(batch)),
                {
                    "type": "object",
                    "properties": {"items": {"type": "array", "items": row,
                                             "minItems": len(batch), "maxItems": len(batch)}},
                    "required": ["items"],
                },
                800,
            )["items"]
        except BadAnswer:
            rows = []
        for item in rows:
            if 0 <= item["id"] < len(batch):
                home.setdefault(start + item["id"], item["tema"])
    groups = [(name, [i for i in range(len(lines)) if home.get(i) == k])
              for k, name in enumerate(names)]
    groups.sort(key=lambda g: -len(g[1]))
    rest = [i for i in range(len(lines)) if i not in home]
    return [g for g in groups if g[1]] + ([(OTHERS, rest)] if rest else [])


def group_papers(llm: Ollama, topic: str, records: list[dict], tick=lambda: None) -> list[list]:
    """Return [[theme, record numbers]] when there are too many papers for one text."""
    result: list[list] = []
    for wanted in (False, True):
        chosen = [r for r in records if (r["kind"] == REVIEW) == wanted]
        if len(chosen) <= MAX_CARDS:
            continue

        def describe(record):
            aim = record["fields"].get("objetivo_o_problema") or record["fields"].get("alcance")
            how = record["fields"].get("metodologia")
            texts = [x["valor"] for x in (aim, how) if x and x["estado"] == VERIFIED]
            return ". ".join([record["paper"]["title"][:140], *(x[:100] for x in texts)])

        what = "los artículos, por línea de investigación o método,"
        groups = sort_by_theme(llm, topic, [describe(r) for r in chosen], 8, tick, what)
        small: list[dict] = []
        for name, members in groups:
            papers = [chosen[i] for i in members]
            if len(papers) < MIN_GROUP:
                small += papers
            elif len(papers) <= MAX_CARDS:
                result.append([name, [r["n"] for r in papers]])
            else:
                parts = sort_by_theme(llm, f"{topic}. Apartado: {name}",
                                      [describe(r) for r in papers], 6, tick, what)
                for part, inner in parts:
                    if len(inner) < MIN_GROUP:
                        small += [papers[i] for i in inner]
                    else:
                        title = f"{name}: {part[0].lower() + part[1:]}" if part != OTHERS else name
                        result.append([title, [papers[i]["n"] for i in inner]])
        if small:
            result.append([OTHERS, [r["n"] for r in small]])
    return result


def write_section(
    llm: Ollama, topic: str, records: list[dict], names, labels, task: str,
    tick: Callable[[], None] = lambda: None, groups: list[list] | None = None,
) -> tuple[str, int]:
    """Write one section grounded on the numbered cards; return it and the dropped count.

    Long reviews get one subsection per theme (groups) and an overview. tick is called
    before every question to the model, so the caller can show progress or stop.
    """
    cards = _cards(records, names, labels)
    stated = set(names) <= STATED.keys()
    if not cards:
        if stated:
            return "_Ninguno de los documentos leídos lo declara._", 0
        return "_No hay datos respaldados suficientes para esta sección._", 0
    if stated:
        return _write_stated(llm, topic, cards, task, tick)
    failed = "_El texto generado no superó la comprobación de citas y cifras._"
    if len(cards) <= MAX_CARDS and len(split_cards(cards)) == 1:
        tick()
        if len(cards) == 1:
            task = ALONE
        else:
            task += (
                " Escribe de 200 a 400 palabras y compara estudios en lugar de resumirlos uno a uno."
            )
        text, dropped = _write_part(llm, topic, cards, task)
        return text or failed, dropped
    themes = [(name, {n: cards[n] for n in members if n in cards}) for name, members in groups or []]
    placed = {n for _, part in themes for n in part}
    themes.append((OTHERS, {n: card for n, card in cards.items() if n not in placed}))
    blocks, texts, dropped = [], [], 0
    for name, part in themes:
        if not part:
            continue
        written = []
        for piece in split_cards(part):
            tick()
            text, lost = _write_part(
                llm, topic, piece,
                ALONE if len(piece) == 1 else f"{task} Este subapartado trata solo de: {name}. Empieza directamente por los "
                "hallazgos, sin presentar el tema general ni hablar de su importancia. Compara los "
                "estudios entre sí y cita todas las fichas. Escribe de 120 a 350 palabras.",
            )
            dropped += lost
            written += [text] if text else []
        text = "\n\n".join(written)
        missing = sorted(part.keys() - _cited(text))
        if missing:
            listed = ", ".join(map(str, missing))
            text += f"\n\nOtros trabajos de este grupo, descritos en sus fichas: [{listed}]."
        texts += [f"{name}:\n{' '.join(written)}"] if written else []
        blocks.append(f"### {name}\n\n{text.strip()}")
    if not texts:
        return failed, dropped
    tick()
    overview, lost = _overview(llm, topic, cards, texts, task)
    return "\n\n".join([overview, *blocks] if overview else blocks), dropped + lost


def _cited(text: str) -> set[int]:
    return {int(n) for m in CITATION.findall(text) for n in re.findall(r"\d+", m)}


def _overview(llm: Ollama, topic: str, cards, texts: list[str], task: str) -> tuple[str, int]:
    """Open a long section with what its subsections have in common."""
    body = "\n\n".join(text[: MAX_PROMPT // len(texts)] for text in texts)
    text = llm.chat(
        "Escribes, en español, la visión de conjunto que abre una sección larga de una revisión "
        "literaria académica. Recibes sus subapartados ya escritos. Di qué tienen en común, en qué "
        "difieren y qué domina, con pocos ejemplos. No resumas los subapartados uno por uno ni "
        "copies sus frases, y no los nombres ni digas 'subapartado' o 'grupo'. Cada afirmación lleva al final sus citas [n] o [n, m], y las cifras se "
        "copian sin cambios. No añadas datos ni citas que no estén en el texto. Uno o dos párrafos, "
        "150 a 250 palabras en total, sin títulos.",
        f"TEMA: {topic}\n\nTAREA DE LA SECCIÓN: {task}\n\nSUBAPARTADOS:\n{body}",
        max_tokens=900,
    )
    return ground(re.sub(r"(?m)^#+\s.*\n?", "", text), cards)


def _write_part(llm: Ollama, topic: str, cards: dict[int, str], task: str) -> tuple[str, int]:
    """Write about the cards that fit in one prompt."""
    text = llm.chat(
        "Redactas una sección de una revisión literaria académica en español. Usa únicamente las "
        f"fichas numeradas: hay {len(cards)} y no existe ningún otro estudio. Cada afirmación lleva "
        "al final su cita con el formato [n] o [n, m]. Incluye cifras, copiadas tal como aparecen. "
        "No inventes datos, autores, periodos ni números de ficha. Las fichas son un extracto: si "
        "un dato no está en ellas, no afirmes que el estudio no lo reporta. No mezcles datos de dos "
        "fichas en una frase con 'respectivamente'. Escribe en párrafos, sin títulos ni lista de "
        "referencias.",
        f"TEMA: {topic}\n\nTAREA: {task}\n\nFICHAS:\n" + "\n\n".join(cards.values())[:MAX_PROMPT],
        max_tokens=1800,
    )
    return ground(re.sub(r"(?m)^#+\s.*\n?", "", text), cards)


def _write_stated(llm: Ollama, topic: str, cards, task: str, tick) -> tuple[str, int]:
    """Group by theme what the authors declare, with every point tied to its papers."""
    themes, seen, dropped = [], set(), 0
    pending = [(group, True) for group in split_cards(cards, MAX_STATED_CARDS)]
    rounds = 0
    while pending:
        group, again = pending.pop(0)
        tick()
        try:
            found, lost = _stated_points(llm, topic, group, task, seen)
        except BadAnswer:  # usually an answer that was too long
            if len(group) == 1:
                raise
            pending = [(half, again) for half in _halves(group)] + pending
            continue
        rounds += 1
        themes += found
        dropped += lost
        cited = set().union(*(numbers_ for _, points in found for _, numbers_ in points))
        skipped = {n: card for n, card in group.items() if n not in cited}
        if skipped and again:
            pending.insert(0, (skipped, False))
    if rounds > 1:
        points = [point for _, found in themes for point in found]
        themes = [
            (name if name != OTHERS else "Otros", _join_points(llm, cards, [points[i] for i in ids], tick))
            for name, ids in sort_by_theme(
                llm, topic, [text for text, _ in points], 7, tick, "lo que declaran los autores,"
            )
        ]
    lines = []
    for name, points in themes:
        lines += [f"- **{name}**", *(f"  - {_point(text, cited)}" for text, cited in points)]
    return "\n".join(lines) or "_El texto generado no superó la comprobación._", dropped


def _halves(cards: dict[int, str]) -> list[dict[int, str]]:
    middle, rows = len(cards) // 2, list(cards.items())
    return [dict(rows[:middle]), dict(rows[middle:])]


def _point(text: str, cited) -> str:
    return f"{text} [{', '.join(str(n) for n in sorted(cited))}]."


def _join_points(llm: Ollama, cards, points: list[tuple], tick) -> list[tuple]:
    """Unite the points that say the same; a point the model leaves out stays as it was."""
    if len(points) < 3:
        return points
    row = {
        "type": "object",
        "properties": {
            "texto": {"type": "string"},
            "ids": {"type": "array", "items": {"type": "integer"}, "minItems": 2},
        },
        "required": ["texto", "ids"],
    }
    schema = {
        "type": "object",
        "properties": {"repetidos": {"type": "array", "items": row}},
        "required": ["repetidos"],
    }
    result = []
    for start in range(0, len(points), MAX_POINTS):
        batch = points[start : start + MAX_POINTS]
        tick()
        try:
            answer = llm.chat(
                "Recibes frases numeradas que declaran autores distintos. Busca las que dicen lo "
                "mismo, aunque sea con otras palabras, y para cada conjunto escribe una frase breve "
                "y fiel que sea cierta para todas, con sus ids. No unas frases que solo comparten el "
                "tema. Si ninguna se "
                "repite, devuelve la lista vacía.",
                "\n".join(f"id {i}: {text}" for i, (text, _) in enumerate(batch)),
                schema,
            )["repetidos"]
        except BadAnswer:
            answer = []
        used: set[int] = set()
        for item in answer:
            ids = {i for i in item["ids"] if 0 <= i < len(batch)} - used
            words = " ".join(CITATION.sub("", item["texto"]).split()).rstrip(". ")
            cited = set().union(*(batch[i][1] for i in ids))
            if len(ids) < 2 or not words or not ground(_point(words, cited), cards, strict=True)[0]:
                continue
            used |= ids
            result.append((words, cited))
        result += [point for i, point in enumerate(batch) if i not in used]
    return sorted(result, key=lambda point: -len(point[1]))


def _stated_points(llm: Ollama, topic: str, cards, task: str, seen: set) -> tuple[list, int]:
    """Return [(theme, [(statement, cited cards)])] for the cards that fit in one prompt."""
    point = {
        "type": "object",
        "properties": {
            "texto": {"type": "string"},
            "fichas": {"type": "array", "items": {"type": "integer"}, "minItems": 1, "maxItems": 10},
        },
        "required": ["texto", "fichas"],
    }
    group = {
        "type": "object",
        "properties": {
            "tema": {"type": "string"},
            "puntos": {"type": "array", "items": point, "minItems": 1, "maxItems": 6},
        },
        "required": ["tema", "puntos"],
    }
    schema = {
        "type": "object",
        "properties": {"grupos": {"type": "array", "items": group, "minItems": 1, "maxItems": 6}},
        "required": ["grupos"],
    }
    answer = llm.chat(
        "Reúnes y resumes en español lo que declaran los autores de varios artículos, según las "
        "fichas numeradas. No analizas, no valoras, no deduces vacíos ni añades conclusiones. "
        "Agrupa por tema. Cada punto es una frase breve y fiel, con los números de las fichas que "
        "lo dicen; si varias dicen lo mismo, júntalas en un solo punto. No repitas puntos y no "
        "omitas ninguna ficha. Cada punto debe entenderse por sí solo: nombra el dato, modelo o "
        "condición de que habla.",
        f"TEMA: {topic}\n\nTAREA: {task}\n\nFICHAS:\n" + "\n\n".join(cards.values())[:MAX_PROMPT],
        schema,
    )
    themes, dropped = [], 0
    for item in answer["grupos"]:
        points = []
        for row in item["puntos"]:
            words = " ".join(CITATION.sub("", row["texto"]).split()).rstrip(". ")
            if not words or words.lower() in seen:
                continue
            seen.add(words.lower())
            cited = set(row["fichas"])
            text, lost = ground(_point(words, cited), cards, strict=True)
            dropped += lost
            if text:
                points.append((words, cited & cards.keys()))
        if points:
            themes.append((item["tema"].strip().rstrip(":."), points))
    return themes, dropped


def data_section(records: list[dict]) -> str:
    """State which studies share data or code, straight from the table."""
    groups: dict[str, list[str]] = {VERIFIED: [], UNVERIFIED: [], MISSING: []}
    for record in records:
        row = record["fields"].get("datos_o_codigo_publico")
        if row:
            groups[row["estado"]].append(str(record["n"]))
    lines = []
    for status, text in (
        (VERIFIED, "Indican datos o código disponibles, o a pedido"),
        (UNVERIFIED, "Mencionan enlaces que conviene comprobar"),
        (MISSING, "Sin información en el texto leído"),
    ):
        if groups[status]:
            lines.append(f"- {text}: [{', '.join(groups[status])}]")
    return "\n".join(lines)


def sections(records: list[dict]) -> list[tuple[str, list[dict], tuple, dict, str]]:
    """List the sections that this set of records needs."""
    studies = [r for r in records if r["kind"] != REVIEW]
    reviews = [r for r in records if r["kind"] == REVIEW]
    plan = [(t, studies, names, STUDY_FIELDS, task) for t, names, task in STUDY_SECTIONS if studies]
    if reviews:
        plan.append(
            (
                "Análisis de las revisiones existentes",
                reviews,
                tuple(REVIEW_FIELDS),
                REVIEW_FIELDS,
                "Analiza las revisiones publicadas: alcance, periodo, hallazgos, vacíos que señalan "
                "y qué cubre cada una que las otras no.",
            )
        )
    return plan
