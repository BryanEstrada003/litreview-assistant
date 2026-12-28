"""Latin American sources: ESPOL, LA Referencia, and AmeliCA, Redalyc and SciELO."""

import re
import time
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from literature_review.models import Paper, to_year
from literature_review.sources.http import SourceError, get, paged

ESPOL = "https://www.dspace.espol.edu.ec/server/api"
SITES = (
    "portal.amelica.org",
    "redalyc.org",
    "scielo.org",
    "scielo.senescyt.gob.ec",
    "scielo.org.co",
    "scielo.org.mx",
    "scielo.sa.cr",
)
WEB_BACKENDS = ("yahoo", "duckduckgo", "startpage", "mojeek")


def parse_espol(data: dict) -> list[Paper]:
    """Convert a DSpace 7 discovery page."""
    papers = []
    found = data["_embedded"]["searchResult"]["_embedded"].get("objects", [])
    for row in found:
        item = row["_embedded"]["indexableObject"]
        meta = item.get("metadata", {})

        def first(name, meta=meta):
            return (meta.get(name) or [{}])[0].get("value", "")

        papers.append(
            Paper(
                title=first("dc.title") or item.get("name", ""),
                authors=[a["value"] for a in meta.get("dc.contributor.author", [])],
                year=to_year(first("dc.date.issued")),
                doi=first("dc.identifier.doi"),
                url=first("dc.identifier.uri")
                or f"https://www.dspace.espol.edu.ec/handle/{item.get('handle')}",
                abstract=max(
                    (a["value"] for a in meta.get("dc.description.abstract", [])),
                    key=len,
                    default="",
                ),
                venue="Repositorio ESPOL",
                kind=first("dc.type"),
                language=first("dc.language.iso"),
                espol_bundles=item["_links"]["bundles"]["href"],
            )
        )
    return [p for p in papers if p.title]


def espol(query, limit, since, keys):
    """Search the ESPOL repository."""
    params = {"dsoType": "item", "size": min(limit, 100), "query": query}
    if since:
        params["f.dateIssued"] = f"[{since} TO 2100],equals"

    def page(number):
        extra = {"page": number} if number else {}
        data = get(f"{ESPOL}/discover/search/objects", {**params, **extra}).json()
        result = data["_embedded"]["searchResult"]
        info = result.get("page") or {}
        received = len(result["_embedded"].get("objects", []))
        following = number + 1 if number + 1 < info.get("totalPages", 0) else None
        return parse_espol(data), received, info.get("totalElements"), following

    return paged(page, limit, 0)


def parse_rte(page: str) -> list[Paper]:
    """Convert a results page of Revista Tecnológica ESPOL."""
    papers = []
    for card in BeautifulSoup(page, "html.parser").select(".obj_article_summary"):
        link = card.select_one(".title a")
        if not link:
            continue
        pdf = card.select_one("a.obj_galley_link.pdf")
        authors = card.select_one(".authors")
        date = card.select_one(".published")
        papers.append(
            Paper(
                title=link.get_text(" ", strip=True),
                authors=[a.strip() for a in authors.get_text().split(",")] if authors else [],
                year=to_year(date.get_text() if date else ""),
                url=link["href"],
                pdf_url=pdf["href"].replace("/view/", "/download/") if pdf else "",
                venue="Revista Tecnológica ESPOL",
                kind="article",
            )
        )
    return papers


def rte(query, limit, since, keys):
    """Search Revista Tecnológica ESPOL."""
    url = "https://rte.espol.edu.ec/index.php/tecnologica/es/search/search"
    return parse_rte(get(url, {"query": query}).text)[:limit]


def parse_lareferencia(data: dict) -> list[Paper]:
    """Convert a LA Referencia (VuFind) page."""
    papers = []
    for item in data.get("records") or []:
        people = item.get("authors") or {}
        names = []
        for group in ("primary", "secondary"):
            names += list(people.get(group) or {})
        papers.append(
            Paper(
                title=item.get("title") or "",
                authors=names,
                year=to_year(item.get("publicationDates")),
                url=next((u["url"] for u in item.get("urls") or [] if u.get("url")), ""),
                abstract=" ".join(item.get("summary") or []),
                venue="LA Referencia",
                kind=(item.get("formats") or [""])[0],
                language=(item.get("languages") or [""])[0],
            )
        )
    return [p for p in papers if p.title]


def lareferencia(query, limit, since, keys):
    """Search the Latin American network of open repositories."""
    names = ("id", "title", "authors", "urls", "publicationDates", "summary", "formats", "languages")
    params = [("lookfor", query), ("type", "AllFields"), ("limit", min(limit, 100))]
    params += [("field[]", name) for name in names]
    if since:
        params.append(("filter[]", f"publishDate:[{since} TO 2100]"))
    size = min(limit, 100)

    def page(number):
        extra = [("page", number)] if number > 1 else []
        url = "https://www.lareferencia.info/vufind/api/v1/search"
        data = get(url, params + extra).json()
        received = len(data.get("records") or [])
        following = number + 1 if received == size else None
        return parse_lareferencia(data), received, data.get("resultCount"), following

    return paged(page, limit, 1)


def web_search(query: str, limit: int) -> list[dict]:
    """Search the general web, trying one engine after another."""
    from ddgs import DDGS

    for backend in WEB_BACKENDS:
        try:
            rows = DDGS(timeout=15).text(query, max_results=limit, backend=backend)
        except Exception:  # ddgs raises its own errors for "no results" and for blocks
            continue
        rows = [r for r in rows if str(r.get("href", "")).startswith("http")]
        if rows:
            return rows
    return []


def journals(query, limit, since, keys):
    """Find AmeliCA, Redalyc and SciELO articles, whose own search blocks programs."""
    papers = []
    for site in SITES:
        for row in web_search(f"{query} site:{site}", min(limit, 10)):
            host = urlparse(row["href"]).netloc
            if not host.endswith(site) or host.startswith("search."):
                continue
            title = re.sub(
                r"\s*[-|–]\s*(SciELO|Redalyc|AmeliCA|Portal).*$", "", row.get("title", ""), flags=re.I
            )
            title = re.sub(r"^\[?PDF\]?\s*|^Redalyc\.", "", title)
            pdf = row["href"] if "pdf" in row["href"].lower() else ""
            papers.append(
                Paper(title=title, url=row["href"], pdf_url=pdf, snippet=row.get("body", ""),
                      venue=host.removeprefix("www."))
            )
        time.sleep(0.5)
    if not papers:
        raise SourceError("el buscador web no dio resultados")
    return papers
