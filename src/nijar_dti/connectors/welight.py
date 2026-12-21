"""Cliente de solo lectura de la telegestión de alumbrado WeLight (SOL-X), Platform API v4.

WeLight es la plataforma de SOL-X con la que se telegestionan los cuadros de
mando del alumbrado de Níjar (dispositivos UCA). La API v4 se documenta en
``https://nijar.welightsolution.com/api/doc`` (Swagger 2.0, ``basePath``
``/api/v4``). Lo que usa la plataforma:

- ``GET /organization/`` → organizaciones visibles con la clave (solo id y nombre).
- ``GET /control/`` → última comunicación de cada cuadro (PANEL) y circuito
  (CIRCUIT) con el servidor de WeLight; no contacta con los equipos.
- ``GET /energy/`` → energía activa y reactiva de **ayer** (hora de la
  organización) de cada cuadro con equipo, total del día y desglose horario.
- ``GET /alarms/events/`` → alarmas que saltan (``set``) o se resuelven
  (``cleared``) en la última ventana cerrada de su límite de uso (5 min sin
  límite): llamada una vez por ventana devuelve cada evento exactamente una vez.
- ``GET /alarm/``, ``GET /alarmkind/`` → alarmas y tipos de alarma.
- ``GET /issue/`` → averías (mantenimiento correctivo).
- ``GET /inventory/``, ``GET /asset/`` → inventario y árbol de activos.
- ``GET /vars/{id}/``, ``GET /last-data/{id}/``, ``GET /metrics/{id}/`` → magnitudes.
- ``GET /invoicing/{id}/``, ``GET /theoretical-invoicing/{id}/`` → facturación
  real y teórica de un cuadro entre dos fechas (series diaria y anual).

Detalles de la API:

- Autenticación: cabecera ``Authorization: ApiKey {usuario}:{clave}``.
- Paginación: siempre 100 elementos por página (``limit`` se ignora); se
  avanza con ``offset`` hasta ``meta.total_count`` o mientras haya ``meta.next``.
- Límites de uso por organización en ventanas fijas alineadas al reloj UTC.
  Las respuestas llevan ``X-RateLimit-Limit``/``-Remaining``/``-Reset`` y, en
  periodo de prueba, ``X-RateLimit-Mode: test`` (se cuentan pero no se aplican).
  Al superarlos: ``429`` con ``Retry-After`` (segundos).

**Solo lectura**: este cliente únicamente hace ``GET``; nunca llama a las
operaciones que actúan sobre el alumbrado (``PUT /control/{id}/`` fuerza el
modo de un cuadro o punto de luz) ni a las de configuración de alarmas. La
clave que se pide a SOL-X es además de tipo «Read only» (``403`` a cualquier
escritura). Tampoco se llama a ``/user/`` (datos personales del personal) y de
las alarmas y averías se descartan el usuario y el operario.

Credenciales en ``WELIGHT_USUARIO`` / ``WELIGHT_API_KEY``; nunca se versionan.
"""

from __future__ import annotations

import asyncio
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, tzinfo
from datetime import time as dtime
from typing import Any

import httpx

from nijar_dti.connectors._errores import describir_error

POR_PAGINA = 100  # la API devuelve siempre 100 elementos por página
MAX_PAGINAS = 300  # tope de seguridad (≈ 30.000 elementos)
MAX_ESPERA_SEGUNDOS = 120  # espera máxima tras un 429 antes de reintentar

TIPOS_ACTIVO = ("GROUP", "PANEL", "CIRCUIT", "LIGHTPOINT", "IOT DEVICE")


class WeLightError(Exception):
    """Fallo al consultar la API de WeLight (red, respuesta inesperada…)."""


class WeLightAccesoError(WeLightError):
    """Credenciales rechazadas (401) o permiso insuficiente (403)."""


class WeLightLimiteError(WeLightError):
    """Límite de uso superado (429) también tras esperar ``Retry-After``."""


