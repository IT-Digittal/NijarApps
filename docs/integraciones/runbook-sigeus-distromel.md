# Runbook · siGEUS (Plataforma Distromel) — RSU y limpieza viaria

Integración de la plataforma de gestión de la contrata de residuos y limpieza
viaria del municipio con la vertical **Residuos** del DTI. Fuente **FD-116**
del catálogo (`GET /api/v1/integraciones/fuentes?categoria=residuos`).

| | |
|---|---|
| Panel del cliente | https://web.sigeus.net (Angular + DevExtreme) |
| Backend REST | https://api.sigeus.net/api/ (.NET; listados vía `.../GetListAsync`) |
| Conector | `src/nijar_dti/connectors/sigeus.py` (`ClienteSigeus`) |
| Servicio | `src/nijar_dti/services/sigeus_service.py` (`sigeus_configurado`, `comprobar_acceso`) |
| Estado en API | `GET /api/v1/gemelo/estado` → `sigeus_configurado` |
| Verificador | `python -m scripts.verificar_sigeus` |
| Tests | `tests/test_sigeus.py` (parseo puro, sin red) |

## 1. Qué necesitamos del cliente

1. **Usuario técnico de solo lectura, sin segundo factor (OTP).** El login con
   OTP (`api/session/loginOtp`) no es automatizable; si la cuenta facilitada
   pide código, el verificador lo indica y hay que pedir a Distromel un usuario
   de integración.
2. **Códigos de explotación** (`customerCode` / `siteCode`) solo si el usuario
   tiene acceso a varias explotaciones. Por defecto se envía `-1` (los del
   usuario) y el backend los devuelve dentro del JWT.
3. Confirmación del **alcance de datos** a integrar (ver §4).

Las credenciales viajan por el canal seguro acordado y se guardan únicamente en
el `.env` de producción (OVH). Nunca en el repositorio ni en tickets.

## 2. Activación

```bash
# infra/ovh/.env (producción) o .env (local)
SIGEUS_BASE_URL=https://api.sigeus.net
SIGEUS_USUARIO=<usuario técnico>
SIGEUS_PASSWORD=<contraseña>
SIGEUS_APPLICATION_CODE=0005   # el del panel web.sigeus.net; no cambiar salvo indicación
SIGEUS_CUSTOMER_CODE=-1        # -1 = explotación del usuario
SIGEUS_SITE_CODE=-1
SIGEUS_TIMEOUT_SECONDS=12
```

Reiniciar la API y verificar:

```bash
python -m scripts.verificar_sigeus
```

Salida esperada: configuración presente, login correcto con el nombre del
usuario, explotación asignada (`customerCode`/`siteCode` del token) y sesión
validada por `checkAuthAsync`. Si el catálogo de producción ya estaba sembrado,
`python -m nijar_dti.data.seed_loader` añade la fuente FD-116 sin tocar el
resto (el seed de fuentes es incremental por código).

Cuando la integración esté volcando datos reales, cambiar el estado de FD-116
a `operativa` en la tabla `fuentes_datos`.

## 3. Cómo funciona el conector

Reproduce el flujo del propio panel (obtenido de su configuración pública
`assets/config/environment.config.json` y de su bundle, sin credenciales):

| Paso | Llamada | Detalle |
|---|---|---|
| Login | `POST api/session/login` | `{username, password, applicationCode, customerCode, siteCode}` → `{token}` (JWT) |
| Cabeceras | todas las llamadas | `Authorization: Bearer <token>`, `customerCode`, `siteCode` (reclamaciones `customercode`/`sitecode` del JWT) |
| Renovación | `GET Api/Session/RenewToken` | `{isAuthenticated, token}`; se intenta antes de caducar (`exp` del JWT menos 60 s) y, si falla, se relogea |
| Comprobación | `GET Api/Session/checkAuthAsync` | usada por el verificador |
| Perfil | `GET api/session/user/current` | usada por el verificador |
| 401 | cualquiera | se descarta la sesión, se relogea y se reintenta una vez |
| Recogidas | `POST api/rsu/events/GetListAsync` | filtro `{dateFrom, dateTo, incidenceGroups:[201,210,207], resourceIds:[…]}` (fechas en UTC: el día local 00:00–23:59:59) → lista de eventos |

