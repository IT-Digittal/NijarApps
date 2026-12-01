"""Tests del lector del informe de inventario de contenedores de siGEUS (sin PDF ni BD)."""

from __future__ import annotations

import pytest

from nijar_dti.connectors.sigeus_inventario import InventarioSigeusError, parsear_inventario
from nijar_dti.services.residuos_sigeus_service import metadatos_inventario

CABECERA = "Código\nTag\nResiduo\nMunicipio\nDirección\n"
PIE = "Página {n} de 3\nsi\nGEUS\ns\nistema \ni\nntegral de \nConfigure aquí un texto informativo\n"

# Texto tal y como lo extrae pypdf del informe real, recortado.
PAGINA_1 = (
    "Inventario de contenedores\nAgrupados por área\nFecha de generación\n01/12/2026\n"
    "Filtros aplicados\nActivos\n ÁREA: AGUAMARGA\n4 Contenedores\n RESIDUO: PAPEL.\n"
    "1 Contenedores\n" + CABECERA + "004000000343AD0E\n004000000343AD0E\nPAPEL.\nNíjar\n"
    "Calle de Alfamar, 10\n RESIDUO: VIDRIO.\n2 Contenedores\n"
    + CABECERA
    + "40000003400068\n004000000343AE47\nVIDRIO.\nNíjar\nCalle de Alfamar\n"
    "40000003400069\n004000000343AE52\nVIDRIO.\nNíjar\n"  # sin dirección
    " RESIDUO: RESTO.\n1 Contenedores\n"
    + CABECERA
    + "004000000343AD44\n004000000343AD44\nRESTO.\nNíjar\nAL-5106\n"
    "6\nContenedores\n2\nÁreas\n2\nResiduos\n" + PIE.format(n=1)
)
PAGINA_2 = (
    " ÁREA: STOCK EN BASE\n2 Contenedores\n RESIDUO: \n1 Contenedores\n"
    + CABECERA
    + "004000000343B020\n004000000343B020\nNíjar\nCalle de la Cuevas, 517\n"  # sin residuo
    " RESIDUO: VOLUMINOSOS.\n1 Contenedores\n"
    + CABECERA
    + "004000000343ADD3\n004000000343ADD3\nVOLUMINOSOS.\nNíjar\nAvenida de las Negras, 34\n"
    + PIE.format(n=2)
)


def test_lee_todas_las_filas_y_columnas_vacias():
    inv = parsear_inventario([PAGINA_1, PAGINA_2])
    assert inv.total_declarado == 6 and len(inv.contenedores) == 6 and inv.avisos == []
    por_codigo = {c.codigo: c for c in inv.contenedores}
    papel = por_codigo["004000000343AD0E"]
    assert (papel.area, papel.fraccion, papel.direccion) == (
        "AGUAMARGA",
        "papel",
        "Calle de Alfamar, 10",
    )
    vidrio = por_codigo["40000003400069"]  # código numérico distinto del tag, sin dirección
    assert vidrio.tag == "004000000343AE52" and vidrio.fraccion == "vidrio"
    assert vidrio.municipio == "Níjar" and vidrio.direccion == ""
    assert por_codigo["004000000343AD44"].direccion == "AL-5106"
    sin_residuo = por_codigo["004000000343B020"]
    assert sin_residuo.residuo == "" and sin_residuo.fraccion is None
    assert sin_residuo.municipio == "Níjar" and sin_residuo.direccion == "Calle de la Cuevas, 517"
    assert por_codigo["004000000343ADD3"].fraccion is None
    assert inv.recuento_por_area == {"AGUAMARGA": 4, "STOCK EN BASE": 2}
    assert inv.resumen()["por_fraccion"]["vidrio"] == 2


def test_recuento_que_no_cuadra_se_rechaza():
    roto = PAGINA_1.replace("4 Contenedores\n RESIDUO: PAPEL.", "5 Contenedores\n RESIDUO: PAPEL.")
    with pytest.raises(InventarioSigeusError, match="no cuadran"):
        parsear_inventario([roto, PAGINA_2])


def test_total_de_portada_que_no_cuadra_se_rechaza():
    with pytest.raises(InventarioSigeusError, match="declara 6"):
        parsear_inventario([PAGINA_1])


def test_otro_documento_se_rechaza():
    with pytest.raises(InventarioSigeusError, match="No parece"):
        parsear_inventario(["Factura\nTotal 100"])


def test_metadatos_del_inventario():
    inv = parsear_inventario([PAGINA_1, PAGINA_2])
    por_codigo = {c.codigo: c for c in inv.contenedores}
    meta = metadatos_inventario(por_codigo["004000000343B020"])
    assert meta["fuente"] == "sigeus" and meta["en_inventario"] is True
    assert meta["en_almacen"] is True and meta["fraccion_desconocida"] is True
    meta = metadatos_inventario(por_codigo["40000003400069"])
    assert meta["en_almacen"] is False and meta["tag"] == "004000000343AE52"
    assert meta["zona_nombre"] == "Aguamarga"


# ------------------------------------------------- exportación a Excel ------
def _xlsx(filas: list[list]) -> bytes:
    import io

    from openpyxl import Workbook

    libro = Workbook()
    hoja = libro.active
    for fila in filas:
        hoja.append(fila)
    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()


