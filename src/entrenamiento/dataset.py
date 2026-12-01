from __future__ import annotations

import os
import random
import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

import pandas as pd

from analisis.estandar import EstandarDataset, ReglaNoNulo, ReglaRango
from core.hashing import sha256_archivo
from core.presets import preset_capturas, preset_publico
from core.rutas import CLASES_VALIDAS
from entrenamiento.tipos import (
    DATASET_DIR, INDICE_DATASET_CSV, SPLITS, ConfigEntrenamiento,
    DatasetInvalido, Reporte,
)
from limpieza.etapas.limpieza_datos import EtapaLimpieza
from metadata.repositorio import RepositorioMetadata, nuevo_repositorio
from servicios.extraccion_caracteristicas import ServicioExtraccionCaracteristicas


@dataclass(frozen=True)
class FuenteDataset:
    clave: str
    etiqueta: str
    raiz: Path
    metadata: Path


def fuentes_disponibles() -> dict[str, FuenteDataset]:
    publico, capturas = preset_publico(), preset_capturas()
    return {
        "publico": FuenteDataset(
            "publico", publico.etiqueta, publico.directorio, publico.metadata),
        "capturas": FuenteDataset(
            "capturas", capturas.etiqueta, capturas.directorio, capturas.metadata),
    }


class CargadorFuente:

    def __init__(
        self,
        extractor: ServicioExtraccionCaracteristicas | None = None,
        repo: RepositorioMetadata | None = None,
    ):
        self._extractor = extractor or ServicioExtraccionCaracteristicas()
        self._repo = repo or nuevo_repositorio()

    def cargar(self, fuente: FuenteDataset, reporte: Reporte) -> pd.DataFrame:
        reporte.log(f"[{fuente.etiqueta}] {fuente.raiz}")
        if not fuente.raiz.exists():
            reporte.log("  la carpeta no existe, se omite", "warn")
            return pd.DataFrame()

        reporte.log("  leyendo imágenes y extrayendo características "
                    "(puede tardar)…")
        df = self._extractor.extraer_con_metadata(fuente.raiz)
        if df.empty:
            reporte.log("  sin imágenes, se omite", "warn")
            return df

        leidas = len(df)
        df = self._descartar_invalidas(df, fuente)
        df = df[df["clase"].isin(CLASES_VALIDAS)].copy()
        reporte.log(f"  {leidas} leídas → {len(df)} válidas "
                    f"en las clases {CLASES_VALIDAS}")

        df["ruta_abs"] = [str((fuente.raiz / r).resolve()) for r in df["ruta"]]
        df["fuente_entrenamiento"] = fuente.clave
        return df.reset_index(drop=True)

    def _descartar_invalidas(
        self, df: pd.DataFrame, fuente: FuenteDataset
    ) -> pd.DataFrame:
        if not fuente.metadata.exists():
            return df
        invalidas = {
            r.archivo for r in self._repo.leer(fuente.metadata)
            if not r.es_valido()
        }
        return df[~df["archivo"].isin(invalidas)]


class FiltroDataset(ABC):
    nombre: str = "filtro"

    @abstractmethod
    def aplicar(
        self, df: pd.DataFrame, fuente: FuenteDataset, reporte: Reporte
    ) -> pd.DataFrame: ...


def estandar_calidad_entrenamiento() -> EstandarDataset:
    return EstandarDataset("Calidad para entrenamiento", [
        ReglaNoNulo("ancho"),
        ReglaNoNulo("alto"),
        ReglaRango("ancho", 224, 4096),
        ReglaRango("alto", 224, 4096),
        ReglaRango("brillo_medio", 20, 235),
        ReglaRango("varianza_laplaciano", 50, 5000),
        ReglaRango("ruido_estimado", 0, 25),
    ])


class FiltroCalidad(FiltroDataset):
    nombre = "calidad de imagen"

    def __init__(self, estandar: EstandarDataset | None = None):
        self._estandar = estandar or estandar_calidad_entrenamiento()

    def aplicar(self, df, fuente, reporte):
        resultado = self._estandar.evaluar(df)
        return resultado.aprobadas.reset_index(drop=True)


class FiltroRuido(FiltroDataset):
    nombre = "limpieza de ruido"

    def __init__(self, fabrica_etapa: Callable[[], EtapaLimpieza] = EtapaLimpieza):
        self._fabrica_etapa = fabrica_etapa

    def aplicar(self, df, fuente, reporte):
        partes = []
        for clase, sub in df.groupby("clase"):
            try:
                partes.append(self._fabrica_etapa().aplicar(sub.copy()).df)
            except Exception as e:
                reporte.log(f"  limpieza falló en '{clase}': {e}; "
                            "se conserva sin limpiar", "warn")
                partes.append(sub)
        return pd.concat(partes, ignore_index=True) if partes else df


def filtros_desde_config(cfg: ConfigEntrenamiento) -> list[FiltroDataset]:
    filtros: list[FiltroDataset] = []
    if cfg.calidad:
        filtros.append(FiltroCalidad())
    if cfg.limpieza:
        filtros.append(FiltroRuido())
    return filtros


# Deduplicado y construcción
class Deduplicador:
    def __init__(self, funcion_hash: Callable[[Path], str] = sha256_archivo):
        self._hash = funcion_hash

    def aplicar(self, df: pd.DataFrame, reporte: Reporte) -> pd.DataFrame:
        reporte.log("Calculando SHA-256 para eliminar duplicados exactos…")
        df = df.copy()
        df["sha"] = [self._hash(Path(r)) for r in df["ruta_abs"]]

        # Misma imagen con dos clases distintas: ambigua, se descarta entera.
        ambiguas = df.groupby("sha")["clase"].transform("nunique") > 1
        if ambiguas.any():
            reporte.log(f"  {int(ambiguas.sum())} imágenes con la misma huella "
                        "pero distinta clase: descartadas", "warn")
            df = df[~ambiguas]

        antes = len(df)
        df = df.drop_duplicates("sha").reset_index(drop=True)
        reporte.log(f"  duplicados eliminados: {antes - len(df)}")
        return df


