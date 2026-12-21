# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Plataforma DTI (Destino Turístico Inteligente) Smart City for the Ayuntamiento de Níjar. A FastAPI backend serving a tourism platform with IoT ingestion, social listening, multilingual chatbot, CMS, and dashboards.

**Language convention**: The entire codebase — variable names, function names, model fields, comments, docstrings, error messages, and docs — is in **Spanish**. Follow this convention in all new code (e.g., `nombre_completo` not `full_name`, `recurso_turistico` not `tourism_resource`).

## Development Commands

### Running locally (Docker — recommended)

```bash
cp .env.example .env

# API only (no workers, no Rasa)
./scripts/dev_up.sh
docker compose up api

# With MQTT + Social Listening workers
./scripts/dev_up.sh --workers

# Everything including Rasa chatbot
./scripts/dev_up.sh --workers --rasa
```

On Windows, use the PowerShell/batch scripts in `windows/` instead (`setup.ps1`, `start.ps1 -Workers -Rasa`).

Services: API on :8000, PostgreSQL on :5432, Redis on :6379, MQTT on :1883, Rasa on :5005.

### Tests

```bash
pytest tests/                                    # ~279 tests across 25 files (~5s)
pytest tests/test_mqtt_parser.py                 # single test file
pytest tests/ -k test_nombre                     # single test by name (--strict-markers is on)
pytest tests/ --cov=nijar_dti --cov-report=html  # with coverage (fail_under=50)
```

Tests use `asyncio_mode = "auto"` — async test functions are handled automatically. Most tests need no DB (schemas, chatbot logic, helpers, health endpoints) and run in CI. `conftest.py` sets env defaults (`SECRET_KEY`, `DATABASE_URL`, `APP_ENV`) so the app can be imported without `.env`.

> Note: an `integration` marker is mentioned in `conftest.py` docstrings but is **not actually wired** — no test is decorated with `@pytest.mark.integration`, and with `--strict-markers` on, `pytest -m integration` selects zero tests. Don't rely on it.

### Linting & type checking

```bash
ruff check src/ tests/         # lint (includes isort, bandit, bugbear)
ruff format src/ tests/        # format
ruff check --fix src/ tests/   # lint + autofix
mypy src/                      # strict mode, excludes alembic/ and tests/
```

Ruff config: line-length 100, target Python 3.11. Pre-commit hooks run ruff + ruff-format + mypy on `src/`.

### Database migrations

```bash
alembic upgrade head           # apply all migrations (runs automatically on docker compose up)
alembic revision --autogenerate -m "description"  # create new migration
```

### Rasa chatbot retraining

```bash
python -m nijar_dti.workers.rasa_generator           # regenerate domain/nlu/rules/stories from FAQs seed
docker compose --profile rasa-train run --rm rasa-trainer  # train model
docker compose --profile rasa up -d rasa              # start server
```

Rasa artifacts in `rasa/` are auto-generated from `src/nijar_dti/data/seeds/faqs.py` — edit the seed, not the YAML files directly.

### Seed data loading

```bash
python -m nijar_dti.data.seed_loader   # idempotent — safe to re-run
```

Loads admin user, 14 tourism resources, 9 sensors, ~105 FAQs, data sources, clients, campaigns, Smart City verticals (lighting, containers, cameras, mobility, water, energy), and demo data (events, observations, visits, opinions, chatbot interactions, content, incidents). Runs after `alembic upgrade head` on first boot.

Default admin (from README, overridable via `INITIAL_ADMIN_EMAIL` / `INITIAL_ADMIN_PASSWORD`): `admin@nijar.es` / `CambiarEnPrimerArranque#2026` (2FA required). Frontends: `http://localhost:8000/dashboard` and `/totem`.

## Architecture

### Backend structure (`src/nijar_dti/`)

The app follows a layered architecture: **routers → services → models/ORM**, all async.

