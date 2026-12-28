"""Open international indexes: OpenAlex, Crossref, PubMed, DOAJ, arXiv, Semantic Scholar."""

import html
import re
import time
import xml.etree.ElementTree as ET
from urllib.parse import quote

from literature_review.models import Hits, Paper, compact, to_year
from literature_review.sources.http import get, paged

OPENALEX = "https://api.openalex.org/works"
OPENALEX_FIELDS = (
    "id,title,doi,publication_year,language,type,cited_by_count,authorships,ids,"
    "primary_location,best_oa_location,abstract_inverted_index,referenced_works,is_retracted"
)
SKIPPED_TYPES = {
    "paratext", "dataset", "component", "peer-review", "erratum", "grant", "editorial",
    "journal", "journal-issue", "supplementary-materials", "retraction", "libguides",
}


def strip_tags(text: str | None) -> str:
    """Remove markup and entities."""
    return html.unescape(re.sub(r"<[^>]+>", " ", text or "")).strip()


def _openalex_headers(keys):
    key = keys.get("OPENALEX_API_KEY")
    return {"Authorization": f"Bearer {key}"} if key else {}


def parse_openalex(data: dict) -> list[Paper]:
    """Convert an OpenAlex works page."""
    papers = []
    for work in data.get("results", []):
        if not work.get("title") or work.get("type") in SKIPPED_TYPES:
            continue
        place = work.get("primary_location") or {}
        free = work.get("best_oa_location") or {}
        words = sorted(
            (pos, word)
            for word, spots in (work.get("abstract_inverted_index") or {}).items()
            for pos in spots
        )
        pmcid = re.search(r"PMC\d+|(?<=articles/)\d+", (work.get("ids") or {}).get("pmcid") or "")
        papers.append(
            Paper(
                title=strip_tags(work["title"]),
                authors=[
                    a["author"]["display_name"]
                    for a in work.get("authorships", [])
                    if (a.get("author") or {}).get("display_name")
                ],
                year=work.get("publication_year"),
                doi=work.get("doi") or "",
                url=free.get("landing_page_url") or place.get("landing_page_url") or "",
                pdf_url=free.get("pdf_url") or "",
                abstract=strip_tags(" ".join(word for _, word in words)),
                venue=(place.get("source") or {}).get("display_name") or "",
                kind=work.get("type") or "",
                language=work.get("language") or "",
                cited_by=work.get("cited_by_count"),
                pmcid="PMC" + pmcid.group(0).removeprefix("PMC") if pmcid else "",
                references=[r.rsplit("/", 1)[-1] for r in work.get("referenced_works") or []],
                retracted=bool(work.get("is_retracted")),
            )
        )
    return papers


def openalex(query, limit, since, keys):
    """Search OpenAlex."""
    params = {"search": query, "per-page": min(limit, 100), "select": OPENALEX_FIELDS}
    if since:
        params["filter"] = f"from_publication_date:{since}-01-01"

    def page(cursor):
        extra = {"cursor": cursor} if cursor else {}
        data = get(OPENALEX, {**params, **extra}, _openalex_headers(keys)).json()
        meta = data.get("meta") or {}
        return (parse_openalex(data), len(data.get("results", [])), meta.get("count"),
                meta.get("next_cursor"))

    return paged(page, limit, "*" if limit > 100 else "")


def openalex_lookup(field, values, keys):
    """Fetch works by 'doi' or 'openalex' identifier."""
    papers = []
    values = [v for v in values if "|" not in v and "," not in v]
    for start in range(0, len(values), 40):
        params = {
            "filter": f"{field}:{'|'.join(values[start:start + 40])}",
            "per-page": 100,
            "select": OPENALEX_FIELDS,
        }
        papers += parse_openalex(get(OPENALEX, params, _openalex_headers(keys)).json())
    return papers


def find_doi(title: str, keys: dict) -> str:
    """Look up the DOI of a paper whose source did not give it, by its exact title."""
    params = {"search": re.sub(r"[^\w\s-]", " ", title), "per-page": 5, "select": OPENALEX_FIELDS}
    for paper in parse_openalex(get(OPENALEX, params, _openalex_headers(keys)).json()):
        if paper.doi and compact(paper.title) == compact(title):
            return paper.doi
    return ""


