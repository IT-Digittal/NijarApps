"""Verticales Smart City transversales (agua, residuos, movilidad,
seguridad y energía).

Cada vertical reutiliza el mismo modelo troncal de la plataforma DTI
(municipio → zona → instalación → activo → incidencia → informe). Aquí se
definen los activos mínimos de cada vertical que alimentan sus KPIs.
"""

from datetime import date, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    Date,
    DateTime,
    Float,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from nijar_dti.core.database import Base
from nijar_dti.models._mixins import TimestampMixin


class EstadoVertical(StrEnum):
    OPERATIVO = "operativo"
    ALERTA = "alerta"
    AVERIA = "averia"
    SIN_COMUNICACION = "sin_comunicacion"


# --------------------------------------------------------------------- AGUA
class SectorAgua(Base, TimestampMixin):
    """Sector hidráulico (DMA) con telelectura y balance de caudal."""

    __tablename__ = "agua_sectores"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default_factory=uuid4, init=False
    )
    codigo: Mapped[str] = mapped_column(String(20), unique=True, index=True)  # SEC-01
    nombre: Mapped[str] = mapped_column(String(120))
    contadores: Mapped[int] = mapped_column(default=0)
    contadores_telelectura: Mapped[int] = mapped_column(default=0)
    caudal_entrada_ls: Mapped[float] = mapped_column(Numeric(8, 2), default=0)
    caudal_nocturno_ls: Mapped[float | None] = mapped_column(Numeric(8, 2), default=None)
    presion_bar: Mapped[float | None] = mapped_column(Numeric(4, 2), default=None)
    rendimiento_pct: Mapped[float | None] = mapped_column(Numeric(5, 2), default=None)
    fugas_detectadas: Mapped[int] = mapped_column(default=0)
    estado: Mapped[EstadoVertical] = mapped_column(
        String(30), default=EstadoVertical.OPERATIVO, index=True
    )
    metadatos: Mapped[dict | None] = mapped_column(JSON, default=None)


class PuntoAgua(Base, TimestampMixin):
    """Punto del telecontrol del agua (depósito, sector, bombeo…) que envía Aqualia.

    ``codigo`` es el identificador del punto en el SCADA de Aqualia; las lecturas
    lo referencian. ``variables`` lista las señales del punto con su unidad.
    """

    __tablename__ = "agua_puntos"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default_factory=uuid4, init=False
    )
    codigo: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    nombre: Mapped[str] = mapped_column(String(200), default="")
    tipo: Mapped[str] = mapped_column(String(40), default="otro", index=True)
    latitud: Mapped[float | None] = mapped_column(Float, default=None)
    longitud: Mapped[float | None] = mapped_column(Float, default=None)
    variables: Mapped[list | None] = mapped_column(JSON, default=None)
    origen: Mapped[str] = mapped_column(String(30), default="aqualia")
    metadatos: Mapped[dict | None] = mapped_column(JSON, default=None)


class LecturaAgua(Base):
    """Lectura de una señal del telecontrol (nivel, caudal, presión…).

    Una lectura es única por punto, variable y momento: si llega otra vez no se
    duplica (se actualiza si cambió el valor). Alto volumen: clave ``BigInteger``.
    """

    __tablename__ = "agua_lecturas"
    __table_args__ = (
        UniqueConstraint("punto_codigo", "variable", "momento", name="uq_agua_lecturas_clave"),
        Index("ix_agua_lecturas_momento", "momento"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, init=False)
    punto_codigo: Mapped[str] = mapped_column(String(80), index=True)
    variable: Mapped[str] = mapped_column(String(40))
    valor: Mapped[float] = mapped_column(Float)
    momento: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    unidad: Mapped[str] = mapped_column(String(20), default="")
    calidad: Mapped[str | None] = mapped_column(String(20), default=None)
    recibido_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), init=False
    )


# ----------------------------------------------------------------- RESIDUOS
class FraccionResiduo(StrEnum):
    ORGANICA = "organica"
    ENVASES = "envases"
    PAPEL = "papel"
    VIDRIO = "vidrio"
    RESTO = "resto"


