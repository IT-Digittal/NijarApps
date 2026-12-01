"""Lectura del informe «Inventario de contenedores · Agrupados por área» de siGEUS.

El panel de siGEUS (R.S.U. → Elementos → Consultas → Informes → Inventario de
contenedores → Agrupados por área) genera un PDF con todos los contenedores
activos: una cabecera ``ÁREA: <nombre>`` con su recuento, dentro de ella una
cabecera ``RESIDUO: <fracción>`` y una fila por contenedor con *Código*, *Tag*,
*Residuo*, *Municipio* y *Dirección* (esta última puede faltar). La portada
trae el total de contenedores, áreas y residuos.

Este módulo extrae esas filas del texto del PDF (``pypdf``) y comprueba los
recuentos que declara el propio informe, para no cargar un inventario a medias
si cambia el formato. No trae coordenadas: la posición de cada contenedor
llega con sus recogidas (``api/rsu/events``).

También lee la **exportación a Excel** de la rejilla de inventario (R.S.U. →
Elementos → Contenedores, botón de exportar), que añade tipo de contenedor,
ruta y días de recogida, número y código postal, punto de recogida, última
recogida, último lavado y sensor volumétrico. Tampoco trae coordenadas. La
columna «Vecino» (dato personal) se ignora.

Por último lee la **respuesta JSON de la API** que alimenta esa misma rejilla
(``GET api/cnt/containers/GetListFilteredAsync``, guardada desde las
herramientas de desarrollo del navegador): trae lo mismo que el Excel y,
además, la **posición** (``latitude``/``longitude``) y la capacidad de cada
contenedor. ``neighbour`` (vecino) y el resto de campos no usados se descartan.
"""

from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from nijar_dti.connectors.sigeus import ZONA_HORARIA, fraccion_de

_RE_AREA = re.compile(r"^\s*ÁREA:\s*(.*?)\s*$")
_RE_RESIDUO = re.compile(r"^\s*RESIDUO:\s*(.*?)\s*$")
_RE_RECUENTO = re.compile(r"^\s*(\d+)\s+Contenedores\s*$")
_RE_CODIGO = re.compile(r"^[0-9A-F]{10,20}$")
_RE_PAGINA = re.compile(r"^\s*Página \d+ de \d+\s*$")
_RE_FECHA = re.compile(r"^\d{2}/\d{2}/\d{4}$")
# Una dirección empieza por un tipo de vía o una carretera; un municipio no.
_RE_VIA = re.compile(
    r"^(Calle|C/|Camino|Avenida|Avda|Carretera|Ctra|Barrio|Plaza|Paseo|Autovía|Paraje|"
    r"Cortijo|Urbanización|Ronda|Travesía|Rambla|Lugar|Diseminado|Polígono|Callejón|"
    r"Pasaje|Glorieta|Partido|Cuesta|Senda|Vereda|Cañada|Puerto|Playa|"
    r"[A-Z]{1,3}-\d)",
    re.IGNORECASE,
)
_CABECERAS = {"Código", "Tag", "Residuo", "Municipio", "Dirección"}
# Texto fijo del pie y la cabecera de cada página del informe.
_RUIDO = {
    "si",
    "GEUS",
    "s",
    "istema",
    "i",
    "ntegral de",
    "G",
    "estión del",
    "E",
    "spacio",
    "U",
    "rbano",
    "S",
    "ostenible",
    "Configure aquí un texto informativo",
    "Configure aquí un segundo texto informativo",
    "Inventario de contenedores",
    "Agrupados por área",
    "Fecha de generación",
    "Filtros aplicados",
    "Activos",
    "Contenedores",
    "Áreas",
    "Residuos",
}


class InventarioSigeusError(ValueError):
    """El fichero no es el informe esperado o sus recuentos no cuadran."""


