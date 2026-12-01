"""Tests del inventario de contenedores desde la API de siGEUS (``GetListFilteredAsync``).

Sin base de datos ni red: las filas imitan la respuesta real (recortada) con
códigos y direcciones ficticios.
"""

from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest

from nijar_dti.connectors.sigeus import PARAMS_CONTENEDORES, RUTA_CONTENEDORES, ClienteSigeus
from nijar_dti.connectors.sigeus_inventario import (
    InventarioSigeusError,
    leer_inventario,
    parsear_contenedores_api,
)
from nijar_dti.services import residuos_sigeus_service as servicio
from nijar_dti.services.direccion_panel_service import componer_panel_residuos_sigeus
from nijar_dti.services.direccion_service import _semaforo_residuos
from nijar_dti.services.residuos_sigeus_service import metadatos_inventario
from tests.test_residuos_sigeus import DIA, TestPanel, _overview


def _fila(codigo: str, **campos: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "active": True,
        "code": codigo,
        "tag": codigo,
        "garbage": "RESTO.",
        "garbageId": 4,
        "area": "CAMPOHERMOSO",
        "address": "Calle Ficticia",
        "number": "7",
        "municipality": "Níjar",
        "containerType": "CONTENUR OVAL C/LR 3000L.",
        "capacity": 3000,
        "data1": "RUTA C/LR1",
        "data2": None,
        "routes": "RUTA RESTO1A C.HERMOSO.; RUTA PORTER1 FESTIVOS",
        "urbanAreaSig": "Campohermoso",
        "postalCode": "04110",
        "collectionPointId": 660,
        "ubicObservations": "",
        "fromDate": "2021-11-06T07:35:00",
        "lastCollectionDate": "2026-11-28T07:10:32",
        "lastCollectionObservation": "Asociada por GPS.",
        "lastWashDate": "2026-11-24T07:18:55",
        "isContainerVolumetric": False,
        "volumetricLastMeasurementDate": None,
        "volumetricBatteryPercent": 0,
        "volumetricDistancePercent": 0,
        "latitude": 36.936034,
        "longitude": -2.130432,
        "realLatitude": 36.93604883333333,
        "realLongitude": -2.1303905,
        "neighbour": "PERSONA FICTICIA",
    }
    base.update(campos)
    return base


FILAS = [
    _fila("004000000343B12B"),
    _fila(
        "40000003400044",
        tag="004000000343AFE0",
        garbage="VIDRIO.",
        number="",
        isContainerVolumetric=True,
        volumetricLastMeasurementDate="2026-11-30T08:56:33",
        volumetricBatteryPercent=100,
    ),
    _fila("004000000343B0FC", garbage=None, area="", latitude=0.0, longitude=0.0),
    _fila("004000000343B0FD", latitude=40.4, longitude=-3.7),  # fuera del término
    _fila("004000000343B0FE", active=False),
]


class TestParser:
    def test_lee_la_respuesta(self):
        inv = parsear_contenedores_api(FILAS)
        assert inv.formato == "json" and len(inv.contenedores) == 4
        a, b, c, d = inv.contenedores
        assert (a.latitud, a.longitud) == (36.936034, -2.130432)
        assert a.direccion == "Calle Ficticia, 7" and a.fraccion == "resto"
        assert a.rutas == ("RUTA RESTO1A C.HERMOSO.", "RUTA PORTER1 FESTIVOS")
        assert a.ruta == "RUTA C/LR1" and a.dias_recogida == "" and a.capacidad_l == 3000
        assert a.pedania == "Campohermoso" and a.punto_recogida == "660"
        assert a.ultima_recogida is not None and a.ultima_recogida.day == 28
        assert a.asociacion_ultima_recogida == "Asociada por GPS"
        assert a.ultimo_lavado is not None and a.alta is not None and a.alta.year == 2021
        assert b.tag == "004000000343AFE0" and b.fraccion == "vidrio"
        assert b.direccion == "Calle Ficticia" and b.volumetrico
        assert b.bateria_volumetrico_pct == 100 and b.lectura_volumetrico is not None
        assert c.fraccion is None and c.latitud is None  # siGEUS usa 0 = sin posición
        assert d.latitud is None and d.longitud is None
        assert "PERSONA FICTICIA" not in repr(inv)
        r = inv.resumen()
        assert r["con_posicion"] == 2 and r["con_sensor_volumetrico"] == 1
        assert r["avisos"] == [
            "1 contenedores inactivos: se ignoran",
            "2 contenedores sin posición válida",
            "1 contenedores sin área",
        ]

    def test_leer_inventario_reconoce_el_json(self):
        contenido = "﻿\n".encode() + json.dumps(FILAS).encode()
        assert leer_inventario(contenido).formato == "json"
        envuelto = json.dumps({"data": FILAS[:1]}).encode()
        assert len(leer_inventario(envuelto).contenedores) == 1

    def test_rechaza_otros_json(self):
        with pytest.raises(InventarioSigeusError, match="No se puede leer"):
            leer_inventario(b"[roto")
        with pytest.raises(InventarioSigeusError, match="lista de contenedores"):
            leer_inventario(b"[]")
        with pytest.raises(InventarioSigeusError, match="falta «code»"):
            leer_inventario(b'[{"nombre": "x"}]')
        with pytest.raises(InventarioSigeusError, match="activos"):
            parsear_contenedores_api([_fila("X", active=False)])

    def test_metadatos_con_posicion_y_capacidad(self):
        a, *_, c, _d = parsear_contenedores_api(FILAS).contenedores
        meta = metadatos_inventario(a)
        assert meta["posicion"] == "inventario" and meta["capacidad_l"] == 3000
        assert "posicion" not in metadatos_inventario(c)
        assert "PERSONA FICTICIA" not in json.dumps(meta, ensure_ascii=False)