class Contenedor(Base, TimestampMixin):
    """Contenedor de residuos (con o sin sensor de llenado)."""

    __tablename__ = "residuos_contenedores"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default_factory=uuid4, init=False
    )
    codigo: Mapped[str] = mapped_column(String(20), unique=True, index=True)  # RSU-0001
    zona_id: Mapped[str] = mapped_column(String(40), index=True)
    fraccion: Mapped[FraccionResiduo] = mapped_column(String(20), index=True)
    tiene_sensor: Mapped[bool] = mapped_column(default=False, index=True)
    llenado_pct: Mapped[int | None] = mapped_column(default=None)
    ruta: Mapped[str | None] = mapped_column(String(40), default=None)
    estado: Mapped[EstadoVertical] = mapped_column(String(30), default=EstadoVertical.OPERATIVO)
    latitud: Mapped[float | None] = mapped_column(Numeric(9, 6), default=None)
    longitud: Mapped[float | None] = mapped_column(Numeric(9, 6), default=None)
    # Contenedores reales de siGEUS: {"fuente": "sigeus", tipo, capacidad_l,
    # direccion, zona_nombre, ultima_recogida, ...}. None en los de demostración.
    metadatos: Mapped[dict | None] = mapped_column(JSON, default=None)

    __table_args__ = (Index("ix_contenedores_zona_fraccion", "zona_id", "fraccion"),)


class RecogidaDiariaResiduos(Base, TimestampMixin):
    """Resumen de las recogidas de un día (siGEUS · pantalla Recogidas).

    Sin datos personales: solo agregados y, por vehículo, matrícula y totales.
    """

    __tablename__ = "residuos_recogidas_diarias"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default_factory=uuid4, init=False
    )
    fecha: Mapped[date] = mapped_column(Date, unique=True, index=True)
    recogidas: Mapped[int] = mapped_column(default=0)
    contenedores: Mapped[int] = mapped_column(default=0)
    kg_total: Mapped[float] = mapped_column(Numeric(12, 1), default=0)
    recogidas_pesadas: Mapped[int] = mapped_column(default=0)
    pesadas_negativas: Mapped[int] = mapped_column(default=0)
    sin_asociar: Mapped[int] = mapped_column(default=0)
    vehiculos: Mapped[int] = mapped_column(default=0)
    # Desgloses: por_fraccion, kg_por_fraccion, por_zona, por_ruta,
    # por_asociacion y vehiculos (matrícula, tipo, recogidas, kg, inicio, fin).
    detalle: Mapped[dict | None] = mapped_column(JSON, default=None)
    origen: Mapped[str] = mapped_column(String(20), default="sigeus")
    # Báscula de planta (Plantas → Entradas): None mientras ese día no se ha leído.
    kg_planta: Mapped[float | None] = mapped_column(Numeric(12, 1), default=None)
    descargas_planta: Mapped[int | None] = mapped_column(default=None)


class EntradaPlantaResiduos(Base, TimestampMixin):
    """Descarga de un camión en planta de tratamiento o transferencia (siGEUS).

    El peso es el de la báscula de la planta: es el dato real de toneladas. Sin
    datos personales (el conductor no se guarda).
    """

    __tablename__ = "residuos_entradas_planta"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default_factory=uuid4, init=False
    )
    sigeus_id: Mapped[int] = mapped_column(unique=True, index=True)
    fecha: Mapped[date] = mapped_column(Date, index=True)  # día local de la descarga
    descarga: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    inicio: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    vehiculo_id: Mapped[int | None] = mapped_column(default=None)
    matricula: Mapped[str] = mapped_column(String(30), default="")
    tipo_vehiculo: Mapped[str] = mapped_column(String(60), default="")
    fraccion: Mapped[str | None] = mapped_column(String(20), default=None, index=True)
    residuo: Mapped[str] = mapped_column(String(80), default="")
    ler: Mapped[str] = mapped_column(String(20), default="")
    planta: Mapped[str] = mapped_column(String(120), default="")
    kg_planta: Mapped[float] = mapped_column(Numeric(12, 1), default=0)
    kg_ruta: Mapped[float] = mapped_column(Numeric(12, 1), default=0)
    levantamientos: Mapped[int] = mapped_column(default=0)
    ruta: Mapped[str] = mapped_column(String(120), default="")
    desviacion_pct: Mapped[float | None] = mapped_column(Numeric(8, 2), default=None)


