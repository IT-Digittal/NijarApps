"""Sincronización manual de las recogidas de residuos desde siGEUS (la diaria corre en la API).

Uso (en producción, dentro del contenedor de la API):

    python -m nijar_dti.workers.sincronizar_sigeus                          # ayer
    python -m nijar_dti.workers.sincronizar_sigeus --dia 2026-11-30         # un día concreto
    python -m nijar_dti.workers.sincronizar_sigeus --desde 2026-11-01       # rellenar hasta ayer
    python -m nijar_dti.workers.sincronizar_sigeus --desde 2026-11-01 --dry-run   # sin guardar
    python -m nijar_dti.workers.sincronizar_sigeus --inventario       # contenedores y posición

Guarda el resumen de cada día en ``residuos_recogidas_diarias`` (con los kg
descargados en planta, Plantas → Entradas), cada descarga en
``residuos_entradas_planta``, actualiza los
contenedores reales (retirando los de demostración la primera vez) y escribe
los registros de la vertical. Nunca guarda nombres del personal.

``--inventario`` importa en su lugar el inventario de contenedores activos con
su posición (rejilla R.S.U. → Elementos → Contenedores); la sincronización
diaria también lo hace tras las recogidas.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import date, datetime, timedelta

from nijar_dti.connectors.sigeus import ZONA_HORARIA, SigeusError
from nijar_dti.core.database import AsyncSessionLocal
from nijar_dti.core.logging import configure_logging
from nijar_dti.services import sigeus_service
from nijar_dti.services.residuos_sigeus_service import (
    guardar_dia,
    guardar_entradas,
    sincronizar_inventario,
)

MAX_DIAS = 400


def dias_a_sincronizar(dia: date | None, desde: date | None, hoy: date) -> list[date]:
    """Días pedidos: uno concreto, un rango hasta ayer o, por defecto, ayer."""
    ayer = hoy - timedelta(days=1)
    if desde:
        if desde > ayer:
            return []
        n = min((ayer - desde).days + 1, MAX_DIAS)
        return [desde + timedelta(days=i) for i in range(n)]
    return [dia or ayer]


async def ejecutar(a: argparse.Namespace) -> int:
    if not sigeus_service.sigeus_configurado():
        print("siGEUS no está configurado (SIGEUS_USUARIO / SIGEUS_PASSWORD).", file=sys.stderr)
        return 1
    if a.inventario:
        return await _inventario(a.dry_run)
    hoy = datetime.now(ZONA_HORARIA).date()
    dias = dias_a_sincronizar(a.dia, a.desde, hoy)
    if not dias:
        print("Nada que sincronizar.")
        return 0
    resultados = []
    fallos = 0
    async with AsyncSessionLocal() as db:
        for dia in dias:
            try:
                eventos = await sigeus_service.eventos_dia(dia)
            except SigeusError as exc:
                fallos += 1
                resultados.append({"dia": dia.isoformat(), "error": str(exc)})
                continue
            resultado = await guardar_dia(db, dia, eventos)
            try:
                entradas = await sigeus_service.entradas_dia(dia)
            except SigeusError as exc:
                fallos += 1
                resultado["entradas_error"] = str(exc)
            else:
                resultado.update(await guardar_entradas(db, dia, entradas))
            resultados.append(resultado)
            if not a.dry_run:
                await db.commit()
        if a.dry_run:
            await db.rollback()
    print(json.dumps(resultados, ensure_ascii=False, indent=2))
    print("Dry-run: no se ha guardado nada." if a.dry_run else "Guardado.")
    return 1 if fallos else 0


async def _inventario(dry_run: bool) -> int:
    try:
        if dry_run:
            inv = await sigeus_service.inventario_contenedores()
            print(json.dumps(inv.resumen(), ensure_ascii=False, indent=2))
            print("Dry-run: no se ha guardado nada.")
            return 0
        async with AsyncSessionLocal() as db:
            resultado = await sincronizar_inventario(db)
            await db.commit()
    except (SigeusError, ValueError) as exc:
        print(f"No se puede leer el inventario: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
    if "inventario_error" in resultado:
        return 1
    print("Guardado.")
    return 0


def main() -> None:
    configure_logging()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    grupo = p.add_mutually_exclusive_group()
    grupo.add_argument("--dia", type=date.fromisoformat, help="día concreto (AAAA-MM-DD)")
    grupo.add_argument("--desde", type=date.fromisoformat, help="primer día del rango (hasta ayer)")
    grupo.add_argument(
        "--inventario", action="store_true", help="importa los contenedores con su posición"
    )
    p.add_argument("--dry-run", action="store_true", help="lee y calcula sin guardar")
    sys.exit(asyncio.run(ejecutar(p.parse_args())))


if __name__ == "__main__":
    main()
