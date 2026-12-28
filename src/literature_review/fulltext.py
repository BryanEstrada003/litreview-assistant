"""Obtain the readable text of a paper from open versions only."""

import html
import re
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from literature_review.models import Paper, clean_doi, compact, fold, is_cut, to_year
from literature_review.sources.http import SourceError, get

FULL, PARTIAL, ABSTRACT = "texto completo", "texto parcial", "solo resumen"
MIN_FULL = 6000
MIN_ABSTRACT = 250
MAX_CHARS = 65_000
READ_SECONDS = 75
Document = tuple[bytes, str]
EUROPE_PMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/"
NCBI_PMC = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
# Pages that describe a paper but never hold its text
INDEX_PAGES = re.compile(r"//(www\.)?(scopus\.com|semanticscholar\.org|pubmed\.ncbi)")
SECTIONS = (
    r"introduc",
    r"metodolog|materiales y metodos|materials and methods|methodology|\bmethods\b|\bmetodos\b",
    r"resultados|\bresults\b",
    r"conclus",
    r"referencias|\breferences\b|bibliograf",
)


def pdf_to_text(source: bytes | Path) -> str:
    """Extract text from a PDF; scanned documents give almost nothing."""
    with tempfile.TemporaryDirectory(prefix="litreview-") as folder:
        path = source
        if isinstance(source, bytes):
            path = Path(folder) / "paper.pdf"
            path.write_bytes(source)
        try:
            done = subprocess.run(
                ["pdftotext", "-enc", "UTF-8", str(path), "-"], capture_output=True, timeout=90
            )
        except (OSError, subprocess.SubprocessError):
            return ""
    return done.stdout.decode("utf-8", errors="replace").replace("\x0c", "\n")


