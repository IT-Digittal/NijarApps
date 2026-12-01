"""Texto legible de los errores de red de los conectores.

Muchos errores de ``httpx`` (``ConnectTimeout``, ``ReadTimeout``, ``ConnectError``
sin detalle…) tienen el mensaje vacío: sin el tipo, el error que llega al panel
o a la API es «Login fallido: » y no dice si es la red, un tiempo de espera o
las credenciales.
"""

from __future__ import annotations

import httpx

_EXPLICACION = {
    httpx.ConnectTimeout: "sin respuesta al conectar (tiempo agotado)",
    httpx.ReadTimeout: "sin respuesta del servidor (tiempo agotado)",
    httpx.WriteTimeout: "tiempo agotado al enviar",
    httpx.PoolTimeout: "tiempo agotado esperando conexión",
    httpx.ConnectError: "no se puede conectar (DNS, puerto cerrado o cortafuegos)",
    httpx.RemoteProtocolError: "el servidor cerró la conexión",
}


def describir_error(exc: BaseException) -> str:
    """``"ConnectTimeout: sin respuesta al conectar (tiempo agotado)"`` en vez de ``""``.

    Incluye el tipo y, si lo hay, el mensaje original (que en httpx no lleva
    credenciales: solo URL y código de estado).
    """
    texto = str(exc).strip()
    if not texto:
        texto = next((v for t, v in _EXPLICACION.items() if isinstance(exc, t)), "sin detalle")
    return f"{type(exc).__name__}: {texto}"
