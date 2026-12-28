"""Export a finished review to Markdown, Excel and BibTeX."""

import re
from collections import Counter
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill

from literature_review.analyze import (
    MISSING,
    REVIEW,
    REVIEW_FIELDS,
    STUDY_FIELDS,
    UNVERIFIED,
    VERIFIED,
    shown,
)
from literature_review.models import Paper, fold, split_name
from literature_review.synthesize import cite

FLAG = "⚠ sin verificar"
HEAD = PatternFill("solid", fgColor="1F4E5F")
DOUBT = PatternFill("solid", fgColor="FFF2CC")


def _fields(record: dict) -> dict:
    return REVIEW_FIELDS if record["kind"] == REVIEW else STUDY_FIELDS


def _sheet(book: Workbook, title: str, headers: list[str], widths: list[int]):
    sheet = book.create_sheet(title)
    sheet.append(headers)
    for cell, width in zip(sheet[1], widths):
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), HEAD
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        sheet.column_dimensions[cell.column_letter].width = width
    sheet.freeze_panes = "A2"
    return sheet


def _append(sheet, values: list) -> list:
    """Add a row as plain data, so text starting with '=' never becomes a formula."""
    row = sheet.max_row + 1
    cells = []
    for column, value in enumerate(values, 1):
        if isinstance(value, str):
            value = ILLEGAL_CHARACTERS_RE.sub("", value)[:32_000]
        cell = sheet.cell(row=row, column=column, value=value)
        if isinstance(value, str):
            cell.data_type = "s"
        cell.alignment = Alignment(vertical="top", wrap_text=True)
        cells.append(cell)
    return cells


def _link(cell, target: str) -> None:
    """Make a cell clickable when it holds a web address or a file of the review."""
    if target.startswith(("https://", "http://", "articulos/")):
        cell.hyperlink = target
        cell.font = Font(color="0563C1", underline="single")


def file_label(record: dict) -> str:
    """Tell which file was kept for a paper."""
    name = record.get("file", "").rsplit("/", 1)[-1]
    if not name and record["basis"] != "solo resumen":
        return "Se leyó en línea, pero no se pudo guardar: ábrelo desde el enlace"
    return name or "Sin versión abierta: descárgalo desde el enlace"


def left_over(state: dict) -> list[dict]:
    """List the relevant papers that the limit left unread."""
    removed = set(state.get("removed") or [])
    return [
        paper for i, paper in enumerate(state["papers"] or [])
        if i >= state["position"] and i not in removed
    ]


def taken_out(state: dict) -> list[dict]:
    """List what the filters or the user left out, with the reason."""
    papers = state["papers"] or []
    chosen = [
        {"paper": papers[i], "reason": "lo quitaste en la vista previa"}
        for i in state.get("removed") or [] if i < len(papers)
    ]
    return [*chosen, *state.get("filtered", [])]


def filters_used(options: dict) -> list[str]:
    """Describe the keywords and filters of a review."""
    groups = "; ".join(", ".join(group) for group in options.get("required") or [])
    return [
        f"- **{label}:** {_md(text)}"
        for label, text in (
            ("Palabras clave", ", ".join(options.get("keywords") or [])),
            ("Debe mencionar", groups),
            ("Excluir del título", ", ".join(options.get("exclude") or [])),
        )
        if text
    ]


