"""Offline tests for the literature review engine."""

import json
import re
import threading
from pathlib import Path
from xml.etree import ElementTree

import pytest
from openpyxl import load_workbook

from literature_review import (
    analyze,
    cli,
    fulltext,
    ollama,
    pipeline,
    report,
    synthesize,
    systematic,
    userinput,
)
from literature_review.config import Settings
from literature_review.dedupe import deduplicate, fingerprint, same_text
from literature_review.models import (
    BadAnswer,
    Cancelled,
    Hits,
    Paper,
    Paused,
    ReviewError,
    compact,
    split_name,
)
from literature_review.sources import Source, http, open_indexes, regional, scopus
from literature_review.sources.http import SourceError

FIXTURES = Path(__file__).parent / "fixtures"


def load(name):
    text = (FIXTURES / name).read_text(encoding="utf-8")
    return json.loads(text) if name.endswith(".json") else text


@pytest.mark.parametrize(
    ("parser", "name", "count"),
    [
        (open_indexes.parse_openalex, "openalex.json", 3),
        (open_indexes.parse_pubmed, "pubmed.xml", 3),
        (open_indexes.parse_doaj, "doaj.json", 3),
        (open_indexes.parse_arxiv, "arxiv.xml", 3),
        (regional.parse_espol, "espol.json", 3),
        (regional.parse_rte, "rte.html", 12),
        (regional.parse_lareferencia, "lareferencia.json", 3),
    ],
)
def test_parsers_read_real_answers(parser, name, count):
    papers = parser(load(name))
    assert len(papers) == count
    assert all(p.title and p.authors and p.url.startswith("http") for p in papers)
    assert any(p.year for p in papers)


def test_crossref_skips_non_articles():
    papers = open_indexes.parse_crossref(load("crossref.json"))
    assert papers and all(p.doi and p.kind != "dataset" for p in papers)


def test_rte_pdf_links_are_downloads():
    assert "/article/download/569/351" in regional.parse_rte(load("rte.html"))[0].pdf_url


def test_scopus_both_views():
    entry = {"dc:title": "Banana", "dc:creator": "Mora J.", "prism:coverDate": "2021-03-01",
             "prism:doi": "10.1/AB", "citedby-count": "4"}
    full = entry | {"dc:description": "Text", "author": [{"authname": "Mora J."}, {"authname": "Paz L."}]}
    papers = scopus.parse_scopus({"search-results": {"entry": [entry, full, {"error": "empty"}]}})
    assert [len(p.authors) for p in papers] == [1, 2]
    assert papers[0].year == 2021 and papers[0].cited_by == 4 and papers[1].abstract == "Text"


def test_semantic_scholar_handles_nulls():
    item = {"title": "T", "year": None, "authors": None, "externalIds": None, "openAccessPdf": None,
            "publicationTypes": None}
    assert open_indexes.parse_semantic_scholar({"data": [item]})[0].title == "T"
    assert open_indexes.parse_semantic_scholar({"total": 0}) == []


def test_deduplicate_joins_doi_and_title_groups():
    papers = [
        Paper("Detección de Sigatoka negra en banano", sources=["A"], rank_score=1),
        Paper("Black Sigatoka detection in banana", doi="10.1234/X1", sources=["B"], rank_score=1),
        Paper("DETECCION DE SIGATOKA NEGRA EN BANANO.", doi="https://doi.org/10.1234/x1",
              abstract="largo", sources=["C"], rank_score=1),
        Paper("Otro trabajo distinto sobre cacao", sources=["A"]),
    ]
    unique = deduplicate(papers)
    assert len(unique) == 2
    assert unique[0].sources == ["A", "C", "B"] or set(unique[0].sources) == {"A", "B", "C"}
    assert unique[0].abstract == "largo" and unique[0].rank_score == 3


def test_short_titles_are_not_merged():
    assert len(deduplicate([Paper("Banano", year=2001), Paper("Banano", year=2020)])) == 2


SOURCE = "Se usaron 3.003 imágenes tomadas con un Sam-\nsung Galaxy A22 en San Martín. Precisión de 99,51 %."


@pytest.mark.parametrize(
    ("value", "quote", "expected"),
    [
        ("3003 imágenes", "Se usaron 3.003 imágenes", analyze.VERIFIED),
        ("Samsung Galaxy A22", "tomadas con un Samsung Galaxy A22", analyze.VERIFIED),
        ("99.51 % de precisión", "Precision de 99,51 %", analyze.VERIFIED),
        ("98.10 % de precisión", "Precisión de 99,51 %", analyze.UNVERIFIED),
        ("Cámara Canon", "tomadas con una cámara Canon", analyze.UNVERIFIED),
        ("Se sugieren más estudios", "", analyze.UNVERIFIED),
        ("No reportado", "", analyze.MISSING),
        ("No se menciona en el texto", "x", analyze.MISSING),
        ("Galaxy y San Martín", "Galaxy A22 ... en San Martín", analyze.VERIFIED),
    ],
)
def test_check_field(value, quote, expected):
    assert (
        analyze.check_field(value, quote, SOURCE, compact(SOURCE), analyze.numbers(SOURCE))
        == expected
    )


class FakeLLM:
    """Answer from a script of objects, echoing the judged sentence unless told otherwise."""

    def __init__(self, *answers):
        self.answers = list(answers)

    def check(self):
        pass

    def chat(self, system, user, schema=None, max_tokens=0):
        answer = self.answers.pop(0)
        shown = re.findall(r"<<(.*?)>>", user)
        for item in answer.get("items", []) if isinstance(answer, dict) else []:
            if item.get("inicio", "") is None and item["id"] < len(shown):
                item["inicio"] = " ".join(shown[item["id"]].split()[:6])
        return answer


def field(value="No reportado", quote=""):
    return {"valor": value, "cita_textual": quote}


NONE = {"limitaciones": [], "trabajos_futuros": []}


def test_extract_retries_only_doubtful_fields():
    first = {name: field() for name in analyze.STUDY_FIELDS}
    first["equipo_usado"] = field("Cámara", "frase inventada por el modelo")
    first["tipo_de_dato"] = field("Imágenes térmicas", "")
    second = {name: field() for name in ("objetivo_o_problema", "metodologia", "resultados_clave")}
    second |= {"equipo_usado": field("Samsung Galaxy A22", "Samsung Galaxy A22"),
               "tipo_de_dato": field()}
    text = SOURCE + " Código: https://github.com/lab/banano."
    rows = analyze.extract(FakeLLM(first, second, NONE), analyze.STUDY, text)
    assert rows["equipo_usado"]["estado"] == analyze.VERIFIED
    assert list(rows) == list(analyze.STUDY_FIELDS)
    assert rows["tipo_de_dato"]["estado"] == analyze.UNVERIFIED
    assert rows["limitaciones"]["estado"] == analyze.MISSING
    assert "https://github.com/lab/banano" in rows["datos_o_codigo_publico"]["valor"]
    assert rows["datos_o_codigo_publico"]["estado"] == analyze.UNVERIFIED


def test_ground_drops_invented_sentences():
    cards = {1: "[1] Mora (2020). Precisión 99,51 %", 2: "[2] Paz (2018). Muestra de 90 granos"}
    text = (
        "Mora et al. (2020) lograron 99.51 % [1, 9]. Otras revisiones cubren sensores [7]. "
        "Las más recientes abarcan 2019–2023. Paz usó 3003 granos [2]. Se usaron 90 granos [2].\n\n"
        + "Es un párrafo largo sin cita. " * 10
    )
    fixed, dropped = synthesize.ground(text, cards)
    assert dropped == 3
    assert "99.51 % [1]." in fixed and "90 granos [2]" in fixed
    assert "sensores" not in fixed and "2023" not in fixed and "3003" not in fixed
    assert "párrafo sin cita" in fixed


