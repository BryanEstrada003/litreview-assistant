"""Analysis of one researcher: publications, cited authors and where they publish.

Every figure comes from OpenAlex. The local model only classifies and summarises the
researcher's own papers, from their abstracts.
"""

import argparse
import json
import re
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from openpyxl import Workbook

from literature_review.analyze import split_terms
from literature_review.config import Settings, load_settings
from literature_review.dedupe import deduplicate
from literature_review.models import BadAnswer, Cancelled, Paper, ReviewError, fold
from literature_review.ollama import Ollama
from literature_review.pipeline import Event, slug
from literature_review.report import _append, _link, _sheet
from literature_review.sources import open_indexes
from literature_review.sources.http import SourceError, get, paged

API = "https://api.openalex.org"
STATE = "investigador.json"
DEFAULT_MAX = 100
ALL_WORKS = 10_000
CANDIDATES = 10
TOP = 10
BATCH = 40
# Preprint servers and repositories are ranked, but they are not places to submit a paper
PROFILED = ("journal", "conference", "book series")
EMPIRICAL, REVIEW = "Estudio empírico", "Revisión de literatura"

SYNTHESIS = {
    "type": "object",
    "properties": {
        "tipo": {"type": "string", "enum": [EMPIRICAL, REVIEW]},
        "sintesis": {"type": "string"},
    },
    "required": ["tipo", "sintesis"],
}
PROMPT = (
    "Lees el título y el resumen de un artículo científico. Indica si es un estudio empírico o "
    "una revisión de literatura y escribe en español una síntesis de 3 líneas como máximo. Si es "
    "empírico: qué se mide o resuelve y con qué método o tecnología. Si es una revisión: qué "
    "abarca y qué concluye. Usa solo lo que dice el resumen."
)


def _ask(path: str, params: dict | None, keys: dict) -> dict:
    """Ask OpenAlex, explaining a failure in words the user can act on."""
    try:
        return get(f"{API}/{path}", params, open_indexes._openalex_headers(keys)).json()
    except SourceError as error:
        raise ReviewError(f"OpenAlex no respondió ({error}). Inténtalo de nuevo.") from error


def _short(identifier: str | None) -> str:
    return (identifier or "").rsplit("/", 1)[-1]


def _candidate(data: dict) -> dict:
    return {
        "id": _short(data.get("id")),
        "name": data.get("display_name") or "",
        "affiliations": [
            i["display_name"] for i in data.get("last_known_institutions") or []
        ][:2],
        "works": data.get("works_count") or 0,
        "citations": data.get("cited_by_count") or 0,
        "topics": [t["display_name"] for t in data.get("topics") or []][:3],
        "orcid": _short(data.get("orcid")),
    }


def direct_path(text: str) -> str:
    """Return the OpenAlex path when the text is an author ID or an ORCID, else nothing."""
    orcid = re.search(r"\b\d{4}-\d{4}-\d{4}-\d{3}[\dXx]\b", text)
    if orcid:
        return f"authors/orcid:{orcid.group(0).upper()}"
    code = re.fullmatch(r"(?:https://openalex\.org/)?([Aa]\d+)", text.strip())
    return f"authors/{code.group(1).upper()}" if code else ""


def find_authors(text: str, keys: dict) -> list[dict]:
    """List who the text may mean. An ID or ORCID gives exactly one."""
    text = " ".join(text.split())
    if not text:
        raise ReviewError("Escribe el nombre, el ORCID o el ID del investigador.")
    path = direct_path(text)
    if path:
        found = [_candidate(_ask(path, None, keys))]
    else:
        data = _ask("authors", {"search": text, "per-page": CANDIDATES}, keys)
        found = [_candidate(item) for item in data.get("results", [])]
    found = [c for c in found if c["id"] and c["works"]]
    if not found:
        raise ReviewError(f"OpenAlex no tiene publicaciones de «{text}».")
    return found


def describe(candidate: dict) -> str:
    """Say in one line who a candidate is."""
    parts = [
        candidate["id"],
        candidate["name"],
        "; ".join(candidate["affiliations"]) or "sin afiliación registrada",
        f"{candidate['works']} trabajos",
        ", ".join(candidate["topics"]),
    ]
    if candidate["orcid"]:
        parts.append(f"ORCID {candidate['orcid']}")
    return " | ".join(p for p in parts if p)


def _venue(work: dict) -> dict | None:
    """Return the journal, conference or repository of a raw OpenAlex work."""
    source = (work.get("primary_location") or {}).get("source") or {}
    name = " ".join((source.get("display_name") or "").split())
    if not name:
        return None
    if "arxiv" in name.lower():
        return {"id": "", "name": "arXiv", "type": "repository"}
    return {"id": _short(source.get("id")), "name": name, "type": source.get("type") or ""}