@dataclass
class LimiteUso:
    """Cabeceras ``X-RateLimit-*`` de la última respuesta (``None`` = no venían)."""

    limite: int | None = None
    restantes: int | None = None
    reinicio: int | None = None  # fin de la ventana (epoch, segundos)
    modo: str | None = None  # "test" mientras el límite no se aplica

    @classmethod
    def de_cabeceras(cls, cab: httpx.Headers) -> LimiteUso:
        return cls(
            limite=_entero(cab.get("X-RateLimit-Limit")),
            restantes=_entero(cab.get("X-RateLimit-Remaining")),
            reinicio=_entero(cab.get("X-RateLimit-Reset")),
            modo=cab.get("X-RateLimit-Mode"),
        )

    @property
    def presente(self) -> bool:
        return self.limite is not None or self.modo is not None


# --------------------------------------------------------------- modelos -----
@dataclass
class Organizacion:
    id: int
    nombre: str


@dataclass
class ComunicacionCuadro:
    """Última comunicación de un cuadro (PANEL) o circuito (CIRCUIT)."""

    id: int
    nombre: str
    tipo: str
    dispositivo: str | None
    ultima: datetime | None  # None = nunca ha comunicado

    def minutos_sin_comunicar(self, ahora: datetime | None = None) -> float | None:
        if self.ultima is None:
            return None
        return ((ahora or datetime.now(UTC)) - self.ultima).total_seconds() / 60

    def en_linea(self, umbral_min: float = 30, ahora: datetime | None = None) -> bool:
        m = self.minutos_sin_comunicar(ahora)
        return m is not None and m <= umbral_min


@dataclass
class EnergiaHora:
    inicio: datetime
    kwh: float | None
    kvarh: float | None


@dataclass
class EnergiaCuadro:
    """Energía de ayer de un cuadro (``id`` = ``reference_id`` del inventario)."""

    id: int
    nombre: str
    dispositivo: str | None
    kwh: float | None
    kvarh: float | None
    horas: list[EnergiaHora] = field(default_factory=list)


@dataclass
class EnergiaDia:
    fecha: str | None  # AAAA-MM-DD (ayer en la zona horaria de la organización)
    zona_horaria: str | None
    cuadros: list[EnergiaCuadro] = field(default_factory=list)

    @property
    def kwh_total(self) -> float:
        return round(sum(c.kwh or 0 for c in self.cuadros), 3)


@dataclass
class EventoAlarma:
    evento: str  # "set" (salta) | "cleared" (se resuelve)
    momento: datetime | None
    tipo: str | None
    setup_id: int | None
    alias: str | None
    activo_id: int | None
    activo_nombre: str | None
    activada: datetime | None
    resuelta: datetime | None


@dataclass
class VentanaEventos:
    inicio: datetime | None
    fin: datetime | None  # no incluido
    segundos: int | None
    eventos: list[EventoAlarma] = field(default_factory=list)


@dataclass
class Alarma:
    """Alarma de WeLight sin el usuario asociado (dato personal, se descarta)."""

    id: int
    alias: str | None
    tipo: str | None
    familia: str | None  # UCA, PTP, IOT, CBS
    activo_id: int | None
    activo_nombre: str | None
    activo_tipo: str | None
    activada: datetime | None
    resuelta: datetime | None
    vista: bool

    @property
    def activa(self) -> bool:
        return self.resuelta is None


@dataclass
class Averia:
    """Avería (mantenimiento correctivo) sin el operario (dato personal, se descarta)."""

    id: int
    numero: int | None
    creada: datetime | None
    descripcion: str | None
    estado: int | None
    tipo: int | None
    origen: int | None
    latitud: float | None
    longitud: float | None
    elementos_afectados: int | None
    cerrada: datetime | None
    horas: float | None


# ---------------------------------------------------------------- parseo -----
def _entero(v: Any) -> int | None:
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _real(v: Any) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _texto(v: Any) -> str | None:
    if v is None:
        return None
    t = str(v).strip()
    return t or None