@dataclass(frozen=True)
class ContenedorInventario:
    codigo: str
    tag: str
    residuo: str
    fraccion: str | None
    municipio: str
    direccion: str
    area: str
    # Solo en la exportación a Excel (None / vacío en el PDF)
    tipo: str = ""
    ruta: str = ""
    dias_recogida: str = ""
    rutas: tuple[str, ...] = ()
    pedania: str = ""
    codigo_postal: str = ""
    punto_recogida: str = ""
    ubicacion: str = ""
    alta: datetime | None = None
    ultima_recogida: datetime | None = None
    asociacion_ultima_recogida: str = ""
    ultimo_lavado: datetime | None = None
    volumetrico: bool = False
    lectura_volumetrico: datetime | None = None
    bateria_volumetrico_pct: int | None = None
    # Solo en la respuesta JSON de la API (None en PDF y Excel)
    latitud: float | None = None
    longitud: float | None = None
    capacidad_l: int | None = None


@dataclass
class InventarioSigeus:
    contenedores: list[ContenedorInventario] = field(default_factory=list)
    total_declarado: int | None = None
    recuento_por_area: dict[str, int] = field(default_factory=dict)
    avisos: list[str] = field(default_factory=list)

    formato: str = "pdf"

    def resumen(self) -> dict[str, Any]:
        por_fraccion: dict[str, int] = {}
        for c in self.contenedores:
            clave = c.fraccion or "desconocida"
            por_fraccion[clave] = por_fraccion.get(clave, 0) + 1
        resumen: dict[str, Any] = {
            "formato": self.formato,
            "contenedores": len(self.contenedores),
            "total_declarado": self.total_declarado,
            "areas": len(self.recuento_por_area),
            "por_fraccion": dict(sorted(por_fraccion.items(), key=lambda kv: -kv[1])),
            "avisos": self.avisos,
        }
        if self.formato in ("xlsx", "json"):
            resumen["con_sensor_volumetrico"] = sum(1 for c in self.contenedores if c.volumetrico)
            resumen["con_ultima_recogida"] = sum(1 for c in self.contenedores if c.ultima_recogida)
            resumen["con_ultimo_lavado"] = sum(1 for c in self.contenedores if c.ultimo_lavado)
        if self.formato == "json":
            resumen["con_posicion"] = sum(1 for c in self.contenedores if c.latitud is not None)
        return resumen


def _lineas(textos: list[str]) -> list[str]:
    salida: list[str] = []
    for texto in textos:
        for linea in texto.splitlines():
            limpia = " ".join(linea.split())
            if (
                not limpia
                or limpia in _RUIDO
                or _RE_PAGINA.match(limpia)
                or _RE_FECHA.match(limpia)
            ):
                continue
            salida.append(limpia)
    return salida


def _es_municipio(linea: str) -> bool:
    return bool(linea) and not _RE_VIA.match(linea) and not any(ch.isdigit() for ch in linea)


def _total_portada(lineas: list[str]) -> int | None:
    """Total de contenedores de la portada: el número que precede a «Contenedores»."""
    # En la portada el número aparece solo en una línea (p. ej. «1176»); se toma
    # el mayor entero suelto, que es el total (áreas y residuos son menores).
    numeros = [int(x) for x in lineas[:400] if x.isdigit() and len(x) <= 6]
    return max(numeros) if numeros else None


