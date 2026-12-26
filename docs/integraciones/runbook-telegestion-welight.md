# Runbook · Telegestión del alumbrado WeLight (SOL-X) · API v4

Integración de **solo lectura** con la plataforma WeLight de SOL-X, que telegestiona los cuadros de mando del alumbrado de Níjar (dispositivos UCA). Complementa el [inventario de alumbrado](runbook-inventario-alumbrado-welight.md), que ya está cargado desde el Excel de WeLight.

## Estado

| Fase | Qué incluye | Estado |
|---|---|---|
| 1 · Acceso y verificación | Conector de solo lectura (`connectors/welight.py`), `services/welight_service.py` y verificador `python -m nijar_dti.workers.verificar_welight` | ✅ (sobre el entorno de integración de SOL-X) |
| 2a · Motor de sincronización | Comunicaciones de cada cuadro (`metadatos.welight`), consumo diario y horario por cuadro (tabla `alumbrado_energia_diaria`, migración `024`), alarmas en «Registros»; bucle cada 5 min y CLI `sincronizar_welight` | ✅ hecho, **apagado** (`WELIGHT_SINCRONIZAR=false`) hasta que SOL-X migre los equipos |
| 2b · Panel por cuadro | Vertical, semáforo, recomendaciones y Vista de Gobierno en modo «telegestión por cuadro» (cuadros en línea, alarmas, curva de consumo) | ✅ hecho; se activa solo con datos reales (ver abajo) |
| Facturación | `/invoicing/` y `/theoretical-invoicing/` por cuadro y día (columnas `coste` y `coste_teorico`, migración `025`); bloque «Facturación de los cuadros: real frente a teórica» en la Vista de Gobierno | ✅ hecho, entra con la sincronización |
| Averías (`/issue/`) | Mantenimiento correctivo de WeLight | ⏳ cuando SOL-X aclare los códigos de estado y tipo |

La fase 1 **no escribe nada en la base de datos**: el entorno de integración que facilita SOL-X tiene solo el inventario de Níjar con equipos ficticios y datos copiados de enero a junio de 2026.

## API

- Documentación: `https://nijar.welightsolution.com/api/doc` (requiere iniciar sesión en WeLight). Swagger 2.0, `basePath` `/api/v4`.
- Autenticación: cabecera `Authorization: ApiKey {usuario}:{clave}`.
- Tipos de clave: **solo lectura** (cualquier `POST`/`PUT`/`DELETE` responde `403 Read-only API key`) o lectura y escritura. **Pedir siempre la de solo lectura**: la API permite forzar el encendido o apagado de cuadros y puntos de luz (`PUT /control/{id}/`).
- Paginación: 100 elementos por página siempre; `offset` o `meta.next`.
- Límites de uso por organización en ventanas fijas UTC: cabeceras `X-RateLimit-Limit/-Remaining/-Reset`; `429` con `Retry-After`. Mientras están en prueba, `X-RateLimit-Mode: test` y no se aplican. El cliente reintenta una vez tras un `429`.

Endpoints que usa (o usará) la plataforma:

| Endpoint | Para qué | Frecuencia prevista | Llamadas/día |
|---|---|---|---|
| `GET /organization/` | Organización de Níjar (id) | al arrancar | ~1 |
| `GET /control/` | Última comunicación de cada cuadro y circuito | cada hora | ~72 (3 páginas) |
| `GET /energy/` | kWh de ayer por cuadro, desglose horario | 1 vez al día | ~3 |
| `GET /alarms/events/` | Alarmas que saltan o se resuelven en la última ventana | cada 5 min (una vez por ventana) | 288 |
| `GET /alarm/` | Repaso de alarmas activas (por si se pierde una ventana) | cada hora | ~24 |
| `GET /issue/` | Averías (mantenimiento correctivo) | cada hora | ~24 |
| `GET /inventory/` | Inventario (≈10.184 puntos) | 1 vez al día | ~105 |

