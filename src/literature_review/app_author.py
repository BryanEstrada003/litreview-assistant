"""The researcher tab of the desktop window."""

import threading
from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from literature_review import author
from literature_review.analyze import split_terms
from literature_review.config import load_settings
from literature_review.models import Cancelled, ReviewError

SHEETS = ("Resumen", "Publicaciones", "Autores citados", "Revistas", "Top 10")


class Task(QThread):
    """Run one call without freezing the window."""

    progress = Signal(object)
    done = Signal(object)
    failed = Signal(str)
    stopped = Signal()

    def __init__(self, work):
        """Keep work(notify, cancel) until the thread starts."""
        super().__init__()
        self.work, self.cancel = work, threading.Event()

    def run(self):
        """Do the work and report how it ended."""
        try:
            self.done.emit(self.work(self.progress.emit, self.cancel))
        except Cancelled:
            self.stopped.emit()
        except ReviewError as error:
            self.failed.emit(str(error))
        except Exception as error:  # show it instead of closing the window
            self.failed.emit(f"Error inesperado: {type(error).__name__}: {error}")


class AuthorPanel(QWidget):
    """Search a researcher, pick the right one and analyse them."""

    idle = Signal()

    def __init__(self):
        """Build the controls on the left and the four tables on the right."""
        super().__init__()
        self.task: Task | None = None
        self.folder: Path | None = None
        splitter = QSplitter()
        splitter.addWidget(self._controls())
        splitter.addWidget(self._results())
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([380, 900])
        QHBoxLayout(self).addWidget(splitter)

    def _controls(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        hint = QLabel("* Campo obligatorio")
        hint.setStyleSheet("color: gray")
        layout.addWidget(hint)
        layout.addWidget(QLabel("Nombre del investigador *"))
        row = QHBoxLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("Ej.: Michael Estrada Santana")
        self.name.returnPressed.connect(self.search)
        self.find = self._button("Buscar", self.search)
        row.addWidget(self.name, 1)
        row.addWidget(self.find)
        layout.addLayout(row)
        layout.addWidget(QLabel("ORCID (opcional)"))
        self.orcid = QLineEdit()
        self.orcid.setPlaceholderText("Ej.: 0009-0001-9644-8322 o su enlace")
        self.orcid.returnPressed.connect(self.search)
        layout.addWidget(self.orcid)
        layout.addWidget(QLabel("¿Cuál es? * (puede haber varios con el mismo nombre)"))
        self.found = QListWidget()
        self.found.setWordWrap(True)
        self.found.setAlternatingRowColors(True)
        self.found.currentItemChanged.connect(lambda *_: self.refresh())
        layout.addWidget(self.found, 1)
        form = QFormLayout()
        self.keywords = QLineEdit()
        self.keywords.setPlaceholderText("Ej.: pheno (opcional)")
        self.keywords.setToolTip(
            "Solo se analizan sus publicaciones que las tengan. Vale una raíz: «pheno» incluye "
            "phenotyping y phenomics, pero también phenomena."
        )
        self.title_only = QCheckBox("Buscarlas solo en el título")
        self.since = QSpinBox()
        self.since.setRange(1949, date.today().year)
        self.since.setSpecialValueText("Cualquier año")
        self.since.setValue(date.today().year - 5)
        self.limit = QSpinBox()
        self.limit.setRange(0, 10_000)
        self.limit.setSpecialValueText("Todas")
        self.limit.setValue(author.DEFAULT_MAX)
        self.limit.setToolTip("Se toman las más recientes. Resumir cada una tarda unos segundos.")
        form.addRow("Palabras clave", self.keywords)
        form.addRow("", self.title_only)
        form.addRow("Desde el año", self.since)
        form.addRow("Máximo de publicaciones", self.limit)
        layout.addLayout(form)
        row = QHBoxLayout()
        self.start = self._button("Analizar", self.begin)
        self.stop = self._button("Detener", self.halt)
        row.addWidget(self.start)
        row.addWidget(self.stop)
        layout.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setValue(0)
        self.status = QLabel("Escribe un nombre y pulsa «Buscar».")
        self.status.setWordWrap(True)
        layout.addWidget(self.bar)
        layout.addWidget(self.status)
        self.refresh()
        return panel

    def _results(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.tabs = QTabWidget()
        self.sheets: dict[str, QTableWidget] = {}
        for name in SHEETS:
            table = QTableWidget()
            table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            table.setWordWrap(True)
            table.verticalHeader().hide()
            table.itemDoubleClicked.connect(self.open_link)
            self.sheets[name] = table
            self.tabs.addTab(table, name)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.tabs.addTab(self.log, "Registro")
        layout.addWidget(self.tabs)
        note = QLabel(
            "Datos de OpenAlex y ORCID; el resumen, el tipo y la síntesis los escribe el modelo local. "
            "Doble clic en un enlace para abrirlo."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        row = QHBoxLayout()
        self.exports = []
        for text, name in (("Abrir informe", "informe.md"), ("Abrir tabla (Excel)", "tabla.xlsx"),
                           ("Abrir carpeta", "")):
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

    def busy(self) -> bool:
        """Tell whether something is running."""
        return self.task is not None

    def refresh(self):
        """Enable the buttons that make sense now."""
        if not hasattr(self, "start"):
            return
        self.find.setEnabled(not self.task)
        self.start.setEnabled(not self.task and self.found.currentItem() is not None)
        self.stop.setEnabled(bool(self.task))

    def _launch(self, work, done):
        self.task = Task(work)
        self.task.done.connect(done)
        self.task.progress.connect(self.advance)
        self.task.failed.connect(self.fail)
        self.task.stopped.connect(
            lambda: self.status.setText("Detenido. Repite el mismo análisis para continuarlo.")
        )
        self.task.finished.connect(self.ended)
        self.bar.setRange(0, 0)
        self.refresh()
        self.task.start()

    def search(self):
        """List the researchers that the text may mean."""
        if self.task:
            return
        text = self.name.text().strip()
        if not text:
            self.name.setFocus()
            QMessageBox.information(self, "Falta información", "Escribe el nombre del investigador.")
            return
        orcid = self.orcid.text().strip()
        self.found.clear()
        self.status.setText("Buscando en OpenAlex y ORCID…")
        self._launch(
            lambda notify, cancel: author.find_authors(text, load_settings().keys, orcid),
            self.show_found,
        )

    def show_found(self, candidates: list[dict]):
        """Show one entry per candidate; a single one is already selected."""
        for candidate in candidates:
            item = QListWidgetItem(
                f"{candidate['name']}: {'; '.join(candidate['affiliations']) or 'sin afiliación'}\n"
                + (f"{candidate['works']} trabajos. " if candidate["id"] else "Solo en ORCID. ")
                + ", ".join(candidate["topics"])
                + (f"\nORCID {candidate['orcid']}" if candidate["orcid"] else "")
            )
            item.setData(Qt.ItemDataRole.UserRole, candidate)
            item.setToolTip(author.describe(candidate))
            self.found.addItem(item)
        if len(candidates) == 1:
            self.found.setCurrentRow(0)
            self.status.setText("Pulsa «Analizar».")
        else:
            self.status.setText("Elige el investigador y pulsa «Analizar».")

    def begin(self):
        """Analyse the chosen researcher."""
        item = self.found.currentItem()
        if self.task or item is None:
            return
        chosen = item.data(Qt.ItemDataRole.UserRole)
        since = self.since.value() if self.since.value() > self.since.minimum() else None
        keywords, limit = split_terms(self.keywords.text()), self.limit.value()
        title_only = self.title_only.isChecked()
        self.clear()

        def work(notify, cancel):
            study = author.Study(
                chosen, keywords, since, limit, load_settings(), notify, cancel, title_only
            )
            self.folder = study.folder
            return study.run()

        self._launch(work, self.complete)

    def clear(self):
        """Empty the results."""
        self.folder = None
        self.log.clear()
        for table in self.sheets.values():
            table.setRowCount(0)
        for button in self.exports:
            button.setEnabled(False)

    def advance(self, event):
        """Show one progress message."""
        self.log.appendPlainText(event.message)
        if not (self.task and self.task.cancel.is_set()):
            self.status.setText(event.message)
        self.bar.setRange(0, event.total)
        self.bar.setValue(event.done)

    def complete(self, folder: Path):
        """Fill the tables from the finished analysis."""
        self.folder = Path(folder)
        for name, (headers, widths, rows) in author.tables(author.load_study(self.folder)).items():
            table = self.sheets[name]
            table.setColumnCount(len(headers))
            table.setHorizontalHeaderLabels(headers)
            table.setRowCount(len(rows))
            for column, width in enumerate(widths):
                table.setColumnWidth(column, width * 7)
            for row, values in enumerate(rows):
                for column, value in enumerate(values):
                    text = "" if value is None else str(value)
                    item = QTableWidgetItem(text)
                    item.setToolTip(text)
                    if text.startswith(("https://", "http://")):
                        item.setForeground(self.palette().link())
                    table.setItem(row, column, item)
        about = self.sheets["Resumen"]  # a paragraph has to be read whole
        about.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        about.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        for button in self.exports:
            button.setEnabled(True)
        self.status.setText(f"Terminado: {folder}")
        self.tabs.setCurrentIndex(0)
        QApplication.alert(self)

    def fail(self, message: str):
        """Explain what went wrong."""
        self.status.setText("No se pudo terminar.")
        if not (self.task and self.task.cancel.is_set()):
            QMessageBox.warning(self, "Investigador", message)

    def halt(self):
        """Ask the running task to stop after the current step."""
        if self.task:
            self.task.cancel.set()
            self.stop.setEnabled(False)
            self.status.setText("Deteniendo al terminar el paso actual…")

    def ended(self):
        """Release the thread."""
        self.task = None
        self.bar.setRange(0, 1)
        self.bar.setValue(0)
        self.refresh()
        self.idle.emit()

    def open_link(self, item: QTableWidgetItem):
        """Open the web address of the clicked cell."""
        if item.text().startswith(("https://", "http://")):
            QDesktopServices.openUrl(QUrl(item.text()))

    def open_file(self, name: str):
        """Open an exported file with the desktop's program."""
        if self.folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder / name)))