def parse_crossref(data: dict) -> list[Paper]:
    """Convert a Crossref works page."""
    papers = []
    for item in data["message"]["items"]:
        if not item.get("title") or item.get("type") in SKIPPED_TYPES:
            continue
        pdf = next(
            (
                x["URL"]
                for x in item.get("link") or []
                if x.get("content-type") == "application/pdf"
            ),
            "",
        )
        papers.append(
            Paper(
                title=strip_tags(item["title"][0]),
                authors=[
                    " ".join(filter(None, (a.get("given"), a.get("family")))) or a.get("name", "")
                    for a in item.get("author") or []
                ],
                year=to_year((item.get("issued") or {}).get("date-parts")),
                doi=item.get("DOI", ""),
                url=item.get("URL", ""),
                pdf_url=pdf,
                abstract=strip_tags(item.get("abstract")),
                venue=(item.get("container-title") or [""])[0],
                kind=item.get("type", ""),
                language=item.get("language") or "",
                cited_by=item.get("is-referenced-by-count"),
            )
        )
    return papers


def crossref(query, limit, since, keys):
    """Search Crossref."""
    params = {"query.bibliographic": query, "rows": min(limit, 1000)}
    if since:
        params["filter"] = f"from-pub-date:{since}"
    data = get("https://api.crossref.org/works", params).json()
    message = data["message"]
    return Hits(parse_crossref(data), message.get("total-results"), len(message["items"]))


def parse_pubmed(xml: str) -> list[Paper]:
    """Convert a PubMed efetch answer."""
    papers = []
    for item in ET.fromstring(xml).iter("PubmedArticle"):
        article = item.find("MedlineCitation/Article")
        if article is None or article.find("ArticleTitle") is None:
            continue
        ids = {
            x.get("IdType"): (x.text or "")
            for x in item.findall("PubmedData/ArticleIdList/ArticleId")
        }
        pubmed_id = item.findtext("MedlineCitation/PMID", "")
        types = " ".join(t.text or "" for t in article.iter("PublicationType")).lower()
        date = article.find("Journal/JournalIssue/PubDate")
        papers.append(
            Paper(
                title="".join(article.find("ArticleTitle").itertext()),
                authors=[
                    f"{a.findtext('ForeName', '')} {a.findtext('LastName', '')}".strip()
                    for a in article.iter("Author")
                    if a.findtext("LastName")
                ],
                year=to_year(" ".join(date.itertext()) if date is not None else ""),
                doi=ids.get("doi", ""),
                url=f"https://pubmed.ncbi.nlm.nih.gov/{pubmed_id}/",
                abstract=" ".join("".join(t.itertext()) for t in article.iter("AbstractText")),
                venue=article.findtext("Journal/Title", ""),
                kind="review" if "review" in types else "article",
                language=article.findtext("Language", ""),
                pmcid=ids.get("pmc", ""),
            )
        )
    return papers


def pubmed(query, limit, since, keys):
    """Search PubMed."""
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
    params = {
        "db": "pubmed", "term": query, "retmax": limit, "retmode": "json", "sort": "relevance",
    }
    if since:
        params |= {"datetype": "pdat", "mindate": since, "maxdate": 3000}
    found = get(base + "esearch.fcgi", params).json()["esearchresult"]
    ids = found.get("idlist", [])
    total = int(found["count"]) if str(found.get("count", "")).isdigit() else None
    time.sleep(0.4)

    def page(start):
        batch = ids[start : start + 200]
        if not batch:
            return [], 0, total, None
        params = {"db": "pubmed", "id": ",".join(batch), "retmode": "xml"}
        papers = parse_pubmed(get(base + "efetch.fcgi", params).text)
        if start + 200 < len(ids):
            time.sleep(0.4)
        return papers, len(batch), total, start + 200 if start + 200 < len(ids) else None

    return paged(page, limit, 0)


def parse_doaj(data: dict) -> list[Paper]:
    """Convert a DOAJ article page."""
    papers = []
    for row in data.get("results", []):
        item = row["bibjson"]
        ids = {i.get("type", "").lower(): i.get("id", "") for i in item.get("identifier", [])}
        journal = item.get("journal", {})
        papers.append(
            Paper(
                title=strip_tags(item.get("title")),
                authors=[a.get("name", "") for a in item.get("author", [])],
                year=to_year(item.get("year")),
                doi=ids.get("doi", ""),
                url=next((x["url"] for x in item.get("link", []) if x.get("url")), ""),
                abstract=strip_tags(item.get("abstract")),
                venue=journal.get("title", ""),
                kind="article",
                language=(journal.get("language") or [""])[0].lower(),
            )
        )
    return [p for p in papers if p.title]