def test_near_literal_quotes_count_but_invented_ones_do_not():
    text = "El ImSpector V10E es un escáner de línea pushbroom que ha sido evaluado en varios trabajos con éxito"
    near = "El ImSpector V10E es un escáner de línea que ha sido evaluado en varios trabajos con éxito"
    fake = "El ImSpector V10E mide el olor de los granos de cacao en varios trabajos con éxito"
    share, passage = analyze.locate_quote(near, "Antes. " + text + ". Después.")
    assert share >= analyze.MIN_OVERLAP and passage == text
    assert analyze.locate_quote(fake, text)[0] < analyze.MIN_OVERLAP
    words = text.split()
    scattered = (" relleno" * 60).join(" ".join(words[k : k + 6]) for k in range(0, len(words), 4))
    assert analyze.locate_quote(near, scattered)[0] < analyze.MIN_OVERLAP


def test_cut_titles_join_the_complete_one():
    full = Paper("Aprendizaje profundo aplicado a la clasificación de granos de cacao", doi="10.5555/a")
    cut = Paper("Aprendizaje Profundo aplicado a la clasificación de granos de ...", url="https://s.org/1")
    for order in ([cut, full], [full, cut]):
        unique = deduplicate([Paper.from_dict(p.to_dict()) for p in order])
        assert len(unique) == 1 and unique[0].title == full.title
        assert "https://s.org/1" in [unique[0].url, *unique[0].other_urls]


@pytest.mark.parametrize(
    ("name", "surname"),
    [("Oviedo B.", "Oviedo"), ("Villamar-Torres R.O.", "Villamar-Torres"), ("Pérez, Ana", "Pérez"),
     ("Rafael David Linero-Ramos", "Linero-Ramos"), ("Mora J", "Mora"), ("De la Cruz J. A.", "De la Cruz"),
     ("Wei LI", "LI")],
)
def test_split_name(name, surname):
    assert split_name(name)[0] == surname


def judged(number, kind, summary="", start=None):
    return {"id": number, "inicio": start, "sujeto": "", "tipo": kind, "sintesis": summary}


def test_stated_fields_hold_only_what_the_authors_declare():
    text = (
        "Serological methods have a clear limitation because they are slow. "
        "This study does not classify the severity of the disease. The accuracy was 82 % in all the farms. "
        "Future work will test the model in other farms."
    )
    answer = {
        "limitaciones": ["The accuracy was 82 % in all the farms", "The authors used a single camera there"],
        "trabajos_futuros": [],
    }
    verdict = {"items": [
        judged(0, "ninguno"),
        judged(1, "limitacion_ajena", "Los métodos serológicos son lentos"),
        judged(2, "limitacion", "No clasifica la severidad."),
        judged(3, "trabajo_futuro", "Probar el modelo en otras fincas"),
    ]}
    rows = analyze.extract_stated(FakeLLM(answer, verdict), text)
    assert rows["limitaciones"]["valor"] == "No clasifica la severidad."
    assert rows["limitaciones"]["cita"] == "This study does not classify the severity of the disease."
    assert rows["trabajos_futuros"]["valor"] == "Probar el modelo en otras fincas."
    empty = analyze.extract_stated(FakeLLM(NONE), "Texto sin nada declarado.")
    assert {r["valor"] for r in empty.values()} == {analyze.NOT_REPORTED}


def test_stated_summary_rejects_invented_figures():
    text = "This study does not classify the severity of the disease in the 212 images."
    verdict = {"items": [judged(0, "limitacion", "Solo usa 999 imágenes")]}
    rows = analyze.extract_stated(FakeLLM(NONE, verdict), text)
    assert rows["limitaciones"]["estado"] == analyze.MISSING


def test_stated_section_is_grouped_without_repeats():
    records = [
        {"n": n, "paper": Paper(f"Título {n}", ["Ana Mora"], 2020).to_dict(),
         "fields": {"limitaciones": row("Usa 212 imágenes", analyze.VERIFIED)}}
        for n in (1, 2)
    ]
    points = [{"texto": "Usan pocas imágenes.", "fichas": [2, 1, 7]}] * 2
    points += [{"texto": "Usan 999 imágenes", "fichas": [1]}, {"texto": "Otro punto", "fichas": [9]}]
    llm = FakeLLM({"grupos": [{"tema": "Datos", "puntos": points}]})
    text, dropped = synthesize.write_section(
        llm, "tema", records, ("limitaciones",), analyze.STUDY_FIELDS, "tarea"
    )
    assert text == "- **Datos**\n  - Usan pocas imágenes [1, 2]." and dropped == 2


def test_stated_passages_keep_cues_and_ending():
    text = "a " * 20_000 + "Una limitación es el clima. " + "b " * 20_000 + "FIN"
    part = analyze.stated_passages(text)
    assert "limitación es el clima" in part and part.endswith("FIN")
    assert len(part) <= analyze.PASSAGES + 100


def test_strict_sections_drop_uncited_sentences():
    cards = {1: "[1] Mora (2020). Pocos datos"}
    fixed, dropped = synthesize.ground("Usan pocos datos [1]. Esto abre oportunidades.", cards, True)
    assert fixed == "Usan pocos datos [1]." and dropped == 1


def test_saved_pages_have_no_active_content():
    page = b'<html><script>x()</script><p onclick="y()">Texto</p><a href="javascript:z()">e</a></html>'
    saved = fulltext._plain_page(page)
    assert b"Texto" in saved and not any(x in saved for x in (b"x()", b"y()", b"z()"))


def test_complete_uses_page_tags_only_for_the_same_paper():
    tags = {"citation_title": ["Clasificación de granos de cacao seco"], "citation_author": ["Mora, A."],
            "citation_publication_date": ["2021/01"]}
    paper = Paper("Clasificación de granos de ...")
    fulltext.complete(paper, tags)
    assert (paper.title, paper.year) == ("Clasificación de granos de cacao seco", 2021)
    other = Paper("Historia del petróleo en ...")
    fulltext.complete(other, tags)
    assert not other.authors


def test_trim_drops_references_and_shortens():
    body = "Introducción\n" + "texto " * 2000
    text, cut = fulltext.trim(body + "\nReferencias\nPérez 2001")
    assert "Pérez 2001" not in text and not cut
    text, cut = fulltext.trim("a" * 200_000)
    assert cut and len(text) <= fulltext.MAX_CHARS + 20


def test_mentions_title_rejects_other_paper():
    assert fulltext.mentions_title("DETECCIÓN de sigatoka en BANANO", "Detección de Sigatoka en banano")
    assert not fulltext.mentions_title("Economía del petróleo", "Detección de Sigatoka en banano")


def test_bibtex_ris_and_csv(tmp_path):
    bib = userinput.parse_bibtex(
        "@article{a1,\n title = {{Clasificaci{\\'o}n} de cacao},\n author={P{\\'e}rez, Ana and Li, B.},"
        "\n year = 2020,\n doi={10.5555/ab}\n}\n@misc{b, title=\"Otro\", year=\"2021\"}"
    )
    assert [p.title for p in bib] == ["Clasificación de cacao", "Otro"]
    assert bib[0].authors == ["Pérez, Ana", "Li, B."] and bib[1].year == 2021
    ris = userinput.parse_ris("TY  - JOUR\nTI  - Banano\nAU  - Mora, J\nPY  - 2019/02\nER  - \n")
    assert ris[0].title == "Banano" and ris[0].year == 2019
    path = tmp_path / "scopus.csv"
    path.write_text("\ufeffAuthors,Title,Year,DOI\n\"A.; B.\",Cacao,2022,10.5555/zz\n", encoding="utf-8")
    assert userinput.load_item(str(path), {})[0].authors == ["A.", "B."]
    with pytest.raises(ReviewError):
        userinput.load_item(str(tmp_path / "no.pdf"), {})