Total ≈ **500 llamadas/día**. A SOL-X se le anunciaron unas 300 antes de existir `/alarms/events/` (sustituye al webhook): hay que comunicarles la cifra nueva.

`/alarms/events/` entrega cada evento **una sola vez** por ventana: si un proceso lo consulta, otro no los volverá a ver. Por eso el bucle de sincronización es el único que debe leerlo (cerrojo de PostgreSQL entre procesos) y, si se salta una ventana, lo deja escrito en «Registros». El repaso de `/alarm/` queda para la fase 2b, cuando se sepa su volumen real.

Lo que hace hoy el bucle de la fase 2a: alarmas cada 5 min (288/día), comunicaciones cada hora (24/día) y energía de ayer una vez al día ≈ **315 llamadas/día**. Además, cada lunes la facturación real y teórica de la semana anterior: 2 llamadas por cuadro (≈ 380 con 190 cuadros), repartidas de 10 en 10 cuadros por vuelta (≈ 1 h 35 min), ≈ **370 llamadas/día de media**.

Nunca se llama a `/user/` (datos del personal) y de alarmas y averías se descartan el usuario y el operario.

## Configuración

En `infra/ovh/.env`. En la fase 1 basta con ponerla en producción, incluso con el entorno de integración, porque no se escribe nada; así el verificador cruza los cuadros de WeLight con el inventario ya cargado:

```
WELIGHT_BASE_URL=https://nijar.welightsolution.com/api/v4
WELIGHT_USUARIO=<usuario de la clave>
WELIGHT_API_KEY=<clave de solo lectura>
WELIGHT_ORG_ID=0   # 0 = la única organización que vea la clave
```

La clave nunca se envía por correo ni por chat: se escribe directamente en el `.env` del servidor.

## Verificación

```bash
docker compose -f docker-compose.prod.yml up -d api   # recoge el .env
docker exec nijar-dti-api python -m nijar_dti.workers.verificar_welight
docker exec nijar-dti-api python -m nijar_dti.workers.verificar_welight --json   # informe completo
```

Hace ~18 llamadas y muestra: organización, comunicaciones (última hora, 24 h, más antiguas, nunca), cruce con nuestros cuadros por nombre (`metadatos.nombre_welight`), energía de ayer, tipos de alarma, alarmas activas, la última ventana de eventos, averías por estado y tipo, las propiedades del inventario (solo los nombres), las magnitudes y la facturación de un cuadro y, al final, «Resto de endpoints de lectura»: `/asset/`, `/alarmsetup/` (solo el `GET`), `/metrics/`, `/last-data/`, `/control/{id}` y `/data/{id}` del primer cuadro, de los que solo enseña la forma de la respuesta (claves y nº de elementos, nunca valores: la configuración de alarmas puede llevar destinatarios). Un ✘ en ese bloque se informa pero no hace fallar la verificación (aún no los usa la sincronización); con `/data/{id}` el error de WeLight dice qué parámetros espera. Así quedan probados todos los `GET` del doc salvo `/user/` (excluido) y los de un solo elemento (`/organization/{id}`, `/asset/{id}`, `/alarm/{id}`, `/issue/{id}`). No escribe nada.

Códigos de salida: 0 todo bien · 1 sin configurar o acceso denegado · 2 algún apartado falló.

## Sincronización (fase 2a)

**No activar hasta que SOL-X migre los equipos reales de Níjar**: hoy los 190 cuadros del entorno de integración son ficticios y nunca han comunicado. Mientras tanto se puede ver qué haría con la vista previa, que no guarda nada.

Qué guarda (solo para los cuadros de WeLight que casan por nombre con el inventario):