def fecha(v: Any) -> datetime | None:
    """ISO 8601 (``2026-11-19T09:41:57.128Z``, ``…+01:00``) → ``datetime`` con zona.

    Sin zona se interpreta como UTC (la API trabaja en UTC salvo que indique offset).
    """
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def normalizar_nombre(nombre: str | None) -> str:
    """Clave para cruzar nombres de cuadro: mayúsculas, sin tildes ni signos.

    ``"San Isidro - CM 022"`` y ``"SAN ISIDRO-CM-022"`` → ``"SAN ISIDRO CM 022"``.
    """
    t = unicodedata.normalize("NFKD", nombre or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).upper()
    return " ".join("".join(c if c.isalnum() else " " for c in t).split())


def parsear_organizacion(o: dict[str, Any]) -> Organizacion:
    # Solo id y nombre: los datos de contacto (persona, teléfono, correo) no se usan.
    return Organizacion(id=int(o["id"]), nombre=str(o.get("name") or "").strip())


def parsear_comunicacion(o: dict[str, Any]) -> ComunicacionCuadro:
    return ComunicacionCuadro(
        id=int(o["id"]),
        nombre=str(o.get("name") or "").strip(),
        tipo=str(o.get("type") or "").upper(),
        dispositivo=_texto(o.get("endpoint_id")),
        ultima=fecha(o.get("last_communication")),
    )


def parsear_energia(datos: dict[str, Any], objetos: list[dict[str, Any]]) -> EnergiaDia:
    cuadros = []
    for o in objetos:
        horas = [
            EnergiaHora(inicio=ini, kwh=_real(h.get("energy")), kvarh=_real(h.get("renergy")))
            for h in o.get("hourly") or []
            if (ini := fecha(h.get("start"))) is not None
        ]
        cuadros.append(
            EnergiaCuadro(
                id=int(o["id"]),
                nombre=str(o.get("name") or "").strip(),
                dispositivo=_texto(o.get("endpoint_id")),
                kwh=_real(o.get("energy")),
                kvarh=_real(o.get("renergy")),
                horas=horas,
            )
        )
    return EnergiaDia(
        fecha=_texto(datos.get("date")), zona_horaria=_texto(datos.get("timezone")), cuadros=cuadros
    )


def parsear_evento(o: dict[str, Any]) -> EventoAlarma:
    return EventoAlarma(
        evento=str(o.get("event") or "").lower(),
        momento=fecha(o.get("at")),
        tipo=_texto(o.get("kind")),
        setup_id=_entero(o.get("setup_id")),
        alias=_texto(o.get("setup_alias")),
        activo_id=_entero(o.get("asset_id")),
        activo_nombre=_texto(o.get("asset_name")),
        activada=fecha(o.get("set")),
        resuelta=fecha(o.get("cleared")),
    )


def parsear_ventana(datos: dict[str, Any], objetos: list[dict[str, Any]]) -> VentanaEventos:
    v = datos.get("window") or {}
    return VentanaEventos(
        inicio=fecha(v.get("start")),
        fin=fecha(v.get("end")),
        segundos=_entero(v.get("seconds")),
        eventos=[parsear_evento(o) for o in objetos],
    )


def parsear_alarma(o: dict[str, Any]) -> Alarma:
    tipo = o.get("kind") or {}
    activo = o.get("asset") or {}
    return Alarma(
        id=int(o["id"]),
        alias=_texto(o.get("alias")),
        tipo=_texto(tipo.get("title")) if isinstance(tipo, dict) else None,
        familia=_texto(tipo.get("family")) if isinstance(tipo, dict) else None,
        activo_id=_entero(activo.get("id")) if isinstance(activo, dict) else None,
        activo_nombre=_texto(activo.get("name")) if isinstance(activo, dict) else None,
        activo_tipo=_texto(activo.get("type")) if isinstance(activo, dict) else None,
        activada=fecha(o.get("set")),
        resuelta=fecha(o.get("cleared")),
        vista=bool(o.get("acked")),
    )


def parsear_averia(o: dict[str, Any]) -> Averia:
    # resolution__operator (nombre del operario) se descarta.
    return Averia(
        id=int(o["id"]),
        numero=_entero(o.get("_issue_number")),
        creada=fecha(o.get("creation_date")),
        descripcion=_texto(o.get("description")),
        estado=_entero(o.get("status")),
        tipo=_entero(o.get("type")),
        origen=_entero(o.get("origin")),
        latitud=_real(o.get("lat")),
        longitud=_real(o.get("lng")),
        elementos_afectados=_entero(o.get("resolution__affected_elements")),
        cerrada=fecha(o.get("resolution__close_date")),
        horas=_real(o.get("resolution__hours_incurred")),
    )


