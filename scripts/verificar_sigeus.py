#!/usr/bin/env python3
"""Verificador de la integración siGEUS (Plataforma Distromel): RSU y limpieza viaria.

Comprueba que la plataforma puede iniciar sesión en el backend de siGEUS con
el usuario técnico facilitado, leer el perfil y validar la sesión. Requiere
``SIGEUS_USUARIO`` y ``SIGEUS_PASSWORD``. Solo lectura.

Uso:
    python -m scripts.verificar_sigeus
    python scripts/verificar_sigeus.py
"""

from __future__ import annotations

import asyncio
import sys
from datetime import date, timedelta

from nijar_dti.connectors.sigeus import SigeusError, SigeusRequiere2FAError, resumen_entradas
from nijar_dti.services import sigeus_service as svc

OK = "\033[92m✔\033[0m"
FAIL = "\033[91m✘\033[0m"
WARN = "\033[93m▲\033[0m"


def _linea(estado: str, titulo: str, detalle: str = "") -> None:
    print(f"  {estado}  {titulo}" + (f"  —  {detalle}" if detalle else ""))


async def _run() -> int:
    print("\n== Verificación de la integración siGEUS (Distromel · RSU y limpieza viaria) ==\n")
    if not svc.sigeus_configurado():
        _linea(FAIL, "siGEUS sin configurar", "faltan SIGEUS_USUARIO / SIGEUS_PASSWORD")
        print("\nResultado: FALLA (configuración).\n")
        return 1
    _linea(OK, "Configuración presente")

    try:
        acceso = await svc.comprobar_acceso()
    except SigeusRequiere2FAError as e:
        _linea(FAIL, "La cuenta exige segundo factor (OTP)", str(e))
        print("\nResultado: FALLA · pedir a Distromel un usuario técnico sin 2FA.\n")
        return 1
    except SigeusError as e:
        _linea(FAIL, "No se puede iniciar sesión en siGEUS", str(e))
        print("\nResultado: FALLA · 1 error(es).\n")
        return 1

    usuario = acceso["usuario"]
    nombre = usuario.get("userName") or usuario.get("username") or usuario.get("name") or "?"
    _linea(OK, "Login correcto", f"usuario «{nombre}»")
    cc, sc = acceso["customer_code"], acceso["site_code"]
    if cc is not None or sc is not None:
        _linea(OK, "Explotación asignada", f"customerCode={cc} · siteCode={sc}")
    else:
        _linea(WARN, "El token no indica explotación", "fijar SIGEUS_CUSTOMER_CODE / SITE_CODE")
    if acceso["sesion_valida"]:
        _linea(OK, "Sesión validada por el backend (checkAuthAsync)")
    else:
        _linea(WARN, "checkAuthAsync no confirma la sesión", "revisar códigos de explotación")

    ayer = date.today() - timedelta(days=1)
    try:
        datos = await svc.recogidas_dia(ayer)
    except SigeusError as e:
        _linea(FAIL, "No se pueden leer las recogidas", str(e))
        print("\nResultado: FALLA · revisar los roles RSU del usuario técnico.\n")
        return 1
    r = datos["resumen"]
    if r["recogidas"]:
        _linea(
            OK,
            f"Recogidas del {ayer:%d/%m/%Y}",
            f"{r['recogidas']} levantamientos · {r['contenedores_distintos']} contenedores · "
            f"{r['kg_total']} kg · {len(r['vehiculos'])} vehículos",
        )
        fracciones = ", ".join(f"{k} {v}" for k, v in sorted(r["por_fraccion"].items()))
        _linea(OK, "Por fracción", fracciones)
        if r["sin_asociar"] or r["pesadas_negativas"]:
            _linea(
                WARN,
                "Calidad del dato",
                f"{r['sin_asociar']} sin contenedor asociado · "
                f"{r['pesadas_negativas']} pesadas negativas",
            )
    else:
        _linea(WARN, f"Sin recogidas el {ayer:%d/%m/%Y}", f"{r['eventos']} eventos de servicio")

    try:
        entradas = await svc.entradas_dia(ayer)
    except SigeusError as e:
        _linea(WARN, "No se pueden leer las entradas en planta", str(e))
    else:
        re_ = resumen_entradas(entradas)
        if re_["descargas"]:
            fr = ", ".join(
                f"{k} {v / 1000:.1f} t" for k, v in sorted(re_["kg_por_fraccion"].items())
            )
            _linea(
                OK,
                f"Descargas en planta del {ayer:%d/%m/%Y}",
                f"{re_['descargas']} viajes · {re_['kg_planta'] / 1000:.1f} t ({fr})",
            )
        else:
            _linea(WARN, f"Sin descargas en planta el {ayer:%d/%m/%Y}")

    print()
    print("Resultado: TODO OK. Acceso a siGEUS operativo y recogidas legibles.\n")
    return 0


def main() -> int:
    return asyncio.run(_run())


if __name__ == "__main__":
    sys.exit(main())
