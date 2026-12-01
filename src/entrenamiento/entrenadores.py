from __future__ import annotations

import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from entrenamiento.tipos import (
    RUNS_DIR, SPLITS, ConfigEntrenamiento, ErrorEntrenamiento, Reporte,
)
from servicios.clasificacion.factory import (
    ETIQUETAS, RUTAS_MODELO, TAMANO_ENTRADA,
)


@dataclass
class ResultadoModelo:
    pesos: Path
    metricas: dict[str, Any] = field(default_factory=dict)


class EntrenadorModelo(ABC):
    clave: str = ""
    etiqueta: str = ""
    parametros: frozenset[str] = frozenset()

    @abstractmethod
    def entrenar(
        self, dataset_dir: Path, cfg: ConfigEntrenamiento, reporte: Reporte
    ) -> ResultadoModelo: ...


_REGISTRO: dict[str, type[EntrenadorModelo]] = {}


def registrar(cls: type[EntrenadorModelo]) -> type[EntrenadorModelo]:
    _REGISTRO[cls.clave] = cls
    return cls


def entrenadores_disponibles() -> dict[str, type[EntrenadorModelo]]:
    return dict(_REGISTRO)


def resolver_dispositivo(preferido: str) -> str:
    if preferido != "auto":
        return preferido
    try:
        import torch
        return "0" if torch.cuda.is_available() else "cpu"
    except ImportError:
        return "cpu"


@registrar
class EntrenadorYOLO(EntrenadorModelo):
    clave = "yolo"
    etiqueta = "YOLOv8-cls"
    parametros = frozenset({"base_yolo"})

    def entrenar(self, dataset_dir, cfg, reporte):
        from ultralytics import YOLO

        dispositivo = resolver_dispositivo(cfg.device)
        modelo = YOLO(cfg.base_yolo)

        def al_terminar_epoca(trainer) -> None:
            metricas = getattr(trainer, "metrics", None) or {}
            acc = next((v for k, v in metricas.items()
                        if "accuracy_top1" in k), None)
            texto = f"Época {trainer.epoch + 1}/{cfg.epochs}"
            if acc is not None:
                texto += f" · val top1 {float(acc):.3f}"
            reporte.log(texto)
            reporte.progreso((trainer.epoch + 1) / cfg.epochs, texto)
            if reporte.cancelado():
                trainer.stop = True

        modelo.add_callback("on_fit_epoch_end", al_terminar_epoca)
        modelo.train(
            data=str(dataset_dir), epochs=cfg.epochs, imgsz=TAMANO_ENTRADA,
            batch=cfg.batch, device=dispositivo, workers=cfg.workers,
            seed=cfg.semilla, plots=False, verbose=False,
            project=str(RUNS_DIR), name="clasificador", exist_ok=True,
            patience=15, auto_augment="randaugment", erasing=0.4,
            hsv_h=0.02, hsv_s=0.6, hsv_v=0.4, scale=0.5,
            fliplr=0.5, flipud=0.5,
        )
        reporte.comprobar_cancelacion()

        mejor = Path(modelo.trainer.save_dir) / "weights" / "best.pt"
        final = YOLO(str(mejor))
        self._verificar_clases(final)

        metricas: dict[str, Any] = {}
        try:
            m = final.val(
                data=str(dataset_dir), split="test", imgsz=TAMANO_ENTRADA,
                device=dispositivo, verbose=False, plots=False,
            )
            metricas["exactitud_test"] = float(m.top1)
            reporte.log(f"Exactitud en TEST (top1): {m.top1:.4f}", "ok")
        except Exception as e:
            reporte.log(f"No se pudo evaluar en test: {e}", "warn")
        return ResultadoModelo(pesos=mejor, metricas=metricas)

    @staticmethod
    def _verificar_clases(modelo) -> None:
        nombres = [modelo.names[i] for i in sorted(modelo.names)]
        if nombres != list(ETIQUETAS):
            raise ErrorEntrenamiento(
                f"El modelo aprendió las clases {nombres} pero la app espera "
                f"{list(ETIQUETAS)}."
            )


