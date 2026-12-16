"""Recepción del telecontrol del agua: Aqualia envía lecturas y puntos.

Autenticación por clave exclusiva del emisor (cabecera ``X-API-Key``) y, si
se configura, solo desde sus IP de origen. Cada entorno (producción y pruebas)
tiene su propia clave. Especificación para el emisor:
``docs/integraciones/api-agua-telecontrol.md``.
"""

from __future__ import annotations

import hmac
from typing import Any

import structlog
from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from nijar_dti.config import get_settings
from nijar_dti.core.database import get_db
from nijar_dti.services import agua_telecontrol_service as svc

logger = structlog.get_logger(__name__)
router = APIRouter()

LONGITUD_MINIMA_CLAVE = 32
MAX_PUNTOS = 2000


def _entorno() -> str:
    return "produccion" if get_settings().app_env == "production" else "pruebas"


async def verificar_emisor(
    request: Request, x_api_key: str | None = Header(default=None, alias="X-API-Key")
) -> str:
    """Comprueba IP de origen y clave. Devuelve la IP del emisor."""
    s = get_settings()
    if len(s.agua_telecontrol_clave) < LONGITUD_MINIMA_CLAVE:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Recepción de telecontrol no configurada"
        )
    ip = svc.ip_cliente(
        request.client.host if request.client else None, request.headers.get("x-forwarded-for")
    )
    if not svc.ip_permitida(ip, svc.ips_permitidas(s.agua_telecontrol_ips)):
        logger.warning("agua_telecontrol_ip_rechazada", ip=ip)
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"IP de origen no autorizada: {ip}")
    if not x_api_key or not hmac.compare_digest(
        x_api_key.encode(), s.agua_telecontrol_clave.encode()
    ):
        logger.warning("agua_telecontrol_clave_rechazada", ip=ip)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Clave de acceso (X-API-Key) no válida")
    return ip or ""


def _lista(cuerpo: Any, clave: str, maximo: int) -> list[Any]:
    try:
        filas = svc.lista_del_lote(cuerpo, clave)
    except svc.LoteInvalidoError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    if len(filas) > maximo:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"Como máximo {maximo} elementos por envío (llegaron {len(filas)})",
        )
    return filas


@router.post("/lecturas", summary="Recibir un lote de lecturas del telecontrol")
async def recibir_lecturas(
    cuerpo: Any = Body(...),
    ip: str = Depends(verificar_emisor),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Lote ``{"lecturas": [...]}`` de 1 a ``AGUA_TELECONTROL_MAX_LECTURAS``.

    Las lecturas válidas se guardan aunque otras del lote sean incorrectas; las
    rechazadas vuelven con su índice y el motivo. Un reenvío no duplica nada.
    """
    filas = _lista(cuerpo, "lecturas", get_settings().agua_telecontrol_max_lecturas)
    validas, rechazos = svc.validar_lecturas(filas)
    resultado = await svc.guardar_lecturas(db, validas)
    desconocidos = await svc.codigos_desconocidos(db, {lec.punto for lec in validas})
    logger.info(
        "agua_telecontrol_lecturas",
        ip=ip,
        recibidas=len(filas),
        rechazadas=len(rechazos),
        **resultado,
    )
    return {
        "entorno": _entorno(),
        "recibidas": len(filas),
        "validas": len(validas),
        **resultado,
        "rechazadas": len(rechazos),
        "rechazos": rechazos[: svc.MAX_RECHAZOS_DETALLADOS],
        "puntos_sin_catalogo": desconocidos[:50],
    }


@router.put("/puntos", summary="Alta o actualización del catálogo de puntos")
async def recibir_puntos(
    cuerpo: Any = Body(...),
    ip: str = Depends(verificar_emisor),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Catálogo ``{"puntos": [...]}``: cada punto se da de alta o se actualiza por su código."""
    filas = _lista(cuerpo, "puntos", MAX_PUNTOS)
    validos, rechazos = svc.validar_puntos(filas)
    resultado = await svc.guardar_puntos(db, validos)
    logger.info(
        "agua_telecontrol_puntos",
        ip=ip,
        recibidos=len(filas),
        rechazados=len(rechazos),
        **resultado,
    )
    return {
        "entorno": _entorno(),
        "recibidos": len(filas),
        "validos": len(validos),
        **resultado,
        "rechazados": len(rechazos),
        "rechazos": rechazos[: svc.MAX_RECHAZOS_DETALLADOS],
    }


@router.get("/estado", summary="Comprobar la conexión y lo recibido")
async def estado(
    ip: str = Depends(verificar_emisor), db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    """Para que el emisor compruebe clave, IP y lo que ha llegado."""
    return {"entorno": _entorno(), "ip_origen": ip, **await svc.estado(db)}