def row(value, status, quote=""):
    return {"valor": value, "cita": quote, "estado": status}


def make_review(tmp_path, monkeypatch, **options):
    long = "Introducción. Metodología. Resultados. " + "palabra " * 50
    papers = [
        Paper("Estudio de imágenes de banano", ["Mora, Ana"], 2020, url="https://x.org/1", abstract=long),
        Paper("Revisión sobre sensores en cacao", ["Luis Paz"], 2021, url="https://x.org/2", abstract=long),
        Paper("Documento sin texto disponible", url="https://x.org/3"),
    ]

    def broken(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(pipeline, "SOURCES", {
        "a": Source("a", "Fuente A", lambda *args: [Paper.from_dict(p.to_dict()) for p in papers], ("es",)),
        "b": Source("b", "Fuente B", broken, ("es",)),
        "c": Source("c", "Con clave", broken, ("es",), key="K"),
    })
    monkeypatch.setattr(pipeline, "read_paper",
                        lambda p: (p.abstract, "texto completo", (b"%PDF-1", ".pdf"))
                        if p.abstract else ("", "", None))
    monkeypatch.setattr(pipeline, "find_document", lambda p, document: document)
    monkeypatch.setattr(pipeline, "find_doi", lambda title, keys: "10.5555/x" if "Revisión" in title else "")
    monkeypatch.setattr(pipeline, "openalex_lookup", lambda *args: [])
    monkeypatch.setattr(analyze, "plan_queries", lambda *args: {"es": ["q"], "en": ["q"], "pt": ["q"]})
    monkeypatch.setattr(analyze, "score_relevance",
                        lambda llm, topic, batch, names: [setattr(p, "relevance", 3) for p in batch])
    monkeypatch.setattr(analyze, "classify",
                        lambda llm, p, text: "review" if "Revisión" in p.title else "estudio_original")

    def extract(llm, kind, text):
        names = analyze.REVIEW_FIELDS if kind == "review" else analyze.STUDY_FIELDS
        rows = {n: row("=HYPERLINK(\"x\") | dato", analyze.VERIFIED, "cita") for n in names}
        rows["limitaciones"] = row("dudoso", analyze.UNVERIFIED)
        return rows

    monkeypatch.setattr(analyze, "extract", extract)
    monkeypatch.setattr(synthesize, "write_section", lambda *args: ("Texto [1].", 2))
    settings = Settings(output=tmp_path)
    opts = pipeline.Options("Banano: imágenes", sources=["a", "b", "c"], **options)
    cancel = threading.Event()
    review = pipeline.Review(opts, settings, cancel=cancel)
    review.llm = FakeLLM()
    return review, cancel


def test_pipeline_exports_everything(tmp_path, monkeypatch):
    review, _ = make_review(tmp_path, monkeypatch)
    folder = review.run()
    text = (folder / "informe.md").read_text(encoding="utf-8")
    assert "Fichas de reviews" in text and "sin verificar" in text and "Fuente B" in text
    assert "Documento sin texto disponible" in text
    book = load_workbook(folder / "tabla.xlsx")
    assert book["Estudios"].max_row == 2 and book["Reviews"].max_row == 2
    assert all(c.data_type != "f" for sheet in book for line in sheet.iter_rows() for c in line)
    sheet = book["Estudios"]
    assert sheet["D2"].hyperlink.target == "https://x.org/1"
    assert (folder / sheet["E2"].hyperlink.target).read_bytes() == b"%PDF-1"
    assert book["Reviews"]["D2"].hyperlink.target == "https://doi.org/10.5555/x"
    bib = (folder / "referencias.bib").read_text(encoding="utf-8")
    assert len(userinput.parse_bibtex(bib)) == 2 and "mora2020_1" in bib
    again = pipeline.Review(review.options, review.settings)
    assert again.folder != folder


def test_pipeline_resumes_after_cancel(tmp_path, monkeypatch):
    review, cancel = make_review(tmp_path, monkeypatch)

    def stop(event):
        if event.record:
            cancel.set()

    review.notify = stop
    with pytest.raises(Cancelled):
        review.run()
    assert review.state["position"] in (0, 1)
    second, _ = make_review(tmp_path, monkeypatch)
    assert second.folder == review.folder and len(second.state["records"]) == 1
    second.run()
    assert [r["n"] for r in second.state["records"]] == [1, 2]


def test_report_without_reviews(tmp_path, monkeypatch):
    review, _ = make_review(tmp_path, monkeypatch)
    folder = review.run()
    state = review.state
    state["records"] = state["records"][:1]
    report.export(folder, state)
    assert "Fichas de reviews" not in (folder / "informe.md").read_text(encoding="utf-8")


def test_extract_asks_again_for_missing_core_fields():
    first = {name: field() for name in analyze.STUDY_FIELDS}
    second = {name: field() for name in ("objetivo_o_problema", "metodologia", "resultados_clave")}
    second["objetivo_o_problema"] = field("Tomar imágenes", "Se usaron 3.003 imágenes")
    rows = analyze.extract(FakeLLM(first, second, NONE), analyze.STUDY, SOURCE)
    assert rows["objetivo_o_problema"]["estado"] == analyze.VERIFIED


def test_identify_only_accepts_text_from_the_document():
    text = "Universidad X\nClasificación de imágenes de cacao\nAna Mora\n2026"
    paper = Paper("Universidad X", local_path="tesis.pdf")
    answer = {"titulo": "Clasificación de imágenes de cacao", "autores": ["Ana Mora", "Luis Falso"], "anio": "2026"}
    analyze.identify(FakeLLM(answer), paper, text)
    assert (paper.title, paper.authors, paper.year) == (answer["titulo"], ["Ana Mora"], 2026)
    analyze.identify(FakeLLM(answer | {"titulo": "Título inventado por el modelo"}), paper, text)
    assert paper.title == answer["titulo"]


def test_same_text_under_two_titles():
    english = " ".join(f"word{i} measures cocoa {i * 7}" for i in range(900))
    other = " ".join(f"term{i} studies banana {i * 3}" for i in range(900))
    assert same_text(fingerprint(english), fingerprint("Resumen en español distinto. " + english[:9000]))
    assert not same_text(fingerprint(english), fingerprint(other))
    assert not same_text([], [])


@pytest.mark.parametrize(
    ("gear", "kept"),
    [("Red Neuronal Convolucional (CNN).", False), ("Software MATLAB.", False),
     ("Modelo CNN desplegado en un Raspberry Pi", True), ("DJI Phantom", True),
     ("Cámara Logitech y Python", True)],
)
def test_models_and_programs_are_not_equipment(gear, kept):
    answer = {name: field("Dato", "Se usaron 3.003 imágenes") for name in analyze.STUDY_FIELDS}
    answer["equipo_usado"] = field(gear, "tomadas con un Samsung")
    rows = analyze.extract(FakeLLM(answer, NONE), analyze.STUDY, SOURCE)
    assert (rows["equipo_usado"]["estado"] != analyze.MISSING) == kept


def test_data_section_comes_from_the_table():
    def record(n, status):
        return {"n": n, "fields": {"datos_o_codigo_publico": row("x", status)}}

    lines = synthesize.data_section([record(1, analyze.VERIFIED), record(2, analyze.MISSING)]).splitlines()
    assert "[1]" in lines[0] and "[2]" in lines[1]


def test_model_thinking_is_switched_off_without_an_explicit_check(monkeypatch):
    sent = []

    def post(url, json, timeout):
        sent.append(json)
        answer = {"capabilities": ["thinking"], "message": {"content": "hola"}}
        return ollama.httpx.Response(200, json=answer, request=ollama.httpx.Request("POST", url))

    monkeypatch.setattr(ollama.httpx, "post", post)
    assert ollama.Ollama("http://x", "m").chat("a", "b") == "hola"
    assert sent[-1]["think"] is False


def test_open_statements_survive_the_limit():
    many = [f"The model showed restriction number {i}{i} in the {w} images" for i, w in
            enumerate("red green blue dark pale wide tiny long flat cold".split(), 1)]
    text = ". ".join(many) + ". A limitation of this study is the use of one farm only."
    answer = {"limitaciones": many[:8], "trabajos_futuros": []}
    verdicts = [{"items": [judged(i, "limitacion", f"punto{start}{i} único{start}{i}") for i in range(6)]}
                for start in "abc"]
    rows = analyze.extract_stated(FakeLLM(answer, *verdicts), text)
    assert rows["limitaciones"]["cita"].startswith("A limitation of this study")


def test_fixed_rules_drop_background_advice_and_praise():
    background = "Manual grading has weaknesses such as fatigue."
    own = "This study has a weakness in lighting."
    late = "The camera failed under rain."
    flat = f"{background} {own} " + "texto " * 100 + late
    assert not analyze._plausible("limitacion", background, flat)
    assert analyze._plausible("limitacion", own, flat) and analyze._plausible("limitacion", late, flat)
    manual = "La clasificación manual tiene limitaciones."
    assert not analyze._plausible("limitacion", manual, flat + manual)
    assert not analyze._plausible("limitacion", "Se recomienda normalizar los datos.", flat)
    assert analyze._plausible("trabajo_futuro", "Future research should test other farms.", flat)
    assert not analyze._plausible("trabajo_futuro", "This study provides a basis for future work.", flat)


def test_pmc_article_is_read_from_either_service():
    article = (
        "<article><front><article-meta><article-title>T</article-title></article-meta></front>"
        "<body><p>Cuerpo</p></body></article>"
    )
    for xml in (article, f"<pmc-articleset>{article}</pmc-articleset>"):
        assert fulltext.pmc_blocks(xml.encode()) == "T\nCuerpo"


@pytest.mark.parametrize(
    ("kind", "quote", "kept"),
    [
        ("limitacion", "The CNN model is trained first by feeding it with leaf images.", False),
        ("limitacion", "In this study, we used logistic rather than linear regressions.", False),
        ("limitacion", "Frente a estas limitaciones, resultan prometedoras las soluciones.", False),
        ("limitacion", "A model with low recall has limitations in the data [52].", False),
        ("trabajo_futuro", "The app provides specific recommendations to farmers.", False),
        ("limitacion", "With so few images these numbers are uncertain.", True),
        ("limitacion", "Esto puede atribuirse al tamaño del conjunto de datos utilizado.", True),
        ("trabajo_futuro", "The solver was optimized to further improve the performance.", False),
        ("trabajo_futuro", "This improves accuracy despite limited datasets.", False),
        ("trabajo_futuro", "El proyecto plantea como objetivo diseñar un prototipo futuro.", False),
        ("trabajo_futuro", "Finalmente, el modelo puede evolucionar hasta una aplicación móvil.", True),
        ("trabajo_futuro", "It is suggested to conduct more experiments on other foods.", True),
    ],
)
def test_methods_and_results_are_not_statements(kind, quote, kept):
    assert analyze._plausible(kind, quote, "texto " * 100 + quote) == kept


def test_crop_wording_is_only_given_to_banana_papers():
    assert "banano" in analyze.crop_words("Banana leaves")
    cocoa = analyze.crop_words("Cocoa bean fractions")
    assert "banano" not in cocoa and "grano" in cocoa
    assert analyze.crop_words("Solid state batteries") == ""


def test_thesis_recommendations_are_candidates_without_typical_words():
    text = (
        "4.2 Recomendaciones ........ 45\nOtro texto del índice.\n" + "Texto del cuerpo. " * 40
        + "\n4.2 Recomendaciones\n- Ampliar la base de datos con granos de otras provincias del país.\n"
        "- Controlar la iluminación de la cabina durante la captura.\nBIBLIOGRAFÍA\nPérez 2001 escribió sobre todo esto."
    )
    found = analyze.titled_sentences(text)
    assert set(found.values()) == {"Recomendaciones"} and len(found) == 2
    verdict = {"items": [judged(0, "trabajo_futuro", "Ampliar la base de datos"), judged(1, "ninguno")]}
    rows = analyze.extract_stated(FakeLLM(NONE, verdict), text)
    assert rows["trabajos_futuros"]["valor"] == "Ampliar la base de datos."


def test_verdict_on_another_sentence_is_rejected():
    text = "This study does not classify the severity of the disease."
    verdict = {"items": [judged(0, "limitacion", "Usa una sola cámara", start="Only one camera was used")]}
    rows = analyze.extract_stated(FakeLLM(NONE, verdict), text)
    assert rows["limitaciones"]["estado"] == analyze.MISSING


def test_titled_sentences_join_lines_split_by_the_pdf():
    text = "Recomendaciones\n\nEvaluar las muestras de cacao con técnicas de imagen sumado a\n\npruebas sensoriales.\n\nBIBLIOGRAFÍA\n"
    assert list(analyze.titled_sentences(text)) == [
        "Evaluar las muestras de cacao con técnicas de imagen sumado a pruebas sensoriales."
    ]


def test_long_statement_lists_reach_the_writer_whole():
    value = "; ".join(f"Limitación número {i} con bastante detalle" for i in range(30)) + "."
    record = {"n": 1, "paper": Paper("T", ["Ana Mora"], 2020).to_dict(),
              "fields": {"limitaciones": row(value, analyze.VERIFIED)}}
    cards = synthesize._cards([record], ("limitaciones",), analyze.STUDY_FIELDS)
    assert cards[1].endswith("detalle.")


def test_every_card_reaches_some_part_of_a_long_review():
    cards = {n: f"[{n}] " + "x" * 5000 for n in range(1, 61)}
    parts = synthesize.split_cards(cards)
    assert [n for part in parts for n in part] == list(cards)
    assert all(sum(map(len, part.values())) <= synthesize.MAX_PROMPT for part in parts)
    assert len(synthesize.split_cards({n: "corta" for n in range(10)})) == 1


def stated_records(count):
    return [
        {"n": n, "paper": Paper(f"Título {n}", ["Ana Mora"], 2020).to_dict(),
         "fields": {"limitaciones": row("Usa pocas imágenes", analyze.VERIFIED)}}
        for n in range(1, count + 1)
    ]


class ListLLM:
    """Answer like the model, but too long for big groups and skipping one paper at first."""

    def __init__(self):
        self.skipped = False

    def chat(self, system, user, schema=None, max_tokens=0):
        if "temas" in schema["properties"]:
            return {"temas": ["Datos", "Equipo"]}
        if "items" in schema["properties"]:
            return {"items": [{"id": 0, "tema": 1}, {"id": 1, "tema": 0}]}
        if "repetidos" in schema["properties"]:
            return {"repetidos": [{"texto": "Usan pocas imágenes", "ids": [0, 1, 99]}]}
        found = [int(n) for n in re.findall(r"(?m)^\[(\d+)\]", user)]
        if len(found) > 6:
            raise BadAnswer("cortada")
        if 5 in found and not self.skipped:
            self.skipped = True
            found.remove(5)
        return {"grupos": [{"tema": f"Tema {found[0]}", "puntos": [
            {"texto": f"Frase de {chr(96 + n)}", "fichas": [n]} for n in found]}]}


def test_long_stated_lists_lose_no_paper():
    steps = []
    text, dropped = synthesize.write_section(
        ListLLM(), "tema", stated_records(26), ("limitaciones",), analyze.STUDY_FIELDS, "tarea",
        lambda: steps.append(1),
    )
    cited = {int(n) for m in re.findall(r"\[([\d, ]+)\]", text) for n in m.split(", ")}
    assert cited == set(range(1, 27)) and dropped == 0 and len(steps) > 5


class Writer:
    """Cite only the first paper of each part."""

    def chat(self, system, user, schema=None, max_tokens=0):
        if schema and "temas" in schema["properties"]:
            return {"temas": ["Redes", "Sensores"]}
        if schema:
            return {"items": [{"id": i, "tema": i % 2} for i in range(user.count("\nid "))]}
        if "SUBAPARTADOS" in user:
            return "Los estudios coinciden [1, 60]. Otro inventa [99]."
        first = re.search(r"(?m)^.(\d+)", user.split("FICHAS:")[1]).group(1)
        return f"Frase [{first}]."


def test_long_sections_have_themes_and_name_every_paper():
    records = [{**r, "kind": analyze.STUDY} for r in stated_records(40)]
    groups = synthesize.group_papers(Writer(), "tema", records)
    assert sorted(n for _, members in groups for n in members) == list(range(1, 41))
    assert synthesize.group_papers(Writer(), "tema", records[:20]) == []
    text, dropped = synthesize.write_section(
        Writer(), "tema", stated_records(60), ("limitaciones", "metodologia"),
        analyze.STUDY_FIELDS, "tarea", lambda: None, groups,
    )
    assert text.startswith("Los estudios coinciden [1, 60].\n\n### ") and dropped == 1
    assert "### Otros estudios" in text and synthesize._cited(text) == set(range(1, 61))


def test_the_user_sets_the_limit(tmp_path, monkeypatch):
    assert pipeline.Options("t").limit == 10
    assert pipeline.Options("t", "parcial", limit=50).limit == 10
    assert pipeline.Options("t", "completa", limit=50).limit == 50
    assert pipeline.Options("t", "completa").limit == pipeline.NO_LIMIT
    assert pipeline.search_depth("completa", 0)[2] is None
    assert pipeline.search_depth("completa", 70)[1:] == (70, 420)
    review, _ = make_review(tmp_path, monkeypatch, mode="completa", limit=1)
    folder = review.run()
    assert len(review.state["records"]) == 1
    assert "sin leer por el máximo elegido:** 2" in (folder / "informe.md").read_text()
    reasons = [c.value for c in load_workbook(folder / "tabla.xlsx")["No incluidos"]["C"]]
    assert reasons.count("fuera del máximo de documentos") == 2
    everything, _ = make_review(tmp_path, monkeypatch, mode="completa", limit=0)
    everything.run()
    assert len(everything.state["records"]) == 2 and everything.folder != folder


def test_limit_can_change_while_the_search_covers_it(tmp_path, monkeypatch):
    review, cancel = make_review(tmp_path, monkeypatch, mode="completa", limit=0)
    review.notify = lambda event: cancel.set() if event.message.startswith("Leyendo:") else None
    with pytest.raises(Cancelled):
        review.run()
    shorter, _ = make_review(tmp_path, monkeypatch, mode="completa", limit=1)
    assert shorter.folder == review.folder
    shorter._save()
    assert make_review(tmp_path, monkeypatch, mode="completa", limit=0)[0].folder == review.folder
    shorter.state["depth"] = 1
    shorter._save()
    assert make_review(tmp_path, monkeypatch, mode="completa", limit=2)[0].folder != review.folder


def test_long_filtering_is_not_lost(tmp_path, monkeypatch):
    review, cancel = make_review(tmp_path, monkeypatch, mode="completa", limit=0)
    monkeypatch.setattr(pipeline, "BATCH", 1)
    review.notify = lambda event: cancel.set() if event.message.startswith("Filtrando") else None
    with pytest.raises(Cancelled):
        review.run()
    second, _ = make_review(tmp_path, monkeypatch, mode="completa", limit=0)
    assert second.folder == review.folder
    assert sum(p["relevance"] is not None for p in second.state["papers"]) == 1
    second.run()


def test_one_unreadable_answer_does_not_stop_the_review(tmp_path, monkeypatch):
    review, _ = make_review(tmp_path, monkeypatch)
    real = analyze.extract

    def fails_on_reviews(llm, kind, text):
        if kind == "review":
            raise BadAnswer("ilegible")
        return real(llm, kind, text)

    monkeypatch.setattr(analyze, "extract", fails_on_reviews)
    review.run()
    assert len(review.state["records"]) == 1
    assert "el modelo no pudo analizarlo" in [u["reason"] for u in review.state["unread"]]


def test_scopus_is_read_page_by_page(monkeypatch):
    starts = []

    def answer(url, params, headers, redirects):
        starts.append(params["start"])
        if params["start"] == 50:
            raise SourceError("HTTP 400")
        entries = [{"dc:title": f"T{params['start'] + i}"} for i in range(params["count"])]
        return type("A", (), {"json": lambda self: {"search-results": {"entry": entries}}})()

    monkeypatch.setattr(scopus, "get", answer)
    assert len(scopus.scopus("banano", 60, None, {"SCOPUS_API_KEY": "x"})) == 50
    assert starts == [0, 25, 50]


@pytest.mark.parametrize("text, limit", [("75", 75), ("todos", 0), ("0", 0)])
def test_command_line_limit(text, limit):
    assert cli.most(text) == limit


def test_another_crop_never_counts_as_relevant():
    papers = [
        Paper("Tomato leaf disease detection"),
        Paper("Banana leaf disease detection"),
        Paper("Leaf disease detection", abstract="Rice, musa and maize leaves."),
        Paper("Musang king durian disease"),
    ]
    llm = FakeLLM({"items": [{"id": 0, "puntaje": 3}, {"id": 1, "puntaje": 2}]})
    analyze.score_relevance(llm, "tema", papers, ["Banano", "banana", "Musa"])
    assert [p.relevance for p in papers] == [0, 3, 2, 0]


def test_names_of_the_object_must_agree_with_the_queries():
    queries = {"es": ["banano hojas"], "en": ["banana leaf"], "pt": ["bananeira folhas"]}
    answer = {"cultivo": "Banano", "es": ["Banano, hojas"], "en": ["banana trees", "Leaves"],
              "pt": ["bananeira"], "cientifico": ["Musa"]}

    def names(**change):
        return analyze.object_names(FakeLLM({**answer, **change}), "Hojas de banano", queries)

    assert names() == ["Banano", "banana", "bananeira", "Musa"]
    assert names(en=["cooking fruit"]) == []
    assert names(cultivo="ninguno") == [] and names(cultivo="plantas") == []


def test_short_query_only_when_the_others_find_little(tmp_path, monkeypatch):
    review, _ = make_review(tmp_path, monkeypatch)
    asked = []

    def search(query, *args):
        asked.append(query)
        return [Paper(f"Documento número {i}") for i in range(9)] if query == "rica" else []

    source = Source("a", "A", search, ("es", "en"))
    review._ask(source, {"es": ["larga"], "corta_es": ["corta"], "en": ["rica"], "corta_en": ["x"]}, 5)
    assert asked == ["larga", "corta", "rica"]


def test_retracted_papers_are_left_out(tmp_path, monkeypatch):
    assert Paper("RETRACTED ARTICLE: Banana disease").retracted
    assert not Paper("How retracted papers spread").retracted
    merged = deduplicate([Paper("Banana disease diagnosis"),
                          Paper("Banana disease diagnosis", retracted=True)])
    assert len(merged) == 1 and merged[0].retracted
    review, _ = make_review(tmp_path, monkeypatch)
    assert review._analyze(Paper("Estudio", retracted=True), 1)[0] == "retractado por la revista"


def test_a_stuck_answer_is_asked_again(monkeypatch):
    answers = ['{"a": "\\\\', "{", '{"a": 1}']
    sent = []

    def post(url, json, timeout):
        sent.append(dict(json["options"]))
        body = {"message": {"content": answers[len(sent) - 1]}}
        return type("R", (), {"raise_for_status": lambda self: None, "json": lambda self: body})()

    monkeypatch.setattr(ollama.httpx, "post", post)
    llm = ollama.Ollama("http://x", "m")
    llm._extra = {}
    assert llm.chat("s", "u", {"type": "object"}) == {"a": 1}
    assert "repeat_penalty" not in sent[0] and sent[2]["repeat_penalty"] > 1


def test_results_stay_with_their_authors():
    cards = {11: "[11] Vidhya y Priya (2022). T\n- Alexnet 96.73%", 12: "[12] Galvis (2022). T\n- x"}
    text = (
        "Galvis (2022) logró 96.73% con Alexnet [11]. Vidhya y Priya (2022) lograron 96.73% [11]. "
        "Las cifras están entre el 96.73% y el 96.73% [11]. Varios coinciden [12, 11]."
    )
    fixed, dropped = synthesize.ground(text, cards)
    assert dropped == 2 and "Galvis" not in fixed
    assert fixed == "Vidhya y Priya (2022) lograron 96.73% [11]. Varios coinciden [11, 12]."
    assert synthesize.ground("Va entre el 76% y el 76.5% [1].", {1: "[1] 76% a 76.5%"})[1] == 0


@pytest.mark.parametrize(
    ("kind", "quote", "kept"),
    [
        ("limitacion", "This research did not receive any specific funding or financial support.", False),
        ("limitacion", "However, the study also has a few limitations.", False),
        ("limitacion", "The main drawback of the existing system is its complex segmentation.", False),
        ("limitacion", "To overcome this limitation, we utilized Grad-CAM.", False),
        ("limitacion", "The current hardware setup is limited by power capacity.", True),
        ("limitacion", "One of the main limitations of this research is the sensitivity to light.", True),
        ("trabajo_futuro", "In this paper, we propose a hybrid approach to detect leaf diseases.", False),
        ("trabajo_futuro", "The next step was data preparation to eliminate blurred pictures.", False),
        ("trabajo_futuro", "Finally, Section 5 concludes the paper and gives an outlook to future work.", False),
        ("trabajo_futuro", "Trabajo futuro . . . . . . . . . . . . 87 Bibliografía 89", False),
        ("trabajo_futuro", "As future work, we propose testing the model on other farms.", True),
        ("trabajo_futuro", "Como estudios futuros, se propone evaluar la variabilidad temporal.", True),
    ],
)
def test_stated_rules_discard_what_declares_nothing(kind, quote, kept):
    assert analyze.declares(kind, quote) == kept


def test_terms_and_groups_are_split():
    assert analyze.split_terms(" imágenes, images ,, imágenes\nCNN") == ["imágenes", "images", "CNN"]
    assert analyze.split_groups("imágenes, images; mazorca ; ") == [["imágenes", "images"], ["mazorca"]]
    assert analyze.split_groups("") == []


@pytest.mark.parametrize(
    ("term", "text", "found"),
    [
        ("imágenes", "Una IMAGEN de la mazorca", True),
        ("imagen", "con imagenes de campo", True),
        ("images", "each image was labelled", True),
        ("red neuronal", "redes neuronales profundas", True),
        ("deep learning", "a deep-learning model", True),
        ("YOLO", "we trained YOLOv10", True),
        ("ResNet", "ResNet50 was best", True),
        ("CNN", "two CNNs were used", True),
        ("fungicida", "dos fungicidas comerciales", True),
        ("pod", "podcast on cocoa", False),
        ("CNN", "the cnnx tool", False),
        ("red neuronal", "red de campo", False),
    ],
)
def test_terms_match_plurals_and_versions(term, text, found):
    assert analyze.mentions(Paper("Título", abstract=text), [term]) == found


def test_user_filters_need_every_group_and_look_for_exclusions_in_the_title():
    groups = [["imágenes", "images"], ["mazorca", "pod"]]
    good = Paper("Cocoa pods", abstract="We took images.")
    assert analyze.rejected(good, groups, []) == ""
    assert "mazorca" in analyze.rejected(Paper("Cocoa leaf", abstract="We took images."), groups, [])
    # Nothing can be said without an abstract, until the text is read
    bare = Paper("Cocoa disease")
    assert analyze.rejected(bare, groups, []) == ""
    assert analyze.rejected(bare, groups, [], "Only genes of the pod.")
    assert analyze.rejected(Paper("Dos fungicidas"), [], ["fungicida"])
    assert analyze.rejected(Paper("Cacao", abstract="Sin fungicida"), [], ["fungicida"]) == ""
    mine = Paper("Dos fungicidas", abstract="Genes.", from_user=True)
    assert analyze.rejected(mine, groups, ["fungicida"]) == ""


def test_queries_always_use_the_keywords():
    answer = {lang: ["cacao moniliasis"] for lang in ("es", "en", "pt")}
    answer |= {f"corta_{lang}": "cacao" for lang in ("es", "en", "pt")}
    crop = {"cultivo": "cacao", "es": ["cacao"], "en": ["cacao"], "pt": ["cacao"], "cientifico": ["Theobroma"]}
    queries = analyze.plan_queries(FakeLLM(answer, crop), "moniliasis del cacao", 1, ["imágenes"])
    assert queries["es"] == ["cacao moniliasis", "cacao imágenes"]


def test_suggestions_leave_out_the_crop():
    answer = {"objeto": ["cacao", "cocoa"], "problema": ["moniliasis"], "enfoque": "imágenes",
              "es": ["imágenes", "cacao", "moniliasis"], "en": ["images", "CNN", "detection"],
              "pt": ["imagens", "CNN"]}
    assert analyze.suggest_keywords(FakeLLM(answer), "cacao con imágenes") == [
        "imágenes", "images", "CNN", "imagens"]


def test_positions_of_the_list():
    from literature_review.cli import positions

    assert positions("3,7-9") == {2, 6, 7, 8}
    for wrong in ("0", "9-7", "a", "3-", "1,,2"):
        with pytest.raises(Exception):
            positions(wrong)


def test_filters_are_reported_and_keywords_lead_the_reading(tmp_path, monkeypatch):
    review, _ = make_review(tmp_path, monkeypatch, keywords=["sensores"], exclude=["documento sin"])
    folder = review.run()
    assert review.state["records"][0]["paper"]["title"].startswith("Revisión sobre sensores")
    text = (folder / "informe.md").read_text(encoding="utf-8")
    assert "**Palabras clave:** sensores" in text and "Descartados por tus filtros o por ti:** 1" in text
    rows = list(load_workbook(folder / "tabla.xlsx")["Descartados por filtros"].values)
    assert rows[1][1].startswith("Documento sin texto") and "excluir" in rows[1][2]


def test_required_terms_drop_papers_but_keep_the_unchecked_for_last(tmp_path, monkeypatch):
    review, _ = make_review(tmp_path, monkeypatch, required=[["imagen"]])
    review.run()
    assert [r["paper"]["title"] for r in review.state["records"]] == ["Estudio de imágenes de banano"]
    assert [f["reason"] for f in review.state["filtered"]] == ["no menciona: imagen"]
    assert review.state["papers"][-1]["title"].startswith("Documento sin texto")


def test_without_filters_nothing_is_added_to_the_report(tmp_path, monkeypatch):
    review, _ = make_review(tmp_path, monkeypatch)
    folder = review.run()
    text = (folder / "informe.md").read_text(encoding="utf-8")
    assert "Palabras clave" not in text and "Descartados" not in text
    assert "Descartados por filtros" not in load_workbook(folder / "tabla.xlsx").sheetnames


def test_preview_stops_then_continues_without_the_removed(tmp_path, monkeypatch):
    review, _ = make_review(tmp_path, monkeypatch)
    review.choose = lambda papers: None
    with pytest.raises(Cancelled):
        review.run()
    assert review.state["ranked"] and not review.state["records"]
    again, _ = make_review(tmp_path, monkeypatch)
    assert again.folder == review.folder
    first = again.state["papers"][0]["title"]
    again.choose = lambda papers: {0}
    folder = again.run()
    assert first not in [r["paper"]["title"] for r in again.state["records"]]
    assert len(again.state["records"]) == 1
    assert not report.left_over(again.state)
    rows = list(load_workbook(folder / "tabla.xlsx")["Descartados por filtros"].values)
    assert rows[1][1] == first and "vista previa" in rows[1][2]


def test_reviews_saved_before_the_filters_can_be_resumed(tmp_path, monkeypatch):
    review, _ = make_review(tmp_path, monkeypatch)
    review.choose = lambda papers: None
    with pytest.raises(Cancelled):
        review.run()
    path = review.folder / "estado.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    for name in ("keywords", "required", "exclude"):
        del state["options"][name]
    del state["filtered"], state["removed"]
    path.write_text(json.dumps(state), encoding="utf-8")
    again, _ = make_review(tmp_path, monkeypatch)
    assert again.folder == review.folder
    again.run()
    other, _ = make_review(tmp_path, monkeypatch, keywords=["x"])
    assert other.folder != review.folder


def run_cli(monkeypatch, capsys, *args):
    from literature_review import cli

    monkeypatch.setattr("sys.argv", ["litreview", *args])
    code = cli.main()
    return code, "".join(capsys.readouterr())


def test_command_line_preview_and_removal(tmp_path, monkeypatch, capsys):
    from literature_review import cli

    review, _ = make_review(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "load_settings", lambda: review.settings)
    monkeypatch.setattr(cli, "SOURCES", pipeline.SOURCES)
    monkeypatch.setattr(pipeline, "Ollama", lambda *args: FakeLLM())
    base = [review.options.topic, "--fuentes", "a"]
    code, out = run_cli(monkeypatch, capsys, *base, "--quitar", "1")
    assert code == 1 and "--vista-previa" in out
    code, out = run_cli(monkeypatch, capsys, *base, "--claves", "sensores", "--vista-previa")
    assert code == 0 and "VISTA PREVIA" in out
    listed = next(tmp_path.rglob("candidatos.md")).read_text(encoding="utf-8")
    assert "1. * Revisión sobre sensores" in listed
    code, out = run_cli(monkeypatch, capsys, *base, "--claves", "sensores", "--quitar", "9")
    assert code == 1 and "solo tiene 3" in out
    code, out = run_cli(monkeypatch, capsys, *base, "--claves", "sensores", "--quitar", "1")
    assert code == 0 and "LISTO" in out


def test_command_line_rejects_a_limit_in_partial_mode(monkeypatch, capsys):
    with pytest.raises(SystemExit):
        run_cli(monkeypatch, capsys, "tema", "--modo", "parcial", "--max", "50")
    assert "siempre lee hasta 10" in capsys.readouterr().err


# --------------------------------------------------------------- systematic review (PRISMA)

SENTENCES = "Introducción. Metodología. Resultados. " + "palabra " * 50


def study(title, number, year=2022, abstract=SENTENCES):
    return Paper(title, ["Mora, Ana"], year, doi=f"10.1000/{number}", abstract=f"{abstract} {title}")


def systematic_setup(tmp_path, monkeypatch, broken=()):
    """Offline sources and model; return a function that runs the review once, like the CLI."""
    good = study("Sigatoka en banano con drones y cámaras", 1)
    first = [good, study("Economía del mercado del banano", 2), study("Sigatoka sin texto abierto", 3),
             study("Estudio antiguo de Sigatoka en banano", 4, year=2001),
             study("Sigatoka descrita solo en una carta", 5)]
    second = [study("Sigatoka en banano con drones y cámaras", 1)]
    failing = set(broken)

    def source(name, label, papers):
        def search(query, limit, since, keys):
            if name in failing:
                failing.discard(name)  # it works on the second try
                raise SourceError("HTTP 503")
            return Hits([Paper.from_dict(p.to_dict()) for p in papers], len(papers) + 3, len(papers))

        return Source(name, label, search, ("es",))

    sources = {"openalex": source("openalex", "OpenAlex", first),
               "doaj": source("doaj", "DOAJ", second)}
    monkeypatch.setattr(systematic, "SOURCES", sources)

    def read(paper):
        if "sin texto" in paper.title and not paper.local_path:
            return paper.abstract, "solo resumen", None
        return f"Texto de {paper.title}. " * 20, "texto completo", (b"%PDF-1", ".pdf")

    monkeypatch.setattr(pipeline, "read_paper", read)
    monkeypatch.setattr(pipeline, "find_document", lambda p, document: document)
    monkeypatch.setattr(pipeline, "openalex_lookup", lambda *args: [])
    monkeypatch.setattr(systematic, "draft", lambda review: {
        "pregunta": "¿Cómo se detecta la Sigatoka?",
        "inclusion": ["Estudia Sigatoka en banano", "Usa datos propios"],
        "exclusion": ["Trata solo de economía", "No es un estudio"],
        "conceptos": [{"es": ["banano"], "en": ["banana"], "pt": ["banana"]},
                      {"es": ["sigatoka"], "en": ["sigatoka"], "pt": ["sigatoka"]}],
    })

    def suggest(llm, protocol, texts, full):
        return [{"suggestion": "excluir", "criterion": "E1", "why": "economía"}
                if "Economía" in text else
                {"suggestion": "incluir", "criterion": "", "why": "cumple"} for text in texts]

    monkeypatch.setattr(systematic, "suggest", suggest)
    monkeypatch.setattr(analyze, "classify", lambda llm, p, text: "estudio_original")
    monkeypatch.setattr(analyze, "extract", lambda llm, kind, text: {
        n: row("dato", analyze.VERIFIED, "cita") for n in analyze.STUDY_FIELDS})
    monkeypatch.setattr(synthesize, "write_section", lambda *args: ("Texto [1].", 0))

    def once(**options):
        opts = pipeline.Options("Sigatoka", "sistematica", 2015, ["openalex", "doaj"], **options)
        review = pipeline.Review(opts, Settings(output=tmp_path))
        review.llm = FakeLLM()
        folder = review.run()
        return folder, review.state

    return once


def pause_of(once):
    with pytest.raises(Paused) as caught:
        once()
    return caught.value


def approve(path):
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("Aprobado: no", "Aprobado: sí").replace("Revisor: ", "Revisor: Ana"),
                    encoding="utf-8")