def doaj(query, limit, since, keys):
    """Search DOAJ; a query with AND or OR is sent as it is."""
    boolean = re.search(r"\b(AND|OR)\b", query)
    terms = f"({query})" if boolean else " AND ".join(query.split())
    if since:
        terms += f" AND bibjson.year:[{since} TO 3000]"
    url = "https://doaj.org/api/search/articles/" + quote(terms, safe="")
    size = min(limit, 100)

    def page(number):
        if number > 1:
            time.sleep(1)
        data = get(url, {"pageSize": size, "page": number}, retries=4).json()  # often answers 502
        received = len(data.get("results", []))
        # The server may give fewer than asked per page, so only its total ends the search
        return parse_doaj(data), received, data.get("total"), number + 1

    return paged(page, min(limit, 1000), 1)  # DOAJ gives no more than 1000 results


def parse_arxiv(xml: str) -> list[Paper]:
    """Convert an arXiv Atom feed."""
    ns = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom"}
    papers = []
    for entry in ET.fromstring(xml).findall("a:entry", ns):
        page = entry.findtext("a:id", "", ns)
        papers.append(
            Paper(
                title=entry.findtext("a:title", "", ns),
                authors=[a.findtext("a:name", "", ns) for a in entry.findall("a:author", ns)],
                year=to_year(entry.findtext("a:published", "", ns)),
                doi=entry.findtext("x:doi", "", ns),
                url=page,
                pdf_url=page.replace("/abs/", "/pdf/").replace("http://", "https://"),
                abstract=entry.findtext("a:summary", "", ns),
                venue="arXiv",
                kind="preprint",
                language="en",
            )
        )
    return papers


def arxiv(query, limit, since, keys):
    """Search arXiv, waiting between calls as its terms ask.

    A query that already names its fields, such as all:, is sent as it is.
    """
    terms = query if "all:" in query else " AND ".join(f"all:{word}" for word in query.split())
    size = min(limit, 500)

    def page(start):
        params = {"search_query": terms, "max_results": size, "sortBy": "relevance"}
        if start:
            params["start"] = start
        answer = get("https://export.arxiv.org/api/query", params, timeout=45, retries=4)
        time.sleep(3)
        count = re.search(r"totalResults[^>]*>(\d+)<", answer.text)
        total = int(count.group(1)) if count else None
        papers = parse_arxiv(answer.text)
        return papers, len(papers), total, start + size if len(papers) == size else None

    return paged(page, limit, 0)


def parse_semantic_scholar(data: dict) -> list[Paper]:
    """Convert a Semantic Scholar search page."""
    papers = []
    for item in data.get("data") or []:
        ids = item.get("externalIds") or {}
        pmcid = str(ids.get("PubMedCentral") or "")
        papers.append(
            Paper(
                title=item.get("title") or "",
                authors=[a.get("name", "") for a in item.get("authors") or []],
                year=item.get("year"),
                doi=ids.get("DOI") or "",
                url=item.get("url") or "",
                pdf_url=(item.get("openAccessPdf") or {}).get("url") or "",
                abstract=item.get("abstract") or "",
                venue=item.get("venue") or "",
                kind="review" if "Review" in (item.get("publicationTypes") or []) else "",
                cited_by=item.get("citationCount"),
                pmcid="PMC" + pmcid.removeprefix("PMC") if pmcid else "",
            )
        )
    return [p for p in papers if p.title]


def semantic_scholar(query, limit, since, keys):
    """Search Semantic Scholar at no more than one request per second."""
    key = keys.get("SEMANTIC_SCHOLAR_API_KEY")
    params = {
        "query": query,
        "limit": min(limit, 100),
        "fields": "title,abstract,year,authors,externalIds,venue,citationCount,"
        "openAccessPdf,publicationTypes,url",
    }
    if since:
        params["year"] = f"{since}-"
    answer = get(
        "https://api.semanticscholar.org/graph/v1/paper/search",
        params,
        {"x-api-key": key} if key else {},
        retries=4,
        redirects=not key,
    )
    time.sleep(1.1)
    data = answer.json()
    return Hits(parse_semantic_scholar(data), data.get("total"), len(data.get("data") or []))
