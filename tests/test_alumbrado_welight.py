"""Sincronización de la telegestión WeLight con la vertical de Alumbrado (fase 2a)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest

from nijar_dti.connectors import welight as wl
from nijar_dti.services import alumbrado_welight_service as svc
from nijar_dti.workers import sincronizar_welight as cli

BASE = "https://nijar.welightsolution.com/api/v4"
MADRID = ZoneInfo("Europe/Madrid")
AHORA = datetime(2026, 12, 21, 10, 7, tzinfo=UTC)
AJUSTES = SimpleNamespace(welight_hora_energia=6, welight_umbral_comunicacion_min=30)


def _pagina(objetos: list[Any], extra: dict[str, Any] | None = None) -> dict[str, Any]:
    meta = {"limit": 100, "offset": 0, "total_count": len(objetos), "next": None}
    return {**(extra or {}), "meta": meta, "objects": objetos}


class Api:
    """API v4 simulada: dos cuadros, uno en línea y otro que nunca ha comunicado."""

    def __init__(self) -> None:
        self.peticiones: list[httpx.Request] = []
        self.ultima = {1001: AHORA - timedelta(minutes=5), 1002: None}
        self.eventos: list[dict[str, Any]] = []
        self.ventana = ("2026-12-21T10:00:00Z", "2026-12-21T10:05:00Z")
        self.contador: dict[str, list[list[float]]] = {}
        self.teorica_falla: set[int] = set()  # cuadros cuya facturación teórica da 500

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.peticiones.append(req)
        ruta = req.url.path.removeprefix("/api/v4")
        if ruta == "/organization/":
            return httpx.Response(200, json=_pagina([{"id": 44, "name": "Níjar - API"}]))
        if ruta == "/control/":
            objetos = [
                {
                    "id": wid,
                    "name": nombre,
                    "type": "PANEL",
                    "endpoint_id": f"UCA-{wid}",
                    "last_communication": u.isoformat() if u else None,
                }
                for wid, nombre, u in (
                    (1001, "SAN ISIDRO - CM 001", self.ultima[1001]),
                    (1002, "LOS NIETOS - CM 001", self.ultima[1002]),
                    (1003, "CUADRO AJENO", None),
                )
            ]
            return httpx.Response(200, json=_pagina(objetos))
        if ruta == "/energy/":
            obj = {
                "id": 1001,
                "name": "SAN ISIDRO - CM 001",
                "energy": 19.4,
                "renergy": 1.1,
                "hourly": [
                    {"start": "2026-12-20T00:00:00+01:00", "energy": 1.6, "renergy": 0.1},
                    {"start": "2026-12-20T12:00:00+01:00", "energy": 0.0, "renergy": 0.0},
                ],
            }
            sin = {"id": 1002, "name": "LOS NIETOS - CM 001", "energy": None, "hourly": []}
            extra = {"date": "2026-12-20", "timezone": "Europe/Madrid"}
            return httpx.Response(200, json=_pagina([obj, sin], extra))
        if ruta == "/alarms/events/":
            win = {"start": self.ventana[0], "end": self.ventana[1], "seconds": 300}
            return httpx.Response(200, json=_pagina(self.eventos, {"window": win}))
        if ruta.startswith("/metrics/"):
            return httpx.Response(200, json={"Ene": [{"columns": ["time", "value"], "values": []}]})
        if ruta.startswith(("/invoicing/", "/theoretical-invoicing/")):
            # Dos días (marcas en segundos): 14/12 y 15/12 a medianoche de Madrid
            d14 = int(datetime(2026, 12, 14, tzinfo=MADRID).timestamp())
            d15 = int(datetime(2026, 12, 15, tzinfo=MADRID).timestamp())
            teorica = ruta.startswith("/theoretical")
            if teorica and int(ruta.strip("/").split("/")[-1]) in self.teorica_falla:
                return httpx.Response(500, json={"error_message": "Sorry"})
            serie = {"daily": [[d14, 2.0 if teorica else 2.5], [d15, 2.0]], "yearly": []}
            return httpx.Response(200, json={"cost": [serie]} if teorica else [serie])
        return httpx.Response(404, text="no")


def _evento(
    evento: str, tipo: str, momento: str, asset: int = 1001, nombre: str = "SAN ISIDRO - CM 001"
) -> dict[str, Any]:
    return {
        "event": evento,
        "at": momento,
        "kind": tipo,
        "setup_id": 9,
        "setup_alias": "Alarma CM 001",
        "asset_id": asset,
        "asset_name": nombre,
        "set": momento,
        "cleared": momento if evento == "cleared" else None,
    }


@pytest.fixture()
def api() -> Api:
    return Api()


@pytest.fixture()
def cliente(api: Api) -> wl.ClienteWeLight:
    return wl.ClienteWeLight(BASE, "digittal", "token", transport=httpx.MockTransport(api))


@pytest.fixture()
def bd(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Sustituye las lecturas y escrituras de la BD por listas en memoria."""
    estado = SimpleNamespace(
        cuadros=[
            SimpleNamespace(codigo="CM-180", nombre="SAN ISIDRO - CM 001", metadatos={"x": 1}),
            SimpleNamespace(
                codigo="CM-140",
                nombre="LOS NIETOS · CM 1",
                metadatos={"nombre_welight": "LOS NIETOS - CM 001"},
            ),
            SimpleNamespace(codigo="CM-999", nombre="SIN PAREJA", metadatos=None),
        ],
        registros=[],
        energia=[],
        facturacion=[],
    )

    async def cuadros(_db: Any) -> list[Any]:
        return estado.cuadros

    async def registrar(_db: Any, vertical: str, tipo: str, mensaje: str, **kw: Any) -> None:
        estado.registros.append({"vertical": vertical, "tipo": tipo, "mensaje": mensaje, **kw})

    async def claves(_db: Any, lista: list[str]) -> set[str]:
        hechas = {(r.get("datos") or {}).get("clave") for r in estado.registros}
        return {c for c in lista if c in hechas}

    async def guardar(_db: Any, q: Any, wid: Any, fecha: date, kwh: Any, kvarh: Any, horas: Any):
        estado.energia.append((q.codigo, wid, fecha, kwh, kvarh, horas))

    monkeypatch.setattr(svc, "_cuadros", cuadros)
    monkeypatch.setattr(svc.registros_service, "registrar", registrar)
    monkeypatch.setattr(svc, "_claves_registradas", claves)
    monkeypatch.setattr(svc, "guardar_energia", guardar)

    async def guardar_fact(_db: Any, q: Any, wid: int, fecha: date, c: Any, t: Any) -> None:
        estado.facturacion.append((q.codigo, wid, fecha, c, t))

    monkeypatch.setattr(svc, "guardar_facturacion", guardar_fact)
    return estado


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


