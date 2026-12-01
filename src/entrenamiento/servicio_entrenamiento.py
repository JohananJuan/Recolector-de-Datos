from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Callable, Mapping

from entrenamiento.dataset import (
    CargadorFuente, ConstructorDataset, Deduplicador, DivisorEstratificado,
    FiltroDataset, FuenteDataset, MaterializadorDataset, VerificadorDivision,
    filtros_desde_config, fuentes_disponibles,
)
from entrenamiento.entrenadores import (
    EntrenadorModelo, InstaladorModelo, entrenadores_disponibles,
)
from entrenamiento.tipos import (
    REPORTE_JSON, ConfigEntrenamiento, ErrorEntrenamiento, Reporte,
    ResultadoEntrenamiento,
)

FRACCION_DATASET = 0.15   
FRACCION_ENTRENO = 0.97   


class EscritorReporte:
    def __init__(self, destino: Path = REPORTE_JSON):
        self._destino = Path(destino)

    def escribir(
        self, cfg: ConfigEntrenamiento, resultado: ResultadoEntrenamiento
    ) -> Path:
        payload = {
            "fecha": datetime.now().isoformat(timespec="seconds"),
            "config": cfg.a_dict(),
            "conteo": resultado.conteo.to_dict(),
            "metricas": resultado.metricas,
            "modelo_instalado": (
                str(resultado.ruta_modelo) if resultado.ruta_modelo else None),
        }
        self._destino.parent.mkdir(parents=True, exist_ok=True)
        with open(self._destino, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False,
                      default=lambda o: o.item() if hasattr(o, "item") else str(o))
        return self._destino


class ServicioEntrenamiento:
    def __init__(
        self,
        constructor: ConstructorDataset,
        verificador: VerificadorDivision,
        materializador: MaterializadorDataset,
        instalador: InstaladorModelo,
        escritor: EscritorReporte,
        fuentes: Mapping[str, FuenteDataset] | None = None,
        entrenadores: Mapping[str, type[EntrenadorModelo]] | None = None,
        fabrica_filtros: Callable[
            [ConfigEntrenamiento], list[FiltroDataset]] = filtros_desde_config,
        fabrica_divisor: Callable[
            [ConfigEntrenamiento], DivisorEstratificado
        ] = DivisorEstratificado.desde_config,
    ):
        self._constructor = constructor
        self._verificador = verificador
        self._materializador = materializador
        self._instalador = instalador
        self._escritor = escritor
        self._fuentes = dict(fuentes or fuentes_disponibles())
        self._entrenadores = dict(entrenadores or entrenadores_disponibles())
        self._fabrica_filtros = fabrica_filtros
        self._fabrica_divisor = fabrica_divisor

    @property
    def fuentes(self) -> dict[str, FuenteDataset]:
        return dict(self._fuentes)

    @property
    def entrenadores(self) -> dict[str, type[EntrenadorModelo]]:
        return dict(self._entrenadores)

    def ejecutar(
        self, cfg: ConfigEntrenamiento, reporte: Reporte | None = None
    ) -> ResultadoEntrenamiento:
        reporte = reporte or Reporte()
        self._validar(cfg)

        resultado = self._preparar_dataset(cfg, reporte)
        if cfg.solo_dataset:
            reporte.log("Dataset preparado; entrenamiento omitido "
                        "(solo dataset).", "ok")
            reporte.progreso(1.0, "Dataset listo")
            self._escritor.escribir(cfg, resultado)
            return resultado

        self._entrenar(cfg, resultado, reporte)
        self._escritor.escribir(cfg, resultado)
        reporte.progreso(1.0, "Listo")
        return resultado

    def _validar(self, cfg: ConfigEntrenamiento) -> None:
        desconocidas = [f for f in cfg.fuentes if f not in self._fuentes]
        if desconocidas:
            raise ErrorEntrenamiento(f"Fuente(s) desconocida(s): {desconocidas}")
        if cfg.modelo not in self._entrenadores:
            raise ErrorEntrenamiento(
                f"Modelo desconocido: {cfg.modelo}. "
                f"Disponibles: {sorted(self._entrenadores)}")

    def _preparar_dataset(
        self, cfg: ConfigEntrenamiento, reporte: Reporte
    ) -> ResultadoEntrenamiento:
        fase = reporte.subrango(0.0, FRACCION_DATASET)

        fase.progreso(0.0, "Leyendo y filtrando imágenes")
        df = self._constructor.construir(
            [self._fuentes[f] for f in cfg.fuentes],
            self._fabrica_filtros(cfg), reporte)

        reporte.comprobar_cancelacion()
        fase.progreso(0.7, "Dividiendo en train/val/test")
        df = self._fabrica_divisor(cfg).dividir(df)
        conteo = self._verificador.verificar(df, reporte)

        fase.progreso(0.85, "Escribiendo dataset")
        self._materializador.materializar(df, reporte)
        fase.progreso(1.0, "Dataset listo")
        return ResultadoEntrenamiento(
            modelo=cfg.modelo, dataset=df, conteo=conteo)

    def _entrenar(
        self,
        cfg: ConfigEntrenamiento,
        resultado: ResultadoEntrenamiento,
        reporte: Reporte,
    ) -> None:
        reporte.comprobar_cancelacion()
        entrenador = self._entrenadores[cfg.modelo]()
        reporte.log(f"Entrenando {entrenador.etiqueta}…")

        salida = entrenador.entrenar(
            self._materializador.destino, cfg,
            reporte.subrango(FRACCION_DATASET, FRACCION_ENTRENO))
        resultado.metricas = salida.metricas

        reporte.comprobar_cancelacion()
        reporte.progreso(FRACCION_ENTRENO, "Instalando modelo")
        resultado.ruta_modelo = self._instalador.instalar(
            cfg.modelo, salida.pesos)


def crear_servicio() -> ServicioEntrenamiento:
    return ServicioEntrenamiento(
        constructor=ConstructorDataset(CargadorFuente(), Deduplicador()),
        verificador=VerificadorDivision(),
        materializador=MaterializadorDataset(),
        instalador=InstaladorModelo(),
        escritor=EscritorReporte(),
    )