class _PreparadorDatosMobileNet:
    @staticmethod
    def cargadores(dataset_dir: Path, cfg: ConfigEntrenamiento):
        from torch.utils.data import DataLoader
        from torchvision import datasets, transforms

        norm = transforms.Normalize([0.485, 0.456, 0.406],
                                    [0.229, 0.224, 0.225])
        tf_train = transforms.Compose([
            transforms.RandomResizedCrop(TAMANO_ENTRADA, scale=(0.6, 1.0)),
            transforms.RandomHorizontalFlip(),
            transforms.RandomVerticalFlip(),
            transforms.RandomRotation(20),
            transforms.ColorJitter(0.3, 0.3, 0.3, 0.05),
            transforms.ToTensor(), norm,
        ])
        tf_eval = transforms.Compose([
            transforms.Resize((TAMANO_ENTRADA, TAMANO_ENTRADA)),
            transforms.ToTensor(), norm,
        ])
        conjuntos = {
            s: datasets.ImageFolder(
                str(dataset_dir / s), tf_train if s == "train" else tf_eval)
            for s in SPLITS
        }
        if conjuntos["train"].classes != list(ETIQUETAS):
            raise ErrorEntrenamiento(
                f"Clases {conjuntos['train'].classes} != {list(ETIQUETAS)}")

        quitar_ultimo = len(conjuntos["train"]) > cfg.batch
        return {
            s: DataLoader(
                conjuntos[s], batch_size=cfg.batch, shuffle=(s == "train"),
                num_workers=cfg.workers,
                drop_last=(s == "train" and quitar_ultimo),
            )
            for s in SPLITS
        }

    @staticmethod
    def crear_modelo(dev):
        import torch.nn as nn
        from torchvision import models

        modelo = models.mobilenet_v3_small(
            weights=models.MobileNet_V3_Small_Weights.DEFAULT)
        modelo.classifier[-1] = nn.Linear(
            modelo.classifier[-1].in_features, len(ETIQUETAS))
        return modelo.to(dev)

    @staticmethod
    def criterio(targets, dev):
        import numpy as np
        import torch
        import torch.nn as nn

        cuentas = np.bincount(targets, minlength=len(ETIQUETAS))
        pesos = torch.tensor(cuentas.sum() / (len(cuentas) * cuentas),
                             dtype=torch.float32).to(dev)
        return nn.CrossEntropyLoss(weight=pesos, label_smoothing=0.05)


class _EvaluadorMobileNet:
    @staticmethod
    def evaluar(modelo, cargador, dev, reporte):
        import numpy as np
        import torch

        modelo.eval()
        aciertos, n = 0, 0
        confusion = np.zeros((len(ETIQUETAS), len(ETIQUETAS)), dtype=int)
        with torch.no_grad():
            for x, y in cargador:
                reporte.comprobar_cancelacion()
                pred = modelo(x.to(dev)).argmax(1).cpu()
                aciertos += int((pred == y).sum())
                n += len(y)
                for real, p in zip(y.tolist(), pred.tolist()):
                    confusion[real, p] += 1
        return aciertos / max(n, 1), confusion

    @staticmethod
    def formatear_confusion(confusion) -> str:
        ancho = max(len(e) for e in ETIQUETAS)
        cabecera = " " * (ancho + 2) + " ".join(
            f"{e:>{ancho}}" for e in ETIQUETAS)
        filas = [
            f"{e:>{ancho}}  " + " ".join(f"{v:>{ancho}}" for v in fila)
            for e, fila in zip(ETIQUETAS, confusion)
        ]
        return "\n".join(
            ["Matriz de confusión (filas=real, columnas=predicho):",
             cabecera, *filas])