def parsear_metricas(datos: dict[str, Any]) -> dict[str, list[tuple[int, float]]]:
    """``{"Ene": [{"columns": ["time","value"], "values": [[ms, v], ...]}], "range": ...}``."""
    salida: dict[str, list[tuple[int, float]]] = {}
    for clave, serie in datos.items():
        if clave == "range" or not isinstance(serie, list):
            continue
        puntos: list[tuple[int, float]] = []
        for bloque in serie:
            if not isinstance(bloque, dict):
                continue
            for par in bloque.get("values") or []:
                if isinstance(par, list | tuple) and len(par) >= 2 and par[0] is not None:
                    valor = _real(par[1])
                    if valor is not None:
                        puntos.append((int(par[0]), valor))
        salida[clave] = sorted(puntos)
    return salida


MAX_SALTO_KWH = 5000.0  # salto del contador entre dos lecturas por encima del cual es un error
UMBRAL_ENCENDIDO = 0.15  # fracción del máximo horario a partir de la cual el cuadro está encendido


def horas_del_dia(dia: date, zona: tzinfo) -> list[datetime]:
    """Inicio (UTC) de cada hora local del día: 24, o 23/25 en los cambios de hora."""
    inicio = datetime.combine(dia, dtime(0), zona).astimezone(UTC)
    fin = datetime.combine(dia + timedelta(days=1), dtime(0), zona).astimezone(UTC)
    horas = []
    h = inicio
    while h < fin:
        horas.append(h)
        h += timedelta(hours=1)
    return horas


def energia_por_dia(
    contador: list[tuple[int, float]], zona: tzinfo
) -> dict[date, tuple[float, list[float | None]]]:
    """Consumo de cada día local y de cada una de sus horas a partir del contador acumulado.

    ``contador`` = lecturas (ms, kWh) del contador de energía (``Ene``), que
    crece siempre. Cada incremento se asigna a la hora de la lectura posterior
    (si el equipo dejó de enviar, el consumo del hueco cae en la primera hora con
    dato, igual que ``/energy/``). Los descensos (contador reiniciado) y los
    saltos imposibles se descartan.
    """
    por_hora: dict[datetime, float] = {}
    previo: tuple[int, float] | None = None
    for ms, valor in sorted(contador):
        if previo is not None:
            salto = valor - previo[1]
            if 0 <= salto <= MAX_SALTO_KWH:
                momento = datetime.fromtimestamp(ms / 1000, UTC)
                hora = momento.replace(minute=0, second=0, microsecond=0)
                por_hora[hora] = por_hora.get(hora, 0.0) + salto
        previo = (ms, valor)
    dias = sorted({h.astimezone(zona).date() for h in por_hora})
    salida: dict[date, tuple[float, list[float | None]]] = {}
    for dia in dias:
        horas: list[float | None] = []
        for h in horas_del_dia(dia, zona):
            v = por_hora.get(h)
            horas.append(round(v, 3) if v is not None else None)
        salida[dia] = (round(sum(v or 0 for v in horas), 3), horas)
    return salida


def horas_encendido(horas: list[float | None]) -> float | None:
    """Horas con consumo apreciable (> 15 % de la hora de más consumo del día)."""
    valores = [v for v in horas if v is not None]
    if not valores or max(valores) <= 0:
        return None
    umbral = max(valores) * UMBRAL_ENCENDIDO
    return float(sum(1 for v in valores if v > umbral))


@dataclass
class Facturacion:
    """Facturación de un activo: importes por día (hora de Madrid) y por año."""

    diaria: dict[date, float] = field(default_factory=dict)
    anual: dict[int, float] = field(default_factory=dict)

    @property
    def total(self) -> float:
        return round(sum(self.diaria.values()), 2)


