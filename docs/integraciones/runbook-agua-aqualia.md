# Runbook · Telecontrol del agua (Aqualia) y entorno de pruebas

Aqualia envía desde su SCADA el catálogo de puntos y las lecturas a
`/api/v1/agua/telecontrol/*` (especificación para ellos:
[api-agua-telecontrol.md](api-agua-telecontrol.md)). Se guardan en
`agua_puntos` y `agua_lecturas` (migración `023`).

- Código: `services/agua_telecontrol_service.py`, `api/v1/agua_telecontrol.py`.
- Seguridad: clave `X-API-Key` (≥ 32 caracteres, comparada en tiempo constante)
  + filtro de IP (`AGUA_TELECONTROL_IPS`). La IP real se toma del último valor de
  `X-Forwarded-For` solo si la conexión viene de la red interna (Caddy). Caddy
  sustituye esa cabecera, así que no se puede falsear desde fuera.
- Los registros solo guardan recuentos e IP, nunca valores ni la clave.

## Entorno de pruebas (`pruebas.nijar.digittal.es`)

Servicio `api-pruebas` del `docker-compose.prod.yml` (perfil `pruebas`): misma
imagen que producción, **base de datos `nijar_pruebas`** y Redis db 1, todos los
bucles en segundo plano apagados y sin seeds. Caddy solo lo sirve a las IP de
`PRUEBAS_IPS` (al resto, 403) con `X-Robots-Tag: noindex`.

### Puesta en marcha (una vez)

1. **DNS**: registro `A` `pruebas.nijar.digittal.es` → `51.178.141.221` (el VPS).
   Comprobar: `dig +short pruebas.nijar.digittal.es`.
2. En el VPS (`infra/ovh`), `git pull`.
3. Base de datos de pruebas:
   ```bash
   docker exec nijar-dti-db psql -U nijar -d nijar_dti -c "CREATE DATABASE nijar_pruebas;"
   ```
4. Configuración de pruebas:
   ```bash
   cp .env.pruebas.example .env.pruebas && chmod 600 .env.pruebas
   python3 -c "import secrets;print(secrets.token_urlsafe(48))"   # SECRET_KEY
   python3 -c "import secrets;print(secrets.token_urlsafe(48))"   # AGUA_TELECONTROL_CLAVE
   ```
   Rellenar `SECRET_KEY`, la contraseña de `DATABASE_URL` (la misma de
   `POSTGRES_PASSWORD` del `.env`) y `AGUA_TELECONTROL_CLAVE`.
5. En `.env` (producción) añadir:
   ```
   COMPOSE_PROFILES=pruebas
   DOMINIO_PRUEBAS=pruebas.nijar.digittal.es
   PRUEBAS_IPS=20.76.12.63          # + la IP de la oficina si se quiere probar (separadas por espacio)
   AGUA_TELECONTROL_CLAVE=<otra clave distinta, generada igual>
   AGUA_TELECONTROL_IPS=20.76.12.63
   ```
6. `docker compose -f docker-compose.prod.yml up -d --build`
   (`api-pruebas` aplica las migraciones en `nijar_pruebas`; Caddy pide el
   certificado de `pruebas.` al arrancar y lo reintenta solo si el DNS aún no apunta).
7. Comprobar desde el VPS:
   ```bash
   docker compose -f docker-compose.prod.yml ps api-pruebas
   docker logs --tail 30 nijar-dti-api-pruebas
   curl -sI https://pruebas.nijar.digittal.es/api/v1/health   # 403 «Acceso restringido» si tu IP no está en PRUEBAS_IPS
   ```
   Para probar de verdad, añadir temporalmente la IP de la oficina a
   `PRUEBAS_IPS` **y** a `AGUA_TELECONTROL_IPS` de `.env.pruebas`, reiniciar
   (`up -d`) y llamar a `/api/v1/agua/telecontrol/estado` con la clave.
8. Entregar a Aqualia la clave de **pruebas** por canal seguro (gestor de
   contraseñas compartido, enlace de un solo uso o teléfono), nunca por correo.
   La de producción, solo cuando validen las pruebas.

### Operación

- Ver lo recibido: `GET /api/v1/agua/telecontrol/estado` o en BD
  `SELECT punto_codigo, variable, count(*), max(momento) FROM agua_lecturas GROUP BY 1,2;`
- Rotar la clave: cambiarla en `.env.pruebas` o `.env`, `up -d` y comunicarla.
- Añadir IP de Aqualia: `AGUA_TELECONTROL_IPS` (y `PRUEBAS_IPS` para pruebas).
- Vaciar pruebas: `docker exec nijar-dti-db psql -U nijar -d nijar_pruebas -c "TRUNCATE agua_lecturas, agua_puntos;"`
- Apagar pruebas: quitar `COMPOSE_PROFILES=pruebas` y
  `docker compose -f docker-compose.prod.yml stop api-pruebas`.

## Pendiente

Con los puntos y señales reales (reunión del 18/12/2026), conectar
`agua_lecturas` a la vertical Agua (sectores, depósitos, alarmas, panel de
Dirección) en lugar de los datos de demo y marcar FD de agua como operativa.
