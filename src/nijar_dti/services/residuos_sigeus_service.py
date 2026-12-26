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
import re
import unicodedata
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from nijar_dti.connectors.sigeus import (
    ZONA_HORARIA,
    ContenedorSigeus,
    EntradaPlanta,
    EventoRsu,
    contenedores_desde_eventos,
    resumen_entradas,
    resumen_recogidas,
)
from nijar_dti.connectors.sigeus_inventario import ContenedorInventario, InventarioSigeus
from nijar_dti.core.logging import get_logger
from nijar_dti.models.fuente_dato import FuenteDato
from nijar_dti.models.registro_vertical import RegistroVertical
from nijar_dti.models.verticales import (
    Contenedor,
    EntradaPlantaResiduos,
    EstadoVertical,
    FraccionResiduo,
    RecogidaDiariaResiduos,
)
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
    # «POLIGONO S-OLALLA» → «Polígono S-Olalla»
    nombre = re.sub(r"-(\w)", lambda m: "-" + m.group(1).upper(), nombre_zona(clave))
    return slug_zona(clave), nombre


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
        # Las descargas en planta del día (guardar_entradas) se conservan.
        planta = (fila.detalle or {}).get("planta") if isinstance(fila.detalle, dict) else None
        if planta is not None:
            valores["detalle"] = {**(valores["detalle"] or {}), "planta": planta}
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
            meta_previa = previo.metadatos if isinstance(previo.metadatos, dict) else {}
            nuevos_meta = valores_c["metadatos"]
            if meta_previa.get("en_inventario") is not None:
                # El inventario manda en fracción, zona y dirección: la fracción del
                # evento es la del compartimento del camión (p. ej. envases → papel).
                valores_c["fraccion"] = previo.fraccion
                valores_c["zona_id"] = previo.zona_id
                valores_c["tiene_sensor"] = previo.tiene_sensor
                for clave in ("direccion", "zona_nombre", "zona_sigeus", "fraccion_desconocida"):
                    nuevos_meta.pop(clave, None)
            if meta_previa.get("posicion") == "inventario" and previo.latitud is not None:
                # La posición del inventario es la del contenedor; la del evento, la
                # del punto o del camión.
                valores_c["latitud"] = previo.latitud
                valores_c["longitud"] = previo.longitud
            valores_c["metadatos"] = {**meta_previa, **nuevos_meta}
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


_NOMBRE_FORMATO = {"pdf": "PDF", "xlsx": "Excel", "json": "API"}
ZONA_ALMACEN = "STOCK EN BASE"  # área de siGEUS de los contenedores retirados en base


def metadatos_inventario(c: ContenedorInventario) -> dict[str, Any]:
    """Datos del informe de inventario que se guardan en ``Contenedor.metadatos``."""
    _zona_id, zona_nombre = zona_de_area(c.area)
    return {
        "fuente": FUENTE,
        "en_inventario": True,
        "en_almacen": _norm(c.area) == ZONA_ALMACEN,
        "tag": c.tag,
        "residuo": c.residuo,
        "fraccion_desconocida": c.fraccion is None,
        "municipio": c.municipio,
        "direccion": c.direccion,
        "zona_nombre": zona_nombre,
        "zona_sigeus": c.area,
        **_extras_excel(c),
    }


def _iso_local(dt: datetime | None) -> str | None:
    return dt.replace(tzinfo=ZONA_HORARIA).isoformat() if dt else None


def _extras_excel(c: ContenedorInventario) -> dict[str, Any]:
    """Campos que solo traen el Excel y el JSON de la API (no se añaden si están vacíos)."""
    extras: dict[str, Any] = {
        "tipo": c.tipo,
        "ruta_asignada": c.ruta,
        "dias_recogida": c.dias_recogida,
        "rutas": list(c.rutas),
        "pedania": c.pedania,
        "codigo_postal": c.codigo_postal,
        "punto_recogida": c.punto_recogida,
        "ubicacion": c.ubicacion,
        "alta": _iso_local(c.alta),
        "ultimo_lavado": _iso_local(c.ultimo_lavado),
        "capacidad_l": c.capacidad_l,
        # La posición del inventario (API de siGEUS) manda sobre la de las recogidas.
        "posicion": "inventario" if c.latitud is not None else None,
    }
    if c.volumetrico:
        extras["volumetrico"] = {
            "ultima_lectura": _iso_local(c.lectura_volumetrico),
            "bateria_pct": c.bateria_volumetrico_pct,
        }
    return {k: v for k, v in extras.items() if v not in ("", [], None)}


