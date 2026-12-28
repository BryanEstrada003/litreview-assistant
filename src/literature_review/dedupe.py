"""Merge the same document found by several sources."""

import re
import zlib

from literature_review.models import Paper, compact, fold, is_cut

MIN_TITLE = 20
MIN_STEM = 25


def fingerprint(text: str) -> list[int]:
    """Summarise a text as a stable sample of its eight-word runs."""
    words = re.findall(r"\w+", fold(text))
    marks = {zlib.crc32(" ".join(words[i : i + 8]).encode()) for i in range(len(words) - 7)}
    return sorted(m for m in marks if m % 16 == 0)[:600]


def same_text(one: list[int], other: list[int]) -> bool:
    """Recognise one article published under two titles, such as bilingual editions."""
    smaller = min(len(one), len(other))
    return smaller >= 20 and len(set(one) & set(other)) / smaller > 0.5


def merge(target: Paper, other: Paper) -> None:
    """Complete target with whatever other knows."""
    for name in ("year", "doi", "url", "pdf_url", "venue", "kind", "language", "pmcid",
                 "local_path", "espol_bundles", "snippet"):
        if not getattr(target, name):
            setattr(target, name, getattr(other, name))
    if is_cut(target.title) and not is_cut(other.title):
        target.title = other.title
    links = [other.url, other.pdf_url, *other.other_urls]
    known = {target.url, target.pdf_url, *target.other_urls, ""}
    target.other_urls += [link for link in dict.fromkeys(links) if link not in known]
    for name in ("authors", "references", "abstract"):
        if len(getattr(other, name)) > len(getattr(target, name)):
            setattr(target, name, getattr(other, name))
    target.sources += [s for s in other.sources if s not in target.sources]
    target.cited_by = max(
        (c for c in (target.cited_by, other.cited_by) if c is not None), default=None
    )
    target.rank_score += other.rank_score
    target.from_user = target.from_user or other.from_user
    target.retracted = target.retracted or other.retracted


def deduplicate(papers: list[Paper]) -> list[Paper]:
    """Return one paper per DOI or title, keeping the first-seen order."""
    by_key: dict[str, Paper] = {}
    unique: list[Paper] = []
    # Shortened titles go last, when the complete ones are already known
    for paper in sorted(papers, key=lambda p: is_cut(p.title)):
        title = compact(paper.title)
        keys = [f"doi:{paper.doi}"] if paper.doi else []
        if len(title) >= MIN_TITLE:
            keys.append(f"title:{title}")
        matches: list[Paper] = []
        for key in keys:
            found = by_key.get(key)
            if found is not None and not any(found is m for m in matches):
                matches.append(found)
        if not matches and is_cut(paper.title) and len(title) >= MIN_STEM:
            matches = [p for p in unique if compact(p.title).startswith(title)][:1]
        if not matches:
            unique.append(paper)
            home = paper
        else:
            home = matches[0]
            merge(home, paper)
            for extra in matches[1:]:
                merge(home, extra)
                unique = [p for p in unique if p is not extra]
                by_key = {k: home if v is extra else v for k, v in by_key.items()}
        for key in keys:
            by_key[key] = home
    return unique
