"""Desktop window for literature reviews (Qt, no browser)."""

import sys
import threading
from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from literature_review.analyze import (
    REVIEW,
    REVIEW_FIELDS,
    STUDY_FIELDS,
    UNVERIFIED,
    keyword_rank,
    shown,
    split_groups,
    split_terms,
    suggest_keywords,
)
from literature_review.app_author import AuthorPanel
from literature_review.config import CONFIG_FILE, ensure_config, load_settings
from literature_review.models import Cancelled, Paper, Paused, ReviewError
from literature_review.ollama import Ollama
from literature_review.pipeline import (
    COMPLETE,
    DEFAULT_LIMIT,
    NO_LIMIT,
    PARTIAL,
    SECONDS_PER_PAPER,
    SYSTEMATIC,
    Event,
    Options,
    Review,
    duration,
    load_state,
)
from literature_review.report import file_label
from literature_review.sources import SOURCES
from literature_review.synthesize import cite

FILES = "Documentos (*.pdf *.bib *.ris *.csv)"
BASE = (("N.º", 45), ("Referencia", 150), ("Título", 260), ("DOI o enlace", 210),
        ("Documento descargado", 200), ("Leído", 110))


class Worker(QThread):
    """Run a review without freezing the window."""

    progress = Signal(object)
    listed = Signal(object)
    located = Signal(str)
    finished_ok = Signal(str)
    failed = Signal(str)
    stopped = Signal()
    paused = Signal(str, str)

    def __init__(self, options: Options, preview: bool = False):
        """Keep the options until the thread starts."""
        super().__init__()
        self.options, self.preview = options, preview
        self.cancel = threading.Event()
        self.chosen = threading.Event()
        self.removed: set[int] = set()

    def choose(self, papers: list[dict]) -> set[int] | None:
        """Show the list in the window and wait for the user's selection."""
        self.listed.emit(papers)
        while not self.chosen.wait(0.2):
            if self.cancel.is_set():
                return None
        return self.removed

    def resume(self, removed: set[int]):
        """Continue with the papers that the user kept."""
        self.removed = removed
        self.chosen.set()

    def run(self):
        """Do the review and report how it ended."""
        try:
            review = Review(
                self.options, load_settings(), self.progress.emit, self.cancel,
                self.choose if self.preview else None,
            )
            self.located.emit(str(review.folder))
            for record in review.state["records"]:
                self.progress.emit(Event("Recuperado", record=record))
            self.finished_ok.emit(str(review.run()))
        except Cancelled:
            self.stopped.emit()
        except Paused as pause:
            self.paused.emit(str(pause), str(pause.path or ""))
        except ReviewError as error:
            self.failed.emit(str(error))
        except Exception as error:  # show it instead of closing the window
            self.failed.emit(f"Error inesperado: {type(error).__name__}: {error}")


class Suggester(QThread):
    """Ask the local model for keywords without freezing the window."""

    ready = Signal(object)
    failed = Signal(str)

    def __init__(self, topic: str):
        """Keep the topic until the thread starts."""
        super().__init__()
        self.topic = topic

    def run(self):
        """Ask once and report the answer."""
        try:
            settings = load_settings()
            llm = Ollama(settings.ollama_url, settings.model)
            llm.check()
            self.ready.emit(suggest_keywords(llm, self.topic))
        except ReviewError as error:
            self.failed.emit(str(error))
        except Exception as error:  # show it instead of closing the window
            self.failed.emit(f"Error inesperado: {type(error).__name__}: {error}")


