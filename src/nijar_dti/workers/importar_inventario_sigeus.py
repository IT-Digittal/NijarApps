"""Importa el inventario completo de contenedores de siGEUS (PDF o Excel).

En siGEUS, cualquiera de los dos:

- R.S.U. → Elementos → Consultas → Informes → Inventario de contenedores →
  «Agrupados por área» (filtro «Activos») → descargar el PDF.
- R.S.U. → Elementos → Contenedores → exportar la rejilla a Excel (.xlsx) sin
  filtros. Recomendado: añade tipo, ruta, días de recogida, número, última
  recogida, último lavado y sensor volumétrico.

Uso (en producción, dentro del contenedor de la API):

    python -m nijar_dti.workers.importar_inventario_sigeus Inventario.pdf --dry-run
    python -m nijar_dti.workers.importar_inventario_sigeus Inventario.pdf
    python -m nijar_dti.workers.importar_inventario_sigeus grid_export.xlsx

Idempotente: volver a importar un informe más reciente da de alta los nuevos,
actualiza el resto y marca los que ya no figuran. Las coordenadas de cada
contenedor llegan con sus recogidas (sincronización diaria de siGEUS).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from nijar_dti.connectors.sigeus_inventario import InventarioSigeusError, leer_inventario
from nijar_dti.core.database import AsyncSessionLocal
from nijar_dti.core.logging import configure_logging
from nijar_dti.services.residuos_sigeus_service import importar_inventario


async def ejecutar(a: argparse.Namespace) -> int:
    try:
        inventario = leer_inventario(Path(a.fichero).read_bytes())
    except (OSError, InventarioSigeusError) as exc:
        print(f"No se puede importar: {exc}", file=sys.stderr)
        return 1
    if a.dry_run:
        print(json.dumps(inventario.resumen(), ensure_ascii=False, indent=2))
        print("Dry-run: no se ha guardado nada.")
        return 0
    async with AsyncSessionLocal() as db:
        resultado = await importar_inventario(db, inventario)
        await db.commit()
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
    print("Guardado.")
    return 0


def main() -> None:
    configure_logging()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("fichero", help="PDF del informe o exportación .xlsx del inventario")
    p.add_argument("--dry-run", action="store_true", help="lee y valida sin guardar")
    sys.exit(asyncio.run(ejecutar(p.parse_args())))


if __name__ == "__main__":
    main()
