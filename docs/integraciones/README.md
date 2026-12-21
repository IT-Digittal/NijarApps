# Integraciones de datos externos · Plataforma DTI Níjar

Índice del estado de cada integración con fuentes externas, cómo **activarla** y
cómo **verificarla**. El catálogo completo de fuentes está en
[`fuentes-de-datos.md`](fuentes-de-datos.md).

> **Comprobación global:** `python -m scripts.verificar_integraciones` ejecuta
> todos los verificadores de una vez y muestra un resumen OK/FALLA por
> integración (añade `--detalle` para el informe completo de cada uno).

**Leyenda de estado**
- ✅ **Operativo** — integrado y funcionando con datos reales.
- 🟢 **Listo (sin credenciales)** — fuente pública; funciona por defecto.
- 🟡 **Listo, pendiente de credenciales** — conector hecho; falta que el
  Ayuntamiento/tercero facilite tokens o accesos.
- ⏳ **Pendiente de terceros** — depende de un sistema aún no disponible.

---

## Resumen

| Integración | Estado | Endpoint(s) de la plataforma | Runbook | Verificación |
|---|---|---|---|---|
| **Noticias del Ayuntamiento** (Strapi) | 🟢 | `/api/v1/noticias`, `/noticias/turismo`, `/noticias/{slug}` | [runbook](runbook-noticias-strapi.md) | `python -m scripts.verificar_noticias_strapi` |
| **Meteorología pública** (Open-Meteo) | 🟢 | `/api/v1/gemelo/meteo` | — (sin configuración) | `python -m scripts.verificar_openmeteo` |
| **Banderas de playa** (web de Turismo · Protección Civil) | 🟢 | `/api/v1/gemelo/playas/banderas` | ver detalle abajo | `curl -s https://turismonijar.es/estado-de-las-banderas/` (público) |
| **Aforo del parque** (ThingsBoard IoT municipal; respaldo de las banderas) | ⏳ (servidor de ThingsBoard sin base de datos desde el 01/12/2026) | `/gemelo/parque/aforo` | — | `python -m scripts.verificar_thingsboard` (requiere `THINGSBOARD_*`, configurado en producción) |
| **Social Listening** (Facebook + Instagram) | 🟡 | `/api/v1/data/social` (worker) | [runbook](runbook-social-listening-meta.md) | `python -m scripts.verificar_social_meta` |
| **Social Listening** (X / Twitter) | 🟡 | `/api/v1/data/social` (worker) | [runbook](runbook-social-listening-meta.md) | (parte de social) |
| **Analítica web** (Google Analytics 4) | 🟡 | Dashboard «Eficacia digital»; informe mensual | [runbook](runbook-ga4.md) | `python -m scripts.verificar_ga4` |
| **Calidad del aire y meteo** (Bettair) | 🟡 | `/api/v1/gemelo/aire/resumen`, `/gemelo/aire/estaciones` | — | Requiere `BETTAIR_CLIENT_ID/SECRET` (los gestiona Bettair) |
| **RSU y limpieza viaria** (siGEUS · Distromel) | 🟡 | `/verticales/residuos/recogidas` (recogidas diarias y toneladas en planta) y contenedores reales en `/verticales/residuos/*` | [runbook](runbook-sigeus-distromel.md) | `python -m scripts.verificar_sigeus` (requiere `SIGEUS_USUARIO/PASSWORD`) |
| **Telecontrol del agua** (SCADA de Aqualia; envío push) | 🟡 API lista · ⏳ envío de Aqualia | `POST /api/v1/agua/telecontrol/lecturas`, `PUT /puntos`, `GET /estado` (clave `X-API-Key` + IP); entorno de pruebas `pruebas.nijar.digittal.es` | [runbook](runbook-agua-aqualia.md) · [especificación](api-agua-telecontrol.md) | `curl -H "X-API-Key: …" https://<dominio>/api/v1/agua/telecontrol/estado` (desde una IP autorizada) |
| **Inventario Municipal de Bienes** (DWG del Ayuntamiento) | ✅ | Capas `inventario_*` del gemelo (`/api/v1/geo/capas`) | [runbook](runbook-inventario-bienes.md) | `scripts/importar_inventario.sh inventario.zip --dry-run` |
| **Ortofotos históricas** (IGN PNOA histórico + Junta de Andalucía REDIAM/IECA) | 🟢 IGN · 🟡 Junta | `/api/v1/gemelo/ortofotos-historicas` (selector «Ortofoto histórica» del Gemelo vivo 2D) | ver detalle abajo | `docker exec -i nijar-dti-api python - < scripts/verificar_ortofotos.py` |
| **Consumo eléctrico** (Datadis) | 🟡 público · ⏳ privado | `/api/v1/verticales/energia/municipio`, `/energia/suministros/{cups}/curva`, `/energia/datadis/estado` | [runbook](runbook-datadis.md) | `python -m scripts.verificar_datadis` (datos públicos sin usuario; privada con `DATADIS_USUARIO/PASSWORD`) |
| **Series oficiales de turismo** (INE EOH/FRONTUR/EGATUR, Junta-IECA, AENA) | 🟢 | Vista de Gobierno (Turismo, portada), `/api/v1/data/contexto/*` | [runbook](runbook-contexto-oficial.md) | `python -m nijar_dti.workers.contexto_backfill --guardar` |
| **Inventario de alumbrado** (Excel de WeLight; telegestión SOL-X) | ✅ inventario · ⏳ telegestión | `/api/v1/verticales/alumbrado/*`, Vista de Gobierno · Alumbrado | [runbook](runbook-inventario-alumbrado-welight.md) | `python -m nijar_dti.workers.importar_inventario_alumbrado Inventario.xlsx --dry-run` |
| **Telegestión del alumbrado** (WeLight · SOL-X, API v4, solo lectura) | 🟡 conector y verificación · ⏳ migración de los equipos | (fase 2: vertical Alumbrado y Vista de Gobierno) | [runbook](runbook-telegestion-welight.md) | `python -m nijar_dti.workers.verificar_welight` (requiere `WELIGHT_USUARIO/API_KEY`) |
| **Normativa municipal** (ordenanzas del portal de transparencia de la sede electrónica) | ✅ importación · ⏳ revisión periódica | `/api/v1/normativa/*`, DTI → Normativa municipal, asistente | [runbook](runbook-normativa-municipal.md) | `python -m nijar_dti.workers.importar_normativa <carpeta> --dry-run` |
| **Contenidos abiertos del tótem** (OpenStreetMap + Wikipedia/Commons) | 🟢 | `/api/v1/tourism/services` (gastronomía), `/tourism/resources` (artesanía, fotos) | ver detalle abajo | `python -m nijar_dti.workers.contenidos_abiertos --dry-run` |