def found_in(paper: Paper, keywords: list[str]) -> str:
    """Say where one of the words appears, also as part of a longer word."""
    for place, text in (("título", paper.title), ("resumen", paper.abstract)):
        if any(fold(word) in fold(text) for word in keywords):
            return place
    return ""


def own_papers(
    works: list[dict], keywords: list[str], limit: int, title_only: bool = False
) -> list[dict]:
    """Filter the researcher's works, join repeated versions and keep the most recent ones."""
    venues, papers = {}, []
    # Published versions first, so a preprint never hides the journal of the article
    for work in sorted(works, key=lambda w: (_venue(w) or {}).get("type") == "repository"):
        for paper in open_indexes.parse_openalex({"results": [work]}):
            venue = _venue(work)
            paper.venue = venue["name"] if venue else ""
            if venue:
                venues[venue["name"]] = venue
            papers.append(paper)
    places = ("título",) if title_only else ("título", "resumen")
    kept = [p for p in deduplicate(papers) if not keywords or found_in(p, keywords) in places]
    kept.sort(key=lambda p: (p.year or 0, p.cited_by or 0), reverse=True)
    return [
        {
            "title": p.title, "year": p.year, "link": p.link, "cited_by": p.cited_by,
            "venue": venues.get(p.venue), "abstract": p.abstract, "references": p.references,
            "match": found_in(p, keywords), "kind": "", "summary": "", "done": False,
        }
        for p in (kept[:limit] if limit else kept)
    ]


def cited_authors(papers: list[dict], references: list[dict], researcher: str) -> list[dict]:
    """Count, for every first author cited, the works and the papers that cite them."""
    cited_in: dict[str, set[int]] = {}
    for number, paper in enumerate(papers):
        for reference in paper["references"]:
            cited_in.setdefault(reference, set()).add(number)
    people: dict[str, dict] = {}
    for work in references:
        signing = work.get("authorships") or []
        author = (signing[0].get("author") or {}) if signing else {}
        name = " ".join((author.get("display_name") or "").split())
        if not name:
            continue
        identifier = _short(author.get("id"))
        person = people.setdefault(
            identifier or name,
            {"name": name, "id": identifier, "works": 0, "papers": set(), "venues": set(),
             "own": identifier == researcher},
        )
        person["works"] += 1
        person["papers"] |= cited_in.get(_short(work.get("id")), set())
        venue = _venue(work)
        if venue:
            person["venues"].add(venue["name"])
    rows = [
        {**p, "papers": len(p["papers"]), "venues": sorted(p["venues"])} for p in people.values()
    ]
    return sorted(rows, key=lambda p: (-p["works"], -p["papers"], p["name"]))


def rank_venues(papers: list[dict], references: list[dict]) -> list[dict]:
    """Add up where the researcher publishes and where the cited works were published."""
    rows: dict[str, dict] = {}
    found = [("own", p["venue"]) for p in papers] + [("cited", _venue(w)) for w in references]
    for side, venue in found:
        if not venue:
            continue
        row = rows.setdefault(venue["id"] or venue["name"], {**venue, "own": 0, "cited": 0})
        row[side] += 1
    for row in rows.values():
        row["total"] = row["own"] + row["cited"]
    return sorted(rows.values(), key=lambda r: (-r["total"], -r["own"], r["name"]))


def profile(data: dict, row: dict) -> dict:
    """Describe a venue with what OpenAlex records about it."""
    stats = data.get("summary_stats") or {}
    return {
        **row,
        "publisher": data.get("host_organization_name") or "",
        "url": data.get("homepage_url") or "",
        "issn": data.get("issn_l") or "",
        "topics": [t["display_name"] for t in data.get("topics") or []][:6],
        "h_index": stats.get("h_index"),
        "impact": stats.get("2yr_mean_citedness"),
        "open_access": data.get("is_oa"),
        "apc": data.get("apc_usd"),
    }