- **`main.py`** — FastAPI app, lifespan (metrics refresh loop), CORS, global exception handlers, static file mounts for `/dashboard` and `/totem`
- **`config.py`** — Single `Settings` class using pydantic-settings, loaded from `.env`. Cached via `get_settings()`
- **`api/v1/`** — **17 routers** mounted under `/api/v1` (see `api/v1/router.py`). Route prefixes differ from module names: `/auth`, `/tourism`, `/data/iot`, `/data/social`, `/data/contexto`, `/prediccion`, `/rutas`, `/incidencias`, `/cms`, `/chatbot`, `/dashboards`, `/cliente`, `/campanas`, `/verticales`, `/integraciones` (from `fuentes.py`), `/usuarios`, plus health (no prefix). Auth dependency chain: `get_current_user` → `require_roles(...)` in `dependencies.py`
- **`services/`** — Business logic layer (~21 modules). Each router has a corresponding service, plus cross-cutting ones (`analitica_service.py`, `informe_render.py`, `consumo_ia_service.py`). Chatbot has three engine adapters — see Key patterns
- **`models/`** — **18 model files defining ~25 SQLAlchemy 2.0 async ORM classes** (some files hold several tables, e.g. `verticales.py`, `alumbrado.py`, `faq.py`). Base is `MappedAsDataclass, DeclarativeBase`; `_mixins.py` has `TimestampMixin` and `AuditMixin` (soft-delete `deleted_at`, `created_by`/`updated_by`)
- **`schemas/`** — Pydantic v2 request/response schemas. `common.py` has the standard `APIError` envelope
- **`core/`** — Cross-cutting (8 files): `database.py` (async engine/session), `security.py` (JWT + bcrypt + RBAC), `logging.py` (structlog JSON), `metrics.py` (Prometheus counters/histograms + domain metrics), plus `anonimizacion.py`, `ans.py` (SLA/ANS), `export.py`, `geo.py`
- **`workers/`** — Standalone processes: `mqtt_worker` (MQTT subscriber), `social_worker` (social media polling), `rasa_generator` (generates Rasa training files from FAQ seed), `contexto_backfill` (context/GA4 backfill), `informe_mensual_render` (monthly report rendering)
- **`connectors/`** — `social/` (Twitter/Facebook/Instagram API clients + NLP pipeline: language detection, sentiment, topic extraction), plus `analytics/` (GA4, forecasting), `contexto/`, and read-only REST clients for external platforms: `thingsboard.py` (IoT municipal), `bettair.py` (air quality), `openmeteo.py`, `noticias.py` (Strapi), `sigeus.py` (Distromel RSU/limpieza viaria — login + session, business endpoints pending client access). Each has `<X>_configurado()` in its service, a `scripts/verificar_<x>.py` checker and an entry in `docs/integraciones/README.md`
- **`data/seeds/`** — Initial data loaded on first boot: admin user, 14 tourism resources, 9 sensors, ~105 FAQs in 4 languages (split across `faqs.py` + `faqs_ampliacion.py` + `faqs_ampliacion2.py`, combined into `FAQS_SEED`), data sources, clients, campaigns, Smart City verticals, demo data

### Key patterns