`ClienteSigeus.get(ruta)` y `.post(ruta, json_body)` permiten llamar a
cualquier endpoint relativo del backend con la sesión gestionada. Los errores se
elevan como `SigeusError` (o `SigeusRequiere2FAError`), nunca se inventan datos.

### Eventos de recogida (capturados del panel, pantalla RSU → Recogidas)

Cada fila es un evento de un vehículo:

- **Grupo 201 «Recogida pesaje / RFID»**: un levantamiento de contenedor. Trae
  el contenedor (`containerCode`/`tag` RFID de 16 caracteres, tipo, capacidad
  en litros, zona `containerArea`, dirección), el punto de recogida con
  coordenadas fijas, la fracción (`garbageId`: 1 envases, 2 papel, 3 vidrio,
  4 resto, 11 orgánica), el peso (`weight`, kg; 0 si no se pesó), el llenado
  estimado (`fillPercent`), la ruta (`data1`), la frecuencia (`data2`) y cómo
  se asoció (`observationsCode`: 1 por TAG, 2 por GPS, 0 sin asociar).
  `incidenceType` 99 = pesada negativa.
- **Grupo 207 «Servicio»**: hitos de la jornada (203 inicio, 204 fin, 211/212
  inicio/fin de comida) por vehículo.

`ClienteSigeus.eventos_dia(fecha)` devuelve `EventoRsu`; `resumen_recogidas()`
calcula los KPIs del día (levantamientos, contenedores distintos, kg y
recogidas por fracción, zona y ruta, pesadas negativas, sin asociar, jornada
de cada vehículo) y `contenedores_desde_eventos()` deduce el inventario de
contenedores con su última posición. **`personalResources` (nombres del
personal) se descarta en el parseo y nunca se guarda.** Los vehículos que se
consultan son los del panel (`RECURSOS_NIJAR`), sustituibles con
`SIGEUS_RECURSOS`. El verificador muestra el resumen del día anterior.

## 4. Volcado a la vertical Residuos

`services/residuos_sigeus_service.py` (migración `021`) guarda cada día las
recogidas del día anterior:

- **`residuos_recogidas_diarias`**: una fila por día con levantamientos,
  contenedores distintos, kg de las pesadas en ruta, pesadas negativas,
  levantamientos sin contenedor y desgloses por fracción, zona, ruta y vehículo
  (solo matrícula y totales).
- **`residuos_contenedores`**: los contenedores reales (código = tag RFID) con
  zona, fracción, ruta y posición del punto de recogida; tipo, capacidad,
  dirección y última recogida en `metadatos` (`fuente = "sigeus"`). La primera
  vez se retiran los 684 de demostración (`RSU-xxxx`); el inventario se
  completa a medida que se recoge cada contenedor. Sincronizar un día antiguo
  no pisa datos más recientes y repetir un día no duplica nada.
- **Descargas en planta** del mismo día (ver «Toneladas reales» más abajo).
- **Registros** de la vertical (resumen del día y aviso de calidad del dato) y
  FD-116 pasa a `operativa` con la primera lectura.

Con contenedores reales, el panel de Dirección de Residuos cambia a la vista
siGEUS (contenedores vaciados por día, fracción, zona, camiones e inventario
en el mapa) y deja de marcarse como demostración.

