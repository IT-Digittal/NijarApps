"""Telegestión de alumbrado WeLight (SOL-X): acceso y verificación de la integración.

Fase 1 (esta): comprobar el acceso de solo lectura a la API v4, ver qué devuelve
y cuántos cuadros de WeLight casan con los del inventario ya cargado
(``CuadroMando.metadatos.nombre_welight``, el «PANEL NAME» del Excel de WeLight).
No escribe nada en la base de datos: el entorno de integración que da SOL-X
trae equipos ficticios y no debe mezclarse con producción.

Fase 2 (al migrar SOL-X los equipos de Níjar): guardar comunicaciones, consumo
diario por cuadro, alarmas y averías y activar la telemetría en la vertical.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from nijar_dti.config import Settings, get_settings
from nijar_dti.connectors.welight import (
    ClienteWeLight,
    ComunicacionCuadro,
    WeLightError,
    claves_inventario,
    estructura,
    normalizar_nombre,
    parsear_facturacion,
    resumen_comunicaciones,
    ultimo_total,
)
from nijar_dti.models.alumbrado import CuadroMando


async def _forma(peticion: Any) -> dict[str, Any]:
    return estructura(await peticion)


def welight_configurado(settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    return bool(s.welight_base_url and s.welight_usuario and s.welight_api_key)


def crear_cliente(settings: Settings | None = None) -> ClienteWeLight:
    s = settings or get_settings()
    return ClienteWeLight(
        s.welight_base_url,
        s.welight_usuario,
        s.welight_api_key,
        timeout=s.welight_timeout_seconds,
    )


async def resolver_organizacion(
    cliente: ClienteWeLight, settings: Settings | None = None
) -> tuple[int, str | None]:
    """``WELIGHT_ORG_ID`` si está fijado; si no, la única organización visible."""
    s = settings or get_settings()
    orgs = await cliente.organizaciones()
    if s.welight_org_id:
        nombre = next((o.nombre for o in orgs if o.id == s.welight_org_id), None)
        return s.welight_org_id, nombre
    if len(orgs) == 1:
        return orgs[0].id, orgs[0].nombre
    if not orgs:
        raise WeLightError("La clave no ve ninguna organización")
    lista = ", ".join(f"{o.id} ({o.nombre})" for o in orgs)
    raise WeLightError(f"Hay varias organizaciones: fijar WELIGHT_ORG_ID con una de {lista}")


@dataclass
class CruceCuadros:
    """Cuadros de WeLight frente a los del inventario cargado en la plataforma."""

    casan: dict[str, int] = field(default_factory=dict)  # código CM-xxx → id WeLight
    solo_welight: list[str] = field(default_factory=list)  # nombres sin cuadro nuestro
    solo_plataforma: list[str] = field(default_factory=list)  # códigos sin cuadro en WeLight

    @property
    def pct(self) -> float:
        total = len(self.casan) + len(self.solo_plataforma)
        return round(100 * len(self.casan) / total, 1) if total else 0.0


def cruzar(nuestros: list[tuple[str, str]], welight: list[ComunicacionCuadro]) -> CruceCuadros:
    """Cruza por nombre normalizado. ``nuestros`` = [(código, nombre WeLight o nombre)]."""
    por_nombre: dict[str, int] = {}
    for c in welight:
        if c.tipo == "PANEL" and c.nombre:
            por_nombre.setdefault(normalizar_nombre(c.nombre), c.id)
    cruce = CruceCuadros()
    usados: set[str] = set()
    for codigo, nombre in nuestros:
        clave = normalizar_nombre(nombre)
        if clave in por_nombre:
            cruce.casan[codigo] = por_nombre[clave]
            usados.add(clave)
        else:
            cruce.solo_plataforma.append(codigo)
    cruce.solo_welight = sorted(
        c.nombre for c in welight if c.tipo == "PANEL" and normalizar_nombre(c.nombre) not in usados
    )
    return cruce


async def cuadros_plataforma(db: AsyncSession) -> list[tuple[str, str]]:
    filas = (await db.execute(select(CuadroMando))).scalars().all()
    salida = []
    for q in filas:
        meta = q.metadatos if isinstance(q.metadatos, dict) else {}
        salida.append((q.codigo, str(meta.get("nombre_welight") or q.nombre)))
    return salida


async def verificar(db: AsyncSession | None = None) -> dict[str, Any]:
    """Recorre la API (≈ 10 llamadas) y devuelve un informe sin datos personales.

    Cada apartado guarda ``{"ok": bool, ...}``; un fallo en uno no impide los demás
    salvo el acceso y la organización.
    """
    cliente = crear_cliente()
    informe: dict[str, Any] = {"momento": datetime.now(UTC).isoformat()}

    org_id, org_nombre = await resolver_organizacion(cliente)
    informe["organizacion"] = {"id": org_id, "nombre": org_nombre}

    async def apartado(nombre: str, fn: Any) -> None:
        try:
            informe[nombre] = {"ok": True, **(await fn())}
        except WeLightError as exc:
            informe[nombre] = {"ok": False, "error": str(exc)}

    comunicaciones: list[ComunicacionCuadro] = []

    async def _comunicaciones() -> dict[str, Any]:
        comunicaciones.extend(await cliente.comunicaciones(org_id))
        cuadros = [c for c in comunicaciones if c.tipo == "PANEL"]
        circuitos = [c for c in comunicaciones if c.tipo == "CIRCUIT"]
        return {
            "cuadros": resumen_comunicaciones(cuadros),
            "circuitos": resumen_comunicaciones(circuitos),
        }

    await apartado("comunicaciones", _comunicaciones)

    if db is not None and comunicaciones:
        nuestros = await cuadros_plataforma(db)
        cruce = cruzar(nuestros, comunicaciones)
        # ¿Los que no casan como PANEL aparecen en /control/ con otro tipo (p. ej. CIRCUIT)?
        otros = {
            normalizar_nombre(c.nombre): c.tipo
            for c in comunicaciones
            if c.tipo != "PANEL" and c.nombre
        }
        nombre_de = dict(nuestros)
        otro_tipo = {
            nombre_de[cod]: otros[normalizar_nombre(nombre_de[cod])]
            for cod in cruce.solo_plataforma
            if normalizar_nombre(nombre_de[cod]) in otros
        }
        informe["cruce"] = {
            "ok": True,
            "casan": len(cruce.casan),
            "pct": cruce.pct,
            "solo_plataforma": len(cruce.solo_plataforma),
            "solo_welight": len(cruce.solo_welight),
            "ejemplos_solo_welight": cruce.solo_welight[:10],
            "ejemplos_solo_plataforma": cruce.solo_plataforma[:10],
            "solo_plataforma_nombres": [nombre_de[c] for c in cruce.solo_plataforma],
            "en_control_con_otro_tipo": otro_tipo,
        }

    async def _energia() -> dict[str, Any]:
        dia = await cliente.energia_ayer(org_id)
        con_dato = [c for c in dia.cuadros if c.kwh is not None]
        return {
            "fecha": dia.fecha,
            "zona_horaria": dia.zona_horaria,
            "cuadros": len(dia.cuadros),
            "con_dato": len(con_dato),
            "kwh_total": dia.kwh_total,
        }

    await apartado("energia", _energia)

    async def _tipos() -> dict[str, Any]:
        tipos = await cliente.tipos_alarma(org_id)
        return {"total": len(tipos), "tipos": tipos[:40]}

    await apartado("tipos_alarma", _tipos)

    async def _alarmas() -> dict[str, Any]:
        alarmas = await cliente.alarmas(org_id, max_paginas=1)
        activas = [a for a in alarmas if a.activa]
        por_tipo: dict[str, int] = {}
        for a in activas:
            por_tipo[a.tipo or "?"] = por_tipo.get(a.tipo or "?", 0) + 1
        return {"muestra": len(alarmas), "activas_en_muestra": len(activas), "por_tipo": por_tipo}

    await apartado("alarmas", _alarmas)

    async def _eventos() -> dict[str, Any]:
        v = await cliente.eventos_alarmas(org_id)
        return {
            "inicio": v.inicio.isoformat() if v.inicio else None,
            "fin": v.fin.isoformat() if v.fin else None,
            "segundos": v.segundos,
            "eventos": len(v.eventos),
        }

    await apartado("eventos_alarmas", _eventos)

    async def _averias() -> dict[str, Any]:
        averias = await cliente.averias(org_id, max_paginas=1)
        estados: dict[str, int] = {}
        tipos: dict[str, int] = {}
        for a in averias:
            estados[str(a.estado)] = estados.get(str(a.estado), 0) + 1
            tipos[str(a.tipo)] = tipos.get(str(a.tipo), 0) + 1
        return {"muestra": len(averias), "por_estado": estados, "por_tipo": tipos}

    await apartado("averias", _averias)

    async def _inventario() -> dict[str, Any]:
        primera, objs = await cliente.inventario(org_id, max_paginas=1)
        return {
            "total": ultimo_total(primera),
            "muestra": len(objs),
            "con_reference_id": sum(1 for o in objs if o.get("reference_id") is not None),
            "propiedades": claves_inventario(objs),
        }

    await apartado("inventario", _inventario)

    async def _variables() -> dict[str, Any]:
        cuadro = next((c for c in comunicaciones if c.tipo == "PANEL"), None)
        if cuadro is None:
            return {"cuadro": None, "magnitudes": {}}
        datos = await cliente.variables(cuadro.id)
        bruto = datos.get("description")
        desc: dict[str, Any] = bruto if isinstance(bruto, dict) else {}
        nombres = [str(v) for v in datos.get("vars") or []]
        return {
            "cuadro": cuadro.nombre,
            "magnitudes": {n: str(desc.get(n) or "") for n in nombres},
        }

    await apartado("magnitudes", _variables)

    async def _facturacion() -> dict[str, Any]:
        cuadro = next((c for c in comunicaciones if c.tipo == "PANEL"), None)
        if cuadro is None:
            return {"cuadro": None}
        hasta = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        desde = hasta - timedelta(days=7)
        salida: dict[str, Any] = {"cuadro": cuadro.nombre}
        for clave, teorica in (("real", False), ("teorica", True)):
            try:
                bruto = await cliente.facturacion(
                    cuadro.id, int(desde.timestamp()), int(hasta.timestamp()), teorica=teorica
                )
            except WeLightError as exc:
                # Cada una por separado: un 500 de la teórica no debe ocultar la real.
                salida[clave] = {"error": str(exc)}
                continue
            f = parsear_facturacion(bruto, ZoneInfo("Europe/Madrid"))
            salida[clave] = {
                "formato": type(bruto).__name__
                + (f" {sorted(bruto)[:6]}" if isinstance(bruto, dict) else f" ({len(bruto)})")
                if isinstance(bruto, dict | list)
                else type(bruto).__name__,
                "dias": len(f.diaria),
                "total": f.total,
                "anual": f.anual,
            }
        if all("error" in salida[k] for k in ("real", "teorica")):
            raise WeLightError(salida["teorica"]["error"])
        return salida

    await apartado("facturacion", _facturacion)

    # Resto de endpoints de lectura del doc, con el primer cuadro: solo la forma de la
    # respuesta (claves y nº de elementos, nunca valores). Un fallo aquí se informa
    # pero no cuenta como fallo de la verificación: aún no los usa la sincronización.
    cuadro = next((c for c in comunicaciones if c.tipo == "PANEL"), None)
    extra: dict[str, Any] = {}

    async def probar(ruta: str, fn: Any) -> None:
        try:
            extra[ruta] = {"ok": True, **(await fn())}
        except WeLightError as exc:
            extra[ruta] = {"ok": False, "error": str(exc)}

    await probar("asset/", lambda: _forma(cliente.activos(org_id)))
    await probar("alarmsetup/", lambda: _forma(cliente.configuracion_alarmas(org_id)))
    if cuadro is not None:
        cid = cuadro.id
        hasta = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        desde = hasta - timedelta(hours=24)

        async def _metricas() -> dict[str, Any]:
            series = await cliente.metricas(
                cid, ["Ene"], desde_ts=int(desde.timestamp()), hasta_ts=int(hasta.timestamp())
            )
            puntos = series.get("Ene") or []
            return {"magnitudes": sorted(series), "puntos_ene_24h": len(puntos)}

        await probar(f"metrics/{cid}/", _metricas)
        await probar(f"last-data/{cid}/", lambda: _forma(cliente.ultimo_dato(cid)))
        await probar(f"control/{cid}/", lambda: _forma(cliente.estado_control(cid)))
        await probar(
            f"data/{cid}/",
            lambda: _forma(
                cliente.datos_activo(
                    cid,
                    {
                        "magnitude": "Ene",
                        "start_ts": int(desde.timestamp()),
                        "end_ts": int(hasta.timestamp()),
                    },
                )
            ),
        )
    informe["otros_endpoints"] = {
        "ok": True,
        "cuadro": cuadro.nombre if cuadro else None,
        "endpoints": extra,
    }

    lim = cliente.limite
    informe["uso"] = {
        "llamadas": cliente.llamadas,
        "limite": lim.limite,
        "restantes": lim.restantes,
        "reinicio": lim.reinicio,
        "modo": lim.modo,
    }
    return informe