def _momento_ts(v: Any) -> datetime | None:
    """Marca de tiempo en segundos o milisegundos (la especificación no lo fija)."""
    n = _real(v)
    if n is None:
        return None
    return datetime.fromtimestamp(n / 1000 if n > 1e11 else n, UTC)


def parsear_facturacion(datos: Any, zona: tzinfo) -> Facturacion:
    """``[{"daily": [[ts, importe], ...], "yearly": [[ts, importe], ...]}]``.

    ``/theoretical-invoicing/`` envuelve la misma lista en ``{"cost": [...]}``.
    Si varios elementos traen el mismo día se suman (p. ej., varios conceptos).
    """
    if isinstance(datos, dict):
        datos = datos.get("cost") if "cost" in datos else [datos]
    salida = Facturacion()
    for bloque in datos if isinstance(datos, list) else []:
        if not isinstance(bloque, dict):
            continue
        for clave, destino in (("daily", "diaria"), ("yearly", "anual")):
            for par in bloque.get(clave) or []:
                if not (isinstance(par, list | tuple) and len(par) >= 2):
                    continue
                momento, importe = _momento_ts(par[0]), _real(par[1])
                if momento is None or importe is None:
                    continue
                local = momento.astimezone(zona)
                if destino == "diaria":
                    d = local.date()
                    salida.diaria[d] = round(salida.diaria.get(d, 0.0) + importe, 4)
                else:
                    salida.anual[local.year] = round(salida.anual.get(local.year, 0.0) + importe, 4)
    return salida


def claves_inventario(objetos: list[dict[str, Any]]) -> dict[str, int]:
    """Nombres de las propiedades (``data[].key``) del inventario y en cuántas filas salen."""
    cuenta: dict[str, int] = {}
    for o in objetos:
        for celda in o.get("data") or []:
            if isinstance(celda, dict) and celda.get("key"):
                k = str(celda["key"])
                cuenta[k] = cuenta.get(k, 0) + 1
    return dict(sorted(cuenta.items(), key=lambda kv: (-kv[1], kv[0])))


# --------------------------------------------------------------- cliente -----
Esperar = Callable[[float], Awaitable[None]]


