"""Cliente de solo lectura de siGEUS (Plataforma Distromel) — RSU y limpieza viaria.

siGEUS es el sistema de gestión de servicios urbanos que usa la contrata de
residuos y limpieza viaria del municipio (contenedores, puntos de recogida,
recogidas por fracción, lavados, papeleras, órdenes de trabajo, flotas y
recursos). Panel web en https://web.sigeus.net; backend REST (.NET) en
https://api.sigeus.net.

Lo que aquí se implementa procede de la configuración pública del panel
(``assets/config/environment.config.json``) y de su bundle Angular, sin
credenciales:

- ``POST api/session/login`` con ``{username, password, applicationCode,
  customerCode, siteCode}`` → ``{token, ...}`` (JWT). ``customerCode`` y
  ``siteCode`` valen ``-1`` para que el servidor asigne los del usuario; si la
  cuenta tiene varias explotaciones se fijan por configuración.
- ``POST api/session/loginOtp`` con ``{username, otp, ...}`` para cuentas con
  segundo factor (no automatizable: pedir al cliente un usuario técnico sin 2FA).
- ``GET Api/Session/RenewToken`` → ``{isAuthenticated, token}``.
- ``GET Api/Session/checkAuthAsync`` y ``GET api/session/user/current``.
- Toda petición autenticada lleva ``Authorization: Bearer <token>`` y las
  cabeceras ``customerCode`` / ``siteCode``, que el panel toma de las
  reclamaciones ``customercode`` / ``sitecode`` del propio JWT.

Endpoints de negocio capturados del panel (pantalla RSU → Recogidas):

- ``POST api/rsu/events/GetListAsync`` con un filtro ``{dateFrom, dateTo,
  incidenceGroups, resourceIds, ...}`` → lista de eventos del día: una fila por
  levantamiento de contenedor (grupo 201, «Recogida pesaje / RFID») y por hito
  de servicio de cada vehículo (grupo 207: inicio/fin de servicio y comida).
  Cada fila trae el contenedor (tag RFID, tipo, capacidad, zona, dirección),
  el punto de recogida con coordenadas, la fracción, el peso y las rutas.

- ``POST api/Cmn/LandfillInputs/GetListAsync?dateFrom=…&dateTo=…&garbageId=undefined
  &landfillId=undefined`` con la lista de vehículos como cuerpo → descargas de
  los camiones en planta (pantalla Plantas → Entradas): planta, residuo, código
  LER, **kg pesados en la báscula de la planta** (``weight``), kg y número de
  levantamientos de la ruta y desviación. Es el dato real de toneladas: las
  pesadas en ruta de los eventos son parciales.

Las filas incluyen el nombre del personal (``personalResources`` /
``staffResource``): el parseo lo descarta y nunca se guarda ni se muestra.

Credenciales en ``SIGEUS_USUARIO`` / ``SIGEUS_PASSWORD``; nunca se versionan.
"""

from __future__ import annotations

import base64
import json
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from datetime import time as dtime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from nijar_dti.connectors._errores import describir_error

RUTA_LOGIN = "api/session/login"
RUTA_LOGIN_OTP = "api/session/loginOtp"
RUTA_LOGOUT = "api/session/logout"
RUTA_RENOVAR = "Api/Session/RenewToken"
RUTA_COMPROBAR = "Api/Session/checkAuthAsync"
RUTA_USUARIO_ACTUAL = "api/session/user/current"
RUTA_EVENTOS_RSU = "api/rsu/events/GetListAsync"
RUTA_ENTRADAS_PLANTA = "api/Cmn/LandfillInputs/GetListAsync"
RUTA_CONTENEDORES = "api/cnt/containers/GetListFilteredAsync"
# Filtro de la rejilla R.S.U. → Elementos → Contenedores sin filtros: todos los activos.
PARAMS_CONTENEDORES: dict[str, str] = {
    "containerTypeId": "0",
    "garbageId": "0",
    "active": "true",
    "code": "",
    "tag": "",
    "containerData1Id": "0",
    "containerData2Id": "0",
    "containerData3Id": "0",
    "areaId": "0",
    "provinceId": "undefined",
    "municipalityId": "undefined",
    "addressId": "undefined",
    "volumetricFilter": "0",
    "startDate": "",
    "endDate": "",
    "isDoor2Door": "null",
    "isVolumetric": "false",
    "isLock": "false",
    "containerProperty": "",
    "containerPropertyValue": "",
}

ZONA_HORARIA = ZoneInfo("Europe/Madrid")