# ---------------------------------------------------------------- MOVILIDAD
class TipoMovilidad(StrEnum):
    AFORO = "aforo"
    PARKING = "parking"
    RECARGA_EV = "recarga_ev"
    LANZADERA = "lanzadera"


class PuntoMovilidad(Base, TimestampMixin):
    """Punto de movilidad: aforo de acceso, aparcamiento, recarga o lanzadera."""

    __tablename__ = "movilidad_puntos"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default_factory=uuid4, init=False
    )
    codigo: Mapped[str] = mapped_column(String(20), unique=True, index=True)  # MOV-01
    nombre: Mapped[str] = mapped_column(String(160))
    tipo: Mapped[TipoMovilidad] = mapped_column(String(20), index=True)
    ubicacion: Mapped[str | None] = mapped_column(String(200), default=None)
    valor_actual: Mapped[int | None] = mapped_column(default=None)  # vehículos/plazas/kw
    capacidad: Mapped[int | None] = mapped_column(default=None)
    unidad: Mapped[str | None] = mapped_column(String(30), default=None)
    estado: Mapped[EstadoVertical] = mapped_column(String(30), default=EstadoVertical.OPERATIVO)
    latitud: Mapped[float | None] = mapped_column(Numeric(9, 6), default=None)
    longitud: Mapped[float | None] = mapped_column(Numeric(9, 6), default=None)
    metadatos: Mapped[dict | None] = mapped_column(JSON, default=None)


# ---------------------------------------------------------------- SEGURIDAD
class CamaraCCTV(Base, TimestampMixin):
    """Cámara de videovigilancia CCTV integrada con Policía Local."""

    __tablename__ = "seguridad_camaras"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default_factory=uuid4, init=False
    )
    codigo: Mapped[str] = mapped_column(String(20), unique=True, index=True)  # CCTV-01
    nombre: Mapped[str] = mapped_column(String(160))
    zona_id: Mapped[str] = mapped_column(String(40), index=True)
    tipo: Mapped[str | None] = mapped_column(String(40), default=None)  # fija/domo/lpr
    con_analitica: Mapped[bool] = mapped_column(default=False)
    retencion_dias: Mapped[int] = mapped_column(default=30)
    estado: Mapped[EstadoVertical] = mapped_column(
        String(30), default=EstadoVertical.OPERATIVO, index=True
    )
    latitud: Mapped[float | None] = mapped_column(Numeric(9, 6), default=None)
    longitud: Mapped[float | None] = mapped_column(Numeric(9, 6), default=None)


# ------------------------------------------------------------------ ENERGÍA
class SuministroEnergia(Base, TimestampMixin):
    """Punto de suministro eléctrico municipal (CUPS) telemedido."""

    __tablename__ = "energia_suministros"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default_factory=uuid4, init=False
    )
    cups: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    edificio: Mapped[str] = mapped_column(String(160), index=True)
    tipo: Mapped[str | None] = mapped_column(String(60), default=None)  # dependencia/alumbrado
    potencia_contratada_kw: Mapped[float] = mapped_column(Numeric(8, 2), default=0)
    consumo_mes_kwh: Mapped[float] = mapped_column(Numeric(10, 2), default=0)
    autoconsumo_mes_kwh: Mapped[float] = mapped_column(Numeric(10, 2), default=0)
    coste_mes_eur: Mapped[float] = mapped_column(Numeric(10, 2), default=0)
    tiene_fotovoltaica: Mapped[bool] = mapped_column(default=False)
    estado: Mapped[EstadoVertical] = mapped_column(String(30), default=EstadoVertical.OPERATIVO)
    metadatos: Mapped[dict | None] = mapped_column(JSON, default=None)
