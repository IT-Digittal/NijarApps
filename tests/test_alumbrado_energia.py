"""Consumo real del alumbrado (telegestión WeLight) en el histórico y en los paneles."""

from __future__ import annotations

from datetime import date, timedelta

from nijar_dti.services import alumbrado_energia_service as ae
from nijar_dti.services import metricas_historicas_service as mh
from nijar_dti.services.alumbrado_energia_service import (
    ConsumoMes,
    DatosEnergia,
    FilaCuadroMes,
)

HOY = date(2026, 12, 26)


def _datos() -> DatosEnergia:
    """CM-1 y CM-2 en los dos años; CM-3 nuevo en 2026; CM-4 con noviembre de 2025 a medias."""
    filas = [
        FilaCuadroMes("CM-1", "2025-11", 1000.0, 30, 12.5),
        FilaCuadroMes("CM-2", "2025-11", 2000.0, 30),
        FilaCuadroMes("CM-4", "2025-11", 100.0, 10),
        FilaCuadroMes("CM-1", "2026-11", 1500.0, 30, 13.0),  # +50 %, +500 kWh → subida
        FilaCuadroMes("CM-2", "2026-11", 2100.0, 29),  # +5 %
        FilaCuadroMes("CM-3", "2026-11", 800.0, 30),  # nuevo: no compara
        FilaCuadroMes("CM-4", "2026-11", 900.0, 30),  # el año anterior no estaba completo
        FilaCuadroMes("CM-1", "2026-12", 1200.0, 25),  # mes en curso
    ]
    return DatosEnergia(
        filas=filas,
        dias_por_mes={"2025-11": 30, "2026-11": 30, "2026-12": 25},
        diario=[(HOY - timedelta(days=i), 160.0, 4) for i in range(3, -1, -1)],
        nombres={
            "CM-1": ("Plaza", "Níjar"),
            "CM-2": ("Puerto", "San José"),
            "CM-3": ("Nuevo", "Níjar"),
        },
    )


class TestMeses:
    def test_mes_completo_con_margen(self):
        assert ConsumoMes("2026-11", 1.0, 28, 1).completo
        assert not ConsumoMes("2026-11", 1.0, 27, 1).completo
        assert ConsumoMes("2026-02", 1.0, 26, 1).completo  # febrero de 28 días

    def test_totales_por_mes(self):
        m = {x.periodo: x for x in ae.meses(_datos())}
        assert m["2026-11"].kwh == 5300.0 and m["2026-11"].cuadros == 4
        assert m["2025-11"].kwh == 3100.0
        assert [x.periodo for x in ae.meses(_datos())] == ["2025-11", "2026-11", "2026-12"]

    def test_ultimo_mes_completo_no_toma_el_mes_en_curso(self):
        assert ae.ultimo_mes_completo(_datos(), HOY).periodo == "2026-11"
        # en enero, diciembre aún no está completo (25 días de 31)
        assert ae.ultimo_mes_completo(_datos(), date(2027, 1, 2)).periodo == "2026-11"
        assert ae.ultimo_mes_completo(DatosEnergia(), HOY) is None


class TestInteranual:
    def test_solo_cuadros_comunes_y_completos(self):
        ia = ae.interanual(_datos(), "2026-11")
        assert ia.cuadros == 2  # CM-3 es nuevo y CM-4 no tenía noviembre de 2025 completo
        assert (ia.kwh, ia.kwh_anterior) == (3600.0, 3000.0)
        assert ia.var_pct == 20.0
        assert ia.anterior == "2025-11"

    def test_sin_anio_anterior(self):
        assert ae.interanual(_datos(), "2025-11") is None

    def test_por_cuadro_y_subidas(self):
        cuadros = ae.cuadros_mes(_datos(), "2026-11")
        assert [c.codigo for c in cuadros] == ["CM-2", "CM-1", "CM-4", "CM-3"]
        por = {c.codigo: c for c in cuadros}
        assert por["CM-1"].var_pct == 50.0 and por["CM-1"].zona == "Níjar"
        assert por["CM-3"].kwh_anterior is None and por["CM-4"].kwh_anterior is None
        assert por["CM-4"].nombre == "CM-4"  # sin cuadro en el inventario
        assert [c.codigo for c in ae.subidas(cuadros)] == ["CM-1"]

    def test_subida_pequena_no_cuenta(self):
        d = DatosEnergia(
            filas=[
                FilaCuadroMes("CM-9", "2025-11", 100.0, 30),
                FilaCuadroMes("CM-9", "2026-11", 200.0, 30),  # +100 % pero solo +100 kWh
            ]
        )
        assert ae.subidas(ae.cuadros_mes(d, "2026-11")) == []

    def test_por_zona(self):
        zonas = ae.por_zona(ae.cuadros_mes(_datos(), "2026-11"))
        assert zonas[0] == ("Níjar", 2300.0, 2)
        assert ("Sin núcleo", 900.0, 1) in zonas


class TestResumenApi:
    def test_sin_datos(self):
        r = ae.componer_resumen(DatosEnergia(), 0.15, HOY)
        assert not r.hay_datos and r.cuadros == []

    def test_con_datos(self):
        r = ae.componer_resumen(_datos(), 0.15, HOY)
        assert r.hay_datos and r.ultimo_mes.periodo == "2026-11"
        assert r.coste_ultimo_mes_eur == 795.0
        assert r.interanual.var_pct == 20.0 and r.interanual.cuadros == 2
        assert r.mes_en_curso.periodo == "2026-12" and r.dias_mes_en_curso == 25
        assert r.proyeccion_mes_kwh == 1488.0  # 1200 / 25 × 31
        assert r.acumulado_anio_kwh == 6500.0
        assert r.subidas == ["CM-1"]
        assert r.ultimo_dia == HOY and len(r.diario) == 4
        assert r.por_zona[0].zona == "Níjar" and r.por_zona[0].coste_eur == 345.0

    def test_recomendaciones(self):
        recs = ae.recomendaciones(_datos(), HOY)
        titulos = [r.titulo for r in recs]
        assert any("más consumen que hace un año" in t for t in titulos)
        assert any("sube frente al año anterior" in t for t in titulos)  # +20 % común
        assert all(r.area == "Alumbrado público" for r in recs)
        assert "CM-1" in recs[0].justificacion
        assert ae.recomendaciones(DatosEnergia(), HOY) == []


class TestHistoricoMensual:
    def test_welight_es_origen_real(self):
        assert mh.es_real("welight")

    async def test_capturador_prefiere_welight(self, monkeypatch):
        async def consumo(db, periodo):
            return ConsumoMes(periodo, 123456.7, 30, 170)

        monkeypatch.setattr(ae, "consumo_mes", consumo)
        valores = await mh._capturar_alumbrado(None, "2026-11")
        assert [(v.indicador, v.valor, v.origen) for v in valores] == [
            ("consumo_kwh", 123456.7, "welight")
        ]

    async def test_mes_incompleto_cae_a_datadis(self, monkeypatch):
        async def consumo(db, periodo):
            return ConsumoMes(periodo, 5000.0, 12, 170)

        async def sin_cups(db, *, alumbrado):
            return []

        monkeypatch.setattr(ae, "consumo_mes", consumo)
        monkeypatch.setattr(mh, "_cups_reales", sin_cups)
        assert await mh._capturar_alumbrado(None, "2026-11") == []
