"""Command line: litreview "tema" --modo parcial."""

import argparse
import sys

from literature_review.config import CONFIG_FILE, load_settings
from literature_review.models import Cancelled, Paused, ReviewError
from literature_review.sources import SOURCES


def diagnose(settings) -> int:
    """Check Ollama and every source, without showing any key."""
    from concurrent.futures import ThreadPoolExecutor

    from literature_review.ollama import Ollama

    healthy = True
    try:
        Ollama(settings.ollama_url, settings.model).check()
        print(f"OK     Ollama ({settings.model})")
    except ReviewError as error:
        healthy = False
        print(f"FALLA  Ollama: {error}")

    def probe(source):
        if source.key and not settings.keys.get(source.key):
            return f"SIN CLAVE  {source.label}: escríbela en {CONFIG_FILE}"
        query = "banana disease" if source.languages[0] == "en" else "banano"
        try:
            return f"OK     {source.label}: {len(source.search(query, 5, None, settings.keys))}"
        except Exception as error:
            return f"FALLA  {source.label}: {error or type(error).__name__}"

    with ThreadPoolExecutor(len(SOURCES)) as pool:
        for line in pool.map(probe, SOURCES.values()):
            print(line)
    return 0 if healthy else 1


def most(text: str) -> int:
    """Read the value of --max."""
    if text.lower() in ("todos", "0"):
        return 0
    if not text.isdigit():
        raise argparse.ArgumentTypeError("escribe un número, o «todos»")
    return int(text)


def positions(text: str) -> set[int]:
    """Read '3,7-9' as list positions counted from zero."""
    chosen = set()
    for part in text.replace(" ", "").split(","):
        first, _, last = part.partition("-")
        if not first.isdigit() or (last and not last.isdigit()) or part.endswith("-"):
            raise argparse.ArgumentTypeError("escribe números de la lista, como 3,7-9")
        start, end = int(first), int(last or first)
        if not 1 <= start <= end <= 100_000:
            raise argparse.ArgumentTypeError("los números van de menor a mayor, desde 1")
        chosen |= set(range(start - 1, end))
    return chosen