@registrar
class EntrenadorMobileNet(EntrenadorModelo):
    clave = "mobilenet"
    etiqueta = "MobileNetV3-small"
    parametros = frozenset({"lr"})
    PACIENCIA = 10

    def entrenar(self, dataset_dir, cfg, reporte):
        import torch

        torch.manual_seed(cfg.semilla)
        dev = self._dispositivo(cfg.device)
        cargadores = _PreparadorDatosMobileNet.cargadores(dataset_dir, cfg)
        modelo = _PreparadorDatosMobileNet.crear_modelo(dev)
        criterio = _PreparadorDatosMobileNet.criterio(
            cargadores["train"].dataset.targets, dev)
        optimizador = torch.optim.AdamW(
            modelo.parameters(), lr=cfg.lr, weight_decay=1e-4)
        planificador = torch.optim.lr_scheduler.CosineAnnealingLR(
            optimizador, T_max=cfg.epochs)

        mejor_acc, mejor_estado, sin_mejora = -1.0, None, 0
        for epoca in range(1, cfg.epochs + 1):
            perdida = self._epoca(
                modelo, cargadores["train"], criterio, optimizador, dev, reporte)
            planificador.step()
            acc, _ = _EvaluadorMobileNet.evaluar(
                modelo, cargadores["val"], dev, reporte)

            texto = (f"Época {epoca}/{cfg.epochs} · loss {perdida:.4f} "
                     f"· val acc {acc:.4f}")
            reporte.log(texto)
            reporte.progreso(epoca / cfg.epochs, texto)

            if acc > mejor_acc:
                mejor_acc, sin_mejora = acc, 0
                mejor_estado = {k: v.detach().cpu().clone()
                                for k, v in modelo.state_dict().items()}
            else:
                sin_mejora += 1
                if sin_mejora >= self.PACIENCIA:
                    reporte.log("Early stopping: la validación ya no mejora.")
                    break

        modelo.load_state_dict(mejor_estado)
        acc_test, confusion = _EvaluadorMobileNet.evaluar(
            modelo, cargadores["test"], dev, reporte)
        reporte.log(f"Exactitud en TEST: {acc_test:.4f}", "ok")
        reporte.log(_EvaluadorMobileNet.formatear_confusion(confusion))

        RUNS_DIR.mkdir(parents=True, exist_ok=True)
        pesos = RUNS_DIR / "mobilenet_best.pth"
        torch.save(mejor_estado, pesos)
        return ResultadoModelo(pesos=pesos, metricas={
            "exactitud_val": mejor_acc,
            "exactitud_test": acc_test,
            "confusion": confusion.tolist(),
            "etiquetas": list(ETIQUETAS),
        })

    @staticmethod
    def _dispositivo(preferido: str):
        import torch
        d = resolver_dispositivo(preferido)
        return torch.device("cpu" if d == "cpu" else f"cuda:{d}")

    @staticmethod
    def _epoca(modelo, cargador, criterio, optimizador, dev, reporte) -> float:
        modelo.train()
        total, n = 0.0, 0
        for x, y in cargador:
            reporte.comprobar_cancelacion()
            x, y = x.to(dev), y.to(dev)
            optimizador.zero_grad()
            perdida = criterio(modelo(x), y)
            perdida.backward()
            optimizador.step()
            total += perdida.item() * len(y)
            n += len(y)
        return total / max(n, 1)


class InstaladorModelo:
    def __init__(self, destinos: Mapping[str, Path] | None = None):
        self._destinos = dict(destinos if destinos is not None else RUTAS_MODELO)

    def instalar(self, clave: str, pesos: Path) -> Path:
        destino = self._destinos[clave]
        destino.parent.mkdir(parents=True, exist_ok=True)
        if destino.exists():
            marca = datetime.now().strftime("%Y%m%d_%H%M%S")
            respaldo = destino.with_name(
                f"{destino.stem}_{marca}{destino.suffix}")
            shutil.copy2(destino, respaldo)
        shutil.copy2(pesos, destino)
        return destino