CABECERA_EXCEL = [
    "Código", "Tag", "Residuo", "PaP", "Cierre", "Volumétrico", "Tipo contenedor", "Dato 1",
    "Dato 2", "Área", "Municipio", "Pedanía", "Dirección", "Número", "Código postal",
    "Fecha creación", "Punto de recogida", "Observaciones ubicacion",
    "Fecha de la última recogida", "Observaciones de la última recogida",
    "Fecha del último lavado", "Rutas", "Vecino", "Última fecha volumétrico",
    "% batería volumétrico",
]  # fmt: skip


def _fila_excel(codigo: str, **campos) -> list:
    from datetime import datetime

    base = {
        "Código": codigo,
        "Tag": codigo,
        "Residuo": "RESTO.",
        "PaP": False,
        "Cierre": False,
        "Volumétrico": False,
        "Tipo contenedor": "ROTOTANK C/LR 3000L.",
        "Dato 1": "RUTA C/LR2",
        "Dato 2": "L-X-V",
        "Área": "SAN ISIDRO",
        "Municipio": "Níjar",
        "Pedanía": "San Isidro de Níjar",
        "Dirección": "Calle Ficticia",
        "Número": "7",
        "Código postal": "04117",
        "Fecha creación": datetime(2021, 11, 6, 7, 35),
        "Punto de recogida": 660,
        "Observaciones ubicacion": None,
        "Fecha de la última recogida": datetime(2026, 11, 28, 7, 10, 32),
        "Observaciones de la última recogida": "Asociada por TAG.",
        "Fecha del último lavado": "2026-11-24 07:18:55",
        "Rutas": "RUTA RESTO2A S.ISIDRO.; RUTA PORTER2 FESTIVOS",
        "Vecino": "PERSONA FICTICIA",
        "Última fecha volumétrico": None,
        "% batería volumétrico": 0,
    }
    base.update(campos)
    return [base[c] for c in CABECERA_EXCEL]


class TestExcel:
    def _contenido(self) -> bytes:
        from datetime import datetime

        return _xlsx(
            [
                CABECERA_EXCEL,
                _fila_excel("004000000343B12B"),
                _fila_excel(
                    "40000003400044",
                    Tag="004000000343AFE0",
                    Residuo="VIDRIO.",
                    **{
                        "Volumétrico": True,
                        "Última fecha volumétrico": datetime(2026, 11, 30, 8, 56),
                        "% batería volumétrico": 100,
                        "Número": None,
                    },
                ),
                _fila_excel("004000000343B0FC", Residuo=None, **{"Área": None}),
                [None] * len(CABECERA_EXCEL),
            ]
        )

    def test_lee_la_exportacion(self):
        from nijar_dti.connectors.sigeus_inventario import leer_inventario

        inv = leer_inventario(self._contenido())
        assert inv.formato == "xlsx" and len(inv.contenedores) == 3
        a, b, c = inv.contenedores
        assert a.fraccion == "resto" and a.direccion == "Calle Ficticia, 7"
        assert a.rutas == ("RUTA RESTO2A S.ISIDRO.", "RUTA PORTER2 FESTIVOS")
        assert a.ruta == "RUTA C/LR2" and a.dias_recogida == "L-X-V"
        assert a.ultima_recogida is not None and a.ultima_recogida.day == 28
        assert a.ultimo_lavado is not None and a.ultimo_lavado.day == 24  # texto → fecha
        assert a.asociacion_ultima_recogida == "Asociada por TAG"
        assert a.punto_recogida == "660" and not a.volumetrico
        assert b.tag == "004000000343AFE0" and b.volumetrico and b.bateria_volumetrico_pct == 100
        assert b.direccion == "Calle Ficticia" and b.fraccion == "vidrio"
        assert c.fraccion is None and c.area == ""
        assert "PERSONA FICTICIA" not in repr(inv)
        r = inv.resumen()
        assert r["con_sensor_volumetrico"] == 1 and r["con_ultimo_lavado"] == 3
        assert r["avisos"] == ["1 contenedores sin área"]

    def test_metadatos_sin_campos_vacios(self):
        from nijar_dti.connectors.sigeus_inventario import leer_inventario
        from nijar_dti.services.residuos_sigeus_service import metadatos_inventario

        a, b, _ = leer_inventario(self._contenido()).contenedores
        meta = metadatos_inventario(a)
        assert meta["tipo"] == "ROTOTANK C/LR 3000L." and meta["codigo_postal"] == "04117"
        assert meta["ultimo_lavado"].startswith("2026-11-24T07:18:55+01:00")
        assert "volumetrico" not in meta and "ubicacion" not in meta
        assert metadatos_inventario(b)["volumetrico"]["bateria_pct"] == 100

    def test_rechaza_otro_excel_y_formatos(self):
        from nijar_dti.connectors.sigeus_inventario import (
            InventarioSigeusError,
            leer_inventario,
        )

        with pytest.raises(InventarioSigeusError, match="faltan columnas"):
            leer_inventario(_xlsx([["Nombre", "Apellidos"], ["a", "b"]]))
        with pytest.raises(InventarioSigeusError, match="no contiene"):
            leer_inventario(_xlsx([CABECERA_EXCEL]))
        with pytest.raises(InventarioSigeusError, match="Formato no reconocido"):
            leer_inventario(b"hola")
        with pytest.raises(InventarioSigeusError, match="No se puede leer"):
            leer_inventario(b"PK\x03\x04roto")
