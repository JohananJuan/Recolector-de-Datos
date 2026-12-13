from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from core.rutas import DATA_DIR

ENTRENAMIENTO_DIR = DATA_DIR / "entrenamiento"
DATASET_DIR = ENTRENAMIENTO_DIR / "dataset_cls"
RUNS_DIR = ENTRENAMIENTO_DIR / "runs"
INDICE_DATASET_CSV = ENTRENAMIENTO_DIR / "dataset_final.csv"
REPORTE_JSON = ENTRENAMIENTO_DIR / "reporte_entrenamiento.json"

SPLITS = ("train", "val", "test")


class ErrorEntrenamiento(Exception):
    pass


class DatasetInvalido(ErrorEntrenamiento):
    pass


class EntrenamientoCancelado(ErrorEntrenamiento):
    pass


@dataclass(frozen=True)
class ConfigEntrenamiento:
    fuentes: tuple[str, ...] = ("publico", "capturas")
    modelo: str = "yolo"
    base_yolo: str = "yolov8s-cls.pt"
    epochs: int = 50
    batch: int = 32
    lr: float = 3e-4
    workers: int = 0 if os.name == "nt" else 2
    device: str = "auto"
    semilla: int = 42
    ratios: tuple[float, float, float] = (0.7, 0.15, 0.15)
    limpieza: bool = False
    calidad: bool = False
    solo_dataset: bool = False

    def __post_init__(self) -> None:
        if not self.fuentes:
            raise ValueError("Elige al menos una fuente de datos.")
        if self.epochs < 1:
            raise ValueError("Las épocas deben ser >= 1.")
        if self.batch < 1:
            raise ValueError("El batch debe ser >= 1.")
        if self.lr <= 0:
            raise ValueError("El learning rate debe ser > 0.")
        if self.workers < 0:
            raise ValueError("Los workers deben ser >= 0.")
        if len(self.ratios) != 3 or min(self.ratios) <= 0 \
                or abs(sum(self.ratios) - 1.0) > 1e-6:
            raise ValueError("Los ratios train/val/test deben ser > 0 y sumar 1.")

    def a_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ResultadoEntrenamiento:
    modelo: str
    dataset: pd.DataFrame
    conteo: pd.DataFrame
    metricas: dict[str, Any] = field(default_factory=dict)
    ruta_modelo: Path | None = None

    @property
    def instalado(self) -> bool:
        return self.ruta_modelo is not None


@dataclass
class Reporte:
    log: Callable[..., None] = lambda mensaje, nivel="": None
    progreso: Callable[[float, str], None] = lambda fraccion, texto: None
    cancelado: Callable[[], bool] = lambda: False

    def comprobar_cancelacion(self) -> None:
        if self.cancelado():
            raise EntrenamientoCancelado("Entrenamiento cancelado por el usuario.")

    def subrango(self, inicio: float, fin: float) -> "Reporte":
        def progreso(fraccion: float, texto: str) -> None:
            f = max(0.0, min(1.0, fraccion))
            self.progreso(inicio + (fin - inicio) * f, texto)

        return Reporte(self.log, progreso, self.cancelado)