| Qué | Cómo |
|---|---|
| Automático | bucle diario en la API a las `SIGEUS_HORA_SINCRONIZACION` (7:07 Madrid; `-1` lo desactiva): lee el día anterior y relee los 6 previos (la báscula registra descargas con retraso; una relectura con menos filas que lo guardado se descarta) |
| Manual | `python -m nijar_dti.workers.sincronizar_sigeus [--dia AAAA-MM-DD \| --desde AAAA-MM-DD] [--dry-run]` |
| API | `GET /api/v1/verticales/residuos/recogidas?desde&hasta` · `POST /verticales/residuos/recogidas/sincronizar?dia=` (administrador TIC / analista) |

### Toneladas reales: descargas en planta (Plantas → Entradas)

Las pesadas en ruta de siGEUS son parciales (la mayoría de los levantamientos
pesan 0), así que **no** se suman como toneladas. El dato real es la **báscula
de la planta** de destino, que el panel muestra en *Plantas → Entradas*
(`rsu-ctrl/landfills/inputs`):

- `POST api/Cmn/LandfillInputs/GetListAsync?dateFrom=…Z&dateTo=…Z&garbageId=undefined&landfillId=undefined`
  con la lista de vehículos como cuerpo (`RECURSOS_ENTRADAS_NIJAR`, 24 ids; o
  `SIGEUS_RECURSOS`). El filtro de fechas va sobre el **fin de la descarga**
  (`endDate`, hora local): el día de una entrada es el de su descarga.
- Por descarga: planta (Transferencia de Níjar, Recicab en Benahadux, UTE
  Poniente en Gádor…), residuo y código LER, `weight` = **kg en planta**,
  `pickupsWeight`/`pickupsNumber` (pesadas y levantamientos de la ruta) y
  desviación. `staffResource` (conductor) **se descarta**.

En la sincronización diaria, tras las recogidas, `guardar_entradas()` guarda:

- **`residuos_entradas_planta`** (migración `022`): una fila por descarga
  (id de siGEUS único, matrícula, fracción, planta, kg en planta y en ruta,
  ruta, desviación). Repetir un día lo sustituye.
- En **`residuos_recogidas_diarias`**: `kg_planta`, `descargas_planta` y en
  `detalle.planta` el desglose por fracción, planta y vehículo (`kg_planta`
  `NULL` = día aún no leído). Resincronizar las recogidas lo conserva.
- Un registro `descarga_planta` con las toneladas del día.

Cada mes cerrado con **todos** sus días leídos, el capturador `residuos` de
`metricas_historicas_service` guarda `residuos.toneladas` (`origen="sigeus"`),
que sustituye al punto de ejemplo del histórico. El panel de Dirección muestra
las toneladas a planta de cada día, por fracción (7 días) y el KPI del último
día. El verificador incluye las descargas del día anterior.

### Inventario completo de contenedores (informe PDF)

Mientras no hay acceso por API al inventario, se carga desde el informe del
propio panel: **R.S.U. → Elementos → Consultas → Informes → Inventario de
contenedores → «Agrupados por área»** (filtro «Activos») → PDF.

```bash
python -m nijar_dti.workers.importar_inventario_sigeus Inventario.pdf --dry-run
python -m nijar_dti.workers.importar_inventario_sigeus Inventario.pdf
# o por API (administrador TIC / analista):
# POST /api/v1/verticales/residuos/inventario  (multipart «archivo», ?dry_run=true)
```

`connectors/sigeus_inventario.py` lee el texto del PDF (código, tag, residuo,
municipio, dirección y área; las columnas vacías se detectan por contenido) y
**rechaza el fichero si el número de filas no cuadra** con los recuentos que
declara el informe (total y por área). La importación es idempotente:

- da de alta los contenedores que faltan (sin coordenadas, salvo con el JSON
  de la API: la posición llega con su primera recogida) y retira los de
  demostración;
- actualiza zona, fracción y dirección del resto, conservando posición, ruta
  y última recogida;
- marca `en_inventario = False` los que ya no figuran y `en_almacen = True` los
  del área «STOCK EN BASE»; ninguno de los dos cuenta como contenedor en
  servicio en el panel.