class Preview(QWidget):
    """List of relevant papers, to leave some out before the slow reading starts."""

    COLUMNS = (("Leer", 50), ("N.º", 45), ("Palabra clave", 100), ("Título", 520), ("Año", 55),
               ("Encontrado en", 180), ("DOI o enlace", 220))

    def __init__(self, accept):
        """Create the table and the button that starts the reading."""
        super().__init__()
        layout = QVBoxLayout(self)
        self.note = QLabel("Aquí aparecerán los documentos relevantes antes de leerlos.")
        self.note.setWordWrap(True)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels([label for label, _ in self.COLUMNS])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        for column, (_, width) in enumerate(self.COLUMNS):
            self.table.setColumnWidth(column, width)
        self.table.itemChanged.connect(lambda item: item.column() == 0 and self.count())
        self.go = QPushButton("Comenzar lectura")
        self.go.clicked.connect(accept)
        self.go.setEnabled(False)
        for widget in (self.note, self.table, self.go):
            layout.addWidget(widget)
        self.limit = NO_LIMIT

    def fill(self, papers: list[dict], keywords: list[str], limit: int):
        """Show the papers, all of them ticked."""
        self.limit = limit
        self.table.blockSignals(True)
        self.table.setRowCount(len(papers))
        for row, data in enumerate(papers):
            paper = Paper.from_dict(data)
            found = ("", "en el resumen", "en el título")[keyword_rank(paper, keywords)]
            texts = ["", str(row + 1), found, " ".join(paper.title.split()),
                     str(paper.year or "s. f."), ", ".join(paper.sources), paper.link]
            for column, text in enumerate(texts):
                item = QTableWidgetItem(text)
                item.setToolTip(paper.abstract[:900] or "Sin resumen" if column == 3 else text)
                self.table.setItem(row, column, item)
            self.table.item(row, 0).setCheckState(Qt.CheckState.Checked)
            self.table.item(row, 6).setData(Qt.ItemDataRole.UserRole, paper.link)
        self.table.blockSignals(False)
        self.count()

    def removed(self) -> set[int]:
        """Return the positions of the papers without a tick."""
        return {
            row for row in range(self.table.rowCount())
            if self.table.item(row, 0).checkState() != Qt.CheckState.Checked
        }

    def count(self):
        """Say how many papers will be read."""
        kept = self.table.rowCount() - len(self.removed())
        most = min(kept, self.limit) if self.limit else kept
        self.note.setText(
            f"Desmarca los que no quieras leer. Quedan {kept} de {self.table.rowCount()}; se leerán "
            f"{most}, en orden, en unos {duration(most * SECONDS_PER_PAPER)}. Pasa el cursor por el "
            "título para ver el resumen."
        )
        self.go.setEnabled(kept > 0)


class Table(QTableWidget):
    """Comparison table with one row per document."""

    def __init__(self, fields: dict):
        """Create the columns for one kind of document."""
        super().__init__(0, len(fields) + len(BASE))
        self.fields = fields
        self.setHorizontalHeaderLabels(
            [*(label for label, _ in BASE), *(label for label, _ in fields.values())]
        )
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.setWordWrap(True)
        self.verticalHeader().hide()
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for column in range(self.columnCount()):
            self.setColumnWidth(column, BASE[column][1] if column < len(BASE) else 240)

    def add(self, record: dict):
        """Append one analysed document."""
        row = self.rowCount()
        self.insertRow(row)
        link = Paper.from_dict(record["paper"]).link
        texts = [str(record["n"]), cite(record), record["paper"]["title"], link,
                 file_label(record), record["basis"]]
        for column, text in enumerate(texts):
            item = QTableWidgetItem(text)
            target = {3: link, 4: record.get("file", "")}.get(column, "")
            if target:
                item.setData(Qt.ItemDataRole.UserRole, target)
                item.setForeground(self.palette().link())
                item.setToolTip("Doble clic para abrir")
            self.setItem(row, column, item)
        for column, name in enumerate(self.fields, len(BASE)):
            data = record["fields"][name]
            item = QTableWidgetItem(shown(record, name))
            item.setToolTip(f"{data['estado']}\nCita: {data['cita'] or 'sin cita'}")
            if data["estado"] == UNVERIFIED:
                item.setBackground(QColor("#FFF2CC"))
                item.setForeground(QColor("#5C4400"))
            self.setItem(row, column, item)
        self.setRowHeight(row, 90)


