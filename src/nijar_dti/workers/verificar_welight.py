"""Verificación de la API de telegestión WeLight (SOL-X) · solo lectura.

Comprueba el acceso con ``WELIGHT_USUARIO`` / ``WELIGHT_API_KEY`` y resume lo
que devuelve cada parte de la API (comunicaciones, energía de ayer, alarmas,
averías, inventario y magnitudes de un cuadro) y cuántos cuadros de WeLight
casan con los del inventario cargado en la plataforma. Unas 18 llamadas (los endpoints
que aún no usa la sincronización solo se describen: claves y nº de elementos); no
escribe nada en la base de datos ni muestra datos personales.

Ojo: ``/alarms/events/`` entrega cada evento una sola vez; mientras no haya
sincronización en marcha, consultarlo aquí no hace perder nada.

Uso::

    python -m nijar_dti.workers.verificar_welight            # informe legible
    python -m nijar_dti.workers.verificar_welight --json     # informe en JSON
    python -m nijar_dti.workers.verificar_welight --sin-bd   # sin cruzar con la BD
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from nijar_dti.connectors.welight import WeLightAccesoError, WeLightError
from nijar_dti.core.database import AsyncSessionLocal
from nijar_dti.core.logging import configure_logging
from nijar_dti.services import welight_service as svc

OK, FALLO, AVISO = "✔", "✘", "▲"


def _n(valor: Any) -> str:
    return f"{valor:,}".replace(",", ".") if isinstance(valor, int) else str(valor)


def imprimir(inf: dict[str, Any]) -> None:
    org = inf["organizacion"]
    print(f"  {OK}  Acceso correcto · organización {org['id']} ({org.get('nombre') or '?'})")

    def linea(clave: str, titulo: str, detalle: str) -> None:
        a = inf.get(clave)
        if a is None:
            return
        if not a["ok"]:
            print(f"  {FALLO}  {titulo}  —  {a['error']}")
        else:
            print(f"  {OK}  {titulo}  —  {detalle.format(**a)}")

    c = inf.get("comunicaciones")
    if c and c["ok"]:
        for tipo in ("cuadros", "circuitos"):
            r = c[tipo]
            print(
                f"  {OK}  Comunicaciones de {tipo}: {_n(r['total'])}"
                f" · última hora {r['ultima_hora']} · 24 h {r['ultimas_24h']}"
                f" · más antiguas {r['antes']} · nunca {r['nunca']}"
            )
    else:
        linea("comunicaciones", "Comunicaciones", "")
    x = inf.get("cruce")
    if x:
        marca = OK if x["pct"] >= 90 else AVISO
        print(
            f"  {marca}  Cruce con nuestros cuadros: casan {x['casan']} ({x['pct']} %) · "
            f"solo en la plataforma {x['solo_plataforma']} · solo en WeLight {x['solo_welight']}"
        )
        for nombre in x["ejemplos_solo_welight"]:
            print(f"        · solo en WeLight: {nombre}")
        for nombre in x.get("solo_plataforma_nombres") or []:
            otro = (x.get("en_control_con_otro_tipo") or {}).get(nombre)
            extra = f" (en /control/ como {otro})" if otro else " (no está en /control/)"
            print(f"        · solo en la plataforma: {nombre}{extra}")
    linea(
        "energia",
        "Energía de ayer",
        "{fecha} ({zona_horaria}) · {cuadros} cuadros, {con_dato} con dato · {kwh_total} kWh",
    )
    linea("tipos_alarma", "Tipos de alarma", "{total}")
    t = inf.get("tipos_alarma")
    if t and t["ok"]:
        for k in t["tipos"]:
            print(f"        · {k.get('familia') or '?'} · {k.get('titulo')}")
    linea(
        "alarmas",
        "Alarmas (primera página)",
        "{muestra} · activas {activas_en_muestra} · {por_tipo}",
    )
    linea(
        "eventos_alarmas",
        "Eventos de alarma (última ventana)",
        "{inicio} → {fin} ({segundos} s) · {eventos} eventos",
    )
    linea(
        "averias",
        "Averías (primera página)",
        "{muestra} · por estado {por_estado} · por tipo {por_tipo}",
    )
    i = inf.get("inventario")
    linea(
        "inventario",
        "Inventario",
        "{total} elementos · muestra {muestra}, con reference_id {con_reference_id}",
    )
    if i and i["ok"]:
        for k, n in i["propiedades"].items():
            print(f"        · {k} ({n})")
    m = inf.get("magnitudes")
    if m and m["ok"]:
        print(f"  {OK}  Magnitudes del cuadro «{m['cuadro']}»: {len(m['magnitudes'])}")
        for k, d in m["magnitudes"].items():
            print(f"        · {k}: {d}")
    else:
        linea("magnitudes", "Magnitudes", "")
    fa = inf.get("facturacion")
    if fa and fa["ok"] and fa.get("cuadro"):
        print(f"  {OK}  Facturación del cuadro «{fa['cuadro']}» (últimos 7 días):")
        for clave, titulo in (("real", "real"), ("teorica", "teórica")):
            r = fa[clave]
            if "error" in r:
                print(f"        {AVISO} {titulo}: {r['error']}")
                continue
            print(
                f"        · {titulo}: {r['dias']} días · total {r['total']}"
                f" · anual {r['anual']} · respuesta {r['formato']}"
            )
    else:
        linea("facturacion", "Facturación", "")
    o = inf.get("otros_endpoints")
    if o and o.get("endpoints"):
        cuadro = f" (cuadro «{o['cuadro']}»)" if o.get("cuadro") else ""
        print(f"  {OK}  Resto de endpoints de lectura{cuadro}, solo la forma de la respuesta:")
        for ruta, r in o["endpoints"].items():
            if not r["ok"]:
                print(f"        {FALLO} {ruta}: {r['error']}")
                continue
            partes = [f"{k} {v}" for k, v in r.items() if k != "ok"]
            print(f"        {OK} {ruta}: " + " · ".join(partes))
    u = inf["uso"]
    modo = f" · modo {u['modo']}" if u.get("modo") else ""
    print(
        f"\n  Llamadas: {u['llamadas']} · límite de la ventana {u['limite']} · "
        f"restantes {u['restantes']}{modo}"
    )


async def ejecutar(con_bd: bool, como_json: bool) -> int:
    print("\n== Verificación de la API WeLight (SOL-X · telegestión del alumbrado) ==\n")
    if not svc.welight_configurado():
        print(f"  {FALLO}  Sin configurar: faltan WELIGHT_USUARIO / WELIGHT_API_KEY en el .env\n")
        return 1
    try:
        if con_bd:
            async with AsyncSessionLocal() as db:
                informe = await svc.verificar(db)
        else:
            informe = await svc.verificar(None)
    except WeLightAccesoError as exc:
        print(f"  {FALLO}  Acceso denegado: {exc}\n")
        return 1
    except WeLightError as exc:
        print(f"  {FALLO}  {exc}\n")
        return 1
    if como_json:
        print(json.dumps(informe, ensure_ascii=False, indent=2))
    else:
        imprimir(informe)
    fallos = [k for k, v in informe.items() if isinstance(v, dict) and v.get("ok") is False]
    print(f"\nResultado: {'OK' if not fallos else 'con fallos en ' + ', '.join(fallos)}.\n")
    return 0 if not fallos else 2


def main() -> None:
    configure_logging()
    ap = argparse.ArgumentParser(description="Verificación de la API WeLight (solo lectura)")
    ap.add_argument("--json", action="store_true", help="informe en JSON")
    ap.add_argument("--sin-bd", action="store_true", help="no cruzar con los cuadros de la BD")
    args = ap.parse_args()
    sys.exit(asyncio.run(ejecutar(not args.sin_bd, args.json)))


if __name__ == "__main__":
    main()
