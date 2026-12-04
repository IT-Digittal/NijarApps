"""Banderas de playa de la web de Turismo (Protección Civil) y respaldo en ThingsBoard."""

from __future__ import annotations

import json
from datetime import date

import pytest

from nijar_dti.connectors.banderas_turismo import (
    BanderasTurismoError,
    EstadoBanderas,
    leer_periodo,
    normalizar_estado,
    parsear_estado_banderas,
)
from nijar_dti.connectors.thingsboard import ThingsBoardError
from nijar_dti.services import gemelo_service as svc


def _json(servicio: str = "si", aviso_visible: bool = False) -> str:
    """Como el real: plantilla escrita a mano, con un \\r\\n dentro del aviso."""
    datos = {
        "last_modified": "20260915123129",
        "provisionales": "no",
        "servicio": servicio,
        "fechas_del_servicio_de_banderas": (
            "Servicio de banderas: Del 15 de junio al 15 de septiembre "
        ),
        "states": [
            {
                "id": "ply_aguamarga",
                "lat": 36.9388,
                "lng": -1.934712,
                "title": "Aguamarga",
                "state": "verde",
                "icon": {"iconUrl": "img/tiempo/verde.svg"},
            },
            {
                "id": "ply_monsul",
                "lat": "36.7307",
                "lng": "-2.1445",
                "title": "Mónsul",
                "state": "amarilla",
            },
            {"id": "ply_x", "lat": 36.8, "lng": -2.0, "title": "Playa rara", "state": "morada"},
            {"id": "ply_sin_pos", "lat": 0, "lng": 0, "title": "Sin posición", "state": "roja"},
        ],
        "ocupacion": [],
        "notificacion": [
            {"message": "AVISO_LEVANTE", "visualizacion": "mostrar" if aviso_visible else "ocultar"}
        ],
    }
    texto = json.dumps(datos, ensure_ascii=False)
    return texto.replace("AVISO_LEVANTE", "Fuerte viento de levante.\r\nGracias por colaborar")


class TestParseo:
    def test_lee_el_json_con_caracteres_de_control(self):
        e = parsear_estado_banderas(_json())
        assert [b.nombre for b in e.banderas] == ["Aguamarga", "Mónsul", "Playa rara"]
        assert [b.estado for b in e.banderas] == ["verde", "amarilla", "desconocido"]
        assert (e.banderas[1].latitud, e.banderas[1].longitud) == (36.7307, -2.1445)
        assert e.periodo == "Del 15 de junio al 15 de septiembre"
        assert (e.inicio, e.fin) == ((6, 15), (9, 15))
        assert e.actualizado_en is not None and e.actualizado_en.month == 9
        assert e.aviso is None  # «ocultar»

    def test_aviso_visible(self):
        e = parsear_estado_banderas(_json(aviso_visible=True))
        assert e.aviso == "Fuerte viento de levante. Gracias por colaborar"

    def test_estados(self):
        assert normalizar_estado("Roja") == "roja"
        assert normalizar_estado("amarillo") == "amarilla"
        assert normalizar_estado("Sin bandera") == "sin_bandera"
        assert normalizar_estado(None) == "desconocido"

    def test_rechaza_lo_que_no_es_el_json_de_banderas(self):
        with pytest.raises(BanderasTurismoError, match="no devuelve JSON"):
            parsear_estado_banderas("<html>mantenimiento</html>")
        with pytest.raises(BanderasTurismoError, match="states"):
            parsear_estado_banderas('{"intro": "x"}')


class TestTemporada:
    def test_periodo(self):
        assert leer_periodo("Del 1 de julio al 31 de agosto") == ((7, 1), (8, 31))
        assert leer_periodo("Todo el año") is None

    @pytest.mark.parametrize(
        ("hoy", "vigente"),
        [
            (date(2026, 6, 14), False),
            (date(2026, 6, 15), True),
            (date(2026, 8, 1), True),
            (date(2026, 9, 15), True),
            (date(2026, 9, 16), False),
            (date(2026, 12, 4), False),
        ],
    )
    def test_en_servicio_segun_el_periodo(self, hoy, vigente):
        assert parsear_estado_banderas(_json()).en_servicio(hoy) is vigente

    def test_servicio_no_nunca_vigente(self):
        assert not parsear_estado_banderas(_json(servicio="no")).en_servicio(date(2026, 8, 1))

    def test_periodo_que_cruza_el_ano_y_sin_periodo(self):
        e = EstadoBanderas(inicio=(11, 1), fin=(2, 28))
        assert e.en_servicio(date(2026, 12, 4)) and not e.en_servicio(date(2026, 5, 1))
        assert EstadoBanderas().en_servicio(date(2026, 12, 4))  # sin periodo: manda «servicio»


