"""Sincronización manual de la telegestión WeLight (SOL-X) con la vertical de Alumbrado.

Por defecto es una **vista previa**: hace las mismas lecturas y cálculos, dice
qué guardaría y deshace los cambios. Para guardar, ``--aplicar``, que exige
``WELIGHT_SINCRONIZAR=true`` (no se activa hasta que SOL-X migre los equipos
reales: hoy el entorno de integración tiene equipos ficticios).

Uso::

    python -m nijar_dti.workers.sincronizar_welight                     # comunicaciones + energía
    python -m nijar_dti.workers.sincronizar_welight --comunicaciones
    python -m nijar_dti.workers.sincronizar_welight --energia           # consumo de ayer
    python -m nijar_dti.workers.sincronizar_welight --eventos           # última ventana de alarmas
    python -m nijar_dti.workers.sincronizar_welight --rellenar 2026-01-01:2026-01-31 \\
        [--cuadro CM-001 ...] [--max-llamadas 500]                      # histórico de consumo
    python -m nijar_dti.workers.sincronizar_welight --facturacion       # últimos 7 días
    python -m nijar_dti.workers.sincronizar_welight --facturacion 2026-11-01:2026-11-30
    ... --aplicar                                                       # guardar de verdad

Ojo con ``--eventos``: WeLight entrega cada ventana de 5 minutos una sola vez,
así que la vista previa la consume sin guardarla; con el bucle en marcha no
hace falta usarlo.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import date, timedelta
from typing import Any

from nijar_dti.config import get_settings
from nijar_dti.connectors.welight import WeLightError
from nijar_dti.core.database import AsyncSessionLocal
from nijar_dti.core.logging import configure_logging
from nijar_dti.services import alumbrado_welight_service as svc
from nijar_dti.services.welight_service import (
    crear_cliente,
    resolver_organizacion,
    welight_configurado,
)


def periodo(texto: str) -> tuple[date, date]:
    """``AAAA-MM-DD`` o ``AAAA-MM-DD:AAAA-MM-DD``."""
    partes = texto.split(":")
    if len(partes) > 2:
        raise argparse.ArgumentTypeError("Formato: AAAA-MM-DD[:AAAA-MM-DD]")
    try:
        desde = date.fromisoformat(partes[0])
        hasta = date.fromisoformat(partes[1]) if len(partes) == 2 else desde
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Fecha no válida: {exc}") from exc
    if hasta < desde:
        raise argparse.ArgumentTypeError("La fecha final es anterior a la inicial")
    return desde, hasta


def argumentos(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="sincronizar_welight",
        description="Sincroniza la telegestión WeLight con la vertical de Alumbrado.",
    )
    p.add_argument("--comunicaciones", action="store_true", help="última comunicación")
    p.add_argument("--energia", action="store_true", help="consumo de ayer por cuadro")
    p.add_argument("--eventos", action="store_true", help="última ventana de alarmas")
    p.add_argument("--rellenar", type=periodo, metavar="DESDE[:HASTA]", help="histórico")
    p.add_argument(
        "--facturacion",
        nargs="?",
        const="ultimos7",
        metavar="DESDE[:HASTA]",
        help="facturación real y teórica por día (por defecto, los últimos 7 días)",
    )
    p.add_argument("--cuadro", action="append", metavar="CM-xxx", help="solo estos cuadros")
    p.add_argument(
        "--max-llamadas", type=int, default=500, help="tope para --rellenar y --facturacion"
    )
    p.add_argument("--aplicar", action="store_true", help="guardar (si no, vista previa)")
    p.add_argument("--json", action="store_true", help="resultado en JSON")
    a = p.parse_args(argv)
    if a.facturacion == "ultimos7":
        ayer = date.today() - timedelta(days=1)
        a.facturacion = (ayer - timedelta(days=6), ayer)
    elif a.facturacion:
        try:
            a.facturacion = periodo(a.facturacion)
        except argparse.ArgumentTypeError as exc:
            p.error(f"--facturacion: {exc}")
    if not (a.comunicaciones or a.energia or a.eventos or a.rellenar or a.facturacion):
        a.comunicaciones = a.energia = True
    return a


async def ejecutar(a: argparse.Namespace) -> dict[str, Any]:
    cliente = crear_cliente()
    org_id, org_nombre = await resolver_organizacion(cliente)
    resultado: dict[str, Any] = {"organizacion": {"id": org_id, "nombre": org_nombre}}
    async with AsyncSessionLocal() as db:
        if a.comunicaciones:
            resultado["comunicaciones"] = await svc.sincronizar_comunicaciones(db, cliente, org_id)
        if a.energia:
            resultado["energia"] = await svc.sincronizar_energia(db, cliente, org_id)
        if a.eventos:
            resultado["alarmas"] = await svc.procesar_eventos(db, cliente, org_id)
        if a.rellenar:
            desde, hasta = a.rellenar
            resultado["historico"] = await svc.rellenar_energia(
                db,
                cliente,
                org_id,
                desde,
                hasta,
                codigos=a.cuadro,
                max_llamadas=a.max_llamadas,
            )
        if a.facturacion:
            desde, hasta = a.facturacion
            resultado["facturacion"] = await svc.sincronizar_facturacion(
                db,
                cliente,
                org_id,
                desde,
                hasta,
                codigos=a.cuadro,
                max_llamadas=a.max_llamadas,
            )
        if a.aplicar:
            await db.commit()
        else:
            await db.rollback()
    resultado["llamadas"] = cliente.llamadas
    resultado["guardado"] = bool(a.aplicar)
    return resultado


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    a = argumentos(argv)
    s = get_settings()
    if not welight_configurado(s):
        print("Falta configurar WELIGHT_USUARIO y WELIGHT_API_KEY en el .env", file=sys.stderr)
        return 1
    if a.aplicar and not s.welight_sincronizar:
        print(
            "--aplicar exige WELIGHT_SINCRONIZAR=true (activarlo solo cuando SOL-X haya "
            "migrado los equipos reales). Sin --aplicar se ve la vista previa.",
            file=sys.stderr,
        )
        return 1
    try:
        resultado = asyncio.run(ejecutar(a))
    except (WeLightError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(resultado, ensure_ascii=False, indent=2, default=str))
    else:
        print("Guardado." if resultado["guardado"] else "VISTA PREVIA (nada guardado):")
        for clave, valor in resultado.items():
            if isinstance(valor, dict):
                detalle = " · ".join(f"{k} {v}" for k, v in valor.items())
                print(f"  {clave}: {detalle}")
        print(f"  llamadas a la API: {resultado['llamadas']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
