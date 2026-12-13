from pathlib import Path
from typing import Callable

from core.rutas import BASE_DIR, CLASES_VALIDAS
from .interfaz import Clasificador
from .nulo import ClasificadorNulo


MODELO_DIR = BASE_DIR / "models"
ETIQUETAS = CLASES_VALIDAS

TAMANO_ENTRADA = 320

RUTAS_MODELO: dict[str, Path] = {
    "yolo": MODELO_DIR / "clasificador.pt",
    "mobilenet": MODELO_DIR / "mobilenet_v3.pth",
}


def _crear_yolo(ruta: Path) -> Clasificador:
    from .yolo import ClasificadorYOLO
    return ClasificadorYOLO(ruta, ETIQUETAS, tamano_entrada=TAMANO_ENTRADA)


def _crear_mobilenet(ruta: Path) -> Clasificador:
    from .mobilenet import ClasificadorMobileNet
    return ClasificadorMobileNet(ruta, ETIQUETAS)


_FABRICAS: dict[str, Callable[[Path], Clasificador]] = {
    "yolo": _crear_yolo,
    "mobilenet": _crear_mobilenet,
}


def crear_clasificador(preferido: str = "yolo") -> Clasificador:
    ruta = RUTAS_MODELO.get(preferido)
    fabrica = _FABRICAS.get(preferido)
    if ruta is not None and fabrica is not None and ruta.exists():
        try:
            return fabrica(ruta)
        except Exception as e:
            print(f"[clasificador] {preferido} no disponible: {e}")

    return ClasificadorNulo()