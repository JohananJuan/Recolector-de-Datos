from __future__ import annotations

from pathlib import Path

from PyQt5.QtCore import QThread, QUrl, pyqtSignal
from PyQt5.QtWebEngineWidgets import QWebEngineView
from PyQt5.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QMessageBox,
                             QPushButton, QVBoxLayout, QWidget)

from analisis.dashboard import construir_dashboard, generar_corpus
from core.rutas import DATA_DIR
from entrenamiento.tipos import REPORTE_JSON

DESTINO = DATA_DIR / "dashboard"
VACIO = ("<body style='background:#11111b;color:#a6adc8;font-family:Segoe UI;"
         "display:grid;place-items:center;height:90vh'>"
         "<div style='text-align:center'><h2 style='color:#89b4fa'>Dashboard</h2>"
         "Ejecuta un análisis en la pestaña <b>Análisis</b> para generarlo.</div></body>")


class _Worker(QThread):
    listo = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, df, raiz, parent=None):
        super().__init__(parent)
        self._df, self._raiz = df, raiz

    def run(self):
        try:
            self.listo.emit(str(construir_dashboard(self._df, self._raiz, DESTINO, REPORTE_JSON)))
        except Exception as e:
            self.error.emit(f"{type(e).__name__}: {e}")


class VistaDashboard(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._df = None
        self._worker = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 18, 18, 18)
        fila = QHBoxLayout()
        self._lbl = QLabel("Sin datos")
        self._lbl.setObjectName("subtitulo")
        self._btn = QPushButton("Generar corpus…")
        self._btn.setObjectName("exito")
        self._btn.setEnabled(False)
        self._btn.clicked.connect(self._corpus)
        fila.addWidget(self._lbl, 1)
        fila.addWidget(self._btn)
        lay.addLayout(fila)
        self._web = QWebEngineView()
        self._web.setHtml(VACIO)
        lay.addWidget(self._web, 1)

    def cargar(self, resultado, raiz) -> None:
        self._df = resultado.limpio if not resultado.limpio.empty else resultado.crudo
        self._lbl.setText("Generando dashboard…")
        self._worker = _Worker(self._df.copy(), raiz, self)
        self._worker.listo.connect(self._mostrar)
        self._worker.error.connect(lambda m: (self._lbl.setText("Error"),
                                              QMessageBox.critical(self, "Dashboard", m)))
        self._worker.start()

    def _mostrar(self, ruta: str) -> None:
        self._web.load(QUrl.fromLocalFile(ruta))
        self._lbl.setText(f"{len(self._df)} imágenes")
        self._btn.setEnabled(True)

    def _corpus(self) -> None:
        carpeta = QFileDialog.getExistingDirectory(self, "Carpeta destino del corpus")
        if carpeta:
            out = generar_corpus(self._df, Path(carpeta) / "corpus_residuos")
            QMessageBox.information(self, "Corpus", f"Corpus generado en:\n{out}")