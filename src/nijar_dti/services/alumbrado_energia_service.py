"""Consumo real del alumbrado público desde la telegestión WeLight (SOL-X).

Lee ``alumbrado_energia_diaria`` (kWh por cuadro y día, origen ``welight``: el
consumo diario del bucle de sincronización y el histórico rellenado desde el
contador ``Ene`` de ``/metrics/``) y lo resume para el panel:

* ``consumo_mes``: kWh de un mes y si está **completo** (todos sus días con
  dato salvo un margen de 2), el criterio del histórico mensual
  (``metricas_historicas``: el capturador ``alumbrado`` usa WeLight antes que
  Datadis).
* ``interanual``: variación frente al mismo mes del año anterior **solo con los
  cuadros que tienen el mes completo en los dos años**. El número de cuadros con
  telegestión crece con el tiempo (≈145 en 2025, ≈170 en 2026) y comparar los
  totales confundiría cuadros nuevos con más consumo.
* ``cuadros_mes``: consumo por cuadro del mes, con su variación interanual, el
  núcleo y las horas medias de encendido.
* ``diario``: total de cada día de los últimos 30.

Nunca inventa datos: sin filas de WeLight todo devuelve ``None`` o listas
vacías y el panel sigue con el inventario o el histórico de ejemplo.
"""

from __future__ import annotations

import calendar
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from nijar_dti.models.alumbrado import CuadroMando, EnergiaCuadroDiaria, ZonaAlumbrado

if TYPE_CHECKING:
    from nijar_dti.schemas.direccion import RecomendacionIA
    from nijar_dti.schemas.verticales import AlumbradoEnergia

MADRID = ZoneInfo("Europe/Madrid")
MARGEN_DIAS = 2  # días sin dato tolerados en un mes (mismo criterio que el histórico)
UMBRAL_SUBIDA_PCT = 25.0  # subida interanual de un cuadro que merece revisión
MIN_KWH_SUBIDA = 300.0  # …y con al menos estos kWh de más en el mes (descarta cuadros pequeños)
_CACHE_SEGUNDOS = 600
_cache: tuple[float, DatosEnergia] | None = None


@dataclass(frozen=True)
class FilaCuadroMes:
    """kWh de un cuadro en un mes, con los días que tienen dato."""

    cuadro: str
    periodo: str
    kwh: float
    dias: int
    horas_encendido: float | None = None


@dataclass(frozen=True)
class ConsumoMes:
    periodo: str
    kwh: float
    dias: int  # días del mes con algún dato
    cuadros: int

    @property
    def dias_mes(self) -> int:
        return dias_del_mes(self.periodo)

    @property
    def completo(self) -> bool:
        return self.dias >= self.dias_mes - MARGEN_DIAS


@dataclass(frozen=True)
class Interanual:
    periodo: str
    anterior: str
    kwh: float
    kwh_anterior: float
    cuadros: int  # cuadros comparados (con el mes completo en los dos años)

    @property
    def var_pct(self) -> float | None:
        if not self.kwh_anterior:
            return None
        return round((self.kwh - self.kwh_anterior) / self.kwh_anterior * 100, 1)


@dataclass(frozen=True)
class ConsumoCuadro:
    codigo: str
    nombre: str
    zona: str
    kwh: float
    dias: int
    kwh_anterior: float | None = None  # mismo mes del año anterior (si estaba completo)
    horas_encendido: float | None = None

    @property
    def var_pct(self) -> float | None:
        if not self.kwh_anterior:
            return None
        return round((self.kwh - self.kwh_anterior) / self.kwh_anterior * 100, 1)


@dataclass
class DatosEnergia:
    filas: list[FilaCuadroMes] = field(default_factory=list)
    dias_por_mes: dict[str, int] = field(default_factory=dict)
    diario: list[tuple[date, float, int]] = field(default_factory=list)  # fecha, kWh, cuadros
    nombres: dict[str, tuple[str, str]] = field(default_factory=dict)  # código → nombre, zona

    @property
    def hay_datos(self) -> bool:
        return bool(self.filas)


