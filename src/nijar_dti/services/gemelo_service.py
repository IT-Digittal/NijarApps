"""Servicio del gemelo digital: lectura de verticales externas (ThingsBoard).

Agrega y cachea (TTL corto en memoria) los datos de la plataforma IoT
municipal para no repercutir cada visita del panel en la plataforma origen.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, date, datetime
from typing import Any

from nijar_dti.config import Settings, get_settings
from nijar_dti.connectors.banderas_turismo import (
    ZONA_HORARIA as ZONA_MADRID,
)
from nijar_dti.connectors.banderas_turismo import (
    BanderasTurismoError,
    EstadoBanderas,
    leer_estado_banderas,
)
from nijar_dti.connectors.bettair import ClienteBettair, parsear_estaciones, resumen_estaciones
from nijar_dti.connectors.openmeteo import ClienteOpenMeteo
from nijar_dti.connectors.thingsboard import (
    CLAVES_AFORO_PARQUE,
    ClienteThingsBoard,
    ThingsBoardError,
    parsear_aforo_parque,
    parsear_bandera,
)
from nijar_dti.schemas.gemelo import (
    AforoParqueOut,
    BanderaPlayaOut,
    BanderasPlayasOut,
    EstacionAireOut,
    EstacionesAireOut,
    EstadoGemelo,
    MeteoActualOut,
    ResumenAireOut,
)
from nijar_dti.services.sigeus_service import sigeus_configurado

_TTL_SEGUNDOS = 60
_cache: dict[str, tuple[float, Any]] = {}
_cliente: ClienteThingsBoard | None = None
_cliente_bettair: ClienteBettair | None = None
_cliente_openmeteo: ClienteOpenMeteo | None = None

ACTIVO_AFORO_PARQUE = "parque_cabo_de_gata"
TIPO_BANDERAS = "Bandera playas"


def thingsboard_configurado(settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    return bool(s.thingsboard_base_url and s.thingsboard_usuario and s.thingsboard_password)


def bettair_configurado(settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    return bool(s.bettair_client_id and s.bettair_client_secret)


def estado_gemelo() -> EstadoGemelo:
    return EstadoGemelo(
        thingsboard_configurado=thingsboard_configurado(),
        bettair_configurado=bettair_configurado(),
        openmeteo_disponible=True,
        sigeus_configurado=sigeus_configurado(),
    )


def _obtener_cliente_openmeteo() -> ClienteOpenMeteo:
    global _cliente_openmeteo
    if _cliente_openmeteo is None:
        s = get_settings()
        _cliente_openmeteo = ClienteOpenMeteo(s.openmeteo_base_url, s.openmeteo_timeout_seconds)
    return _cliente_openmeteo


async def meteo_actual(lat: float | None = None, lon: float | None = None) -> MeteoActualOut:
    """Meteorología pública (Open-Meteo). Público: lo muestra el tótem.

    Si se pasan ``lat``/``lon`` (p. ej. la ubicación del tótem) se usan esas
    coordenadas; si no, las de la configuración (Níjar). La caché es por
    coordenada para que cada tótem muestre el tiempo de su ubicación.
    """
    s = get_settings()
    latitud = lat if lat is not None else s.openmeteo_latitud
    longitud = lon if lon is not None else s.openmeteo_longitud
    clave = f"meteo:{round(latitud, 3)},{round(longitud, 3)}"
    if (hit := _cacheado(clave)) is not None:
        return hit
    datos = await _obtener_cliente_openmeteo().actual(latitud, longitud, s.openmeteo_dias_prevision)
    resultado = MeteoActualOut(**datos)
    _cache[clave] = (time.monotonic(), resultado)
    return resultado


def _obtener_cliente() -> ClienteThingsBoard:
    global _cliente
    if _cliente is None:
        s = get_settings()
        _cliente = ClienteThingsBoard(
            s.thingsboard_base_url,
            s.thingsboard_usuario,
            s.thingsboard_password,
            s.thingsboard_timeout_seconds,
            s.thingsboard_pausa_tras_fallo_seconds,
        )
    return _cliente


def _cacheado(clave: str) -> Any | None:
    entrada = _cache.get(clave)
    if entrada and time.monotonic() - entrada[0] < _TTL_SEGUNDOS:
        return entrada[1]
    return None


def _obtener_cliente_bettair() -> ClienteBettair:
    global _cliente_bettair
    if _cliente_bettair is None:
        s = get_settings()
        _cliente_bettair = ClienteBettair(
            s.bettair_client_id,
            s.bettair_client_secret,
            s.bettair_base_url,
            s.bettair_timeout_seconds,
        )
    return _cliente_bettair


async def estaciones_aire() -> EstacionesAireOut:
    if (hit := _cacheado("aire")) is not None:
        return hit
    entidades = await _obtener_cliente_bettair().entidades()
    estaciones = [EstacionAireOut(**e) for e in parsear_estaciones(entidades)]
    resultado = EstacionesAireOut(
        obtenido_en=datetime.now(UTC), total=len(estaciones), estaciones=estaciones
    )
    _cache["aire"] = (time.monotonic(), resultado)
    return resultado


async def resumen_aire() -> ResumenAireOut:
    """Agregado municipal (público: lo muestra el tótem sin autenticación)."""
    datos = await estaciones_aire()
    agregado = resumen_estaciones([e.model_dump() for e in datos.estaciones])
    return ResumenAireOut(obtenido_en=datetime.now(UTC), **agregado)


class BanderasNoDisponiblesError(RuntimeError):
    """Ninguna fuente de banderas responde (web de Turismo ni ThingsBoard)."""


def banderas_turismo_configurado(settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    return bool(s.banderas_turismo_url)


def banderas_configuradas(settings: Settings | None = None) -> bool:
    return banderas_turismo_configurado(settings) or thingsboard_configurado(settings)


# Las banderas son públicas (las pide el tótem): una sola consulta a la vez aunque
# lleguen muchas peticiones con la caché caducada, y un fallo también se recuerda
# 60 s para no tener a nadie esperando a una fuente caída.
_cerrojo_banderas = asyncio.Lock()
_fallo_banderas: tuple[float, str] | None = None


async def banderas_playas() -> BanderasPlayasOut:
    if (hit := _cacheado("banderas")) is not None:
        return hit
    async with _cerrojo_banderas:
        if (hit := _cacheado("banderas")) is not None:
            return hit
        global _fallo_banderas
        if _fallo_banderas and time.monotonic() - _fallo_banderas[0] < _TTL_SEGUNDOS:
            raise BanderasNoDisponiblesError(_fallo_banderas[1])
        try:
            resultado = await _consultar_banderas()
        except BanderasNoDisponiblesError as exc:
            _fallo_banderas = (time.monotonic(), str(exc))
            raise
        _fallo_banderas = None
        _cache["banderas"] = (time.monotonic(), resultado)
        return resultado


async def _consultar_banderas() -> BanderasPlayasOut:
    """Web de Turismo (la actualiza Protección Civil) y, si falla, ThingsBoard."""
    fallos: list[str] = []
    if banderas_turismo_configurado():
        try:
            return await _banderas_turismo()
        except BanderasTurismoError as exc:
            fallos.append(str(exc))
    if thingsboard_configurado():
        try:
            return await _banderas_thingsboard()
        except ThingsBoardError as exc:
            fallos.append(str(exc))
    raise BanderasNoDisponiblesError(" · ".join(fallos) or "Sin fuente de banderas configurada")


async def _banderas_turismo(hoy: date | None = None) -> BanderasPlayasOut:
    s = get_settings()
    estado = await leer_estado_banderas(s.banderas_turismo_url)
    return componer_banderas_turismo(estado, hoy or datetime.now(ZONA_MADRID).date())


def componer_banderas_turismo(estado: EstadoBanderas, hoy: date) -> BanderasPlayasOut:
    """Fuera del periodo del servicio ninguna bandera es la de hoy: cada playa sale
    como ``fuera_de_temporada`` (con la última en ``estado_ultimo``) para que ni el
    tótem ni los paneles la muestren como vigente."""
    vigente = estado.en_servicio(hoy)
    banderas = [
        BanderaPlayaOut(
            nombre=b.nombre,
            estado=b.estado if vigente else "fuera_de_temporada",
            estado_ultimo=None if vigente else b.estado,
            latitud=b.latitud,
            longitud=b.longitud,
        )
        for b in estado.banderas
    ]
    return BanderasPlayasOut(
        fuente="turismonijar",
        obtenido_en=datetime.now(UTC),
        total=len(banderas),
        banderas=banderas,
        en_servicio=vigente,
        periodo_servicio=estado.periodo,
        actualizado_en=estado.actualizado_en,
        aviso=estado.aviso if vigente else None,
    )


async def _banderas_thingsboard() -> BanderasPlayasOut:
    tb = _obtener_cliente()
    dispositivos = await tb.dispositivos(TIPO_BANDERAS)
    atributos = await asyncio.gather(*(tb.atributos("DEVICE", d["id"]["id"]) for d in dispositivos))
    banderas = [
        BanderaPlayaOut(**b)
        for d, a in zip(dispositivos, atributos, strict=True)
        if (b := parsear_bandera(d, a)) is not None
    ]
    return BanderasPlayasOut(obtenido_en=datetime.now(UTC), total=len(banderas), banderas=banderas)


async def aforo_parque() -> AforoParqueOut:
    if (hit := _cacheado("aforo")) is not None:
        return hit
    tb = _obtener_cliente()
    activos = await tb.activos()
    activo = next((a for a in activos if a.get("name") == ACTIVO_AFORO_PARQUE), None)
    valores: dict[str, Any] = {}
    if activo is not None:
        telemetria = await tb.telemetria_actual("ASSET", activo["id"]["id"], CLAVES_AFORO_PARQUE)
        valores = parsear_aforo_parque(telemetria)
    ts_ms = valores.get("ts_ms")
    resultado = AforoParqueOut(
        obtenido_en=datetime.now(UTC),
        medido_en=datetime.fromtimestamp(ts_ms / 1000, tz=UTC) if ts_ms else None,
        aforo_actual=valores.get("aforo_parque"),
        entradas_hoy=valores.get("entradas_parque"),
        salidas_hoy=valores.get("salidas_parque"),
        total_vehiculos=valores.get("total_parque"),
        total_motorizados=valores.get("total_motorizados"),
        total_no_motorizados=valores.get("total_no_motorizados"),
        total_personas=valores.get("total_personas"),
    )
    _cache["aforo"] = (time.monotonic(), resultado)
    return resultado
