"""Los errores de red de los conectores dicen qué ha pasado aunque httpx no traiga texto."""

from __future__ import annotations

import httpx
import pytest

from nijar_dti.connectors._errores import describir_error
from nijar_dti.connectors.thingsboard import ClienteThingsBoard, ThingsBoardError


def test_error_sin_texto_lleva_tipo_y_explicacion():
    assert describir_error(httpx.ConnectTimeout("")) == (
        "ConnectTimeout: sin respuesta al conectar (tiempo agotado)"
    )
    assert describir_error(httpx.ConnectError("")).startswith("ConnectError: no se puede conectar")
    assert describir_error(RuntimeError()) == "RuntimeError: sin detalle"


def test_error_con_texto_lo_conserva():
    peticion = httpx.Request("POST", "https://tb.example/api/auth/login")
    respuesta = httpx.Response(401, request=peticion)
    exc = httpx.HTTPStatusError(
        "Client error '401 Unauthorized'", request=peticion, response=respuesta
    )
    assert describir_error(exc) == "HTTPStatusError: Client error '401 Unauthorized'"


async def test_login_thingsboard_sin_red_explica_el_motivo(monkeypatch):
    """Antes: «Login en ThingsBoard fallido: » (vacío) ante un tiempo agotado."""

    def sin_respuesta(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("", request=request)

    original = httpx.AsyncClient.__init__

    def con_transporte(self, *args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(sin_respuesta)
        original(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", con_transporte)
    cliente = ClienteThingsBoard("https://tb.example", "usuario", "clave")
    with pytest.raises(ThingsBoardError) as info:
        await cliente.dispositivos("Bandera playas")
    assert str(info.value) == (
        "Login en ThingsBoard fallido: ConnectTimeout: sin respuesta al conectar (tiempo agotado)"
    )
    assert "clave" not in str(info.value)
