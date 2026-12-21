"""Conector de solo lectura de WeLight (SOL-X) y verificación de la integración."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from nijar_dti.connectors import welight as wl
from nijar_dti.services import welight_service as svc

BASE = "https://nijar.welightsolution.com/api/v4"
OPERARIO = "Operario De Prueba"
VECINA = "Persona De Contacto"


def _pagina(objetos, total, offset=0, extra=None):
    hay_mas = offset + len(objetos) < total
    return {
        **(extra or {}),
        "meta": {
            "limit": 100,
            "offset": offset,
            "total_count": total,
            "next": f"/api/v4/x/?offset={offset + 100}" if hay_mas else None,
            "previous": None,
        },
        "objects": objetos,
    }


def _paneles(n, inicio=0):
    ahora = datetime.now(UTC)
    return [
        {
            "id": 1000 + i,
            "name": f"SAN ISIDRO - CM {i:03d}",
            "type": "PANEL",
            "endpoint_id": f"UCA-{i}",
            "last_communication": (ahora - timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
            if i % 3
            else None,
        }
        for i in range(inicio, inicio + n)
    ]


class Servidor:
    """API v4 simulada con lo que describe la especificación."""

    def __init__(self, paneles=150):
        self.peticiones: list[httpx.Request] = []
        self.paneles = _paneles(paneles)
        self.respuestas_429 = 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.peticiones.append(req)
        ruta = req.url.path.removeprefix("/api/v4")
        off = int(req.url.params.get("offset", 0))
        cab = {"X-RateLimit-Limit": "60", "X-RateLimit-Remaining": "59", "X-RateLimit-Mode": "test"}
        if self.respuestas_429:
            self.respuestas_429 -= 1
            return httpx.Response(429, headers={"Retry-After": "7"}, json={"error": "x"})
        if ruta == "/organization/":
            org = {"id": 7, "name": "Níjar", "contact_person": VECINA, "contact_phone": "600000000"}
            return httpx.Response(200, json=_pagina([org], 1), headers=cab)
        if ruta == "/control/":
            lote = self.paneles[off : off + 100]
            return httpx.Response(200, json=_pagina(lote, len(self.paneles), off), headers=cab)
        if ruta == "/energy/":
            obj = {
                "id": 1001,
                "name": "SAN ISIDRO - CM 001",
                "endpoint_id": "UCA-1",
                "energy": 12.5,
                "renergy": 1.2,
                "hourly": [
                    {"start": "2026-12-20T00:00:00+01:00", "energy": 0.6, "renergy": 0.1},
                    {"start": "2026-12-20T01:00:00+01:00", "energy": None, "renergy": None},
                ],
            }
            extra = {"date": "2026-12-20", "timezone": "Europe/Madrid"}
            return httpx.Response(200, json=_pagina([obj], 1, extra=extra), headers=cab)
        if ruta == "/alarmkind/":
            return httpx.Response(
                200, json=_pagina([{"id": 1, "title": "Fallo de tensión", "family": "UCA"}], 1)
            )
        if ruta == "/alarm/":
            al = {
                "id": 5,
                "alias": "Tensión CM 001",
                "kind": {"id": 1, "title": "Fallo de tensión", "family": "UCA"},
                "asset": {"id": 1001, "name": "SAN ISIDRO - CM 001", "type": "PANEL"},
                "set": "2026-12-20T10:00:00Z",
                "cleared": None,
                "acked": False,
                "user": {"id": 3, "first_name": OPERARIO, "email": "op@example.org"},
            }
            return httpx.Response(200, json=_pagina([al], 250))
        if ruta == "/alarms/events/":
            ev = {
                "event": "set",
                "at": "2026-12-21T10:01:00Z",
                "kind": "Fallo de tensión",
                "setup_id": 9,
                "setup_alias": "Tensión CM 001",
                "asset_id": 1001,
                "asset_name": "SAN ISIDRO - CM 001",
                "set": "2026-12-21T10:01:00Z",
                "cleared": None,
            }
            win = {"start": "2026-12-21T10:00:00Z", "end": "2026-12-21T10:05:00Z", "seconds": 300}
            return httpx.Response(200, json=_pagina([ev], 1, extra={"window": win}))
        if ruta == "/issue/":
            av = {
                "id": 11,
                "_issue_number": 42,
                "creation_date": "2026-12-19T08:00:00Z",
                "description": "Farola apagada",
                "status": 1,
                "type": 2,
                "resolution__operator": OPERARIO,
            }
            return httpx.Response(200, json=_pagina([av], 1))
        if ruta == "/inventory/":
            fila = {
                "panel_name": "SAN ISIDRO - CM 001",
                "reference_id": 1001,
                "data": [{"key": "Lamp power", "value": "40"}, {"key": "Model", "value": "X"}],
            }
            return httpx.Response(200, json=_pagina([fila, {"data": []}], 10184))
        if ruta.startswith(("/invoicing/", "/theoretical-invoicing/")):
            serie = [{"daily": [[1_766_185_200, 3.5]], "yearly": [[1_766_185_200, 900.0]]}]
            return httpx.Response(
                200, json={"cost": serie} if ruta.startswith("/theoretical") else serie
            )
        if ruta == "/asset/":
            hijos = [{"id": 1001, "name": "SAN ISIDRO - CM 001", "type": "PANEL", "children": []}]
            return httpx.Response(200, json=[{"id": 1, "name": "Níjar", "children": hijos}])
        if ruta == "/alarmsetup/":
            cfg = {"id": 9, "alias": "Tensión", "recipients": ["op@example.org"], "enabled": True}
            return httpx.Response(200, json=_pagina([cfg], 1))
        if ruta.startswith("/metrics/"):
            return httpx.Response(
                200, json={"Ene": [{"columns": ["time", "value"], "values": [[1, 2.0]]}]}
            )
        if ruta.startswith("/last-data/"):
            return httpx.Response(200, json={"Ene": 1234.5, "time": 1_766_185_200})
        if ruta.startswith("/control/"):
            return httpx.Response(200, json={"status": "ON", "mode": "AUTO"})
        if ruta.startswith("/data/"):
            return httpx.Response(400, text="falta el parámetro date")
        if ruta.startswith("/vars/"):
            return httpx.Response(
                200, json={"vars": ["Ene", "Pow"], "description": {"Ene": "Energía activa"}}
            )
        return httpx.Response(404, text="no")


def _cliente(servidor, **kw):
    esperas: list[float] = []

    async def esperar(s):
        esperas.append(s)

    c = wl.ClienteWeLight(
        BASE,
        "digittal",
        "clave-secreta",
        transport=httpx.MockTransport(servidor),
        esperar=esperar,
        **kw,
    )
    return c, esperas


class TestCliente:
    def test_exige_credenciales(self):
        with pytest.raises(wl.WeLightError):
            wl.ClienteWeLight(BASE, "", "x")

    async def test_cabecera_y_solo_get(self):
        srv = Servidor(paneles=3)
        c, _ = _cliente(srv)
        await c.comunicaciones(7)
        req = srv.peticiones[0]
        assert req.headers["Authorization"] == "ApiKey digittal:clave-secreta"
        assert req.url.params["org_id"] == "7"
        assert all(p.method == "GET" for p in srv.peticiones)
        assert not any(hasattr(c, m) for m in ("put", "post", "delete", "_put", "_post"))

    async def test_pagina_hasta_el_total(self):
        srv = Servidor(paneles=250)
        c, _ = _cliente(srv)
        cuadros = await c.comunicaciones(7)
        assert len(cuadros) == 250
        assert [p.url.params.get("offset") for p in srv.peticiones] == [None, "100", "200"]
        assert c.limite.modo == "test" and c.limite.limite == 60
        assert c.llamadas == 3

    async def test_tope_de_paginas(self):
        c, _ = _cliente(Servidor(paneles=250), max_paginas=2)
        with pytest.raises(wl.WeLightError, match="páginas"):
            await c.comunicaciones(7)
        c2, _ = _cliente(Servidor(paneles=250))
        _, objs = await c2.paginar("control/", max_paginas=1)
        assert len(objs) == 100

    async def test_reintenta_tras_429(self):
        srv = Servidor(paneles=1)
        srv.respuestas_429 = 1
        c, esperas = _cliente(srv)
        assert len(await c.comunicaciones()) == 1
        assert esperas == [7]

    async def test_dos_429_seguidos_falla(self):
        srv = Servidor(paneles=1)
        srv.respuestas_429 = 2
        c, _ = _cliente(srv)
        with pytest.raises(wl.WeLightLimiteError):
            await c.comunicaciones()

    @pytest.mark.parametrize("codigo", [401, 403, 302])
    async def test_acceso_denegado(self, codigo):
        def srv(req):
            return httpx.Response(codigo, headers={"location": "/login?next=/api/v4/"})

        c, _ = _cliente(srv)
        with pytest.raises(wl.WeLightAccesoError):
            await c.organizaciones()

    async def test_error_de_red(self):
        def srv(req):
            raise httpx.ConnectTimeout("")

        c, _ = _cliente(srv)
        with pytest.raises(wl.WeLightError, match="ConnectTimeout"):
            await c.organizaciones()


class TestParseo:
    async def test_organizacion_sin_contacto(self):
        c, _ = _cliente(Servidor())
        orgs = await c.organizaciones()
        assert orgs == [wl.Organizacion(id=7, nombre="Níjar")]

    async def test_energia(self):
        c, _ = _cliente(Servidor())
        dia = await c.energia_ayer(7)
        assert dia.fecha == "2026-12-20" and dia.zona_horaria == "Europe/Madrid"
        cm = dia.cuadros[0]
        assert cm.kwh == 12.5 and cm.horas[1].kwh is None
        assert cm.horas[0].inicio.utcoffset() == timedelta(hours=1)
        assert dia.kwh_total == 12.5

    async def test_alarmas_sin_usuario(self):
        c, _ = _cliente(Servidor())
        al = (await c.alarmas(7, max_paginas=1))[0]
        assert al.activa and al.tipo == "Fallo de tensión" and al.activo_tipo == "PANEL"
        assert OPERARIO not in repr(al)

    async def test_eventos_y_ventana(self):
        c, _ = _cliente(Servidor())
        v = await c.eventos_alarmas(7)
        assert v.segundos == 300 and v.fin == datetime(2026, 12, 21, 10, 5, tzinfo=UTC)
        assert v.eventos[0].evento == "set" and v.eventos[0].activo_id == 1001

    async def test_averias_sin_operario(self):
        c, _ = _cliente(Servidor())
        av = (await c.averias(7))[0]
        assert av.numero == 42 and av.estado == 1
        assert OPERARIO not in repr(av)

    def test_fecha(self):
        assert wl.fecha("2026-11-19T09:41:57.128Z") == datetime(
            2026, 11, 19, 9, 41, 57, 128000, tzinfo=UTC
        )
        assert wl.fecha("2026-11-19T09:41:57").tzinfo == UTC
        assert wl.fecha("no") is None and wl.fecha(None) is None

    def test_claves_inventario(self):
        objs = [{"data": [{"key": "A"}, {"key": "B"}]}, {"data": [{"key": "A"}]}, {}]
        assert wl.claves_inventario(objs) == {"A": 2, "B": 1}

    def test_comunicacion_en_linea(self):
        ahora = datetime(2026, 12, 21, 12, tzinfo=UTC)
        c = wl.ComunicacionCuadro(1, "x", "PANEL", None, ahora - timedelta(minutes=10))
        assert c.en_linea(30, ahora) and not c.en_linea(5, ahora)
        assert not wl.ComunicacionCuadro(1, "x", "PANEL", None, None).en_linea(30, ahora)

    def test_resumen_comunicaciones(self):
        ahora = datetime(2026, 12, 21, 12, tzinfo=UTC)
        cs = [
            wl.ComunicacionCuadro(1, "a", "PANEL", None, ahora - timedelta(minutes=5)),
            wl.ComunicacionCuadro(2, "b", "PANEL", None, ahora - timedelta(hours=3)),
            wl.ComunicacionCuadro(3, "c", "PANEL", None, ahora - timedelta(days=3)),
            wl.ComunicacionCuadro(4, "d", "PANEL", None, None),
        ]
        assert wl.resumen_comunicaciones(cs, ahora) == {
            "total": 4,
            "ultima_hora": 1,
            "ultimas_24h": 1,
            "antes": 1,
            "nunca": 1,
        }


class TestCruce:
    def test_normalizar_nombre(self):
        assert wl.normalizar_nombre("San Isidro - CM 022") == "SAN ISIDRO CM 022"
        assert wl.normalizar_nombre("NÍJAR-CM-001") == "NIJAR CM 001"

    def test_cruzar(self):
        welight = [
            wl.ComunicacionCuadro(1, "SAN ISIDRO - CM 001", "PANEL", None, None),
            wl.ComunicacionCuadro(2, "Níjar CM 002", "PANEL", None, None),
            wl.ComunicacionCuadro(3, "NIJAR CM 002 C1", "CIRCUIT", None, None),
            wl.ComunicacionCuadro(4, "NUEVO CM 900", "PANEL", None, None),
        ]
        nuestros = [("CM-001", "SAN ISIDRO-CM-001"), ("CM-002", "NIJAR CM 002"), ("CM-003", "X")]
        cruce = svc.cruzar(nuestros, welight)
        assert cruce.casan == {"CM-001": 1, "CM-002": 2}
        assert cruce.solo_plataforma == ["CM-003"]
        assert cruce.solo_welight == ["NUEVO CM 900"]
        assert cruce.pct == 66.7


def _ajustes(org_id=0):
    return SimpleNamespace(
        welight_base_url=BASE,
        welight_usuario="digittal",
        welight_api_key="clave-secreta",
        welight_org_id=org_id,
        welight_timeout_seconds=5,
    )


class TestServicio:
    def test_configurado(self):
        assert svc.welight_configurado(_ajustes())
        s = _ajustes()
        s.welight_api_key = ""
        assert not svc.welight_configurado(s)

    async def test_varias_organizaciones_pide_org_id(self):
        def srv(req):
            orgs = [{"id": 1, "name": "A"}, {"id": 2, "name": "B"}]
            return httpx.Response(200, json=_pagina(orgs, 2))

        c, _ = _cliente(srv)
        with pytest.raises(wl.WeLightError, match="WELIGHT_ORG_ID"):
            await svc.resolver_organizacion(c, _ajustes())
        assert await svc.resolver_organizacion(c, _ajustes(org_id=2)) == (2, "B")

    async def test_verificar_sin_datos_personales(self, monkeypatch):
        srv = Servidor(paneles=120)
        c, _ = _cliente(srv)
        monkeypatch.setattr(svc, "crear_cliente", lambda settings=None: c)
        monkeypatch.setattr(svc, "get_settings", lambda: _ajustes())
        inf = await svc.verificar(None)
        assert inf["organizacion"] == {"id": 7, "nombre": "Níjar"}
        assert inf["comunicaciones"]["cuadros"]["total"] == 120
        assert inf["energia"]["kwh_total"] == 12.5
        assert inf["alarmas"]["activas_en_muestra"] == 1
        assert inf["eventos_alarmas"]["eventos"] == 1
        assert inf["inventario"]["total"] == 10184
        assert inf["inventario"]["propiedades"] == {"Lamp power": 1, "Model": 1}
        assert inf["magnitudes"]["magnitudes"] == {"Ene": "Energía activa", "Pow": ""}
        assert inf["uso"]["modo"] == "test"
        otros = inf["otros_endpoints"]["endpoints"]
        assert otros["asset/"] == {
            "ok": True,
            "tipo": "list",
            "elementos": 1,
            "claves_elemento": ["children", "id", "name"],
        }
        assert otros["alarmsetup/"]["claves_elemento"] == ["alias", "enabled", "id", "recipients"]
        assert otros["metrics/1000/"]["puntos_ene_24h"] == 1
        assert otros["last-data/1000/"]["claves"] == ["Ene", "time"]
        assert otros["control/1000/"]["claves"] == ["mode", "status"]
        assert otros["data/1000/"]["ok"] is False and "400" in otros["data/1000/"]["error"]
        texto = json.dumps(inf, ensure_ascii=False)
        assert OPERARIO not in texto and VECINA not in texto and "600000000" not in texto
        assert "op@example.org" not in texto and 'Níjar"' not in json.dumps(otros)
        assert all(p.method == "GET" for p in srv.peticiones)
        assert not any("/user/" in p.url.path for p in srv.peticiones)

    async def test_un_apartado_que_falla_no_para_el_resto(self, monkeypatch):
        srv = Servidor(paneles=2)
        original = srv.__call__

        def con_fallo(req):
            if req.url.path.endswith("/energy/"):
                return httpx.Response(500, text="error")
            return original(req)

        c, _ = _cliente(con_fallo)
        monkeypatch.setattr(svc, "crear_cliente", lambda settings=None: c)
        monkeypatch.setattr(svc, "get_settings", lambda: _ajustes())
        inf = await svc.verificar(None)
        assert inf["energia"]["ok"] is False and "500" in inf["energia"]["error"]
        assert inf["averias"]["ok"] is True

    async def test_facturacion_teorica_con_500(self, monkeypatch):
        srv = Servidor(paneles=2)
        original = srv.__call__

        def teorica_500(req):
            if "/theoretical-invoicing/" in req.url.path:
                return httpx.Response(500, json={"error_message": "Sorry"})
            return original(req)

        c, _ = _cliente(teorica_500)
        monkeypatch.setattr(svc, "crear_cliente", lambda settings=None: c)
        monkeypatch.setattr(svc, "get_settings", lambda: _ajustes())
        inf = await svc.verificar(None)
        fa = inf["facturacion"]
        assert fa["ok"] is True and fa["real"]["total"] == 3.5
        assert "500" in fa["teorica"]["error"]


class TestWorker:
    async def test_sin_configurar(self, monkeypatch, capsys):
        from nijar_dti.workers import verificar_welight as w

        monkeypatch.setattr(w.svc, "welight_configurado", lambda: False)
        assert await w.ejecutar(False, False) == 1
        assert "WELIGHT_API_KEY" in capsys.readouterr().out

    async def test_informe_legible(self, monkeypatch, capsys):
        from nijar_dti.workers import verificar_welight as w

        c, _ = _cliente(Servidor(paneles=5))
        monkeypatch.setattr(w.svc, "welight_configurado", lambda: True)
        monkeypatch.setattr(svc, "crear_cliente", lambda settings=None: c)
        monkeypatch.setattr(svc, "get_settings", lambda: _ajustes())
        assert await w.ejecutar(False, False) == 0
        salida = capsys.readouterr().out
        assert "organización 7 (Níjar)" in salida and "Lamp power" in salida
        assert "Facturación del cuadro" in salida and "total 3.5" in salida
        assert "Resto de endpoints de lectura" in salida and "✘ data/1000/" in salida
        assert "✔ asset/: tipo list" in salida
        assert "clave-secreta" not in salida
