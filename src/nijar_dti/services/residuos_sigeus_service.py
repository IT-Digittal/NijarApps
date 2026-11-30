"""Volcado de siGEUS (Distromel) a la vertical de Residuos.

Cada día se leen los eventos de recogida del día anterior
(``api/rsu/events/GetListAsync``) y se guardan:

- **Resumen diario** en ``residuos_recogidas_diarias``: levantamientos,
  contenedores distintos, kg y recogidas por fracción, zona y ruta, pesadas
  negativas, recogidas sin contenedor asociado y jornada de cada vehículo
  (solo matrícula y totales: **nunca nombres del personal**).
- **Contenedores reales** en ``residuos_contenedores`` (código = tag RFID),
  con su zona, fracción, ruta, posición del punto de recogida y, en
  ``metadatos``, tipo, capacidad, dirección y última recogida. La primera vez
  que entra un contenedor real se retiran los de demostración (``RSU-xxxx``):
  el inventario se completa a medida que pasan los días (cada contenedor
  aparece la primera vez que se recoge).
- **Registros** de la vertical: un resumen por día y un aviso cuando hay
  pesadas negativas o levantamientos sin contenedor asociado.

Manual / histórico: ``python -m nijar_dti.workers.sincronizar_sigeus``.
"""

from __future__ import annotations

import asyncio
import unicodedata
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from nijar_dti.connectors.sigeus import (
    ZONA_HORARIA,
    ContenedorSigeus,
    EventoRsu,
    contenedores_desde_eventos,
    resumen_recogidas,
)
from nijar_dti.core.logging import get_logger
from nijar_dti.models.fuente_dato import FuenteDato
from nijar_dti.models.registro_vertical import RegistroVertical
from nijar_dti.models.verticales import Contenedor, RecogidaDiariaResiduos
from nijar_dti.services import registros_service
from nijar_dti.services.inventario_alumbrado_service import nombre_zona, slug_zona

logger = get_logger(__name__)

FUENTE = "sigeus"
CODIGO_FUENTE = "FD-116"  # registro de fuentes de datos (fuentes_datos)
PREFIJO_DEMO = "RSU-"
_CERROJO_SINCRONIZACION = 21_002_026  # pg_advisory_xact_lock: una sincronización a la vez

# Zonas de siGEUS (``containerArea``) que otras partes de la plataforma ya
# identifican con un código corto (mismos ids que alumbrado y la demo).
_ZONAS_CONOCIDAS: dict[str, tuple[str, str]] = {
    "NIJAR": ("nijar", "Níjar casco"),
    "VILLA DE NIJAR": ("nijar", "Níjar casco"),
    "SAN JOSE": ("sanjose", "San José"),
    "CAMPOHERMOSO": ("campo", "Campohermoso"),
    "RODALQUILAR": ("roda", "Rodalquilar"),
    "LAS NEGRAS": ("negras", "Las Negras"),
    "ALBARICOQUES": ("albar", "Los Albaricoques"),
    "LOS ALBARICOQUES": ("albar", "Los Albaricoques"),
}


def _norm(texto: str) -> str:
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn"
    )
    return " ".join(sin_tildes.upper().split())


def zona_de_area(area: str) -> tuple[str, str]:
    """Zona (id, nombre) a partir del área de siGEUS: ``"SAN ISIDRO"`` → ``("san-isidro", ...)``."""
    clave = _norm(area or "")
    if not clave:
        return "sin-zona", "Sin zona"
    if clave in _ZONAS_CONOCIDAS:
        return _ZONAS_CONOCIDAS[clave]
    return slug_zona(clave), nombre_zona(clave)


# ------------------------------------------------------------ conversión -----
def fila_recogida_diaria(dia: date, eventos: list[EventoRsu]) -> dict[str, Any]:
    """Valores de ``RecogidaDiariaResiduos`` para un día (sin datos personales)."""
    r = resumen_recogidas(eventos)
    vehiculos = [
        {
            "vehiculo_id": v["vehiculo_id"],
            "matricula": v["matricula"],
            "tipo": v["tipo"],
            "recogidas": v["recogidas"],
            "kg": round(v["kg"], 1),
            "inicio": v["inicio"].isoformat() if v["inicio"] else None,
            "fin": v["fin"].isoformat() if v["fin"] else None,
        }
        for v in r["vehiculos"]
    ]
    return {
        "fecha": dia,
        "recogidas": r["recogidas"],
        "contenedores": r["contenedores_distintos"],
        "kg_total": r["kg_total"],
        "recogidas_pesadas": r["recogidas_pesadas"],
        "pesadas_negativas": r["pesadas_negativas"],
        "sin_asociar": r["sin_asociar"],
        "vehiculos": sum(1 for v in vehiculos if v["recogidas"]),
        "detalle": {
            "por_fraccion": r["por_fraccion"],
            "kg_por_fraccion": r["kg_por_fraccion"],
            "por_zona": r["por_zona"],
            "por_ruta": r["por_ruta"],
            "por_asociacion": r["por_asociacion"],
            "vehiculos": vehiculos,
        },
        "origen": FUENTE,
    }


