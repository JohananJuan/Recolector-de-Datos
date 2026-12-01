from __future__ import annotations

import traceback
from typing import Optional

import torch

from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from controladores.controlador_entrenamiento import ControladorEntrenamiento
from entrenamiento.tipos import (
    ConfigEntrenamiento,
    EntrenamientoCancelado,
    ResultadoEntrenamiento,
)
from ui.widgets.consola import Consola
from ui.widgets.tabla_datos import TablaDatos
from ui.widgets.tarjeta import Tarjeta


class _Worker(QThread):
    log = pyqtSignal(str, str)
    progreso = pyqtSignal(float, str)
    terminado = pyqtSignal(object)
    cancelado = pyqtSignal()
    error = pyqtSignal(str)

    def __init__(self, controlador, cfg: ConfigEntrenamiento, parent=None):
        super().__init__(parent)
        self._ctrl = controlador
        self._cfg = cfg

    def run(self) -> None:
        try:
            resultado = self._ctrl.ejecutar(
                self._cfg,
                al_log=lambda mensaje, nivel="": self.log.emit(mensaje, nivel),
                al_progreso=self.progreso.emit,
            )
            self.terminado.emit(resultado)
        except EntrenamientoCancelado:
            self.cancelado.emit()
        except Exception as e:
            traceback.print_exc()
            self.error.emit(f"{type(e).__name__}: {e}")