class ClienteWeLight:
    """Cliente asíncrono de solo lectura de la API v4 de WeLight."""

    def __init__(
        self,
        base_url: str,
        usuario: str,
        api_key: str,
        *,
        timeout: float = 20,
        transport: httpx.AsyncBaseTransport | None = None,
        esperar: Esperar = asyncio.sleep,
        max_paginas: int = MAX_PAGINAS,
    ) -> None:
        if not (usuario and api_key):
            raise WeLightError("Faltan WELIGHT_USUARIO / WELIGHT_API_KEY")
        self.base_url = base_url.rstrip("/") + "/"
        self._cabeceras = {
            "Authorization": f"ApiKey {usuario}:{api_key}",
            "Accept": "application/json",
            "User-Agent": "PlataformaDTI-Nijar/1.0 (solo lectura)",
        }
        self._timeout = timeout
        self._transport = transport
        self._esperar = esperar
        self.max_paginas = max_paginas
        self.limite = LimiteUso()
        self.llamadas = 0

    def _http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            headers=self._cabeceras,
            timeout=self._timeout,
            transport=self._transport,
            follow_redirects=False,
        )

    async def _get(
        self, http: httpx.AsyncClient, ruta: str, params: dict[str, Any] | None = None
    ) -> Any:
        """``GET`` con un reintento tras ``429`` (esperando ``Retry-After``)."""
        limpios = {k: v for k, v in (params or {}).items() if v is not None}
        for intento in range(2):
            self.llamadas += 1
            try:
                r = await http.get(ruta.lstrip("/"), params=limpios)
            except httpx.HTTPError as exc:
                raise WeLightError(f"{ruta}: {describir_error(exc)}") from exc
            lim = LimiteUso.de_cabeceras(r.headers)
            if lim.presente:
                self.limite = lim
            if r.status_code == 429 and intento == 0:
                espera = min(_entero(r.headers.get("Retry-After")) or 60, MAX_ESPERA_SEGUNDOS)
                await self._esperar(max(espera, 1))
                continue
            if r.status_code == 429:
                raise WeLightLimiteError(f"{ruta}: límite de uso superado (429)")
            if r.status_code in (401, 403):
                raise WeLightAccesoError(
                    f"{ruta}: acceso denegado ({r.status_code}) — revisar usuario, clave y rol"
                )
            if r.is_redirect:
                # Sin clave válida la web redirige al formulario de inicio de sesión.
                raise WeLightAccesoError(f"{ruta}: redirige a {r.headers.get('location')}")
            if r.status_code >= 400:
                raise WeLightError(f"{ruta}: HTTP {r.status_code} {r.text[:200]}")
            try:
                return r.json()
            except ValueError as exc:
                raise WeLightError(f"{ruta}: la respuesta no es JSON") from exc
        raise WeLightLimiteError(f"{ruta}: límite de uso superado (429)")  # pragma: no cover

    async def obtener(self, ruta: str, params: dict[str, Any] | None = None) -> Any:
        async with self._http() as http:
            return await self._get(http, ruta, params)

    async def paginar(
        self, ruta: str, params: dict[str, Any] | None = None, *, max_paginas: int | None = None
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Recorre todas las páginas. Devuelve (primera respuesta, todos los ``objects``)."""
        tope = max_paginas or self.max_paginas
        objetos: list[dict[str, Any]] = []
        primera: dict[str, Any] = {}
        offset = 0
        async with self._http() as http:
            for pagina in range(tope):
                datos = await self._get(http, ruta, {**(params or {}), "offset": offset or None})
                if not isinstance(datos, dict):
                    raise WeLightError(f"{ruta}: respuesta inesperada ({type(datos).__name__})")
                if pagina == 0:
                    primera = datos
                lote = datos.get("objects") or []
                objetos.extend(lote)
                meta = datos.get("meta") or {}
                total = _entero(meta.get("total_count"))
                if (
                    not lote
                    or not meta.get("next")
                    or (total is not None and len(objetos) >= total)
                ):
                    return primera, objetos
                offset += len(lote)
        if max_paginas:
            return primera, objetos  # consulta limitada a propósito (p. ej. verificación)
        raise WeLightError(f"{ruta}: más de {tope} páginas; revisar la paginación")

    # ------------------------------------------------------------ consultas --
    async def organizaciones(self) -> list[Organizacion]:
        _, objs = await self.paginar("organization/")
        return [parsear_organizacion(o) for o in objs]

    async def comunicaciones(self, org_id: int | None = None) -> list[ComunicacionCuadro]:
        _, objs = await self.paginar("control/", {"org_id": org_id})
        return [parsear_comunicacion(o) for o in objs]

    async def energia_ayer(self, org_id: int | None = None) -> EnergiaDia:
        primera, objs = await self.paginar("energy/", {"org_id": org_id})
        return parsear_energia(primera, objs)

    async def eventos_alarmas(self, org_id: int) -> VentanaEventos:
        primera, objs = await self.paginar("alarms/events/", {"org_id": org_id})
        return parsear_ventana(primera, objs)

    async def alarmas(self, org_id: int, *, max_paginas: int | None = None) -> list[Alarma]:
        _, objs = await self.paginar("alarm/", {"org_id": org_id}, max_paginas=max_paginas)
        return [parsear_alarma(o) for o in objs]

    async def tipos_alarma(self, org_id: int) -> list[dict[str, Any]]:
        _, objs = await self.paginar("alarmkind/", {"org_id": org_id})
        return [
            {"id": o.get("id"), "titulo": o.get("title"), "familia": o.get("family")} for o in objs
        ]

    async def averias(self, org_id: int, *, max_paginas: int | None = None) -> list[Averia]:
        _, objs = await self.paginar("issue/", {"org_id": org_id}, max_paginas=max_paginas)
        return [parsear_averia(o) for o in objs]

    async def inventario(
        self, org_id: int, *, max_paginas: int | None = None
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        return await self.paginar("inventory/", {"org_id": org_id}, max_paginas=max_paginas)

    async def variables(self, activo_id: int) -> dict[str, Any]:
        datos = await self.obtener(f"vars/{int(activo_id)}/")
        return datos if isinstance(datos, dict) else {}

    async def metricas(
        self,
        activo_id: int,
        magnitudes: list[str],
        *,
        fecha: str | None = None,
        desde_ts: int | None = None,
        hasta_ts: int | None = None,
    ) -> dict[str, list[tuple[int, float]]]:
        """Series en bruto (``/metrics/``): ``{magnitud: [(ms, valor), ...]}``. Máximo 1 semana."""
        datos = await self.obtener(
            f"metrics/{int(activo_id)}/",
            {
                "magnitude": ",".join(magnitudes),
                "date": fecha,
                "start_ts": desde_ts,
                "end_ts": hasta_ts,
            },
        )
        return parsear_metricas(datos if isinstance(datos, dict) else {})

    async def facturacion(
        self, activo_id: int, desde_ts: int, hasta_ts: int, *, teorica: bool = False
    ) -> Any:
        """Facturación real (``/invoicing/``) o teórica (``/theoretical-invoicing/``), en bruto."""
        ruta = "theoretical-invoicing" if teorica else "invoicing"
        return await self.obtener(
            f"{ruta}/{int(activo_id)}/", {"start_ts": int(desde_ts), "end_ts": int(hasta_ts)}
        )

    async def ultimo_dato(self, activo_id: int) -> dict[str, Any]:
        datos = await self.obtener(f"last-data/{int(activo_id)}/")
        return datos if isinstance(datos, dict) else {}

    # Consultas de diagnóstico (solo para el verificador, en bruto): árbol de activos,
    # estado real de un cuadro, datos de un activo y configuración de alarmas (solo GET).
    async def activos(self, org_id: int) -> Any:
        return await self.obtener("asset/", {"org_id": org_id})

    async def estado_control(self, activo_id: int) -> Any:
        return await self.obtener(f"control/{int(activo_id)}/")

    async def datos_activo(self, activo_id: int, params: dict[str, Any] | None = None) -> Any:
        return await self.obtener(f"data/{int(activo_id)}/", params)

    async def configuracion_alarmas(self, org_id: int) -> Any:
        return await self.obtener("alarmsetup/", {"org_id": org_id})


def estructura(datos: Any) -> dict[str, Any]:
    """Forma de una respuesta sin sus valores: tipo, claves y nº de elementos.

    Para el verificador: describe endpoints cuyo formato aún no conocemos sin
    copiar ningún valor (la configuración de alarmas puede llevar destinatarios).
    """
    r: dict[str, Any] = {"tipo": type(datos).__name__}
    lista: Any = None
    if isinstance(datos, dict):
        r["claves"] = sorted(str(k) for k in datos)[:30]
        lista = datos.get("objects")
        total = (
            _entero((datos.get("meta") or {}).get("total_count"))
            if isinstance(datos.get("meta"), dict)
            else None
        )
        if total is not None:
            r["total"] = total
    elif isinstance(datos, list):
        lista = datos
    if isinstance(lista, list):
        r["elementos"] = len(lista)
        primero = next((e for e in lista if isinstance(e, dict)), None)
        if primero is not None:
            r["claves_elemento"] = sorted(str(k) for k in primero)[:30]
    return r


def ultimo_total(primera: dict[str, Any]) -> int | None:
    """``meta.total_count`` de una respuesta paginada."""
    return _entero((primera.get("meta") or {}).get("total_count"))


def resumen_comunicaciones(
    cuadros: list[ComunicacionCuadro], ahora: datetime | None = None
) -> dict[str, int]:
    """Cuántos cuadros/circuitos comunicaron en la última hora, en 24 h, antes o nunca."""
    ahora = ahora or datetime.now(UTC)
    r = {"total": len(cuadros), "ultima_hora": 0, "ultimas_24h": 0, "antes": 0, "nunca": 0}
    for c in cuadros:
        if c.ultima is None:
            r["nunca"] += 1
        elif ahora - c.ultima <= timedelta(hours=1):
            r["ultima_hora"] += 1
        elif ahora - c.ultima <= timedelta(hours=24):
            r["ultimas_24h"] += 1
        else:
            r["antes"] += 1
    return r