def _aplicar_ultima_recogida(meta: dict[str, Any], c: ContenedorInventario) -> None:
    """Pone la última recogida del Excel si es más reciente que la guardada."""
    if c.ultima_recogida is None:
        return
    nueva = c.ultima_recogida.replace(tzinfo=ZONA_HORARIA)
    previa = _fecha_meta(meta.get("ultima_recogida"))
    if previa is None or nueva > previa:
        meta["ultima_recogida"] = nueva.isoformat()
        if c.asociacion_ultima_recogida:
            meta["asociacion"] = c.asociacion_ultima_recogida


async def importar_inventario(db: AsyncSession, inv: InventarioSigeus) -> dict[str, Any]:
    """Carga el inventario completo del informe de siGEUS. Idempotente.

    Crea los contenedores que faltan, actualiza zona, fracción y datos del resto
    conservando ruta y última recogida, retira los de demostración y marca como
    ``en_inventario = False`` los reales que ya no aparecen (dados de baja).

    La posición solo la trae el JSON de la API (``GetListFilteredAsync``): con
    él se fija la de cada contenedor y las recogidas ya no la cambian. Con el
    PDF o el Excel se conserva la que hubiera (la de su última recogida).
    """
    borrado = await db.execute(delete(Contenedor).where(Contenedor.codigo.like(f"{PREFIJO_DEMO}%")))
    retirados_demo = int(getattr(borrado, "rowcount", 0) or 0)
    reales = {
        c.codigo: c
        for c in (
            await db.execute(
                select(Contenedor).where(Contenedor.metadatos["fuente"].as_string() == FUENTE)
            )
        ).scalars()
    }
    nuevos = actualizados = 0
    excel = inv.formato in ("xlsx", "json")
    con_posicion = 0
    vistos: set[str] = set()
    for c in inv.contenedores:
        codigo = c.codigo[:20]
        if codigo in vistos:
            continue
        vistos.add(codigo)
        zona_id, _ = zona_de_area(c.area)
        meta = metadatos_inventario(c)
        previo = reales.get(codigo)
        if previo is None:
            _aplicar_ultima_recogida(meta, c)
            db.add(
                Contenedor(
                    codigo=codigo,
                    zona_id=zona_id[:40],
                    fraccion=FraccionResiduo(c.fraccion or "resto"),
                    tiene_sensor=c.volumetrico,
                    llenado_pct=None,
                    ruta=c.ruta[:40] or None,
                    estado=EstadoVertical.OPERATIVO,
                    latitud=c.latitud,
                    longitud=c.longitud,
                    metadatos=meta,
                )
            )
            nuevos += 1
            con_posicion += c.latitud is not None
            continue
        previo.zona_id = zona_id[:40]
        if c.fraccion:
            previo.fraccion = FraccionResiduo(c.fraccion)
        meta_previa = previo.metadatos if isinstance(previo.metadatos, dict) else {}
        combinado = {**meta_previa, **meta}
        dir_previa = str(meta_previa.get("direccion") or "")
        if not excel and meta["direccion"] and dir_previa.startswith(meta["direccion"]):
            combinado["direccion"] = dir_previa  # el PDF no trae el número del portal
        if excel:
            # El Excel manda en tipo, ruta asignada y sensor; un PDF posterior no los toca.
            if not c.volumetrico:
                combinado.pop("volumetrico", None)
            previo.tiene_sensor = c.volumetrico
            if c.ruta:
                previo.ruta = c.ruta[:40]
            _aplicar_ultima_recogida(combinado, c)
        if c.latitud is not None and c.longitud is not None:
            previo.latitud = c.latitud
            previo.longitud = c.longitud
            con_posicion += 1
        previo.metadatos = combinado
        actualizados += 1
    de_baja = 0
    for codigo, previo in reales.items():
        if codigo in vistos:
            continue
        meta_previa = previo.metadatos if isinstance(previo.metadatos, dict) else {}
        if meta_previa.get("en_inventario") is not False:
            previo.metadatos = {**meta_previa, "en_inventario": False}
            de_baja += 1
    resumen = inv.resumen()
    await registros_service.registrar_seguro(
        db,
        "residuos",
        "inventario",
        f"Inventario de siGEUS cargado ({_NOMBRE_FORMATO.get(inv.formato, inv.formato)}): "
        f"{len(vistos)} "
        f"contenedores activos ({nuevos} nuevos, {actualizados} actualizados, "
        f"{de_baja} ya no figuran)",
        origen=FUENTE,
        datos={"por_fraccion": resumen["por_fraccion"], "areas": resumen["areas"]},
    )
    await db.flush()
    return {
        "contenedores": len(vistos),
        "nuevos": nuevos,
        "actualizados": actualizados,
        "ya_no_figuran": de_baja,
        "demo_retirados": retirados_demo,
        "por_fraccion": resumen["por_fraccion"],
        "areas": resumen["areas"],
        "avisos": resumen["avisos"],
        "formato": inv.formato,
        "con_sensor_volumetrico": sum(1 for c in inv.contenedores if c.volumetrico),
        "con_posicion": con_posicion,
    }