- **Chatbot engine selector**: `CHATBOT_ENGINE` env var switches between **three** engines — `lexical`, `rasa`, `openai`. The selector is `chatbot_rasa_adapter.consultar()`, used by the chatbot router. Fallback chain: `openai` (no key/error) → `rasa` → `lexical`; Rasa failures honor `RASA_FALLBACK_TO_LEXICAL=true`. The `openai` engine (`services/chatbot_openai_adapter.py`) grounds answers on FAQs + published resources + upcoming events (config: `OPENAI_API_KEY`, `OPENAI_MODEL=gpt-4o-mini`, `OPENAI_TIMEOUT_SECONDS`, `OPENAI_MAX_TOKENS`)
- **Consumo de IA (token/cost tracking)**: every OpenAI call is logged via `services/consumo_ia_service.py` (`registrar()`, `coste_estimado_usd()` using the `PRECIOS_USD_POR_MILLON` price table, `resumen()`) into the `ConsumoIA` model (table `consumos_ia`, migration `007`). Surfaced at `GET /api/v1/dashboards/ia/consumo` (roles `administrador_tic`, `analista_datos`, `auditor`) → `ConsumoIAResumen`. Note: `ConsumoIA` is imported in `models/__init__.py` but currently missing from `__all__`
- **Traducción automática de contenidos del tótem**: `services/traduccion_service.py` traduce con OpenAI (misma clave del chatbot) los avisos del CMS, las noticias/agenda cultural de Strapi y los eventos sin traducción cuando el tótem los pide con `?lang=en|de|fr` (`/cms/publico/totem`, `/noticias*`, `/tourism/events*`). Caché en la tabla `traducciones` (migración `017`), consumo registrado como servicio `traduccion`, y `precalentar_traducciones_loop` (cada `TRADUCCIONES_REFRESCO_MINUTOS`) deja traducidas de antemano las novedades. Sin clave o ante un fallo se sirve el texto original
- **Vista de Gobierno 2.0 (Dirección)**: `GET /api/v1/direccion/panel/{modulo}` (`resumen`, `turismo`, `alumbrado`, `agua`, `residuos`, `movilidad`, `seguridad`, `energia`; permiso `ver_resumen_municipal`) y `GET /direccion/panel/recomendaciones` (permiso `ver_recomendaciones_ia`) devuelven un `PanelDireccion` (hero, KPIs con serie y origen del dato `real`/`estimado`/`modelo`/`integrar`/`ejemplo`/`demo`/`mixto`, bloques de gráfico/ranking/calor/mapa…). `etiquetar()` corrige el origen según `estado_datos()`: las verticales cuya fuente (FD-008…FD-013 en `fuentes_datos`) no está `operativa` salen como `demo` con un `aviso` en pantalla (energía es real si hay suministros de Datadis); el contexto INE/Junta/AENA con `metadatos.sintetico` y el Social Listening en dry-run, como `demo`; visitas/chatbot/opiniones con filas de demo, como `mixto`; los eventos demo se excluyen de la agenda. Lo compone `services/direccion_panel_service.py` desde la BD (verticales, `metricas_historicas`, visitas, opiniones, contexto, consumo IA) con previsión mensual estacional (`prever_mensual`); nunca inventa datos: si falta una fuente, el bloque sale como `pendiente`. El frontend `frontend/dashboard/assets/panel-direccion.js` lo pinta con Chart.js (cdnjs, carga bajo demanda). Maquetas de diseño en `docs/propuestas/vista-gobierno/`
- **Histórico mensual real (`metricas_historicas`)**: arranca con 2 años de datos de EJEMPLO (`origen="ejemplo"`, seed). `services/metricas_historicas_service.py` captura cada día (`captura_mensual_loop`, `CAPTURA_METRICAS_HORA`, por defecto 8:30 Madrid) el último mes cerrado y completo de las fuentes reales del registro `CAPTURADORES` —hoy Datadis: `energia.consumo_kwh`/`coste_eur` (CUPS salvo alumbrado) y `alumbrado.consumo_kwh`— sustituyendo el punto de ejemplo (`origen="datadis"`/`"estimado"`, migración `018`). Manual/backfill: `python -m nijar_dti.workers.captura_metricas [--periodo AAAA-MM | --desde AAAA-MM | --estado | --dry-run]`. El panel etiqueta "Dato de ejemplo" lo que no es real, no calcula interanuales mezclando ejemplo y real, y solo prevé con 15 meses homogéneos
- **Series oficiales de turismo (contexto)**: `connectors/contexto/oficiales.py` descarga datos reales sin credenciales — INE EOH `EOT1460` (pernoctaciones Almería), FRONTUR `FREG351` y EGATUR `FREG537` (Andalucía) por Tempus3 con respaldo en el JSON de INEbase; Junta = IECA BADEA consulta `8035` (viajeros en hoteles de Almería); AENA = Excel mensual de aena.es (pasajeros LEI). `contexto_service.actualizar_desde_fuentes()` guarda y borra las series sintéticas de cada fuente que responde; refresco diario `actualizacion_diaria_loop` (`CONTEXTO_HORA_ACTUALIZACION`, por defecto 9:45) y a mano `python -m nijar_dti.workers.contexto_backfill --guardar`. `CONTEXTO_BACKFILL_DRY_RUN=false` por defecto. El panel etiqueta cada KPI según su propia fuente (`EstadoDatos.contexto_fuentes_demo`). Runbook `docs/integraciones/runbook-contexto-oficial.md`
- **Inventario de alumbrado WeLight**: `services/inventario_alumbrado_service.py` + `python -m nijar_dti.workers.importar_inventario_alumbrado Inventario.xlsx [--dry-run]` sustituye zonas/cuadros/luminarias de demo por el Excel de WeLight (≈10.184 puntos, 224 cuadros, telegestión UCA de SOL-X). Sin telemetría: cuadros con `comunicaciones="sin telemetría"` (`SIN_TELEMETRIA`), `AlumbradoOverview.telemetria=False`, y el panel muestra averías/disponibilidad como «integrar». Con ese inventario `estado_datos()` trata Alumbrado como real
- **Anexos de suministros eléctricos (pliegos)**: `services/energia_anexos_service.py` genera el Anexo I (CUPS: peaje, tensión, potencias P1–P6, distribuidora/CIF) y el Anexo II (nº de CUPS y kWh por periodo T1–T6 por peaje, periodos de la Circular 3/2020 con `periodo_tarifario()`) desde Datadis privado (`metadatos.contrato` de `detalle_contrato()` + curva horaria). Endpoints `/verticales/energia/anexos.xlsx` y `/energia/anexos/{i|ii}.csv`; botón en Energía → Consumo del municipio
- **Energía municipal real (vertical)**: `services/energia_municipal_service.py` (`analizar()` con caché de 10 min, `resumen()`, `filtrar()`, `detalle()`, `recomendaciones()`) analiza los CUPS de Datadis privado: consumo mensual, pico horario frente a potencia contratada (propuesta y ahorro con `PRECIO_POTENCIA_KW_ANIO_EUR`), autoconsumo y lecturas atrasadas. Endpoints `/verticales/energia/municipal/{resumen,suministros,suministros.csv,suministros/{cups}}`; frontend `assets/energia-municipal.js` sustituye las pantallas demo del vertical (Resumen, Suministros, Autoconsumo, Costes, Informes). Sus recomendaciones entran en las de Dirección (área «Energía»)
- **Registros de las verticales (log de eventos)**: tabla `registros_verticales` + `estados_activos` (migración `019`), `services/registros_service.py`. Escriben registros: el detector de cambios `deteccion_loop` (cada `REGISTROS_DETECCION_MINUTOS`, compara cámaras, contenedores, aforos/parkings, sectores de agua y cuadros con telegestión con su último estado y registra solo las transiciones), las lecturas IoT de videocámaras/aforos/alumbrado (`iot_service`), cada suministro de las cargas de Datadis y la importación de WeLight; las verticales sin integrar arrancan con una semana de registros `demo=True` (`seed_registros_demo`). Purga a `REGISTROS_RETENCION_DIAS`. API `GET /verticales/{vertical}/registros` (filtros tipo/severidad/activo/texto/fechas, paginado), `/registros/resumen` y `/registros.csv` (permiso `ver_<vertical>`). Frontend `assets/registros-verticales.js`: sección «Registros» en las 6 verticales con filtros, CSV y modo «en directo» (20 s)
- **Figuras en el mapa 2D del gemelo**: además de la regla (línea/polígono), círculo (centro + radio) y rectángulo (`panel-gemelo.js`); se guardan como mediciones (`tipo` `circulo` = `[centro, borde]`, `rectangulo` = 4 esquinas) con perímetro y área calculados en el backend
- **Normativa municipal (ordenanzas de la sede electrónica)**: modelos `Normativa` + `NormativaFragmento` (migración `020`, búsqueda de texto completo en español con índices GIN), `services/normativa_service.py` (`importar_pdf` con `pypdf`, `fragmentar` por artículos, `buscar`, `buscar_fragmentos`, `respuesta_basica`), router `/normativa` (listado/búsqueda, `/resumen`, `/pasajes`, `POST /importar`, `/{id}`, `/{id}/pdf` público) y CLI `python -m nijar_dti.workers.importar_normativa <carpeta> [--dry-run]` (usa `manifest.csv` si existe). El asistente la usa: el motor OpenAI recibe los artículos afines en el contexto y cita ordenanza y artículo; el léxico responde con el artículo si ninguna FAQ encaja. Frontend `assets/normativa.js` (DTI → «Normativa municipal»). Runbook `docs/integraciones/runbook-normativa-municipal.md`
- **Residuos reales de siGEUS (Distromel)**: `connectors/sigeus.py` lee los eventos de recogida (`POST api/rsu/events/GetListAsync`, filtro del día local en UTC) y los parsea sin datos personales (`personalResources` se descarta). `services/residuos_sigeus_service.py` guarda cada día (`sincronizacion_diaria_loop`, `SIGEUS_HORA_SINCRONIZACION`) el resumen en `residuos_recogidas_diarias` (migración `021`) y los contenedores reales (código = tag RFID, `metadatos.fuente = "sigeus"`), retirando la primera vez los de demo `RSU-xxxx`. Con ellos el panel de Dirección de Residuos usa la vista real (`componer_panel_residuos_sigeus`). Las pesadas en ruta son parciales: no se suman como toneladas; las toneladas reales salen de la báscula de planta (Plantas → Entradas, `POST api/Cmn/LandfillInputs/GetListAsync`): `guardar_entradas()` guarda cada descarga en `residuos_entradas_planta` (migración `022`, sin conductor) y `kg_planta`/`descargas_planta` en el resumen diario, y el capturador `residuos` de `metricas_historicas` guarda `residuos.toneladas` (`origen="sigeus"`) de cada mes con todos sus días leídos. Manual: `python -m nijar_dti.workers.sincronizar_sigeus [--dia | --desde | --dry-run]`. Inventario completo desde el informe PDF «Inventario de contenedores · Agrupados por área» (`connectors/sigeus_inventario.py`, valida los recuentos del informe): `python -m nijar_dti.workers.importar_inventario_sigeus Inventario.pdf|grid_export.xlsx [--dry-run]` o `POST /verticales/residuos/inventario` (también la exportación a Excel de la rejilla, `leer_inventario()` detecta el formato: añade tipo, ruta, número, última recogida, último lavado y sensor volumétrico; «Vecino» se ignora; el panel calcula los contenedores sin recoger en su plazo —7 días, vidrio 21— y los lavados en 30 días **a la fecha de los datos** (`fecha_datos_residuos`: último día sincronizado o recogida más reciente del inventario, nunca hoy; con datos de más de 2 días el panel muestra un `aviso` con esa fecha)) y la respuesta JSON de la rejilla (`GET api/cnt/containers/GetListFilteredAsync`, `parsear_contenedores_api`), la única con **posición** de cada contenedor (`metadatos.posicion = "inventario"`, las recogidas ya no la cambian); con usuario técnico la sincronización diaria la lee sola (`sincronizar_inventario`, no importa si llega menos del 80 % del inventario; manual `sincronizar_sigeus --inventario`); el inventario manda en fracción/zona/dirección, `metadatos.en_inventario`/`en_almacen` excluyen bajas y almacén del panel. Runbook `docs/integraciones/runbook-sigeus-distromel.md`
- **Tótem sin cobertura (service worker)**: `frontend/totem/sw.js` (alcance `/totem/`, lo registra el final de `assets/totem.js`) guarda la aplicación entera al instalar (index.html y todo lo que referencia, imports y CSS incluidos; atómico: si falta un JS/CSS no sustituye la versión guardada) y sirve los contenidos públicos de la API (`RUTAS_DATOS`: tourism, noticias, cms/publico, meteo, banderas, publicidad, rutas/recomendaciones) con *stale-while-revalidate*: al instante desde la caché y revalidando en segundo plano (clave sin `desde`; avisa con `datos-actualizados` y la página repinta avisos, tiempo, destacado y noticias). Fotos, teselas OSM, Leaflet y fuentes: *cache-first* con tope. Nunca intercepta POST (chatbot, voz, rutas, métricas). La página precarga en reposo los listados de cada categoría y la portada en los 4 idiomas (`precargarNavegacion`), pide `refrescar` cada 5 min en reposo y `comprobar-version` cada hora (peticiones condicionadas ETag/fecha); con versión nueva recarga cuando el tótem vuelve a reposo. `apiGet` filtra los eventos ya terminados (la copia puede ser antigua sin red). No hace falta tocar `VERSION` de `sw.js` al cambiar el tótem: los cambios de `index.html` o de sus recursos se detectan solos. Los mini mapas del tótem (portada, listado, ficha) son decorativos dentro de un botón: lienzo `aria-hidden`, marcadores `keyboard: false` y nombre accesible con el texto oculto `a11y.abrir_mapa`. `GET /gemelo/playas/banderas` es público (lo pide el tótem; caché de 60 s con cerrojo en `gemelo_service`, también para los fallos). Fuente principal: el JSON público de la web de Turismo que actualiza Protección Civil (`connectors/banderas_turismo.py`, `BANDERAS_TURISMO_URL`, `strict=False` y User-Agent propio); ThingsBoard de respaldo. Fuera de la temporada del servicio (15/06–15/09) `en_servicio=false` y cada playa sale `fuera_de_temporada` (`estado_ultimo` = la última): ni el tótem ni los paneles la muestran como vigente. El tótem asocia la bandera por nombre o, si no coincide, por posición (< 700 m). Tras un fallo general de ThingsBoard (red, tiempo agotado, 5xx o login rechazado) `ClienteThingsBoard` no vuelve a llamar durante `THINGSBOARD_PAUSA_TRAS_FALLO_SECONDS` (300 s) y responde al momento con el último error; los errores de red de los conectores se describen con `connectors/_errores.describir_error`
- **Telegestión del alumbrado WeLight (SOL-X, API v4)**: `connectors/welight.py` es un cliente de **solo lectura** (solo `GET`; nunca `PUT /control/` ni la configuración de alarmas, y nunca `/user/`; de alarmas y averías se descartan usuario y operario) con `Authorization: ApiKey {WELIGHT_USUARIO}:{WELIGHT_API_KEY}`, paginación de 100 por `offset`/`meta.next` (`paginar`, tope `MAX_PAGINAS`), cabeceras `X-RateLimit-*` en `cliente.limite` y un reintento tras `429` con `Retry-After`. Parsea `/control/` (última comunicación de cuadros y circuitos), `/energy/` (kWh de ayer por cuadro con desglose horario), `/alarms/events/` (ventana de 5 min: cada evento una sola vez), `/alarm/`, `/alarmkind/`, `/issue/`, `/inventory/` y `/vars/`. `services/welight_service.py`: `welight_configurado()`, `resolver_organizacion()` (`WELIGHT_ORG_ID`, 0 = la única visible), `cruzar()` cuadros por nombre normalizado con `CuadroMando.metadatos.nombre_welight` y `verificar()`. Verificador `python -m nijar_dti.workers.verificar_welight [--json | --sin-bd]` (~10 llamadas, no escribe en la BD). Fase 1: aún no sincroniza nada (el entorno de integración de SOL-X tiene equipos ficticios); la fase 2 llegará al migrar los equipos. Runbook `docs/integraciones/runbook-telegestion-welight.md`
- **Telecontrol del agua (Aqualia, recepción push)**: router `/agua/telecontrol` (`api/v1/agua_telecontrol.py`) + `services/agua_telecontrol_service.py`. Aqualia envía `PUT /puntos` (catálogo, hasta 2.000) y `POST /lecturas` (hasta `AGUA_TELECONTROL_MAX_LECTURAS`=5000) y consulta `GET /estado`. Sin JWT: clave `X-API-Key` (`AGUA_TELECONTROL_CLAVE`, ≥ 32 caracteres o 503, `hmac.compare_digest`) + IP de origen (`AGUA_TELECONTROL_IPS`; la IP real es el último `X-Forwarded-For` solo si el par es privado/loopback, es decir, Caddy). Tablas `agua_puntos` y `agua_lecturas` (migración `023`); upsert idempotente por `punto_codigo`+`variable`+`momento` (`ON CONFLICT … WHERE IS DISTINCT FROM`, `xmax = 0` cuenta insertadas/actualizadas/sin cambios), lotes parciales con `rechazos` `{indice, motivo}`, `momento` ISO 8601 con zona obligatoria (se guarda en UTC). Aún no alimenta la vertical Agua. Especificación para el emisor `docs/integraciones/api-agua-telecontrol.md`, runbook `docs/integraciones/runbook-agua-aqualia.md`
- **Entorno de pruebas para integradores**: servicio `api-pruebas` del `infra/ovh/docker-compose.prod.yml` (perfil `pruebas`, `COMPOSE_PROFILES=pruebas`), misma imagen, `env_file` `.env.pruebas` (plantilla `.env.pruebas.example`, ignorado en git) con BD `nijar_pruebas`, Redis db 1 y bucles y seeds apagados. Caddy lo sirve en `{$DOMINIO_PRUEBAS}` solo a `{$PRUEBAS_IPS}` (resto 403, `noindex`, `/metrics` bloqueado)
- **Usuarios y permisos**: admin-only user management — router `api/v1/usuarios.py` (`/usuarios`: list + `POST /invitar` with temp password + `requiere_2fa`), service `usuarios_service.py`, model `models/usuario.py`
- **Actividad de demostración (visitas/chatbot)**: el seed solo genera visitas de tótem (`canal` `totem_rodalquilar`/`totem_albaricoques`), visitas web/app/WiFi/BLE y conversaciones de chatbot (`sesion_id` `demo-session-…`) de demo si `services/demo_actividad_service.generacion_permitida()` lo deja: `DEMO_ACTIVIDAD` si tiene valor, si no nunca en producción. Para borrar la que ya existe: `python -m nijar_dti.workers.purgar_demo_actividad [--categorias totem,chatbot,web] [--aplicar]` (sin `--aplicar` solo muestra cuántas filas de demo y reales hay; identifica las de demo por canal + huella `visitante_hash` del seed, nunca toca las reales). `estado_datos().actividad_mixta` sale de `hay_actividad_demo()` y `opiniones_demo` marca «Satisfacción ciudadana» como `mixto`; los chips del hero (`ChipHero.origen`) también se etiquetan (redes sociales en dry-run = `demo`)
- **Social Listening dry-run**: `SOCIAL_DRY_RUN=true` generates synthetic data without calling external APIs — useful for dev
- **RBAC**: 5 roles (`administrador_tic`, `gestor_contenidos`, `analista_datos`, `operador_smart_office`, `auditor`) — the `RolUsuario` StrEnum lives in `models/usuario.py` (not `config.py`), enforced via `require_roles(...)` reading JWT claims
- **Static frontends**: Dashboard and totem UI are plain HTML/JS in `frontend/`, served by FastAPI's StaticFiles — no build step. `frontend/dashboard/` has `index.html` + `gestion.html`, with a unified admin panel (`assets/panel-gestion.js`) hosting the Usuarios/permisos and Consumo de IA views. The totem uses custom vectorial 2D SVG iconography, multilingual `i18n.js`, and the official Ayuntamiento logo. Shared design tokens in `frontend/shared/design-tokens.css` and `.json`
- **Pre-commit hooks**: trailing-whitespace, end-of-file-fixer, check-yaml/toml, detect-private-key, ruff (with --fix), ruff-format, mypy (on `src/` only)

