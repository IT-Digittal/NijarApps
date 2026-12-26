"""Sincronización de la telegestión WeLight (SOL-X) con la vertical de Alumbrado (fase 2a).

Qué guarda, para los cuadros de WeLight que casan por nombre con el inventario
(``CuadroMando.metadatos.nombre_welight``):

- **Comunicaciones** (``/control/``, cada hora): ``metadatos.welight`` de cada
  cuadro con su id en WeLight, el equipo, la última comunicación y si está en
  línea (comunicó en los últimos ``WELIGHT_UMBRAL_COMUNICACION_MIN`` minutos).
  Cada pérdida o recuperación de la comunicación queda en «Registros».
- **Consumo diario y horario** (``/energy/``, cada día; histórico con
  ``/metrics/`` y el contador ``Ene``): tabla ``alumbrado_energia_diaria``.
- **Alarmas** (``/alarms/events/``, cada 5 minutos, una vez por ventana): cada
  alarma que salta o se resuelve, en «Registros» (``origen = "welight"``), y las
  activas en ``metadatos.welight.alarmas``.

No cambia ``CuadroMando.comunicaciones`` ni ``estado``: la UCA mide por cuadro,
no por punto de luz, y el panel aún interpreta «con telemetría» como telemetría
punto a punto. Eso llega en la fase 2b, junto con su presentación en el panel.

Todo está apagado hasta ``WELIGHT_SINCRONIZAR=true``, que solo debe activarse
cuando SOL-X migre los equipos reales de Níjar. Las funciones escriben en la
sesión sin confirmar: quien llama decide (``commit`` o ``rollback`` en la
vista previa).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from nijar_dti.config import Settings, get_settings
from nijar_dti.connectors.welight import (
    ClienteWeLight,
    ComunicacionCuadro,
    EventoAlarma,
    Facturacion,
    WeLightError,
    energia_por_dia,
    horas_encendido,
    normalizar_nombre,
    parsear_facturacion,
)
from nijar_dti.core.logging import get_logger
from nijar_dti.models.alumbrado import CuadroMando, EnergiaCuadroDiaria
from nijar_dti.models.registro_vertical import RegistroVertical
from nijar_dti.services import registros_service
from nijar_dti.services.welight_service import (
    crear_cliente,
    resolver_organizacion,
    welight_configurado,
)

logger = get_logger(__name__)

ZONA = ZoneInfo("Europe/Madrid")
ORIGEN = "welight"
VENTANA_SEGUNDOS = 300
_CERROJO = 24_002_026  # pg_try_advisory_xact_lock: un solo proceso sincroniza a la vez

# Tipos de alarma de WeLight en español (los que no estén, con su nombre original).
TIPOS_ALARMA = {
    "Power Deviation": "Desviación de potencia",
    "Voltage Deviation": "Desviación de tensión",
    "Reactive Power Deviation": "Desviación de potencia reactiva",
    "Alternating Current Input": "Fallo de alimentación (entrada de corriente alterna)",
    "Unexpected ON": "Encendido fuera de horario",
    "Unexpected OFF": "Apagado inesperado",
    "UCA failure communication": "Fallo de comunicación de la UCA",
    "PTP Alarms": "Alarma de punto de luz",
    "PTP communication failure": "Fallo de comunicación de punto de luz",
    "UL-BASIC": "Alarma básica de punto de luz",
}
# Alarmas que dejan calles a oscuras o sin control: críticas.
ALARMAS_CRITICAS = {"Unexpected OFF", "Alternating Current Input", "UCA failure communication"}


def sincronizacion_activa(settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    return welight_configurado(s) and s.welight_sincronizar


def tipo_alarma_es(tipo: str | None) -> str:
    if not tipo:
        return "Alarma"
    if tipo.startswith("Digital Input"):
        return "Entrada digital " + tipo.removeprefix("Digital Input").strip()
    return TIPOS_ALARMA.get(tipo, tipo)


# ---------------------------------------------------------------- cuadros ----
async def _cuadros(db: AsyncSession) -> list[CuadroMando]:
    return list((await db.execute(select(CuadroMando))).scalars().all())


def _meta(q: CuadroMando) -> dict[str, Any]:
    return dict(q.metadatos) if isinstance(q.metadatos, dict) else {}


def _welight(q: CuadroMando) -> dict[str, Any]:
    w = _meta(q).get("welight")
    return dict(w) if isinstance(w, dict) else {}


def _poner_welight(q: CuadroMando, datos: dict[str, Any]) -> None:
    # Diccionario nuevo: SQLAlchemy no detecta cambios dentro de un JSON mutado.
    q.metadatos = {**_meta(q), "welight": datos}


def _por_nombre(cuadros: list[CuadroMando]) -> dict[str, CuadroMando]:
    """{nombre normalizado en WeLight: cuadro} (``metadatos.nombre_welight`` o el nombre)."""
    return {normalizar_nombre(str(_meta(q).get("nombre_welight") or q.nombre)): q for q in cuadros}


def emparejar(
    cuadros: list[CuadroMando], welight: list[ComunicacionCuadro]
) -> dict[int, CuadroMando]:
    """{id WeLight: cuadro} por nombre normalizado (solo cuadros PANEL)."""
    por_nombre = _por_nombre(cuadros)
    pares: dict[int, CuadroMando] = {}
    for c in welight:
        if c.tipo == "PANEL" and (q := por_nombre.get(normalizar_nombre(c.nombre))) is not None:
            pares[c.id] = q
    return pares


def _por_id_welight(cuadros: list[CuadroMando]) -> dict[int, CuadroMando]:
    salida = {}
    for q in cuadros:
        wid = _welight(q).get("id")
        if isinstance(wid, int):
            salida[wid] = q
    return salida


# --------------------------------------------------------- comunicaciones ----
async def sincronizar_comunicaciones(
    db: AsyncSession,
    cliente: ClienteWeLight,
    org_id: int,
    *,
    umbral_min: float | None = None,
    ahora: datetime | None = None,
) -> dict[str, Any]:
    umbral = (
        umbral_min if umbral_min is not None else get_settings().welight_umbral_comunicacion_min
    )
    ahora = ahora or datetime.now(UTC)
    welight = await cliente.comunicaciones(org_id)
    cuadros = await _cuadros(db)
    pares = emparejar(cuadros, welight)
    por_id = {c.id: c for c in welight}
    en_linea = perdidas = recuperadas = 0
    for wid, q in pares.items():
        c = por_id[wid]
        ahora_en_linea = c.en_linea(umbral, ahora)
        antes = _welight(q)
        previo = antes.get("en_linea")
        _poner_welight(
            q,
            {
                **antes,
                "id": wid,
                "dispositivo": c.dispositivo,
                "ultima_comunicacion": c.ultima.isoformat() if c.ultima else None,
                "en_linea": ahora_en_linea,
                "revisado": ahora.isoformat(),
            },
        )
        en_linea += ahora_en_linea
        if previo is None or previo == ahora_en_linea:
            continue  # primera vez o sin cambios: no hay transición que registrar
        if ahora_en_linea:
            recuperadas += 1
            mensaje = f"Cuadro {q.codigo} · {q.nombre}: recupera la comunicación"
            severidad = "info"
        else:
            perdidas += 1
            desde = c.ultima.astimezone(ZONA).strftime("%d/%m %H:%M") if c.ultima else "nunca"
            mensaje = f"Cuadro {q.codigo} · {q.nombre}: sin comunicación (última: {desde})"
            severidad = "aviso"
        await registros_service.registrar(
            db,
            "alumbrado",
            "estado",
            mensaje,
            severidad=severidad,
            activo_codigo=q.codigo,
            activo_nombre=q.nombre,
            origen=ORIGEN,
            datos={"welight_id": wid, "en_linea": ahora_en_linea},
            momento=ahora,
        )
    return {
        "cuadros_welight": sum(1 for c in welight if c.tipo == "PANEL"),
        "emparejados": len(pares),
        "en_linea": en_linea,
        "sin_comunicacion": len(pares) - en_linea,
        "perdidas": perdidas,
        "recuperadas": recuperadas,
    }


# ------------------------------------------------------------------ energía --
async def guardar_energia(
    db: AsyncSession,
    cuadro: CuadroMando,
    welight_id: int | None,
    fecha: date,
    kwh: float | None,
    kvarh: float | None,
    horas: list[float | None],
) -> None:
    valores = {
        "cuadro_codigo": cuadro.codigo,
        "fecha": fecha,
        "welight_id": welight_id,
        "kwh": kwh,
        "kvarh": kvarh,
        "horas": horas,
        "horas_encendido": horas_encendido(horas),
        "origen": ORIGEN,
    }
    sentencia = insert(EnergiaCuadroDiaria).values(id=func.gen_random_uuid(), **valores)
    actualizar = {k: sentencia.excluded[k] for k in valores if k not in ("cuadro_codigo", "fecha")}
    await db.execute(
        sentencia.on_conflict_do_update(
            constraint="uq_alumbrado_energia_cuadro_dia",
            set_={**actualizar, "updated_at": func.now()},
        )
    )


async def sincronizar_energia(
    db: AsyncSession, cliente: ClienteWeLight, org_id: int
) -> dict[str, Any]:
    """Consumo de ayer de cada cuadro (``/energy/``)."""
    dia = await cliente.energia_ayer(org_id)
    if not dia.fecha:
        return {"fecha": None, "guardados": 0, "sin_dato": 0, "sin_pareja": 0}
    fecha = date.fromisoformat(dia.fecha)
    cuadros = await _cuadros(db)
    por_id = _por_id_welight(cuadros)
    por_nombre = _por_nombre(cuadros)
    guardados = sin_dato = sin_pareja = 0
    kwh_total = 0.0
    for c in dia.cuadros:
        q = por_id.get(c.id) or por_nombre.get(normalizar_nombre(c.nombre))
        if q is None:
            sin_pareja += 1
            continue
        if c.kwh is None:
            sin_dato += 1
            continue
        await guardar_energia(db, q, c.id, fecha, c.kwh, c.kvarh, [h.kwh for h in c.horas])
        guardados += 1
        kwh_total += c.kwh
    return {
        "fecha": dia.fecha,
        "guardados": guardados,
        "sin_dato": sin_dato,
        "sin_pareja": sin_pareja,
        "kwh_total": round(kwh_total, 1),
    }


TRAMO_METRICAS_DIAS = 6  # /metrics/ admite como mucho 1 semana por consulta (+10 min de margen)


async def rellenar_energia(
    db: AsyncSession,
    cliente: ClienteWeLight,
    org_id: int,
    desde: date,
    hasta: date,
    *,
    codigos: list[str] | None = None,
    max_llamadas: int = 500,
) -> dict[str, Any]:
    """Histórico diario desde el contador ``Ene`` (``/metrics/``, tramos de 6 días).

    WeLight limita cada consulta a 1 semana y cada tramo pide 10 minutos de más
    (la lectura anterior a medianoche), así que van de 6 en 6 días: 190 cuadros ×
    1 mes ≈ 950 llamadas. No empieza si harían falta más de ``max_llamadas``. Si
    WeLight falla en un cuadro, ese cuadro se salta entero (un hueco en el
    contador falsearía el consumo) y se informa en ``errores``.
    """
    if hasta < desde:
        raise ValueError("La fecha final es anterior a la inicial")
    welight = await cliente.comunicaciones(org_id)
    pares = emparejar(await _cuadros(db), welight)
    if codigos:
        pares = {w: q for w, q in pares.items() if q.codigo in set(codigos)}
    tramos = _tramos(desde, hasta, TRAMO_METRICAS_DIAS)
    necesarias = len(pares) * len(tramos)
    if necesarias > max_llamadas:
        raise ValueError(
            f"Harían falta {necesarias} llamadas ({len(pares)} cuadros × {len(tramos)} tramos "
            f"de {TRAMO_METRICAS_DIAS} días); el máximo es {max_llamadas}: acotar fechas o "
            "cuadros, o subir --max-llamadas"
        )
    dias_guardados = 0
    cuadros_con_dato = 0
    errores: list[str] = []
    for wid, q in pares.items():
        lecturas: list[tuple[int, float]] = []
        try:
            for ini, fin in tramos:
                # 10 minutos antes: la primera lectura del día necesita la anterior para restar
                desde_ts = _ts_dia(ini) - 600
                hasta_ts = _ts_dia(fin + timedelta(days=1))
                series = await cliente.metricas(wid, ["Ene"], desde_ts=desde_ts, hasta_ts=hasta_ts)
                lecturas.extend(series.get("Ene") or [])
        except WeLightError as exc:
            errores.append(f"{q.codigo}: {exc}")
            continue
        por_dia = energia_por_dia(lecturas, ZONA)
        guardados = 0
        for dia, (kwh, horas) in por_dia.items():
            if desde <= dia <= hasta and any(v is not None for v in horas):
                await guardar_energia(db, q, wid, dia, kwh, None, horas)
                guardados += 1
        dias_guardados += guardados
        cuadros_con_dato += guardados > 0
    return {
        "desde": desde.isoformat(),
        "hasta": hasta.isoformat(),
        "cuadros": len(pares),
        "cuadros_con_dato": cuadros_con_dato,
        "dias_guardados": dias_guardados,
        "llamadas": necesarias,
        "errores": len(errores),
        "ejemplos_errores": errores[:5],
    }


# ------------------------------------------------------------- facturación --
FACTURACION_POR_VUELTA = 10  # cuadros por vuelta del bucle (2 llamadas por cuadro)
TRAMO_FACTURACION_DIAS = 7  # rango por llamada (la especificación no fija máximo)


async def guardar_facturacion(
    db: AsyncSession,
    cuadro: CuadroMando,
    welight_id: int,
    fecha: date,
    coste: float | None,
    coste_teorico: float | None,
) -> None:
    """Upsert solo de los importes: no toca el consumo ya guardado del día.

    Un importe que llega vacío (p. ej. la teórica falló) no borra el que ya había.
    """
    valores = {
        "cuadro_codigo": cuadro.codigo,
        "fecha": fecha,
        "welight_id": welight_id,
        "coste": coste,
        "coste_teorico": coste_teorico,
        "origen": ORIGEN,
    }
    sentencia = insert(EnergiaCuadroDiaria).values(id=func.gen_random_uuid(), **valores)
    await db.execute(
        sentencia.on_conflict_do_update(
            constraint="uq_alumbrado_energia_cuadro_dia",
            set_={
                "coste": func.coalesce(sentencia.excluded.coste, EnergiaCuadroDiaria.coste),
                "coste_teorico": func.coalesce(
                    sentencia.excluded.coste_teorico, EnergiaCuadroDiaria.coste_teorico
                ),
                "welight_id": sentencia.excluded.welight_id,
                "updated_at": func.now(),
            },
        )
    )


def _tramos(desde: date, hasta: date, dias: int) -> list[tuple[date, date]]:
    tramos = []
    inicio = desde
    while inicio <= hasta:
        fin = min(inicio + timedelta(days=dias - 1), hasta)
        tramos.append((inicio, fin))
        inicio = fin + timedelta(days=1)
    return tramos


def _ts_dia(d: date) -> int:
    return int(datetime.combine(d, time(0), ZONA).timestamp())


async def sincronizar_facturacion(
    db: AsyncSession,
    cliente: ClienteWeLight,
    org_id: int,
    desde: date,
    hasta: date,
    *,
    codigos: list[str] | None = None,
    welight_ids: list[int] | None = None,
    max_llamadas: int = 500,
) -> dict[str, Any]:
    """Facturación real y teórica por día de cada cuadro (2 llamadas por cuadro y tramo)."""
    if hasta < desde:
        raise ValueError("La fecha final es anterior a la inicial")
    cuadros = await _cuadros(db)
    pares = _por_id_welight(cuadros)
    if not pares:  # sin comunicaciones sincronizadas: emparejar por nombre con /control/
        pares = emparejar(cuadros, await cliente.comunicaciones(org_id))
    if welight_ids is not None:
        pares = {w: q for w, q in pares.items() if w in set(welight_ids)}
    if codigos:
        pares = {w: q for w, q in pares.items() if q.codigo in set(codigos)}
    tramos = _tramos(desde, hasta, TRAMO_FACTURACION_DIAS)
    necesarias = 2 * len(pares) * len(tramos)
    if necesarias > max_llamadas:
        raise ValueError(
            f"Harían falta {necesarias} llamadas ({len(pares)} cuadros × {len(tramos)} "
            f"tramos × 2); el máximo es {max_llamadas}: acotar fechas o cuadros, o subir "
            "--max-llamadas"
        )
    dias = 0
    coste_total = teorico_total = 0.0
    con_dato = 0
    errores: list[str] = []

    async def leer(wid: int, desde_ts: int, hasta_ts: int, teorica: bool) -> Facturacion:
        # Un fallo de WeLight en un cuadro (p. ej. un 500 de la teórica) no para el resto:
        # se guarda lo que haya llegado y se informa.
        try:
            bruto = await cliente.facturacion(wid, desde_ts, hasta_ts, teorica=teorica)
        except WeLightError as exc:
            errores.append(f"{pares[wid].codigo} ({'teórica' if teorica else 'real'}): {exc}")
            return Facturacion()
        return parsear_facturacion(bruto, ZONA)

    for wid, q in pares.items():
        guardados = 0
        for ini, fin in tramos:
            desde_ts, hasta_ts = _ts_dia(ini), _ts_dia(fin + timedelta(days=1))
            real = await leer(wid, desde_ts, hasta_ts, False)
            teorica = await leer(wid, desde_ts, hasta_ts, True)
            for d in sorted(set(real.diaria) | set(teorica.diaria)):
                if not ini <= d <= fin:
                    continue
                c, t = real.diaria.get(d), teorica.diaria.get(d)
                await guardar_facturacion(db, q, wid, d, c, t)
                guardados += 1
                coste_total += c or 0
                teorico_total += t or 0
        dias += guardados
        con_dato += guardados > 0
    return {
        "desde": desde.isoformat(),
        "hasta": hasta.isoformat(),
        "cuadros": len(pares),
        "cuadros_con_dato": con_dato,
        "dias_guardados": dias,
        "coste": round(coste_total, 2),
        "coste_teorico": round(teorico_total, 2),
        "llamadas": necesarias,
        "errores": len(errores),
        "ejemplos_errores": errores[:5],
    }


@dataclass
class ResumenFacturacion:
    desde: date
    hasta: date
    coste: float
    coste_teorico: float
    cuadros: int
    desvios: list[tuple[str, float, float]]  # (código, coste, teórico) de mayor sobrecoste


async def resumen_facturacion(db: AsyncSession, dias: int = 35) -> ResumenFacturacion | None:
    """Facturación de WeLight de los últimos ``dias`` días con dato, por cuadro."""
    ultima = (
        await db.execute(
            select(func.max(EnergiaCuadroDiaria.fecha)).where(
                EnergiaCuadroDiaria.coste.is_not(None)
            )
        )
    ).scalar()
    if ultima is None:
        return None
    desde = ultima - timedelta(days=dias - 1)
    primera = (
        await db.execute(
            select(func.min(EnergiaCuadroDiaria.fecha)).where(
                EnergiaCuadroDiaria.coste.is_not(None), EnergiaCuadroDiaria.fecha >= desde
            )
        )
    ).scalar()
    desde = primera or desde
    filas = await db.execute(
        select(
            EnergiaCuadroDiaria.cuadro_codigo,
            func.sum(EnergiaCuadroDiaria.coste),
            func.sum(EnergiaCuadroDiaria.coste_teorico),
        )
        .where(EnergiaCuadroDiaria.fecha.between(desde, ultima))
        .group_by(EnergiaCuadroDiaria.cuadro_codigo)
    )
    por_cuadro = [(str(c), float(r or 0), float(t or 0)) for c, r, t in filas.all()]
    return resumir_facturacion(desde, ultima, por_cuadro)


def resumir_facturacion(
    desde: date, hasta: date, por_cuadro: list[tuple[str, float, float]]
) -> ResumenFacturacion | None:
    con_dato = [x for x in por_cuadro if x[1] or x[2]]
    if not con_dato:
        return None
    desvios = sorted((x for x in con_dato if x[2] and x[1] > x[2]), key=lambda x: -(x[1] - x[2]))
    return ResumenFacturacion(
        desde=desde,
        hasta=hasta,
        coste=round(sum(x[1] for x in con_dato), 2),
        coste_teorico=round(sum(x[2] for x in con_dato), 2),
        cuadros=len(con_dato),
        desvios=desvios[:6],
    )


# ------------------------------------------------------------------ alarmas --
def clave_evento(e: EventoAlarma) -> str:
    momento = e.momento.isoformat() if e.momento else ""
    return f"{e.setup_id}|{e.activo_id}|{e.evento}|{momento}"


async def _claves_registradas(db: AsyncSession, claves: list[str]) -> set[str]:
    if not claves:
        return set()
    clave_col = RegistroVertical.datos["clave"].as_string()
    filas = await db.execute(
        select(clave_col).where(
            RegistroVertical.vertical == "alumbrado",
            RegistroVertical.origen == ORIGEN,
            clave_col.in_(claves),
        )
    )
    return {str(c) for c in filas.scalars().all() if c}


async def procesar_eventos(
    db: AsyncSession, cliente: ClienteWeLight, org_id: int
) -> dict[str, Any]:
    """Alarmas de la última ventana cerrada → «Registros» y alarmas activas por cuadro."""
    ventana = await cliente.eventos_alarmas(org_id)
    cuadros = await _cuadros(db)
    por_id = _por_id_welight(cuadros)
    por_nombre = _por_nombre(cuadros)
    ya = await _claves_registradas(db, [clave_evento(e) for e in ventana.eventos])
    nuevos = repetidos = 0
    for e in ventana.eventos:
        clave = clave_evento(e)
        if clave in ya:
            repetidos += 1
            continue
        ya.add(clave)
        q = (por_id.get(e.activo_id) if e.activo_id is not None else None) or por_nombre.get(
            normalizar_nombre(e.activo_nombre)
        )
        tipo = tipo_alarma_es(e.tipo)
        donde = f"Cuadro {q.codigo} · {q.nombre}" if q else (e.activo_nombre or "Activo sin nombre")
        if e.evento == "cleared":
            mensaje, severidad = f"{donde}: se resuelve «{tipo}»", "info"
        else:
            severidad = "critico" if e.tipo in ALARMAS_CRITICAS else "aviso"
            mensaje = f"{donde}: {tipo}"
        await registros_service.registrar(
            db,
            "alumbrado",
            "alarma",
            mensaje,
            severidad=severidad,
            activo_codigo=q.codigo if q else None,
            activo_nombre=q.nombre if q else e.activo_nombre,
            origen=ORIGEN,
            datos={
                "clave": clave,
                "evento": e.evento,
                "tipo": e.tipo,
                "alias": e.alias,
                "welight_activo": e.activo_id,
                "activada": e.activada.isoformat() if e.activada else None,
                "resuelta": e.resuelta.isoformat() if e.resuelta else None,
            },
            momento=e.momento,
        )
        nuevos += 1
        if q is not None:
            w = _welight(q)
            activas = [a for a in w.get("alarmas") or [] if a != tipo]
            if e.evento != "cleared":
                activas.append(tipo)
            _poner_welight(q, {**w, "alarmas": activas})
    return {
        "inicio": ventana.inicio.isoformat() if ventana.inicio else None,
        "fin": ventana.fin.isoformat() if ventana.fin else None,
        "eventos": len(ventana.eventos),
        "nuevos": nuevos,
        "repetidos": repetidos,
    }


# -------------------------------------------------------------------- bucle --
@dataclass
class EstadoBucle:
    ultima_ventana: datetime | None = None  # fin de la última ventana procesada
    ultima_hora_comunicaciones: datetime | None = None
    ultimo_dia_energia: date | None = None
    org_id: int | None = None  # se resuelve una vez: ahorra una llamada cada 5 minutos
    # Facturación semanal, repartida en varias vueltas para no agotar el límite de uso
    semana_facturacion: date | None = None  # lunes de la semana ya encolada
    cola_facturacion: list[int] = field(default_factory=list)  # ids WeLight pendientes
    periodo_facturacion: tuple[date, date] | None = None


def segundos_hasta_tick(ahora: datetime, margen: int = 30) -> float:
    """Hasta el siguiente cierre de ventana de 5 min (UTC) más un margen."""
    epoch = ahora.timestamp()
    siguiente = (int(epoch) // VENTANA_SEGUNDOS + 1) * VENTANA_SEGUNDOS + margen
    if siguiente - VENTANA_SEGUNDOS > epoch:  # aún dentro del margen de la ventana actual
        siguiente -= VENTANA_SEGUNDOS
    return max(siguiente - epoch, 1.0)


async def tick(
    db: AsyncSession,
    estado: EstadoBucle,
    *,
    cliente: ClienteWeLight | None = None,
    ahora: datetime | None = None,
) -> dict[str, Any]:
    """Una vuelta del bucle: alarmas siempre; comunicaciones cada hora; energía una vez al día.

    Presupuesto: 288 llamadas/día de alarmas + 24 de comunicaciones + 1–2 de energía.
    """
    s = get_settings()
    ahora = ahora or datetime.now(UTC)
    cliente = cliente or crear_cliente(s)
    if estado.org_id is None:
        estado.org_id, _ = await resolver_organizacion(cliente, s)
    org_id = estado.org_id
    hecho: dict[str, Any] = {}

    hecho["alarmas"] = await procesar_eventos(db, cliente, org_id)
    inicio = hecho["alarmas"]["inicio"]
    if estado.ultima_ventana and inicio and datetime.fromisoformat(inicio) > estado.ultima_ventana:
        desde_h = estado.ultima_ventana.astimezone(ZONA)
        hasta_h = datetime.fromisoformat(inicio).astimezone(ZONA)
        perdida = f"{desde_h:%d/%m %H:%M}–{hasta_h:%H:%M}"
        await registros_service.registrar(
            db,
            "alumbrado",
            "sistema",
            f"Telegestión WeLight: no se leyeron las alarmas de {perdida}",
            severidad="aviso",
            origen=ORIGEN,
        )
        hecho["alarmas"]["ventana_perdida"] = perdida
    if hecho["alarmas"]["fin"]:
        estado.ultima_ventana = datetime.fromisoformat(hecho["alarmas"]["fin"])

    hora = ahora.replace(minute=0, second=0, microsecond=0)
    if estado.ultima_hora_comunicaciones != hora:
        hecho["comunicaciones"] = await sincronizar_comunicaciones(db, cliente, org_id, ahora=ahora)
        estado.ultima_hora_comunicaciones = hora

    local = ahora.astimezone(ZONA)
    if local.hour >= s.welight_hora_energia and estado.ultimo_dia_energia != local.date():
        hecho["energia"] = await sincronizar_energia(db, cliente, org_id)
        estado.ultimo_dia_energia = local.date()

    # Facturación: cada lunes (desde la hora de la energía) la semana anterior completa,
    # FACTURACION_POR_VUELTA cuadros en cada vuelta de 5 minutos.
    lunes = local.date() - timedelta(days=local.weekday())
    if local.hour >= s.welight_hora_energia and estado.semana_facturacion != lunes:
        cuadros = await _cuadros(db)
        estado.cola_facturacion = sorted(_por_id_welight(cuadros))
        estado.periodo_facturacion = (lunes - timedelta(days=7), lunes - timedelta(days=1))
        estado.semana_facturacion = lunes
    if estado.cola_facturacion and estado.periodo_facturacion:
        lote = estado.cola_facturacion[:FACTURACION_POR_VUELTA]
        del estado.cola_facturacion[:FACTURACION_POR_VUELTA]
        desde, hasta = estado.periodo_facturacion
        hecho["facturacion"] = await sincronizar_facturacion(
            db, cliente, org_id, desde, hasta, welight_ids=lote
        )
        hecho["facturacion"]["pendientes"] = len(estado.cola_facturacion)
    hecho["llamadas"] = cliente.llamadas
    return hecho


async def sincronizacion_loop() -> None:
    """Cada 5 minutos (al cerrar la ventana de alarmas), si la sincronización está activa."""
    from nijar_dti.core.database import AsyncSessionLocal

    estado = EstadoBucle()
    while True:
        await asyncio.sleep(segundos_hasta_tick(datetime.now(UTC)))
        if not sincronizacion_activa():
            continue
        try:
            async with AsyncSessionLocal() as db:
                libre = (
                    await db.execute(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": _CERROJO})
                ).scalar()
                if not libre:
                    continue  # otro proceso (otro worker de uvicorn) ya está en ello
                hecho = await tick(db, estado)
                await db.commit()
            if any(k in hecho for k in ("comunicaciones", "energia")) or hecho["alarmas"]["nuevos"]:
                logger.info("Sincronización WeLight", **hecho)
        except Exception as exc:  # noqa: BLE001 — el bucle no debe morir
            logger.warning("Sincronización WeLight fallida", error=str(exc)[:300])


# ------------------------------------------------ telegestión por cuadro (2b) --
VIGENCIA_REVISION = timedelta(days=1)  # sin sincronizar en 1 día, el estado ya no vale


@dataclass
class EstadoTelegestion:
    """Estado de la telegestión por cuadro a partir de ``metadatos.welight``.

    ``activa`` solo si la sincronización está al día (revisada en el último día)
    y al menos un cuadro ha comunicado alguna vez: con los equipos ficticios del
    entorno de integración (ninguno ha comunicado) el panel sigue como hasta ahora.
    """

    activa: bool = False
    cuadros: int = 0  # cuadros con telegestión WeLight emparejada
    en_linea: int = 0
    sin_comunicacion: int = 0
    con_alarma: int = 0
    alarmas: int = 0
    revisado: datetime | None = None

    @property
    def pct_en_linea(self) -> float:
        return round(100 * self.en_linea / self.cuadros, 1) if self.cuadros else 0.0


def datos_welight(q: CuadroMando) -> dict[str, Any]:
    """``metadatos.welight`` del cuadro (vacío si no tiene telegestión emparejada)."""
    return _welight(q)


def estado_telegestion(
    cuadros: list[CuadroMando], ahora: datetime | None = None
) -> EstadoTelegestion:
    ahora = ahora or datetime.now(UTC)
    est = EstadoTelegestion()
    alguno_comunico = False
    for q in cuadros:
        w = _welight(q)
        if not isinstance(w.get("id"), int):
            continue
        est.cuadros += 1
        if w.get("ultima_comunicacion"):
            alguno_comunico = True
        if w.get("en_linea"):
            est.en_linea += 1
        else:
            est.sin_comunicacion += 1
        alarmas = w.get("alarmas") or []
        if alarmas:
            est.con_alarma += 1
            est.alarmas += len(alarmas)
        try:
            revisado = datetime.fromisoformat(str(w.get("revisado")))
        except ValueError:
            continue
        if est.revisado is None or revisado > est.revisado:
            est.revisado = revisado
    est.activa = (
        alguno_comunico and est.revisado is not None and ahora - est.revisado <= VIGENCIA_REVISION
    )
    return est


def estado_cuadro(q: CuadroMando) -> tuple[str, str, list[str]]:
    """(comunicaciones, estado, alarmas) del cuadro según la telegestión."""
    w = _welight(q)
    alarmas = [str(a) for a in w.get("alarmas") or []]
    if not w.get("en_linea"):
        return "sin comunicación", "sin_comunicacion", alarmas
    return "en línea", ("alerta" if alarmas else "operativo"), alarmas


@dataclass
class ConsumoDia:
    fecha: date
    kwh: float
    horas: list[float]  # suma de todos los cuadros por hora local
    cuadros: int
    horas_encendido: float | None  # mediana de los cuadros
    mayores: list[tuple[str, float]]  # (código, kWh) de los cuadros que más consumen


async def consumo_ultimo_dia(db: AsyncSession) -> ConsumoDia | None:
    """Consumo de la telegestión del último día con datos (``alumbrado_energia_diaria``)."""
    fecha = (
        await db.execute(
            select(func.max(EnergiaCuadroDiaria.fecha)).where(EnergiaCuadroDiaria.kwh.is_not(None))
        )
    ).scalar()
    if fecha is None:
        return None
    filas = (
        (await db.execute(select(EnergiaCuadroDiaria).where(EnergiaCuadroDiaria.fecha == fecha)))
        .scalars()
        .all()
    )
    return resumir_consumo(fecha, list(filas))


def resumir_consumo(fecha: date, filas: list[EnergiaCuadroDiaria]) -> ConsumoDia | None:
    con_dato = [f for f in filas if f.kwh is not None]
    if not con_dato:
        return None
    n_horas = max(len(f.horas or []) for f in con_dato) or 24
    horas = [0.0] * n_horas
    for f in con_dato:
        for i, v in enumerate(f.horas or []):
            if v is not None:
                horas[i] += float(v)
    encendidos = sorted(float(f.horas_encendido) for f in con_dato if f.horas_encendido)
    mediana = encendidos[len(encendidos) // 2] if encendidos else None
    mayores = sorted(((f.cuadro_codigo, float(f.kwh or 0)) for f in con_dato), key=lambda x: -x[1])
    return ConsumoDia(
        fecha=fecha,
        kwh=round(sum(float(f.kwh or 0) for f in con_dato), 1),
        horas=[round(h, 2) for h in horas],
        cuadros=len(con_dato),
        horas_encendido=mediana,
        mayores=mayores[:6],
    )


async def alarmas_recientes(db: AsyncSession, dias: int = 7, limite: int = 6) -> list[Any]:
    """Últimos registros de alarmas y comunicaciones de la telegestión."""
    desde = datetime.now(UTC) - timedelta(days=dias)
    filas = await db.execute(
        select(RegistroVertical)
        .where(
            RegistroVertical.vertical == "alumbrado",
            RegistroVertical.origen == ORIGEN,
            RegistroVertical.tipo.in_(("alarma", "estado")),
            RegistroVertical.severidad.in_(("aviso", "critico")),
            RegistroVertical.momento >= desde,
        )
        .order_by(RegistroVertical.momento.desc())
        .limit(limite)
    )
    return list(filas.scalars().all())