def answer(path, choose):
    """Fill the workbook as the user would; choose returns the cells to write for a title."""
    book = load_workbook(path)
    sheet = book["Decisiones"]
    headers = [c.value for c in sheet[1]]
    for cells in sheet.iter_rows(min_row=2):
        written = choose(cells[headers.index("Título")].value)
        for name, value in written.items():
            cells[headers.index(name)].value = value
    book.save(path)


def test_systematic_review_waits_for_every_decision(tmp_path, monkeypatch):
    once = systematic_setup(tmp_path, monkeypatch)
    protocol = pause_of(once).path
    assert protocol.name == "protocolo.md"
    assert '("banano" OR "banana") AND ("sigatoka")' in protocol.read_text(encoding="utf-8")
    assert pause_of(once).path == protocol  # still not approved: nothing is searched
    approve(protocol)

    screening = pause_of(once).path
    assert screening.name == "cribado.xlsx"
    answer(screening, lambda title: {"Tu decisión": "incluir"} if "drones" in title else {})
    pause = pause_of(once)
    assert "Faltan 3 de 4" in str(pause)  # the old study never reaches the person
    answer(screening, lambda title: {"Tu decisión": "excluir" if "Economía" in title else "Incluir"})

    eligibility = pause_of(once).path
    assert eligibility.name == "elegibilidad.xlsx"
    # excluding what the model would include needs the person's reason
    answer(eligibility, lambda title: {"Tu decisión": "excluir"} if "carta" in title else
           {"Tu decisión": "incluir"} if "drones" in title else {})
    assert "Tu criterio" in str(pause_of(once))
    answer(eligibility, lambda title: {"Tu criterio": "E2"} if "carta" in title else {})

    folder, state = once()
    data = state["systematic"]
    n = systematic.counts(data)
    assert state["finished"] and len(state["records"]) == n["included"] == 1
    assert (n["databases"], n["duplicates"], n["years"], n["screened"]) == (6, 1, 1, 4)
    assert (n["screen_excluded"], n["not_retrieved"], n["full_excluded"]) == (1, 1, 1)
    assert n["reasons"] == {"E2": 1}
    assert n["databases"] + n["added"] == (
        n["not_documents"] + n["duplicates"] + n["years"] + n["filters"] + n["retracted"]
        + n["screen_excluded"] + n["not_retrieved"] + n["full_excluded"] + n["included"])
    records = (folder / "registros.csv").read_text(encoding="utf-8-sig").splitlines()
    assert len(records) == 1 + 6 and any("duplicado" in line for line in records)
    ElementTree.fromstring((folder / "prisma.svg").read_text(encoding="utf-8"))
    informe = (folder / "informe.md").read_text(encoding="utf-8")
    assert "## Métodos" in informe and "Ana" in informe and "incompleta: se trajeron 5 de 8" in informe
    assert "La persona cambió 0 de 4" in informe and "1 de 2 a texto completo" in informe


