"""Actividad de demostración: visitas de tótem, web/app y conversaciones del chatbot.

El seed genera esta actividad para enseñar los paneles en una instalación vacía.
En producción se mezcla con el uso real y falsea las cifras de Turismo, así que:

- ``generacion_permitida()``: en producción no se genera (``DEMO_ACTIVIDAD`` lo fuerza).
- ``contar()`` / ``purgar()``: localizan y borran solo las filas del seed, que se
  reconocen por las marcas que les pone ``data/seeds/demo_data.py`` (huellas de
  visitante fijas, canales de tótem de demostración y sesiones ``demo-session-``).
  Las filas reales nunca llevan esas marcas.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from sqlalchemy import ColumnElement, and_, delete, exists, func, not_, select
from sqlalchemy.ext.asyncio import AsyncSession

from nijar_dti.config import get_settings
from nijar_dti.models.faq import InteraccionChatbot
from nijar_dti.models.visita import TipoVisita, Visita

# Marcas del seed (deben coincidir con data/seeds/demo_data.py)
CANALES_TOTEM_DEMO = ("totem_rodalquilar", "totem_albaricoques")
TIPOS_WEB_DEMO = (
    TipoVisita.WEB_VISTA,
    TipoVisita.APP_VISTA,
    TipoVisita.WIFI_CONEXION,
    TipoVisita.PROXIMIDAD_BLE,
)
PREFIJO_SESION_DEMO = "demo-session-"


def _sha(texto: str) -> str:
    return hashlib.sha256(texto.encode()).hexdigest()


HUELLAS_TOTEM_DEMO = frozenset(_sha(f"visitor-{n}") for n in range(40))
HUELLAS_WEB_DEMO = frozenset(
    _sha(f"visitor-web-{n}")
    for n in (
        *range(0, 130),  # web
        *range(1000, 1080),  # app
        *range(2000, 2060),  # WiFi
        *range(3000, 3050),  # BLE
    )
)

CATEGORIAS = ("totem", "chatbot", "web")
NOMBRES = {
    "totem": "Visitas de tótem",
    "chatbot": "Conversaciones del chatbot",
    "web": "Visitas web, app, WiFi y BLE",
}


def generacion_permitida() -> bool:
    """Si el seed puede generar actividad de demostración (nunca en producción por defecto)."""
    s = get_settings()
    if s.demo_actividad is not None:
        return s.demo_actividad
    return not s.is_production


def condicion_totem_demo() -> ColumnElement[bool]:
    return and_(
        Visita.tipo == TipoVisita.INTERACCION_TOTEM,
        Visita.canal.in_(CANALES_TOTEM_DEMO),
        Visita.visitante_hash.in_(HUELLAS_TOTEM_DEMO),
    )


def condicion_web_demo() -> ColumnElement[bool]:
    return and_(Visita.tipo.in_(TIPOS_WEB_DEMO), Visita.visitante_hash.in_(HUELLAS_WEB_DEMO))


def condicion_chatbot_demo() -> ColumnElement[bool]:
    return InteraccionChatbot.sesion_id.startswith(PREFIJO_SESION_DEMO, autoescape=True)


@dataclass
class Recuento:
    categoria: str
    demo: int
    real: int

    @property
    def nombre(self) -> str:
        return NOMBRES[self.categoria]


async def contar(db: AsyncSession) -> list[Recuento]:
    """Filas de demostración y reales de cada categoría (para revisar antes de borrar)."""

    async def _n(modelo: type, cond: ColumnElement[bool]) -> int:
        consulta = select(func.count()).select_from(modelo).where(cond)
        return int((await db.execute(consulta)).scalar_one())

    totem = condicion_totem_demo()
    web = condicion_web_demo()
    chat = condicion_chatbot_demo()
    return [
        Recuento(
            "totem",
            await _n(Visita, totem),
            await _n(Visita, and_(Visita.tipo == TipoVisita.INTERACCION_TOTEM, not_(totem))),
        ),
        Recuento(
            "chatbot",
            await _n(InteraccionChatbot, chat),
            await _n(InteraccionChatbot, not_(chat)),
        ),
        Recuento(
            "web",
            await _n(Visita, web),
            await _n(Visita, and_(Visita.tipo.in_(TIPOS_WEB_DEMO), not_(web))),
        ),
    ]


async def purgar(db: AsyncSession, categorias: tuple[str, ...] = CATEGORIAS) -> dict[str, int]:
    """Borra la actividad de demostración de esas categorías. No hace commit."""
    desconocidas = set(categorias) - set(CATEGORIAS)
    if desconocidas:
        raise ValueError(f"Categorías desconocidas: {', '.join(sorted(desconocidas))}")
    borradas: dict[str, int] = {}
    if "totem" in categorias:
        r = await db.execute(delete(Visita).where(condicion_totem_demo()))
        borradas["totem"] = int(r.rowcount or 0)  # type: ignore[attr-defined]
    if "chatbot" in categorias:
        r = await db.execute(delete(InteraccionChatbot).where(condicion_chatbot_demo()))
        borradas["chatbot"] = int(r.rowcount or 0)  # type: ignore[attr-defined]
    if "web" in categorias:
        r = await db.execute(delete(Visita).where(condicion_web_demo()))
        borradas["web"] = int(r.rowcount or 0)  # type: ignore[attr-defined]
    return borradas


async def hay_actividad_demo(db: AsyncSession) -> bool:
    """Si quedan visitas de tótem o conversaciones del chatbot de demostración."""
    hay_visitas = (await db.execute(select(exists().where(condicion_totem_demo())))).scalar_one()
    hay_chat = (await db.execute(select(exists().where(condicion_chatbot_demo())))).scalar_one()
    return bool(hay_visitas or hay_chat)