# ------------------------------------------------------- contador de energía --
def _contador(dia: date, kwh_por_hora: float = 1.0, paso_min: int = 5) -> list[tuple[int, float]]:
    """Lecturas cada ``paso_min`` del contador acumulado durante todo el día local."""
    inicio = datetime.combine(dia, datetime.min.time(), MADRID).astimezone(UTC)
    fin = datetime.combine(dia + timedelta(days=1), datetime.min.time(), MADRID).astimezone(UTC)
    lecturas, t, valor = [], inicio - timedelta(minutes=paso_min), 1000.0
    while t <= fin:
        lecturas.append((_ms(t), valor))
        t += timedelta(minutes=paso_min)
        valor += kwh_por_hora * paso_min / 60
    return lecturas


def test_energia_por_dia_normal() -> None:
    dia = date(2026, 3, 15)
    salida = wl.energia_por_dia(_contador(dia), MADRID)
    kwh, horas = salida[dia]
    assert len(horas) == 24
    assert kwh == pytest.approx(24.0, abs=0.01)
    assert all(h == pytest.approx(1.0, abs=0.01) for h in horas[1:])


@pytest.mark.parametrize(("dia", "n"), [(date(2026, 3, 29), 23), (date(2026, 10, 25), 25)])
def test_energia_por_dia_cambio_de_hora(dia: date, n: int) -> None:
    kwh, horas = wl.energia_por_dia(_contador(dia), MADRID)[dia]
    assert len(horas) == n
    assert kwh == pytest.approx(float(n), abs=0.01)