# Grupos de incidencia que pide el panel en la pantalla de recogidas.
GRUPO_RECOGIDA = 201  # Recogida pesaje / RFID (un levantamiento de contenedor)
GRUPO_SERVICIO = 207  # Hitos del servicio (inicio/fin de jornada y de comida)
GRUPOS_EVENTOS_PANEL: tuple[int, ...] = (201, 210, 207)
TIPO_PESADA_NEGATIVA = 99
TIPOS_SERVICIO: dict[int, str] = {
    203: "inicio_servicio",
    204: "fin_servicio",
    211: "inicio_comida",
    212: "fin_comida",
}

# Vehículos (``resourceId``) de la explotación de Níjar que envía el panel.
# No son secretos; se pueden sustituir con SIGEUS_RECURSOS.
RECURSOS_NIJAR: tuple[int, ...] = (
    59,
    68,
    12,
    11,
    13,
    14,
    4,
    8,
    2,
    9,
    3,
    7,
    10,
    42,
    37,
    40,
    39,
    5,
    6,
    38,
)

# Vehículos que envía el panel en la pantalla Plantas → Entradas (incluye 46–49).
RECURSOS_ENTRADAS_NIJAR: tuple[int, ...] = (
    59, 68, 12, 11, 46, 47, 48, 49, 13, 14, 4, 8, 2, 9, 3, 7, 10, 42, 37, 40, 39, 5, 6, 38,
)  # fmt: skip

# Fracciones: por ``garbageId`` del catálogo de tipos y, de respaldo, por nombre.
FRACCION_POR_GARBAGE_ID: dict[int, str] = {
    1: "envases",
    2: "papel",
    3: "vidrio",
    4: "resto",
    11: "organica",
}
FRACCION_POR_NOMBRE: dict[str, str] = {
    "ENVASES": "envases",
    "PAPEL": "papel",
    "VIDRIO": "vidrio",
    "RESTO": "resto",
    "ORGANICA": "organica",
    "ORGÁNICA": "organica",
}
ASOCIACION_POR_CODIGO: dict[int, str] = {1: "tag", 2: "gps"}

# Margen de seguridad antes de la caducidad declarada en el JWT (``exp``).
MARGEN_CADUCIDAD_SEGUNDOS = 60
# Vida asumida cuando el token no trae ``exp``: renovamos cada 20 min.
VIDA_POR_DEFECTO_SEGUNDOS = 20 * 60


class SigeusError(RuntimeError):
    """Error de comunicación o autenticación con siGEUS."""


class SigeusRequiere2FAError(SigeusError):
    """La cuenta exige un código OTP: no se puede automatizar el login."""


# --------------------------- Parseo puro (sin red) ---------------------------