---

## Detalle por integración

### Ortofotos históricas (IGN + Junta de Andalucía) · 🟢 IGN · 🟡 Junta

Selector de periodo y cortina de comparación del Gemelo vivo 2D. Dos fuentes:

- **IGN · PNOA histórico** (`ORTOFOTO_HISTORICA_WMS_URL`): un único WMS con todos
  los vuelos; se leen del GetCapabilities y se filtran a los que tienen imagen
  sobre Níjar.
- **Junta de Andalucía** (`ORTOFOTOS_JUNTA_ACTIVAS=true`): la Junta publica un
  WMS por vuelo — REDIAM (`/medioambiente/mapwms/REDIAM_Ortofoto_…`: 1956-57,
  1977-83, 1984-85, 2006-07) e IECA/IDEAndalucía (`/wms/ortofoto_AAAA` y la
  serie antigua `/wms/ortofotoAAAA`: 1998 → 2022). El catálogo está en
  `services/ortofotos_service.py` (`SERVICIOS_JUNTA`) con URLs alternativas y
  capas candidatas; al cargar se lee el GetCapabilities de cada servicio, se
  elige la capa de ortofoto (descartando rejillas de hojas, fechas de vuelo…)
  y se comprueba con un GetMap **en EPSG:3857** que hay imagen sobre Níjar.
  Solo aparecen los que responden; caché de 24 h (1 h si no respondió ninguno).
  Si un año falla, `scripts/verificar_ortofotos.py` muestra la URL probada, el
  error y las capas que ofrece el servicio para ajustar `candidatas`.