def test_energia_por_dia_descarta_reinicios_y_saltos() -> None:
    t0 = datetime(2026, 6, 15, 10, 0, tzinfo=UTC)
    lecturas = [
        (_ms(t0), 500.0),
        (_ms(t0 + timedelta(minutes=5)), 501.0),
        (_ms(t0 + timedelta(minutes=10)), 0.5),  # contador reiniciado
        (_ms(t0 + timedelta(minutes=15)), 1.5),
        (_ms(t0 + timedelta(minutes=20)), 99_999.0),  # salto imposible
        (_ms(t0 + timedelta(minutes=25)), 100_000.0),
    ]
    kwh, horas = wl.energia_por_dia(lecturas, MADRID)[date(2026, 6, 15)]
    assert kwh == pytest.approx(3.0)  # 1 + 1 + 1
    assert horas[12] == pytest.approx(3.0)  # 10 UTC = 12 hora local (verano)
    assert horas[0] is None


def test_energia_por_dia_hueco_cae_en_la_primera_hora_con_dato() -> None:
    t0 = datetime(2026, 6, 15, 8, 0, tzinfo=UTC)
    lecturas = [(_ms(t0), 10.0), (_ms(t0 + timedelta(hours=3, minutes=5)), 16.0)]
    _, horas = wl.energia_por_dia(lecturas, MADRID)[date(2026, 6, 15)]
    assert horas[13] == pytest.approx(6.0)
    assert horas[10] is None


def test_horas_encendido() -> None:
    assert wl.horas_encendido([2.0] * 11 + [0.05] * 13) == 11.0
    assert wl.horas_encendido([None, None]) is None
    assert wl.horas_encendido([0.0, 0.0]) is None


async def test_metricas_parsea_y_envia_parametros() -> None:
    vistas: list[httpx.Request] = []

    def respuesta(req: httpx.Request) -> httpx.Response:
        vistas.append(req)
        return httpx.Response(
            200,
            json={
                "Ene": [{"columns": ["time", "value"], "values": [[2000, 2.5], [1000, "1.5"]]}],
                "Pow": [{"columns": ["time", "value"], "values": [[1000, None]]}],
                "range": {"min": 1000, "max": 2000},
            },
        )

    c = wl.ClienteWeLight(BASE, "u", "k", transport=httpx.MockTransport(respuesta))
    series = await c.metricas(1001, ["Ene", "Pow"], desde_ts=1, hasta_ts=2)
    assert series == {"Ene": [(1000, 1.5), (2000, 2.5)], "Pow": []}
    params = vistas[0].url.params
    assert vistas[0].url.path.endswith("/metrics/1001/")
    assert params["magnitude"] == "Ene,Pow"
    assert (params["start_ts"], params["end_ts"]) == ("1", "2")
    assert "date" not in params


# ------------------------------------------------------------ comunicaciones --
async def test_comunicaciones_primera_vez_sin_registros(
    bd: SimpleNamespace, cliente: wl.ClienteWeLight
) -> None:
    r = await svc.sincronizar_comunicaciones(None, cliente, 44, umbral_min=30, ahora=AHORA)  # type: ignore[arg-type]
    assert r["emparejados"] == 2 and r["en_linea"] == 1 and r["sin_comunicacion"] == 1
    assert r["cuadros_welight"] == 3
    assert bd.registros == []
    san_isidro, nietos, ajeno = bd.cuadros
    assert san_isidro.metadatos["x"] == 1  # conserva lo que había
    assert san_isidro.metadatos["welight"]["id"] == 1001
    assert san_isidro.metadatos["welight"]["en_linea"] is True
    assert nietos.metadatos["welight"]["ultima_comunicacion"] is None
    assert nietos.metadatos["nombre_welight"] == "LOS NIETOS - CM 001"
    assert ajeno.metadatos is None


async def test_comunicaciones_registra_solo_las_transiciones(
    bd: SimpleNamespace, cliente: wl.ClienteWeLight, api: Api
) -> None:
    await svc.sincronizar_comunicaciones(None, cliente, 44, umbral_min=30, ahora=AHORA)  # type: ignore[arg-type]
    api.ultima = {1001: AHORA - timedelta(hours=2), 1002: AHORA - timedelta(minutes=1)}
    r = await svc.sincronizar_comunicaciones(None, cliente, 44, umbral_min=30, ahora=AHORA)  # type: ignore[arg-type]
    assert (r["perdidas"], r["recuperadas"]) == (1, 1)
    por_codigo = {x["activo_codigo"]: x for x in bd.registros}
    assert por_codigo["CM-180"]["severidad"] == "aviso"
    assert "sin comunicación" in por_codigo["CM-180"]["mensaje"]
    assert por_codigo["CM-140"]["severidad"] == "info"
    assert all(x["tipo"] == "estado" and x["origen"] == "welight" for x in bd.registros)
    await svc.sincronizar_comunicaciones(None, cliente, 44, umbral_min=30, ahora=AHORA)  # type: ignore[arg-type]
    assert len(bd.registros) == 2  # sin cambios, sin registros nuevos