class Study:
    """One analysis of one researcher, resumable after a stop."""

    def __init__(
        self,
        author: dict,
        keywords: list[str],
        since: int | None,
        limit: int,
        settings: Settings,
        notify: Callable[[Event], None] = lambda event: None,
        cancel: threading.Event | None = None,
        title_only: bool = False,
    ):
        """Pick the folder without starting."""
        if limit < 0:
            raise ReviewError("El máximo de publicaciones no puede ser negativo.")
        self.author, self.settings, self.notify = author, settings, notify
        self.cancel = cancel or threading.Event()
        self.llm = Ollama(settings.ollama_url, settings.model)
        self.options = {
            "id": author["id"], "keywords": keywords, "since": since, "limit": limit,
            "title_only": title_only,
        }
        self.folder, self.state = self._open()

    def _open(self) -> tuple[Path, dict]:
        """Resume the same unfinished analysis, or pick a new folder."""
        base, number = f"investigador-{slug(self.author['name'])}", 1
        while True:
            folder = self.settings.output / (base if number == 1 else f"{base}-{number}")
            if not folder.exists():
                break
            state = load_study(folder)
            if (state and not state["finished"] and state["options"] == self.options
                    and state["model"] == self.settings.model):
                return folder, state
            number += 1
        return folder, {
            "author": self.author, "options": self.options, "model": self.settings.model,
            "finished": False, "papers": None, "references": None, "asked": 0,
            "profiles": None,
        }

    def _save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.folder / f"{STATE}.tmp"
        temporary.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.folder / STATE)

    def _step(self, message: str, done: int = 0, total: int = 0):
        if self.cancel.is_set():
            raise Cancelled
        self.notify(Event(message, done, total))

    def _works(self) -> list[dict]:
        """Download every work of the researcher since the chosen year."""
        filters = f"authorships.author.id:{self.options['id']}"
        if self.options["since"]:
            filters += f",from_publication_date:{self.options['since']}-01-01"
        params = {"filter": filters, "per-page": 100, "sort": "publication_date:desc",
                  "select": open_indexes.OPENALEX_FIELDS}
        expected = []

        def page(cursor):
            self._step("Descargando sus publicaciones")
            data = _ask("works", {**params, "cursor": cursor}, self.settings.keys)
            meta = data.get("meta") or {}
            expected.append(meta.get("count") or 0)
            found = data.get("results", [])
            return found, len(found), meta.get("count"), meta.get("next_cursor")

        try:
            works = paged(page, ALL_WORKS, "*")
        except SourceError as error:
            raise ReviewError(str(error)) from error
        if works.fetched < min(max(expected, default=0), ALL_WORKS):
            raise ReviewError("OpenAlex cortó la descarga. Repite el análisis en un momento.")
        return list(works)

    def _summarise(self) -> None:
        papers = self.state["papers"]
        for number, paper in enumerate(papers, 1):
            if paper["done"]:
                continue
            self._step(f"Resumiendo: {paper['title'][:80]}", number, len(papers))
            if paper["abstract"]:
                try:
                    answer = self.llm.chat(
                        PROMPT, f"Título: {paper['title']}\nResumen: {paper['abstract'][:6000]}",
                        SYNTHESIS, max_tokens=600,
                    )
                    paper["kind"] = str(answer.get("tipo", ""))
                    paper["summary"] = " ".join(str(answer.get("sintesis", "")).split())
                except BadAnswer:
                    pass
            paper["done"] = True
            self._save()

    def _references(self) -> None:
        wanted = sorted({r for p in self.state["papers"] for r in p["references"]})
        works = []
        for start in range(0, len(wanted), BATCH):
            self._step("Descargando las obras citadas", start, len(wanted))
            params = {"filter": f"openalex:{'|'.join(wanted[start:start + BATCH])}",
                      "per-page": 100, "select": "id,authorships,primary_location"}
            works += _ask("works", params, self.settings.keys).get("results", [])
        self.state["asked"], self.state["references"] = len(wanted), works
        self._save()

    def _profiles(self) -> None:
        ranking = rank_venues(self.state["papers"], self.state["references"])
        top = [r for r in ranking if r["id"] and r["type"] in PROFILED][:TOP]
        self._step("Consultando las revistas principales")
        data = {}
        if top:
            params = {"filter": f"openalex:{'|'.join(r['id'] for r in top)}", "per-page": 50}
            answer = _ask("sources", params, self.settings.keys)
            data = {_short(s.get("id")): s for s in answer.get("results", [])}
        self.state["profiles"] = [profile(data.get(r["id"], {}), r) for r in top]
        self._save()

    def run(self) -> Path:
        """Do every pending stage and return the results folder."""
        state = self.state
        if state["papers"] is None:
            works = self._works()
            state["papers"] = own_papers(
                works, self.options["keywords"], self.options["limit"], self.options["title_only"]
            )
            if not state["papers"]:
                raise ReviewError(
                    "No hay publicaciones con esas palabras y desde ese año. Prueba con menos "
                    "palabras o un año anterior."
                )
            self._save()
        self._step(f"{len(state['papers'])} publicaciones del investigador")
        if any(not p["done"] and p["abstract"] for p in state["papers"]):
            self._step("Comprobando Ollama")
            self.llm.check()
        self._summarise()
        if state["references"] is None:
            self._references()
        if state["profiles"] is None:
            self._profiles()
        self._step("Escribiendo el informe")
        export(self.folder, state)
        state["finished"] = True
        self._save()
        return self.folder