- **Comunicaciones** (cada hora): en `alumbrado_cuadros.metadatos.welight` el id de WeLight, el equipo UCA, la última comunicación, `en_linea` (comunicó en los últimos `WELIGHT_UMBRAL_COMUNICACION_MIN` minutos) y las alarmas activas. Cada pérdida o recuperación de la comunicación queda en «Registros» (tipo `estado`, aviso/info); la primera lectura no registra nada.
- **Consumo** (cada día a partir de `WELIGHT_HORA_ENERGIA`, hora de Madrid): kWh, kvarh, las 24 horas (23/25 en los cambios de hora) y las horas encendido de ayer, en `alumbrado_energia_diaria` (una fila por cuadro y día; repetir no duplica).
- **Alarmas** (cada 5 min): cada alarma que salta o se resuelve, en «Registros» de Alumbrado (tipo `alarma`, origen `welight`, en español). Críticas: apagado inesperado, fallo de alimentación y fallo de comunicación de la UCA; el resto, aviso; las resueltas, info. Nunca se repite un evento.

No cambia `comunicaciones` ni `estado` de los cuadros en la base de datos: el inventario sigue «sin telemetría» punto a punto (la UCA mide por cuadro, no por luminaria).

## Panel por cuadro (fase 2b)

Se activa **solo** cuando la sincronización está al día (algún cuadro revisado en las últimas 24 h) **y** al menos un cuadro ha comunicado alguna vez (`alumbrado_welight_service.estado_telegestion`). Con los equipos ficticios del entorno de integración (ninguno ha comunicado) o con la sincronización parada más de un día, todo sigue como antes («telegestión pendiente»).

Con la telegestión activa:

- **Vertical**: `/verticales/alumbrado/cuadros` devuelve comunicaciones («en línea» / «sin comunicación»), estado (`operativo`, `alerta` si tiene alarmas, `sin_comunicacion`), alarmas y `ultima_comunicacion` de cada cuadro; el resumen cuenta cuadros online y en alerta con ella (`AlumbradoOverview.telegestion_cuadros`, `cuadros_telegestion`, `cuadros_sin_comunicacion`, `alarmas_cuadros`).
- **Semáforo**: rojo si más del 20 % de los cuadros no comunica, ámbar con algún cuadro sin comunicación o alguna alarma.
- **Recomendaciones**: «Revisar los cuadros de alumbrado sin comunicación o con alarmas» (alta si falla más del 20 %).
- **Vista de Gobierno → Alumbrado**: hero con cuadros en línea y alarmas activas, KPI «Cuadros en línea» (sustituye a «Disponibilidad», que por luminaria sigue sin conocerse), bloque «Alarmas de los cuadros» (últimos 7 días de «Registros»), «Curva de consumo del alumbrado» (kWh por hora del último día, suma de todos los cuadros, horas de encendido medianas y cuadros que más consumen) y la fuente «Telegestión SOL-X (cuadros)» como real.

```bash
# Vista previa (lee la API, calcula y deshace)
docker exec nijar-dti-api python -m nijar_dti.workers.sincronizar_welight            # comunicaciones + energía
docker exec nijar-dti-api python -m nijar_dti.workers.sincronizar_welight --json

# Histórico de consumo desde el contador Ene (1 llamada por cuadro y tramo de 6 días: /metrics/
# admite como mucho 1 semana por consulta; un cuadro que falla se salta y sale en «errores»)
docker exec nijar-dti-api python -m nijar_dti.workers.sincronizar_welight --rellenar 2026-01-01:2026-01-31 --cuadro CM-150

# Activar: en infra/ovh/.env WELIGHT_SINCRONIZAR=true y reiniciar la API; el bucle arranca solo.
# Con la sincronización activa, --aplicar guarda de verdad (p. ej. para rellenar el histórico):
docker exec nijar-dti-api python -m nijar_dti.workers.sincronizar_welight --rellenar 2026-01-01:2026-06-30 --max-llamadas 5000 --aplicar
```

Facturación (real y teórica por día de cada cuadro; 2 llamadas por cuadro y semana). Cada llamada va por separado: si WeLight falla en una (en el entorno de integración, el 21/12/2026, `/theoretical-invoicing/` respondía `HTTP 500`), se guarda lo que haya llegado, un importe vacío no borra el ya guardado y el resultado cuenta los `errores` con ejemplos:

```bash
docker exec nijar-dti-api python -m nijar_dti.workers.sincronizar_welight --facturacion              # últimos 7 días
docker exec nijar-dti-api python -m nijar_dti.workers.sincronizar_welight --facturacion 2026-11-01:2026-11-30 --max-llamadas 2000
```

La especificación no detalla las unidades ni el formato de las marcas de tiempo (`[[ts, importe], …]` en series `daily` y `yearly`): se aceptan segundos o milisegundos y se suman los importes de un mismo día. El verificador muestra lo que devuelven para un cuadro (últimos 7 días) y, en el cruce, si los cuadros que no casan están en `/control/` con otro tipo.

`--eventos` también existe, pero consume la ventana de alarmas: con el bucle en marcha no se usa.

## Consumo real en los paneles

Con `alumbrado_energia_diaria` cargada (bucle diario + `--rellenar`), `services/alumbrado_energia_service.py` alimenta:

- **Histórico mensual** (`metricas_historicas`, `alumbrado.consumo_kwh`, `origen="welight"`): el capturador `alumbrado` usa WeLight antes que Datadis en cada mes con todos sus días (margen de 2). La captura diaria guarda el último mes cerrado; tras un relleno del histórico hay que pasarlo a mano:

  ```bash
  docker exec nijar-dti-api python -m nijar_dti.workers.captura_metricas --desde 2025-01 --dry-run
  docker exec nijar-dti-api python -m nijar_dti.workers.captura_metricas --desde 2025-01
  docker exec nijar-dti-api python -m nijar_dti.workers.captura_metricas --estado
  ```

- **Interanual con cuadros comunes**: el número de cuadros con dato crece (≈145 en 2025, ≈170 en 2026), así que la variación frente al año anterior (Vista de Gobierno, KPIs interanuales) suma solo los cuadros con el mes completo en los dos años.
- **Vista de Gobierno → Alumbrado**: consumo y coste del último mes, comparativa anual y previsión con dato real, «Consumo por núcleo», «Cuadros que más suben frente al año anterior» (≥ 25 % y ≥ 300 kWh más) y «Consumo diario del alumbrado» (30 días). La portada usa el mismo histórico para el gasto eléctrico municipal.
- **Vertical Alumbrado → Consumo energético** (`assets/alumbrado-energia.js`, `GET /verticales/alumbrado/energia` y `/energia/cuadros.csv`): meses, días, curva horaria, núcleos y tabla por cuadro con su interanual. El «Consumo mensual» del resumen del vertical y `AlumbradoOverview.consumo_mes_kwh` (`consumo_fuente="welight"`) pasan a ser el último mes completo real.
- **Recomendaciones de Dirección** (área «Alumbrado público»): cuadros con subida interanual y subida general ≥ 10 % con los cuadros comunes.

## Pendiente con SOL-X

- Clave de API de **solo lectura** para el usuario de la plataforma.
- Qué devuelve la facturación en Níjar (facturas reales por CUPS o estimación desde el consumo medido) y su rango máximo por llamada. En el entorno de integración `/theoretical-invoicing/` responde `HTTP 500` («Sorry, this request could not be processed»).
- Volumen de llamadas (~370/día de media con la fase 2a y la facturación semanal; ~550/día con averías e inventario) y límites definitivos, más los rellenos puntuales del histórico.
- Los 34 cuadros del inventario que no aparecen como PANEL en `/control/` (CM-006, CM-050…CM-077, CM-081, CM-087, CM-126, CM-181, CM-214): en el inventario web de WeLight sí existen, la mayoría con un solo activo, y en CAMPOHERMOSO - CM 036 el cuadro del mapa se llama «CAMPOHERMOSO - CM 051».
- Significado de los códigos de `status` y `type` de las averías.
- Fecha de migración de los equipos de Níjar, interrupciones de la telegestión durante la migración y acceso de producción.
