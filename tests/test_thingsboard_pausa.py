"""Tras un fallo general, el cliente de ThingsBoard deja de llamar durante la pausa.

Caso real (01/12/2026): ThingsBoard sin conexión a su base de datos respondía
500 al login tras 30 s; cada petición de banderas lo volvía a intentar.
"""

from __future__ import annotations

import httpx
import pytest

from nijar_dti.connectors import thingsboard as tb_mod
from nijar_dti.connectors.thingsboard import ClienteThingsBoard, ThingsBoardError


class _Servidor:
    """ThingsBoard simulado: cuenta peticiones y responde según ``modo``."""

    def __init__(self) -> None:
        self.peticiones: list[str] = []
        self.modo = "caido"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.peticiones.append(request.url.path)
        if self.modo == "caido":
            return httpx.Response(500, json={"status": 500, "error": "Internal Server Error"})
        if request.url.path == "/api/auth/login":
            return httpx.Response(200, json={"token": "t"})
        if request.url.path.endswith("/no-existe"):
            return httpx.Response(404, json={})
        return httpx.Response(200, json={"data": [{"id": {"id": "d1"}}]})


@pytest.fixture
def servidor(monkeypatch):
    srv = _Servidor()
    original = httpx.AsyncClient.__init__

    def con_transporte(self, *args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(srv)
        original(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", con_transporte)
    return srv


@pytest.fixture
def reloj(monkeypatch):
    ahora = [1000.0]
    monkeypatch.setattr(tb_mod.time, "monotonic", lambda: ahora[0])
    return ahora


async def test_tras_un_500_no_vuelve_a_llamar_durante_la_pausa(servidor, reloj):
    cliente = ClienteThingsBoard("https://tb.example", "u", "p", pausa_tras_fallo_seconds=300)
    with pytest.raises(ThingsBoardError, match="Login en ThingsBoard fallido"):
        await cliente.dispositivos("Bandera playas")
    assert servidor.peticiones == ["/api/auth/login"]

    reloj[0] += 60
    with pytest.raises(ThingsBoardError) as info:
        await cliente.dispositivos("Bandera playas")
    assert servidor.peticiones == ["/api/auth/login"]  # ninguna petición nueva
    assert "ThingsBoard no disponible" in str(info.value)
    assert "500" in str(info.value) and "se reintentará en 241 s" in str(info.value)


async def test_pasada_la_pausa_reintenta_y_se_recupera(servidor, reloj):
    cliente = ClienteThingsBoard("https://tb.example", "u", "p", pausa_tras_fallo_seconds=300)
    with pytest.raises(ThingsBoardError):
        await cliente.dispositivos("Bandera playas")
    servidor.modo = "bien"
    reloj[0] += 301
    assert await cliente.dispositivos("Bandera playas") == [{"id": {"id": "d1"}}]
    assert cliente.en_pausa() == 0


async def test_un_404_de_una_ruta_no_pausa_el_resto(servidor, reloj):
    servidor.modo = "bien"
    cliente = ClienteThingsBoard("https://tb.example", "u", "p", pausa_tras_fallo_seconds=300)
    with pytest.raises(ThingsBoardError, match="404"):
        await cliente._get("/api/no-existe")
    assert cliente.en_pausa() == 0
    assert await cliente.dispositivos("Bandera playas")


async def test_pausa_cero_desactiva_el_mecanismo(servidor, reloj):
    cliente = ClienteThingsBoard("https://tb.example", "u", "p", pausa_tras_fallo_seconds=0)
    for _ in range(2):
        with pytest.raises(ThingsBoardError, match="Login"):
            await cliente.dispositivos("Bandera playas")
    assert servidor.peticiones == ["/api/auth/login", "/api/auth/login"]