class Window(QMainWindow):
    """Main window."""

    def __init__(self):
        """Build the controls on the left and the results on the right."""
        super().__init__()
        self.setWindowTitle("Revisión literaria")
        self.resize(1280, 780)
        self.worker: Worker | None = None
        self.suggester: Suggester | None = None
        self.folder: Path | None = None
        self.closing = False
        splitter = QSplitter()
        splitter.addWidget(self._controls())
        splitter.addWidget(self._results())
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([380, 900])
        self.researcher = AuthorPanel()
        self.researcher.idle.connect(self.finish_closing)
        self.modules = QTabWidget()
        self.modules.addTab(splitter, "Revisión")
        self.modules.addTab(self.researcher, "Investigador")
        self.setCentralWidget(self.modules)

    def _controls(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.topic = QPlainTextEdit()
        self.topic.setPlaceholderText("Ej.: detección de Sigatoka negra en banano con imágenes")
        self.topic.setFixedHeight(80)
        self.topic.textChanged.connect(lambda: self.topic.setStyleSheet(""))
        hint = QLabel("* Campo obligatorio")
        hint.setStyleSheet("color: gray")
        layout.addWidget(hint)
        layout.addWidget(QLabel("Tema o pregunta de investigación *"))
        layout.addWidget(self.topic)
        row = QHBoxLayout()
        row.addWidget(QLabel("Palabras clave (separadas por comas)"), 1)
        self.suggest = self._button("Sugerir", self.ask_keywords)
        self.suggest.setToolTip("El modelo local propone palabras en español, inglés y portugués")
        row.addWidget(self.suggest)
        layout.addLayout(row)
        self.keywords = QPlainTextEdit()
        self.keywords.setPlaceholderText("Ej.: imágenes, images, visión por computadora")
        self.keywords.setToolTip(
            "Orientan la búsqueda y ponen primero los documentos que las mencionan. No descartan."
        )
        self.keywords.setFixedHeight(64)
        layout.addWidget(self.keywords)
        form = QFormLayout()
        self.mode = QComboBox()
        self.mode.addItem("Parcial (búsqueda rápida)", PARTIAL)
        self.mode.addItem("Completa (búsqueda amplia)", COMPLETE)
        self.mode.addItem("Sistemática (PRISMA, decides tú)", SYSTEMATIC)
        self.limit = QSpinBox()
        self.limit.setRange(NO_LIMIT, 10_000)
        self.limit.setSpecialValueText("Todos los relevantes")
        self.limit.setToolTip(
            f"La revisión parcial siempre lee hasta {DEFAULT_LIMIT[PARTIAL]}. En la completa lo "
            "eliges tú: bájalo hasta 0 para leer todos los relevantes. Cada documento tarda unos "
            f"{SECONDS_PER_PAPER} segundos."
        )
        self.own_limit = DEFAULT_LIMIT[COMPLETE]
        self.mode.currentIndexChanged.connect(self.mode_changed)
        self.mode_changed()
        self.since = QSpinBox()
        self.since.setRange(1949, date.today().year)
        self.since.setSpecialValueText("Cualquier año")
        self.since.setValue(date.today().year - 8)
        self.required, self.exclude = QLineEdit(), QLineEdit()
        self.required.setPlaceholderText("Ej.: imágenes, images; mazorca, pod")
        self.required.setToolTip(
            "Descarta los documentos que no mencionen ninguna en el título o el resumen. Con punto "
            "y coma añades otra condición que también deben cumplir. Incluye los términos en inglés."
        )
        self.exclude.setPlaceholderText("Ej.: fungicida, control biológico")
        self.exclude.setToolTip("Descarta los documentos que tengan alguna en el título.")
        form.addRow("Debe mencionar", self.required)
        form.addRow("Excluir del título", self.exclude)
        form.addRow("Modo", self.mode)
        form.addRow("Máximo de documentos", self.limit)
        form.addRow("Desde el año", self.since)
        layout.addLayout(form)

        box = QGroupBox("Fuentes * (al menos una, o un documento propio)")
        grid = QGridLayout(box)
        self.sources: dict[str, QCheckBox] = {}
        for number, source in enumerate(SOURCES.values()):
            check = QCheckBox(source.label)
            self.sources[source.name] = check
            grid.addWidget(check, number // 2, number % 2)
        self.refresh_keys()
        layout.addWidget(box)

        layout.addWidget(QLabel("Documentos propios (PDF, BIB, RIS, CSV, enlace o DOI)"))
        self.added = QListWidget()
        self.added.setMaximumHeight(90)
        layout.addWidget(self.added)
        row = QHBoxLayout()
        for text, action in (
            ("Archivo…", self.add_files),
            ("Enlace o DOI…", self.add_link),
            ("Quitar", lambda: self.added.takeItem(self.added.currentRow())),
        ):
            row.addWidget(self._button(text, action))
        layout.addLayout(row)

        self.preview_first = QCheckBox("Revisar la lista antes de leer")
        self.preview_first.setChecked(True)
        self.preview_first.setToolTip(
            "Se detiene después de filtrar para que quites documentos. Desmárcala si vas a dejar el "
            "programa trabajando solo."
        )
        layout.addWidget(self.preview_first)
        self.pending = QPushButton()
        self.pending.clicked.connect(self.open_pending)
        self.pending.hide()
        layout.addWidget(self.pending)
        self.pending_file = ""
        self.start = self._button("Iniciar revisión", self.begin)
        self.start.setDefault(True)
        self.stop = self._button("Detener", self.halt)
        self.stop.setEnabled(False)
        row = QHBoxLayout()
        row.addWidget(self.start)
        row.addWidget(self.stop)
        layout.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setValue(0)
        self.status = QLabel("Listo")
        self.status.setWordWrap(True)
        layout.addWidget(self.bar)
        layout.addWidget(self.status)
        layout.addStretch()
        row = QHBoxLayout()
        row.addWidget(self._button("Abrir revisión anterior…", self.open_previous))
        row.addWidget(self._button("Claves…", self.open_keys))
        layout.addLayout(row)
        return panel

    def _results(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.tabs = QTabWidget()
        self.studies, self.reviews = Table(STUDY_FIELDS), Table(REVIEW_FIELDS)
        for table in (self.studies, self.reviews):
            table.itemDoubleClicked.connect(self.open_item)
        self.preview = Preview(self.accept_list)
        self.preview.table.itemDoubleClicked.connect(self.open_item)
        self.report = QTextBrowser()
        self.report.setOpenExternalLinks(True)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        for widget, title in (
            (self.preview, "Vista previa"),
            (self.studies, "Estudios"),
            (self.reviews, "Reviews"),
            (self.report, "Informe"),
            (self.log, "Registro"),
        ):
            self.tabs.addTab(widget, title)
        self.tabs.setCurrentWidget(self.studies)
        layout.addWidget(self.tabs)
        note = QLabel(
            "Amarillo = sin verificar. Pasa el cursor para ver la cita. "
            "Doble clic en el DOI o en el documento para abrirlo."
        )
        layout.addWidget(note)
        row = QHBoxLayout()
        self.exports = []
        for text, name in (
            ("Abrir tabla (Excel)", "tabla.xlsx"),
            ("Abrir informe", "informe.md"),
            ("Abrir BibTeX", "referencias.bib"),
            ("Abrir PRISMA", "prisma.svg"),
            ("Abrir carpeta", ""),
        ):
            button = self._button(text, lambda _=False, name=name: self.open_file(name))
            button.setEnabled(False)
            self.exports.append(button)
            row.addWidget(button)
        layout.addLayout(row)
        return panel

    @staticmethod
    def _button(text: str, action) -> QPushButton:
        button = QPushButton(text)
        button.clicked.connect(action)
        return button

    def refresh_keys(self):
        """Enable only the sources that can be used with the saved keys."""
        keys = load_settings().keys
        for name, check in self.sources.items():
            usable = not SOURCES[name].key or SOURCES[name].key in keys
            if usable != check.isEnabled() or not check.property("seen"):
                check.setChecked(usable)
            check.setProperty("seen", True)
            check.setEnabled(usable)
            check.setToolTip("" if usable else "Falta la clave: pulsa «Claves…»")

    def changeEvent(self, event):  # noqa: N802
        """Notice new keys when the user comes back to the window."""
        if event.type() == event.Type.ActivationChange and self.isActiveWindow():
            self.refresh_keys()
        super().changeEvent(event)

    def add_files(self):
        """Pick local documents."""
        names, _ = QFileDialog.getOpenFileNames(self, "Agregar documentos", str(Path.home()), FILES)
        self.added.addItems(names)

    def add_link(self):
        """Ask for a link or DOI."""
        text, accepted = QInputDialog.getText(
            self, "Agregar", "Enlace o DOI del artículo:", QLineEdit.EchoMode.Normal
        )
        if accepted and text.strip():
            self.added.addItem(text.strip())

    def mode_changed(self):
        """Fix the limit outside completa and give back the user's own there."""
        mode = self.mode.currentData()
        if self.limit.isEnabled() and mode != COMPLETE:
            self.own_limit = self.limit.value()
        self.limit.setEnabled(mode == COMPLETE)
        self.limit.setValue(self.own_limit if mode == COMPLETE else DEFAULT_LIMIT[mode])
        if hasattr(self, "preview_first"):
            self.preview_first.setEnabled(mode != SYSTEMATIC)

    def ask_keywords(self):
        """Ask the local model for keywords on the topic."""
        topic = " ".join(self.topic.toPlainText().split())
        if not topic:
            self.need_topic()
            return
        self.suggest.setEnabled(False)
        self.suggest.setText("Pensando…")
        self.suggester = Suggester(topic)
        self.suggester.ready.connect(self.add_keywords)
        self.suggester.failed.connect(
            lambda message: self.closing or QMessageBox.warning(self, "Palabras clave", message)
        )
        self.suggester.finished.connect(self.suggested)
        self.suggester.start()

    def add_keywords(self, words: list[str]):
        """Add the proposals to what the user already wrote."""
        current = self.keywords.toPlainText()
        self.keywords.setPlainText(", ".join(split_terms(f"{current}, {', '.join(words)}")))

    def suggested(self):
        """Release the thread that asked for keywords."""
        self.suggester = None
        self.suggest.setEnabled(True)
        self.suggest.setText("Sugerir")
        self.finish_closing()

    def need_topic(self):
        """Point at the missing topic."""
        self.topic.setStyleSheet("border: 1px solid #C0392B")
        self.topic.setFocus()
        QMessageBox.information(
            self, "Falta información", "Escribe el tema o la pregunta de investigación."
        )

    def accept_list(self):
        """Start reading the papers that kept their tick."""
        if self.worker:
            self.worker.resume(self.preview.removed())
            self.preview.setEnabled(False)
            self.tabs.setCurrentWidget(self.studies)

    def show_list(self, papers: list[dict]):
        """Let the user leave papers out."""
        options = self.worker.options
        self.preview.fill(papers, options.keywords, options.limit)
        self.preview.setEnabled(True)
        self.tabs.setCurrentWidget(self.preview)
        self.status.setText("Revisa la lista y pulsa «Comenzar lectura».")
        self.bar.setRange(0, 1)
        QApplication.alert(self)

    def begin(self):
        """Start the review in the background."""
        topic = " ".join(self.topic.toPlainText().split())
        chosen = [name for name, check in self.sources.items() if check.isChecked()]
        added = [self.added.item(i).text() for i in range(self.added.count())]
        if not topic:
            self.need_topic()
            return
        if not (chosen or added):
            QMessageBox.information(
                self, "Falta información", "Elige al menos una fuente o agrega un documento propio."
            )
            return
        since = self.since.value() if self.since.value() > self.since.minimum() else None
        self.clear()
        self.worker = Worker(
            Options(
                topic, self.mode.currentData(), since, chosen, added, self.limit.value(),
                split_terms(self.keywords.toPlainText()), split_groups(self.required.text()),
                split_terms(self.exclude.text()),
            ),
            self.preview_first.isChecked() and self.mode.currentData() != SYSTEMATIC,
        )
        self.worker.paused.connect(self.pause)
        self.worker.listed.connect(self.show_list)
        self.worker.progress.connect(self.advance)
        self.worker.located.connect(self.locate)
        self.worker.finished_ok.connect(self.complete)
        self.worker.failed.connect(self.fail)
        self.worker.stopped.connect(
            lambda: self.settle("Detenido. Inicia la misma revisión para continuar donde quedó.")
        )
        self.worker.finished.connect(self.thread_ended)
        self.start.setEnabled(False)
        self.stop.setEnabled(True)
        self.bar.setRange(0, 0)
        self.worker.start()

    def locate(self, folder: str):
        """Remember where the running review saves its files."""
        self.folder = Path(folder)

    def halt(self):
        """Ask the worker to stop after the current step."""
        if self.worker:
            self.worker.cancel.set()
            self.stop.setEnabled(False)
            self.status.setText("Deteniendo al terminar el paso actual…")

    def clear(self):
        """Empty the results."""
        self.folder = None
        self.pending.hide()
        self.start.setText("Iniciar revisión")
        self.preview.table.setRowCount(0)
        self.preview.go.setEnabled(False)
        self.studies.setRowCount(0)
        self.reviews.setRowCount(0)
        self.report.clear()
        self.log.clear()
        for button in self.exports:
            button.setEnabled(False)

    def show_record(self, record: dict):
        """Add a document to its table."""
        (self.reviews if record["kind"] == REVIEW else self.studies).add(record)

    def advance(self, event: Event):
        """Show one progress message."""
        self.log.appendPlainText(event.message)
        if not (self.worker and self.worker.cancel.is_set()):
            self.status.setText(event.message)
        self.bar.setRange(0, event.total)
        self.bar.setValue(event.done)
        if event.record:
            self.show_record(event.record)

    def settle(self, message: str):
        """Return the controls to their idle state."""
        self.preview.setEnabled(False)
        self.start.setEnabled(True)
        self.stop.setEnabled(False)
        self.bar.setRange(0, 1)
        self.bar.setValue(0)
        self.status.setText(message)

    def pause(self, message: str, path: str):
        """Tell what the systematic review waits for."""
        self.settle(message)
        self.log.appendPlainText(message)
        self.pending_file = path
        if path:
            self.pending.setText(f"Abrir {Path(path).name}")
            self.pending.show()
        self.start.setText("Continuar revisión")
        for button in self.exports[-1:]:  # only the folder exists so far
            button.setEnabled(True)
        if not self.closing:
            QMessageBox.information(self, "Falta tu decisión", message)

    def open_pending(self):
        """Open the file that the review waits for."""
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.pending_file))

    def fail(self, message: str):
        """Explain a failed review."""
        self.settle("No se pudo terminar.")
        if not self.closing:
            QMessageBox.warning(self, "Revisión literaria", message)

    def complete(self, folder: str):
        """Show the finished report."""
        self.settle(f"Terminado: {folder}")
        self.bar.setValue(1)
        self.show_folder(Path(folder))

    def show_folder(self, folder: Path):
        """Load the exported files of a review."""
        self.folder = folder
        report = folder / "informe.md"
        if report.exists():
            self.report.setMarkdown(report.read_text(encoding="utf-8"))
            self.tabs.setCurrentWidget(self.report)
        for button in self.exports:
            button.setEnabled(True)
        self.exports[3].setEnabled((folder / "prisma.svg").exists())

    def open_previous(self):
        """Load a saved review."""
        if self.worker:
            return
        output = load_settings().output
        chosen = QFileDialog.getExistingDirectory(
            self, "Elige la carpeta de la revisión", str(output if output.exists() else Path.home())
        )
        if not chosen:
            return
        state = load_state(Path(chosen))
        if not state:
            QMessageBox.information(self, "Revisión literaria", "Esa carpeta no tiene una revisión.")
            return
        self.clear()
        options = state["options"]
        self.topic.setPlainText(options["topic"])
        self.keywords.setPlainText(", ".join(options.get("keywords", [])))
        self.required.setText("; ".join(", ".join(g) for g in options.get("required", [])))
        self.exclude.setText(", ".join(options.get("exclude", [])))
        # The same options are needed to continue that review
        self.mode.setCurrentIndex(self.mode.findData(options["mode"]))
        self.since.setValue(options.get("since") or self.since.minimum())
        if options["mode"] == COMPLETE:
            self.limit.setValue(options.get("limit", NO_LIMIT))
        for name, check in self.sources.items():
            check.setChecked(check.isEnabled() and name in options.get("sources", []))
        self.added.clear()
        self.added.addItems(options.get("added", []))
        for record in state["records"]:
            self.show_record(record)
        self.show_folder(Path(chosen))
        self.status.setText("Revisión cargada" if state["finished"] else "Revisión sin terminar")
        if not state["finished"] and options["mode"] == SYSTEMATIC:
            self.start.setText("Continuar revisión")

    def open_file(self, name: str):
        """Open an exported file with the desktop's program."""
        if self.folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder / name)))

    def open_item(self, item: QTableWidgetItem):
        """Open the DOI or the downloaded file of the clicked cell."""
        target = item.data(Qt.ItemDataRole.UserRole) or ""
        if target.startswith(("https://", "http://")):
            QDesktopServices.openUrl(QUrl(target))
        elif target:
            self.open_file(target)

    def open_keys(self):
        """Open the keys file in a text editor."""
        ensure_config()
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(CONFIG_FILE))):
            QMessageBox.information(self, "Claves", f"Edita este archivo:\n{CONFIG_FILE}")

    def thread_ended(self):
        """Release the worker, and finish closing if the user asked to."""
        self.worker = None
        self.finish_closing()

    def finish_closing(self):
        """Close the window once every background task has ended, if the user asked to."""
        if self.closing and not (self.worker or self.suggester or self.researcher.busy()):
            self.close()

    def closeEvent(self, event):  # noqa: N802
        """Stop the review cleanly before closing."""
        if not (self.worker or self.suggester or self.researcher.busy()):
            event.accept()
            return
        event.ignore()
        if not self.closing:
            self.closing = True
            self.halt()
            self.researcher.halt()
            self.status.setText("Guardando el avance antes de cerrar…")


def main() -> int:
    """Open the window."""
    app = QApplication(sys.argv)
    app.setApplicationName("Revisión literaria")
    app.setDesktopFileName("litreview")
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("icon.png"))))
    app.setAttribute(Qt.ApplicationAttribute.AA_DontShowIconsInMenus, False)
    window = Window()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
