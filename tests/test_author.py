"""Offline tests for the researcher analysis."""

import pytest
from openpyxl import load_workbook

from literature_review import author, orcid
from literature_review.config import Settings
from literature_review.models import Cancelled, ReviewError
from literature_review.sources.http import SourceError

ME = {"id": "A1", "name": "Ana Ruiz", "affiliations": ["ESPOL"], "works": 3, "citations": 9,
      "topics": ["Agro"], "orcid": ""}


def source(name, identifier, kind="journal"):
    return {"source": {"id": f"https://openalex.org/{identifier}", "display_name": name,
                       "type": kind}}


def work(key, title, abstract="", place=None, refs=(), year=2024, doi=None):
    return {
        "id": f"https://openalex.org/{key}", "title": title, "publication_year": year,
        "type": "article", "doi": doi, "primary_location": place,
        "abstract_inverted_index": {w: [n] for n, w in enumerate(abstract.split())},
        "referenced_works": [f"https://openalex.org/{r}" for r in refs],
    }


def cited(key, person, identifier, place):
    signing = [{"author": {"id": f"https://openalex.org/{identifier}", "display_name": person}}]
    return {"id": f"https://openalex.org/{key}", "authorships": signing, "primary_location": place}


LONG = "Phenotyping of cotton plants with a ground robot in the field"
WORKS = [
    work("W0", LONG, "Phenotyping robot", source("arXiv (Cornell University)", "S9", "repository"),
         ["R1"]),
    work("W1", LONG, "Phenotyping robot", source("Plant Journal", "S1"), ["R1", "R2"],
         doi="10.1/x"),
    work("W2", "Water flow in a reactor", "nuclear phenomena", source("Nuclear", "S3"), ["R3"]),
    work("W3", "Soil salinity maps", "satellite", source("Geo", "S4")),
]
REFERENCES = [
    cited("R1", "Luis Vera", "A7", source("Plant Journal", "S1")),
    cited("R2", "Luis Vera", "A8", source("arXiv", "S9", "repository")),
    cited("R3", "Ana Ruiz", "A1", None),
]


class Model:
    def __init__(self):
        self.asked = []

    def check(self):
        pass

    def chat(self, system, user, schema=None, max_tokens=0):
        self.asked.append(user)
        if schema is author.OVERVIEW:
            return {"resumen": "Trabaja en fenotipado."}
        return {"tipo": author.EMPIRICAL, "sintesis": "Mide | plantas."}


def fake_openalex(path, params, keys):
    if path == "works" and "cursor" in params:
        return {"results": WORKS, "meta": {"count": len(WORKS), "next_cursor": None}}
    if path == "works":
        wanted = params["filter"].split(":")[1].split("|")
        return {"results": [r for r in REFERENCES if r["id"].rsplit("/", 1)[-1] in wanted]}
    return {"results": [{"id": "https://openalex.org/S1", "host_organization_name": "Wiley",
                         "homepage_url": "https://example.org", "summary_stats": {"h_index": 5}}]}


@pytest.fixture
def study(tmp_path, monkeypatch):
    monkeypatch.setattr(author, "_ask", fake_openalex)

    def make(keywords=("pheno",), title_only=False, author_extra=None, **extra):
        made = author.Study({**ME, **(author_extra or {})}, list(keywords), 2021, 100, Settings(output=tmp_path),
                            title_only=title_only, **extra)
        made.llm = Model()
        return made

    return make


def test_the_whole_analysis(study):
    first = study()
    folder = first.run()
    state = author.load_study(folder)
    assert state["finished"] and folder.name == "investigador-ana-ruiz"
    # The preprint and the article are one publication, in its journal; "phenomena" also matches
    assert [(p["title"], p["venue"]["name"], p["match"]) for p in state["papers"]] == [
        (LONG, "Plant Journal", "título"),
        ("Water flow in a reactor", "Nuclear", "resumen"),
    ]
    rows = author.tables(state)
    # Two people share a name and stay apart; the researcher is marked
    assert [r[:3] for r in rows["Autores citados"][2]] == [
        ["Ana Ruiz (el propio investigador)", 1, 1], ["Luis Vera", 1, 1], ["Luis Vera", 1, 1],
    ]
    venues = {r[1]: r[2:5] for r in rows["Revistas"][2]}
    assert venues == {"Plant Journal": [2, 1, 1], "Nuclear": [1, 1, 0], "arXiv": [1, 0, 1]}
    assert [r[1] for r in rows["Top 10"][2]] == ["Plant Journal", "Nuclear"]
    report = (folder / "informe.md").read_text(encoding="utf-8")
    assert "Mide \\| plantas." in report and "Wiley" in report
    assert load_workbook(folder / "tabla.xlsx").sheetnames == list(rows)


def test_title_only_leaves_the_abstract_matches_out(study):
    folder = study(title_only=True).run()
    assert [p["title"] for p in author.load_study(folder)["papers"]] == [LONG]
    assert "solo en el título" in (folder / "informe.md").read_text(encoding="utf-8")