def write_xlsx(path: Path, state: dict) -> None:
    """Write the comparison workbook."""
    book = Workbook()
    book.remove(book.active)
    base = ["N.º", "Referencia", "Título", "DOI o enlace", "Documento descargado",
            "Revista o repositorio", "Tipo", "Leído"]
    for title, kind_is_review, fields in (
        ("Estudios", False, STUDY_FIELDS),
        ("Reviews", True, REVIEW_FIELDS),
    ):
        headers = [*base, *(label for label, _ in fields.values()), "Encontrado en"]
        widths = [6, 22, 38, 34, 26, 24, 14, 15, *[38] * len(fields), 24]
        sheet = _sheet(book, title, headers, widths)
        for record in state["records"]:
            if (record["kind"] == REVIEW) != kind_is_review:
                continue
            paper = Paper.from_dict(record["paper"])
            rows = [record["fields"][name] for name in fields]
            values = [
                shown(record, name) + (f"\n[{FLAG}]" if row["estado"] == UNVERIFIED else "")
                for name, row in zip(fields, rows)
            ]
            cells = _append(
                sheet,
                [record["n"], cite(record), paper.title, paper.link,
                 file_label(record), paper.venue, paper.kind, record["basis"], *values,
                 ", ".join(paper.sources)],
            )
            _link(cells[3], paper.link)
            _link(cells[4], record.get("file", ""))
            for cell, row in zip(cells[len(base):], rows):
                if row["estado"] == UNVERIFIED:
                    cell.fill = DOUBT
        sheet.auto_filter.ref = sheet.dimensions
    quotes = _sheet(book, "Citas de respaldo", ["N.º", "Campo", "Valor", "Cita textual", "Estado"],
                    [6, 24, 50, 70, 16])
    for record in state["records"]:
        for name, (label, _) in _fields(record).items():
            row = record["fields"][name]
            if row["cita"] or row["estado"] == UNVERIFIED:
                _append(quotes, [record["n"], label, row["valor"], row["cita"], row["estado"]])
    unread = _sheet(book, "No incluidos", ["Referencia", "Título", "Motivo", "DOI o enlace"],
                    [24, 60, 40, 40])
    waiting = [{"paper": p, "reason": "fuera del máximo de documentos"} for p in left_over(state)]
    for item in [*state["unread"], *waiting]:
        paper = Paper.from_dict(item["paper"])
        _link(
            _append(unread, [cite(item), paper.title, item["reason"], paper.link])[3], paper.link
        )
    if taken_out(state):
        out = _sheet(book, "Descartados por filtros",
                     ["Referencia", "Título", "Motivo", "DOI o enlace"], [24, 60, 50, 40])
        for item in taken_out(state):
            paper = Paper.from_dict(item["paper"])
            _link(
                _append(out, [cite(item), paper.title, item["reason"], paper.link])[3], paper.link
            )
    dated = any("date" in row for row in state["log"])
    search = _sheet(book, "Búsqueda", ["Fuente", "Consulta", "Resultados", "Estado",
                    *(["Fecha", "Total que informa la fuente"] if dated else [])],
                    [30, 44, 12, 60, 12, 14])
    for row in state["log"]:
        extra = [row.get("date", ""), row.get("total")] if dated else []
        _append(search, [row["source"], row["query"], row["count"], row["status"], *extra])
    book.save(path)


def write_bib(path: Path, state: dict) -> None:
    """Write the references in BibTeX."""
    entries = []
    for record in state["records"]:
        paper = Paper.from_dict(record["paper"])
        surname = re.sub(r"\W", "", fold(split_name(next(iter(paper.authors), ""))[0])) or "autor"
        thesis = "thes" in paper.kind.lower() or "tesis" in paper.kind.lower()
        fields = {
            "title": f"{{{paper.title}}}",
            "author": " and ".join(
                ", ".join(filter(None, split_name(a))) for a in paper.authors if a.strip()
            ),
            "year": str(paper.year or ""),
            "howpublished" if thesis else "journal": paper.venue,
            "doi": paper.doi,
            "url": paper.link,
        }
        body = ",\n".join(
            f"  {k} = {{{_bib_safe(v, k)}}}" for k, v in fields.items() if v
        )
        kind = "misc" if thesis else "article"
        entries.append(f"@{kind}{{{surname}{paper.year or 'sf'}_{record['n']},\n{body}\n}}")
    path.write_text("\n\n".join(entries) + "\n", encoding="utf-8")


def _bib_safe(value: str, name: str) -> str:
    if name in ("url", "doi"):
        return value.replace("{", "").replace("}", "")
    inner = value[1:-1] if name == "title" else value
    inner = re.sub(r"[{}\\]", "", inner)
    inner = re.sub(r"([&%$#_])", r"\\\1", inner)
    return f"{{{inner}}}" if name == "title" else inner


def _md(text: str) -> str:
    """Keep text from outside from being read as markup."""
    return re.sub(r"([\\`*_<>|\[\]])", r"\\\1", " ".join(text.split()))


