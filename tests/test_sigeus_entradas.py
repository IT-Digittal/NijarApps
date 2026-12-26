"""Tests de las descargas en planta de siGEUS (Plantas → Entradas), sin red ni BD."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from nijar_dti.connectors.sigeus import (
    RECURSOS_ENTRADAS_NIJAR,
    RUTA_ENTRADAS_PLANTA,
    ClienteSigeus,
    construir_params_entradas,
    parsear_entradas,
    rango_dia,
    resumen_entradas,
)
from nijar_dti.schemas.verticales import ResiduosOverview
from nijar_dti.services.direccion_panel_service import componer_panel_residuos_sigeus
from nijar_dti.services.direccion_service import _semaforo_residuos
from nijar_dti.services.residuos_sigeus_service import fila_entrada_planta

DIA = date(2026, 11, 30)


def _entrada(id_: int, fin: str, kg: float, garbage_id: int, garbage: str, **extra):
    fila = {
        "id": id_,
        "startDate": "2026-11-30T05:10:00",
        "endDate": fin,
        "weight": kg,
        "pickupsWeight": 120.0,
        "pickupsNumber": 85,
        "garbageId": garbage_id,
        "garbage": garbage,
        "ler": "200301",
        "landfillId": 2,
        "landfillName": "PLANTA TRANSFERENCIA NIJAR",
        "municipality": "NIJAR",
        "equipmentResourceId": 14,
        "resourceRegistration": "0000 XXX",
        "resourceType": "RECOLECTOR C/L",
        "routeName": "RUTA RESTO PRUEBA",
        "routeCode": "R1",
        "weightDetourPercent": 3.5,
        "staffResource": "NOMBRE FICTICIO",
    }
    fila.update(extra)
    return fila


FILAS = [
    _entrada(2, "2026-11-30T11:45:00", 8200.0, 4, "RESTO."),
    _entrada(1, "2026-11-30T09:15:00", 6100.0, 4, "RESTO."),
    _entrada(3, "2026-11-30T12:30:00", 950.0, 2, "PAPEL.", landfillName="PLANTA CARTON"),
    _entrada(4, "2026-11-30T13:00:00", 400.0, 5, "MEZCLA DE RESIDUOS."),
    _entrada(5, "2026-12-01T00:20:00", 3000.0, 4, "RESTO."),  # otro día local
    {"sin": "id"},
    "basura",
]


class TestParseo:
    def test_parsea_sin_datos_personales_y_ordena(self):
        entradas = parsear_entradas(FILAS)
        assert [e.entrada_id for e in entradas] == [1, 2, 3, 4, 5]
        e = entradas[0]
        assert e.kg_planta == 6100.0 and e.kg_ruta == 120.0 and e.levantamientos == 85
        assert e.fraccion == "resto" and e.planta == "PLANTA TRANSFERENCIA NIJAR"
        assert e.fin is not None and e.fin.hour == 9 and e.fin.date() == DIA
        assert "NOMBRE FICTICIO" not in repr(entradas)
        assert entradas[3].fraccion is None  # mezcla: sin fracción normalizada

    def test_peso_negativo_se_anula(self):
        (e,) = parsear_entradas([_entrada(9, "2026-11-30T10:00:00", -50.0, 4, "RESTO.")])
        assert e.kg_planta == 0.0

    def test_resumen(self):
        r = resumen_entradas(parsear_entradas(FILAS[:4]))
        assert r["descargas"] == 4 and r["kg_planta"] == 15650.0
        assert r["kg_por_fraccion"] == {"resto": 14300.0, "papel": 950.0, "otros": 400.0}
        assert r["kg_por_planta"]["PLANTA CARTON"] == 950.0

    def test_parametros_del_panel(self):
        desde, hasta = rango_dia(DIA)
        p = construir_params_entradas(desde, hasta)
        assert p["dateFrom"] == "2026-11-29T23:00:00.000Z"
        assert p["dateTo"] == "2026-11-30T22:59:59.000Z"
        assert p["garbageId"] == p["landfillId"] == "undefined"

    def test_fila_para_la_bd(self):
        (e, *_) = parsear_entradas(FILAS)
        fila = fila_entrada_planta(DIA, e)
        assert fila["sigeus_id"] == 1 and fila["fecha"] == DIA and fila["kg_planta"] == 6100.0
        assert "NOMBRE" not in repr(fila)


class TestCliente:
    async def test_entradas_dia_filtra_por_descarga(self, monkeypatch):
        cliente = ClienteSigeus("u", "p")
        llamadas = []

        async def falso_post(ruta, json_body=None, params=None):
            llamadas.append((ruta, json_body, params))
            return FILAS

        monkeypatch.setattr(cliente, "post", falso_post)
        entradas = await cliente.entradas_dia(DIA)
        assert [e.entrada_id for e in entradas] == [1, 2, 3, 4]
        ruta, cuerpo, params = llamadas[0]
        assert ruta == RUTA_ENTRADAS_PLANTA and cuerpo == list(RECURSOS_ENTRADAS_NIJAR)
        assert params["dateFrom"].endswith("Z")


class TestPanel:
    def _dia(self, fecha: date, kg: float | None):
        return SimpleNamespace(
            fecha=fecha,
            recogidas=300,
            contenedores=240,
            vehiculos=2,
            pesadas_negativas=0,
            sin_asociar=0,
            kg_planta=kg,
            descargas_planta=4 if kg is not None else None,
            detalle={
                "por_fraccion": {"resto": 300},
                "planta": {"kg_por_fraccion": {"resto": (kg or 0) - 400, "otros": 400}},
            },
        )

    def _overview(self) -> ResiduosOverview:
        return ResiduosOverview(
            total=2,
            con_sensor=0,
            pct_sensor=0.0,
            llenado_alto=0,
            llenado_medio_pct=0.0,
            rutas=2,
            por_fraccion={"resto": 2},
            fuente="sigeus",
            ultimo_dia=DIA,
            dias_sin_datos=0,
        )

    def test_toneladas_de_planta_en_el_panel(self):
        dias = [self._dia(date(2026, 11, 28), None), self._dia(date(2026, 11, 29), 15000.0)]
        dias.append(self._dia(DIA, 15650.0))
        o = self._overview()
        panel = componer_panel_residuos_sigeus(o, _semaforo_residuos(o), dias, [], {}, [])
        bloques = {b.titulo: b for b in panel.bloques}
        diario = bloques["Toneladas descargadas en planta cada día"]
        assert diario.origen == "real" and diario.series[0].valores == [15.0, 15.7]
        assert diario.etiquetas == ["29/11", "30/11"]
        fr = bloques["Toneladas por fracción"]
        assert [i["nombre"] for i in fr.items] == ["Resto", "Mezcla y otros"]
        kpis = {k.etiqueta: k for k in panel.kpis}
        assert kpis["Toneladas a planta"].valor == "15,7"
        assert "4 viajes" in (kpis["Toneladas a planta"].detalle or "")

    def test_sin_descargas_queda_pendiente(self):
        o = self._overview()
        panel = componer_panel_residuos_sigeus(
            o, _semaforo_residuos(o), [self._dia(DIA, None)], [], {}, []
        )
        bloques = {b.titulo: b for b in panel.bloques}
        assert bloques["Toneladas descargadas en planta cada día"].tipo == "pendiente"
        assert {k.etiqueta: k for k in panel.kpis}["Toneladas a planta"].valor == "—"


def test_relectura_no_pierde_datos():
    """Releer la última semana solo sustituye lo guardado si trae al menos lo mismo."""
    from nijar_dti.services.residuos_sigeus_service import DIAS_RELECTURA, relectura_completa

    assert DIAS_RELECTURA >= 2
    assert relectura_completa(13, 12)  # llegó una descarga tarde
    assert relectura_completa(12, 12)
    assert relectura_completa(0, None)  # día sin datos guardados
    assert not relectura_completa(0, 12)  # respuesta vacía por un fallo: no borrar
    assert not relectura_completa(8, 12)
