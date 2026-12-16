"""Respuesta JSON de la API con la librería estándar (sustituye a ``ORJSONResponse``).

Se mantiene lo que hacía orjson y la API ya daba por hecho:

- ``NaN`` e infinitos salen como ``null`` (la ``JSONResponse`` de Starlette
  lanzaría un error y la petición acabaría en 500).
- Fechas, UUID, ``Decimal``, enumerados, dataclasses y modelos de Pydantic se
  serializan con ``jsonable_encoder`` de FastAPI.
- Salida compacta en UTF-8, sin escapar tildes.
"""

from __future__ import annotations

import json
import math
from typing import Any

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse


def _sin_no_finitos(valor: Any) -> Any:
    """Copia de ``valor`` con ``NaN``/``±inf`` cambiados por ``None``."""
    if isinstance(valor, float):
        return valor if math.isfinite(valor) else None
    if isinstance(valor, dict):
        return {k: _sin_no_finitos(v) for k, v in valor.items()}
    if isinstance(valor, list | tuple):
        return [_sin_no_finitos(v) for v in valor]
    return valor


def _a_json(contenido: Any) -> str:
    return json.dumps(
        contenido,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        default=jsonable_encoder,
    )


def a_json(contenido: Any) -> bytes:
    """Serializa ``contenido`` como JSON válido (los no finitos salen como ``null``)."""
    try:
        texto = _a_json(contenido)
    except ValueError:
        # Solo se recorre la estructura cuando de verdad trae NaN o infinitos.
        texto = _a_json(_sin_no_finitos(jsonable_encoder(contenido)))
    return texto.encode("utf-8")


class RespuestaJSON(JSONResponse):
    """``JSONResponse`` por defecto de la API."""

    def render(self, content: Any) -> bytes:
        return a_json(content)