class TestCliente:
    async def test_llama_a_la_rejilla_sin_filtros(self, monkeypatch):
        llamadas: list[tuple[str, dict[str, Any]]] = []

        async def falso_get(self, ruta, params=None):
            llamadas.append((ruta, params))
            return FILAS

        monkeypatch.setattr(ClienteSigeus, "get", falso_get)
        cliente = ClienteSigeus(usuario="u", password="p")
        assert await cliente.contenedores() == FILAS
        ruta, params = llamadas[0]
        assert ruta == RUTA_CONTENEDORES == "api/cnt/containers/GetListFilteredAsync"
        assert params == PARAMS_CONTENEDORES and params["active"] == "true"


class _Resultado:
    def __init__(self, valor: int) -> None:
        self.valor = valor

    def scalar_one(self) -> int:
        return self.valor


class _BD:
    def __init__(self, guardados: int) -> None:
        self.guardados = guardados

    async def execute(self, _consulta):
        return _Resultado(self.guardados)


class TestSincronizarInventario:
    async def _ejecutar(self, monkeypatch, guardados: int, filas: list[dict[str, Any]]):
        from nijar_dti.services import sigeus_service

        importados: list[Any] = []

        async def falso_inventario():
            return parsear_contenedores_api(filas)

        async def falso_importar(_db, inv):
            importados.append(inv)
            return {"contenedores": len(inv.contenedores)}

        monkeypatch.setattr(sigeus_service, "inventario_contenedores", falso_inventario)
        monkeypatch.setattr(servicio, "importar_inventario", falso_importar)
        resultado = await servicio.sincronizar_inventario(_BD(guardados))  # type: ignore[arg-type]
        return resultado, importados

    async def test_importa_si_la_respuesta_esta_completa(self, monkeypatch):
        resultado, importados = await self._ejecutar(monkeypatch, 4, FILAS)
        assert resultado == {"contenedores": 4} and len(importados) == 1

    async def test_primera_carga_sin_inventario_previo(self, monkeypatch):
        resultado, importados = await self._ejecutar(monkeypatch, 0, FILAS[:1])
        assert resultado == {"contenedores": 1} and importados

    async def test_no_importa_una_respuesta_incompleta(self, monkeypatch):
        resultado, importados = await self._ejecutar(monkeypatch, 1176, FILAS)
        assert not importados
        assert "4 contenedores de 1176" in resultado["inventario_error"]


class TestMapaPanel:
    def _c(self, zona: str, recogida: str, lat: float = 36.9, lon: float = -2.1):
        return SimpleNamespace(
            zona_id=zona,
            latitud=lat,
            longitud=lon,
            fraccion="resto",
            tiene_sensor=False,
            metadatos={"zona_nombre": zona.title(), "ultima_recogida": recogida},
        )

    def test_color_de_cada_zona_segun_fuera_de_plazo(self):
        al_dia, tarde = "2026-11-29T06:00:00+01:00", "2026-11-01T06:00:00+01:00"
        cont = [
            *(self._c("aguamarga", al_dia) for _ in range(3)),
            *(self._c("campo", al_dia) for _ in range(4)),
            self._c("campo", tarde),
            self._c("nijar", tarde),
        ]
        o = _overview(fuente="sigeus", ultimo_dia=DIA, dias_sin_datos=0)
        dias = [TestPanel()._dia(date(2026, 11, 30), 310, 245)]
        panel = componer_panel_residuos_sigeus(o, _semaforo_residuos(o), dias, cont, {}, [])
        mapa = {b.titulo: b for b in panel.bloques}["Contenedores del inventario por zona"]
        por_zona = {p["nombre"]: p for p in mapa.items}
        assert por_zona["Aguamarga"]["estado"] == "verde"
        assert por_zona["Campo"]["estado"] == "ambar"  # 1 de 5
        assert por_zona["Campo"]["texto"] == "5 contenedores · 1 fuera de plazo"
        assert por_zona["Nijar"]["estado"] == "rojo"  # 1 de 1
        assert mapa.pie == "9 de 9 contenedores con posición"