**Exportación a Excel (recomendada).** R.S.U. → Elementos → Contenedores →
exportar la rejilla **sin filtros** (`grid_export.xlsx`). El mismo comando y el
mismo endpoint la aceptan (se reconoce por el contenido). Valida las columnas
y añade lo que el PDF no trae:

- tipo de contenedor, ruta asignada («Dato 1») y días de recogida («Dato 2»),
  rutas en las que figura, pedanía, número y código postal, punto de recogida;
- **fecha de la última recogida** (solo si es más reciente que la guardada) y
  **último lavado**;
- **sensor volumétrico** (`tiene_sensor`, fecha de la última lectura y
  batería). El % de llenado que exporta siGEUS es siempre 0: no se usa.

La columna «Vecino» (dato personal) se ignora. Reimportar el PDF después no
borra estos datos ni el número del portal. Exportación del 01/12/2026: 1.176
contenedores (mismos recuentos que el PDF), 124 con sensor volumétrico, 1.175
con última recogida y 867 con lavado.

Con esas fechas, el panel de Dirección muestra los contenedores **sin recoger
en su plazo** (más de 7 días; vidrio, más de 21) por zona y los **lavados en
30 días**. El 01/12/2026 daba 366 fuera de plazo (siGEUS, «Contenedores sin
recoger»: 368).

El inventario manda en fracción, zona y dirección: la fracción de un evento de
recogida es la del compartimento del camión y puede diferir de la del
contenedor. Informe de 01/12/2026: 1.176 contenedores activos en 46 áreas
(708 resto, 182 vidrio, 147 papel, 134 envases y 5 sin fracción o voluminosos).

**Posición de cada contenedor (API de la rejilla).** La pantalla R.S.U. →
Elementos → Contenedores carga la rejilla con
`GET api/cnt/containers/GetListFilteredAsync` (filtros a 0/vacío y
`active=true`, ver `PARAMS_CONTENEDORES` en `connectors/sigeus.py`). Devuelve
un JSON con los mismos datos que el Excel más `latitude`/`longitude` y la
capacidad. Se carga de dos formas:

- **Sin usuario técnico:** DevTools → Network → esa llamada → pestaña
  Response → guardar como `contenedores.json` (sin copiar las cabeceras) y
  pasarlo al mismo comando o endpoint del inventario:
  `python -m nijar_dti.workers.importar_inventario_sigeus contenedores.json`.
- **Con usuario técnico:** la sincronización diaria lo lee sola tras las
  recogidas; a mano, `python -m nijar_dti.workers.sincronizar_sigeus
  --inventario [--dry-run]`. Si la API devuelve menos del 80 % de los
  contenedores en inventario, no importa nada (evita dar de baja por una
  respuesta incompleta).

Se descarta `neighbour` (vecino). Una posición 0/0 o fuera del término se
ignora. Con la posición del inventario (`metadatos.posicion = "inventario"`)
las recogidas ya no la cambian (la del evento es la del punto o del camión).
Respuesta del 01/12/2026: 1.176 contenedores activos, todos con posición. El
mapa del panel de Dirección pinta cada zona en el centro de sus contenedores,
en ámbar si alguno está fuera de plazo y en rojo si lo está una cuarta parte
o más; el gemelo digital pinta cada contenedor.

### Pendiente de capturar en el panel

1. Lavados, papeleras, órdenes de trabajo y flota, si entran en el alcance.

Método: DevTools → Network, filtro `api.sigeus.net`; copiar solo General,
Payload y Response, **nunca** las cabeceras (`Authorization`).

Datos visibles en el resumen del panel del cliente, a confirmar como alcance:
contenedores activos/inactivos por tipo y fracción, puntos de recogida,
recogidas (contenedores y puntos recogidos, kg, descargas en vertedero/planta),
lavados e incidencias, papeleras, órdenes de trabajo (con avisos, maquinaria,
personal, material) y flota (maquinaria, km, combustible, kg CO₂).
