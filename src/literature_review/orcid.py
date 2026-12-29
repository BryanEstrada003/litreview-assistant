"""Public ORCID registry: find a researcher and read what they declare about themselves."""

import re

from literature_review.models import ReviewError, fold
from literature_review.sources.http import SourceError, get

API = "https://pub.orcid.org/v3.0"
ROWS = 100


def identifier(text: str) -> str:
    """Return the ORCID iD written in the text, also inside its web address, else nothing."""
    found = re.search(r"\b\d{4}-\d{4}-\d{4}-\d{3}[\dXx]\b", text or "")
    return found.group(0).upper() if found else ""


def same_name(typed: str, registered: str) -> bool:
    """Tell whether every word of the typed name, initials aside, is in the registered one."""
    words = [w for w in re.findall(r"\w+", fold(typed)) if len(w) > 1]
    known = set(re.findall(r"\w+", fold(registered)))
    return bool(words) and all(w in known for w in words)


def _ask(path: str, params: dict | None = None) -> dict:
    try:
        return get(f"{API}/{path}", params, {"Accept": "application/json"}).json()
    except SourceError as error:
        raise ReviewError(f"ORCID no respondió ({error}). Revisa el ORCID o repite.") from error


def search(name: str) -> list[dict]:
    """List the registered people whose name has every word of the given one."""
    words = [w for w in re.findall(r"\w+", name) if len(w) > 1]
    if not words:
        return []
    query = " AND ".join(f"(given-names:{w} OR family-name:{w})" for w in words)
    found = _ask("expanded-search/", {"q": query, "rows": ROWS}).get("expanded-result") or []
    people = []
    for item in found:
        full = f"{item.get('given-names') or ''} {item.get('family-names') or ''}".strip()
        if same_name(name, full):
            people.append({
                "orcid": item["orcid-id"], "name": full,
                "affiliations": (item.get("institution-name") or [])[:2],
            })
    return people


def _value(node: dict | None) -> str:
    return " ".join(str((node or {}).get("value") or "").split())


def _positions(section: dict) -> list[str]:
    """Write each job or degree of an ORCID section as one line, current ones first."""
    rows = []
    for group in section.get("affiliation-group") or []:
        for summary in group.get("summaries") or []:
            data = next(iter(summary.values()))
            start = _value((data.get("start-date") or {}).get("year"))
            end = _value((data.get("end-date") or {}).get("year"))
            when = f"{start}–{end or 'actualidad'}" if start else (f"hasta {end}" if end else "")
            parts = [data.get("role-title"), data.get("department-name"),
                     (data.get("organization") or {}).get("name"), when]
            rows.append((bool(end), ", ".join(p for p in parts if p)))
    return [text for _, text in sorted(rows, key=lambda r: r[0])]


def _work(summary: dict) -> dict:
    ids = (summary.get("external-ids") or {}).get("external-id") or []
    doi = next(
        (i["external-id-value"] for i in ids
         if i.get("external-id-type") == "doi" and i.get("external-id-relationship") != "part-of"),
        "",
    )
    year = _value((summary.get("publication-date") or {}).get("year"))
    return {
        "title": _value((summary.get("title") or {}).get("title")),
        "year": int(year) if year.isdigit() else None,
        "doi": re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", doi.strip(), flags=re.I).lower(),
        "venue": _value(summary.get("journal-title")),
        "type": summary.get("type") or "",
    }


def record(orcid: str) -> dict:
    """Read a public record: name, biography, keywords, positions and works."""
    data = _ask(f"{orcid}/record")
    person = data.get("person") or {}
    name = person.get("name") or {}
    activities = data.get("activities-summary") or {}
    works = [
        _work(group["work-summary"][0])
        for group in (activities.get("works") or {}).get("group") or []
        if group.get("work-summary")
    ]
    return {
        "orcid": orcid,
        "name": f"{_value(name.get('given-names'))} {_value(name.get('family-name'))}".strip(),
        "biography": " ".join(
            str((person.get("biography") or {}).get("content") or "").split()
        ),
        "keywords": [
            k["content"] for k in (person.get("keywords") or {}).get("keyword") or []
        ],
        "jobs": _positions(activities.get("employments") or {}),
        "studies": _positions(activities.get("educations") or {}),
        "works": [w for w in works if w["title"]],
    }