def decodificar_claims(token: str) -> dict[str, Any]:
    """Reclamaciones del payload de un JWT **sin verificar la firma**.

    Solo se usa para leer ``customercode`` / ``sitecode`` / ``exp`` del token
    que el propio siGEUS nos ha emitido (igual que hace su panel). Devuelve
    ``{}`` si el token no tiene forma de JWT o el payload no es JSON.
    """
    partes = token.split(".")
    if len(partes) != 3:
        return {}
    payload = partes[1].replace("-", "+").replace("_", "/")
    payload += "=" * (-len(payload) % 4)
    try:
        datos = json.loads(base64.b64decode(payload).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {}
    return datos if isinstance(datos, dict) else {}


def _entero(valor: Any) -> int | None:
    try:
        return int(float(valor))
    except (TypeError, ValueError):
        return None


def construir_cuerpo_login(
    usuario: str,
    password: str,
    application_code: str,
    customer_code: int = -1,
    site_code: int = -1,
) -> dict[str, Any]:
    """Cuerpo exacto que envía el panel a ``api/session/login``."""
    return {
        "customerCode": customer_code,
        "siteCode": site_code,
        "username": usuario,
        "password": password,
        "applicationCode": application_code,
    }


def parsear_respuesta_login(datos: Any) -> str:
    """Extrae el token de la respuesta del login.

    Lanza ``SigeusRequiere2FAError`` si el servidor pide un OTP (la respuesta
    no trae token y marca el segundo factor) y ``SigeusError`` si no hay token.
    """
    if not isinstance(datos, dict):
        raise SigeusError("Respuesta de login inesperada (no es un objeto JSON)")
    token = datos.get("token")
    if isinstance(token, str) and token:
        return token
    marcas_2fa = ("requiresOtp", "requires2FA", "twoFactorRequired", "otpRequired")
    codigo, mensaje = parsear_error_backend(datos)
    if any(bool(datos.get(m)) for m in marcas_2fa) or _es_error_2fa(codigo):
        raise SigeusRequiere2FAError(
            "La cuenta de siGEUS exige segundo factor (OTP); solicitar usuario técnico sin 2FA"
        )
    detalle = mensaje or "credenciales rechazadas"
    if codigo:
        detalle = f"{detalle} [{codigo}]"
    raise SigeusError(f"Login en siGEUS sin token: {detalle}")


def parsear_error_backend(datos: Any) -> tuple[str | None, str | None]:
    """Código y mensaje del formato de error de validación del backend.

    siGEUS responde 400 con ``{"errors": [{"errorCode": "error.code.login.credentials",
    "errorMessage": "...", ...}], "exceptionType": "ValidationError"}``. Devuelve
    ``(codigo, mensaje)`` del primer error, o ``(None, None)`` si no encaja.
    """
    if not isinstance(datos, dict):
        return None, None
    errores = datos.get("errors")
    if isinstance(errores, list) and errores and isinstance(errores[0], dict):
        primero = errores[0]
        codigo = primero.get("errorCode")
        mensaje = primero.get("errorMessage")
        return (str(codigo) if codigo else None, str(mensaje) if mensaje else None)
    mensaje = datos.get("message") or datos.get("errorMessage") or datos.get("error")
    return None, (str(mensaje) if mensaje else None)


def _es_error_2fa(codigo: str | None) -> bool:
    return bool(codigo) and any(m in str(codigo).lower() for m in ("otp", "2fa", "twofactor"))


def cabeceras_autenticadas(
    token: str, customer_code: int | None = None, site_code: int | None = None
) -> dict[str, str]:
    """Cabeceras que espera el backend en cada llamada autenticada.

    ``customerCode`` / ``siteCode`` se toman de las reclamaciones del JWT
    (``customercode`` / ``sitecode``) salvo que se fuercen por configuración.
    """
    claims = decodificar_claims(token)
    cc = customer_code if customer_code is not None else _entero(claims.get("customercode"))
    sc = site_code if site_code is not None else _entero(claims.get("sitecode"))
    cabeceras = {"Authorization": f"Bearer {token}"}
    if cc is not None:
        cabeceras["customerCode"] = str(cc)
    if sc is not None:
        cabeceras["siteCode"] = str(sc)
    return cabeceras


def caducidad_token(token: str, ahora: float | None = None) -> float:
    """Instante (``time.time()``) hasta el que consideramos válido el token.

    Usa ``exp`` del JWT menos un margen; sin ``exp`` asume la vida por defecto.
    """
    ahora = time.time() if ahora is None else ahora
    exp = _entero(decodificar_claims(token).get("exp"))
    if exp is None:
        return ahora + VIDA_POR_DEFECTO_SEGUNDOS
    return max(float(exp) - MARGEN_CADUCIDAD_SEGUNDOS, ahora)


# ---------------------- Eventos de recogida (parseo puro) ----------------------


def rango_dia(dia: date, zona: ZoneInfo = ZONA_HORARIA) -> tuple[datetime, datetime]:
    """Inicio y fin (inclusive, al segundo) de un día local, en UTC, como el panel."""
    inicio = datetime.combine(dia, dtime.min, tzinfo=zona).astimezone(UTC)
    fin = datetime.combine(dia + timedelta(days=1), dtime.min, tzinfo=zona).astimezone(UTC)
    return inicio, fin - timedelta(seconds=1)


def _iso_utc(instante: datetime) -> str:
    if instante.tzinfo is None:
        instante = instante.replace(tzinfo=ZONA_HORARIA)
    return instante.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def construir_filtro_eventos(
    desde: datetime,
    hasta: datetime,
    resource_ids: list[int] | tuple[int, ...] = RECURSOS_NIJAR,
    grupos: list[int] | tuple[int, ...] = GRUPOS_EVENTOS_PANEL,
) -> dict[str, Any]:
    """Cuerpo exacto que envía el panel a ``api/rsu/events/GetListAsync``."""
    return {
        "dateFrom": _iso_utc(desde),
        "dateTo": _iso_utc(hasta),
        "areaId": 0,
        "colPointCode": 0,
        "containerCode": "",
        "containerTypeId": 0,
        "data1Id": 0,
        "data2Id": 0,
        "data3Id": 0,
        "garbageId": 0,
        "incidenceGroups": list(grupos),
        "isDoor2Door": None,
        "resourceIds": list(resource_ids),
    }


def _texto(valor: Any) -> str:
    return " ".join(str(valor).split()) if valor not in (None, "") else ""


def _flotante(valor: Any) -> float | None:
    try:
        return float(valor)
    except (TypeError, ValueError):
        return None


def _coordenada(valor: Any) -> float | None:
    """siGEUS usa 0.0 como «sin posición»."""
    v = _flotante(valor)
    return None if v is None or v == 0.0 else v


def _fecha_local(valor: Any) -> datetime | None:
    """``fullDate`` viene en hora local sin zona (``2026-11-30T04:42:06``)."""
    if not isinstance(valor, str) or not valor:
        return None
    try:
        dt = datetime.fromisoformat(valor)
    except ValueError:
        return None
    return dt.replace(tzinfo=ZONA_HORARIA) if dt.tzinfo is None else dt.astimezone(ZONA_HORARIA)


def fraccion_de(garbage_id: Any, nombre: Any = "") -> str | None:
    """Fracción normalizada (``resto``, ``papel``...) a partir del id o del nombre."""
    gid = _entero(garbage_id)
    if gid in FRACCION_POR_GARBAGE_ID:
        return FRACCION_POR_GARBAGE_ID[gid]
    clave = _texto(nombre).rstrip(".").upper()
    return FRACCION_POR_NOMBRE.get(clave)


def separar_vehiculo(recurso: Any) -> tuple[str, str]:
    """``"2051 LSJ (IVECO  S WAY 360)"`` → ``("2051 LSJ", "IVECO S WAY 360")``."""
    texto = _texto(recurso)
    if "(" in texto and texto.endswith(")"):
        matricula, _, modelo = texto.partition("(")
        return matricula.strip(), modelo[:-1].strip()
    return texto, ""


def _rutas(valor: Any) -> list[str]:
    return [r for r in (_texto(x) for x in str(valor or "").split(";")) if r]


@dataclass(frozen=True)
class EventoRsu:
    """Evento de la pantalla de recogidas, sin datos personales."""

    evento_id: int
    fecha: datetime | None
    grupo: int
    tipo: int
    tipo_descripcion: str
    vehiculo_id: int | None
    matricula: str
    modelo_vehiculo: str
    tipo_vehiculo: str
    latitud: float | None
    longitud: float | None
    fraccion: str | None
    peso_kg: float
    llenado_pct: float
    contenedor_id: int | None
    contenedor_codigo: str
    contenedor_tipo: str
    contenedor_capacidad_l: int | None
    punto_recogida_id: int | None
    punto_latitud: float | None
    punto_longitud: float | None
    punto_tipo: str
    zona: str
    nucleo: str
    direccion: str
    municipio: str
    ruta: str
    frecuencia: str
    rutas_planificadas: tuple[str, ...] = field(default_factory=tuple)
    asociacion: str = "ninguna"

    @property
    def es_recogida(self) -> bool:
        return self.grupo == GRUPO_RECOGIDA

    @property
    def pesada_negativa(self) -> bool:
        return self.es_recogida and self.tipo == TIPO_PESADA_NEGATIVA

    @property
    def hito_servicio(self) -> str | None:
        return TIPOS_SERVICIO.get(self.tipo) if self.grupo == GRUPO_SERVICIO else None


def parsear_evento(fila: Any) -> EventoRsu | None:
    """Convierte una fila de ``GetListAsync`` en ``EventoRsu``.

    Descarta ``personalResources`` (nombres del personal). Devuelve ``None`` si
    la fila no es un objeto o no trae ``eventId``.
    """
    if not isinstance(fila, dict):
        return None
    evento_id = _entero(fila.get("eventId"))
    if evento_id is None:
        return None
    matricula, modelo = separar_vehiculo(fila.get("resource"))
    contenedor_id = _entero(fila.get("containerId")) or None
    codigo = _texto(fila.get("containerCode")) or (_texto(fila.get("tag")) if contenedor_id else "")
    capacidad = _entero(fila.get("containerTypeCapacity")) or None
    punto_id = _entero(fila.get("collectionPointId")) or None
    peso = _flotante(fila.get("weight")) or 0.0
    return EventoRsu(
        evento_id=evento_id,
        fecha=_fecha_local(fila.get("fullDate")),
        grupo=_entero(fila.get("incidenceGroup")) or 0,
        tipo=_entero(fila.get("incidenceType")) or 0,
        tipo_descripcion=_texto(fila.get("incidenceTypeDescription"))
        or _texto(fila.get("incidenceGroupDescription")),
        vehiculo_id=_entero(fila.get("resourceId")),
        matricula=matricula,
        modelo_vehiculo=modelo,
        tipo_vehiculo=_texto(fila.get("resourceType")),
        latitud=_coordenada(fila.get("latitude")),
        longitud=_coordenada(fila.get("longitude")),
        fraccion=fraccion_de(fila.get("garbageId"), fila.get("garbage")),
        peso_kg=max(peso, 0.0),
        llenado_pct=max(_flotante(fila.get("fillPercent")) or 0.0, 0.0),
        contenedor_id=contenedor_id,
        contenedor_codigo=codigo,
        contenedor_tipo=_texto(fila.get("containerType")),
        contenedor_capacidad_l=capacidad,
        punto_recogida_id=punto_id,
        punto_latitud=_coordenada(fila.get("collectionPointLatitude")),
        punto_longitud=_coordenada(fila.get("collectionPointLongitude")),
        punto_tipo=_texto(fila.get("collectionPointType")),
        zona=_texto(fila.get("containerArea")),
        nucleo=_texto(fila.get("urbanAreaSig")),
        direccion=_texto(fila.get("containerAddress")) or _texto(fila.get("address")),
        municipio=_texto(fila.get("containerMunicipality")) or _texto(fila.get("municipality")),
        ruta=_texto(fila.get("data1")),
        frecuencia=_texto(fila.get("data2")),
        rutas_planificadas=tuple(_rutas(fila.get("route"))),
        asociacion=ASOCIACION_POR_CODIGO.get(_entero(fila.get("observationsCode")) or 0, "ninguna"),
    )


def parsear_eventos(datos: Any) -> list[EventoRsu]:
    """Lista de eventos válidos ordenada por fecha (las filas sin fecha, al final)."""
    filas = datos if isinstance(datos, list) else []
    eventos = [e for e in (parsear_evento(f) for f in filas) if e is not None]
    tope = datetime.max.replace(tzinfo=ZONA_HORARIA)
    return sorted(eventos, key=lambda e: (e.fecha or tope, e.evento_id))


def resumen_recogidas(eventos: list[EventoRsu]) -> dict[str, Any]:
    """KPIs del día a partir de los eventos (equivale a la cabecera del panel)."""
    recogidas = [e for e in eventos if e.es_recogida]
    por_fraccion: Counter[str] = Counter(e.fraccion or "desconocida" for e in recogidas)
    kg_por_fraccion: defaultdict[str, float] = defaultdict(float)
    for e in recogidas:
        kg_por_fraccion[e.fraccion or "desconocida"] += e.peso_kg
    contenedores = {e.contenedor_codigo for e in recogidas if e.contenedor_codigo}

    vehiculos: dict[int, dict[str, Any]] = {}
    for e in eventos:
        if e.vehiculo_id is None:
            continue
        v = vehiculos.setdefault(
            e.vehiculo_id,
            {
                "vehiculo_id": e.vehiculo_id,
                "matricula": e.matricula,
                "tipo": e.tipo_vehiculo,
                "recogidas": 0,
                "kg": 0.0,
                "inicio": None,
                "fin": None,
            },
        )
        if e.es_recogida:
            v["recogidas"] += 1
            v["kg"] += e.peso_kg
        if e.fecha is not None:
            if e.hito_servicio == "inicio_servicio" and v["inicio"] is None:
                v["inicio"] = e.fecha
            if e.hito_servicio == "fin_servicio":
                v["fin"] = e.fecha

    return {
        "eventos": len(eventos),
        "recogidas": len(recogidas),
        "contenedores_distintos": len(contenedores),
        "kg_total": round(sum(e.peso_kg for e in recogidas), 1),
        "recogidas_pesadas": sum(1 for e in recogidas if e.peso_kg > 0),
        "pesadas_negativas": sum(1 for e in recogidas if e.pesada_negativa),
        "sin_asociar": sum(1 for e in recogidas if not e.contenedor_codigo),
        "por_asociacion": dict(Counter(e.asociacion for e in recogidas)),
        "por_fraccion": dict(por_fraccion),
        "kg_por_fraccion": {k: round(v, 1) for k, v in kg_por_fraccion.items()},
        "por_zona": dict(Counter(e.zona or "sin zona" for e in recogidas)),
        "por_ruta": dict(Counter(e.ruta or "sin ruta" for e in recogidas)),
        "vehiculos": sorted(vehiculos.values(), key=lambda v: -v["recogidas"]),
    }


@dataclass
class ContenedorSigeus:
    """Contenedor deducido de los eventos (con su última posición conocida)."""

    codigo: str
    contenedor_id: int | None
    fraccion: str | None
    tipo: str
    capacidad_l: int | None
    zona: str
    direccion: str
    latitud: float | None
    longitud: float | None
    ruta: str
    ultima_recogida: datetime | None
    ultimo_llenado_pct: float | None
    recogidas: int = 0


def contenedores_desde_eventos(eventos: list[EventoRsu]) -> dict[str, ContenedorSigeus]:
    """Inventario de contenedores visto en los eventos, por código (tag RFID).

    La posición es la del punto de recogida (fija) y, si falta, la del GPS del
    vehículo al levantarlo. Gana siempre el evento más reciente.
    """
    resultado: dict[str, ContenedorSigeus] = {}
    for e in eventos:
        if not e.es_recogida or not e.contenedor_codigo:
            continue
        lat = e.punto_latitud if e.punto_latitud is not None else e.latitud
        lon = e.punto_longitud if e.punto_longitud is not None else e.longitud
        previo = resultado.get(e.contenedor_codigo)
        recogidas = (previo.recogidas if previo else 0) + 1
        if previo and previo.ultima_recogida and e.fecha and e.fecha < previo.ultima_recogida:
            previo.recogidas = recogidas
            continue
        resultado[e.contenedor_codigo] = ContenedorSigeus(
            codigo=e.contenedor_codigo,
            contenedor_id=e.contenedor_id,
            fraccion=e.fraccion,
            tipo=e.contenedor_tipo,
            capacidad_l=e.contenedor_capacidad_l,
            zona=e.zona or e.nucleo,
            direccion=e.direccion,
            latitud=lat,
            longitud=lon,
            ruta=e.ruta,
            ultima_recogida=e.fecha,
            ultimo_llenado_pct=e.llenado_pct if e.peso_kg > 0 else None,
            recogidas=recogidas,
        )
    return resultado


# ---------------------- Entradas en planta (parseo puro) ----------------------


def construir_params_entradas(desde: datetime, hasta: datetime) -> dict[str, str]:
    """Parámetros de consulta exactos que envía el panel a ``LandfillInputs``."""
    return {
        "dateFrom": _iso_utc(desde),
        "dateTo": _iso_utc(hasta),
        "garbageId": "undefined",
        "landfillId": "undefined",
    }


@dataclass(frozen=True)
class EntradaPlanta:
    """Descarga de un camión en planta (Plantas → Entradas), sin datos personales."""

    entrada_id: int
    inicio: datetime | None
    fin: datetime | None  # momento de la descarga: el día de la entrada es el de ``fin``
    vehiculo_id: int | None
    matricula: str
    tipo_vehiculo: str
    fraccion: str | None
    residuo: str
    ler: str
    planta_id: int | None
    planta: str
    planta_municipio: str
    kg_planta: float
    kg_ruta: float
    levantamientos: int
    ruta: str
    ruta_codigo: str
    desviacion_pct: float | None


def parsear_entrada(fila: Any) -> EntradaPlanta | None:
    """Convierte una fila de ``LandfillInputs`` en ``EntradaPlanta``.

    Descarta ``staffResource`` (nombre del personal). ``None`` si la fila no
    es un objeto o no trae ``id``.
    """
    if not isinstance(fila, dict):
        return None
    entrada_id = _entero(fila.get("id"))
    if entrada_id is None:
        return None
    matricula = _texto(fila.get("resourceRegistration"))
    if not matricula:
        matricula, _ = separar_vehiculo(fila.get("equipmentResource"))
    residuo = _texto(fila.get("garbage"))
    return EntradaPlanta(
        entrada_id=entrada_id,
        inicio=_fecha_local(fila.get("startDate")),
        fin=_fecha_local(fila.get("endDate")),
        vehiculo_id=_entero(fila.get("equipmentResourceId")),
        matricula=matricula,
        tipo_vehiculo=_texto(fila.get("resourceType")),
        fraccion=fraccion_de(fila.get("garbageId"), residuo),
        residuo=residuo,
        ler=_texto(fila.get("ler")),
        planta_id=_entero(fila.get("landfillId")),
        planta=_texto(fila.get("landfillName")) or _texto(fila.get("landfillDescription")),
        planta_municipio=_texto(fila.get("municipality")),
        kg_planta=max(_flotante(fila.get("weight")) or 0.0, 0.0),
        kg_ruta=max(_flotante(fila.get("pickupsWeight")) or 0.0, 0.0),
        levantamientos=max(_entero(fila.get("pickupsNumber")) or 0, 0),
        ruta=_texto(fila.get("routeName")),
        ruta_codigo=_texto(fila.get("routeCode")),
        desviacion_pct=_flotante(fila.get("weightDetourPercent")),
    )


def parsear_entradas(datos: Any) -> list[EntradaPlanta]:
    """Entradas válidas ordenadas por momento de descarga."""
    filas = datos if isinstance(datos, list) else []
    entradas = [e for e in (parsear_entrada(f) for f in filas) if e is not None]
    tope = datetime.max.replace(tzinfo=ZONA_HORARIA)
    return sorted(entradas, key=lambda e: (e.fin or tope, e.entrada_id))


def resumen_entradas(entradas: list[EntradaPlanta]) -> dict[str, Any]:
    """Kg descargados en planta: total y por fracción, planta y vehículo."""
    kg_fr: defaultdict[str, float] = defaultdict(float)
    kg_planta: defaultdict[str, float] = defaultdict(float)
    kg_veh: defaultdict[str, float] = defaultdict(float)
    for e in entradas:
        kg_fr[e.fraccion or "otros"] += e.kg_planta
        kg_planta[e.planta or "sin planta"] += e.kg_planta
        kg_veh[e.matricula or "sin vehículo"] += e.kg_planta
    return {
        "descargas": len(entradas),
        "kg_planta": round(sum(e.kg_planta for e in entradas), 1),
        "kg_por_fraccion": {k: round(v, 1) for k, v in kg_fr.items()},
        "kg_por_planta": {k: round(v, 1) for k, v in kg_planta.items()},
        "kg_por_vehiculo": {k: round(v, 1) for k, v in kg_veh.items()},
    }


# ------------------------------- Cliente REST -------------------------------


class ClienteSigeus:
    """Cliente REST mínimo (login + sesión cacheada + ``get``/``post`` genéricos)."""

    def __init__(
        self,
        usuario: str,
        password: str,
        base_url: str = "https://api.sigeus.net",
        application_code: str = "0005",
        customer_code: int = -1,
        site_code: int = -1,
        timeout_seconds: int = 12,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._usuario = usuario
        self._password = password
        self._application_code = application_code
        # -1 = «los del usuario»; si se fijan (>= 0) se envían también en cabecera.
        self._customer_code = customer_code
        self._site_code = site_code
        self._timeout = timeout_seconds
        self._token: str | None = None
        self._token_caduca = 0.0

    # ----------------------------------------------------------------- sesión
    def _url(self, ruta: str) -> str:
        return f"{self._base}/{ruta.lstrip('/')}"

    def _cabeceras(self, token: str) -> dict[str, str]:
        return cabeceras_autenticadas(
            token,
            self._customer_code if self._customer_code >= 0 else None,
            self._site_code if self._site_code >= 0 else None,
        )

    def _guardar_token(self, token: str) -> str:
        self._token = token
        self._token_caduca = caducidad_token(token)
        return token

    async def _login(self, client: httpx.AsyncClient) -> str:
        cuerpo = construir_cuerpo_login(
            self._usuario,
            self._password,
            self._application_code,
            self._customer_code,
            self._site_code,
        )
        try:
            resp = await client.post(self._url(RUTA_LOGIN), json=cuerpo)
        except httpx.HTTPError as exc:
            raise SigeusError(f"Login en siGEUS fallido: {describir_error(exc)}") from exc
        datos: Any = None
        try:
            datos = resp.json()
        except ValueError:
            datos = None
        if resp.status_code in (400, 401, 403) and datos is not None:
            # Credenciales rechazadas / OTP: el backend lo explica en el cuerpo.
            return self._guardar_token(parsear_respuesta_login(datos))
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise SigeusError(f"Login en siGEUS fallido: {describir_error(exc)}") from exc
        if datos is None:
            raise SigeusError("Login en siGEUS: respuesta no es JSON")
        return self._guardar_token(parsear_respuesta_login(datos))

    async def _renovar(self, client: httpx.AsyncClient, token: str) -> str | None:
        """Intenta ``RenewToken``; devuelve el nuevo token o ``None`` si no procede."""
        try:
            resp = await client.get(self._url(RUTA_RENOVAR), headers=self._cabeceras(token))
            resp.raise_for_status()
            datos = resp.json()
        except (httpx.HTTPError, ValueError):
            return None
        if isinstance(datos, dict) and datos.get("isAuthenticated") and datos.get("token"):
            return self._guardar_token(str(datos["token"]))
        return None

    async def _obtener_token(self, client: httpx.AsyncClient) -> str:
        """Token JWT con caché; renueva antes de caducar y relogea si no puede."""
        if self._token and time.time() < self._token_caduca:
            return self._token
        if self._token:
            renovado = await self._renovar(client, self._token)
            if renovado:
                return renovado
            self._token = None
        return await self._login(client)

    def cerrar_sesion_local(self) -> None:
        """Olvida el token cacheado (fuerza un login en la siguiente llamada)."""
        self._token = None
        self._token_caduca = 0.0

    # --------------------------------------------------------------- llamadas
    async def _llamar(
        self,
        metodo: str,
        ruta: str,
        params: dict[str, Any] | None = None,
        json_body: Any | None = None,
    ) -> Any:
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            token = await self._obtener_token(client)
            try:
                resp = await client.request(
                    metodo,
                    self._url(ruta),
                    params=params,
                    json=json_body,
                    headers=self._cabeceras(token),
                )
                if resp.status_code == 401:  # token revocado: relogin y un reintento
                    self.cerrar_sesion_local()
                    token = await self._obtener_token(client)
                    resp = await client.request(
                        metodo,
                        self._url(ruta),
                        params=params,
                        json=json_body,
                        headers=self._cabeceras(token),
                    )
                resp.raise_for_status()
            except httpx.HTTPError as exc:
                raise SigeusError(f"{metodo} {ruta} fallido: {describir_error(exc)}") from exc
            if not resp.content:
                return None
            try:
                return resp.json()
            except ValueError as exc:
                raise SigeusError(f"{metodo} {ruta}: respuesta no es JSON") from exc

    async def get(self, ruta: str, params: dict[str, Any] | None = None) -> Any:
        """GET autenticado a una ruta relativa (p. ej. ``api/session/user/current``)."""
        return await self._llamar("GET", ruta, params=params)

    async def post(
        self, ruta: str, json_body: Any | None = None, params: dict[str, Any] | None = None
    ) -> Any:
        """POST autenticado (el backend usa POST también para listados ``GetListAsync``)."""
        return await self._llamar("POST", ruta, params=params, json_body=json_body)

    async def comprobar_sesion(self) -> bool:
        """``checkAuthAsync``: True si el backend acepta la sesión actual."""
        datos = await self.get(RUTA_COMPROBAR)
        if isinstance(datos, dict):
            return bool(datos.get("isAuthenticated", True))
        return bool(datos)

    async def usuario_actual(self) -> dict[str, Any]:
        """Perfil del usuario con el que se ha iniciado sesión."""
        datos = await self.get(RUTA_USUARIO_ACTUAL)
        return dict(datos) if isinstance(datos, dict) else {}

    def claims_sesion(self) -> dict[str, Any]:
        """Reclamaciones del token en caché (``customercode``, ``sitecode``, ``exp``...)."""
        return decodificar_claims(self._token) if self._token else {}

    # ---------------------------------------------------------------- negocio
    async def eventos_rsu(
        self,
        desde: datetime,
        hasta: datetime,
        resource_ids: list[int] | tuple[int, ...] = RECURSOS_NIJAR,
        grupos: list[int] | tuple[int, ...] = GRUPOS_EVENTOS_PANEL,
    ) -> list[EventoRsu]:
        """Eventos de recogida y servicio entre dos instantes (pantalla Recogidas)."""
        filtro = construir_filtro_eventos(desde, hasta, resource_ids, grupos)
        return parsear_eventos(await self.post(RUTA_EVENTOS_RSU, filtro))

    async def eventos_dia(
        self, dia: date, resource_ids: list[int] | tuple[int, ...] = RECURSOS_NIJAR
    ) -> list[EventoRsu]:
        """Eventos de un día local completo (00:00–23:59:59 hora de Madrid)."""
        desde, hasta = rango_dia(dia)
        return await self.eventos_rsu(desde, hasta, resource_ids)

    async def entradas_planta(
        self,
        desde: datetime,
        hasta: datetime,
        resource_ids: list[int] | tuple[int, ...] = RECURSOS_ENTRADAS_NIJAR,
    ) -> list[EntradaPlanta]:
        """Descargas en planta con fin entre dos instantes (Plantas → Entradas)."""
        params = construir_params_entradas(desde, hasta)
        return parsear_entradas(
            await self.post(RUTA_ENTRADAS_PLANTA, list(resource_ids), params=params)
        )

    async def contenedores(self) -> Any:
        """Respuesta cruda de la rejilla de contenedores activos (con posición).

        Se parsea con ``sigeus_inventario.parsear_contenedores_api``, que descarta
        los datos personales (``neighbour``).
        """
        return await self.get(RUTA_CONTENEDORES, dict(PARAMS_CONTENEDORES))

    async def entradas_dia(
        self, dia: date, resource_ids: list[int] | tuple[int, ...] = RECURSOS_ENTRADAS_NIJAR
    ) -> list[EntradaPlanta]:
        """Descargas en planta de un día local (por momento de descarga)."""
        desde, hasta = rango_dia(dia)
        entradas = await self.entradas_planta(desde, hasta, resource_ids)
        return [e for e in entradas if e.fin is not None and e.fin.date() == dia]