def test_systematic_own_pdf_and_changed_protocol(tmp_path, monkeypatch):
    once = systematic_setup(tmp_path, monkeypatch)
    protocol = pause_of(once).path
    approve(protocol)
    screening = pause_of(once).path
    answer(screening, lambda title: {"Tu decisión": "incluir"})
    eligibility = pause_of(once).path
    answer(eligibility, lambda title: {} if "sin texto" in title else {"Tu decisión": "incluir"})
    pdf = tmp_path / "mio.pdf"
    pdf.write_bytes(b"%PDF-1")
    answer(eligibility, lambda title: {"PDF propio": str(pdf)} if "sin texto" in title else {})
    protocol.write_text(protocol.read_text(encoding="utf-8").replace("Usa datos propios",
                                                                     "Usa datos de campo"),
                        encoding="utf-8")
    pause = pause_of(once)  # the recovered text needs its own decision
    assert "Faltan 1 de 4" in str(pause)
    answer(eligibility, lambda title: {"Tu decisión": "incluir"} if "sin texto" in title else {})
    folder, state = once()
    n = systematic.counts(state["systematic"])
    assert n["not_retrieved"] == 0 and n["included"] == 4
    assert "Usa datos de campo" in (folder / "informe.md").read_text(encoding="utf-8")
    assert state["systematic"]["deviations"]


