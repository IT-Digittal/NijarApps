"""Borra la actividad de demostración (visitas y chatbot del seed) que se mezcla con la real.

Uso (en producción, dentro del contenedor de la API):

    python -m nijar_dti.workers.purgar_demo_actividad                      # solo muestra qué hay
    python -m nijar_dti.workers.purgar_demo_actividad --aplicar            # borra
    python -m nijar_dti.workers.purgar_demo_actividad --categorias totem,chatbot --aplicar

Categorías: ``totem`` (visitas de tótem), ``chatbot`` (conversaciones) y ``web``
(visitas web, app, WiFi y BLE). Solo se borran las filas que llevan las marcas
del seed de demostración; el uso real no se toca. Sin ``--aplicar`` no cambia nada.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from nijar_dti.core.database import AsyncSessionLocal
from nijar_dti.core.logging import configure_logging
from nijar_dti.services import demo_actividad_service as svc


def _categorias(texto: str) -> tuple[str, ...]:
    cats = tuple(c.strip().lower() for c in texto.split(",") if c.strip())
    desconocidas = sorted(set(cats) - set(svc.CATEGORIAS))
    if not cats or desconocidas:
        raise argparse.ArgumentTypeError(
            f"categorías válidas: {', '.join(svc.CATEGORIAS)} (llegó: {texto})"
        )
    return cats


def _n(valor: int) -> str:
    """Número con separador de miles español (1.234)."""
    return f"{valor:,}".replace(",", ".")


async def ejecutar(categorias: tuple[str, ...], aplicar: bool) -> int:
    async with AsyncSessionLocal() as db:
        recuentos = await svc.contar(db)
        print(f"{'Categoría':<34}{'Demostración':>14}{'Reales':>10}")
        for r in recuentos:
            marca = "" if r.categoria in categorias else "  (no seleccionada)"
            print(f"{r.nombre:<34}{_n(r.demo):>14}{_n(r.real):>10}{marca}")
        a_borrar = sum(r.demo for r in recuentos if r.categoria in categorias)
        if not aplicar:
            print(f"\nVista previa: se borrarían {_n(a_borrar)} filas de demostración.")
            print("Para borrarlas, repite el comando con --aplicar.")
            return 0
        borradas = await svc.purgar(db, categorias)
        await db.commit()
        total = sum(borradas.values())
        print(f"\nBorradas {_n(total)} filas de demostración:")
        for cat, n in borradas.items():
            print(f"  {svc.NOMBRES[cat]}: {_n(n)}")
    return 0


def main() -> None:
    configure_logging()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument(
        "--categorias",
        type=_categorias,
        default=svc.CATEGORIAS,
        help="lista separada por comas: totem, chatbot, web (por defecto, todas)",
    )
    p.add_argument("--aplicar", action="store_true", help="borra de verdad (sin él, solo muestra)")
    a = p.parse_args()
    sys.exit(asyncio.run(ejecutar(a.categorias, a.aplicar)))


if __name__ == "__main__":
    main()
