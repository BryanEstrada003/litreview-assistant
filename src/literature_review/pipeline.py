"""Run a review from topic to report, saving progress after every step."""

import json
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from literature_review import analyze, report, synthesize, systematic
from literature_review.config import Settings
from literature_review.dedupe import deduplicate, fingerprint, same_text
from literature_review.fulltext import ABSTRACT, find_document, pdf_to_text, read_paper
from literature_review.models import (
    BadAnswer,
    Cancelled,
    Paper,
    ReviewError,
    fold,
    is_cut,
    split_name,
)
from literature_review.ollama import Ollama
from literature_review.sources import SOURCES
from literature_review.sources.http import SourceError
from literature_review.sources.open_indexes import find_doi, openalex_lookup
from literature_review.userinput import load_item

PARTIAL, COMPLETE, SYSTEMATIC = "parcial", "completa", "sistematica"
# queries per language, least results per query and least candidates scored by the model
# the systematic mode searches with the strings of its protocol, without any of these caps
DEPTH = {PARTIAL: (2, 15, 80), COMPLETE: (4, 25, 240), SYSTEMATIC: (0, systematic.MOST, 0)}
NO_LIMIT = 0
DEFAULT_LIMIT = {PARTIAL: 10, COMPLETE: NO_LIMIT, SYSTEMATIC: NO_LIMIT}
OLD_LIMIT = {PARTIAL: 10, COMPLETE: 40}  # for reviews saved before the limit was an option
MAX_PER_QUERY = 100  # the most that the sources give in one page
CANDIDATES_PER_PAPER = 6
SECONDS_PER_PAPER = 45  # measured average, used until the review has its own
LOOKUP = 40
TRIAL, MIN_NAMED = 50, 0.3  # share of the best results that must name the object of study
FEW = 5
BATCH = 10
MIN_RELEVANCE = 2
RRF = 60
DOCUMENTS = "articulos"


@dataclass
class Options:
    """What the user asked for."""

    topic: str
    mode: str = PARTIAL
    since: int | None = None
    sources: list[str] = field(default_factory=lambda: list(SOURCES))
    added: list[str] = field(default_factory=list)
    limit: int | None = None  # most papers to read in completa (0 = every relevant one)
    keywords: list[str] = field(default_factory=list)  # guide the search and the reading order
    required: list[list[str]] = field(default_factory=list)  # one term of each group is needed
    exclude: list[str] = field(default_factory=list)  # terms that the title must not have

    def __post_init__(self):
        """Use the mode's own limit when the user gave none; that of parcial is fixed."""
        if self.limit is None or self.mode in (PARTIAL, SYSTEMATIC):
            self.limit = DEFAULT_LIMIT.get(self.mode, NO_LIMIT)


@dataclass
class Event:
    """Progress message for the command line or the window."""

    message: str
    done: int = 0
    total: int = 0
    record: dict | None = None


def slug(text: str) -> str:
    """Return a short folder name."""
    return re.sub(r"[^a-z0-9]+", "-", fold(text)).strip("-")[:60].strip("-") or "revision"


def search_depth(mode: str, limit: int) -> tuple[int, int, int | None]:
    """Return queries per language, results per query and candidates to score (None = all)."""
    queries, results, candidates = DEPTH[mode]
    if limit == NO_LIMIT:
        return queries, MAX_PER_QUERY, None
    return (
        queries,
        min(MAX_PER_QUERY, max(results, limit)),
        max(candidates, CANDIDATES_PER_PAPER * limit),
    )


def duration(seconds: float) -> str:
    """Say roughly how long something takes."""
    minutes = max(1, round(seconds / 60))
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d} min"