class ConstructorDataset:
    def __init__(self, cargador: CargadorFuente, deduplicador: Deduplicador):
        self._cargador = cargador
        self._deduplicador = deduplicador

    def construir(
        self,
        fuentes: Sequence[FuenteDataset],
        filtros: Sequence[FiltroDataset],
        reporte: Reporte,
    ) -> pd.DataFrame:
        partes: list[pd.DataFrame] = []
        for fuente in fuentes:
            reporte.comprobar_cancelacion()
            df = self._cargador.cargar(fuente, reporte)
            if df.empty:
                continue
            for filtro in filtros:
                antes = len(df)
                df = filtro.aplicar(df, fuente, reporte)
                reporte.log(f"  {filtro.nombre}: {antes} → {len(df)}")
            if not df.empty:
                partes.append(df)

        if not partes:
            raise DatasetInvalido(
                "No se encontraron imágenes válidas en las fuentes elegidas.")
        df = pd.concat(partes, ignore_index=True)
        return self._deduplicador.aplicar(df, reporte)


# División
class DivisorEstratificado:
    def __init__(
        self,
        ratios: tuple[float, float, float] = (0.7, 0.15, 0.15),
        semilla: int = 42,
        min_sesiones: int = 6,
    ):
        self._ratios = ratios
        self._semilla = semilla
        self._min_sesiones = min_sesiones

    @classmethod
    def desde_config(cls, cfg: ConfigEntrenamiento) -> "DivisorEstratificado":
        return cls(cfg.ratios, cfg.semilla)

    def dividir(self, df: pd.DataFrame) -> pd.DataFrame:
        rng = random.Random(self._semilla)
        salida = df.copy()
        salida["split"] = ""

        for _, sub in df.groupby("clase"):
            grupos = self._grupos(sub)
            claves = sorted(grupos)
            rng.shuffle(claves)

            objetivo = [r * len(sub) for r in self._ratios]
            actual = [0, 0, 0]
            for clave in claves:
                indices = grupos[clave]
                destino = max(range(3), key=lambda i: objetivo[i] - actual[i])
                salida.loc[indices, "split"] = SPLITS[destino]
                actual[destino] += len(indices)
        return salida

    def _grupos(self, sub: pd.DataFrame) -> dict[str, list]:
        if "sesion" in sub.columns:
            sesiones = sub["sesion"].fillna("").astype(str).str.strip()
        else:
            sesiones = pd.Series("", index=sub.index)
        usar_sesion = sesiones[sesiones != ""].nunique() >= self._min_sesiones

        grupos: dict[str, list] = {}
        for pos, (indice, sesion) in enumerate(sesiones.items()):
            if usar_sesion and sesion:
                clave = sesion
            else:
                clave = f"blk::{pos // 30}"   
            grupos.setdefault(clave, []).append(indice)
        return grupos


class VerificadorDivision:
    def __init__(self, minimo_por_celda: int = 20, desbalance_max: float = 2.0):
        self._minimo = minimo_por_celda
        self._desbalance = desbalance_max

    def verificar(self, df: pd.DataFrame, reporte: Reporte) -> pd.DataFrame:
        tabla = pd.crosstab(df["clase"], df["split"]).reindex(
            index=list(CLASES_VALIDAS), columns=list(SPLITS), fill_value=0
        )
        reporte.log("Imágenes por clase y split:\n" + tabla.to_string())

        vacias = [(c, s) for c in tabla.index for s in tabla.columns
                  if tabla.loc[c, s] == 0]
        if vacias:
            detalle = ", ".join(f"{c}/{s}" for c, s in vacias)
            raise DatasetInvalido(
                f"Hay clases sin imágenes en algún split ({detalle}). "
                "Faltan datos o la división no alcanza."
            )
        if (tabla < self._minimo).any().any():
            reporte.log(f"Algún split tiene menos de {self._minimo} imágenes "
                        "por clase: las métricas serán poco fiables.", "warn")
        razon = tabla["train"].max() / max(tabla["train"].min(), 1)
        if razon > self._desbalance:
            reporte.log(f"Desbalance en train ({razon:.1f}x entre clases).",
                        "warn")
        return tabla


class MaterializadorDataset:

    def __init__(
        self,
        destino: Path = DATASET_DIR,
        indice_csv: Path = INDICE_DATASET_CSV,
    ):
        self._destino = Path(destino)
        self._indice = Path(indice_csv)

    @property
    def destino(self) -> Path:
        return self._destino

    def materializar(self, df: pd.DataFrame, reporte: Reporte) -> Path:
        if self._destino.exists():
            shutil.rmtree(self._destino)
        for fila in df.itertuples():
            origen = Path(fila.ruta_abs)
            nombre = f"{fila.fuente_entrenamiento}_{origen.name}"
            self._enlazar(origen, self._destino / fila.split / fila.clase / nombre)

        columnas = [c for c in ("split", "clase", "fuente_entrenamiento",
                                "archivo", "ruta_abs", "sha") if c in df.columns]
        self._indice.parent.mkdir(parents=True, exist_ok=True)
        df[columnas].to_csv(self._indice, index=False)
        reporte.log(f"Dataset escrito en {self._destino}", "ok")
        return self._destino

    @staticmethod
    def _enlazar(origen: Path, destino: Path) -> None:
        destino.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(origen, destino)
        except OSError:
            shutil.copy2(origen, destino)