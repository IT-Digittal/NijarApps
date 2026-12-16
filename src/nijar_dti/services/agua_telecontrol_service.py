"""Recepción del telecontrol del agua (Aqualia → plataforma).

Por su política de ciberseguridad, Aqualia envía los datos desde su lado: llama
a nuestra API (``/api/v1/agua/telecontrol``) con lotes de lecturas en JSON y,
cuando lo tenga, con el catálogo de puntos (depósitos, sectores, bombeos…).

- **Validación por lectura**: una lectura incorrecta no rechaza el lote; las
  válidas se guardan y las demás vuelven con su índice y el motivo.
- **Sin duplicados**: una lectura es única por punto, variable y momento. Si
  llega otra vez (reintento ante un error de red) no se duplica; solo se
  actualiza si cambió el valor, la unidad o la calidad.
- **Sin datos personales**: solo señales técnicas del SCADA.

Las funciones de validación son puras (testeables sin base de datos).
"""

from __future__ import annotations

import ipaddress
import json
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import func, literal_column, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from nijar_dti.models.verticales import LecturaAgua, PuntoAgua

logger = structlog.get_logger(__name__)

TIPOS_PUNTO = {
    "deposito",
    "sector",
    "bombeo",
    "captacion",
    "pozo",
    "etap",
    "edar",
    "red",
    "contador",
    "otro",
}
_RE_CODIGO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-]{0,79}$")
_RE_VARIABLE = re.compile(r"^[a-z0-9_]{1,40}$")
_MOMENTO_MINIMO = datetime(2000, 1, 1, tzinfo=UTC)
_MARGEN_FUTURO = timedelta(hours=24)  # relojes desajustados: no más de un día adelantado
MAX_RECHAZOS_DETALLADOS = 100
MAX_METADATOS = 4096  # caracteres del JSON de metadatos de un punto
_TAMANO_TANDA = 1000  # filas por INSERT (límite de parámetros de PostgreSQL)


class LoteInvalidoError(ValueError):
    """El cuerpo no es un lote con la forma esperada."""


@dataclass(frozen=True)
class Lectura:
    punto: str
    variable: str
    valor: float
    momento: datetime
    unidad: str = ""
    calidad: str | None = None


@dataclass(frozen=True)
class Punto:
    codigo: str
    nombre: str = ""
    tipo: str = "otro"
    latitud: float | None = None
    longitud: float | None = None
    variables: tuple[tuple[str, str], ...] = ()
    metadatos: dict[str, Any] | None = None


# ---------------------------------------------------------------- validación
def _texto(valor: Any, maximo: int, campo: str) -> str:
    if valor is None:
        return ""
    if not isinstance(valor, str | int | float) or isinstance(valor, bool):
        raise ValueError(f"«{campo}» debe ser texto")
    texto = " ".join(str(valor).split())
    if len(texto) > maximo:
        raise ValueError(f"«{campo}» admite como máximo {maximo} caracteres")
    return texto


def _codigo(valor: Any, campo: str) -> str:
    codigo = _texto(valor, 80, campo)
    if not codigo:
        raise ValueError(f"falta «{campo}»")
    if not _RE_CODIGO.match(codigo):
        raise ValueError(f"«{campo}» solo admite letras, dígitos y . _ - : /")
    return codigo


def normalizar_variable(valor: Any) -> str:
    """«Nivel», «caudal salida» → ``nivel``, ``caudal_salida``."""
    texto = _texto(valor, 40, "variable").lower().replace(" ", "_").replace("-", "_")
    if not texto:
        raise ValueError("falta «variable»")
    if not _RE_VARIABLE.match(texto):
        raise ValueError("«variable» solo admite letras sin tildes, dígitos y _")
    return texto


def _numero(valor: Any, campo: str) -> float:
    if isinstance(valor, bool) or valor is None:
        raise ValueError(f"«{campo}» debe ser un número")
    try:
        numero = float(str(valor).replace(",", ".")) if isinstance(valor, str) else float(valor)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"«{campo}» debe ser un número") from exc
    if not math.isfinite(numero):
        raise ValueError(f"«{campo}» debe ser un número finito")
    return numero