class VistaEntrenamiento(QWidget):
    def __init__(self, controlador: ControladorEntrenamiento, parent=None):
        super().__init__(parent)
        self._ctrl = controlador
        self._worker: Optional[_Worker] = None
        self._cfg_actual: Optional[ConfigEntrenamiento] = None
        self._chk_fuentes: dict[str, QCheckBox] = {}
        self._widgets_param: dict[str, QWidget] = {}
        self._construir_ui()
        self._aplicar_parametros_modelo()

    # Construcción de la interfaz
    def _construir_ui(self) -> None:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)

        contenido = QWidget()
        layout = QVBoxLayout(contenido)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        titulo = QLabel("Entrenamiento del clasificador")
        titulo.setObjectName("titulo")
        sub = QLabel(
            "Arma el dataset (validación, limpieza, deduplicado y división "
            "train/val/test), entrena y deja el modelo listo para Captura."
        )
        sub.setObjectName("subtitulo")
        sub.setWordWrap(True)
        layout.addWidget(titulo)
        layout.addWidget(sub)

        defecto = self._ctrl.config_por_defecto()
        fila = QHBoxLayout()
        fila.setSpacing(12)
        fila.addWidget(self._grupo_datos(defecto), stretch=1)
        fila.addWidget(self._grupo_modelo(defecto), stretch=1)
        layout.addLayout(fila)

        layout.addLayout(self._fila_acciones())

        self._lbl_estado = QLabel("Listo.")
        self._barra = QProgressBar()
        self._barra.setRange(0, 1000)
        self._barra.setValue(0)
        layout.addWidget(self._lbl_estado)
        layout.addWidget(self._barra)

        layout.addLayout(self._fila_kpis())

        self._tabla = TablaDatos()
        self._tabla.setMaximumHeight(150)
        layout.addWidget(self._tabla)

        grupo = QGroupBox("Registro")
        gl = QVBoxLayout(grupo)
        self._consola = Consola()
        self._consola.setMinimumHeight(220)
        gl.addWidget(self._consola)
        layout.addWidget(grupo, stretch=1)

        scroll.setWidget(contenido)
        raiz = QVBoxLayout(self)
        raiz.setContentsMargins(0, 0, 0, 0)
        raiz.addWidget(scroll)

    def _grupo_datos(self, d: ConfigEntrenamiento) -> QGroupBox:
        grupo = QGroupBox("Datos")
        lay = QVBoxLayout(grupo)
        for clave, etiqueta in self._ctrl.fuentes().items():
            chk = QCheckBox(etiqueta)
            chk.setChecked(clave in d.fuentes)
            self._chk_fuentes[clave] = chk
            lay.addWidget(chk)

        self._chk_limpieza = QCheckBox("Limpieza de ruido (etapa 2.1) por clase")
        self._chk_limpieza.setChecked(d.limpieza)
        self._chk_calidad = QCheckBox(
            "Filtrar por calidad (brillo, nitidez, ruido, tamaño)")
        self._chk_calidad.setChecked(d.calidad)
        self._chk_solo = QCheckBox("Solo preparar el dataset (no entrenar)")
        self._chk_solo.setChecked(d.solo_dataset)
        for chk in (self._chk_limpieza, self._chk_calidad, self._chk_solo):
            lay.addWidget(chk)
        lay.addStretch()
        return grupo

    def _grupo_modelo(self, d: ConfigEntrenamiento) -> QGroupBox:
        grupo = QGroupBox("Modelo")
        form = QFormLayout(grupo)

        self._combo_modelo = QComboBox()
        for clave, etiqueta in self._ctrl.modelos().items():
            self._combo_modelo.addItem(etiqueta, clave)
        idx = self._combo_modelo.findData(d.modelo)
        if idx >= 0:
            self._combo_modelo.setCurrentIndex(idx)
        self._combo_modelo.currentIndexChanged.connect(
            self._aplicar_parametros_modelo)
        form.addRow("Modelo:", self._combo_modelo)

        self._sp_epochs = QSpinBox()
        self._sp_epochs.setRange(1, 1000)
        self._sp_epochs.setValue(d.epochs)
        form.addRow("Épocas:", self._sp_epochs)

        self._sp_batch = QSpinBox()
        self._sp_batch.setRange(1, 512)
        self._sp_batch.setValue(d.batch)
        form.addRow("Batch:", self._sp_batch)

        self._sp_lr = QDoubleSpinBox()
        self._sp_lr.setDecimals(6)
        self._sp_lr.setRange(1e-6, 1.0)
        self._sp_lr.setSingleStep(1e-4)
        self._sp_lr.setValue(d.lr)
        self._widgets_param["lr"] = self._sp_lr
        form.addRow("Learning rate:", self._sp_lr)

        self._in_base = QLineEdit(d.base_yolo)
        self._in_base.setToolTip(
            "Pesos base de YOLO (se descargan la primera vez; requiere internet)")
        self._widgets_param["base_yolo"] = self._in_base
        form.addRow("Pesos base:", self._in_base)

        self._sp_workers = QSpinBox()
        self._sp_workers.setRange(0, 16)
        self._sp_workers.setValue(d.workers)
        self._sp_workers.setToolTip(
            "En Windows 0 es lo más estable dentro de la aplicación")
        form.addRow("Workers:", self._sp_workers)

        self._combo_device = QComboBox()
        self._combo_device.addItems(["auto", "cpu", "0"])
        self._combo_device.setCurrentText(d.device)
        form.addRow("Dispositivo:", self._combo_device)
        return grupo

    def _fila_acciones(self) -> QHBoxLayout:
        fila = QHBoxLayout()
        fila.setSpacing(8)
        self._btn_entrenar = QPushButton("▶ Entrenar")
        self._btn_entrenar.setObjectName("exito")
        self._btn_entrenar.clicked.connect(self._entrenar)

        self._btn_cancelar = QPushButton("■ Cancelar")
        self._btn_cancelar.setObjectName("peligro")
        self._btn_cancelar.setEnabled(False)
        self._btn_cancelar.clicked.connect(self._cancelar)

        self._btn_recargar = QPushButton("↻ Recargar modelo en Captura")
        self._btn_recargar.setToolTip(
            "Úsalo si entrenaste fuera de la app (por terminal)")
        self._btn_recargar.clicked.connect(self._recargar)

        for b in (self._btn_entrenar, self._btn_cancelar, self._btn_recargar):
            fila.addWidget(b)
        fila.addStretch()
        return fila

    def _fila_kpis(self) -> QHBoxLayout:
        fila = QHBoxLayout()
        self._kpi_total = Tarjeta("Imágenes", variante="metrica")
        self._kpi_train = Tarjeta("Train", variante="metrica")
        self._kpi_val = Tarjeta("Val", variante="metrica")
        self._kpi_test = Tarjeta("Test", variante="metrica")
        self._kpi_exactitud = Tarjeta("Exactitud en test", variante="metrica")
        for k in (self._kpi_total, self._kpi_train, self._kpi_val,
                  self._kpi_test, self._kpi_exactitud):
            fila.addWidget(k)
        return fila

    # Configuración
    def _aplicar_parametros_modelo(self) -> None:
        clave = self._combo_modelo.currentData()
        if clave is None:
            return
        usados = self._ctrl.parametros_de(clave)
        for nombre, widget in self._widgets_param.items():
            widget.setEnabled(nombre in usados)

    def _leer_config(self) -> ConfigEntrenamiento:
        defecto = self._ctrl.config_por_defecto()
        return ConfigEntrenamiento(
            fuentes=tuple(c for c, chk in self._chk_fuentes.items()
                          if chk.isChecked()),
            modelo=self._combo_modelo.currentData(),
            base_yolo=self._in_base.text().strip() or defecto.base_yolo,
            epochs=self._sp_epochs.value(),
            batch=self._sp_batch.value(),
            lr=self._sp_lr.value(),
            workers=self._sp_workers.value(),
            device=self._combo_device.currentText(),
            limpieza=self._chk_limpieza.isChecked(),
            calidad=self._chk_calidad.isChecked(),
            solo_dataset=self._chk_solo.isChecked(),
        )

    def _ocupado(self, si: bool) -> None:
        self._btn_entrenar.setEnabled(not si)
        self._btn_recargar.setEnabled(not si)
        self._btn_cancelar.setEnabled(si)
        for chk in self._chk_fuentes.values():
            chk.setEnabled(not si)
        for w in (self._chk_limpieza, self._chk_calidad, self._chk_solo,
                  self._combo_modelo, self._sp_epochs, self._sp_batch,
                  self._sp_workers, self._combo_device):
            w.setEnabled(not si)
        if si:
            for w in self._widgets_param.values():
                w.setEnabled(False)
        else:
            self._aplicar_parametros_modelo()

    # Acciones
    def _entrenar(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        try:
            cfg = self._leer_config()
        except ValueError as e:
            QMessageBox.warning(self, "Configuración inválida", str(e))
            return

        self._cfg_actual = cfg
        self._ocupado(True)
        self._barra.setValue(0)
        self._lbl_estado.setText("Iniciando…")
        self._consola.log("─" * 50)
        self._consola.log(
            f"Modelo: {self._combo_modelo.currentText()} · "
            f"fuentes: {', '.join(cfg.fuentes)}"
            + (" · solo dataset" if cfg.solo_dataset else ""))

        self._worker = _Worker(self._ctrl, cfg, self)
        self._worker.log.connect(self._consola.log)
        self._worker.progreso.connect(self._al_progreso)
        self._worker.terminado.connect(self._al_terminar)
        self._worker.cancelado.connect(self._al_cancelar)
        self._worker.error.connect(self._al_error)
        self._worker.finished.connect(lambda: self._ocupado(False))
        self._worker.start()

    def _cancelar(self) -> None:
        self._ctrl.cancelar()
        self._btn_cancelar.setEnabled(False)
        self._consola.log(
            "Cancelando… (se detiene al terminar el paso actual)", "warn")

    def _recargar(self) -> None:
        clave = self._combo_modelo.currentData()
        if self._ctrl.recargar_modelo(clave):
            self._consola.log("Captura recargó el modelo.", "ok")
        else:
            self._consola.log(
                "No se encontró un modelo entrenado para recargar.", "warn")

    # Señales del hilo
    def _al_progreso(self, fraccion: float, texto: str) -> None:
        self._barra.setValue(int(fraccion * 1000))
        self._lbl_estado.setText(texto)

    def _al_terminar(self, resultado: ResultadoEntrenamiento) -> None:
        self._pintar(resultado)
        self._barra.setValue(1000)
        if not resultado.instalado:
            self._lbl_estado.setText("Dataset listo.")
            return

        self._lbl_estado.setText("Entrenamiento completado.")
        self._consola.log(f"Modelo instalado en {resultado.ruta_modelo}", "ok")
        if self._ctrl.aplicar_resultado(resultado):
            self._consola.log("La pestaña Captura ya usa el modelo nuevo.", "ok")
        else:
            self._consola.log(
                "El modelo se guardó pero Captura no pudo cargarlo; "
                "revisa la consola de la terminal.", "warn")

    def _al_cancelar(self) -> None:
        self._lbl_estado.setText("Cancelado.")
        self._barra.setValue(0)
        self._consola.log(
            "Entrenamiento cancelado. No se instaló ningún modelo.", "warn")

    def _al_error(self, mensaje: str) -> None:
        self._lbl_estado.setText("Error.")
        self._consola.log(mensaje, "error")
        QMessageBox.critical(self, "Error de entrenamiento", mensaje)

    def _pintar(self, r: ResultadoEntrenamiento) -> None:
        por_split = r.dataset["split"].value_counts()
        self._kpi_total.actualizar(len(r.dataset))
        self._kpi_train.actualizar(int(por_split.get("train", 0)))
        self._kpi_val.actualizar(int(por_split.get("val", 0)))
        self._kpi_test.actualizar(int(por_split.get("test", 0)))
        exactitud = r.metricas.get("exactitud_test")
        self._kpi_exactitud.actualizar(
            f"{exactitud * 100:.1f}%" if exactitud is not None else "—")
        self._tabla.cargar(r.conteo.reset_index())

    def closeEvent(self, event) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._ctrl.cancelar()
            self._worker.wait(15000)
        super().closeEvent(event)