class TestComposicion:
    def test_fuera_de_temporada_ninguna_es_vigente(self):
        e = parsear_estado_banderas(_json(aviso_visible=True))
        r = svc.componer_banderas_turismo(e, date(2026, 12, 4))
        assert r.fuente == "turismonijar" and not r.en_servicio and r.total == 3
        assert {b.estado for b in r.banderas} == {"fuera_de_temporada"}
        assert [b.estado_ultimo for b in r.banderas] == ["verde", "amarilla", "desconocido"]
        assert r.aviso is None  # un aviso de agosto no se muestra en diciembre

    def test_en_temporada(self):
        e = parsear_estado_banderas(_json(aviso_visible=True))
        r = svc.componer_banderas_turismo(e, date(2026, 8, 1))
        assert r.en_servicio and [b.estado for b in r.banderas][:2] == ["verde", "amarilla"]
        assert all(b.estado_ultimo is None for b in r.banderas)
        assert r.aviso == "Fuerte viento de levante. Gracias por colaborar"


class TestFuentes:
    @pytest.fixture(autouse=True)
    def _limpio(self, monkeypatch):
        svc._cache.pop("banderas", None)
        monkeypatch.setattr(svc, "_fallo_banderas", None)
        yield
        svc._cache.pop("banderas", None)

    def _configurar(self, monkeypatch, turismo, tb):
        llamadas = {"turismo": 0, "tb": 0}

        async def falso_turismo(hoy=None):
            llamadas["turismo"] += 1
            if isinstance(turismo, Exception):
                raise turismo
            return svc.componer_banderas_turismo(parsear_estado_banderas(_json()), date(2026, 8, 1))

        async def falso_tb():
            llamadas["tb"] += 1
            if isinstance(tb, Exception):
                raise tb
            ahora = svc.datetime.now(svc.UTC)
            return svc.BanderasPlayasOut(obtenido_en=ahora, total=0, banderas=[])

        monkeypatch.setattr(svc, "banderas_turismo_configurado", lambda *_: True)
        monkeypatch.setattr(svc, "thingsboard_configurado", lambda *_: True)
        monkeypatch.setattr(svc, "_banderas_turismo", falso_turismo)
        monkeypatch.setattr(svc, "_banderas_thingsboard", falso_tb)
        return llamadas

    async def test_la_web_de_turismo_es_la_fuente_principal(self, monkeypatch):
        llamadas = self._configurar(monkeypatch, turismo=None, tb=None)
        r = await svc.banderas_playas()
        assert r.fuente == "turismonijar" and llamadas == {"turismo": 1, "tb": 0}

    async def test_si_falla_turismo_usa_thingsboard(self, monkeypatch):
        llamadas = self._configurar(monkeypatch, BanderasTurismoError("caída"), tb=None)
        r = await svc.banderas_playas()
        assert r.fuente == "thingsboard" and llamadas == {"turismo": 1, "tb": 1}

    async def test_si_fallan_las_dos_el_fallo_se_recuerda(self, monkeypatch):
        llamadas = self._configurar(
            monkeypatch, BanderasTurismoError("web caída"), ThingsBoardError("TB caído")
        )
        with pytest.raises(svc.BanderasNoDisponiblesError, match="web caída · TB caído"):
            await svc.banderas_playas()
        with pytest.raises(svc.BanderasNoDisponiblesError):
            await svc.banderas_playas()
        assert llamadas == {"turismo": 1, "tb": 1}  # la segunda no vuelve a esperar a nadie

    def test_endpoint_502_si_no_hay_ninguna(self, monkeypatch):
        from fastapi.testclient import TestClient

        from nijar_dti.main import app

        async def falla():
            raise svc.BanderasNoDisponiblesError("web caída · TB caído")

        monkeypatch.setattr(svc, "banderas_configuradas", lambda *_: True)
        monkeypatch.setattr(svc, "banderas_playas", falla)
        with TestClient(app) as cliente:
            r = cliente.get("/api/v1/gemelo/playas/banderas")
        assert r.status_code == 502 and "web caída" in r.text


async def test_se_identifica_con_user_agent_propio(monkeypatch):
    """turismonijar.es responde 403 al User-Agent genérico de httpx."""
    import httpx

    from nijar_dti.connectors import banderas_turismo as bt

    vistas: list[httpx.Request] = []

    def servidor(request: httpx.Request) -> httpx.Response:
        vistas.append(request)
        if "python-httpx" in request.headers.get("user-agent", ""):
            return httpx.Response(403)
        return httpx.Response(200, text=_json())

    original = httpx.AsyncClient.__init__

    def con_transporte(self, *args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(servidor)
        original(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", con_transporte)
    estado = await bt.leer_estado_banderas()
    assert len(estado.banderas) == 3
    assert vistas[0].headers["user-agent"] == bt.USER_AGENT