# ------------------------------------------------- entradas en planta -------
def fila_entrada_planta(dia: date, e: EntradaPlanta) -> dict[str, Any]:
    """Valores de ``EntradaPlantaResiduos`` (sin datos personales)."""
    return {
        "sigeus_id": e.entrada_id,
        "fecha": dia,
        "descarga": e.fin,
        "inicio": e.inicio,
        "vehiculo_id": e.vehiculo_id,
        "matricula": e.matricula[:30],
        "tipo_vehiculo": e.tipo_vehiculo[:60],
        "fraccion": e.fraccion,
        "residuo": e.residuo[:80],
        "ler": e.ler[:20],
        "planta": e.planta[:120],
        "kg_planta": e.kg_planta,
        "kg_ruta": e.kg_ruta,
        "levantamientos": e.levantamientos,
        "ruta": e.ruta[:120],
        "desviacion_pct": e.desviacion_pct,
    }


async def guardar_entradas(
    db: AsyncSession, dia: date, entradas: list[EntradaPlanta]
) -> dict[str, Any]:
    """Guarda las descargas en planta de ``dia`` y su total en el resumen diario.

    Idempotente: sustituye las descargas del día (y cualquier fila con el mismo
    id de siGEUS que se hubiera guardado en otro día).
    """
    resumen = resumen_entradas(entradas)
    ids = [e.entrada_id for e in entradas]
    condicion = EntradaPlantaResiduos.fecha == dia
    if ids:
        condicion = condicion | EntradaPlantaResiduos.sigeus_id.in_(ids)
    await db.execute(delete(EntradaPlantaResiduos).where(condicion))
    for e in entradas:
        db.add(EntradaPlantaResiduos(**fila_entrada_planta(dia, e)))

    fila = (
        await db.execute(select(RecogidaDiariaResiduos).where(RecogidaDiariaResiduos.fecha == dia))
    ).scalar_one_or_none()
    if fila is None:
        fila = RecogidaDiariaResiduos(fecha=dia)
        db.add(fila)
    fila.kg_planta = resumen["kg_planta"]
    fila.descargas_planta = resumen["descargas"]
    detalle = dict(fila.detalle) if isinstance(fila.detalle, dict) else {}
    detalle["planta"] = {
        "kg_por_fraccion": resumen["kg_por_fraccion"],
        "kg_por_planta": resumen["kg_por_planta"],
        "kg_por_vehiculo": resumen["kg_por_vehiculo"],
    }
    fila.detalle = detalle

    momento = datetime.combine(dia, datetime.max.time(), tzinfo=ZONA_HORARIA).astimezone(UTC)
    await db.execute(
        delete(RegistroVertical).where(
            RegistroVertical.vertical == "residuos",
            RegistroVertical.origen == FUENTE,
            RegistroVertical.momento == momento,
            RegistroVertical.tipo == "descarga_planta",
        )
    )
    if entradas:
        toneladas = resumen["kg_planta"] / 1000
        await registros_service.registrar_seguro(
            db,
            "residuos",
            "descarga_planta",
            f"{dia:%d/%m/%Y}: {toneladas:.1f} t descargadas en planta en "
            f"{resumen['descargas']} viajes",
            origen=FUENTE,
            datos={k: resumen[k] for k in ("descargas", "kg_planta", "kg_por_fraccion")},
            momento=momento,
        )
    await db.flush()
    return {
        "descargas_planta": resumen["descargas"],
        "kg_planta": resumen["kg_planta"],
        "kg_planta_por_fraccion": resumen["kg_por_fraccion"],
    }


async def sincronizar_dia(db: AsyncSession, dia: date) -> dict[str, Any]:
    """Lee de siGEUS los eventos y las descargas en planta de ``dia`` y los guarda."""
    from nijar_dti.services import sigeus_service

    eventos = await sigeus_service.eventos_dia(dia)
    resultado = await guardar_dia(db, dia, eventos)
    try:
        entradas = await sigeus_service.entradas_dia(dia)
    except Exception as exc:  # noqa: BLE001 — las recogidas ya están; se reintenta otro día
        logger.warning("sigeus_entradas_error", dia=dia.isoformat(), error=str(exc)[:200])
        resultado["entradas_error"] = str(exc)[:200]
        return resultado
    resultado.update(await guardar_entradas(db, dia, entradas))
    return resultado


