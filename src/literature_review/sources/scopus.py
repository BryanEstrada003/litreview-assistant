"""Scopus, through the official Elsevier API and the user's own key."""

from literature_review.models import Hits, Paper, to_year
from literature_review.sources.http import SourceError, get

PAGE = 25
MOST = 5000  # the API gives nothing beyond this position


def parse_scopus(data: dict) -> list[Paper]:
    """Convert a Scopus search page in the STANDARD or COMPLETE view."""
    papers = []
    for item in data.get("search-results", {}).get("entry", []):
        if not item.get("dc:title"):
            continue
        authors = [a.get("authname", "") for a in item.get("author") or []]
        cited = item.get("citedby-count")
        papers.append(
            Paper(
                title=item["dc:title"],
                authors=authors or [a for a in [item.get("dc:creator")] if a],
                year=to_year(item.get("prism:coverDate")),
                doi=item.get("prism:doi") or "",
                url=next(
                    (x["@href"] for x in item.get("link", []) if x.get("@ref") == "scopus"), ""
                ),
                abstract=item.get("dc:description") or "",
                venue=item.get("prism:publicationName") or "",
                kind=(item.get("subtypeDescription") or "").lower(),
                cited_by=int(cited) if str(cited or "").isdigit() else None,
            )
        )
    return papers


def scopus(query, limit, since, keys):
    """Search Scopus page by page, as it gives at most 25 results at a time."""
    papers, total, fetched = [], None, 0
    for start in range(0, min(limit, MOST), PAGE):
        try:
            count = min(PAGE, limit - start)
            page, received, total = _page(query, count, start, since, keys)
        except SourceError:
            if papers:
                break
            raise
        papers += page
        fetched += received
        if received < count:
            break
    return Hits(papers, total, fetched)


def _page(query, count, start, since, keys):
    """Return one page and its number of entries, without abstracts if the key allows no more."""
    headers = {"X-ELS-APIKey": keys["SCOPUS_API_KEY"], "Accept": "application/json"}
    if keys.get("SCOPUS_INSTTOKEN"):
        headers["X-ELS-Insttoken"] = keys["SCOPUS_INSTTOKEN"]
    terms = f"TITLE-ABS-KEY({query})"
    if since:
        terms += f" AND PUBYEAR > {since - 1}"
    params = {"query": terms, "count": count, "start": start, "sort": "relevancy",
              "view": "COMPLETE"}
    url = "https://api.elsevier.com/content/search/scopus"
    try:
        answer = get(url, params, headers, redirects=False)
    except SourceError as error:
        if str(error) not in ("HTTP 401", "HTTP 403"):
            raise
        params["view"] = "STANDARD"
        try:
            answer = get(url, params, headers, redirects=False)
        except SourceError as second:
            if str(second) in ("HTTP 401", "HTTP 403"):
                raise SourceError(
                    f"{second}: clave no aceptada; prueba con la VPN de tu universidad"
                ) from second
            raise
    data = answer.json()
    results = data.get("search-results", {})
    count = str(results.get("opensearch:totalResults", ""))
    total = int(count) if count.isdigit() else None
    entries = [e for e in results.get("entry", []) if "error" not in e]
    return parse_scopus(data), len(entries), total
