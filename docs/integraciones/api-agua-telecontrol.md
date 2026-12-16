# API de recepción del telecontrol del agua · Especificación para el emisor

Plataforma DTI · Ayuntamiento de Níjar · versión 1.0 (diciembre 2026)

El telecontrol (SCADA) de Aqualia **envía** a la plataforma municipal el catálogo
de puntos y las lecturas de sus señales. Es una API REST sobre HTTPS con cuerpo
JSON (UTF-8). La plataforma no consulta el SCADA: solo recibe.

## 1. Entornos

| Entorno | URL base | Uso |
|---|---|---|
| **Pruebas** | `https://pruebas.nijar.digittal.es/api/v1/agua/telecontrol` | Desarrollo y validación. Base de datos separada; se puede vaciar en cualquier momento. |
| **Producción** | `https://nijar.digittal.es/api/v1/agua/telecontrol` | Datos reales, una vez validadas las pruebas. |

Cada entorno tiene **su propia clave**. La respuesta de cada llamada indica el
entorno (`"entorno": "pruebas"` o `"produccion"`) para evitar confusiones.

## 2. Seguridad

- **Solo HTTPS** (TLS 1.2 o superior, certificado público de Let's Encrypt).
- **Clave de acceso** en la cabecera `X-API-Key` en todas las llamadas. Se
  entrega por un canal seguro (nunca por correo) y se puede rotar a petición.
- **Filtro de IP de origen**: solo se aceptan peticiones desde las IP
  comunicadas por Aqualia (hoy `20.76.12.63`). El entorno de pruebas tampoco es
  visible desde otras IP.
- Cabeceras obligatorias: `Content-Type: application/json` y `X-API-Key`.

## 3. Operaciones

| Método | Ruta | Para qué |
|---|---|---|
| `GET` | `/estado` | Comprobar clave, IP y lo recibido hasta ahora |
| `PUT` | `/puntos` | Alta o actualización del catálogo de puntos (hasta 2.000 por envío) |
| `POST` | `/lecturas` | Envío de lecturas (hasta 5.000 por envío) |

### 3.1 `GET /estado`

```bash
curl -s https://pruebas.nijar.digittal.es/api/v1/agua/telecontrol/estado \
  -H "X-API-Key: <clave>"
```

```json
{
  "entorno": "pruebas",
  "ip_origen": "20.76.12.63",
  "puntos": 42,
  "senales": 180,
  "lecturas": 125000,
  "ultima_lectura": "2026-12-18T09:45:00+00:00",
  "ultima_recepcion": "2026-12-18T09:46:12.481000+00:00"
}
```

`senales` = combinaciones distintas de punto y variable recibidas;
`ultima_lectura` = el `momento` más reciente; `ultima_recepcion` = cuándo llegó
el último dato.

### 3.2 `PUT /puntos` — catálogo

Se envía al empezar y cada vez que cambie (altas, nombres, coordenadas). Cada
punto se identifica por su `codigo`: si ya existe se actualiza, si no se da de
alta. Un punto que no se envía **no** se borra.

```json
{
  "puntos": [
    {
      "codigo": "DEP-CAMPOHERMOSO-01",
      "nombre": "Depósito de Campohermoso",
      "tipo": "deposito",
      "latitud": 36.9358,
      "longitud": -2.1271,
      "variables": [
        {"variable": "nivel", "unidad": "m"},
        {"variable": "caudal_salida", "unidad": "m3/h"},
        "cloro_libre"
      ],
      "metadatos": {"capacidad_m3": 2500, "sector": "SEC-03"}
    }
  ]
}
```

| Campo | Obligatorio | Formato |
|---|---|---|
| `codigo` | Sí | Código del punto en el SCADA. 1–80 caracteres: letras, dígitos y `. _ - : /` (empieza por letra o dígito). Es la clave de las lecturas. |
| `nombre` | No | Texto, máx. 200 |
| `tipo` | No | `deposito`, `sector`, `bombeo`, `captacion`, `pozo`, `etap`, `edar`, `red`, `contador` u `otro` (cualquier otro valor se guarda como `otro`) |
| `latitud`, `longitud` | No (juntas) | WGS84, grados decimales |
| `variables` | No | Lista de señales del punto: texto o `{variable, unidad}`. Máx. 100 |
| `metadatos` | No | Objeto JSON libre, máx. 4.096 caracteres |

Respuesta:

```json
{
  "entorno": "pruebas",
  "recibidos": 1, "validos": 1,
  "insertados": 1, "actualizados": 0, "sin_cambios": 0,
  "rechazados": 0, "rechazos": []
}
```

### 3.3 `POST /lecturas` — lecturas

Recomendado: un envío cada **15 minutos** con todas las lecturas del periodo.
También se admite el envío lectura a lectura y la carga del **histórico** en
lotes de hasta 5.000.

```json
{
  "lecturas": [
    {
      "punto": "DEP-CAMPOHERMOSO-01",
      "variable": "nivel",
      "valor": 3.42,
      "unidad": "m",
      "momento": "2026-12-18T09:45:00Z",
      "calidad": "ok"
    },
    {
      "punto": "DEP-CAMPOHERMOSO-01",
      "variable": "caudal_salida",
      "valor": 85.1,
      "unidad": "m3/h",
      "momento": "2026-12-18T10:45:00+01:00"
    }
  ]
}
```

| Campo | Obligatorio | Formato |
|---|---|---|
| `punto` | Sí | `codigo` del punto (mismo formato que en el catálogo) |
| `variable` | Sí | Nombre de la señal: minúsculas, dígitos y `_`, máx. 40 (`"Caudal salida"` se normaliza a `caudal_salida`) |
| `valor` | Sí | Número (también se acepta texto numérico con coma: `"12,5"`). No se admiten `null`, `NaN` ni booleanos |
| `momento` | Sí | Instante de la medida en **ISO 8601 con zona horaria** (`Z` o `+01:00`). Se guarda en UTC. Desde el año 2000 y como mucho 24 h en el futuro |
| `unidad` | No | Texto, máx. 20 (`m`, `m3/h`, `bar`, `mg/l`, `%`, `NTU`, `µS/cm`…) |
| `calidad` | No | Texto, máx. 20 (por ejemplo, la calidad del dato en el SCADA: `ok`, `dudoso`, `fallo`) |

Respuesta (`200`):

```json
{
  "entorno": "pruebas",
  "recibidas": 3,
  "validas": 2,
  "insertadas": 1,
  "actualizadas": 1,
  "sin_cambios": 0,
  "rechazadas": 1,
  "rechazos": [{"indice": 2, "motivo": "«momento» debe llevar zona horaria (p. ej. Z o +01:00)"}],
  "puntos_sin_catalogo": ["SEC-NUEVO"]
}
```

- **Lote parcial**: las lecturas correctas se guardan aunque otras del mismo
  envío fallen. Las rechazadas vuelven con su posición en la lista (`indice`,
  desde 0) y el motivo (se detallan las 100 primeras).
- **Reenvíos sin duplicados**: la clave de una lectura es `punto` + `variable` +
  `momento`. Reenviar la misma lectura no la duplica (`sin_cambios`); si cambia
  el valor, se corrige (`actualizadas`). Ante un fallo de red o un `5xx`, basta
  con **reenviar el lote completo**.
- `puntos_sin_catalogo`: códigos con lecturas que aún no se han dado de alta en
  `PUT /puntos`. Las lecturas se guardan igualmente.

## 4. Errores

Cuerpo de error común: `{"code": "...", "message": "...", "details": null}`.

| HTTP | `code` | Causa | Qué hacer |
|---|---|---|---|
| `401` | `UNAUTHORIZED` | Falta `X-API-Key` o no es la de ese entorno | Revisar la clave |
| `403` | `FORBIDDEN` | IP de origen no autorizada (el mensaje indica la IP vista) | Avisar para añadir la IP |
| `413` | `PAYLOAD_TOO_LARGE` | Más de 5.000 lecturas o 2.000 puntos en un envío | Partir el lote |
| `422` | `VALIDATION_ERROR` | El cuerpo no es JSON o no trae la lista `lecturas`/`puntos` (o viene vacía) | Corregir el formato |
| `503` | `SERVICE_UNAVAILABLE` | Recepción no activada en ese entorno | Avisar al Ayuntamiento |
| `5xx` | — | Error temporal | Reintentar el mismo lote con espera creciente (1, 2, 5, 10 min…) |

Los errores de una lectura concreta **no** devuelven error HTTP: el envío
responde `200` con el detalle en `rechazos`.

## 5. Plan de pruebas propuesto

1. `GET /estado` en pruebas → `200` con `"entorno": "pruebas"` y la IP de origen.
2. `PUT /puntos` con el catálogo completo.
3. `POST /lecturas` con un ciclo de 15 minutos; revisar `rechazos` y
   `puntos_sin_catalogo`.
4. Reenviar el mismo lote → todo `sin_cambios`.
5. Carga de unos días de histórico en lotes de 5.000.
6. Unos días de envío continuo cada 15 minutos.
7. Con todo correcto, paso a producción con su clave propia.

## 6. Puntos a cerrar en la reunión

- Lista de puntos (depósitos, sectores, bombeos, captaciones…) con código,
  nombre, tipo y coordenadas.
- Señales por punto y sus unidades (nivel, caudal, presión, cloro, turbidez,
  consumo eléctrico de bombeos, alarmas…).
- Frecuencia definitiva y si el envío es por lotes o lectura a lectura.
- Alcance y fechas del histórico.
- Valores de `calidad` que maneja el SCADA.
- IP de origen definitivas y contacto técnico para incidencias.