def test_a_stopped_analysis_resumes(study):
    def stop_at_references(event):
        if event.message.startswith("Descargando las obras"):
            raise Cancelled

    first = study(notify=stop_at_references)
    with pytest.raises(Cancelled):
        first.run()
    second = study()
    assert second.folder == first.folder
    second.run()
    assert second.llm.asked == []  # the summaries were kept
    assert study().folder.name == "investigador-ana-ruiz-2"


def test_nothing_matches(study):
    with pytest.raises(ReviewError, match="No hay publicaciones"):
        study(keywords=["banano"]).run()


def test_a_cut_download_is_not_taken_as_complete(study, monkeypatch):
    def half(path, params, keys):
        return {"results": WORKS[:1], "meta": {"count": 4, "next_cursor": None}}

    monkeypatch.setattr(author, "_ask", half)
    with pytest.raises(ReviewError, match="cortó"):
        study().run()


def test_finding_a_researcher(monkeypatch):
    asked = []

    def fake(path, params, keys):
        asked.append(path)
        data = {"id": "https://openalex.org/A1", "display_name": "Ana Ruiz", "works_count": 2}
        return {"results": [data, {**data, "works_count": 0}]} if params else data

    monkeypatch.setattr(author, "_ask", fake)
    monkeypatch.setattr(orcid, "search", lambda name: [])
    assert len(author.find_authors("Ana  Ruiz", {})) == 1
    author.find_authors("Ana Ruiz", {}, "https://openalex.org/a5")
    assert asked == ["authors", "authors/A5"]
    with pytest.raises(ReviewError, match="nombre"):
        author.find_authors("  ", {}, "0000-0003-2590-4797")
    with pytest.raises(ReviewError, match="no de"):
        author.find_authors("Pedro Vera", {}, "A5")


def test_the_name_is_also_searched_in_orcid(monkeypatch):
    person = {"orcid": "0000-0001-0000-0001", "name": "Ana B. Ruiz", "affiliations": ["ESPOL"]}
    monkeypatch.setattr(author, "_ask", lambda path, params, keys: {"results": []})
    monkeypatch.setattr(orcid, "search", lambda name: [person])
    [found] = author.find_authors("Ana Ruiz", {})
    assert (found["id"], found["orcid"]) == ("", person["orcid"])


def test_only_whole_names_match_in_orcid():
    assert orcid.same_name("Michael Estrada Santana", "Michael B. Estrada Santana")
    assert not orcid.same_name("Michael Estrada Santana", "Michael Estrada")


RECORD = {
    "orcid": "0000-0001-0000-0001", "name": "Ana Ruiz", "biography": "",
    "keywords": ["Computer Vision"], "jobs": ["Investigadora, ESPOL"], "studies": [],
    "works": [
        {"title": LONG, "year": 2024, "doi": "10.1/x", "venue": "Plant Journal",
         "type": "journal-article"},
        {"title": "Banana grading with cameras", "year": 2025, "doi": "", "venue": "CVIT",
         "type": "conference-paper"},
        {"title": "An old thesis about something", "year": 2001, "doi": "", "venue": "",
         "type": "dissertation-thesis"},
    ],
}


def test_works_that_are_only_in_orcid(study, monkeypatch):
    monkeypatch.setattr(orcid, "record", lambda identifier: RECORD)
    folder = study(keywords=[], author_extra={"orcid": RECORD["orcid"]}).run()
    state = author.load_study(folder)
    origins = {p["title"]: p["origin"] for p in state["papers"]}
    assert origins[LONG] == "OpenAlex"
    assert origins["Banana grading with cameras"] == "solo ORCID"
    assert "An old thesis about something" not in origins  # before the chosen year
    report = (folder / "informe.md").read_text(encoding="utf-8")
    assert "## Resumen" in report and "Trabaja en fenotipado." in report
    assert "Investigadora, ESPOL" in report
    assert "Temas según OpenAlex" in report
    assert author.tables(state)["Resumen"][2][-1][0] == "Trabajo relevante"


def test_someone_without_openalex_profile(study, monkeypatch):
    monkeypatch.setattr(orcid, "record", lambda identifier: RECORD)
    folder = study(keywords=[], author_extra={"id": "", "orcid": RECORD["orcid"]}).run()
    titles = [p["title"] for p in author.load_study(folder)["papers"]]
    assert "Banana grading with cameras" in titles


def test_an_unreachable_openalex_is_explained(monkeypatch):
    def down(*args, **kwargs):
        raise SourceError("HTTP 503")

    monkeypatch.setattr(author, "get", down)
    with pytest.raises(ReviewError, match="HTTP 503"):
        author.find_authors("Ana", {})


def test_several_namesakes_are_left_to_the_user(monkeypatch, capsys):
    monkeypatch.setattr(author, "find_authors", lambda name, keys, identifier: [ME, {**ME, "id": "A2"}])
    monkeypatch.setattr("sys.argv", ["litreview-autor", "Ana Ruiz"])
    monkeypatch.setattr(author, "Study", None)  # it must not start
    assert author.main() == 0
    out = capsys.readouterr().out
    assert out.startswith("ELIGE:") and "A2" in out