# ------------------------------------------------------------ utilidades -----
def dias_del_mes(periodo: str) -> int:
    return calendar.monthrange(int(periodo[:4]), int(periodo[5:7]))[1]


def mismo_mes_anio_anterior(periodo: str) -> str:
    return f"{int(periodo[:4]) - 1:04d}-{periodo[5:7]}"


def periodo_actual(hoy: date | None = None) -> str:
    hoy = hoy or datetime.now(MADRID).date()
    return f"{hoy.year:04d}-{hoy.month:02d}"


def cuadro_completo(f: FilaCuadroMes) -> bool:
    return f.dias >= dias_del_mes(f.periodo) - MARGEN_DIAS


# ------------------------------------------------------------ cálculo --------
def meses(datos: DatosEnergia) -> list[ConsumoMes]:
    """Consumo total de cada mes con dato, en orden cronológico."""
    kwh: dict[str, float] = defaultdict(float)
    cuadros: dict[str, int] = defaultdict(int)
    for f in datos.filas:
        kwh[f.periodo] += f.kwh
        cuadros[f.periodo] += 1
    return [
        ConsumoMes(p, round(kwh[p], 2), datos.dias_por_mes.get(p, 0), cuadros[p])
        for p in sorted(kwh)
    ]


def ultimo_mes_completo(datos: DatosEnergia, hoy: date | None = None) -> ConsumoMes | None:
    """Último mes cerrado (anterior al actual) con todos sus días."""
    actual = periodo_actual(hoy)
    return next(
        (m for m in reversed(meses(datos)) if m.periodo < actual and m.completo),
        None,
    )


def interanual(datos: DatosEnergia, periodo: str) -> Interanual | None:
    """Variación frente al mismo mes del año anterior con los cuadros comunes."""
    anterior = mismo_mes_anio_anterior(periodo)
    act = {f.cuadro: f.kwh for f in datos.filas if f.periodo == periodo and cuadro_completo(f)}
    ant = {f.cuadro: f.kwh for f in datos.filas if f.periodo == anterior and cuadro_completo(f)}
    comunes = sorted(set(act) & set(ant))
    if not comunes:
        return None
    return Interanual(
        periodo=periodo,
        anterior=anterior,
        kwh=round(sum(act[c] for c in comunes), 2),
        kwh_anterior=round(sum(ant[c] for c in comunes), 2),
        cuadros=len(comunes),
    )


def cuadros_mes(datos: DatosEnergia, periodo: str) -> list[ConsumoCuadro]:
    """Consumo de cada cuadro en el mes (de más a menos), con su interanual."""
    anterior = mismo_mes_anio_anterior(periodo)
    previos = {f.cuadro: f.kwh for f in datos.filas if f.periodo == anterior and cuadro_completo(f)}
    salida: list[ConsumoCuadro] = []
    for f in datos.filas:
        if f.periodo != periodo:
            continue
        nombre, zona = datos.nombres.get(f.cuadro, (f.cuadro, ""))
        salida.append(
            ConsumoCuadro(
                codigo=f.cuadro,
                nombre=nombre,
                zona=zona,
                kwh=round(f.kwh, 1),
                dias=f.dias,
                kwh_anterior=round(previos[f.cuadro], 1)
                if f.cuadro in previos and cuadro_completo(f)
                else None,
                horas_encendido=f.horas_encendido,
            )
        )
    return sorted(salida, key=lambda c: -c.kwh)


def por_zona(cuadros: list[ConsumoCuadro]) -> list[tuple[str, float, int]]:
    """kWh y nº de cuadros por núcleo (de más a menos)."""
    kwh: dict[str, float] = defaultdict(float)
    n: dict[str, int] = defaultdict(int)
    for c in cuadros:
        kwh[c.zona or "Sin núcleo"] += c.kwh
        n[c.zona or "Sin núcleo"] += 1
    return sorted(((z, round(v, 1), n[z]) for z, v in kwh.items()), key=lambda t: -t[1])


