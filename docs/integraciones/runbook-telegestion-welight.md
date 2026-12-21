# Runbook · Telegestión del alumbrado WeLight (SOL-X) · API v4

Integración de **solo lectura** con la plataforma WeLight de SOL-X, que telegestiona los cuadros de mando del alumbrado de Níjar (dispositivos UCA). Complementa el [inventario de alumbrado](runbook-inventario-alumbrado-welight.md), que ya está cargado desde el Excel de WeLight.

## Estado

| Fase | Qué incluye | Estado |
|---|---|---|
| 1 · Acceso y verificación | Conector de solo lectura (`connectors/welight.py`), `services/welight_service.py` y verificador `python -m nijar_dti.workers.verificar_welight` | ✅ (sobre el entorno de integración de SOL-X) |
| 2 · Sincronización | Comunicaciones de cada cuadro, consumo diario por cuadro, alarmas en «Registros» y averías; telemetría activa en la vertical y en la Vista de Gobierno | ⏳ cuando SOL-X migre los equipos de Níjar a la nueva plataforma |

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

`/alarms/events/` entrega cada evento **una sola vez** por ventana: si un proceso lo consulta, otro no los volverá a ver. Por eso la fase 2 lo combinará con un repaso de `/alarm/`.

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

Hace ~10 llamadas y muestra: organización, comunicaciones (última hora, 24 h, más antiguas, nunca), cruce con nuestros cuadros por nombre (`metadatos.nombre_welight`), energía de ayer, tipos de alarma, alarmas activas, la última ventana de eventos, averías por estado y tipo, las propiedades del inventario (solo los nombres) y las magnitudes de un cuadro. No escribe nada.

Códigos de salida: 0 todo bien · 1 sin configurar o acceso denegado · 2 algún apartado falló.

## Pendiente con SOL-X

- Clave de API de **solo lectura** para el usuario de la plataforma.
- Volumen de llamadas (~500/día) y límites definitivos.
- Significado de los códigos de `status` y `type` de las averías.
- Fecha de migración de los equipos de Níjar, interrupciones de la telegestión durante la migración y acceso de producción.