def fila_contenedor(c: ContenedorSigeus) -> dict[str, Any]:
    """Valores de ``Contenedor`` para un contenedor real de siGEUS."""
    zona_id, zona_nombre = zona_de_area(c.zona)
    return {
        "codigo": c.codigo[:20],
        "zona_id": zona_id[:40],
        "fraccion": c.fraccion or "resto",
        "tiene_sensor": False,  # siGEUS estima el llenado por la pesada, no hay sensor
        "llenado_pct": None,
        "ruta": (c.ruta or None) and c.ruta[:40],
        "estado": "operativo",
        "latitud": c.latitud,
        "longitud": c.longitud,
        "metadatos": {
            "fuente": FUENTE,
            "sigeus_id": c.contenedor_id,
            "zona_nombre": zona_nombre,
            "zona_sigeus": c.zona,
            "tipo": c.tipo,
            "capacidad_l": c.capacidad_l,
            "direccion": c.direccion,
            "fraccion_desconocida": c.fraccion is None,
            "ultima_recogida": c.ultima_recogida.isoformat() if c.ultima_recogida else None,
            "ultimo_llenado_estimado_pct": c.ultimo_llenado_pct,
            "recogidas_ultimo_dia": c.recogidas,
        },
    }


def _fecha_meta(valor: Any) -> datetime | None:
    if not isinstance(valor, str):
        return None
    try:
        return datetime.fromisoformat(valor)
    except ValueError:
        return None


# ------------------------------------------------------------ escritura ------
async def guardar_dia(db: AsyncSession, dia: date, eventos: list[EventoRsu]) -> dict[str, Any]:
    """Guarda el resumen del día y actualiza los contenedores. Idempotente."""
    valores = fila_recogida_diaria(dia, eventos)
    fila = (
        await db.execute(select(RecogidaDiariaResiduos).where(RecogidaDiariaResiduos.fecha == dia))
    ).scalar_one_or_none()
    if fila is None:
        db.add(RecogidaDiariaResiduos(**valores))
    else:
        for clave, valor in valores.items():
            setattr(fila, clave, valor)

    contenedores = contenedores_desde_eventos(eventos)
    nuevos = actualizados = retirados_demo = 0
    if contenedores:
        borrado = await db.execute(
            delete(Contenedor).where(Contenedor.codigo.like(f"{PREFIJO_DEMO}%"))
        )
        retirados_demo = int(getattr(borrado, "rowcount", 0) or 0)
        codigos = [c.codigo[:20] for c in contenedores.values()]
        existentes = {
            c.codigo: c
            for c in (
                await db.execute(select(Contenedor).where(Contenedor.codigo.in_(codigos)))
            ).scalars()
        }
        for c in contenedores.values():
            valores_c = fila_contenedor(c)
            previo = existentes.get(valores_c["codigo"])
            if previo is None:
                db.add(Contenedor(**valores_c))
                nuevos += 1
                continue
            # Una sincronización de un día antiguo no pisa datos más recientes.
            anterior = _fecha_meta((previo.metadatos or {}).get("ultima_recogida"))
            if anterior and c.ultima_recogida and c.ultima_recogida < anterior:
                continue
            for clave, valor in valores_c.items():
                setattr(previo, clave, valor)
            actualizados += 1

    momento = datetime.combine(dia, datetime.max.time(), tzinfo=ZONA_HORARIA).astimezone(UTC)
    kg = valores["kg_total"]
    # Resincronizar un día sustituye sus registros en lugar de duplicarlos.
    await db.execute(
        delete(RegistroVertical).where(
            RegistroVertical.vertical == "residuos",
            RegistroVertical.origen == FUENTE,
            RegistroVertical.momento == momento,
            RegistroVertical.tipo.in_(("recogida_diaria", "calidad_dato")),
        )
    )
    await registros_service.registrar_seguro(
        db,
        "residuos",
        "recogida_diaria",
        f"{dia:%d/%m/%Y}: {valores['recogidas']} levantamientos de "
        f"{valores['contenedores']} contenedores · {kg:g} kg pesados · "
        f"{valores['vehiculos']} vehículos",
        origen=FUENTE,
        datos={k: valores[k] for k in ("recogidas", "contenedores", "kg_total", "vehiculos")},
        momento=momento,
    )
    if valores["pesadas_negativas"] or valores["sin_asociar"]:
        await registros_service.registrar_seguro(
            db,
            "residuos",
            "calidad_dato",
            f"{dia:%d/%m/%Y}: {valores['pesadas_negativas']} pesadas negativas y "
            f"{valores['sin_asociar']} levantamientos sin contenedor asociado",
            severidad="aviso",
            origen=FUENTE,
            datos={
                "pesadas_negativas": valores["pesadas_negativas"],
                "sin_asociar": valores["sin_asociar"],
            },
            momento=momento,
        )
    if eventos:
        # Primera lectura real: la fuente pasa a operativa en el registro de fuentes.
        await db.execute(
            update(FuenteDato)
            .where(FuenteDato.codigo == CODIGO_FUENTE, FuenteDato.estado != "operativa")
            .values(estado="operativa")
        )
    await db.flush()
    return {
        "dia": dia.isoformat(),
        "recogidas": valores["recogidas"],
        "contenedores": valores["contenedores"],
        "kg_total": kg,
        "contenedores_nuevos": nuevos,
        "contenedores_actualizados": actualizados,
        "demo_retirados": retirados_demo,
    }


