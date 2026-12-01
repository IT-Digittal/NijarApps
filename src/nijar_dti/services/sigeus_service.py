"""Servicio de la integración siGEUS (Distromel): RSU y limpieza viaria.

Encapsula la configuración y el cliente único del conector: comprobación de
sesión para el verificador y lectura de las recogidas de un día (eventos,
resumen de KPIs e inventario de contenedores vistos), siempre sin datos
personales del personal de la contrata.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from nijar_dti.config import Settings, get_settings
from nijar_dti.connectors.sigeus import (
    RECURSOS_ENTRADAS_NIJAR,
    RECURSOS_NIJAR,
    ClienteSigeus,
    ContenedorSigeus,
    EntradaPlanta,
    EventoRsu,
    contenedores_desde_eventos,
    resumen_recogidas,
)
from nijar_dti.connectors.sigeus_inventario import InventarioSigeus

_cliente: ClienteSigeus | None = None


def sigeus_configurado(settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    return bool(s.sigeus_base_url and s.sigeus_usuario and s.sigeus_password)


def _obtener_cliente() -> ClienteSigeus:
    global _cliente
    if _cliente is None:
        s = get_settings()
        _cliente = ClienteSigeus(
            usuario=s.sigeus_usuario,
            password=s.sigeus_password,
            base_url=s.sigeus_base_url,
            application_code=s.sigeus_application_code,
            customer_code=s.sigeus_customer_code,
            site_code=s.sigeus_site_code,
            timeout_seconds=s.sigeus_timeout_seconds,
        )
    return _cliente


async def comprobar_acceso() -> dict[str, Any]:
    """Inicia sesión y devuelve el perfil del usuario y los códigos de explotación.

    Lanza ``SigeusError`` (o ``SigeusRequiere2FAError``) si no se puede entrar.
    """
    cliente = _obtener_cliente()
    usuario = await cliente.usuario_actual()
    claims = cliente.claims_sesion()
    return {
        "usuario": usuario,
        "customer_code": claims.get("customercode"),
        "site_code": claims.get("sitecode"),
        "sesion_valida": await cliente.comprobar_sesion(),
    }


def recursos_configurados(settings: Settings | None = None) -> tuple[int, ...]:
    """Vehículos a consultar: ``SIGEUS_RECURSOS`` o los de Níjar por defecto."""
    s = settings or get_settings()
    ids = []
    for trozo in (s.sigeus_recursos or "").split(","):
        trozo = trozo.strip()
        if trozo.isdigit():
            ids.append(int(trozo))
    return tuple(ids) or RECURSOS_NIJAR


async def eventos_dia(dia: date) -> list[EventoRsu]:
    """Eventos de recogida y servicio de un día local."""
    return await _obtener_cliente().eventos_dia(dia, recursos_configurados())


def recursos_entradas(settings: Settings | None = None) -> tuple[int, ...]:
    """Vehículos de Plantas → Entradas: ``SIGEUS_RECURSOS`` o los del panel."""
    s = settings or get_settings()
    if (s.sigeus_recursos or "").strip():
        return recursos_configurados(s)
    return RECURSOS_ENTRADAS_NIJAR


async def entradas_dia(dia: date) -> list[EntradaPlanta]:
    """Descargas en planta de un día local (báscula de planta: toneladas reales)."""
    return await _obtener_cliente().entradas_dia(dia, recursos_entradas())


async def inventario_contenedores() -> InventarioSigeus:
    """Inventario de contenedores activos con su posición (API de la rejilla)."""
    from nijar_dti.connectors.sigeus_inventario import parsear_contenedores_api

    return parsear_contenedores_api(await _obtener_cliente().contenedores())


async def recogidas_dia(dia: date) -> dict[str, Any]:
    """Resumen del día y contenedores vistos, listos para la vertical Residuos."""
    eventos = await eventos_dia(dia)
    contenedores: dict[str, ContenedorSigeus] = contenedores_desde_eventos(eventos)
    return {
        "dia": dia.isoformat(),
        "resumen": resumen_recogidas(eventos),
        "contenedores": list(contenedores.values()),
    }