def html_to_text(page: str) -> str:
    """Return the visible text of a web page."""
    soup = BeautifulSoup(page, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer", "noscript", "form"]):
        tag.decompose()
    return re.sub(r"[ \t\r\f\v]+", " ", re.sub(r"\s*\n\s*", "\n", soup.get_text("\n"))).strip()


def page_metadata(page: str) -> dict[str, list[str]]:
    """Collect the citation and Dublin Core tags journals publish for indexers."""
    found: dict[str, list[str]] = {}
    for tag in BeautifulSoup(page, "html.parser").find_all("meta"):
        name = (tag.get("name") or tag.get("property") or "").lower()
        if tag.get("content"):
            found.setdefault(name, []).append(tag["content"].strip())
    return found


def looks_full(text: str) -> bool:
    """Tell a whole article from a landing page."""
    plain = fold(text)
    return len(text) >= MIN_FULL and sum(bool(re.search(s, plain)) for s in SECTIONS) >= 3


def mentions_title(text: str, title: str) -> bool:
    """Check that a download really is the requested paper."""
    words = {w for w in re.findall(r"\w+", fold(title)) if len(w) > 3}
    start = set(re.findall(r"\w+", fold(text[:20_000])))
    return not words or len(words & start) / len(words) >= 0.6


def trim(text: str) -> tuple[str, bool]:
    """Drop the reference list and shorten long documents; tell whether it was cut."""
    heads = list(
        re.finditer(
            r"(?im)^[\s\d.]*(references|referencias|bibliograf[ií]a|referencias bibliogr[aá]ficas"
            r"|literatura citada|literature cited|refer[eê]ncias)\s*:?\s*$",
            text,
        )
    )
    if heads and heads[-1].start() > len(text) * 0.4:
        text = text[: heads[-1].start()]
    if len(text) <= MAX_CHARS:
        return text, False
    head = int(MAX_CHARS * 0.7)
    return f"{text[:head]}\n[...]\n{text[-(MAX_CHARS - head):]}", True


def _espol_text(paper: Paper) -> str:
    """Read the text DSpace already extracted from the deposited file."""
    texts = []
    bundles = get(paper.espol_bundles).json()["_embedded"]["bundles"]
    for bundle in bundles:
        if bundle["name"] == "TEXT":
            files = get(bundle["_links"]["bitstreams"]["href"]).json()["_embedded"]["bitstreams"]
            for item in files[:6]:
                texts.append(get(item["_links"]["content"]["href"], timeout=60).text)
    return max(texts, key=len, default="")


def _europe_pmc_text(paper: Paper) -> str:
    """Read the open XML version kept by Europe PMC."""
    pmcid = paper.pmcid
    if not pmcid and paper.doi:
        params = {"query": f'DOI:"{paper.doi}"', "format": "json", "pageSize": 1}
        rows = get(EUROPE_PMC + "search", params).json()["resultList"]["result"]
        if rows and rows[0].get("isOpenAccess") == "Y":
            pmcid = rows[0].get("pmcid", "")
    if not pmcid:
        return ""
    paper.pmcid = pmcid
    for url, params in (
        (f"{EUROPE_PMC}{pmcid}/fullTextXML", None),
        (NCBI_PMC, {"db": "pmc", "id": pmcid.removeprefix("PMC"), "retmode": "xml"}),
    ):
        try:
            text = pmc_blocks(get(url, params, timeout=15, retries=0, limit=30).content)
        except (SourceError, ET.ParseError):
            continue
        if text:
            return text
    return ""


def pmc_blocks(xml: bytes) -> str:
    """Return the paragraphs of a PubMed Central article, alone or inside a set."""
    root = ET.fromstring(xml)
    article = root if root.tag == "article" else root.find("article")
    blocks = []
    for part in ("front/article-meta", "body"):
        node = article.find(part) if article is not None else None
        if node is not None:
            for block in node.iter():
                if block.tag in ("article-title", "title", "p", "td", "th"):
                    blocks.append(" ".join("".join(block.itertext()).split()))
    return "\n".join(blocks)


def complete(paper: Paper, meta: dict[str, list[str]]) -> None:
    """Fill what a web search result lacks with the tags of its own page."""
    title = next(iter(meta.get("citation_title", [])), "")
    if is_cut(paper.title):
        if not compact(title).startswith(compact(paper.title)):
            return
        paper.title = " ".join(title.split())
    elif not title or not mentions_title(title, paper.title):
        return
    paper.authors = paper.authors or meta.get("citation_author", [])
    dates = meta.get("citation_publication_date") or meta.get("citation_date") or [""]
    paper.year = paper.year or to_year(dates[0])
    paper.doi = paper.doi or clean_doi(meta.get("citation_doi", [""])[0])


def _europe_pmc_document(paper: Paper) -> tuple[str, Document | None]:
    text = _europe_pmc_text(paper)
    body = "".join(f"<p>{html.escape(line)}</p>" for line in text.splitlines())
    page = f"<h1>{html.escape(paper.title)}</h1><p>{html.escape(paper.link)}</p>{body}"
    return text, (page.encode("utf-8"), ".html") if text else None


def _web_text(url: str, paper: Paper, follow: bool = True) -> tuple[str, Document | None]:
    """Read a PDF or web page, following the PDF link a journal page declares."""
    answer = get(url, timeout=20, retries=0, limit=45)
    if answer.content[:1024].lstrip().startswith(b"%PDF"):
        return pdf_to_text(answer.content), (answer.content, ".pdf")
    page = answer.text
    meta = page_metadata(page)
    complete(paper, meta)
    for name in ("citation_abstract", "dc.description", "dcterms.abstract", "og:description"):
        for value in meta.get(name, []):
            if len(value) > max(len(paper.abstract), MIN_ABSTRACT):
                paper.abstract = " ".join(html_to_text(value).split())
    links = [urljoin(answer.url, link) for link in meta.get("citation_pdf_url", [])[:2]]
    if links and not paper.pdf_url:
        paper.pdf_url = links[0]
    text = html_to_text(page)
    if looks_full(text) and mentions_title(text, paper.title):
        return text, (page.encode("utf-8"), ".html")
    if follow:
        for link in links:
            try:
                return _web_text(link, paper, follow=False)
            except SourceError:
                continue
    return "", None


def read_paper(paper: Paper) -> tuple[str, str, Document | None]:
    """Return text, basis and file; the text is empty when nothing readable is open."""
    if paper.local_path:
        text = pdf_to_text(Path(paper.local_path))
        if len(text.strip()) >= 1500:
            text, cut = trim(text)
            return text, PARTIAL if cut else FULL, None
    attempts = []
    if paper.espol_bundles:
        attempts.append(lambda: (_espol_text(paper), None))
    if paper.pmcid or paper.doi:
        attempts.append(lambda: _europe_pmc_document(paper))
    doi_page = f"https://doi.org/{paper.doi}" if paper.doi else ""
    for url in list(dict.fromkeys((paper.pdf_url, paper.url, doi_page, *paper.other_urls)))[:6]:
        if url.startswith(("http://", "https://")) and not INDEX_PAGES.search(url):
            attempts.append(lambda url=url: _web_text(url, paper))
    started = time.monotonic()
    for attempt in attempts:
        if time.monotonic() - started > READ_SECONDS:
            break
        try:
            text, document = attempt()
        except (SourceError, KeyError, ET.ParseError, ValueError):
            continue
        if looks_full(text) and mentions_title(text, paper.title):
            text, cut = trim(text)
            return text, PARTIAL if cut else FULL, document
    if len(paper.abstract) >= MIN_ABSTRACT:
        return f"{paper.title}\n\n{paper.abstract}", ABSTRACT, None
    return "", "", None


def _is_pdf(content: bytes) -> bool:
    return content[:1024].lstrip().startswith(b"%PDF")


def find_document(paper: Paper, document: Document | None) -> Document | None:
    """Return the file to keep: the PDF when there is an open one, else the web page read."""
    if paper.local_path:
        return Path(paper.local_path).read_bytes(), ".pdf"
    if document and document[1] == ".pdf":
        return document
    if paper.espol_bundles:
        try:
            for bundle in get(paper.espol_bundles).json()["_embedded"]["bundles"]:
                if bundle["name"] != "ORIGINAL":
                    continue
                files = get(bundle["_links"]["bitstreams"]["href"]).json()["_embedded"]
                for item in files["bitstreams"][:6]:
                    if item["name"].lower().endswith(".pdf"):
                        content = get(item["_links"]["content"]["href"], timeout=60).content
                        if _is_pdf(content):
                            return content, ".pdf"
        except (SourceError, KeyError):
            pass
    links = [paper.pdf_url]
    if paper.pmcid:
        links.append(f"https://europepmc.org/articles/{paper.pmcid}?pdf=render")
    links += [link for link in paper.other_urls if "pdf" in link.lower()]
    for link in list(dict.fromkeys(links))[:4]:
        if not link.startswith(("http://", "https://")):
            continue
        try:
            content = get(link, timeout=20, retries=0, limit=60).content
        except SourceError:
            continue
        if _is_pdf(content) and mentions_title(pdf_to_text(content), paper.title):
            return content, ".pdf"
    return (_plain_page(document[0]), ".html") if document else None


def _plain_page(content: bytes) -> bytes:
    """Remove the active parts of a web page before it is saved to disk."""
    soup = BeautifulSoup(content, "html.parser")
    active = ["script", "iframe", "object", "embed", "form", "base", "link", "noscript", "meta"]
    for tag in soup(active):
        tag.decompose()
    for tag in soup.find_all(True):
        for name in list(tag.attrs):
            value = str(tag.attrs[name]).strip().lower()
            if name.lower().startswith("on") or value.startswith("javascript:"):
                del tag.attrs[name]
    return b'<!DOCTYPE html><meta charset="utf-8">' + str(soup).encode("utf-8")