def subidas(cuadros: list[ConsumoCuadro]) -> list[ConsumoCuadro]:
    """Cuadros que consumen bastante más que el mismo mes del año anterior."""
    return sorted(
        (
            c
            for c in cuadros
            if c.var_pct is not None
            and c.kwh_anterior is not None
            and c.var_pct >= UMBRAL_SUBIDA_PCT
            and c.kwh - c.kwh_anterior >= MIN_KWH_SUBIDA
        ),
        key=lambda c: -(c.kwh - (c.kwh_anterior or 0)),
    )


# ------------------------------------------------------------ lectura --------
async def consumo_mes(db: AsyncSession, periodo: str) -> ConsumoMes | None:
    """kWh de WeLight de un mes (para el histórico mensual); None sin filas."""
    y, m = int(periodo[:4]), int(periodo[5:7])
    primero = date(y, m, 1)
    ultimo = primero + timedelta(days=dias_del_mes(periodo) - 1)
    total, dias, cuadros = (
        await db.execute(
            select(
                func.sum(EnergiaCuadroDiaria.kwh),
                func.count(func.distinct(EnergiaCuadroDiaria.fecha)),
                func.count(func.distinct(EnergiaCuadroDiaria.cuadro_codigo)),
            ).where(
                EnergiaCuadroDiaria.fecha >= primero,
                EnergiaCuadroDiaria.fecha <= ultimo,
                EnergiaCuadroDiaria.kwh.is_not(None),
            )
        )
    ).one()
    if not dias:
        return None
    return ConsumoMes(periodo, round(float(total or 0), 2), int(dias), int(cuadros or 0))


async def _leer(db: AsyncSession) -> DatosEnergia:
    periodo = func.to_char(EnergiaCuadroDiaria.fecha, "YYYY-MM")
    con_dato = EnergiaCuadroDiaria.kwh.is_not(None)
    filas = (
        await db.execute(
            select(
                EnergiaCuadroDiaria.cuadro_codigo,
                periodo,
                func.sum(EnergiaCuadroDiaria.kwh),
                func.count(EnergiaCuadroDiaria.kwh),
                func.avg(EnergiaCuadroDiaria.horas_encendido),
            )
            .where(con_dato)
            .group_by(EnergiaCuadroDiaria.cuadro_codigo, periodo)
        )
    ).all()
    if not filas:
        return DatosEnergia()
    dias = (
        await db.execute(
            select(periodo, func.count(func.distinct(EnergiaCuadroDiaria.fecha)))
            .where(con_dato)
            .group_by(periodo)
        )
    ).all()
    ultimo: date = (
        await db.execute(select(func.max(EnergiaCuadroDiaria.fecha)).where(con_dato))
    ).scalar_one()
    diario = (
        await db.execute(
            select(
                EnergiaCuadroDiaria.fecha,
                func.sum(EnergiaCuadroDiaria.kwh),
                func.count(EnergiaCuadroDiaria.id),
            )
            .where(con_dato, EnergiaCuadroDiaria.fecha > ultimo - timedelta(days=30))
            .group_by(EnergiaCuadroDiaria.fecha)
            .order_by(EnergiaCuadroDiaria.fecha)
        )
    ).all()
    zonas = {z.id: z.nombre for z in (await db.execute(select(ZonaAlumbrado))).scalars()}
    nombres = {
        q.codigo: (q.nombre, zonas.get(q.zona_id, q.zona_id))
        for q in (await db.execute(select(CuadroMando))).scalars()
    }
    return DatosEnergia(
        filas=[
            FilaCuadroMes(
                cuadro=str(c),
                periodo=str(p),
                kwh=float(k or 0),
                dias=int(n or 0),
                horas_encendido=round(float(h), 1) if h is not None else None,
            )
            for c, p, k, n, h in filas
        ],
        dias_por_mes={str(p): int(n) for p, n in dias},
        diario=[(f, round(float(k or 0), 1), int(n)) for f, k, n in diario],
        nombres=nombres,
    )