def parsear_inventario(textos: list[str]) -> InventarioSigeus:
    """Contenedores del informe a partir del texto de cada página.

    Lanza ``InventarioSigeusError`` si no hay ninguna fila o si el número de
    filas leídas no coincide con los recuentos que declara el informe.
    """
    crudas = [" ".join(linea.split()) for t in textos for linea in t.splitlines()]
    if not any(_RE_AREA.match(x) for x in crudas):
        raise InventarioSigeusError(
            "No parece el informe «Inventario de contenedores · Agrupados por área» de siGEUS"
        )
    inv = InventarioSigeus(total_declarado=_total_portada(crudas))
    lineas = _lineas(textos)
    area = ""
    residuo_actual = ""
    esperado_area: dict[str, int] = {}
    pendiente_recuento_area = False

    def _es_corte(sig: str) -> bool:
        return bool(
            _RE_CODIGO.match(sig)
            or _RE_AREA.match(sig)
            or _RE_RESIDUO.match(sig)
            or _RE_RECUENTO.match(sig)
            or sig in _CABECERAS
            or (sig.isdigit() and len(sig) <= 6)  # totales de la portada
        )

    i = 0
    while i < len(lineas):
        linea = lineas[i]
        if m := _RE_AREA.match(linea):
            area = m.group(1)
            pendiente_recuento_area = True
            i += 1
            continue
        if m := _RE_RECUENTO.match(linea):
            if pendiente_recuento_area:
                esperado_area[area] = int(m.group(1))
                pendiente_recuento_area = False
            i += 1
            continue
        if m := _RE_RESIDUO.match(linea):
            residuo_actual = m.group(1)
            i += 1
            continue
        if linea in _CABECERAS or (linea.isdigit() and len(linea) <= 6):
            i += 1
            continue
        # Fila: código, tag y, si están, residuo, municipio y dirección. Las
        # columnas vacías no producen línea, así que se identifican por contenido.
        if _RE_CODIGO.match(linea) and i + 1 < len(lineas) and _RE_CODIGO.match(lineas[i + 1]):
            codigo, tag = lineas[i], lineas[i + 1]
            j = i + 2
            resto: list[str] = []
            while j < len(lineas) and not _es_corte(lineas[j]):
                resto.append(lineas[j])
                j += 1
            residuo = ""
            if resto and resto[0] == residuo_actual:
                residuo = resto.pop(0)
            municipio = resto.pop(0) if resto and _es_municipio(resto[0]) else ""
            inv.contenedores.append(
                ContenedorInventario(
                    codigo=codigo,
                    tag=tag,
                    residuo=residuo,
                    fraccion=fraccion_de(0, residuo or residuo_actual),
                    municipio=municipio,
                    direccion=" ".join(resto),
                    area=area,
                )
            )
            inv.recuento_por_area[area] = inv.recuento_por_area.get(area, 0) + 1
            i = j
            continue
        inv.avisos.append(f"Línea no reconocida: {linea[:80]}")
        i += 1

    if not inv.contenedores:
        raise InventarioSigeusError("El informe no contiene contenedores")
    descuadres = [
        f"{a or 'sin área'}: {esperado_area[a]} declarados, "
        f"{inv.recuento_por_area.get(a, 0)} leídos"
        for a in esperado_area
        if esperado_area[a] != inv.recuento_por_area.get(a, 0)
    ]
    if descuadres:
        raise InventarioSigeusError("Los recuentos no cuadran: " + "; ".join(descuadres[:5]))
    if inv.total_declarado is not None and inv.total_declarado != len(inv.contenedores):
        raise InventarioSigeusError(
            f"El informe declara {inv.total_declarado} contenedores y se han leído "
            f"{len(inv.contenedores)}"
        )
    codigos = [c.codigo for c in inv.contenedores]
    if len(set(codigos)) != len(codigos):
        inv.avisos.append("Hay códigos repetidos en el informe")
    return inv