Las descargas de REDIAM (`portalrediam.cica.es`, mosaicos COG/ECW de varios
cientos de GB) no se usan: los mismos vuelos se sirven por WMS.

### Contenidos abiertos del tótem (OpenStreetMap + Wikipedia/Commons) · 🟢
Worker `workers/contenidos_abiertos.py` (conector `connectors/contenidos_abiertos.py`),
sin claves. Se lanza a mano en producción y es idempotente:

```bash
docker exec nijar-dti-api python -m nijar_dti.workers.contenidos_abiertos --dry-run  # solo consulta
docker exec nijar-dti-api python -m nijar_dti.workers.contenidos_abiertos            # guarda
```

- **OpenStreetMap** (Overpass, `OVERPASS_URL`): restaurantes, bares y cafeterías
  del término municipal → servicios publicados (sección Gastronomía); alfarerías
  y talleres/tiendas de jarapas → recursos con etiquetas `ceramica`/`jarapas`.
  URN `…:osm-<tipo>-<id>`. Al repetirlo refresca los datos de OSM, respeta
  `publicado` e imágenes del CMS y despublica lo que ya no está en OSM.
  Licencia ODbL (© colaboradores de OpenStreetMap).
- **Imágenes**: a cada recurso publicado sin foto le asigna la del artículo de
  Wikipedia del lugar o la foto de Wikimedia Commons más cercana (≥ 800 px), y
  guarda el crédito (autor · licencia) en `enlaces_externos.imagen_credito`; el
  tótem lo muestra sobre la foto. No pisa imágenes puestas desde el CMS. Si una
  foto no convence, basta con sustituirla en el CMS.
- **Límites de las APIs**: Wikimedia exige un User-Agent con contacto
  (`CONTENIDOS_CONTACTO`) y limita con 429; el worker reintenta respetando
  `Retry-After` y espera 1,5 s entre recursos. Overpass se reintenta y, si sigue
  caído, se usa un espejo. Se descartan fotos que no son del lugar (fotos desde
  el espacio, mapas, escudos, PNG…); `--solo imagenes --rehacer` vuelve a buscar
  todas las fotos automáticas.

### Noticias del Ayuntamiento (Strapi) · 🟢
La web municipal publica sus noticias en Strapi (JSON público, sin auth). La
plataforma las reexpone normalizadas (listado, filtro por categoría, Turismo,
detalle por slug) para tótem, panel y chatbot. Operativa por defecto.
→ [runbook-noticias-strapi.md](runbook-noticias-strapi.md)

### Meteorología pública (Open-Meteo) · 🟢
Condiciones actuales y previsión a 3 días, sin clave. `/gemelo/meteo` admite
`lat`/`lon` (cada tótem muestra el tiempo de su ubicación). Códigos WMO
traducidos (es/en/de/fr). La consume el pill del tótem y una tarjeta del panel.

### Banderas de playa (web de Turismo) · 🟢
Protección Civil actualiza el estado de cada playa desde una página privada del
WordPress de turismonijar.es (lo gestiona Baldboy, el proveedor de la web y la
app de Turismo), que lo publica como JSON público, sin autenticación:
`https://turismonijar.es/estado-de-las-banderas/` (`BANDERAS_TURISMO_URL`). Es la
fuente principal de `/gemelo/playas/banderas`; ThingsBoard queda de respaldo.

- `connectors/banderas_turismo.py` lo lee con `strict=False` (la plantilla
  trae caracteres de control en los textos) y con un User-Agent propio (la web
  responde 403 al de httpx). 13 playas con bandera, servicio del 15 de junio
  al 15 de septiembre, `last_modified` y aviso general (`notificacion`, solo si
  no está «ocultar»).
- **Fuera de temporada ninguna bandera es la de hoy**: `en_servicio = false` y
  cada playa sale como `fuera_de_temporada` (la última, en `estado_ultimo`). El
  tótem no muestra distintivo y los paneles indican «Fuera de temporada».
- El tótem asocia cada bandera a su playa por nombre y, si no coincide, por
  posición (a menos de 700 m).