async def datos(db: AsyncSession, *, refrescar: bool = False) -> DatosEnergia:
    """Datos de energía del alumbrado (caché de 10 minutos: cambian una vez al día)."""
    global _cache
    if not refrescar and _cache and time.monotonic() - _cache[0] < _CACHE_SEGUNDOS:
        return _cache[1]
    d = await _leer(db)
    _cache = (time.monotonic(), d)
    return d


def invalidar_cache() -> None:
    global _cache
    _cache = None


# ------------------------------------------------------------ API y panel ----
def componer_resumen(
    d: DatosEnergia, precio_kwh_eur: float, hoy: date | None = None
) -> AlumbradoEnergia:
    """Respuesta de ``GET /verticales/alumbrado/energia`` (función pura)."""
    from nijar_dti.schemas.verticales import (
        AlumbradoEnergia,
        CuadroConsumoAlumbrado,
        DiaConsumoAlumbrado,
        InteranualAlumbrado,
        MesConsumoAlumbrado,
        ZonaConsumoAlumbrado,
    )

    if not d.hay_datos:
        return AlumbradoEnergia(hay_datos=False, precio_kwh_eur=precio_kwh_eur)

    def mes_out(m: ConsumoMes) -> MesConsumoAlumbrado:
        return MesConsumoAlumbrado(
            periodo=m.periodo, kwh=m.kwh, cuadros=m.cuadros, completo=m.completo
        )

    todos = meses(d)
    actual = periodo_actual(hoy)
    ultimo = ultimo_mes_completo(d, hoy)
    en_curso = next((m for m in todos if m.periodo == actual), None)
    ia = interanual(d, ultimo.periodo) if ultimo else None
    cuadros = cuadros_mes(d, ultimo.periodo) if ultimo else []
    anio = int(actual[:4])
    acumulado = sum(m.kwh for m in todos if m.periodo.startswith(f"{anio:04d}-"))
    proyeccion = (
        round(en_curso.kwh / en_curso.dias * en_curso.dias_mes, 0)
        if en_curso and en_curso.dias >= 7
        else None
    )
    ultimo_dia = d.diario[-1][0] if d.diario else None
    return AlumbradoEnergia(
        hay_datos=True,
        precio_kwh_eur=precio_kwh_eur,
        ultimo_dia=ultimo_dia,
        ultimo_mes=mes_out(ultimo) if ultimo else None,
        coste_ultimo_mes_eur=round(ultimo.kwh * precio_kwh_eur, 0) if ultimo else None,
        interanual=InteranualAlumbrado(
            periodo=ia.periodo,
            anterior=ia.anterior,
            kwh=ia.kwh,
            kwh_anterior=ia.kwh_anterior,
            cuadros=ia.cuadros,
            var_pct=ia.var_pct,
        )
        if ia
        else None,
        mes_en_curso=mes_out(en_curso) if en_curso else None,
        dias_mes_en_curso=en_curso.dias if en_curso else 0,
        proyeccion_mes_kwh=proyeccion,
        anio=anio,
        acumulado_anio_kwh=round(acumulado, 0) if acumulado else None,
        meses=[mes_out(m) for m in todos],
        diario=[DiaConsumoAlumbrado(fecha=f, kwh=k, cuadros=n) for f, k, n in d.diario],
        por_zona=[
            ZonaConsumoAlumbrado(zona=z, kwh=k, cuadros=n, coste_eur=round(k * precio_kwh_eur, 0))
            for z, k, n in por_zona(cuadros)
        ],
        cuadros=[
            CuadroConsumoAlumbrado(
                codigo=c.codigo,
                nombre=c.nombre,
                zona=c.zona,
                kwh=c.kwh,
                dias=c.dias,
                coste_eur=round(c.kwh * precio_kwh_eur, 0),
                kwh_anterior=c.kwh_anterior,
                var_pct=c.var_pct,
                horas_encendido=c.horas_encendido,
            )
            for c in cuadros
        ],
        subidas=[c.codigo for c in subidas(cuadros)],
    )


