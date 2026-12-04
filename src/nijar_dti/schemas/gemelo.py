"""Esquemas del gemelo digital: verticales externas (ThingsBoard)."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel


class EstadoGemelo(BaseModel):
    """Estado de configuración de las fuentes externas del gemelo."""

    thingsboard_configurado: bool
    bettair_configurado: bool = False
    openmeteo_disponible: bool = True  # fuente pública, siempre disponible
    sigeus_configurado: bool = False  # RSU y limpieza viaria (Distromel)


class MeteoDiaOut(BaseModel):
    """Predicción diaria (Open-Meteo)."""

    fecha: date
    codigo_wmo: int | None = None
    descripcion: str
    temp_max_c: float | None = None
    temp_min_c: float | None = None
    prob_precipitacion_pct: int | None = None


class MeteoActualOut(BaseModel):
    """Condiciones meteorológicas actuales y previsión (Open-Meteo, público)."""

    fuente: str = "open-meteo"
    obtenido_en: datetime
    latitud: float
    longitud: float
    temperatura_c: float | None = None
    sensacion_c: float | None = None
    humedad_pct: int | None = None
    precipitacion_mm: float | None = None
    viento_kmh: float | None = None
    viento_dir_grados: int | None = None
    viento_cardinal: str | None = None
    codigo_wmo: int | None = None
    descripcion: str
    es_de_dia: bool | None = None
    medido_en: datetime | None = None
    prevision: list[MeteoDiaOut] = []


class BanderaPlayaOut(BaseModel):
    nombre: str
    # verde | amarilla | roja | sin_bandera | desconocido | fuera_de_temporada
    estado: str
    latitud: float
    longitud: float
    # Fuera de temporada: la última bandera que se puso (no es la de hoy)
    estado_ultimo: str | None = None


class BanderasPlayasOut(BaseModel):
    fuente: str = "thingsboard"  # turismonijar | thingsboard
    obtenido_en: datetime
    total: int
    banderas: list[BanderaPlayaOut]
    # False fuera del periodo del servicio de banderas: ninguna es vigente
    en_servicio: bool = True
    periodo_servicio: str | None = None
    actualizado_en: datetime | None = None
    aviso: str | None = None


class EstacionAireOut(BaseModel):
    """Estación Bettair de calidad del aire y meteorología."""

    id: str
    latitud: float
    longitud: float
    estado: str  # active | inactive | desconocido
    bateria_pct: float | None
    ultima_conexion: datetime | None
    medido_en: datetime | None
    eaqi: int | None  # índice europeo de calidad del aire (1 buena … 6 extrema)
    eaqi_texto: str | None
    temperatura_c: float | None
    humedad_pct: float | None
    presion_hpa: float | None
    no2_ugm3: float | None
    o3_ugm3: float | None
    pm25_ugm3: float | None
    pm10_ugm3: float | None


class EstacionesAireOut(BaseModel):
    fuente: str = "bettair"
    obtenido_en: datetime
    total: int
    estaciones: list[EstacionAireOut]


class ResumenAireOut(BaseModel):
    """Agregado municipal de la red Bettair (apto para información pública)."""

    fuente: str = "bettair"
    obtenido_en: datetime
    medido_en: datetime | None
    estaciones_activas: int
    temperatura_media_c: float | None
    temperatura_max_c: float | None
    humedad_media_pct: float | None
    eaqi_peor: int | None
    eaqi_peor_texto: str | None


class AforoParqueOut(BaseModel):
    """Aforo en tiempo real del P.N. Cabo de Gata (conteo de accesos)."""

    fuente: str = "thingsboard"
    obtenido_en: datetime
    medido_en: datetime | None  # marca temporal de la última muestra en origen
    aforo_actual: int | None  # vehículos dentro ahora
    entradas_hoy: int | None
    salidas_hoy: int | None
    total_vehiculos: int | None
    total_motorizados: int | None
    total_no_motorizados: int | None
    total_personas: int | None


class OrtofotoHistoricaOut(BaseModel):
    """Un vuelo/ortofoto histórica disponible para Níjar (IGN o Junta de Andalucía)."""

    nombre: str  # nombre de la capa WMS (LAYERS)
    titulo: str
    anio: int
    etiqueta: str  # texto corto para el selector («1956-57», «2010»…)
    id: str = ""  # valor único en el selector («ign:PNOA2010», «junta:1956-57»)
    fuente: str = "IGN"  # «IGN» | «Junta de Andalucía · REDIAM» | «Junta de Andalucía · IECA»
    url_wms: str | None = None  # servicio de este vuelo (None = el url_wms general del IGN)
    version: str = "1.3.0"
    formato: str = "image/jpeg"


class OrtofotosHistoricasOut(BaseModel):
    """Catálogo de ortofotos históricas para el selector de periodo del gemelo."""

    url_wms: str
    cobertura_verificada: bool  # False: no se pudo comprobar qué vuelos cubren Níjar
    capas: list[OrtofotoHistoricaOut]
