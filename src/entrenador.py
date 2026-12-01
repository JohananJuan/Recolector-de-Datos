import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from entrenamiento.servicio_entrenamiento import crear_servicio
from entrenamiento.tipos import (
    ConfigEntrenamiento, ErrorEntrenamiento, Reporte,
)


def parsear(servicio, d: ConfigEntrenamiento) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Entrena el clasificador de residuos")
    p.add_argument("--fuentes", nargs="+", default=list(d.fuentes),
                   choices=sorted(servicio.fuentes))
    p.add_argument("--modelo", default=d.modelo,
                   choices=sorted(servicio.entrenadores))
    p.add_argument("--base", dest="base_yolo", default=d.base_yolo,
                   help="Pesos base de YOLO (se descargan la primera vez)")
    p.add_argument("--epochs", type=int, default=d.epochs)
    p.add_argument("--batch", type=int, default=d.batch)
    p.add_argument("--lr", type=float, default=d.lr, help="solo mobilenet")
    p.add_argument("--workers", type=int, default=d.workers)
    p.add_argument("--device", default=d.device, help="auto | cpu | 0")
    p.add_argument("--semilla", type=int, default=d.semilla)
    p.add_argument("--sin-limpieza", action="store_true",
                   help="No aplicar la limpieza de ruido")
    p.add_argument("--calidad", action="store_true",
                   help="Aplicar además el filtro de calidad de imagen")
    p.add_argument("--solo-dataset", action="store_true")
    return p.parse_args()


def main() -> None:
    servicio = crear_servicio()
    args = parsear(servicio, ConfigEntrenamiento())
    try:
        cfg = ConfigEntrenamiento(
            fuentes=tuple(args.fuentes), modelo=args.modelo,
            base_yolo=args.base_yolo, epochs=args.epochs, batch=args.batch,
            lr=args.lr, workers=args.workers, device=args.device,
            semilla=args.semilla, limpieza=not args.sin_limpieza,
            calidad=args.calidad, solo_dataset=args.solo_dataset,
        )
        reporte = Reporte(log=lambda mensaje, nivel="": print(mensaje, flush=True))
        resultado = servicio.ejecutar(cfg, reporte)
    except (ValueError, ErrorEntrenamiento) as e:
        raise SystemExit(f"[ERROR] {e}")

    if resultado.instalado:
        print(f"\nModelo instalado en {resultado.ruta_modelo}")


if __name__ == "__main__":
    main()