def load_state(folder: Path) -> dict | None:
    """Read the saved state of a review folder."""
    try:
        return json.loads((folder / "estado.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class Review:
    """One literature review."""

    def __init__(
        self,
        options: Options,
        settings: Settings,
        notify: Callable[[Event], None] = lambda event: None,
        cancel: threading.Event | None = None,
        choose: Callable[[list[dict]], set[int] | None] | None = None,
    ):
        """Prepare the review without starting it.

        choose receives the relevant papers before they are read and returns the positions to
        leave out, or None to stop there.
        """
        self.choose = choose
        self.options, self.settings, self.notify = options, settings, notify
        self.cancel = cancel or threading.Event()
        self.llm = Ollama(settings.ollama_url, settings.model)
        self.folder, self.state = self._open()

    def _open(self) -> tuple[Path, dict]:
        """Resume the same unfinished review, or pick a new folder."""
        if not self.options.topic.strip():
            raise ReviewError("Escribe el tema de la revisión.")
        if self.options.mode not in DEPTH:
            raise ReviewError("El modo debe ser parcial, completa o sistematica.")
        if self.options.limit < 0:
            raise ReviewError("El máximo de documentos no puede ser negativo.")
        wanted = asdict(self.options)
        base, number = slug(self.options.topic), 1
        while True:
            folder = self.settings.output / (base if number == 1 else f"{base}-{number}")
            if not folder.exists():
                break
            state = load_state(folder)
            if state and not state["finished"] and self._continues(state, wanted):
                state["options"] = wanted
                return folder, state
            number += 1
        return folder, {
            "options": wanted,
            "depth": self.options.limit,
            "model": self.settings.model,
            "finished": False,
            "queries": None,
            "log": [],
            "found": 0,
            "papers": None,
            "ranked": False,
            "position": 0,
            "filtered": [],
            "removed": None,
            "records": [],
            "unread": [],
            "sections": [],
        }

    def _continues(self, state: dict, wanted: dict) -> bool:
        """Tell whether a saved review is this one; its limit may change if the search covers it."""
        new = {"keywords": [], "required": [], "exclude": []}  # older reviews lack them
        saved = {"limit": OLD_LIMIT.get(state["options"]["mode"]), **new, **state["options"]}
        depth, limit = state.get("depth", saved["limit"]), wanted["limit"]
        return (
            state["model"] == self.settings.model
            and {**saved, "limit": limit} == wanted
            and (depth == NO_LIMIT or NO_LIMIT < limit <= depth)
        )

    def _save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.folder / "estado.json.tmp"
        temporary.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.folder / "estado.json")

    def _step(self, message: str, done: int = 0, total: int = 0, record: dict | None = None):
        if self.cancel.is_set():
            raise Cancelled
        self.notify(Event(message, done, total, record))

    def run(self) -> Path:
        """Do every pending stage and return the results folder."""
        state = self.state
        self._step("Comprobando Ollama")
        self.llm.check()
        if self.options.mode == SYSTEMATIC:
            return systematic.run(self)
        if state["papers"] is None:
            self._search()
        papers = [Paper.from_dict(p) for p in state["papers"]]
        if not state["ranked"]:
            papers = self._rank(papers)
        if self.choose and state.get("removed") is None and not state["position"]:
            self._step("Esperando tu selección de documentos")
            removed = self.choose(state["papers"])
            if removed is None:
                raise Cancelled
            state["removed"] = sorted(removed)
            self._save()
        self._read(papers)
        if not state["records"] and state.get("removed"):
            raise ReviewError("No quedó ningún documento por leer después de quitar los que elegiste.")
        if not state["records"]:
            raise ReviewError(
                "Ningún documento relevante tenía texto o resumen disponible. Prueba un tema más "
                "amplio, más años o agrega tus PDF."
            )
        self._write_sections()
        self._step("Guardando informe, tabla y referencias")
        report.export(self.folder, state)
        state["finished"] = True
        self._save()
        return self.folder

    def read(self, paper: Paper):
        """Return the text of a paper, its basis and its file."""
        return read_paper(paper)

    def _write_sections(self) -> None:
        """Write the sections of the report that are still missing."""
        state = self.state
        if not state["records"]:
            return  # a systematic review may end without any included study
        plan = synthesize.sections(state["records"])
        if not state["sections"]:
            state["groups"] = synthesize.group_papers(
                self.llm, self.options.topic, state["records"],
                lambda: self._step("Agrupando los documentos por línea de investigación"),
            )
            self._save()
        for number in range(len(state["sections"]), len(plan)):
            title, records, names, labels, task = plan[number]
            text, dropped = synthesize.write_section(
                self.llm, self.options.topic, records, names, labels, task,
                lambda: self._step(f"Redactando: {title}", number + 1, len(plan)),
                state.get("groups"),
            )
            state["sections"].append({"title": title, "text": text, "dropped": dropped})
            self._save()
        shared = synthesize.data_section(state["records"])
        if shared and len(state["sections"]) == len(plan):
            state["sections"].append(
                {"title": "Disponibilidad de datos y código", "text": shared, "dropped": 0}
            )
            self._save()

    def _search(self) -> None:
        options, state = self.options, self.state
        per_language, per_query, _ = search_depth(options.mode, options.limit)
        added = []
        for item in options.added:
            self._step(f"Leyendo lo que agregaste: {item}")
            papers = load_item(item, self.settings.keys)
            for paper in papers:
                if paper.local_path and not paper.doi and not paper.authors:
                    analyze.identify(self.llm, paper, pdf_to_text(Path(paper.local_path)))
            added += papers
        self._step("Preparando consultas en español, inglés y portugués")
        queries = analyze.plan_queries(self.llm, options.topic, per_language, options.keywords)
        state["queries"] = queries
        self._step("Consultas: " + "; ".join(q for lang in ("es", "en", "pt") for q in queries[lang]))
        chosen = [SOURCES[name] for name in options.sources if name in SOURCES]
        active = [s for s in chosen if not s.key or self.settings.keys.get(s.key)]
        for source in chosen:
            if source not in active:
                state["log"].append(
                    {"source": source.label, "query": "", "count": 0, "status": "falta la clave"}
                )
        lists: list[list[Paper]] = []
        with ThreadPoolExecutor(max(len(active), 1)) as pool:
            jobs = [pool.submit(self._ask, s, queries, per_query) for s in active]
            for number, job in enumerate(jobs, 1):
                found, log = job.result()
                lists += found
                state["log"] += log
                total = sum(row["count"] for row in log)
                problem = next((r["status"] for r in log if r["status"] != "ok"), "")
                note = f" ({problem})" if problem else ""
                self._step(f"{log[0]['source']}: {total} resultados{note}", number, len(active))
        papers = deduplicate(added + [p for group in lists for p in group])
        if options.since:
            papers = [
                p for p in papers if p.from_user or p.year is None or p.year >= options.since
            ]
        if not papers:
            raise ReviewError("Ninguna fuente dio resultados. Revisa la conexión o cambia el tema.")
        state["found"] = len(papers)
        state["papers"] = [p.to_dict() for p in papers]
        self._save()

    def _ask(self, source, queries, per_query):
        """Send every query to one source, one at a time."""
        lists, log = [], []
        failures = 0
        for language in source.languages:
            found = 0
            for query in [*queries.get(language, []), *queries.get(f"corta_{language}", [])]:
                # Catalogues that need every word get a shorter query when the others fail
                if query not in queries[language] and found >= FEW:
                    break
                if self.cancel.is_set() or failures >= 2:
                    break
                try:
                    papers = source.search(query, per_query, self.options.since, self.settings.keys)
                    status = "ok"
                except SourceError as error:
                    papers, status = [], str(error)
                    failures += 1
                except Exception as error:  # one broken source must not stop the review
                    papers, status = [], f"respuesta inesperada ({type(error).__name__})"
                    failures += 1
                for rank, paper in enumerate(papers):
                    paper.sources = [source.label]
                    paper.rank_score = 1 / (RRF + rank)
                found += len(papers)
                lists.append(papers)
                log.append({"source": source.label, "query": query, "count": len(papers),
                            "status": status})
        return lists, log or [
            {"source": source.label, "query": "", "count": 0, "status": "sin consultas"}
        ]

    def _enrich(self, papers: list[Paper]) -> None:
        """Fill missing abstracts and open links from OpenAlex, by DOI."""
        by_doi = {p.doi: p for p in papers if p.doi and not (p.abstract and p.pdf_url)}
        dois = list(by_doi)
        for start in range(0, len(dois), LOOKUP):
            self._step("Completando resúmenes y enlaces abiertos", start, len(dois))
            try:
                found = openalex_lookup("doi", dois[start : start + LOOKUP], self.settings.keys)
            except SourceError:
                return
            for extra in found:
                target = by_doi.get(extra.doi)
                if target:
                    target.retracted = target.retracted or extra.retracted
                    target.abstract = target.abstract or extra.abstract
                    target.pdf_url = target.pdf_url or extra.pdf_url
                    target.pmcid = target.pmcid or extra.pmcid
                    target.references = target.references or extra.references

    def _filter(self, papers: list[Paper]) -> list[Paper]:
        """Apply the filters of the user and keep note of what they leave out."""
        options, kept = self.options, []
        for paper in papers:
            reason = analyze.rejected(paper, options.required, options.exclude)
            if reason:
                self.state.setdefault("filtered", []).append(
                    {"paper": paper.to_dict(), "reason": reason}
                )
            else:
                kept.append(paper)
        return kept

    def _score(self, papers: list[Paper], label: str, keep: bool = False) -> None:
        """Score what has no score yet; keep=True saves them, to resume a long filtering."""
        pending = [p for p in papers if p.relevance is None]
        names = self.state["queries"].get("nombres", [])
        for start in range(0, len(pending), BATCH):
            self._step(label, start, len(pending))
            analyze.score_relevance(
                self.llm, self.options.topic, pending[start : start + BATCH], names
            )
            if keep:
                self.state["papers"] = [p.to_dict() for p in papers]
                self._save()

    def _rank(self, papers: list[Paper]) -> list[Paper]:
        """Keep the relevant papers, best first."""
        *_, candidates = search_depth(self.options.mode, self.options.limit)
        for paper in papers:
            if paper.from_user:
                paper.relevance = 3
        papers = self._filter(papers)
        papers.sort(key=lambda p: (p.from_user, p.rank_score), reverse=True)
        papers = papers[:candidates]
        self._enrich(papers)
        papers = self._filter(papers)  # now with the abstracts that were missing
        names = self.state["queries"].get("nombres", [])
        best = papers[:TRIAL]
        if sum(analyze.mentions(p, names) for p in best) < len(best) * MIN_NAMED:
            self.state["queries"]["nombres"] = []  # wrong names would discard good papers
        self._score(papers, "Filtrando por relevancia", keep=True)
        if self.options.mode == COMPLETE:
            papers = self._filter(deduplicate(papers + self._snowball(papers)))
        relevant = [p for p in papers if (p.relevance or 0) >= MIN_RELEVANCE]
        relevant.sort(key=self._priority, reverse=True)
        if not relevant:
            raise ReviewError(
                "No encontré documentos relevantes. Prueba a reformular el tema"
                + (" o a quitar filtros." if self.state.get("filtered") else ".")
            )
        most = self._target(relevant)
        self._step(
            f"{len(relevant)} documentos relevantes; se leerán hasta {most}, en unos "
            f"{duration(most * SECONDS_PER_PAPER)}"
        )
        self.state["papers"] = [p.to_dict() for p in relevant]
        self.state["ranked"] = True
        self._save()
        return relevant

    def _priority(self, paper: Paper) -> tuple:
        """Order the reading; what the filters could not check, for lack of abstract, goes last."""
        unchecked = bool(self.options.required) and not (paper.abstract or paper.snippet)
        return (
            paper.from_user, paper.from_user or not unchecked, paper.relevance,
            analyze.keyword_rank(paper, self.options.keywords), paper.rank_score,
        )

    def _snowball(self, papers: list[Paper]) -> list[Paper]:
        """Add works that several relevant papers cite."""
        counts = Counter(
            ref for p in papers if (p.relevance or 0) >= MIN_RELEVANCE for ref in set(p.references)
        )
        limit = self.options.limit
        most = None if limit == NO_LIMIT else max(LOOKUP, limit)
        wanted = [ref for ref, times in counts.most_common(most) if times >= 2]
        if not wanted:
            return []
        self._step("Buscando trabajos citados por los principales")
        try:
            extra = openalex_lookup("openalex", wanted, self.settings.keys)
        except SourceError:
            return []
        if self.options.since:
            extra = [p for p in extra if p.year and p.year >= self.options.since]
        for paper in extra:
            paper.sources = ["Citado por otros"]
        self._score(extra, "Filtrando trabajos citados")
        return extra

    def _target(self, papers: list[Paper]) -> int:
        """Return how many papers to read: the limit, but never fewer than the user's own."""
        available = len(papers) - len(self.state.get("removed") or [])
        if self.options.limit == NO_LIMIT:
            return available
        return min(max(self.options.limit, sum(p.from_user for p in papers)), available)

    def _read(self, papers: list[Paper]) -> None:
        """Read and tabulate papers until the limit is met."""
        state, target = self.state, self._target(papers)
        while state["position"] < len(papers) and len(state["records"]) < target:
            paper = papers[state["position"]]
            if state["position"] in (state.get("removed") or []):
                state["position"] += 1
                continue
            done = len(state["records"])
            spent = [r["seconds"] for r in state["records"]] or [SECONDS_PER_PAPER]
            left = min(target - done, len(papers) - state["position"])
            note = f" (faltan unos {duration(left * sum(spent) / len(spent))})"
            self._step(f"Leyendo: {paper.title[:90]}{note}", done, target)
            try:
                reason, record = self._analyze(paper, done + 1)
            except BadAnswer:  # one difficult document must not stop a long review
                reason, record = "el modelo no pudo analizarlo", None
            if record:
                state["records"].append(record)
                state["sections"] = []  # whatever was written did not include this paper
                self._step(f"Analizado: {paper.title[:90]}", done + 1, target, record)
            else:
                state["unread"].append({"paper": paper.to_dict(), "reason": reason})
            state["position"] += 1
            self._save()

    def _analyze(self, paper: Paper, number: int) -> tuple[str, dict | None]:
        """Read one paper; return its record, or why it was left out."""
        records, since = self.state["records"], self.options.since
        if paper.retracted and not paper.from_user:
            return "retractado por la revista", None
        started = time.monotonic()
        text, basis, document = read_paper(paper)
        if text and (is_cut(paper.title) or not paper.authors):
            analyze.identify(self.llm, paper, text)
        marks = fingerprint(text)
        known = [Paper.from_dict(r["paper"]) for r in records]
        if not paper.from_user and since and paper.year and paper.year < since:
            return f"publicado en {paper.year}, antes del año pedido", None
        if len(deduplicate([*known, paper])) <= len(known):
            return "repetido: ya está en la tabla", None
        if any(same_text(marks, r.get("marks", [])) for r in records):
            return "repetido: mismo texto con otro título", None
        if not text:
            return "sin texto ni resumen abierto, o escaneado", None
        reason = analyze.rejected(paper, self.options.required, self.options.exclude, text)
        if reason:
            return reason, None
        kind = analyze.classify(self.llm, paper, text)
        if kind == analyze.OTHER and not paper.from_user:
            return "no es un estudio ni una revisión", None
        kind = analyze.STUDY if kind == analyze.OTHER else kind
        self._complete_doi(paper)
        return "", {
            "n": number,
            "paper": paper.to_dict(),
            "basis": basis,
            "kind": kind,
            "fields": analyze.extract(self.llm, kind, text),
            "file": self._keep(paper, document, number) if basis != ABSTRACT else "",
            "marks": marks,
            "seconds": round(time.monotonic() - started, 1),
        }

    def _complete_doi(self, paper: Paper) -> None:
        if not paper.doi:
            try:
                paper.doi = find_doi(paper.title, self.settings.keys)
            except SourceError:
                pass

    def _keep(self, paper: Paper, document, number: int) -> str:
        """Save the open version of a paper; return its path inside the review folder."""
        found = find_document(paper, document)
        if not found:
            return ""
        surname = slug(split_name(next(iter(paper.authors), ""))[0] or "autor")
        name = f"{number:03d}_{surname}_{paper.year or 'sf'}_{slug(paper.title)[:50].strip('-')}"
        path = self.folder / DOCUMENTS / (name + found[1])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(found[0])
        return f"{DOCUMENTS}/{path.name}"
