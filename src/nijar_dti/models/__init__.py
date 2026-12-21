"""Modelos ORM (SQLAlchemy 2.0) basados en FIWARE Smart Data Models.

Entidades del modelo semántico de la plataforma DTI Níjar:
- RecursoTuristico (POIs, playas, monumentos, rutas)
- EventoTuristico
- Servicio (alojamiento, gastronomía, etc.)
- Sensor + Observacion (telemetría IoT)
- Visita (interacciones / proximidad)
- Opinion (menciones RRSS, reseñas)
- Usuario (RBAC)
"""

from nijar_dti.models.alumbrado import (
    CuadroMando,
    EnergiaCuadroDiaria,
    Luminaria,
    ZonaAlumbrado,
)
from nijar_dti.models.campana import Campana
from nijar_dti.models.cliente import Cliente
from nijar_dti.models.consumo_ia import ConsumoIA
from nijar_dti.models.contenido import Contenido
from nijar_dti.models.contexto import ContextoTuristico
from nijar_dti.models.documento_punto import DocumentoPunto
from nijar_dti.models.empresa_anunciante import EmpresaAnunciante, MetricaPublicidad
from nijar_dti.models.energia_datadis import ConsumoHorarioEnergia, EnergiaMunicipioDiario
from nijar_dti.models.evento_turistico import EventoTuristico
from nijar_dti.models.faq import FAQ, InteraccionChatbot
from nijar_dti.models.fuente_dato import FuenteDato
from nijar_dti.models.geografia import CapaGeografica, ElementoGeografico, MedicionGemelo
from nijar_dti.models.incidencia import Incidencia
from nijar_dti.models.metrica_historica import MetricaHistorica
from nijar_dti.models.normativa import Normativa, NormativaFragmento
from nijar_dti.models.observacion import Observacion
from nijar_dti.models.opinion import Opinion
from nijar_dti.models.recomendacion_direccion import RecomendacionDireccion
from nijar_dti.models.recurso_turistico import RecursoTuristico
from nijar_dti.models.registro_vertical import EstadoActivo, RegistroVertical
from nijar_dti.models.rol import Rol
from nijar_dti.models.sensor import Sensor
from nijar_dti.models.servicio import Servicio
from nijar_dti.models.traduccion import Traduccion
from nijar_dti.models.usuario import Usuario
from nijar_dti.models.verticales import (
    CamaraCCTV,
    Contenedor,
    EntradaPlantaResiduos,
    LecturaAgua,
    PuntoAgua,
    PuntoMovilidad,
    RecogidaDiariaResiduos,
    SectorAgua,
    SuministroEnergia,
)
from nijar_dti.models.visita import Visita

__all__ = [
    "FAQ",
    "CamaraCCTV",
    "Campana",
    "CapaGeografica",
    "Cliente",
    "ConsumoHorarioEnergia",
    "ConsumoIA",
    "Contenedor",
    "EntradaPlantaResiduos",
    "RecogidaDiariaResiduos",
    "Contenido",
    "ContextoTuristico",
    "CuadroMando",
    "EnergiaCuadroDiaria",
    "ElementoGeografico",
    "MedicionGemelo",
    "EventoTuristico",
    "FuenteDato",
    "Incidencia",
    "InteraccionChatbot",
    "DocumentoPunto",
    "EmpresaAnunciante",
    "EnergiaMunicipioDiario",
    "MetricaPublicidad",
    "MetricaHistorica",
    "RegistroVertical",
    "Normativa",
    "NormativaFragmento",
    "EstadoActivo",
    "Luminaria",
    "Observacion",
    "Opinion",
    "PuntoMovilidad",
    "RecomendacionDireccion",
    "RecursoTuristico",
    "Rol",
    "LecturaAgua",
    "PuntoAgua",
    "SectorAgua",
    "Sensor",
    "Servicio",
    "Traduccion",
    "SuministroEnergia",
    "Usuario",
    "Visita",
    "ZonaAlumbrado",
]
