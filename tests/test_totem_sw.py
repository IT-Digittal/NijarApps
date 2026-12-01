"""El service worker del tótem se sirve dentro de /totem/ y la página lo registra.

La prueba de comportamiento (sin red, 3G lenta, actualización en segundo plano y
versión nueva) se hace con Playwright contra la API real; aquí solo se
comprueba lo que podría romperse sin que nadie lo note en CI.
"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from nijar_dti.main import app

TOTEM = Path(__file__).resolve().parents[1] / "frontend" / "totem"


def test_sw_se_sirve_en_el_alcance_del_totem():
    with TestClient(app) as cliente:
        r = cliente.get("/totem/sw.js")
    assert r.status_code == 200
    assert "javascript" in r.headers["content-type"]
    assert 'self.addEventListener("fetch"' in r.text


def test_la_pagina_registra_el_sw_con_alcance_del_totem():
    js = (TOTEM / "assets" / "totem.js").read_text(encoding="utf-8")
    assert 'register("./sw.js", { scope: "./" })' in js


def test_sw_no_intercepta_peticiones_que_no_son_get():
    sw = (TOTEM / "sw.js").read_text(encoding="utf-8")
    assert 'if (peticion.method !== "GET") return;' in sw
    # chatbot, voz, rutas y métricas nunca pasan por la caché de datos
    rutas = re.search(r"const RUTAS_DATOS = /(.+)/;", sw)
    assert rutas is not None
    for privada in ("chatbot", "auth", "dashboards", "usuarios"):
        assert privada not in rutas.group(1)


def test_index_referencia_recursos_que_existen():
    """El SW descarga lo que referencia index.html: si falta algo, no se instala."""
    html = (TOTEM / "index.html").read_text(encoding="utf-8")
    for ref in re.findall(r'(?:src|href)="(\./assets/[^"?#]+)', html):
        assert (TOTEM / ref).exists(), ref