def test_systematic_search_must_be_complete_before_screening(tmp_path, monkeypatch):
    once = systematic_setup(tmp_path, monkeypatch, broken=["doaj"])
    approve(pause_of(once).path)
    assert "DOAJ: HTTP 503" in str(pause_of(once))
    assert pause_of(once).path.name == "cribado.xlsx"


def test_systematic_review_may_include_nothing(tmp_path, monkeypatch):
    once = systematic_setup(tmp_path, monkeypatch)
    approve(pause_of(once).path)
    answer(pause_of(once).path, lambda title: {"Tu decisión": "excluir"})
    folder, state = once()
    assert state["finished"] and not state["records"]
    assert systematic.counts(state["systematic"])["included"] == 0
    assert (folder / "prisma.svg").exists()


def test_protocol_without_criteria_is_rejected():
    with pytest.raises(ReviewError, match="criterios de inclusión"):
        systematic.parse("## Pregunta\n¿Algo?\n")


def test_boolean_strings():
    concepts = [{"es": ["banano"], "en": ["banana", 'mal"o']}, {"en": ["sigatoka"]}]
    assert systematic.boolean(concepts, ("es", "en")) == (
        '("banano" OR "banana" OR "mal o") AND ("sigatoka")')
    assert systematic.boolean(concepts, ("en",), arxiv=True) == (
        '(all:"banana" OR all:"mal o") AND (all:"sigatoka")')


