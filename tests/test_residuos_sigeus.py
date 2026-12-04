"""Tests del volcado de siGEUS a la vertical Residuos (sin base de datos ni red)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from nijar_dti.connectors.sigeus import contenedores_desde_eventos, parsear_eventos
from nijar_dti.data.seed_loader import _es_real
from nijar_dti.schemas.verticales import ResiduosOverview
from nijar_dti.services.direccion_panel_service import componer_panel_residuos_sigeus
from nijar_dti.services.direccion_service import _semaforo_residuos
from nijar_dti.services.residuos_sigeus_service import (
    fila_contenedor,
    fila_recogida_diaria,
    zona_de_area,
)
from nijar_dti.workers.sincronizar_sigeus import MAX_DIAS, dias_a_sincronizar
from tests.test_sigeus import FILAS

DIA = date(2026, 11, 30)


def _overview(**campos) -> ResiduosOverview:
    base = {
        "total": 3,
        "con_sensor": 0,
        "pct_sensor": 0.0,
        "llenado_alto": 0,
        "llenado_medio_pct": 0.0,
        "rutas": 2,
        "por_fraccion": {"resto": 2, "papel": 1},
    }
    base.update(campos)
    return ResiduosOverview(**base)


class TestZonas:
    def test_zonas_conocidas_usan_los_ids_de_la_plataforma(self):
        assert zona_de_area("CAMPOHERMOSO") == ("campo", "Campohermoso")
        assert zona_de_area("NIJAR") == ("nijar", "Níjar casco")
        assert zona_de_area("ALBARICOQUES")[0] == "albar"

    def test_zonas_nuevas_con_slug(self):
        assert zona_de_area("SAN ISIDRO") == ("san-isidro", "San Isidro")
        assert zona_de_area("POLIGONO S-OLALLA") == ("poligono-s-olalla", "Polígono S-Olalla")
        assert zona_de_area("") == ("sin-zona", "Sin zona")


class TestConversion:
    def test_fila_diaria_sin_datos_personales(self):
        fila = fila_recogida_diaria(DIA, parsear_eventos(FILAS))
        assert fila["fecha"] == DIA and fila["origen"] == "sigeus"
        assert fila["recogidas"] == 5 and fila["contenedores"] == 3
        assert fila["kg_total"] == 180.0 and fila["vehiculos"] == 2
        assert fila["pesadas_negativas"] == 1 and fila["sin_asociar"] == 1
        vehiculo = fila["detalle"]["vehiculos"][0]
        assert vehiculo["matricula"] == "2051 LSJ" and vehiculo["inicio"].startswith(
            "2026-11-30T04"
        )
        assert not any("personal" in k for k in fila) and "personal" not in repr(fila["detalle"])

    def test_fila_contenedor(self):
        conts = contenedores_desde_eventos(parsear_eventos(FILAS))
        fila = fila_contenedor(conts["004000000343AEB9"])
        assert fila["codigo"] == "004000000343AEB9"
        assert fila["zona_id"] == "san-isidro" and fila["fraccion"] == "resto"
        assert fila["tiene_sensor"] is False and fila["llenado_pct"] is None
        assert (fila["latitud"], fila["longitud"]) == (36.9119, -2.16859)
        meta = fila["metadatos"]
        assert meta["fuente"] == "sigeus" and meta["capacidad_l"] == 3000
        assert meta["zona_nombre"] == "San Isidro" and meta["ultima_recogida"].startswith("2026")

    def test_activo_real_no_se_toca_en_el_seed(self):
        assert _es_real({"fuente": "sigeus"}) and _es_real({"fuente": "welight"})
        assert not _es_real(None) and not _es_real({}) and not _es_real("x")


class TestSemaforo:
    def test_demo_sigue_usando_el_llenado(self):
        s = _semaforo_residuos(_overview(llenado_alto=25))
        assert s.estado == "ambar" and "≥ 80%" in s.indicador_clave

    def test_sigeus_al_dia_en_verde(self):
        o = _overview(
            fuente="sigeus",
            ultimo_dia=DIA,
            levantamientos_ultimo_dia=310,
            contenedores_ultimo_dia=245,
            vehiculos_ultimo_dia=6,
            dias_sin_datos=0,
        )
        s = _semaforo_residuos(o)
        assert s.estado == "verde"
        assert s.indicador_clave == "245 contenedores vaciados el 30/11 · 6 vehículos"

    def test_sigeus_sin_sincronizar_en_ambar(self):
        s = _semaforo_residuos(_overview(fuente="sigeus", dias_sin_datos=4, ultimo_dia=DIA))
        assert s.estado == "ambar" and "sincronización" in s.recomendacion
        assert "sin recogidas" in _semaforo_residuos(_overview(fuente="sigeus")).indicador_clave


class TestPanel:
    def _dia(self, fecha: date, recogidas: int, contenedores: int):
        return SimpleNamespace(
            fecha=fecha,
            recogidas=recogidas,
            contenedores=contenedores,
            vehiculos=2,
            pesadas_negativas=1,
            sin_asociar=1,
            detalle={
                "por_fraccion": {"resto": recogidas - 1, "papel": 1},
                "por_zona": {"SAN ISIDRO": recogidas},
                "vehiculos": [
                    {"matricula": "2051 LSJ", "tipo": "RECOLECTOR C/L", "recogidas": recogidas}
                ],
            },
        )

    def _contenedor(self, zona: str, lat: float, lon: float):
        return SimpleNamespace(
            zona_id=zona,
            latitud=lat,
            longitud=lon,
            fraccion="resto",
            metadatos={"zona_nombre": "San Isidro"},
        )

    def test_panel_con_datos_reales(self):
        dias = [self._dia(date(2026, 11, 29), 300, 240), self._dia(DIA, 310, 245)]
        cont = [
            self._contenedor("san-isidro", 36.91, -2.17),
            self._contenedor("san-isidro", 36.92, -2.16),
        ]
        o = _overview(fuente="sigeus", ultimo_dia=DIA, dias_sin_datos=0)
        panel = componer_panel_residuos_sigeus(o, _semaforo_residuos(o), dias, cont, {}, [])
        assert panel.modulo == "residuos"
        assert panel.hero.titulo == "El 30/11/2026 se vaciaron 245 contenedores con 2 camiones"
        assert panel.hero.anillo is not None and panel.hero.anillo.pct == 100.0
        titulos = {b.titulo: b for b in panel.bloques}
        linea = titulos["Contenedores vaciados cada día"]
        assert linea.origen == "real" and linea.series[0].valores == [300.0, 310.0]
        assert titulos["Recogidas por fracción"].items[0]["nombre"] == "Resto"
        mapa = titulos["Contenedores del inventario por zona"]
        assert mapa.items[0]["nombre"] == "San Isidro" and mapa.items[0]["lat"] == 36.915
        assert mapa.items[0]["texto"] == "2 contenedores"
        assert mapa.pie.startswith("2 de 2 contenedores con posición")
        sin_pos = SimpleNamespace(
            zona_id="x",
            latitud=None,
            longitud=None,
            fraccion="resto",
            metadatos={"fraccion_desconocida": True},
        )
        panel2 = componer_panel_residuos_sigeus(
            o, _semaforo_residuos(o), dias, [*cont, sin_pos], {}, []
        )
        inventario = {b.titulo: b for b in panel2.bloques}["Contenedores en servicio por fracción"]
        assert [(i["nombre"], i["valor"]) for i in inventario.items] == [
            ("Resto", 2),
            ("Sin fracción", 1),
        ]
        kpis = {k.etiqueta: k for k in panel.kpis}
        assert kpis["Contenedores vaciados"].valor == "245"
        assert kpis["Lecturas a revisar"].valor == "2"

    def test_panel_sin_recogidas_todavia(self):
        o = _overview(fuente="sigeus")
        panel = componer_panel_residuos_sigeus(o, _semaforo_residuos(o), [], [], {}, [])
        assert "falta la primera recogida" in panel.hero.titulo
        assert panel.bloques[0].tipo == "pendiente"


class TestDiasASincronizar:
    def test_por_defecto_ayer(self):
        assert dias_a_sincronizar(None, None, DIA) == [date(2026, 11, 29)]

    def test_dia_concreto(self):
        assert dias_a_sincronizar(date(2026, 11, 2), None, DIA) == [date(2026, 11, 2)]

    def test_rango_hasta_ayer_con_tope(self):
        dias = dias_a_sincronizar(None, date(2026, 11, 27), DIA)
        assert dias == [date(2026, 11, 27), date(2026, 11, 28), date(2026, 11, 29)]
        assert dias_a_sincronizar(None, DIA, DIA) == []
        assert len(dias_a_sincronizar(None, date(2020, 1, 1), DIA)) == MAX_DIAS


class TestPanelInventarioExcel:
    def _c(self, recogida: str | None, lavado: str | None, sensor: bool = False):
        meta = {"zona_nombre": "San Isidro"}
        if recogida:
            meta["ultima_recogida"] = recogida
        if lavado:
            meta["ultimo_lavado"] = lavado
        return SimpleNamespace(
            zona_id="san-isidro",
            latitud=None,
            longitud=None,
            fraccion="resto",
            tiene_sensor=sensor,
            metadatos=meta,
        )

    def test_sin_recoger_lavados_y_sensores(self):
        dia = TestPanel()._dia(DIA, 310, 245)
        cont = [
            self._c("2026-11-30T06:00:00+01:00", "2026-11-24T07:18:55+01:00", sensor=True),
            self._c("2026-11-20T06:00:00+01:00", "2026-09-01T07:00:00+02:00"),
            self._c("2026-11-23T08:00:00+01:00", None),  # 7 días justos: aún en plazo
            self._c(None, None),
        ]
        o = _overview(fuente="sigeus", ultimo_dia=DIA, dias_sin_datos=0)
        panel = componer_panel_residuos_sigeus(o, _semaforo_residuos(o), [dia], cont, {}, [])
        kpis = {k.etiqueta: k for k in panel.kpis}
        assert kpis["Sin recoger en su plazo"].valor == "1"
        assert "de 3 con fecha conocida" in kpis["Sin recoger en su plazo"].detalle
        zonas = {b.titulo: b for b in panel.bloques}["Contenedores sin recoger en su plazo"]
        assert zonas.items == [{"nombre": "San Isidro", "valor": 1, "texto": "1", "color": "coral"}]
        assert kpis["Lavados en 30 días"].valor == "1"
        assert "1 tienen sensor volumétrico" in panel.hero.subtitulo


class TestPanelFechaDeLosDatos:
    """Sin sincronización diaria, los plazos se calculan a la fecha de los datos."""

    def _c(self, recogida: str | None, lavado: str | None = None, fraccion: str = "resto"):
        meta = {"zona_nombre": "San Isidro"}
        if recogida:
            meta["ultima_recogida"] = recogida
        if lavado:
            meta["ultimo_lavado"] = lavado
        return SimpleNamespace(
            zona_id="san-isidro",
            latitud=36.91,
            longitud=-2.17,
            fraccion=fraccion,
            tiene_sensor=False,
            metadatos=meta,
        )

    def _panel(self, dias, cont, hoy):
        o = _overview(fuente="sigeus", ultimo_dia=None, dias_sin_datos=None)
        return componer_panel_residuos_sigeus(o, _semaforo_residuos(o), dias, cont, {}, [], hoy)

    def _inventario(self):
        return [
            self._c("2026-11-30T07:00:00+01:00", "2026-11-24T07:00:00+01:00"),  # recogido ayer
            self._c("2026-11-20T07:00:00+01:00"),  # 10 días: fuera de plazo
            self._c("2026-11-20T07:00:00+01:00", fraccion="vidrio"),  # vidrio: aún en plazo
        ]

    def test_datos_congelados_no_inflan_los_fuera_de_plazo(self):
        # Carga manual del 01/12 (última recogida conocida: 30/11) vista el 20/12
        panel = self._panel([], self._inventario(), date(2026, 12, 20))
        kpis = {k.etiqueta: k for k in panel.kpis}
        assert kpis["Sin recoger en su plazo"].valor == "1"  # no 3: se calcula al 30/11
        assert "a 30/11/2026" in kpis["Sin recoger en su plazo"].detalle
        assert kpis["Lavados en 30 días"].valor == "1"
        assert "a 30/11/2026" in kpis["Lavados en 30 días"].detalle
        assert panel.aviso is not None and "hasta el 30/11/2026" in panel.aviso
        zonas = {b.titulo: b for b in panel.bloques}["Contenedores sin recoger en su plazo"]
        assert "a 30/11/2026" in zonas.subtitulo

    def test_con_sincronizacion_diaria_no_hay_aviso(self):
        dia = TestPanel()._dia(date(2026, 12, 19), 310, 245)
        panel = self._panel([dia], self._inventario(), date(2026, 12, 20))
        kpis = {k.etiqueta: k for k in panel.kpis}
        assert panel.aviso is None
        # Con datos al día el plazo se cuenta hasta ayer (19/12): 19 y 29 días en
        # resto y 29 en vidrio (más de 21): los tres, fuera de plazo
        assert kpis["Sin recoger en su plazo"].valor == "3"
        assert "a 19/12/2026" in kpis["Sin recoger en su plazo"].detalle

    def test_una_fecha_futura_erronea_no_cuenta(self):
        cont = [*self._inventario(), self._c("2027-03-01T07:00:00+01:00")]
        panel = self._panel([], cont, date(2026, 12, 20))
        assert "hasta el 30/11/2026" in (panel.aviso or "")

    def test_sin_fechas_se_calcula_a_hoy_sin_aviso(self):
        panel = self._panel([], [self._c(None)], date(2026, 12, 20))
        kpis = {k.etiqueta: k for k in panel.kpis}
        assert panel.aviso is None
        assert kpis["Sin recoger en su plazo"].valor == "—"
