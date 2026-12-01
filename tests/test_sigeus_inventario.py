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
