"""Recepción del telecontrol del agua (Aqualia): validación, IP de origen y API.

Sin base de datos: el guardado se sustituye en las pruebas de la API. La prueba
contra PostgreSQL (reenvíos sin duplicados, lotes de 5.000) se hizo en local.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from nijar_dti.config import get_settings
from nijar_dti.core.database import get_db
from nijar_dti.main import app
from nijar_dti.services import agua_telecontrol_service as svc

AHORA = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
CLAVE = "clave-de-pruebas-de-tests-0123456789abcdef"


def _lectura(**campos):
    base = {
        "punto": "DEP-SANJOSE-01",
        "variable": "nivel",
        "valor": 3.42,
        "unidad": "m",
        "momento": "2026-12-16T10:15:00+01:00",
    }
    base.update(campos)
    return base


class TestValidacion:
    def test_lectura_valida(self):
        lec = svc.validar_lectura(_lectura(calidad="buena"), AHORA)
        assert lec.punto == "DEP-SANJOSE-01" and lec.variable == "nivel" and lec.valor == 3.42
        assert lec.momento == datetime(2026, 12, 16, 9, 15, tzinfo=UTC)  # se guarda en UTC
        assert lec.unidad == "m" and lec.calidad == "buena"

    def test_normaliza_variable_y_valor_en_texto(self):
        lec = svc.validar_lectura(_lectura(variable="Caudal salida", valor="12,5"), AHORA)
        assert lec.variable == "caudal_salida" and lec.valor == 12.5

    @pytest.mark.parametrize(
        ("campos", "motivo"),
        [
            ({"punto": ""}, "falta «punto»"),
            ({"punto": "DEP 01"}, "solo admite"),
            ({"variable": "presión"}, "sin tildes"),
            ({"valor": None}, "número"),
            ({"valor": True}, "número"),
            ({"valor": "NaN"}, "finito"),
            ({"momento": "2026-12-16T10:15:00"}, "zona horaria"),
            ({"momento": "ayer"}, "ISO 8601"),
            ({"momento": "1999-12-31T23:00:00Z"}, "anterior al año 2000"),
            ({"momento": "2026-12-18T10:00:00Z"}, "futuro"),
            ({"unidad": "x" * 21}, "máximo 20"),
        ],
    )
    def test_rechazos(self, campos, motivo):
        with pytest.raises(ValueError, match=motivo):
            svc.validar_lectura(_lectura(**campos), AHORA)

    def test_lote_parcial_y_sin_repetir_clave(self):
        filas = [
            _lectura(valor=1),
            _lectura(valor=2),  # misma clave: gana la última
            _lectura(variable="caudal"),
            "no es un objeto",
            _lectura(momento="sin fecha"),
        ]
        validas, rechazos = svc.validar_lecturas(filas, AHORA)
        assert sorted((v.variable, v.valor) for v in validas) == [("caudal", 3.42), ("nivel", 2.0)]
        assert [r["indice"] for r in rechazos] == [3, 4]

    def test_punto(self):
        p = svc.validar_punto(
            {
                "codigo": "DEP-01",
                "nombre": "Depósito  San José",
                "tipo": "Depósito",
                "latitud": 36.765,
                "longitud": -2.11,
                "variables": [{"variable": "Nivel", "unidad": "m"}, "caudal", "caudal"],
            }
        )
        assert (p.tipo, p.nombre, p.latitud) == ("deposito", "Depósito San José", 36.765)
        assert p.variables == (("nivel", "m"), ("caudal", ""))
        assert svc.validar_punto({"codigo": "X", "tipo": "raro"}).tipo == "otro"
        with pytest.raises(ValueError, match="van juntas"):
            svc.validar_punto({"codigo": "X", "latitud": 36.8})
        with pytest.raises(ValueError, match="fuera de rango"):
            svc.validar_punto({"codigo": "X", "latitud": 136.8, "longitud": 0})

    def test_lote_mal_formado(self):
        with pytest.raises(svc.LoteInvalidoError, match="lista «lecturas»"):
            svc.lista_del_lote([1, 2], "lecturas")
        with pytest.raises(svc.LoteInvalidoError, match="vacía"):
            svc.lista_del_lote({"lecturas": []}, "lecturas")


class TestIpOrigen:
    def test_detras_de_caddy_usa_la_ultima_de_x_forwarded_for(self):
        assert svc.ip_cliente("172.18.0.5", "20.76.12.63") == "20.76.12.63"
        assert svc.ip_cliente("172.18.0.5", "9.9.9.9, 20.76.12.63") == "20.76.12.63"
        assert svc.ip_cliente("127.0.0.1", None) == "127.0.0.1"

    def test_conexion_publica_no_se_fia_de_la_cabecera(self):
        assert svc.ip_cliente("1.2.3.4", "20.76.12.63") == "1.2.3.4"

    def test_lista_de_permitidas(self):
        redes = svc.ips_permitidas("20.76.12.63, 10.0.0.0/8")
        assert svc.ip_permitida("20.76.12.63", redes)
        assert svc.ip_permitida("10.1.2.3", redes)
        assert not svc.ip_permitida("20.76.12.64", redes)
        assert not svc.ip_permitida(None, redes)
        assert svc.ip_permitida("1.2.3.4", svc.ips_permitidas(""))  # sin lista: sin filtro


class TestApi:
    @pytest.fixture
    def cliente(self, monkeypatch):
        s = get_settings()
        monkeypatch.setattr(s, "agua_telecontrol_clave", CLAVE)
        monkeypatch.setattr(s, "agua_telecontrol_ips", "20.76.12.63")
        guardadas: list = []

        async def guardar(_db, lecturas):
            guardadas.extend(lecturas)
            return {"insertadas": len(lecturas), "actualizadas": 0, "sin_cambios": 0}

        async def desconocidos(_db, codigos):
            return sorted(codigos)

        async def sin_db():
            yield None

        monkeypatch.setattr(svc, "guardar_lecturas", guardar)
        monkeypatch.setattr(svc, "codigos_desconocidos", desconocidos)
        app.dependency_overrides[get_db] = sin_db
        try:
            with TestClient(app, client=("172.18.0.5", 50000)) as c:
                yield c, guardadas
        finally:
            app.dependency_overrides.pop(get_db, None)

    def _post(self, c, cuerpo, clave=CLAVE, ip="20.76.12.63"):
        return c.post(
            "/api/v1/agua/telecontrol/lecturas",
            json=cuerpo,
            headers={"X-API-Key": clave, "X-Forwarded-For": ip},
        )

    def test_recibe_lote_parcial(self, cliente):
        c, guardadas = cliente
        momento = datetime.now(UTC).replace(microsecond=0).isoformat()
        r = self._post(c, {"lecturas": [_lectura(momento=momento), _lectura(momento="sin zona")]})
        assert r.status_code == 200
        datos = r.json()
        assert (datos["recibidas"], datos["validas"], datos["rechazadas"]) == (2, 1, 1)
        assert datos["rechazos"][0]["indice"] == 1 and datos["entorno"] == "pruebas"
        assert datos["puntos_sin_catalogo"] == ["DEP-SANJOSE-01"] and len(guardadas) == 1

    def test_seguridad(self, cliente):
        c, _ = cliente
        cuerpo = {"lecturas": [_lectura()]}
        assert self._post(c, cuerpo, clave="mala").status_code == 401
        assert self._post(c, cuerpo, ip="1.2.3.4").status_code == 403
        r = c.post("/api/v1/agua/telecontrol/lecturas", json=cuerpo)
        assert r.status_code in (401, 403)  # sin clave ni IP de Aqualia

    def test_limites_y_forma(self, cliente, monkeypatch):
        c, _ = cliente
        monkeypatch.setattr(get_settings(), "agua_telecontrol_max_lecturas", 2)
        r = self._post(c, {"lecturas": [_lectura()] * 3})
        assert r.status_code == 413
        assert r.json()["code"] == "PAYLOAD_TOO_LARGE"
        assert self._post(c, [1, 2]).status_code == 422

    def test_sin_clave_configurada_no_recibe(self, cliente, monkeypatch):
        c, _ = cliente
        monkeypatch.setattr(get_settings(), "agua_telecontrol_clave", "corta")
        assert self._post(c, {"lecturas": [_lectura()]}).status_code == 503
