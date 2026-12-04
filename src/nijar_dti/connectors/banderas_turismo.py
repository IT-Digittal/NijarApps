"""Estado de las banderas de playa publicado por la web de Turismo de Níjar.

Protección Civil actualiza el estado de cada playa desde una página privada del
WordPress de turismonijar.es, y la web lo publica como JSON público (sin
autenticación) en ``https://turismonijar.es/estado-de-las-banderas/``:

- ``states``: una entrada por playa con servicio de banderas (``title``,
  ``state`` = verde/amarilla/roja…, ``lat``/``lng``).
- ``servicio`` (``"si"``/``"no"``) y ``fechas_del_servicio_de_banderas``
  (p. ej. «Del 15 de junio al 15 de septiembre»): fuera de ese periodo el
  ``state`` de cada playa es el último que se puso, no el de hoy.
- ``last_modified`` (``AAAAMMDDhhmmss``, hora local) y ``notificacion`` (aviso
  general, con ``visualizacion`` = ``ocultar`` cuando no se muestra).

El JSON se escribe a mano en una plantilla y puede traer caracteres de control
dentro de los textos, así que se lee con ``strict=False``. Las funciones de
parseo son puras (testeables sin red).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from nijar_dti.connectors._errores import describir_error

ZONA_HORARIA = ZoneInfo("Europe/Madrid")
URL_POR_DEFECTO = "https://turismonijar.es/estado-de-las-banderas/"
# La web bloquea (403) el User-Agent genérico de httpx: nos identificamos.
USER_AGENT = "PlataformaDTI-Nijar/1.0 (+https://nijar.digittal.es)"

ESTADOS = {
    "verde": "verde",
    "green": "verde",
    "amarilla": "amarilla",
    "amarillo": "amarilla",
    "yellow": "amarilla",
    "roja": "roja",
    "rojo": "roja",
    "red": "roja",
    "sin bandera": "sin_bandera",
    "sin_bandera": "sin_bandera",
    "sinbandera": "sin_bandera",
}

_MESES = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}
_RE_PERIODO = re.compile(
    r"(\d{1,2})\s+de\s+([a-záéíóú]+)\s+al?\s+(?:día\s+)?(\d{1,2})\s+de\s+([a-záéíóú]+)",
    re.IGNORECASE,
)
_RE_HTML = re.compile(r"<[^>]+>")


class BanderasTurismoError(RuntimeError):
    """La web de Turismo no responde o su JSON no es el esperado."""


@dataclass(frozen=True)
class BanderaTurismo:
    nombre: str
    estado: str  # verde | amarilla | roja | sin_bandera | desconocido
    latitud: float
    longitud: float


@dataclass
class EstadoBanderas:
    banderas: list[BanderaTurismo] = field(default_factory=list)
    servicio: bool = True
    periodo: str | None = None
    # (mes, día) de inicio y fin del periodo de servicio, si se ha podido leer
    inicio: tuple[int, int] | None = None
    fin: tuple[int, int] | None = None
    actualizado_en: datetime | None = None
    aviso: str | None = None

    def en_servicio(self, hoy: date) -> bool:
        """Si las banderas de hoy son vigentes: hay servicio y estamos en su periodo."""
        if not self.servicio:
            return False
        if self.inicio is None or self.fin is None:
            return True
        actual = (hoy.month, hoy.day)
        if self.inicio <= self.fin:
            return self.inicio <= actual <= self.fin
        return actual >= self.inicio or actual <= self.fin  # periodo que cruza el año


def normalizar_estado(valor: Any) -> str:
    clave = " ".join(str(valor or "").strip().lower().replace("_", " ").split())
    return ESTADOS.get(clave, "desconocido")


def _texto(valor: Any) -> str:
    return " ".join(_RE_HTML.sub(" ", str(valor or "")).split())


def _coordenada(valor: Any) -> float | None:
    try:
        v = float(valor)
    except (TypeError, ValueError):
        return None
    return None if v == 0.0 else v


def leer_periodo(texto: str) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """«Del 15 de junio al 15 de septiembre» → ((6, 15), (9, 15))."""
    m = _RE_PERIODO.search(texto or "")
    if not m:
        return None
    mes_ini, mes_fin = _MESES.get(m.group(2).lower()), _MESES.get(m.group(4).lower())
    if mes_ini is None or mes_fin is None:
        return None
    return (mes_ini, int(m.group(1))), (mes_fin, int(m.group(3)))


def _fecha_modificacion(valor: Any) -> datetime | None:
    try:
        return datetime.strptime(str(valor), "%Y%m%d%H%M%S").replace(tzinfo=ZONA_HORARIA)
    except ValueError:
        return None


def parsear_estado_banderas(texto: str) -> EstadoBanderas:
    """Convierte el JSON de la web de Turismo. Lanza ``BanderasTurismoError`` si no lo es."""
    try:
        datos = json.loads(texto.lstrip("﻿"), strict=False)
    except ValueError as exc:
        raise BanderasTurismoError(f"La web de Turismo no devuelve JSON válido: {exc}") from exc
    if not isinstance(datos, dict) or not isinstance(datos.get("states"), list):
        raise BanderasTurismoError("El JSON de la web de Turismo no trae «states»")
    estado = EstadoBanderas(servicio=str(datos.get("servicio", "si")).strip().lower() != "no")
    periodo = _texto(datos.get("fechas_del_servicio_de_banderas"))
    if periodo:
        estado.periodo = periodo.split(":", 1)[-1].strip() if ":" in periodo else periodo
        if fechas := leer_periodo(periodo):
            estado.inicio, estado.fin = fechas
    estado.actualizado_en = _fecha_modificacion(datos.get("last_modified"))
    for aviso in datos.get("notificacion") or []:
        if not isinstance(aviso, dict):
            continue
        visible = str(aviso.get("visualizacion", "")).strip().lower() not in {"ocultar", "no", ""}
        if visible and (mensaje := _texto(aviso.get("message"))):
            estado.aviso = mensaje
            break
    for fila in datos["states"]:
        if not isinstance(fila, dict):
            continue
        lat, lon = _coordenada(fila.get("lat")), _coordenada(fila.get("lng"))
        nombre = _texto(fila.get("title"))
        if not nombre or lat is None or lon is None:
            continue
        estado.banderas.append(
            BanderaTurismo(
                nombre=nombre,
                estado=normalizar_estado(fila.get("state")),
                latitud=lat,
                longitud=lon,
            )
        )
    return estado


async def leer_estado_banderas(url: str = URL_POR_DEFECTO, timeout: float = 10) -> EstadoBanderas:
    """Descarga y parsea el estado de las banderas de la web de Turismo."""
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.get(
                url, headers={"Accept": "application/json", "User-Agent": USER_AGENT}
            )
            resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise BanderasTurismoError(
            f"Web de Turismo (banderas) no disponible: {describir_error(exc)}"
        ) from exc
    return parsear_estado_banderas(resp.text)
