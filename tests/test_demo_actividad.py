"""Actividad de demostración: generación solo fuera de producción y purga segura."""

from __future__ import annotations

import argparse
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from nijar_dti.data.seeds.demo_data import (
    generar_interacciones_chatbot_seed,
    generar_visitas_totem_seed,
    generar_visitas_web_app_seed,
)
from nijar_dti.services import demo_actividad_service as svc
from nijar_dti.workers import purgar_demo_actividad as worker


def _ajustes(monkeypatch, *, produccion: bool, demo: bool | None):
    monkeypatch.setattr(
        svc,
        "get_settings",
        lambda: SimpleNamespace(is_production=produccion, demo_actividad=demo),
    )


class TestGeneracionPermitida:
    def test_produccion_no_genera(self, monkeypatch):
        _ajustes(monkeypatch, produccion=True, demo=None)
        assert svc.generacion_permitida() is False

    def test_desarrollo_genera(self, monkeypatch):
        _ajustes(monkeypatch, produccion=False, demo=None)
        assert svc.generacion_permitida() is True

    def test_valor_explicito_manda(self, monkeypatch):
        _ajustes(monkeypatch, produccion=True, demo=True)
        assert svc.generacion_permitida() is True
        _ajustes(monkeypatch, produccion=False, demo=False)
        assert svc.generacion_permitida() is False


class TestHuellasDelSeed:
    """Si el seed cambia cómo marca sus filas, la purga dejaría de encontrarlas."""

    def test_visitas_totem(self):
        datos = generar_visitas_totem_seed() + generar_visitas_totem_seed(dias=21, num=240)
        assert datos
        for d in datos:
            assert d["canal"] in svc.CANALES_TOTEM_DEMO
            assert d["visitante_hash"] in svc.HUELLAS_TOTEM_DEMO

    def test_visitas_web(self):
        datos = generar_visitas_web_app_seed(["r1", "r2"])
        assert datos
        for d in datos:
            assert d["tipo"] in svc.TIPOS_WEB_DEMO
            assert d["visitante_hash"] in svc.HUELLAS_WEB_DEMO

    def test_chatbot(self):
        datos = generar_interacciones_chatbot_seed()
        assert datos
        assert all(d["sesion_id"].startswith(svc.PREFIJO_SESION_DEMO) for d in datos)

    def test_huellas_no_se_solapan(self):
        assert not svc.HUELLAS_TOTEM_DEMO & svc.HUELLAS_WEB_DEMO


class TestCondiciones:
    def _sql(self, cond) -> str:
        return str(
            cond.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
        )

    def test_chatbot_usa_prefijo_escapado(self):
        sql = self._sql(svc.condicion_chatbot_demo())
        assert "LIKE" in sql and "demo-session-" in sql and "ESCAPE" in sql

    def test_totem_exige_canal_y_huella(self):
        sql = self._sql(svc.condicion_totem_demo())
        assert "canal" in sql and "visitante_hash" in sql and "tipo" in sql


async def test_purgar_rechaza_categoria_desconocida():
    with pytest.raises(ValueError):
        await svc.purgar(None, ("totem", "todo"))  # type: ignore[arg-type]


class TestWorker:
    def test_categorias_validas(self):
        assert worker._categorias(" Totem, chatbot ") == ("totem", "chatbot")

    @pytest.mark.parametrize("texto", ["", "eventos", "totem,eventos"])
    def test_categorias_invalidas(self, texto):
        with pytest.raises(argparse.ArgumentTypeError):
            worker._categorias(texto)

    def test_formato_miles(self):
        assert worker._n(1234567) == "1.234.567"