### Infrastructure

- **`docker-compose.yml`** — Local dev: api, db (PostGIS), redis, mqtt (Mosquitto). Workers and Rasa behind Docker profiles (`workers`, `rasa`, `rasa-train`)
- **`infra/terraform/`** — AWS deployment path (EKS, RDS PostgreSQL, ElastiCache Redis, ECR, WAF, KMS)
- **`infra/k8s/`** — Kubernetes manifests with External Secrets Operator, HPA, NetworkPolicy
- **`infra/ovh/`** — **actual production target**: OVH VPS deploy (`docker-compose.prod.yml`, `Caddyfile`, `mosquitto.prod.conf`, `.env.production.example`) — this is where the platform is deployed and operational
- **`infra/observability/`** — Prometheus + Grafana + Loki stack, 5 Grafana dashboards, 13 alert rules (`alerts.yaml`)
- **`.github/workflows/`** — `ci.yml` (tests + ruff + mypy + security scanners), `cd.yml` (OIDC → ECR → EKS with Trivy scan + Alembic migration job), `security-nightly.yml` (nightly scan), `accessibility.yml` (WCAG 2.1 AA on PRs touching `frontend/**`: PostGIS + `seed_loader` + API, then `scripts/audit-accessibility.js` — axe-core 0 critical/serious and Lighthouse ≥ 90 on the totem (normal, high contrast, large text) and the dashboard login; deps pinned in `scripts/package-lock.json`, Lighthouse 13 on Node 22, `uuid`, `glob` and `unzipper` overrides so osv-scanner stays clean; `exceljs` 4.4.0 still pulls the old ones). Run locally: `cd scripts && npm ci && node audit-accessibility.js --base=http://localhost:8000`

### Database

PostgreSQL 16 + PostGIS 3. **23 Alembic migrations** in `alembic/versions/` (`001_initial` → `023_agua_telecontrol`), applied incrementally (initial schema, contexto turístico, incidencias, cliente/campaña/contenidos, Smart City verticals, fuentes de datos, consumo de IA, histórico de verticales, Datadis, traducciones, origen del histórico…). Migrations run automatically on `docker compose up`. When adding tables, create a new numbered migration — don't edit `001_initial`.