def leer_momento(valor: Any, ahora: datetime) -> datetime:
    """Fecha y hora ISO 8601 con zona horaria (``…Z`` o ``…+01:00``)."""
    if not isinstance(valor, str) or not valor.strip():
        raise ValueError("falta «momento» (ISO 8601 con zona horaria)")
    try:
        momento = datetime.fromisoformat(valor.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("«momento» no es una fecha ISO 8601 válida") from exc
    if momento.tzinfo is None:
        raise ValueError("«momento» debe llevar zona horaria (p. ej. Z o +01:00)")
    momento = momento.astimezone(UTC)
    if momento < _MOMENTO_MINIMO:
        raise ValueError("«momento» anterior al año 2000")
    if momento > ahora + _MARGEN_FUTURO:
        raise ValueError("«momento» en el futuro")
    return momento


def validar_lectura(fila: Any, ahora: datetime) -> Lectura:
    if not isinstance(fila, dict):
        raise ValueError("cada lectura debe ser un objeto JSON")
    calidad = _texto(fila.get("calidad"), 20, "calidad") or None
    return Lectura(
        punto=_codigo(fila.get("punto"), "punto"),
        variable=normalizar_variable(fila.get("variable")),
        valor=_numero(fila.get("valor"), "valor"),
        momento=leer_momento(fila.get("momento"), ahora),
        unidad=_texto(fila.get("unidad"), 20, "unidad"),
        calidad=calidad,
    )


def validar_lecturas(
    filas: list[Any], ahora: datetime | None = None
) -> tuple[list[Lectura], list[dict[str, Any]]]:
    """Lecturas válidas (sin repetir clave: gana la última) y rechazos con su índice."""
    ahora = ahora or datetime.now(UTC)
    por_clave: dict[tuple[str, str, datetime], Lectura] = {}
    rechazos: list[dict[str, Any]] = []
    for indice, fila in enumerate(filas):
        try:
            lectura = validar_lectura(fila, ahora)
        except ValueError as exc:
            rechazos.append({"indice": indice, "motivo": str(exc)})
            continue
        por_clave[(lectura.punto, lectura.variable, lectura.momento)] = lectura
    return list(por_clave.values()), rechazos


def _coordenadas(fila: dict[str, Any]) -> tuple[float | None, float | None]:
    lat, lon = fila.get("latitud"), fila.get("longitud")
    if lat is None and lon is None:
        return None, None
    if lat is None or lon is None:
        raise ValueError("«latitud» y «longitud» van juntas")
    la, lo = _numero(lat, "latitud"), _numero(lon, "longitud")
    if not (-90 <= la <= 90 and -180 <= lo <= 180):
        raise ValueError("coordenadas fuera de rango (WGS84 en grados decimales)")
    return la, lo


def validar_punto(fila: Any) -> Punto:
    if not isinstance(fila, dict):
        raise ValueError("cada punto debe ser un objeto JSON")
    tipo = _texto(fila.get("tipo"), 40, "tipo").lower() or "otro"
    tipo = tipo.replace("ó", "o").replace("á", "a").replace("é", "e")
    if tipo not in TIPOS_PUNTO:
        tipo = "otro"
    lat, lon = _coordenadas(fila)
    variables: list[tuple[str, str]] = []
    crudas = fila.get("variables") or []
    if not isinstance(crudas, list):
        raise ValueError("«variables» debe ser una lista")
    for v in crudas[:100]:
        if isinstance(v, str):
            variables.append((normalizar_variable(v), ""))
        elif isinstance(v, dict):
            variables.append(
                (normalizar_variable(v.get("variable")), _texto(v.get("unidad"), 20, "unidad"))
            )
        else:
            raise ValueError("cada variable debe ser texto u objeto {variable, unidad}")
    metadatos = fila.get("metadatos")
    if metadatos is not None:
        if not isinstance(metadatos, dict):
            raise ValueError("«metadatos» debe ser un objeto JSON")
        if len(json.dumps(metadatos, ensure_ascii=False)) > MAX_METADATOS:
            raise ValueError(f"«metadatos» admite como máximo {MAX_METADATOS} caracteres")
    return Punto(
        codigo=_codigo(fila.get("codigo"), "codigo"),
        nombre=_texto(fila.get("nombre"), 200, "nombre"),
        tipo=tipo,
        latitud=lat,
        longitud=lon,
        variables=tuple(dict.fromkeys(variables)),
        metadatos=metadatos,
    )


def validar_puntos(filas: list[Any]) -> tuple[list[Punto], list[dict[str, Any]]]:
    por_codigo: dict[str, Punto] = {}
    rechazos: list[dict[str, Any]] = []
    for indice, fila in enumerate(filas):
        try:
            punto = validar_punto(fila)
        except ValueError as exc:
            rechazos.append({"indice": indice, "motivo": str(exc)})
            continue
        por_codigo[punto.codigo] = punto
    return list(por_codigo.values()), rechazos


def lista_del_lote(cuerpo: Any, clave: str) -> list[Any]:
    """``{"lecturas": [...]}`` → la lista. Lanza ``LoteInvalidoError`` si no lo es."""
    if not isinstance(cuerpo, dict) or not isinstance(cuerpo.get(clave), list):
        raise LoteInvalidoError(f"El cuerpo debe ser un objeto JSON con la lista «{clave}»")
    if not cuerpo[clave]:
        raise LoteInvalidoError(f"La lista «{clave}» está vacía")
    return list(cuerpo[clave])


# --------------------------------------------------------------- IP de origen
def ip_cliente(ip_conexion: str | None, x_forwarded_for: str | None) -> str | None:
    """IP real del emisor.

    La API solo se publica a través de Caddy (red interna de Docker): si la
    conexión llega de una IP privada o local, el emisor es el último valor de
    ``X-Forwarded-For`` (el que añade Caddy); si llega de una pública, esa.
    """
    if not ip_conexion:
        return None
    try:
        directa = ipaddress.ip_address(ip_conexion)
    except ValueError:
        return ip_conexion
    if (directa.is_private or directa.is_loopback) and x_forwarded_for:
        ultima = x_forwarded_for.split(",")[-1].strip()
        if ultima:
            return ultima
    return ip_conexion


def ips_permitidas(texto: str) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    redes = []
    for trozo in (texto or "").replace(";", ",").split(","):
        trozo = trozo.strip()
        if trozo:
            redes.append(ipaddress.ip_network(trozo, strict=False))
    return redes


def ip_permitida(ip: str | None, redes: list[Any]) -> bool:
    if not redes:
        return True
    if not ip:
        return False
    try:
        direccion = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(direccion in red for red in redes)


# ---------------------------------------------------------------- escritura
async def guardar_lecturas(db: AsyncSession, lecturas: list[Lectura]) -> dict[str, int]:
    """Inserta o actualiza. Devuelve cuántas se insertaron, actualizaron o no cambiaron."""
    insertadas = actualizadas = 0
    for i in range(0, len(lecturas), _TAMANO_TANDA):
        tanda = lecturas[i : i + _TAMANO_TANDA]
        base = insert(LecturaAgua).values(
            [
                {
                    "punto_codigo": lec.punto,
                    "variable": lec.variable,
                    "valor": lec.valor,
                    "momento": lec.momento,
                    "unidad": lec.unidad,
                    "calidad": lec.calidad,
                }
                for lec in tanda
            ]
        )
        nuevos = base.excluded
        consulta: Any = base.on_conflict_do_update(
            constraint="uq_agua_lecturas_clave",
            set_={
                "valor": nuevos.valor,
                "unidad": nuevos.unidad,
                "calidad": nuevos.calidad,
                "recibido_en": func.now(),
            },
            where=(
                LecturaAgua.valor.is_distinct_from(nuevos.valor)
                | LecturaAgua.unidad.is_distinct_from(nuevos.unidad)
                | LecturaAgua.calidad.is_distinct_from(nuevos.calidad)
            ),
        ).returning(literal_column("(xmax = 0)").label("insertada"))
        for (insertada,) in (await db.execute(consulta)).all():
            if insertada:
                insertadas += 1
            else:
                actualizadas += 1
    return {
        "insertadas": insertadas,
        "actualizadas": actualizadas,
        "sin_cambios": len(lecturas) - insertadas - actualizadas,
    }


async def codigos_desconocidos(db: AsyncSession, codigos: set[str]) -> list[str]:
    """Puntos de las lecturas que aún no están en el catálogo (se guardan igual)."""
    if not codigos:
        return []
    conocidos = set(
        (await db.execute(select(PuntoAgua.codigo).where(PuntoAgua.codigo.in_(codigos)))).scalars()
    )
    return sorted(codigos - conocidos)


async def guardar_puntos(db: AsyncSession, puntos: list[Punto]) -> dict[str, int]:
    previos = {
        p.codigo: p
        for p in (
            await db.execute(
                select(PuntoAgua).where(PuntoAgua.codigo.in_([p.codigo for p in puntos]))
            )
        ).scalars()
    }
    insertados = actualizados = 0
    for p in puntos:
        valores: dict[str, Any] = {
            "nombre": p.nombre,
            "tipo": p.tipo,
            "latitud": p.latitud,
            "longitud": p.longitud,
            "variables": [{"variable": v, "unidad": u} for v, u in p.variables] or None,
            "metadatos": p.metadatos,
        }
        previo = previos.get(p.codigo)
        if previo is None:
            db.add(PuntoAgua(codigo=p.codigo, origen="aqualia", **valores))
            insertados += 1
            continue
        if any(getattr(previo, k) != v for k, v in valores.items()):
            for k, v in valores.items():
                setattr(previo, k, v)
            actualizados += 1
    await db.flush()
    return {
        "insertados": insertados,
        "actualizados": actualizados,
        "sin_cambios": len(puntos) - insertados - actualizados,
    }


async def estado(db: AsyncSession) -> dict[str, Any]:
    puntos = (await db.execute(select(func.count(PuntoAgua.id)))).scalar_one()
    lecturas, ultima, recepcion = (
        await db.execute(
            select(
                func.count(LecturaAgua.id),
                func.max(LecturaAgua.momento),
                func.max(LecturaAgua.recibido_en),
            )
        )
    ).one()
    senales = (
        await db.execute(
            select(func.count()).select_from(
                select(LecturaAgua.punto_codigo, LecturaAgua.variable).distinct().subquery()
            )
        )
    ).scalar_one()
    return {
        "puntos": int(puntos),
        "senales": int(senales),
        "lecturas": int(lecturas),
        "ultima_lectura": ultima,
        "ultima_recepcion": recepcion,
    }