def relectura_completa(nuevos: int, guardados: int | None) -> bool:
    """Una relectura solo sustituye lo guardado si trae al menos lo mismo.

    Los datos de siGEUS crecen con el retraso (descargas que se registran
    tarde); una respuesta con menos filas es un fallo o un corte, no una corrección.
    """
    return nuevos >= (guardados or 0)


async def releer_dia(db: AsyncSession, dia: date) -> dict[str, Any]:
    """Vuelve a leer un día ya sincronizado sin perder datos si siGEUS responde de menos."""
    from nijar_dti.services import sigeus_service

    fila = (
        await db.execute(select(RecogidaDiariaResiduos).where(RecogidaDiariaResiduos.fecha == dia))
    ).scalar_one_or_none()
    if fila is None:
        return await sincronizar_dia(db, dia)
    resultado: dict[str, Any] = {"dia": dia.isoformat()}
    eventos = await sigeus_service.eventos_dia(dia)
    if relectura_completa(len(eventos), fila.recogidas):
        resultado.update(await guardar_dia(db, dia, eventos))
    else:
        resultado["eventos_omitidos"] = len(eventos)
    entradas = await sigeus_service.entradas_dia(dia)
    if relectura_completa(len(entradas), fila.descargas_planta):
        resultado.update(await guardar_entradas(db, dia, entradas))
    else:
        resultado["entradas_omitidas"] = len(entradas)
    return resultado


# Si la API devuelve menos de esta parte del inventario guardado, la respuesta se
# considera incompleta y no se importa (evita dar de baja contenedores por error).
MINIMO_INVENTARIO_API = 0.8


async def sincronizar_inventario(db: AsyncSession) -> dict[str, Any]:
    """Importa el inventario con posiciones desde la API de siGEUS (rejilla de contenedores).

    No importa nada si la respuesta trae menos del 80 % de los contenedores en
    inventario que ya hay guardados.
    """
    from nijar_dti.services import sigeus_service

    inv = await sigeus_service.inventario_contenedores()
    guardados = (
        await db.execute(
            select(func.count(Contenedor.id)).where(
                Contenedor.metadatos["fuente"].as_string() == FUENTE,
                Contenedor.metadatos["en_inventario"].as_boolean().is_(True),
            )
        )
    ).scalar_one()
    if guardados and len(inv.contenedores) < MINIMO_INVENTARIO_API * guardados:
        logger.warning(
            "sigeus_inventario_incompleto", recibidos=len(inv.contenedores), guardados=guardados
        )
        return {
            "inventario_error": (
                f"La API devolvió {len(inv.contenedores)} contenedores de {guardados} en "
                "inventario: no se importa"
            )
        }
    return await importar_inventario(db, inv)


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


# Días que se vuelven a leer en cada sincronización diaria (ayer incluido).
DIAS_RELECTURA = 7


async def sincronizacion_diaria_loop(hora: int) -> None:
    """Cada día a la hora indicada (Madrid) guarda las recogidas del día anterior.

    También relee los ``DIAS_RELECTURA - 1`` días previos: las entradas de la
    báscula de planta llegan a veces con retraso.
    """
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
                # La báscula de planta y algunos eventos se registran con días de
                # retraso: releer la última semana para que el mes cerrado quede
                # completo (noviembre de 2026 pasó de 1.335 t a 1.402 t al releerlo).
                releidos = 0
                for atras in range(1, DIAS_RELECTURA):
                    try:
                        await releer_dia(db, ayer - timedelta(days=atras))
                        await db.commit()
                        releidos += 1
                    except Exception as exc:  # noqa: BLE001 — el día de ayer ya está guardado
                        await db.rollback()
                        logger.warning(
                            "siGEUS: no se pudo releer un día",
                            dia=str(ayer - timedelta(days=atras)),
                            error=str(exc)[:200],
                        )
                resultado["dias_releidos"] = releidos
                try:
                    inventario = await sincronizar_inventario(db)
                    await db.commit()
                    resultado["inventario"] = {
                        k: inventario[k]
                        for k in (
                            "contenedores",
                            "nuevos",
                            "ya_no_figuran",
                            "con_posicion",
                            "inventario_error",
                        )
                        if k in inventario
                    }
                except Exception as exc:  # noqa: BLE001 — las recogidas ya están guardadas
                    await db.rollback()
                    resultado["inventario_error"] = str(exc)[:200]
            logger.info("Sincronización diaria de siGEUS", **resultado)
        except Exception as exc:  # noqa: BLE001 — el bucle no debe morir
            logger.error("Error en la sincronización diaria de siGEUS", error=str(exc))
        await asyncio.sleep(60)
