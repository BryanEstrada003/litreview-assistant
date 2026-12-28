"""Data structures shared by every stage of a review."""

import re
import unicodedata
from dataclasses import asdict, dataclass, field, fields


class Hits(list):
    """Papers of one search, with what the source says about how many there are."""

    def __init__(self, papers=(), total: int | None = None, fetched: int | None = None):
        """Keep the total, None if the source does not tell, and the number of raw entries."""
        super().__init__(papers)
        self.total = total
        self.fetched = len(self) if fetched is None else fetched


class Paused(Exception):
    """The review waits for the user to complete a file."""

    def __init__(self, message: str, path=None):
        """Keep the file that the user has to open."""
        super().__init__(message)
        self.path = path


class ReviewError(Exception):
    """A problem the user can act on; the message is shown as is."""


class BadAnswer(ReviewError):
    """The model answered with something that cannot be read."""


class Cancelled(Exception):
    """The user stopped the review."""


def fold(text: str) -> str:
    """Lower-case text and strip its accents."""
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def compact(text: str) -> str:
    """Keep only letters and digits, so line breaks and hyphenation do not matter."""
    return re.sub(r"[\W_]+", "", fold(text))


def clean_doi(doi: str | None) -> str:
    """Return the bare lower-case DOI, or an empty string."""
    match = re.search(r"10\.\d{4,9}/\S+", doi or "")
    return match.group(0).rstrip(".,;)").lower() if match else ""


def is_cut(title: str) -> bool:
    """Tell whether a search engine shortened this title."""
    return bool(re.search(r"(\.\.\.|…)\s*$", title))


def split_name(name: str) -> tuple[str, str]:
    """Split a name into surname and the rest, also in the 'Mora J.A.' style of Scopus."""
    if "," in name:
        surname, rest = name.split(",", 1)
        return surname.strip(), rest.strip()
    parts = name.split()
    initials = []
    while len(parts) > 1 and ("." in parts[-1] or len(parts[-1]) == 1):
        initials.insert(0, parts.pop())
    if initials:
        return " ".join(parts), " ".join(initials)
    return (parts[-1], " ".join(parts[:-1])) if parts else ("", "")


def to_year(value) -> int | None:
    """Pull a four-digit year out of any date-like value."""
    match = re.search(r"\b(1[89]\d\d|20\d\d)", str(value or ""))
    return int(match.group(1)) if match else None


RETRACTED = re.compile(r"\W*(retracted|retraction|retractado|retratado)\b", re.I)


@dataclass
class Paper:
    """One document found by a source or supplied by the user."""

    title: str
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    doi: str = ""
    url: str = ""
    other_urls: list[str] = field(default_factory=list)
    pdf_url: str = ""
    abstract: str = ""
    snippet: str = ""
    venue: str = ""
    kind: str = ""
    language: str = ""
    cited_by: int | None = None
    pmcid: str = ""
    sources: list[str] = field(default_factory=list)
    references: list[str] = field(default_factory=list)
    local_path: str = ""
    espol_bundles: str = ""
    rank_score: float = 0.0
    relevance: int | None = None
    from_user: bool = False
    retracted: bool = False

    def __post_init__(self):
        """Normalise the identifying fields."""
        self.title = re.sub(r"\s+", " ", self.title or "").strip()
        self.abstract = re.sub(r"\s+", " ", self.abstract or "").strip()
        self.doi = clean_doi(self.doi)
        self.retracted = self.retracted or bool(RETRACTED.match(self.title))

    def to_dict(self) -> dict:
        """Return a JSON-serialisable copy."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Paper":
        """Rebuild a paper saved with to_dict."""
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in names})

    @property
    def link(self) -> str:
        """Best link to show to a reader."""
        return f"https://doi.org/{self.doi}" if self.doi else (self.url or self.pdf_url)