async def sincronizar_dia(db: AsyncSession, dia: date) -> dict[str, Any]:
    """Lee de siGEUS los eventos de ``dia`` y los guarda."""
    from nijar_dti.services import sigeus_service

    eventos = await sigeus_service.eventos_dia(dia)
    return await guardar_dia(db, dia, eventos)


async def fuente_contenedores(db: AsyncSession) -> str | None:
    """``"sigeus"`` si los contenedores cargados son los reales; None si son de demo."""
    hay = (
        await db.execute(
            select(Contenedor.id)
            .where(Contenedor.metadatos["fuente"].as_string() == FUENTE)
            .limit(1)
        )
    ).scalar_one_or_none()
    return FUENTE if hay is not None else None


async def listar_dias(db: AsyncSession, desde: date, hasta: date) -> list[RecogidaDiariaResiduos]:
    return list(
        (
            await db.execute(
                select(RecogidaDiariaResiduos)
                .where(RecogidaDiariaResiduos.fecha >= desde, RecogidaDiariaResiduos.fecha <= hasta)
                .order_by(RecogidaDiariaResiduos.fecha)
            )
        ).scalars()
    )


# ------------------------------------------------------------ bucle diario ---
def _segundos_hasta(hora: int, ahora: datetime | None = None) -> float:
    ahora = ahora or datetime.now(ZONA_HORARIA)
    objetivo = ahora.replace(hour=hora, minute=7, second=0, microsecond=0)
    if objetivo <= ahora:
        objetivo += timedelta(days=1)
    return (objetivo - ahora).total_seconds()


async def sincronizacion_diaria_loop(hora: int) -> None:
    """Cada día a la hora indicada (Madrid) guarda las recogidas del día anterior."""
    from nijar_dti.core.database import AsyncSessionLocal
    from nijar_dti.services.sigeus_service import sigeus_configurado

    while True:
        await asyncio.sleep(_segundos_hasta(hora))
        if not sigeus_configurado():
            continue
        ayer = datetime.now(ZONA_HORARIA).date() - timedelta(days=1)
        try:
            async with AsyncSessionLocal() as db:
                libre = (
                    await db.execute(
                        text("SELECT pg_try_advisory_xact_lock(:k)"),
                        {"k": _CERROJO_SINCRONIZACION},
                    )
                ).scalar()
                if not libre:
                    continue
                resultado = await sincronizar_dia(db, ayer)
                await db.commit()
            logger.info("Sincronización diaria de siGEUS", **resultado)
        except Exception as exc:  # noqa: BLE001 — el bucle no debe morir
            logger.error("Error en la sincronización diaria de siGEUS", error=str(exc))
        await asyncio.sleep(60)