def write_candidates(folder, papers: list[dict], keywords: list[str]):
    """Save the numbered list of papers that would be read."""
    from literature_review.analyze import keyword_rank
    from literature_review.models import Paper

    lines = ["# Documentos relevantes, en orden de lectura", ""]
    if keywords:
        lines += ["Con * los que mencionan tus palabras clave.", ""]
    for number, data in enumerate(papers, 1):
        paper = Paper.from_dict(data)
        mark = " *" if keyword_rank(paper, keywords) else ""
        title = " ".join(paper.title.split())
        lines.append(f"{number}.{mark} {title} ({paper.year or 's. f.'}). {paper.link}")
    path = folder / "candidatos.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def main() -> int:
    """Run the command line tool."""
    parser = argparse.ArgumentParser(
        prog="litreview", description="Revisión literaria con fuentes académicas y un modelo local."
    )
    parser.add_argument("tema", nargs="?", help="tema o pregunta de investigación")
    parser.add_argument("--modo", choices=["parcial", "completa", "sistematica"],
                        default="parcial", help="sistematica sigue PRISMA y se detiene para que "
                        "apruebes el protocolo y decidas qué se incluye")
    parser.add_argument("--max", type=most, metavar="N|todos", dest="limit",
                        help="solo en completa: máximo de documentos que se leen; sin esta opción, "
                        "todos los relevantes. La parcial siempre lee hasta 10")
    parser.add_argument("--desde", type=int, metavar="AÑO", help="año mínimo de publicación")
    parser.add_argument("--claves", default="", metavar="A,B",
                        help="palabras clave: orientan la búsqueda y ordenan la lectura, sin descartar")
    parser.add_argument("--debe-mencionar", default="", metavar="A,B;C",
                        help="descarta lo que no mencione alguna en el título o resumen; con punto y "
                        "coma se añade otra condición")
    parser.add_argument("--excluir", default="", metavar="A,B",
                        help="descarta lo que tenga alguna en el título")
    parser.add_argument("--vista-previa", action="store_true",
                        help="se detiene después de filtrar y guarda la lista en candidatos.md")
    parser.add_argument("--quitar", type=positions, metavar="3,7-9",
                        help="continúa después de la vista previa sin esos números de la lista")
    parser.add_argument("--agregar", action="append", default=[], metavar="ARCHIVO|ENLACE|DOI",
                        help="PDF, BIB, RIS, CSV de Scopus, enlace o DOI; se puede repetir")
    parser.add_argument("--fuentes", metavar="A,B", help=f"entre: {', '.join(SOURCES)}")
    parser.add_argument("--modelo", help="modelo de Ollama")
    parser.add_argument("--diagnostico", action="store_true", help="comprobar Ollama y las fuentes")
    args = parser.parse_args()
    settings = load_settings()
    if args.modelo:
        settings.model = args.modelo
    if args.diagnostico:
        return diagnose(settings)
    if not args.tema:
        parser.error("escribe el tema entre comillas")
    names = args.fuentes.replace(" ", "").split(",") if args.fuentes else list(SOURCES)
    unknown = [n for n in names if n not in SOURCES]
    if unknown:
        parser.error(f"fuentes desconocidas: {', '.join(unknown)}")

    from literature_review.analyze import split_groups, split_terms
    from literature_review.pipeline import (
        DEFAULT_LIMIT,
        PARTIAL,
        SYSTEMATIC,
        Options,
        Review,
    )

    fixed = DEFAULT_LIMIT[PARTIAL]
    if args.modo == PARTIAL and args.limit not in (None, fixed):
        parser.error(f"la revisión parcial siempre lee hasta {fixed} documentos; para elegir el "
                     "máximo usa --modo completa")
    if args.modo == SYSTEMATIC and (args.limit is not None or args.vista_previa or args.quitar):
        parser.error("la revisión sistemática no admite --max, --vista-previa ni --quitar: tú "
                     "decides en sus archivos qué se incluye")
    if args.vista_previa and args.quitar:
        parser.error("usa --vista-previa primero y --quitar después, por separado")


    def show(event):
        count = f"[{event.done}/{event.total}] " if event.total else ""
        print(f"{count}{event.message}", flush=True)

    listed = []
    try:
        options = Options(
            args.tema, args.modo, args.desde, names, args.agregar, args.limit,
            split_terms(args.claves), split_groups(args.debe_mencionar), split_terms(args.excluir),
        )

        def stop_there(papers):
            listed.append(write_candidates(review.folder, papers, options.keywords))

        choose = stop_there if args.vista_previa else (lambda papers: args.quitar) if args.quitar else None
        review = Review(options, settings, show, choose=choose)
        if args.quitar:
            # The numbers only make sense for a list that was already shown
            state = review.state
            waiting = state["ranked"] and not state["position"] and state.get("removed") is None
            if not waiting and set(state.get("removed") or []) != args.quitar:
                raise ReviewError("No hay una lista pendiente para esos números. Repite primero el "
                                  "mismo comando con --vista-previa.")
            if waiting and max(args.quitar) >= len(state["papers"]):
                raise ReviewError(f"La lista solo tiene {len(state['papers'])} documentos.")
        elif args.vista_previa and (review.state["position"] or review.state.get("removed") is not None):
            raise ReviewError("Esa revisión ya empezó a leer. Repite el comando sin --vista-previa "
                              "para continuarla.")
        print(f"Carpeta: {review.folder}", flush=True)
        folder = review.run()
    except Paused as pause:
        print(f"PAUSA: {pause}")
        return 0
    except ReviewError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, Cancelled):
        if listed:
            print(f"VISTA PREVIA: {listed[0]}\nPara leerlos, repite el comando sin --vista-previa; "
                  "añade --quitar 3,7-9 para dejar fuera esos números.")
            return 0
        print("Detenido. Repite el mismo comando para continuar donde quedó.", file=sys.stderr)
        return 130
    more = ", prisma.svg y registros.csv" if args.modo == SYSTEMATIC else ""
    print(f"LISTO: {folder}/informe.md, tabla.xlsx y referencias.bib{more}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