# ------------------------------------------------------------------- energía --
async def test_energia_de_ayer(bd: SimpleNamespace, cliente: wl.ClienteWeLight) -> None:
    r = await svc.sincronizar_energia(None, cliente, 44)  # type: ignore[arg-type]
    assert r == {
        "fecha": "2026-12-20",
        "guardados": 1,
        "sin_dato": 1,
        "sin_pareja": 0,
        "kwh_total": 19.4,
    }
    codigo, wid, fecha, kwh, kvarh, horas = bd.energia[0]
    assert (codigo, wid, fecha, kwh, kvarh) == ("CM-180", 1001, date(2026, 12, 20), 19.4, 1.1)
    assert horas == [1.6, 0.0]


async def test_rellenar_por_semanas_y_tope(
    bd: SimpleNamespace, cliente: wl.ClienteWeLight, api: Api
) -> None:
    r = await svc.rellenar_energia(
        None,  # type: ignore[arg-type]
        cliente,
        44,
        date(2026, 3, 1),
        date(2026, 3, 15),
        codigos=["CM-180"],
    )
    assert r["cuadros"] == 1 and r["llamadas"] == 3  # 6 + 6 + 3 días
    metricas = [p for p in api.peticiones if "/metrics/" in p.url.path]
    assert len(metricas) == 3
    primero = metricas[0].url.params
    inicio = datetime(2026, 3, 1, tzinfo=MADRID).timestamp()
    assert int(primero["start_ts"]) == int(inicio) - 600
    # WeLight rechaza rangos de más de 1 semana: ningún tramo puede pasarse
    assert all(
        int(m.url.params["end_ts"]) - int(m.url.params["start_ts"]) <= 7 * 86400 for m in metricas
    )
    with pytest.raises(ValueError, match="llamadas"):
        await svc.rellenar_energia(
            None,  # type: ignore[arg-type]
            cliente,
            44,
            date(2026, 1, 1),
            date(2026, 6, 30),
            max_llamadas=10,
        )


