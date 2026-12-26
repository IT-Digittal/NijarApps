"""Endpoints de las verticales Smart City (alumbrado, agua, residuos,
movilidad, seguridad y energía).

El acceso de lectura se controla por permiso de módulo (`ver_alumbrado`,
`ver_agua`, …): un rol restringido recibe 403 aunque llame directo a la API.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nijar_dti.api.v1.dependencies import get_current_user, require_permiso, require_roles
from nijar_dti.config import get_settings
from nijar_dti.connectors.datadis_fichero import FicheroDatadisError, leer_fichero
from nijar_dti.core.database import get_db
from nijar_dti.core.export import csv_response
from nijar_dti.models.energia_datadis import ConsumoHorarioEnergia, EnergiaMunicipioDiario
from nijar_dti.models.verticales import SuministroEnergia
from nijar_dti.schemas.auth import CurrentUser
from nijar_dti.schemas.verticales import (
    AguaOverview,
    AlumbradoEnergia,
    AlumbradoOverview,
    CamaraCCTVOut,
    ContenedoresPage,
    CuadroMandoOut,
    DetalleSuministroEnergia,
    EnergiaMunicipioSerie,
    EnergiaOverview,
    EstadoDatadis,
    ImportacionDatadisOut,
    LecturaHorariaOut,
    LuminariasPage,
    MovilidadOverview,
    PuntoMovilidadOut,
    RecogidaDiariaOut,
    RegistrosPage,
    RegistroVerticalOut,
    ResiduosOverview,
    ResumenEnergiaMunicipal,
    ResumenRegistros,
    SectorAguaOut,
    SeguridadOverview,
    SuministroAnalisis,
    SuministrosPage,
    ZonaAlumbradoOut,
)
from nijar_dti.services import (
    alumbrado_energia_service,
    datadis_service,
    energia_anexos_service,
    energia_municipal_service,
    registros_service,
    residuos_sigeus_service,
    sigeus_service,
)
from nijar_dti.services import verticales_service as svc

router = APIRouter()

# Guardas por permiso de módulo (una por vertical).
_ver_alumbrado = require_permiso("ver_alumbrado")
_ver_agua = require_permiso("ver_agua")
_ver_residuos = require_permiso("ver_residuos")
_ver_movilidad = require_permiso("ver_movilidad")
_ver_seguridad = require_permiso("ver_seguridad")
_ver_energia = require_permiso("ver_energia")
_importar_energia = require_roles("administrador_tic", "analista_datos")
_sincronizar_residuos = require_roles("administrador_tic", "analista_datos")


# --------------------------------------------------------------- ALUMBRADO
@router.get(
    "/alumbrado/overview",
    response_model=AlumbradoOverview,
    summary="KPIs del alumbrado",
)
async def alumbrado_overview(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_alumbrado)
) -> AlumbradoOverview:
    return await svc.alumbrado_overview(db)


@router.get(
    "/alumbrado/energia",
    response_model=AlumbradoEnergia,
    summary="Consumo real del alumbrado (telegestión WeLight)",
)
async def alumbrado_energia(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_alumbrado)
) -> AlumbradoEnergia:
    """kWh por mes, día, núcleo y cuadro desde ``alumbrado_energia_diaria``."""
    return await alumbrado_energia_service.resumen(db)


@router.get(
    "/alumbrado/zonas",
    response_model=list[ZonaAlumbradoOut],
    summary="Zonas de alumbrado",
)
async def alumbrado_zonas(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_alumbrado)
) -> list[ZonaAlumbradoOut]:
    return await svc.alumbrado_zonas(db)


@router.get(
    "/alumbrado/cuadros",
    response_model=list[CuadroMandoOut],
    summary="Cuadros de mando",
)
async def alumbrado_cuadros(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_alumbrado)
) -> list[CuadroMandoOut]:
    return await svc.alumbrado_cuadros(db)


@router.get(
    "/alumbrado/luminarias",
    response_model=LuminariasPage,
    summary="Inventario de luminarias",
)
async def alumbrado_luminarias(
    zona: str | None = Query(None),
    estado: str | None = Query(None),
    tecnologia: str | None = Query(None),
    buscar: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(_ver_alumbrado),
) -> LuminariasPage:
    return await svc.alumbrado_luminarias(db, zona, estado, tecnologia, buscar, page, page_size)


# -------------------------------------------------------------------- AGUA
@router.get(
    "/agua/overview",
    response_model=AguaOverview,
    summary="KPIs del ciclo del agua",
)
async def agua_overview(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_agua)
) -> AguaOverview:
    return await svc.agua_overview(db)


@router.get(
    "/agua/sectores",
    response_model=list[SectorAguaOut],
    summary="Sectores hidráulicos",
)
async def agua_sectores(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_agua)
) -> list[SectorAguaOut]:
    return await svc.agua_sectores(db)


# ---------------------------------------------------------------- RESIDUOS
@router.get(
    "/residuos/overview",
    response_model=ResiduosOverview,
    summary="KPIs de residuos",
)
async def residuos_overview(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_residuos)
) -> ResiduosOverview:
    return await svc.residuos_overview(db)


@router.get(
    "/residuos/contenedores",
    response_model=ContenedoresPage,
    summary="Contenedores",
)
async def residuos_contenedores(
    zona: str | None = Query(None),
    fraccion: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(_ver_residuos),
) -> ContenedoresPage:
    return await svc.residuos_contenedores(db, zona, fraccion, page, page_size)


@router.get(
    "/residuos/recogidas",
    response_model=list[RecogidaDiariaOut],
    summary="Recogidas diarias de residuos (siGEUS)",
)
async def residuos_recogidas(
    desde: date | None = Query(None, description="Por defecto, hace 30 días"),
    hasta: date | None = Query(None, description="Por defecto, hoy"),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(_ver_residuos),
) -> list[RecogidaDiariaOut]:
    fin = hasta or datetime.now(UTC).date()
    inicio = desde or fin - timedelta(days=30)
    if inicio > fin:
        raise HTTPException(status_code=422, detail="«desde» es posterior a «hasta»")
    if (fin - inicio).days > 400:
        raise HTTPException(status_code=422, detail="El intervalo máximo es de 400 días")
    filas = await residuos_sigeus_service.listar_dias(db, inicio, fin)
    return [RecogidaDiariaOut.model_validate(f) for f in filas]


@router.post(
    "/residuos/recogidas/sincronizar",
    summary="Sincronizar ahora las recogidas de un día desde siGEUS",
)
async def residuos_sincronizar(
    dia: date = Query(..., description="Día local (AAAA-MM-DD)"),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(_sincronizar_residuos),
) -> dict:
    from nijar_dti.connectors.sigeus import SigeusError

    if not sigeus_service.sigeus_configurado():
        raise HTTPException(status_code=503, detail="siGEUS no está configurado")
    if dia >= datetime.now(UTC).date() + timedelta(days=1):
        raise HTTPException(status_code=422, detail="No se puede sincronizar un día futuro")
    try:
        resultado = await residuos_sigeus_service.sincronizar_dia(db, dia)
    except SigeusError as exc:
        raise HTTPException(status_code=502, detail=f"siGEUS: {exc}") from exc
    await db.commit()
    return resultado


_MAX_INVENTARIO_SIGEUS = 20 * 1024 * 1024


@router.post(
    "/residuos/inventario",
    summary="Importar el inventario de contenedores de siGEUS (PDF, Excel o JSON)",
)
async def residuos_importar_inventario(
    archivo: UploadFile = File(
        ...,
        description=(
            "PDF «Inventario de contenedores · Agrupados por área», exportación .xlsx "
            "de la rejilla de contenedores de siGEUS o respuesta JSON de "
            "GetListFilteredAsync (con la posición de cada contenedor)"
        ),
    ),
    dry_run: bool = Query(False, description="Lee y valida sin guardar"),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(_sincronizar_residuos),
) -> dict:
    """Carga el inventario completo de contenedores (idempotente)."""
    from nijar_dti.connectors.sigeus_inventario import (
        InventarioSigeusError,
        leer_inventario,
    )

    contenido = await archivo.read(_MAX_INVENTARIO_SIGEUS + 1)
    if len(contenido) > _MAX_INVENTARIO_SIGEUS:
        raise HTTPException(413, "El fichero supera los 20 MB")
    try:
        inventario = leer_inventario(contenido)
    except InventarioSigeusError as exc:
        raise HTTPException(422, str(exc)) from exc
    if dry_run:
        return {"dry_run": True, **inventario.resumen()}
    resultado = await residuos_sigeus_service.importar_inventario(db, inventario)
    await db.commit()
    return resultado


# --------------------------------------------------------------- MOVILIDAD
@router.get(
    "/movilidad/overview",
    response_model=MovilidadOverview,
    summary="KPIs de movilidad",
)
async def movilidad_overview(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_movilidad)
) -> MovilidadOverview:
    return await svc.movilidad_overview(db)


@router.get(
    "/movilidad/puntos",
    response_model=list[PuntoMovilidadOut],
    summary="Puntos de movilidad",
)
async def movilidad_puntos(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_movilidad)
) -> list[PuntoMovilidadOut]:
    return await svc.movilidad_puntos(db)


# --------------------------------------------------------------- SEGURIDAD
@router.get(
    "/seguridad/overview",
    response_model=SeguridadOverview,
    summary="KPIs de seguridad",
)
async def seguridad_overview(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_seguridad)
) -> SeguridadOverview:
    return await svc.seguridad_overview(db)


@router.get(
    "/seguridad/camaras",
    response_model=list[CamaraCCTVOut],
    summary="Cámaras CCTV",
)
async def seguridad_camaras(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_seguridad)
) -> list[CamaraCCTVOut]:
    return await svc.seguridad_camaras(db)


# ----------------------------------------------------------------- ENERGÍA
@router.get(
    "/energia/overview",
    response_model=EnergiaOverview,
    summary="KPIs de energía municipal",
)
async def energia_overview(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_energia)
) -> EnergiaOverview:
    return await svc.energia_overview(db)


@router.get(
    "/energia/suministros",
    response_model=SuministrosPage,
    summary="Suministros (CUPS)",
)
async def energia_suministros(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(_ver_energia),
) -> SuministrosPage:
    return await svc.energia_suministros(db, page, page_size)


@router.get(
    "/energia/municipio",
    response_model=EnergiaMunicipioSerie,
    summary="Consumo eléctrico de todo el municipio por día y sector (Datadis)",
)
async def energia_municipio(
    dias: int = Query(30, ge=1, le=730, description="Últimos N días con datos"),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(_ver_energia),
) -> EnergiaMunicipioSerie:
    hasta = (
        await db.execute(select(func.max(EnergiaMunicipioDiario.fecha)))
    ).scalar_one_or_none() or date.today()
    datos = await datadis_service.serie_municipio(db, hasta - timedelta(days=dias - 1), hasta)
    return EnergiaMunicipioSerie(**datos)


@router.get(
    "/energia/suministros/{cups}/curva",
    response_model=list[LecturaHorariaOut],
    summary="Curva de consumo horaria de un suministro municipal (Datadis)",
)
async def energia_curva(
    cups: str,
    dias: int = Query(7, ge=1, le=62),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(_ver_energia),
) -> list[LecturaHorariaOut]:
    hasta = datetime.now(UTC)
    datos = await datadis_service.curva_suministro(db, cups, hasta - timedelta(days=dias), hasta)
    return [LecturaHorariaOut(**d) for d in datos]


@router.get(
    "/energia/municipal/resumen",
    response_model=ResumenEnergiaMunicipal,
    summary="Energía municipal real (Datadis): consumo, coste, evolución y recomendaciones",
)
async def energia_municipal_resumen(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_energia)
) -> ResumenEnergiaMunicipal:
    return energia_municipal_service.resumen(await energia_municipal_service.analizar(db))


@router.get(
    "/energia/municipal/suministros",
    response_model=list[SuministroAnalisis],
    summary="Suministros municipales (CUPS) con consumo real y análisis de potencia",
)
async def energia_municipal_suministros(
    tipo: Literal["alumbrado", "edificios", "eventuales", "revisar", "autoconsumo", "sin_datos"]
    | None = None,
    buscar: str | None = Query(None, max_length=80),
    orden: Literal[
        "consumo", "variacion", "ahorro", "utilizacion", "cups", "direccion"
    ] = "consumo",
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(_ver_energia),
) -> list[SuministroAnalisis]:
    a = await energia_municipal_service.analizar(db)
    return energia_municipal_service.filtrar(a.filas, tipo, buscar, orden)


@router.get(
    "/energia/municipal/suministros.csv",
    summary="Listado de suministros con consumo y análisis de potencia (CSV)",
    response_class=Response,
)
async def energia_municipal_suministros_csv(
    tipo: Literal["alumbrado", "edificios", "eventuales", "revisar", "autoconsumo", "sin_datos"]
    | None = None,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(_ver_energia),
) -> Response:
    a = await energia_municipal_service.analizar(db)
    filas = energia_municipal_service.filtrar(a.filas, tipo, None, "consumo")
    return Response(
        energia_municipal_service.csv_suministros(filas, a.periodo),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="suministros_nijar_{a.periodo}.csv"'
        },
    )


@router.get(
    "/energia/municipal/suministros/{cups}",
    response_model=DetalleSuministroEnergia,
    summary="Ficha de un suministro: contrato, evolución mensual y perfil horario",
)
async def energia_municipal_detalle(
    cups: str, db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_energia)
) -> DetalleSuministroEnergia:
    d = await energia_municipal_service.detalle(db, cups)
    if d is None:
        raise HTTPException(status_code=404, detail="Suministro no encontrado")
    return d


def _intervalo_anexos(desde: date | None, hasta: date | None) -> tuple[date, date]:
    d, h = energia_anexos_service.ultimos_12_meses(date.today())
    desde, hasta = desde or d, hasta or h
    if desde > hasta:
        raise HTTPException(status_code=422, detail="«desde» debe ser anterior a «hasta»")
    if (hasta - desde).days > 3 * 366:
        raise HTTPException(status_code=422, detail="El intervalo máximo es de 3 años")
    return desde, hasta


@router.get(
    "/energia/anexos.xlsx",
    summary="Suministros y consumos en el formato de los pliegos (Anexos I y II, Excel)",
    response_class=Response,
)
async def energia_anexos_excel(
    desde: date | None = Query(None, description="Por defecto, hace 12 meses"),
    hasta: date | None = Query(None, description="Por defecto, fin del mes pasado"),
    tipo: Literal["alumbrado", "edificios"] | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(_ver_energia),
) -> Response:
    desde, hasta = _intervalo_anexos(desde, hasta)
    filas_i, filas_ii, por_cups = await energia_anexos_service.anexos(db, desde, hasta, tipo)
    contenido = energia_anexos_service.excel_anexos(filas_i, filas_ii, por_cups, desde, hasta)
    nombre = f"suministros_electricos_nijar_{desde:%Y%m}_{hasta:%Y%m}.xlsx"
    return Response(
        contenido,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )


@router.get(
    "/energia/anexos/{anexo}.csv",
    summary="Anexo I (CUPS) o Anexo II (consumos por tarifa y periodo) en CSV",
    response_class=Response,
)
async def energia_anexo_csv(
    anexo: Literal["i", "ii"],
    desde: date | None = Query(None),
    hasta: date | None = Query(None),
    tipo: Literal["alumbrado", "edificios"] | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(_ver_energia),
) -> Response:
    desde, hasta = _intervalo_anexos(desde, hasta)
    filas_i, filas_ii, _ = await energia_anexos_service.anexos(db, desde, hasta, tipo)
    nombre = f"anexo_{anexo}_suministros_nijar_{desde:%Y%m}_{hasta:%Y%m}.csv"
    return Response(
        energia_anexos_service.csv_anexo(anexo, filas_i, filas_ii),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )


@router.get(
    "/energia/datadis/estado",
    response_model=EstadoDatadis,
    summary="Estado de la integración con Datadis",
)
async def energia_datadis_estado(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_energia)
) -> EstadoDatadis:
    s = get_settings()
    ultima, dias = (
        await db.execute(
            select(
                func.max(EnergiaMunicipioDiario.fecha),
                func.count(func.distinct(EnergiaMunicipioDiario.fecha)),
            )
        )
    ).one()
    ultima_lectura = (
        await db.execute(select(func.max(ConsumoHorarioEnergia.momento)))
    ).scalar_one_or_none()
    reales = (
        await db.execute(
            select(func.count()).where(
                SuministroEnergia.metadatos["fuente"].as_string() == datadis_service.FUENTE
            )
        )
    ).scalar_one()
    return EstadoDatadis(
        publico_activo=s.datadis_publico_activo,
        privado_configurado=datadis_service.datadis_configurado(s),
        ultima_fecha_publica=ultima,
        dias_publicos_cargados=int(dias or 0),
        suministros_reales=int(reales or 0),
        ultima_lectura_privada=ultima_lectura,
    )


_MAX_FICHERO_DATADIS = 20 * 1024 * 1024


@router.post(
    "/energia/datadis/importar",
    response_model=ImportacionDatadisOut,
    summary="Importar el fichero descargado de datadis.es (Consumos y contratos)",
)
async def energia_datadis_importar(
    archivo: UploadFile = File(..., description="CSV o Excel descargado de datadis.es/queries"),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(_importar_energia),
) -> ImportacionDatadisOut:
    """Carga manual mientras no hay usuario de Datadis para su API.

    Idempotente: volver a subir el mismo mes actualiza los valores.
    """
    contenido = await archivo.read(_MAX_FICHERO_DATADIS + 1)
    if len(contenido) > _MAX_FICHERO_DATADIS:
        raise HTTPException(413, "El fichero supera los 20 MB")
    try:
        registros = leer_fichero(contenido, archivo.filename or "")
    except FicheroDatadisError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — fichero corrupto o de otro tipo
        raise HTTPException(422, f"No se puede leer el fichero: {exc}") from exc
    cuenta = await datadis_service.guardar_registros(db, registros)
    fechas = [r.fecha for r in registros if r is not None]
    return ImportacionDatadisOut(
        fichero=archivo.filename or "fichero",
        desde=min(fechas) if fechas else None,
        hasta=max(fechas) if fechas else None,
        **cuenta,
    )


# --------------------------- Exportaciones CSV (bloque 11 del pliego) ---------------------------
@router.get("/alumbrado/luminarias.csv", summary="Exportar inventario de luminarias (CSV)")
async def export_luminarias(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_alumbrado)
):
    page = await svc.alumbrado_luminarias(db, page=1, page_size=100000)
    return csv_response(page.items, "alumbrado_luminarias_nijar")


@router.get("/alumbrado/cuadros.csv", summary="Exportar cuadros de mando (CSV)")
async def export_cuadros(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_alumbrado)
):
    return csv_response(await svc.alumbrado_cuadros(db), "alumbrado_cuadros_nijar")


@router.get(
    "/alumbrado/energia/cuadros.csv",
    summary="Exportar el consumo del último mes por cuadro (CSV)",
)
async def export_energia_cuadros(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_alumbrado)
):
    r = await alumbrado_energia_service.resumen(db)
    periodo = r.ultimo_mes.periodo if r.ultimo_mes else "sin_datos"
    return csv_response(r.cuadros, f"alumbrado_consumo_cuadros_{periodo}", excel=True)


@router.get("/agua/sectores.csv", summary="Exportar sectores de agua (CSV)")
async def export_sectores(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_agua)
):
    return csv_response(await svc.agua_sectores(db), "agua_sectores_nijar")


@router.get("/residuos/contenedores.csv", summary="Exportar contenedores (CSV)")
async def export_contenedores(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_residuos)
):
    page = await svc.residuos_contenedores(db, page=1, page_size=100000)
    return csv_response(page.items, "residuos_contenedores_nijar")


@router.get("/movilidad/puntos.csv", summary="Exportar puntos de movilidad (CSV)")
async def export_movilidad(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_movilidad)
):
    return csv_response(await svc.movilidad_puntos(db), "movilidad_puntos_nijar")


@router.get("/seguridad/camaras.csv", summary="Exportar cámaras CCTV (CSV)")
async def export_camaras(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_seguridad)
):
    return csv_response(await svc.seguridad_camaras(db), "seguridad_camaras_nijar")


@router.get("/energia/suministros.csv", summary="Exportar suministros CUPS (CSV)")
async def export_suministros(
    db: AsyncSession = Depends(get_db), user: CurrentUser = Depends(_ver_energia)
):
    page = await svc.energia_suministros(db, page=1, page_size=100000)
    return csv_response(page.items, "energia_suministros_nijar")


# ---------------------------------------------------------------- REGISTROS
VerticalRegistros = Literal["alumbrado", "agua", "residuos", "movilidad", "seguridad", "energia"]


def _puede_ver(user: CurrentUser, vertical: str) -> None:
    if f"ver_{vertical}" not in user.permisos:
        raise HTTPException(status_code=403, detail=f"Sin permiso para ver la vertical {vertical}")


def _filtros_registros(
    vertical: str,
    tipo: str | None,
    severidad: str | None,
    activo: str | None,
    buscar: str | None,
    desde: datetime | None,
    hasta: datetime | None,
    incluir_demo: bool,
) -> registros_service.FiltrosRegistros:
    return registros_service.FiltrosRegistros(
        vertical=vertical,
        tipo=tipo,
        severidad=severidad,
        activo=activo,
        buscar=buscar,
        desde=desde,
        hasta=hasta,
        incluir_demo=incluir_demo,
    )


@router.get(
    "/{vertical}/registros",
    response_model=RegistrosPage,
    summary="Registros (eventos) de una vertical, con filtros y paginación",
)
async def registros_vertical(
    vertical: VerticalRegistros,
    tipo: Literal["alarma", "estado", "lectura", "carga", "incidencia", "sistema"] | None = None,
    severidad: Literal["info", "aviso", "critico"] | None = None,
    activo: str | None = Query(None, max_length=80, description="Código o nombre del activo"),
    buscar: str | None = Query(None, max_length=120, description="Texto en el mensaje"),
    desde: datetime | None = None,
    hasta: datetime | None = None,
    incluir_demo: bool = True,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> RegistrosPage:
    _puede_ver(user, vertical)
    f = _filtros_registros(vertical, tipo, severidad, activo, buscar, desde, hasta, incluir_demo)
    filas, total = await registros_service.listar(db, f, page, page_size)
    return RegistrosPage(
        items=[RegistroVerticalOut.model_validate(r) for r in filas],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{vertical}/registros/resumen",
    response_model=ResumenRegistros,
    summary="Recuento de registros de una vertical (24 h, 7 días, por tipo)",
)
async def registros_resumen(
    vertical: VerticalRegistros,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> ResumenRegistros:
    _puede_ver(user, vertical)
    return ResumenRegistros(**await registros_service.resumen(db, vertical))


@router.get(
    "/{vertical}/registros.csv",
    summary="Exportar los registros filtrados de una vertical (CSV, máx. 20.000)",
    response_class=Response,
)
async def registros_csv(
    vertical: VerticalRegistros,
    tipo: Literal["alarma", "estado", "lectura", "carga", "incidencia", "sistema"] | None = None,
    severidad: Literal["info", "aviso", "critico"] | None = None,
    activo: str | None = Query(None, max_length=80),
    buscar: str | None = Query(None, max_length=120),
    desde: datetime | None = None,
    hasta: datetime | None = None,
    incluir_demo: bool = True,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> Response:
    _puede_ver(user, vertical)
    f = _filtros_registros(vertical, tipo, severidad, activo, buscar, desde, hasta, incluir_demo)
    filas, _ = await registros_service.listar(db, f, 1, 20_000)
    return Response(
        registros_service.csv_registros(filas),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="registros_{vertical}.csv"'},
    )
