"""Respuesta JSON de la API sin orjson: tipos habituales y no finitos."""

import json
import math
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum

from fastapi.testclient import TestClient

from nijar_dti.core.respuesta_json import RespuestaJSON, a_json
from nijar_dti.main import app


class _Color(StrEnum):
    VERDE = "verde"


def test_tipos_habituales():
    ident = uuid.uuid4()
    datos = {
        "momento": datetime(2026, 12, 18, 9, 45, tzinfo=UTC),
        "dia": date(2026, 12, 18),
        "id": ident,
        "importe": Decimal("12.5"),
        "color": _Color.VERDE,
        "texto": "Níjar",
        "lista": (1, 2),
    }
    salida = a_json(datos)
    assert "Níjar".encode() in salida  # sin escapar tildes
    assert json.loads(salida) == {
        "momento": "2026-12-18T09:45:00+00:00",
        "dia": "2026-12-18",
        "id": str(ident),
        "importe": 12.5,
        "color": "verde",
        "texto": "Níjar",
        "lista": [1, 2],
    }


def test_no_finitos_salen_como_null():
    datos = {"a": math.nan, "b": [1.0, math.inf, {"c": -math.inf}], "d": 2.5}
    assert json.loads(a_json(datos)) == {"a": None, "b": [1.0, None, {"c": None}], "d": 2.5}


def test_respuesta_por_defecto_de_la_api():
    assert app.router.default_response_class is RespuestaJSON
    r = TestClient(app).get("/api/v1/health")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