def test_suggestions_survive_an_unreadable_answer():
    protocol = {"question": "q", "include": {"I1": "a"}, "exclude": {"E1": "b"},
                "languages": "", "types": ""}

    class Broken:
        def chat(self, *args):
            raise BadAnswer("x")

    rows = systematic.suggest(Broken(), protocol, ["uno", "dos"], full=False)
    assert [r["suggestion"] for r in rows] == ["duda", "duda"]


@pytest.mark.parametrize(
    "answers, full, expected",
    [
        ({"I1": "si", "I2": "si", "E1": "no"}, False, ("incluir", "")),
        ({"I1": "si", "I2": "no", "E1": "no"}, False, ("duda", "")),
        ({"I1": "si", "I2": "no", "E1": "no"}, True, ("excluir", "I2")),
        ({"I1": "no", "I2": "no claro", "E1": "no"}, False, ("excluir", "I1")),
        ({"I1": "si", "I2": "si", "E1": "si"}, False, ("excluir", "E1")),
        ({"I1": "si", "I2": "no claro", "E1": "no"}, True, ("duda", "")),
    ],
)
def test_suggestion_follows_each_criterion(answers, full, expected):
    protocol = {"include": {"I1": "a", "I2": "b"}, "exclude": {"E1": "c"}}
    assert systematic.verdict(protocol, answers, full) == expected


def test_paged_search_stops_and_keeps_what_it_got():
    def page(number):
        if number == 3:
            raise SourceError("HTTP 502")
        return [Paper(f"T{number}")], 1, 10, number + 1

    hits = http.paged(page, 100, 1)
    assert (len(hits), hits.fetched, hits.total) == (2, 2, 10)
    assert len(http.paged(page, 1, 1)) == 1