async def test_rellenar_un_fallo_salta_el_cuadro(bd: SimpleNamespace, api: Api) -> None:
    def con_fallo(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/metrics/1001/"):
            return httpx.Response(400, json={"error": "Date range limited to 1 week"})
        return api(req)

    c = wl.ClienteWeLight(BASE, "u", "k", transport=httpx.MockTransport(con_fallo))
    r = await svc.rellenar_energia(
        None,  # type: ignore[arg-type]
        c,
        44,
        date(2026, 3, 1),
        date(2026, 3, 3),
    )
    assert r["cuadros"] == 2 and r["errores"] == 1
    assert "1 week" in r["ejemplos_errores"][0]


async def test_facturacion_un_fallo_no_para_el_resto(
    bd: SimpleNamespace, cliente: wl.ClienteWeLight, api: Api
) -> None:
    # Como en el entorno de integración: la teórica de un cuadro responde 500.
    api.teorica_falla = {1002}
    r = await svc.sincronizar_facturacion(
        None,  # type: ignore[arg-type]
        cliente,
        44,
        date(2026, 12, 14),
        date(2026, 12, 20),
    )
    assert r["errores"] == 1 and "teórica" in r["ejemplos_errores"][0]
    assert r["dias_guardados"] == 4  # la real del cuadro que falla también se guarda
    assert ("CM-140", 1002, date(2026, 12, 14), 2.5, None) in bd.facturacion


# ------------------------------------------------------------------- alarmas --
async def test_alarmas_a_registros_sin_duplicar(
    bd: SimpleNamespace, cliente: wl.ClienteWeLight, api: Api
) -> None:
    api.eventos = [
        _evento("set", "Unexpected OFF", "2026-12-21T10:01:00Z"),
        _evento("set", "Voltage Deviation", "2026-12-21T10:02:00Z"),
        _evento("set", "Digital Input 03", "2026-12-21T10:03:00Z", 5555, "OTRO"),
    ]
    r = await svc.procesar_eventos(None, cliente, 44)  # type: ignore[arg-type]
    assert (r["eventos"], r["nuevos"], r["repetidos"]) == (3, 3, 0)
    apagado, tension, entrada = bd.registros
    assert apagado["severidad"] == "critico" and "Apagado inesperado" in apagado["mensaje"]
    assert tension["severidad"] == "aviso" and "Desviación de tensión" in tension["mensaje"]
    assert entrada["activo_codigo"] is None and "Entrada digital 03" in entrada["mensaje"]
    assert all(x["tipo"] == "alarma" and x["origen"] == "welight" for x in bd.registros)
    assert apagado["momento"] == datetime(2026, 12, 21, 10, 1, tzinfo=UTC)
    alarmas = bd.cuadros[0].metadatos["welight"]["alarmas"]
    assert alarmas == ["Apagado inesperado", "Desviación de tensión"]

    r = await svc.procesar_eventos(None, cliente, 44)  # type: ignore[arg-type]
    assert (r["nuevos"], r["repetidos"]) == (0, 3)

    api.eventos = [_evento("cleared", "Unexpected OFF", "2026-12-21T10:09:00Z")]
    await svc.procesar_eventos(None, cliente, 44)  # type: ignore[arg-type]
    assert bd.registros[-1]["severidad"] == "info"
    assert "se resuelve «Apagado inesperado»" in bd.registros[-1]["mensaje"]
    assert bd.cuadros[0].metadatos["welight"]["alarmas"] == ["Desviación de tensión"]


def test_alarmas_sin_datos_personales() -> None:
    e = wl.parsear_evento({**_evento("set", "x", "2026-12-21T10:01:00Z"), "user": "Alguien"})
    assert "Alguien" not in repr(e)


# --------------------------------------------------------------------- bucle --
def test_segundos_hasta_tick() -> None:
    assert svc.segundos_hasta_tick(datetime(2026, 1, 1, 10, 0, 10, tzinfo=UTC)) == 20
    assert svc.segundos_hasta_tick(datetime(2026, 1, 1, 10, 0, 40, tzinfo=UTC)) == 290
    assert svc.segundos_hasta_tick(datetime(2026, 1, 1, 10, 4, 59, tzinfo=UTC)) == 31


async def test_tick_reparte_las_tareas(
    bd: SimpleNamespace,
    cliente: wl.ClienteWeLight,
    api: Api,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(svc, "get_settings", lambda: AJUSTES)
    monkeypatch.setattr(svc, "resolver_organizacion", _org)
    estado = svc.EstadoBucle()
    hecho = await svc.tick(None, estado, cliente=cliente, ahora=AHORA)  # type: ignore[arg-type]
    assert {"alarmas", "comunicaciones", "energia"} <= hecho.keys()
    assert estado.org_id == 44

    # Cinco minutos después: solo alarmas (la hora y el día ya están hechos)
    api.ventana = ("2026-12-21T10:05:00Z", "2026-12-21T10:10:00Z")
    hecho = await svc.tick(None, estado, cliente=cliente, ahora=AHORA + timedelta(minutes=5))  # type: ignore[arg-type]
    assert set(hecho) == {"alarmas", "llamadas"}

    # Se pierde una ventana: queda constancia en «Registros»
    api.ventana = ("2026-12-21T10:15:00Z", "2026-12-21T10:20:00Z")
    hecho = await svc.tick(None, estado, cliente=cliente, ahora=AHORA + timedelta(minutes=15))  # type: ignore[arg-type]
    assert hecho["alarmas"]["ventana_perdida"] == "21/12 11:10–11:15"
    assert bd.registros[-1]["tipo"] == "sistema"
    orgs = [p for p in api.peticiones if p.url.path.endswith("/organization/")]
    assert orgs == []  # la organización se resolvió una vez (aquí, simulada)


async def _org(_cliente: Any, _s: Any = None) -> tuple[int, str]:
    return 44, "Níjar - API"


async def test_energia_espera_a_la_hora(
    bd: SimpleNamespace, cliente: wl.ClienteWeLight, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(svc, "get_settings", lambda: AJUSTES)
    monkeypatch.setattr(svc, "resolver_organizacion", _org)
    temprano = datetime(2026, 12, 21, 3, 0, tzinfo=UTC)  # 4:00 en Madrid
    hecho = await svc.tick(None, svc.EstadoBucle(), cliente=cliente, ahora=temprano)  # type: ignore[arg-type]
    assert "energia" not in hecho


def test_sincronizacion_activa_exige_las_dos_cosas() -> None:
    base = {"welight_base_url": BASE, "welight_usuario": "u", "welight_api_key": "k"}
    assert svc.sincronizacion_activa(SimpleNamespace(**base, welight_sincronizar=True))  # type: ignore[arg-type]
    assert not svc.sincronizacion_activa(SimpleNamespace(**base, welight_sincronizar=False))  # type: ignore[arg-type]
    sin_clave = {**base, "welight_api_key": ""}
    assert not svc.sincronizacion_activa(SimpleNamespace(**sin_clave, welight_sincronizar=True))  # type: ignore[arg-type]


# ----------------------------------------------------------------------- CLI --
def test_cli_periodo() -> None:
    assert cli.periodo("2026-01-01") == (date(2026, 1, 1), date(2026, 1, 1))
    assert cli.periodo("2026-01-01:2026-01-31") == (date(2026, 1, 1), date(2026, 1, 31))
    for malo in ("2026-02-01:2026-01-01", "ayer", "a:b:c"):
        with pytest.raises(Exception, match="."):
            cli.periodo(malo)


def test_cli_por_defecto_comunicaciones_y_energia() -> None:
    a = cli.argumentos([])
    assert a.comunicaciones and a.energia and not a.eventos and not a.aplicar
    assert not cli.argumentos(["--eventos"]).energia


def test_cli_aplicar_exige_sincronizacion(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ajustes = SimpleNamespace(
        welight_base_url=BASE, welight_usuario="u", welight_api_key="k", welight_sincronizar=False
    )
    monkeypatch.setattr(cli, "get_settings", lambda: ajustes)
    monkeypatch.setattr(cli, "configure_logging", lambda: None)
    assert cli.main(["--aplicar"]) == 1
    assert "WELIGHT_SINCRONIZAR=true" in capsys.readouterr().err
    ajustes.welight_api_key = ""
    assert cli.main([]) == 1


def test_el_conector_sigue_siendo_de_solo_lectura() -> None:
    c = wl.ClienteWeLight(BASE, "u", "k")
    assert not any(hasattr(c, m) for m in ("put", "post", "delete", "_put", "_post", "controlar"))


# ------------------------------------------------- telegestión por cuadro (2b) --
def _cuadro_tele(codigo: str, en_linea: bool, comunico: bool = True, alarmas=None, revisado=AHORA):
    w = {
        "id": int(codigo[-3:]),
        "ultima_comunicacion": AHORA.isoformat() if comunico else None,
        "en_linea": en_linea,
        "alarmas": alarmas or [],
        "revisado": revisado.isoformat(),
    }
    return SimpleNamespace(codigo=codigo, nombre=codigo, metadatos={"welight": w})


def test_estado_telegestion_activa_y_cuenta() -> None:
    cuadros = [
        _cuadro_tele("CM-001", True),
        _cuadro_tele("CM-002", True, alarmas=["Apagado inesperado", "Desviación de tensión"]),
        _cuadro_tele("CM-003", False),
        SimpleNamespace(codigo="CM-004", nombre="x", metadatos={"fuente": "welight"}),
    ]
    est = svc.estado_telegestion(cuadros, AHORA)  # type: ignore[arg-type]
    assert est.activa
    assert (est.cuadros, est.en_linea, est.sin_comunicacion) == (3, 2, 1)
    assert (est.con_alarma, est.alarmas, est.pct_en_linea) == (1, 2, 66.7)
    assert svc.estado_cuadro(cuadros[0]) == ("en línea", "operativo", [])  # type: ignore[arg-type]
    assert svc.estado_cuadro(cuadros[1])[1] == "alerta"  # type: ignore[arg-type]
    assert svc.estado_cuadro(cuadros[2])[:2] == ("sin comunicación", "sin_comunicacion")  # type: ignore[arg-type]
    assert svc.estado_cuadro(cuadros[3])[1] == "sin_comunicacion"  # type: ignore[arg-type]


def test_estado_telegestion_inactiva_con_equipos_ficticios_o_sin_sincronizar() -> None:
    nunca = [_cuadro_tele(f"CM-{i:03d}", False, comunico=False) for i in range(190)]
    assert not svc.estado_telegestion(nunca, AHORA).activa  # type: ignore[arg-type]
    viejo = [_cuadro_tele("CM-001", True, revisado=AHORA - timedelta(days=2))]
    assert not svc.estado_telegestion(viejo, AHORA).activa  # type: ignore[arg-type]
    assert not svc.estado_telegestion([], AHORA).activa


def test_resumir_consumo() -> None:
    filas = [
        SimpleNamespace(
            cuadro_codigo="CM-001", kwh=20.0, horas=[2.0] * 10 + [None] * 14, horas_encendido=10
        ),
        SimpleNamespace(
            cuadro_codigo="CM-002", kwh=5.0, horas=[0.5] * 10 + [0.0] * 14, horas_encendido=12
        ),
        SimpleNamespace(cuadro_codigo="CM-003", kwh=None, horas=None, horas_encendido=None),
    ]
    c = svc.resumir_consumo(date(2026, 12, 20), filas)  # type: ignore[arg-type]
    assert c is not None
    assert (c.kwh, c.cuadros, c.horas_encendido) == (25.0, 2, 12.0)
    assert c.horas[0] == 2.5 and c.horas[23] == 0.0 and len(c.horas) == 24
    assert c.mayores[0] == ("CM-001", 20.0)
    assert svc.resumir_consumo(date(2026, 12, 20), filas[2:]) is None  # type: ignore[arg-type]


def _overview(**kw: Any) -> Any:
    from nijar_dti.schemas.verticales import AlumbradoOverview

    base = dict.fromkeys(
        [
            "total_luminarias",
            "led",
            "vsap",
            "solar",
            "operativas",
            "en_averia",
            "sin_comunicacion",
            "cuadros_total",
            "cuadros_online",
            "cuadros_alerta",
            "circuitos_total",
            "incidencias_abiertas",
        ],
        0,
    )
    base |= dict.fromkeys(
        [
            "pct_led",
            "disponibilidad_pct",
            "potencia_instalada_kw",
            "consumo_mes_kwh",
            "ahorro_energetico_pct",
        ],
        0.0,
    )
    return AlumbradoOverview(**base, zonas=[], telemetria=False, fuente_inventario="welight", **kw)


def test_semaforo_y_recomendacion_por_cuadro() -> None:
    from nijar_dti.services import direccion_service
    from nijar_dti.services.recomendaciones_service import _reglas

    def reglas(o: Any) -> list[str]:
        k = {
            "alumbrado": o,
            "agua": SimpleNamespace(fugas_detectadas=0),
            "residuos": SimpleNamespace(llenado_alto=0),
            "energia": SimpleNamespace(autoconsumo_pct=50),
            "big_data": SimpleNamespace(sentimiento_medio=0.5, menciones=0),
            "incidencias": {"criticas": 0},
        }
        return [r.titulo for r in _reglas(k) if r.area == "Alumbrado público"]

    tele = {"telegestion_cuadros": True, "cuadros_telegestion": 190}
    rojo = _overview(**tele, cuadros_sin_comunicacion=50, alarmas_cuadros=1)
    sem = direccion_service._semaforo_alumbrado(rojo)
    assert sem.estado == "rojo" and sem.indicador_clave.startswith("140/190 cuadros en línea")
    assert reglas(rojo) == ["Revisar los cuadros de alumbrado sin comunicación o con alarmas"]
    ambar = _overview(**tele, cuadros_sin_comunicacion=0, alarmas_cuadros=2)
    assert direccion_service._semaforo_alumbrado(ambar).estado == "ambar"
    verde = _overview(**tele, cuadros_sin_comunicacion=0, alarmas_cuadros=0)
    assert direccion_service._semaforo_alumbrado(verde).estado == "verde"
    assert reglas(verde) == []
    sin_tele = _overview()
    assert (
        "telegestión pendiente" in direccion_service._semaforo_alumbrado(sin_tele).indicador_clave
    )


# --------------------------------------------------------------- facturación --
def test_parsear_facturacion_formatos() -> None:
    d1 = datetime(2026, 12, 14, tzinfo=MADRID)
    ms = int(d1.timestamp() * 1000)
    seg = int((d1 + timedelta(days=1)).timestamp())
    lista = [{"daily": [[ms, 1.25], [seg, "2"]], "yearly": [[ms, 300.5]]}, {"daily": [[ms, 1]]}]
    f = wl.parsear_facturacion(lista, MADRID)
    assert f.diaria == {date(2026, 12, 14): 2.25, date(2026, 12, 15): 2.0}
    assert f.anual == {2026: 300.5} and f.total == 4.25
    envuelta = wl.parsear_facturacion({"cost": lista[:1]}, MADRID)
    assert envuelta.diaria[date(2026, 12, 14)] == 1.25
    assert wl.parsear_facturacion({"daily": [[ms, 3]]}, MADRID).total == 3
    assert wl.parsear_facturacion(None, MADRID).total == 0
    assert wl.parsear_facturacion([{"daily": [["x", 1], [ms]]}], MADRID).diaria == {}


async def test_facturacion_rutas_y_parametros(cliente: wl.ClienteWeLight, api: Api) -> None:
    await cliente.facturacion(1001, 10, 20)
    await cliente.facturacion(1001, 10, 20, teorica=True)
    rutas = [p.url.path for p in api.peticiones]
    assert rutas == ["/api/v4/invoicing/1001/", "/api/v4/theoretical-invoicing/1001/"]
    assert api.peticiones[0].url.params["start_ts"] == "10"
    assert all(p.method == "GET" for p in api.peticiones)


async def test_sincronizar_facturacion(
    bd: SimpleNamespace, cliente: wl.ClienteWeLight, api: Api
) -> None:
    r = await svc.sincronizar_facturacion(
        None,  # type: ignore[arg-type]
        cliente,
        44,
        date(2026, 12, 14),
        date(2026, 12, 20),
    )
    assert (r["cuadros"], r["cuadros_con_dato"], r["dias_guardados"]) == (2, 2, 4)
    assert (r["coste"], r["coste_teorico"], r["llamadas"]) == (9.0, 8.0, 4)
    assert ("CM-180", 1001, date(2026, 12, 14), 2.5, 2.0) in bd.facturacion
    # Sin comunicaciones sincronizadas empareja por nombre con /control/ (1 llamada más)
    assert sum(p.url.path.endswith("/control/") for p in api.peticiones) == 1
    with pytest.raises(ValueError, match="llamadas"):
        await svc.sincronizar_facturacion(
            None,  # type: ignore[arg-type]
            cliente,
            44,
            date(2026, 1, 1),
            date(2026, 6, 30),
            max_llamadas=10,
        )


async def test_tick_facturacion_semanal_por_lotes(
    bd: SimpleNamespace, cliente: wl.ClienteWeLight, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(svc, "get_settings", lambda: AJUSTES)
    monkeypatch.setattr(svc, "resolver_organizacion", _org)
    monkeypatch.setattr(svc, "FACTURACION_POR_VUELTA", 1)
    estado = svc.EstadoBucle()
    # AHORA es lunes: se encola la semana anterior
    hecho = await svc.tick(None, estado, cliente=cliente, ahora=AHORA)  # type: ignore[arg-type]
    assert estado.periodo_facturacion == (date(2026, 12, 14), date(2026, 12, 20))
    assert hecho["facturacion"]["cuadros"] == 1 and hecho["facturacion"]["pendientes"] == 1
    hecho = await svc.tick(None, estado, cliente=cliente, ahora=AHORA + timedelta(minutes=5))  # type: ignore[arg-type]
    assert hecho["facturacion"]["pendientes"] == 0
    hecho = await svc.tick(None, estado, cliente=cliente, ahora=AHORA + timedelta(minutes=10))  # type: ignore[arg-type]
    assert "facturacion" not in hecho  # la semana ya está hecha
    assert {x[0] for x in bd.facturacion} == {"CM-180", "CM-140"}


def test_resumir_facturacion() -> None:
    r = svc.resumir_facturacion(
        date(2026, 11, 1),
        date(2026, 11, 30),
        [("CM-001", 120.0, 100.0), ("CM-002", 80.0, 90.0), ("CM-003", 0.0, 0.0)],
    )
    assert r is not None
    assert (r.coste, r.coste_teorico, r.cuadros) == (200.0, 190.0, 2)
    assert r.desvios == [("CM-001", 120.0, 100.0)]
    assert svc.resumir_facturacion(date(2026, 11, 1), date(2026, 11, 30), []) is None


def test_cli_facturacion() -> None:
    a = cli.argumentos(["--facturacion"])
    assert a.facturacion[1] - a.facturacion[0] == timedelta(days=6)
    assert not a.comunicaciones
    a = cli.argumentos(["--facturacion", "2026-11-01:2026-11-30"])
    assert a.facturacion == (date(2026, 11, 1), date(2026, 11, 30))
    with pytest.raises(SystemExit):
        cli.argumentos(["--facturacion", "noviembre"])
