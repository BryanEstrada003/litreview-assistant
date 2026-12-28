"""Documents the user adds: PDF files, links, DOIs and BibTeX, RIS or Scopus CSV exports."""

import csv
import re
import unicodedata
from pathlib import Path

from literature_review.fulltext import mentions_title, page_metadata, pdf_to_text
from literature_review.models import Paper, ReviewError, clean_doi, to_year
from literature_review.sources.http import SourceError, get
from literature_review.sources.open_indexes import openalex_lookup

ACCENTS = {"'": "\u0301", "`": "\u0300", "^": "\u0302", '"': "\u0308", "~": "\u0303", "c": "\u0327"}


def _plain_latex(text: str) -> str:
    text = re.sub(r"\\([ij])(?![A-Za-z])", r"\1", text)
    text = re.sub(
        r"\\(['`^\"~]|c(?=[\s{]))\s*\{?\s*([A-Za-z])\}?",
        lambda m: unicodedata.normalize("NFC", m.group(2) + ACCENTS[m.group(1)]),
        text,
    )
    return re.sub(r"\s+", " ", text.replace("\\&", "&").replace("{", "").replace("}", "")).strip()


def parse_bibtex(text: str) -> list[Paper]:
    """Read the entries of a BibTeX file."""
    papers = []
    for start in re.finditer(r"@(\w+)\s*\{\s*[^,\s]*\s*,", text):
        fields, pos = {}, start.end()
        while match := re.compile(r"\s*,?\s*([\w-]+)\s*=\s*").match(text, pos):
            pos = end = match.end()
            if text[pos : pos + 1] in ("{", '"'):
                quoted, depth, end = text[pos] == '"', 0, pos + 1
                while end < len(text):
                    char = text[end]
                    if char == "\\":
                        end += 1
                    elif char == '"' and quoted and depth == 0:
                        break
                    elif char == "{":
                        depth += 1
                    elif char == "}":
                        if depth == 0:
                            break
                        depth -= 1
                    end += 1
                value, pos = text[pos + 1 : end], end + 1
            else:
                end = re.compile(r"[^,}\n]*").match(text, pos).end()
                value, pos = text[pos:end], end
            fields[match.group(1).lower()] = _plain_latex(value)
        if fields.get("title"):
            papers.append(
                Paper(
                    title=fields["title"],
                    authors=[a for a in re.split(r"\s+and\s+", fields.get("author", "")) if a],
                    year=to_year(fields.get("year") or fields.get("date")),
                    doi=fields.get("doi", ""),
                    url=fields.get("url", ""),
                    abstract=fields.get("abstract", ""),
                    venue=fields.get("journal") or fields.get("booktitle", ""),
                    kind=start.group(1).lower(),
                )
            )
    return papers


def parse_ris(text: str) -> list[Paper]:
    """Read the entries of an RIS file."""
    papers, entry = [], {}
    for line in text.splitlines():
        match = re.match(r"^\ufeff?([A-Z][A-Z0-9])\s{1,2}-\s?(.*)$", line)
        if not match:
            continue
        tag, value = match.group(1), match.group(2).strip()
        if tag != "ER":
            entry.setdefault(tag, []).append(value)
            continue

        def first(*tags, entry=entry):
            return next((entry[t][0] for t in tags if entry.get(t)), "")

        if first("TI", "T1"):
            papers.append(
                Paper(
                    title=first("TI", "T1"),
                    authors=entry.get("AU") or entry.get("A1") or [],
                    year=to_year(first("PY", "Y1", "DA")),
                    doi=first("DO"),
                    url=first("UR", "L1"),
                    abstract=first("AB", "N2"),
                    venue=first("JO", "JF", "T2"),
                )
            )
        entry = {}
    return papers


def parse_scopus_csv(path: Path) -> list[Paper]:
    """Read a CSV exported from the Scopus website."""
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [
            Paper(
                title=row["Title"],
                authors=[a.strip() for a in (row.get("Authors") or "").split(";") if a.strip()],
                year=to_year(row.get("Year")),
                doi=row.get("DOI") or "",
                url=row.get("Link") or "",
                abstract=(row.get("Abstract") or "").replace("[No abstract available]", ""),
                venue=row.get("Source title") or "",
                kind=(row.get("Document Type") or "").lower(),
            )
            for row in csv.DictReader(handle)
            if row.get("Title")
        ]


def _from_text(text: str, fallback: str, keys: dict) -> Paper:
    """Identify a PDF by the DOI on its first page, else by its first long line."""
    doi = clean_doi(text[:6000])
    if doi:
        try:
            for paper in openalex_lookup("doi", [doi], keys):
                if mentions_title(text, paper.title):
                    return paper
        except SourceError:
            pass
    lines = [" ".join(line.split()) for line in text[:4000].splitlines()]
    title = next((x for x in lines if len(x) >= 30 and "http" not in x and "@" not in x), fallback)
    return Paper(title=title, year=to_year(text[:3000]))


def _from_link(url: str, keys: dict) -> Paper:
    answer = get(url, timeout=40)
    if answer.content[:1024].lstrip().startswith(b"%PDF"):
        paper = _from_text(pdf_to_text(answer.content), url.rsplit("/", 1)[-1], keys)
        paper.url, paper.pdf_url = paper.url or url, url
        return paper
    meta = page_metadata(answer.text)

    def first(*names):
        return next((meta[n][0] for n in names if meta.get(n)), "")

    title = first("citation_title", "dc.title", "og:title")
    if not title:
        raise ReviewError(f"No pude identificar el artículo en {url}. Prueba a agregar su PDF.")
    return Paper(
        title=title,
        authors=meta.get("citation_author") or meta.get("dc.creator") or [],
        year=to_year(first("citation_publication_date", "citation_date", "dc.date")),
        doi=first("citation_doi", "dc.identifier.doi"),
        url=url,
        pdf_url=first("citation_pdf_url"),
        abstract=first("citation_abstract", "dc.description"),
        venue=first("citation_journal_title", "dc.source"),
    )


def load_item(item: str, keys: dict) -> list[Paper]:
    """Turn one user-supplied item into papers."""
    item = item.strip()
    try:
        if re.match(r"https?://", item) and "doi.org/" not in item:
            papers = [_from_link(item, keys)]
        elif clean_doi(item) and not Path(item).expanduser().exists():
            papers = openalex_lookup("doi", [clean_doi(item)], keys)
        else:
            papers = _from_file(Path(item).expanduser().resolve(), keys)
    except SourceError as error:
        raise ReviewError(f"No pude abrir {item}: {error}") from error
    if not papers:
        raise ReviewError(f"No encontré ningún artículo en {item}")
    for paper in papers:
        paper.from_user = True
        paper.sources = ["Agregado por ti"]
    return papers


def _from_file(path: Path, keys: dict) -> list[Paper]:
    if not path.is_file():
        raise ReviewError(f"No existe el archivo {path}")
    kind = path.suffix.lower()
    if kind == ".pdf":
        paper = _from_text(pdf_to_text(path), path.stem, keys)
        paper.local_path = str(path)
        return [paper]
    if kind == ".csv":
        return parse_scopus_csv(path)
    if kind in (".bib", ".ris"):
        text = path.read_text(encoding="utf-8", errors="replace")
        return parse_bibtex(text) if kind == ".bib" else parse_ris(text)
    raise ReviewError(f"Formato no admitido: {path.name}. Usa PDF, BIB, RIS o CSV de Scopus.")
