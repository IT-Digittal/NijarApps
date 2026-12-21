#!/usr/bin/env python3
"""Verificador de la telegestión WeLight (SOL-X) · solo lectura.

Atajo de ``python -m nijar_dti.workers.verificar_welight`` (mismas opciones:
``--json``, ``--sin-bd``). Requiere ``WELIGHT_USUARIO`` y ``WELIGHT_API_KEY``.

Uso:
    python -m scripts.verificar_welight
    docker exec nijar-dti-api python -m nijar_dti.workers.verificar_welight
"""

from nijar_dti.workers.verificar_welight import main

if __name__ == "__main__":
    main()
