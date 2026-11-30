"""Tests del conector siGEUS (Distromel · RSU y limpieza viaria): parseo puro, sin red.

Los fixtures reproducen el contrato del panel web.sigeus.net (cuerpo del login,
JWT con ``customercode``/``sitecode`` y respuesta de ``RenewToken``).
"""

from __future__ import annotations

import base64
import json
import time

import pytest

from nijar_dti.config import Settings
from nijar_dti.connectors.sigeus import (
    MARGEN_CADUCIDAD_SEGUNDOS,
    RUTA_LOGIN,
    RUTA_LOGIN_OTP,
    RUTA_RENOVAR,
    VIDA_POR_DEFECTO_SEGUNDOS,
    ClienteSigeus,
    SigeusError,
    SigeusRequiere2FAError,
    cabeceras_autenticadas,
    caducidad_token,
    construir_cuerpo_login,
    decodificar_claims,
    parsear_error_backend,
    parsear_respuesta_login,
)
from nijar_dti.data.seeds.fuentes_datos import FUENTES_DATOS_SEED
from nijar_dti.schemas.gemelo import EstadoGemelo
from nijar_dti.services.sigeus_service import sigeus_configurado


def _jwt(claims: dict) -> str:
    def b64(obj: dict) -> str:
        raw = json.dumps(obj, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    return f"{b64({'alg': 'HS256', 'typ': 'JWT'})}.{b64(claims)}.firma"


TOKEN = _jwt({"sub": "tecnico", "customercode": "17", "sitecode": "3", "exp": 4_102_444_800})


class TestParseoPuro:
    def test_rutas_coinciden_con_el_panel(self):
        # Las rutas salen de assets/config/environment.config.json del panel
        assert RUTA_LOGIN == "api/session/login"
        assert RUTA_LOGIN_OTP == "api/session/loginOtp"
        assert RUTA_RENOVAR == "Api/Session/RenewToken"

    def test_cuerpo_login_como_el_panel(self):
        cuerpo = construir_cuerpo_login("tecnico", "secreto", "0005")
        assert cuerpo == {
            "customerCode": -1,
            "siteCode": -1,
            "username": "tecnico",
            "password": "secreto",
            "applicationCode": "0005",
        }
        assert construir_cuerpo_login("u", "p", "0005", 17, 3)["customerCode"] == 17

    def test_decodificar_claims_jwt_url_safe(self):
        claims = decodificar_claims(TOKEN)
        assert claims["customercode"] == "17" and claims["sitecode"] == "3"
        # Token con payload que necesita relleno base64 y caracteres '-' / '_'
        raro = _jwt({"x": "¿¿??>>", "customercode": 1})
        assert decodificar_claims(raro)["customercode"] == 1

    def test_decodificar_claims_tolerante(self):
        assert decodificar_claims("") == {}
        assert decodificar_claims("no-es-un-jwt") == {}
        assert decodificar_claims("a.b.c") == {}
        assert decodificar_claims("a." + base64.urlsafe_b64encode(b"[1]").decode() + ".c") == {}

    def test_parsear_respuesta_login_devuelve_token(self):
        assert parsear_respuesta_login({"token": TOKEN, "isAuthenticated": True}) == TOKEN

    def test_parsear_respuesta_login_detecta_2fa(self):
        with pytest.raises(SigeusRequiere2FAError):
            parsear_respuesta_login({"token": None, "requiresOtp": True})

    def test_parsear_respuesta_login_sin_token(self):
        with pytest.raises(SigeusError, match="credenciales rechazadas"):
            parsear_respuesta_login({"token": ""})
        with pytest.raises(SigeusError, match="Usuario bloqueado"):
            parsear_respuesta_login({"message": "Usuario bloqueado"})
        with pytest.raises(SigeusError):
            parsear_respuesta_login("texto plano")

    def test_parsear_error_backend_formato_real(self):
        # Cuerpo real (HTTP 400) de api.sigeus.net ante credenciales incorrectas
        cuerpo = {
            "errors": [
                {
                    "propertyName": "",
                    "errorMessage": "'' no cumple con la condición especificada.",
                    "attemptedValue": {"userName": "prueba", "password": "****"},
                    "errorCode": "error.code.login.credentials",
                }
            ],
            "exceptionType": "ValidationError",
        }
        assert parsear_error_backend(cuerpo) == (
            "error.code.login.credentials",
            "'' no cumple con la condición especificada.",
        )
        with pytest.raises(SigeusError, match=r"error\.code\.login\.credentials"):
            parsear_respuesta_login(cuerpo)
        assert parsear_error_backend({"message": "caído"}) == (None, "caído")
        assert parsear_error_backend({"errors": []}) == (None, None)
        assert parsear_error_backend("x") == (None, None)

    def test_error_backend_con_codigo_otp_es_2fa(self):
        cuerpo = {"errors": [{"errorCode": "error.code.login.otpRequired"}]}
        with pytest.raises(SigeusRequiere2FAError):
            parsear_respuesta_login(cuerpo)

    def test_cabeceras_toman_explotacion_del_jwt(self):
        cab = cabeceras_autenticadas(TOKEN)
        assert cab == {
            "Authorization": f"Bearer {TOKEN}",
            "customerCode": "17",
            "siteCode": "3",
        }

    def test_cabeceras_forzadas_por_configuracion(self):
        cab = cabeceras_autenticadas(TOKEN, customer_code=99, site_code=5)
        assert cab["customerCode"] == "99" and cab["siteCode"] == "5"

    def test_cabeceras_sin_explotacion_en_el_token(self):
        cab = cabeceras_autenticadas(_jwt({"sub": "x"}))
        assert cab == {"Authorization": f"Bearer {_jwt({'sub': 'x'})}"}

    def test_caducidad_usa_exp_con_margen(self):
        ahora = 1_000_000.0
        token = _jwt({"exp": int(ahora) + 3600})
        assert caducidad_token(token, ahora) == ahora + 3600 - MARGEN_CADUCIDAD_SEGUNDOS

    def test_caducidad_sin_exp_asume_vida_por_defecto(self):
        ahora = 1_000_000.0
        assert caducidad_token(_jwt({"sub": "x"}), ahora) == ahora + VIDA_POR_DEFECTO_SEGUNDOS
        # exp ya pasado → caduca «ahora», nunca en el pasado
        assert caducidad_token(_jwt({"exp": 1}), ahora) == ahora


class TestClienteSinRed:
    def test_url_y_cabeceras_del_cliente(self):
        c = ClienteSigeus("u", "p", base_url="https://api.sigeus.net/")
        assert c._url("api/session/login") == "https://api.sigeus.net/api/session/login"
        assert c._url("/Api/Session/RenewToken") == "https://api.sigeus.net/Api/Session/RenewToken"
        c._guardar_token(TOKEN)
        assert c.claims_sesion()["customercode"] == "17"
        assert c._cabeceras(TOKEN)["customerCode"] == "17"
        assert c._token_caduca > time.time()

    def test_codigos_negativos_no_se_fuerzan_en_cabecera(self):
        c = ClienteSigeus("u", "p", customer_code=-1, site_code=-1)
        assert c._cabeceras(_jwt({"sub": "x"})) == {"Authorization": f"Bearer {_jwt({'sub': 'x'})}"}
        forzado = ClienteSigeus("u", "p", customer_code=4, site_code=0)
        cab = forzado._cabeceras(_jwt({"sub": "x"}))
        assert cab["customerCode"] == "4" and cab["siteCode"] == "0"

    def test_cerrar_sesion_local(self):
        c = ClienteSigeus("u", "p")
        c._guardar_token(TOKEN)
        c.cerrar_sesion_local()
        assert c.claims_sesion() == {} and c._token_caduca == 0.0

    async def test_obtener_token_reutiliza_cache(self):
        c = ClienteSigeus("u", "p")
        c._guardar_token(TOKEN)
        assert await c._obtener_token(client=None) == TOKEN  # type: ignore[arg-type]

    async def test_obtener_token_renueva_antes_de_caducar(self, monkeypatch):
        c = ClienteSigeus("u", "p")
        c._token = TOKEN
        c._token_caduca = 0.0  # caducado → primero RenewToken, sin relogin
        nuevo = _jwt({"customercode": "17", "sitecode": "3", "exp": 4_102_444_800, "n": 2})

        async def renovar(client, token):
            assert token == TOKEN
            return c._guardar_token(nuevo)

        async def login(client):  # pragma: no cover - no debe llamarse
            raise AssertionError("no debe relogear si la renovación funciona")

        monkeypatch.setattr(c, "_renovar", renovar)
        monkeypatch.setattr(c, "_login", login)
        assert await c._obtener_token(client=None) == nuevo  # type: ignore[arg-type]

    async def test_obtener_token_relogea_si_no_renueva(self, monkeypatch):
        c = ClienteSigeus("u", "p")
        c._token = TOKEN
        c._token_caduca = 0.0

        async def renovar(client, token):
            return None

        async def login(client):
            return c._guardar_token(TOKEN)

        monkeypatch.setattr(c, "_renovar", renovar)
        monkeypatch.setattr(c, "_login", login)
        assert await c._obtener_token(client=None) == TOKEN  # type: ignore[arg-type]


class TestConfiguracion:
    def test_valores_por_defecto_del_panel(self):
        s = Settings()
        assert s.sigeus_base_url == "https://api.sigeus.net"
        assert s.sigeus_application_code == "0005"
        assert s.sigeus_customer_code == -1 and s.sigeus_site_code == -1
        assert s.sigeus_timeout_seconds == 12

    def test_sigeus_configurado_segun_settings(self):
        assert not sigeus_configurado(Settings())  # sin credenciales → apagado
        assert sigeus_configurado(Settings(sigeus_usuario="tecnico", sigeus_password="s"))
        assert not sigeus_configurado(Settings(sigeus_usuario="tecnico"))
        assert not sigeus_configurado(
            Settings(sigeus_usuario="t", sigeus_password="s", sigeus_base_url="")
        )

    def test_estado_gemelo_incluye_sigeus(self):
        assert EstadoGemelo(thingsboard_configurado=False).sigeus_configurado is False


class TestCatalogoFuentes:
    def test_fd116_en_el_catalogo(self):
        fd = next(f for f in FUENTES_DATOS_SEED if f["codigo"] == "FD-116")
        assert fd["origen"] == "externa" and fd["estado"] == "pendiente_acceso"
        assert fd["categoria"] == "residuos" and fd["requiere_credenciales"]
        assert "sigeus" in fd["sistema"].lower()
        assert "SIGEUS_USUARIO" in fd["credenciales_desc"]
        assert "verificar_sigeus" in fd["notas"]


# ------------------- Eventos de recogida (api/rsu/events) -------------------
# Filas reales de la pantalla «Recogidas» del panel, recortadas y anonimizadas
# (``personalResources`` sustituido por «X»).
from datetime import date, datetime  # noqa: E402

from nijar_dti.connectors.sigeus import (  # noqa: E402
    RECURSOS_NIJAR,
    RUTA_EVENTOS_RSU,
    ZONA_HORARIA,
    construir_filtro_eventos,
    contenedores_desde_eventos,
    fraccion_de,
    parsear_evento,
    parsear_eventos,
    rango_dia,
    resumen_recogidas,
    separar_vehiculo,
)


def _fila(**campos):
    base = {
        "eventId": 1,
        "fullDate": "2026-11-30T05:00:00",
        "incidenceGroup": 201,
        "incidenceType": 0,
        "incidenceGroupDescription": "Recogida pesaje / RFID",
        "incidenceTypeDescription": "",
        "resourceId": 14,
        "resource": "2051 LSJ (IVECO  S WAY 360)",
        "resourceType": "RECOLECTOR C/L",
        "latitude": 36.9118835,
        "longitude": -2.1686353333333335,
        "garbageId": 4,
        "garbage": "RESTO.",
        "weight": 0.0,
        "fillPercent": 0.0,
        "containerId": 2658,
        "containerCode": "004000000343AEB9",
        "tag": "004000000343AEB9",
        "containerType": "ROTOTANK C/LR 3000L.",
        "containerTypeCapacity": 3000,
        "collectionPointId": 628,
        "collectionPointLatitude": 36.9119,
        "collectionPointLongitude": -2.16859,
        "collectionPointType": "Punto R",
        "containerArea": "SAN ISIDRO",
        "urbanAreaSig": "San Isidro de Níjar",
        "containerAddress": "Calle del Estadio",
        "containerMunicipality": "Níjar",
        "data1": "RUTA C/LR2",
        "data2": "",
        "route": "RUTA RESTO2A S.ISIDRO.;RESTO FESTIVO INTERIOR;RUTA PORTER2 FESTIVOS",
        "observationsCode": 2,
        "personalResources": "X",
    }
    base.update(campos)
    return base


INICIO_SERVICIO = _fila(
    eventId=10,
    fullDate="2026-11-30T04:42:06",
    incidenceGroup=207,
    incidenceType=203,
    incidenceTypeDescription="Inicio servicio",
    garbageId=0,
    garbage="",
    containerId=0,
    containerCode=None,
    tag="14",
    containerType="",
    containerTypeCapacity=0,
    collectionPointId=0,
    collectionPointLatitude=0.0,
    collectionPointLongitude=0.0,
    containerArea="",
    route="",
)
RECOGIDA_PESADA = _fila(
    eventId=11,
    fullDate="2026-11-30T04:50:51",
    weight=60,
    fillPercent=22,
    containerId=2889,
    containerCode="004000000343AED3",
    containerType="CONTENUR C/LR 2400L.",
    containerTypeCapacity=2400,
)
RECOGIDA_NEGATIVA = _fila(eventId=12, fullDate="2026-11-30T05:01:25", incidenceType=99)
RECOGIDA_PAPEL = _fila(
    eventId=13,
    fullDate="2026-11-30T05:10:24",
    resourceId=8,
    resource="4209 FRT (SCANIA P270)",
    garbageId=2,
    garbage="PAPEL.",
    containerId=2541,
    containerCode="004000000343BCF2",
    containerArea="POLIGONO S-OLALLA",
    data1="RUTA CARTÓN ",
    observationsCode=1,
)
SIN_ASOCIAR = _fila(
    eventId=14,
    fullDate="2026-11-30T05:29:28",
    containerId=0,
    containerCode=None,
    tag="",
    containerArea="",
    data1="",
    observationsCode=0,
)
FIN_SERVICIO = _fila(
    eventId=15,
    fullDate="2026-11-30T11:16:09",
    incidenceGroup=207,
    incidenceType=204,
    incidenceTypeDescription="Fin servicio",
    containerId=0,
    containerCode=None,
    tag="14",
)
REPETIDA_MAS_TARDE = _fila(eventId=16, fullDate="2026-11-30T09:00:00", weight=120, fillPercent=40)

FILAS = [
    FIN_SERVICIO,
    RECOGIDA_PAPEL,
    INICIO_SERVICIO,
    RECOGIDA_PESADA,
    RECOGIDA_NEGATIVA,
    SIN_ASOCIAR,
    REPETIDA_MAS_TARDE,
]


class TestEventosRsu:
    def test_ruta_del_panel(self):
        assert RUTA_EVENTOS_RSU == "api/rsu/events/GetListAsync"

    def test_rango_dia_en_utc_como_el_panel(self):
        desde, hasta = rango_dia(date(2026, 11, 30))
        filtro = construir_filtro_eventos(desde, hasta)
        assert filtro["dateFrom"] == "2026-11-29T23:00:00.000Z"
        assert filtro["dateTo"] == "2026-11-30T22:59:59.000Z"
        assert filtro["incidenceGroups"] == [201, 210, 207]
        assert filtro["resourceIds"] == list(RECURSOS_NIJAR)
        assert filtro["isDoor2Door"] is None and filtro["containerCode"] == ""

    def test_rango_dia_en_verano(self):
        desde, _ = rango_dia(date(2026, 7, 1))
        assert construir_filtro_eventos(desde, desde)["dateFrom"] == "2026-06-30T22:00:00.000Z"

    def test_fraccion_por_id_y_por_nombre(self):
        assert fraccion_de(4) == "resto"
        assert fraccion_de(11) == "organica"
        assert fraccion_de(0, "PAPEL.") == "papel"
        assert fraccion_de(0, "") is None

    def test_separar_vehiculo(self):
        assert separar_vehiculo("2051 LSJ (IVECO  S WAY 360)") == ("2051 LSJ", "IVECO S WAY 360")
        assert separar_vehiculo("SIN MODELO") == ("SIN MODELO", "")

    def test_parsear_recogida_descarta_personal(self):
        e = parsear_evento(RECOGIDA_PESADA)
        assert e is not None and e.es_recogida and not e.pesada_negativa
        assert e.fecha == datetime(2026, 11, 30, 4, 50, 51, tzinfo=ZONA_HORARIA)
        assert e.fraccion == "resto" and e.peso_kg == 60 and e.llenado_pct == 22
        assert e.contenedor_codigo == "004000000343AED3" and e.contenedor_capacidad_l == 2400
        assert e.punto_latitud == 36.9119 and e.asociacion == "gps"
        assert e.matricula == "2051 LSJ" and e.ruta == "RUTA C/LR2"
        assert e.rutas_planificadas[0] == "RUTA RESTO2A S.ISIDRO."
        from dataclasses import fields

        nombres = {f.name for f in fields(e)}
        assert not any("personal" in n for n in nombres)
        assert "'X'" not in repr(e)

    def test_parsear_hito_de_servicio(self):
        e = parsear_evento(INICIO_SERVICIO)
        assert e is not None and not e.es_recogida
        assert e.hito_servicio == "inicio_servicio"
        assert e.contenedor_id is None and e.contenedor_codigo == ""
        assert e.punto_latitud is None and e.fraccion is None

    def test_parsear_filas_invalidas(self):
        assert parsear_evento("x") is None
        assert parsear_evento({"weight": 1}) is None
        assert parsear_eventos({"no": "lista"}) == []

    def test_eventos_ordenados_por_fecha(self):
        eventos = parsear_eventos(FILAS)
        assert [e.evento_id for e in eventos] == [10, 11, 12, 13, 14, 16, 15]

    def test_resumen_del_dia(self):
        r = resumen_recogidas(parsear_eventos(FILAS))
        assert r["eventos"] == 7 and r["recogidas"] == 5
        assert r["contenedores_distintos"] == 3
        assert r["kg_total"] == 180.0 and r["recogidas_pesadas"] == 2
        assert r["pesadas_negativas"] == 1 and r["sin_asociar"] == 1
        assert r["por_fraccion"] == {"resto": 4, "papel": 1}
        assert r["por_asociacion"] == {"gps": 3, "tag": 1, "ninguna": 1}
        assert r["por_zona"]["SAN ISIDRO"] == 3 and r["por_zona"]["sin zona"] == 1
        principal = r["vehiculos"][0]
        assert principal["matricula"] == "2051 LSJ" and principal["recogidas"] == 4
        assert principal["inicio"].hour == 4 and principal["fin"].hour == 11

    def test_inventario_de_contenedores_se_queda_con_lo_ultimo(self):
        cont = contenedores_desde_eventos(parsear_eventos(FILAS))
        assert set(cont) == {"004000000343AED3", "004000000343AEB9", "004000000343BCF2"}
        c = cont["004000000343AEB9"]
        assert c.recogidas == 2 and c.ultimo_llenado_pct == 40
        assert c.ultima_recogida.hour == 9
        assert (c.latitud, c.longitud) == (36.9119, -2.16859)
        assert c.fraccion == "resto" and c.capacidad_l == 3000 and c.zona == "SAN ISIDRO"

    def test_recursos_configurados(self):
        from nijar_dti.services.sigeus_service import recursos_configurados

        assert recursos_configurados(Settings(sigeus_recursos="")) == RECURSOS_NIJAR
        assert recursos_configurados(Settings(sigeus_recursos="14, 8,x")) == (14, 8)

    async def test_cliente_envia_el_filtro_del_panel(self, monkeypatch):
        cliente = ClienteSigeus("u", "p")
        enviado = {}

        async def falso_post(ruta, cuerpo):
            enviado["ruta"], enviado["cuerpo"] = ruta, cuerpo
            return FILAS

        monkeypatch.setattr(cliente, "post", falso_post)
        eventos = await cliente.eventos_dia(date(2026, 11, 30), (14,))
        assert enviado["ruta"] == RUTA_EVENTOS_RSU
        assert enviado["cuerpo"]["resourceIds"] == [14]
        assert len(eventos) == 7
