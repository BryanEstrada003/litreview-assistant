"""Academic source connectors and their registry."""

from dataclasses import dataclass
from typing import Callable

from literature_review.sources import open_indexes, regional, scopus


@dataclass(frozen=True)
class Source:
    """How to call one connector."""

    name: str
    label: str
    search: Callable
    languages: tuple[str, ...]
    key: str = ""


_ALL = (
    Source("openalex", "OpenAlex", open_indexes.openalex, ("es", "en", "pt")),
    Source("scopus", "Scopus", scopus.scopus, ("en", "es"), key="SCOPUS_API_KEY"),
    Source("espol", "Repositorio ESPOL", regional.espol, ("es",)),
    Source("rte", "Revista Tecnológica ESPOL", regional.rte, ("es",)),
    Source("lareferencia", "LA Referencia", regional.lareferencia, ("es", "pt")),
    Source("revistas", "AmeliCA, Redalyc y SciELO", regional.journals, ("es",)),
    Source("crossref", "Crossref", open_indexes.crossref, ("en", "es")),
    Source("pubmed", "PubMed", open_indexes.pubmed, ("en",)),
    Source("doaj", "DOAJ", open_indexes.doaj, ("es", "en", "pt")),
    Source("semanticscholar", "Semantic Scholar", open_indexes.semantic_scholar, ("en",)),
    Source("arxiv", "arXiv", open_indexes.arxiv, ("en",)),
)
SOURCES = {source.name: source for source in _ALL}