def leer_pdf_inventario(contenido: bytes) -> InventarioSigeus:
    """Lee el PDF del informe y devuelve su inventario validado."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        lector = PdfReader(io.BytesIO(contenido))
        textos = [p.extract_text() or "" for p in lector.pages]
    except (PdfReadError, ValueError, KeyError) as exc:
        raise InventarioSigeusError(f"No se puede leer el PDF: {exc}") from exc
    return parsear_inventario(textos)


# ------------------------------------------------- exportación a Excel ------
_COLUMNAS_EXCEL_OBLIGATORIAS = ("Código", "Tag", "Residuo", "Área", "Dirección")
_FORMATOS_FECHA = ("%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y")


def _celda_texto(valor: Any) -> str:
    if valor is None:
        return ""
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    return " ".join(str(valor).split())


def _celda_fecha(valor: Any) -> datetime | None:
    """Fecha local sin zona tal como la exporta siGEUS (``datetime`` o texto)."""
    if isinstance(valor, datetime):
        return valor.replace(tzinfo=None)
    texto = _celda_texto(valor)
    for formato in _FORMATOS_FECHA:
        try:
            return datetime.strptime(texto, formato)
        except ValueError:
            continue
    return None


def _celda_bool(valor: Any) -> bool:
    if isinstance(valor, bool):
        return valor
    return _celda_texto(valor).lower() in {"true", "sí", "si", "1", "verdadero"}


def _celda_entero(valor: Any) -> int | None:
    try:
        return int(float(valor))
    except (TypeError, ValueError):
        return None


def parsear_filas_excel(filas: list[tuple[Any, ...]]) -> InventarioSigeus:
    """Inventario desde las filas de la exportación (la primera es la cabecera).

    Lanza ``InventarioSigeusError`` si faltan columnas o no hay contenedores.
    """
    if not filas:
        raise InventarioSigeusError("El Excel está vacío")
    cabecera = [_celda_texto(c) for c in filas[0]]
    faltan = [c for c in _COLUMNAS_EXCEL_OBLIGATORIAS if c not in cabecera]
    if faltan:
        raise InventarioSigeusError(
            "No parece la exportación del inventario de contenedores de siGEUS "
            f"(faltan columnas: {', '.join(faltan)})"
        )
    col = {nombre: i for i, nombre in enumerate(cabecera) if nombre}

    def valor(fila: tuple[Any, ...], nombre: str) -> Any:
        i = col.get(nombre)
        return fila[i] if i is not None and i < len(fila) else None

    inv = InventarioSigeus(formato="xlsx")
    for n, fila in enumerate(filas[1:], start=2):
        codigo = _celda_texto(valor(fila, "Código"))
        if not codigo:
            if any(v not in (None, "") for v in fila):
                inv.avisos.append(f"Fila {n} sin código: se ignora")
            continue
        residuo = _celda_texto(valor(fila, "Residuo"))
        area = _celda_texto(valor(fila, "Área"))
        direccion = _celda_texto(valor(fila, "Dirección"))
        numero = _celda_texto(valor(fila, "Número"))
        if direccion and numero:
            direccion = f"{direccion}, {numero}"
        rutas = tuple(
            r for r in (x.strip() for x in _celda_texto(valor(fila, "Rutas")).split(";")) if r
        )
        volumetrico = _celda_bool(valor(fila, "Volumétrico"))
        inv.contenedores.append(
            ContenedorInventario(
                codigo=codigo,
                tag=_celda_texto(valor(fila, "Tag")) or codigo,
                residuo=residuo,
                fraccion=fraccion_de(0, residuo),
                municipio=_celda_texto(valor(fila, "Municipio")),
                direccion=direccion,
                area=area,
                tipo=_celda_texto(valor(fila, "Tipo contenedor")),
                ruta=_celda_texto(valor(fila, "Dato 1")),
                dias_recogida=_celda_texto(valor(fila, "Dato 2")),
                rutas=rutas,
                pedania=_celda_texto(valor(fila, "Pedanía")),
                codigo_postal=_celda_texto(valor(fila, "Código postal")),
                punto_recogida=_celda_texto(valor(fila, "Punto de recogida")),
                ubicacion=_celda_texto(valor(fila, "Observaciones ubicacion")),
                alta=_celda_fecha(valor(fila, "Fecha creación")),
                ultima_recogida=_celda_fecha(valor(fila, "Fecha de la última recogida")),
                asociacion_ultima_recogida=_celda_texto(
                    valor(fila, "Observaciones de la última recogida")
                ).rstrip("."),
                ultimo_lavado=_celda_fecha(valor(fila, "Fecha del último lavado")),
                volumetrico=volumetrico,
                lectura_volumetrico=(
                    _celda_fecha(valor(fila, "Última fecha volumétrico")) if volumetrico else None
                ),
                bateria_volumetrico_pct=(
                    _celda_entero(valor(fila, "% batería volumétrico")) if volumetrico else None
                ),
            )
        )
        inv.recuento_por_area[area] = inv.recuento_por_area.get(area, 0) + 1
    if not inv.contenedores:
        raise InventarioSigeusError("El Excel no contiene contenedores")
    codigos = [c.codigo for c in inv.contenedores]
    if len(set(codigos)) != len(codigos):
        inv.avisos.append("Hay códigos repetidos en el Excel")
    sin_area = inv.recuento_por_area.get("", 0)
    if sin_area:
        inv.avisos.append(f"{sin_area} contenedores sin área")
    return inv


def leer_excel_inventario(contenido: bytes) -> InventarioSigeus:
    """Lee la exportación a Excel (.xlsx) de la rejilla de inventario de siGEUS."""
    from zipfile import BadZipFile

    from openpyxl import load_workbook  # type: ignore[import-untyped]

    try:
        libro = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
        hoja = libro.worksheets[0]
        filas = [tuple(f) for f in hoja.iter_rows(values_only=True)]
        libro.close()
    except (BadZipFile, OSError, ValueError, KeyError, IndexError) as exc:
        raise InventarioSigeusError(f"No se puede leer el Excel: {exc}") from exc
    return parsear_filas_excel(filas)


# Recuadro amplio alrededor del término municipal: fuera de él la posición es un error.
_LAT_VALIDA = (36.5, 37.3)
_LON_VALIDA = (-2.6, -1.6)


def _posicion(lat: Any, lon: Any) -> tuple[float | None, float | None]:
    """Posición del contenedor o ``(None, None)`` si falta (siGEUS usa 0) o es absurda."""
    try:
        la, lo = float(lat), float(lon)
    except (TypeError, ValueError):
        return None, None
    if not (_LAT_VALIDA[0] <= la <= _LAT_VALIDA[1] and _LON_VALIDA[0] <= lo <= _LON_VALIDA[1]):
        return None, None
    return round(la, 7), round(lo, 7)


def _fecha_api(valor: Any) -> datetime | None:
    """Fecha local sin zona de la API (``2026-11-28T07:10:32``)."""
    if not isinstance(valor, str) or not valor:
        return None
    try:
        dt = datetime.fromisoformat(valor)
    except ValueError:
        return None
    return dt.astimezone(ZONA_HORARIA).replace(tzinfo=None) if dt.tzinfo else dt


def parsear_contenedores_api(datos: Any) -> InventarioSigeus:
    """Inventario desde la respuesta de ``GetListFilteredAsync`` (lista de contenedores).

    Usa los mismos campos que la exportación a Excel y añade posición y
    capacidad. Descarta ``neighbour`` (vecino). Lanza ``InventarioSigeusError``
    si no es una lista de contenedores de siGEUS.
    """
    if isinstance(datos, dict):
        datos = datos.get("data") if isinstance(datos.get("data"), list) else datos.get("items")
    if not isinstance(datos, list) or not datos:
        raise InventarioSigeusError("El JSON no contiene una lista de contenedores")
    if not all(isinstance(f, dict) for f in datos) or not any("code" in f for f in datos):
        raise InventarioSigeusError(
            "No parece la respuesta de GetListFilteredAsync de siGEUS (falta «code»)"
        )
    inv = InventarioSigeus(formato="json")
    sin_posicion = inactivos = 0
    for n, fila in enumerate(datos, start=1):
        codigo = _celda_texto(fila.get("code"))
        if not codigo:
            inv.avisos.append(f"Contenedor {n} sin código: se ignora")
            continue
        if fila.get("active") is False:
            inactivos += 1
            continue
        residuo = _celda_texto(fila.get("garbage"))
        area = _celda_texto(fila.get("area"))
        direccion = _celda_texto(fila.get("address"))
        numero = _celda_texto(fila.get("number"))
        if direccion and numero:
            direccion = f"{direccion}, {numero}"
        rutas = tuple(
            r for r in (x.strip() for x in _celda_texto(fila.get("routes")).split(";")) if r
        )
        volumetrico = bool(fila.get("isContainerVolumetric"))
        lat, lon = _posicion(fila.get("latitude"), fila.get("longitude"))
        if lat is None:
            sin_posicion += 1
        inv.contenedores.append(
            ContenedorInventario(
                codigo=codigo,
                tag=_celda_texto(fila.get("tag")) or codigo,
                residuo=residuo,
                fraccion=fraccion_de(0, residuo),
                municipio=_celda_texto(fila.get("municipality")),
                direccion=direccion,
                area=area,
                tipo=_celda_texto(fila.get("containerType")),
                ruta=_celda_texto(fila.get("data1")),
                dias_recogida=_celda_texto(fila.get("data2")),
                rutas=rutas,
                pedania=_celda_texto(fila.get("urbanAreaSig")),
                codigo_postal=_celda_texto(fila.get("postalCode")),
                punto_recogida=_celda_texto(fila.get("collectionPointId") or ""),
                ubicacion=_celda_texto(fila.get("ubicObservations")),
                alta=_fecha_api(fila.get("fromDate")),
                ultima_recogida=_fecha_api(fila.get("lastCollectionDate")),
                asociacion_ultima_recogida=_celda_texto(
                    fila.get("lastCollectionObservation")
                ).rstrip("."),
                ultimo_lavado=_fecha_api(fila.get("lastWashDate")),
                volumetrico=volumetrico,
                lectura_volumetrico=(
                    _fecha_api(fila.get("volumetricLastMeasurementDate")) if volumetrico else None
                ),
                bateria_volumetrico_pct=(
                    _celda_entero(fila.get("volumetricBatteryPercent")) if volumetrico else None
                ),
                latitud=lat,
                longitud=lon,
                capacidad_l=_celda_entero(fila.get("capacity")) or None,
            )
        )
        inv.recuento_por_area[area] = inv.recuento_por_area.get(area, 0) + 1
    if not inv.contenedores:
        raise InventarioSigeusError("El JSON no contiene contenedores activos")
    codigos = [c.codigo for c in inv.contenedores]
    if len(set(codigos)) != len(codigos):
        inv.avisos.append("Hay códigos repetidos en el JSON")
    if inactivos:
        inv.avisos.append(f"{inactivos} contenedores inactivos: se ignoran")
    if sin_posicion:
        inv.avisos.append(f"{sin_posicion} contenedores sin posición válida")
    sin_area = inv.recuento_por_area.get("", 0)
    if sin_area:
        inv.avisos.append(f"{sin_area} contenedores sin área")
    return inv


def leer_json_inventario(contenido: bytes) -> InventarioSigeus:
    """Lee la respuesta JSON de ``GetListFilteredAsync`` guardada desde el navegador."""
    try:
        datos = json.loads(contenido.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InventarioSigeusError(f"No se puede leer el JSON: {exc}") from exc
    return parsear_contenedores_api(datos)


def leer_inventario(contenido: bytes) -> InventarioSigeus:
    """Inventario desde el PDF del informe, la exportación a Excel o el JSON de la API."""
    if contenido.startswith(b"%PDF"):
        return leer_pdf_inventario(contenido)
    if contenido.startswith(b"PK"):
        return leer_excel_inventario(contenido)
    if contenido.lstrip(b"\xef\xbb\xbf \t\r\n")[:1] in (b"[", b"{"):
        return leer_json_inventario(contenido)
    raise InventarioSigeusError(
        "Formato no reconocido: sube el PDF del informe, la exportación .xlsx de siGEUS "
        "o la respuesta JSON de GetListFilteredAsync"
    )