def write_markdown(path: Path, state: dict) -> None:
    """Write the readable report."""
    records, options = state["records"], state["options"]
    checked = Counter(row["estado"] for r in records for row in r["fields"].values())
    basis = Counter(r["basis"] for r in records)
    reviews = sum(r["kind"] == REVIEW for r in records)
    lines = [
        f"# Revisión literaria: {_md(options['topic'])}",
        "",
        f"- **Modo:** {options['mode']}"
        + (f", desde {options['since']}" if options["since"] else "")
        + (f", máximo {options['limit']} documentos" if options.get("limit") else ""),
        *filters_used(options),
        f"- **Documentos analizados:** {len(records)} ({len(records) - reviews} estudios, "
        f"{reviews} reviews) de {state['found']} encontrados sin duplicados",
        *([f"- **Relevantes sin leer por el máximo elegido:** {len(left_over(state))} (en la hoja "
           "No incluidos de `tabla.xlsx`)"] if left_over(state) else []),
        *([f"- **Descartados por tus filtros o por ti:** {len(taken_out(state))} (en la hoja "
           "Descartados por filtros de `tabla.xlsx`; mírala por si faltó un sinónimo)"]
          if taken_out(state) else []),
        "- **Base de lectura:** " + (", ".join(f"{n} {b}" for b, n in basis.items()) or "ninguna"),
        f"- **Datos extraídos:** {checked[VERIFIED]} con cita localizada en el documento, "
        f"{checked[UNVERIFIED]} sin verificar, {checked[MISSING]} no reportados",
        f"- **Modelo local:** {state['model']}",
        "",
        "> Borrador generado por un modelo local. \"Con cita localizada\" significa que la frase de "
        "respaldo existe en el documento, no que la interpretación sea correcta. Revisa el original "
        "antes de citar.",
        "",
    ]
    failed = sorted({r["source"] for r in state["log"] if r["status"] != "ok"})
    if failed:
        lines += [f"> Fuentes con problemas en esta búsqueda: {', '.join(failed)}. "
                  "El detalle está en la hoja Búsqueda de `tabla.xlsx`.", ""]
    dropped = sum(section.get("dropped", 0) for section in state["sections"])
    if dropped:
        lines += [f"> Frases retiradas del análisis: {dropped}, porque sus citas o cifras no "
                  "correspondían a las fichas.", ""]
    lines += state.get("methods", [])  # only the systematic mode describes its method
    for section in state["sections"]:
        lines += [f"## {section['title']}", "", section["text"], ""]
    for title, wanted in (("Fichas de estudios", False), ("Fichas de reviews", True)):
        chosen = [r for r in records if (r["kind"] == REVIEW) == wanted]
        if not chosen:
            continue
        lines += [f"## {title}", ""]
        for record in chosen:
            paper = Paper.from_dict(record["paper"])
            lines += [f"### [{record['n']}] {_md(paper.title)}", "",
                      f"{_md(cite(record))}. {_md(paper.venue)}. {paper.link}  ",
                      f"Leído: {record['basis']}. "
                      + (f"Documento: [{_md(file_label(record))}]({record['file']})"
                         if record.get("file") else file_label(record)), "", "| Aspecto | Contenido |", "|---|---|"]
            for name, (label, _) in _fields(record).items():
                row = record["fields"][name]
                flag = f" **{FLAG}**" if row["estado"] == UNVERIFIED else ""
                lines.append(f"| {label} | {_md(shown(record, name))}{flag} |")
            lines.append("")
    if state["unread"]:
        lines += ["## Relevantes pero no incluidos", ""]
        lines += [
            f"- {_md(cite(i))}. {_md(i['paper']['title'])}. {i['reason']}. "
            f"{Paper.from_dict(i['paper']).link}"
            for i in state["unread"]
        ]
        lines.append("")
    lines += ["## Referencias", ""]
    for record in records:
        paper = Paper.from_dict(record["paper"])
        people = "; ".join(paper.authors[:8]) + ("; et al." if len(paper.authors) > 8 else "")
        lines.append(
            f"{record['n']}. {_md(people) or 'Autor no indicado'} ({paper.year or 's. f.'}). "
            f"{_md(paper.title)}. {_md(paper.venue)}. {paper.link}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def export(folder: Path, state: dict) -> None:
    """Write every output file."""
    write_markdown(folder / "informe.md", state)
    write_xlsx(folder / "tabla.xlsx", state)
    write_bib(folder / "referencias.bib", state)