- No hay histórico de cambios (Baldboy prevé estructurarlo la próxima
  temporada, fuera de WordPress).

### Aforo del parque (ThingsBoard) · ⏳
Lectura en tiempo real de la plataforma IoT municipal (`plataforma.nijardti.com`):
aforo del P.N. Cabo de Gata y respaldo de las banderas. Desde el 01/12/2026 el
servidor de ThingsBoard no conecta con su base de datos («Unable to acquire JDBC
Connection»: el login devuelve 500 tras 30 s), así que el aforo no llega. Tras
un fallo general, `ClienteThingsBoard` no vuelve a llamar en
`THINGSBOARD_PAUSA_TRAS_FALLO_SECONDS` (300 s). Cuando el Ayuntamiento
reestructure el sistema de banderas (próxima temporada, con histórico), se
repunta el conector de banderas a la nueva fuente.

### Social Listening — Facebook + Instagram · 🟡
Conectores hechos y verificables. Falta el **token de la app de Meta** y los IDs.
El acceso a Facebook/Instagram ya está facilitado por el Ayuntamiento.
→ [runbook-social-listening-meta.md](runbook-social-listening-meta.md)
Renovación del token de 60 días: `scripts/renovar_token_facebook.py`.

### Google Analytics 4 · 🟡
Conector hecho. Falta la **cuenta de servicio** (JSON) con rol Visualizador en la
propiedad GA4 y el **Property ID**.
→ [runbook-ga4.md](runbook-ga4.md)

### Bettair (calidad del aire) · 🟡
Conector OAuth2 hecho. Requiere `BETTAIR_CLIENT_ID/SECRET`, que gestiona Bettair
(hay que coordinarlo con ellos). Sin credenciales, los endpoints `/gemelo/aire/*`
responden 503 y la meteo pública la cubre Open-Meteo.

### siGEUS · Distromel (RSU y limpieza viaria) · 🟡
Plataforma de gestión de la contrata de residuos (contenedores, puntos de
recogida, recogidas por fracción, lavados, papeleras, órdenes de trabajo y
flota). Hecho: login contra `api.sigeus.net` siguiendo el flujo del panel,
lectura de los eventos de recogida (`api/rsu/events/GetListAsync`) y volcado
diario a la vertical Residuos (recogidas por día, contenedores reales,
registros y panel de Dirección), e importación del inventario completo desde
el informe PDF o la exportación a Excel del panel (1.176 contenedores, con
tipo, ruta, última recogida, lavado y sensor volumétrico) y toneladas reales desde las
descargas en planta (`api/Cmn/LandfillInputs/GetListAsync`, báscula de planta,
histórico mensual `residuos.toneladas`). Falta el **usuario técnico de solo
lectura (sin 2FA)**; con él se activa solo.
→ [runbook-sigeus-distromel.md](runbook-sigeus-distromel.md)

### Telecontrol del agua · Aqualia · 🟡
A diferencia del resto, **Aqualia nos envía** los datos: catálogo de puntos y
lecturas (cada 15 min, más el histórico de su SCADA) a una API REST propia con
clave `X-API-Key` y filtro por su IP (`20.76.12.63`). Lecturas idempotentes por
punto + variable + momento (un reenvío no duplica) y lotes parciales (las
válidas se guardan y las demás vuelven con el motivo). Entorno de pruebas
aislado en `pruebas.nijar.digittal.es` (BD `nijar_pruebas`, solo sus IP).
Pendiente: lista de puntos y señales (reunión del 18/12/2026) y conectarlo a la
vertical Agua.
→ [runbook-agua-aqualia.md](runbook-agua-aqualia.md) · [especificación](api-agua-telecontrol.md)

---

## Comportamiento ante fuentes no configuradas

Todas las integraciones **degradan con seguridad**: si falta una credencial o la
fuente cae, el endpoint responde 503/502 y la plataforma **no inventa datos**
(salvo el Social Listening, que puede operar en `SOCIAL_DRY_RUN=true` con datos
sintéticos para desarrollo). Los verificadores (`scripts/verificar_*.py`) permiten
comprobar cada fuente antes de darla por activa.