async def resumen(db: AsyncSession) -> AlumbradoEnergia:
    from nijar_dti.config import get_settings
    from nijar_dti.services import alumbrado_welight_service

    ajustes = get_settings()
    salida = componer_resumen(await datos(db), ajustes.precio_kwh_eur)
    salida.factor_co2_kg_kwh = ajustes.factor_co2_kwh_kg
    salida.factor_vsap = ajustes.baseline_consumo_vsap_factor
    if salida.hay_datos:
        curva = await alumbrado_welight_service.consumo_ultimo_dia(db)
        if curva is not None:
            salida.horas_ultimo_dia = curva.horas
            salida.fecha_curva = curva.fecha
    return salida


def recomendaciones(d: DatosEnergia, hoy: date | None = None) -> list[RecomendacionIA]:
    """Recomendaciones de Dirección con el consumo real de los cuadros."""
    from nijar_dti.schemas.direccion import RecomendacionIA

    ultimo = ultimo_mes_completo(d, hoy)
    if ultimo is None:
        return []
    precio = _precio()
    cuadros = cuadros_mes(d, ultimo.periodo)
    salida: list[RecomendacionIA] = []
    sube = subidas(cuadros)
    if sube:
        extra = sum(c.kwh - (c.kwh_anterior or 0) for c in sube)
        lista = ", ".join(
            f"{c.codigo} ({'+' if (c.var_pct or 0) > 0 else ''}{c.var_pct:.0f} %)" for c in sube[:4]
        )
        salida.append(
            RecomendacionIA(
                titulo="Revisar los cuadros de alumbrado que más consumen que hace un año",
                area="Alumbrado público",
                prioridad="alta" if len(sube) >= 5 else "media",
                justificacion=(
                    f"{len(sube)} cuadro(s) consumen al menos un {UMBRAL_SUBIDA_PCT:.0f} % más "
                    f"que en el mismo mes del año anterior: {lista}. Telegestión WeLight, "
                    f"{_mes_texto(ultimo.periodo)}."
                ),
                impacto=(
                    f"{_miles(extra)} kWh de más al mes (≈ {_miles(extra * precio)} €); puede "
                    "ser encendido diurno, regulación que no actúa o nuevos puntos de luz."
                ),
                accion=(
                    "Comprobar horario y regulación de esos cuadros (Alumbrado → Energía, "
                    "tabla por cuadro) y si se han añadido luminarias."
                ),
            )
        )
    ia = interanual(d, ultimo.periodo)
    if ia and ia.var_pct is not None and ia.var_pct >= 10:
        salida.append(
            RecomendacionIA(
                titulo="El consumo del alumbrado sube frente al año anterior",
                area="Alumbrado público",
                prioridad="media",
                justificacion=(
                    f"Con los mismos {ia.cuadros} cuadros, {_mes_texto(ia.periodo)} consume "
                    f"{_miles(ia.kwh)} kWh frente a {_miles(ia.kwh_anterior)} kWh "
                    f"(+{ia.var_pct:.1f} %)."
                ),
                impacto=f"≈ {_miles((ia.kwh - ia.kwh_anterior) * precio)} € más al mes.",
                accion="Revisar horarios de encendido y niveles de regulación de la red.",
            )
        )
    return salida


async def recomendaciones_direccion(db: AsyncSession) -> list[RecomendacionIA]:
    return recomendaciones(await datos(db))


_MESES = [
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
]


def _mes_texto(periodo: str) -> str:
    return f"{_MESES[int(periodo[5:7]) - 1]} de {periodo[:4]}"


def _miles(v: float) -> str:
    return f"{v:,.0f}".replace(",", ".")


def _precio() -> float:
    from nijar_dti.config import get_settings

    return get_settings().precio_kwh_eur