def load_study(folder: Path) -> dict | None:
    """Read the saved state of an analysis folder."""
    try:
        return json.loads((folder / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def tables(state: dict) -> dict[str, tuple[list[str], list[int], list[list]]]:
    """Return the four result tables: headers, column widths and rows."""
    papers = state["papers"] or []
    references = state["references"] or []
    venues = rank_venues(papers, references) if state["references"] is not None else []
    people = cited_authors(papers, references, state["options"]["id"])
    yes = {True: "sí", False: "no", None: ""}
    return {
        "Publicaciones": (
            ["Año", "Título", "Revista o conferencia", "Tipo (modelo)", "Síntesis (modelo)",
             "Citas", "Palabra clave en", "Enlace"],
            [8, 60, 35, 22, 70, 8, 18, 40],
            [[p["year"], p["title"], (p["venue"] or {}).get("name", ""), p["kind"],
              p["summary"] or ("" if p["abstract"] else "Sin resumen"), p["cited_by"], p["match"],
              p["link"]]
             for p in papers],
        ),
        "Autores citados": (
            ["Primer autor", "Obras citadas", "Artículos suyos que lo citan",
             "Dónde publicó esas obras"],
            [40, 14, 26, 90],
            [[p["name"] + (" (el propio investigador)" if p["own"] else ""), p["works"],
              p["papers"], "; ".join(p["venues"])] for p in people],
        ),
        "Revistas": (
            ["Puesto", "Revista, conferencia o repositorio", "Total", "Publicaciones propias",
             "Obras citadas", "Clase"],
            [8, 60, 8, 20, 14, 16],
            [[n, v["name"], v["total"], v["own"], v["cited"], v["type"]]
             for n, v in enumerate(venues, 1)],
        ),
        "Top 10": (
            ["Puesto", "Nombre", "Editorial", "Sitio web", "ISSN", "Temas", "Índice h",
             "Citas medias (2 años)", "Acceso abierto", "APC (USD)"],
            [8, 45, 30, 45, 12, 60, 10, 20, 15, 10],
            [[n, v["name"], v["publisher"], v["url"], v["issn"], "; ".join(v["topics"]),
              v["h_index"], None if v["impact"] is None else round(v["impact"], 2),
              yes.get(v["open_access"], ""), v["apc"]]
             for n, v in enumerate(state["profiles"] or [], 1)],
        ),
    }


def limits(state: dict) -> list[str]:
    """Say what the figures do not cover."""
    missing = state["asked"] - len(state["references"] or [])
    without = sum(1 for p in state["papers"] if not p["references"])
    bare = sum(1 for w in state["references"] or [] if not _venue(w))
    return [
        "Todo sale de OpenAlex. Puede faltar algún trabajo, y a veces une en un perfil a "
        "personas con el mismo nombre o reparte a una persona en varios: revisa la lista.",
        f"{without} publicaciones no tienen referencias registradas, así que sus citas no "
        "cuentan.",
        f"{missing} obras citadas no se pudieron recuperar y {bare} no registran dónde se "
        "publicaron.",
        "De cada obra citada solo se cuenta el primer autor.",
        f"El tipo y la síntesis de cada publicación los escribió el modelo {state['model']} a "
        "partir del resumen: compruébalos antes de citarlos.",
    ]


def _md(value) -> str:
    """Make a value safe inside a Markdown line or table cell."""
    return " ".join(str("" if value is None else value).split()).replace("|", "\\|")


def write_markdown(path: Path, state: dict) -> None:
    """Write the readable report."""
    author, options = state["author"], state["options"]
    data = tables(state)
    lines = [
        f"# Análisis del investigador: {_md(author['name'])}",
        "",
        f"- **Afiliación:** {_md('; '.join(author['affiliations']) or 'sin registrar')}",
        f"- **OpenAlex:** https://openalex.org/{author['id']}",
        *([f"- **ORCID:** https://orcid.org/{author['orcid']}"] if author["orcid"] else []),
        f"- **Desde el año:** {options['since'] or 'sin límite'}",
        f"- **Palabras clave:** {_md(', '.join(options['keywords'])) or 'ninguna'}"
        + (" (solo en el título)" if options["title_only"] and options["keywords"] else ""),
        f"- **Publicaciones analizadas:** {len(state['papers'])}",
        f"- **Obras citadas distintas:** {len(state['references'])}",
        "",
        "## Límites de estas cifras",
        "",
        *[f"- {text}" for text in limits(state)],
        "",
        "## Publicaciones",
        "",
    ]
    for year, title, venue, kind, summary, _, _, link in data["Publicaciones"][2]:
        lines += [
            f"### {_md(title)} ({year or 's. f.'})",
            "",
            f"*{_md(venue) or 'Sin revista registrada'}*. {kind} {link}".rstrip(),
            "",
            _md(summary) or "Sin síntesis",
            "",
        ]
    for heading, name, most, note in (
        ("Autores más citados", "Autores citados", 30, "en tabla.xlsx están todos"),
        ("Revistas y conferencias", "Revistas", 30, "en tabla.xlsx están todas"),
    ):
        headers, _, rows = data[name]
        lines += [f"## {heading}", ""]
        if len(rows) > most:
            lines += [f"Los {most} primeros de {len(rows)}; {note}.", ""]
        lines += ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
        lines += ["| " + " | ".join(_md(v) for v in row) + " |" for row in rows[:most]]
        lines.append("")
    lines += ["## Top 10 de revistas y conferencias", "",
              "Sin servidores de preprints ni repositorios.", ""]
    headers = data["Top 10"][0]
    for row in data["Top 10"][2]:
        lines += [f"### {row[0]}. {_md(row[1])}", ""]
        lines += [f"- **{h}:** {_md(v)}" for h, v in zip(headers[2:], row[2:]) if v not in ("", None)]
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def write_xlsx(path: Path, state: dict) -> None:
    """Write the four tables, one per sheet."""
    book = Workbook()
    book.remove(book.active)
    for title, (headers, widths, rows) in tables(state).items():
        sheet = _sheet(book, title, headers, widths)
        for row in rows:
            for cell in _append(sheet, row):
                if isinstance(cell.value, str):
                    _link(cell, cell.value)
    book.save(path)


def export(folder: Path, state: dict) -> None:
    """Write the report and the spreadsheet."""
    folder.mkdir(parents=True, exist_ok=True)
    write_markdown(folder / "informe.md", state)
    write_xlsx(folder / "tabla.xlsx", state)


def main() -> int:
    """Run the command line tool."""
    from literature_review.cli import most

    parser = argparse.ArgumentParser(
        prog="litreview-autor",
        description="Publicaciones de un investigador, a quién cita y dónde se publica.",
    )
    parser.add_argument("nombre", nargs="?", help="nombre del investigador")
    parser.add_argument("--id", metavar="ID|ORCID", help="el que quieres, si hay varios con ese nombre")
    parser.add_argument("--claves", default="", metavar="A,B",
                        help="solo publicaciones con alguna en el título o el resumen; vale una raíz")
    parser.add_argument("--solo-titulo", action="store_true",
                        help="busca las palabras clave solo en el título, con menos falsos positivos")
    parser.add_argument("--desde", type=int, metavar="AÑO", help="año mínimo de publicación")
    parser.add_argument("--max", type=most, default=DEFAULT_MAX, metavar="N|todos", dest="limit",
                        help=f"publicaciones más recientes que se analizan (por defecto {DEFAULT_MAX})")
    parser.add_argument("--modelo", help="modelo de Ollama")
    args = parser.parse_args()
    if args.id and not direct_path(args.id):
        parser.error("--id espera un ID de OpenAlex, como A5007872497, o un ORCID")
    if not (args.id or args.nombre):
        parser.error("escribe el nombre entre comillas, o usa --id")
    settings = load_settings()
    if args.modelo:
        settings.model = args.modelo

    def show(event):
        count = f"[{event.done}/{event.total}] " if event.total else ""
        print(f"{count}{event.message}", flush=True)

    try:
        found = find_authors(args.id or args.nombre, settings.keys)
        if len(found) > 1:
            print("ELIGE: hay varios investigadores. Repite con --id y el que corresponda:")
            print("\n".join(describe(c) for c in found))
            return 0
        print(f"Investigador: {describe(found[0])}", flush=True)
        study = Study(found[0], split_terms(args.claves), args.desde, args.limit, settings, show,
                      title_only=args.solo_titulo)
        print(f"Carpeta: {study.folder}", flush=True)
        folder = study.run()
    except ReviewError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, Cancelled):
        print("Detenido. Repite el mismo comando para continuar donde quedó.", file=sys.stderr)
        return 130
    print(f"LISTO: {folder}/informe.md y tabla.xlsx")
    return 0


if __name__ == "__main__":
    sys.exit(main())
