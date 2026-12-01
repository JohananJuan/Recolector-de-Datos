from __future__ import annotations

import threading
from typing import Callable, Optional

from entrenamiento.servicio_entrenamiento import (
    ServicioEntrenamiento, crear_servicio,
)
from entrenamiento.tipos import (
    ConfigEntrenamiento, Reporte, ResultadoEntrenamiento,
)


class ControladorEntrenamiento:
    def __init__(
        self,
        servicio: Optional[ServicioEntrenamiento] = None,
        al_instalar_modelo: Optional[Callable[[str], bool]] = None,
    ):
        self._servicio = servicio or crear_servicio()
        self._al_instalar = al_instalar_modelo
        self._cancelar = threading.Event()

    def fuentes(self) -> dict[str, str]:
        return {k: f.etiqueta for k, f in self._servicio.fuentes.items()}

    def modelos(self) -> dict[str, str]:
        return {k: e.etiqueta for k, e in self._servicio.entrenadores.items()}

    def parametros_de(self, clave: str) -> frozenset[str]:
        return self._servicio.entrenadores[clave].parametros

    def config_por_defecto(self) -> ConfigEntrenamiento:
        return ConfigEntrenamiento()

    # -- ejecución -----------------------------------------------------
    def ejecutar(
        self,
        cfg: ConfigEntrenamiento,
        al_log: Callable[..., None],
        al_progreso: Callable[[float, str], None],
    ) -> ResultadoEntrenamiento:
        self._cancelar.clear()
        reporte = Reporte(
            log=al_log, progreso=al_progreso, cancelado=self._cancelar.is_set)
        return self._servicio.ejecutar(cfg, reporte)

    def cancelar(self) -> None:
        self._cancelar.set()

    # -- integración con la captura ------------------------------------
    def aplicar_resultado(self, resultado: ResultadoEntrenamiento) -> bool:
        if not resultado.instalado:
            return False
        return self.recargar_modelo(resultado.modelo)

    def recargar_modelo(self, clave: str) -> bool:
        return bool(self._al_instalar(clave)) if self._al_instalar else False