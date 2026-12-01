/* Service worker del tótem — caché local para zonas de poca cobertura.
 *
 * Los tótems físicos están en zonas con mala señal: cada toque que espera a la
 * red se nota. Este service worker guarda en el propio equipo:
 *
 *  - La aplicación (index.html, CSS, JS, idiomas, logos): se descarga entera al
 *    instalar y se sirve siempre desde el equipo. Arranca aunque no haya red.
 *  - Los contenidos de la API (recursos, eventos, noticias, agenda, servicios,
 *    avisos, tiempo, banderas, publicidad, rutas recomendadas): se responden al
 *    instante con la copia guardada y, a la vez, se piden de nuevo en segundo
 *    plano («stale-while-revalidate»). Si la respuesta nueva es distinta se
 *    guarda y se avisa a la página (mensaje «datos-actualizados»).
 *  - Fotos, teselas del mapa, Leaflet y fuentes: se guardan la primera vez
 *    («cache-first») con un tope de entradas.
 *
 * La página pide «refrescar» cada pocos minutos mientras nadie usa el tótem:
 * se vuelven a descargar los listados guardados, así casi ningún toque
 * necesita red. Con «comprobar-version» se mira si hay una versión nueva de la
 * aplicación; si la hay se descarga entera en segundo plano y se avisa con
 * «nueva-version» para que la página se recargue cuando esté en reposo.
 *
 * No intercepta peticiones POST (chatbot, voz, rutas, métricas): van siempre a
 * la red y la página ya resuelve su fallo (respuestas locales del asistente,
 * reintento de la telemetría).
 */

const VERSION = "2026-12-01.1";
const PREFIJO = "totem-";
const CACHE_APP = `${PREFIJO}app-${VERSION}`;
const CACHE_DATOS = `${PREFIJO}datos-v1`;
const CACHE_IMAGENES = `${PREFIJO}imagenes-v1`;
const CACHE_MAPA = `${PREFIJO}mapa-v1`;
const CACHE_LIBS = `${PREFIJO}libs-v1`;
const CACHES_EN_USO = [CACHE_APP, CACHE_DATOS, CACHE_IMAGENES, CACHE_MAPA, CACHE_LIBS];

/* Tope de entradas por caché (se borran las más antiguas). */
const LIMITES = { [CACHE_DATOS]: 800, [CACHE_IMAGENES]: 400, [CACHE_MAPA]: 1500, [CACHE_LIBS]: 80 };

/* Contenidos públicos de la API que el tótem puede mostrar sin red. */
const RUTAS_DATOS = /\/api\/v1\/(tourism\/|noticias(\/|$)|cms\/publico\/|gemelo\/(meteo|playas\/)|publicidad\/publico\/totem|rutas\/recomendaciones)/;
/* Listados y datos de portada: se refrescan en segundo plano. Las fichas de
   detalle (/tourism/resources/123, /noticias/<slug>) solo cuando se abren. */
const ES_DETALLE = /\/api\/v1\/(tourism\/(resources|events|services)|noticias)\/(?!agenda$)[^/?]+$/;
/* Parámetros con la hora actual: no forman parte de la clave de la caché. */
const PARAMETROS_HORA = ["desde"];

const HOSTS_LIBS = ["unpkg.com", "fonts.googleapis.com", "fonts.gstatic.com"];
const HOST_TESELAS = "tile.openstreetmap.org";
const LIBS_PRECARGA = [
  "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css",
  "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js",
];

const NO_REPETIR_MS = 60 * 1000;             /* no se vuelve a pedir lo recién pedido */
const REFRESCO_LISTADOS_MS = 4 * 60 * 1000;  /* antigüedad a partir de la que se refresca */
const CADUCIDAD_DATOS_MS = 30 * 24 * 3600 * 1000; /* sin usar en 30 días: se borra */
const COMPROBAR_VERSION_MS = 60 * 60 * 1000;
const TIEMPO_RED_MS = 20 * 1000;
const MAX_RECURSOS_APP = 200;

const ALCANCE = new URL(self.registration.scope);
const INDICE = ALCANCE.href;   /* …/totem/ */

// ------------------------------------------------------------------ utilidades
function conTiempo(promesa, ms = TIEMPO_RED_MS) {
  let t;
  return Promise.race([
    promesa,
    new Promise((_, rechazar) => { t = setTimeout(() => rechazar(new Error("tiempo agotado")), ms); }),
  ]).finally(() => clearTimeout(t));
}

function red(url, opciones = {}) {
  return conTiempo(fetch(url, { cache: "no-store", ...opciones }));
}

async function avisar(mensaje) {
  const ventanas = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  ventanas.forEach((c) => c.postMessage(mensaje));
}

async function recortar(nombre) {
  const limite = LIMITES[nombre];
  if (!limite) return;
  const cache = await caches.open(nombre);
  const claves = await cache.keys();
  const sobran = claves.length - limite;
  for (let i = 0; i < sobran; i++) await cache.delete(claves[i]);  /* las más antiguas primero */
}

let escrituras = 0;
async function guardar(nombre, clave, respuesta) {
  try {
    const cache = await caches.open(nombre);
    await cache.put(clave, respuesta);
    if (++escrituras % 25 === 0) await recortar(nombre);
  } catch { /* cuota llena u otro fallo: se sirve igualmente, sin guardar */ }
}

// ---------------------------------------------------------- aplicación (shell)
const REF_HTML = /\b(?:src|href)\s*=\s*["']([^"'#]+)["']/g;
const REF_JS = [/\bimport\s*(?:[\w*{}\s,$]+\bfrom\s*)?["']([^"']+)["']/g, /\bimport\(\s*["']([^"']+)["']\s*\)/g];
const REF_CSS = [/url\(\s*["']?([^"')]+?)["']?\s*\)/g, /@import\s+["']([^"']+)["']/g];
/* Imágenes que el JS asigna al documento («../shared/tiles/playas.jpg»). */
const REF_IMG_JS = /["'](\.{1,2}\/[^"'\s]+\.(?:jpe?g|png|svg|webp|gif))["']/g;

function propias(url) {
  return url.origin === ALCANCE.origin;
}

function extraer(texto, patrones, base, soloRelativas = false) {
  const urls = [];
  for (const patron of [].concat(patrones)) {
    for (const m of texto.matchAll(patron)) {
      const ref = m[1].trim();
      if (!ref || /^(data|blob|mailto|tel|javascript):/i.test(ref)) continue;
      if (soloRelativas && !/^\.{0,2}\//.test(ref)) continue;
      try { urls.push(new URL(ref, base)); } catch { /* referencia rota */ }
    }
  }
  return urls;
}

/* Descarga index.html y todo lo que referencia (CSS, módulos JS y sus imports,
 * imágenes de los CSS y del HTML). Si falta algo obligatorio (HTML, CSS o JS)
 * lanza un error y no se toca la versión guardada. */
async function descargarApp(htmlIndice, respuestaIndice) {
  const obtenidas = new Map([[INDICE, respuestaIndice]]);
  const opcionales = new Set();
  const pendientes = [];
  const encolar = (url, opcional) => {
    if (!propias(url)) return;
    url.hash = "";
    const href = url.href;
    if (href === INDICE || obtenidas.has(href) || pendientes.some((p) => p.href === href)) return;
    if (opcional) opcionales.add(href);
    pendientes.push(url);
  };
  extraer(htmlIndice, REF_HTML, INDICE).forEach((u) => encolar(u, !/\.(m?js|css)$/i.test(u.pathname)));
  while (pendientes.length) {
    const url = pendientes.shift();
    const opcional = opcionales.has(url.href);
    if (obtenidas.size > MAX_RECURSOS_APP) {
      if (opcional) continue;
      throw new Error("demasiados recursos");
    }
    let res;
    try {
      res = await red(url.href);
    } catch (err) {
      if (opcional) continue;
      throw err;
    }
    if (!res.ok) {
      if (opcional) continue;
      throw new Error(`HTTP ${res.status} en ${url.pathname}`);
    }
    obtenidas.set(url.href, res);
    if (/\.m?js$/i.test(url.pathname)) {
      const texto = await res.clone().text();
      /* Solo imports relativos con extensión .js: evita falsos positivos en código minificado */
      extraer(texto, REF_JS, url, true)
        .filter((u) => /\.m?js$/i.test(u.pathname))
        .forEach((u) => encolar(u, false));
      extraer(texto, REF_IMG_JS, INDICE).forEach((u) => encolar(u, true));
    } else if (/\.css$/i.test(url.pathname)) {
      extraer(await res.clone().text(), REF_CSS, url).forEach((u) => encolar(u, true));
    }
  }
  return obtenidas;
}

/* Guarda la aplicación descargada en la caché y borra lo que ya no usa.
 * index.html va lo último: nunca apunta a recursos que no estén guardados. */
async function instalarApp(cache, obtenidas) {
  for (const [href, res] of obtenidas) if (href !== INDICE) await cache.put(href, res);
  await cache.put(INDICE, obtenidas.get(INDICE));
  for (const peticion of await cache.keys()) {
    if (!obtenidas.has(peticion.url)) await cache.delete(peticion);
  }
}

async function precargarLibs() {
  const cache = await caches.open(CACHE_LIBS);
  for (const url of LIBS_PRECARGA) {
    try {
      if (await cache.match(url)) continue;
      const res = await red(url, { mode: "cors" });
      if (res.ok) await cache.put(url, res);
    } catch { /* sin red: se guardará cuando se use */ }
  }
}

/* Fuentes de Google que pide index.html (la primera visita no pasa por aquí). */
async function precargarFuentes(htmlIndice) {
  const cache = await caches.open(CACHE_LIBS);
  const hojas = extraer(htmlIndice, REF_HTML, INDICE).filter((u) => u.hostname === "fonts.googleapis.com");
  for (const hoja of hojas) {
    try {
      let res = await cache.match(hoja.href);
      if (!res) {
        res = await red(hoja.href, { mode: "cors" });
        if (!res.ok) continue;
        await cache.put(hoja.href, res.clone());
      }
      const ficheros = extraer(await res.text(), REF_CSS, hoja).filter((u) => u.hostname === "fonts.gstatic.com");
      for (const f of ficheros.slice(0, 40)) {
        if (await cache.match(f.href)) continue;
        const fr = await red(f.href, { mode: "cors" });
        if (fr.ok) await cache.put(f.href, fr);
      }
    } catch { /* se guardarán cuando se usen */ }
  }
}

self.addEventListener("install", (evento) => {
  evento.waitUntil((async () => {
    const res = await red(INDICE);
    if (!res.ok) throw new Error(`index.html: HTTP ${res.status}`);
    const html = await res.clone().text();
    const obtenidas = await descargarApp(html, res);
    await instalarApp(await caches.open(CACHE_APP), obtenidas);
    await Promise.all([precargarLibs(), precargarFuentes(html)]);
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (evento) => {
  evento.waitUntil((async () => {
    let habiaOtraVersion = false;
    for (const nombre of await caches.keys()) {
      if (!nombre.startsWith(PREFIJO) || CACHES_EN_USO.includes(nombre)) continue;
      if (nombre.startsWith(`${PREFIJO}app-`)) habiaOtraVersion = true;
      await caches.delete(nombre);
    }
    await self.clients.claim();
    if (habiaOtraVersion) await avisar({ tipo: "nueva-version" });
  })());
});

/* ¿Hay una versión nueva de index.html o de alguno de sus recursos? Pide cada
 * fichero condicionado a su ETag y fecha (304 sin cuerpo si no ha cambiado) y,
 * si algo cambia, descarga la aplicación entera antes de sustituir la guardada. */
let comprobacion = null;
let ultimaComprobacion = 0;
function comprobarVersion(forzar = false) {
  if (comprobacion) return comprobacion;
  if (!forzar && Date.now() - ultimaComprobacion < COMPROBAR_VERSION_MS) return Promise.resolve(false);
  comprobacion = (async () => {
    try {
      const cache = await caches.open(CACHE_APP);
      let cambiada = false;
      for (const peticion of await cache.keys()) {
        const guardada = await cache.match(peticion);
        const condiciones = {};
        const etag = guardada && guardada.headers.get("etag");
        const fecha = guardada && guardada.headers.get("last-modified");
        if (etag) condiciones["If-None-Match"] = etag;
        if (fecha) condiciones["If-Modified-Since"] = fecha;
        const res = await red(peticion.url, { headers: condiciones });
        if (res.status === 304) continue;
        if (res.status >= 500) return false;   /* servidor caído: se comprueba más tarde */
        if (!res.ok) { cambiada = true; break; }   /* ya no existe: la aplicación ha cambiado */
        const [nuevo, viejo] = await Promise.all([res.arrayBuffer(), guardada ? guardada.arrayBuffer() : null]);
        if (!viejo || !iguales(nuevo, viejo)) { cambiada = true; break; }
        /* Mismo contenido con otra fecha (p. ej. tras un despliegue): se guardan las
           cabeceras nuevas para que la próxima comprobación sea un 304. */
        await cache.put(peticion, new Response(nuevo, { status: res.status, statusText: res.statusText, headers: res.headers }));
      }
      if (!cambiada) return false;
      const res = await red(INDICE);
      if (!res.ok) return false;
      const obtenidas = await descargarApp(await res.clone().text(), res);
      await instalarApp(cache, obtenidas);
      await avisar({ tipo: "nueva-version" });
      return true;
    } catch {
      return false;   /* sin red o descarga a medias: se mantiene la versión guardada */
    } finally {
      ultimaComprobacion = Date.now();
      comprobacion = null;
    }
  })();
  return comprobacion;
}

function iguales(a, b) {
  if (a.byteLength !== b.byteLength) return false;
  const x = new Uint8Array(a), y = new Uint8Array(b);
  for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return false;
  return true;
}

function sinConexion() {
  const html = `<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Níjar</title><body style="font-family:sans-serif;display:grid;place-items:center;height:100vh;margin:0;background:#0E3A78;color:#fff;text-align:center">
<div><h1>Conectando…</h1><p>El punto de información se está poniendo en marcha.</p></div>
<script>setTimeout(() => location.reload(), 30000)</script></body></html>`;
  return new Response(html, { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } });
}

async function navegacion(evento) {
  const cache = await caches.open(CACHE_APP);
  const guardada = await cache.match(INDICE);
  if (guardada) {
    evento.waitUntil(comprobarVersion());
    return guardada;
  }
  try {
    const res = await red(evento.request.url);
    if (res.ok) await cache.put(INDICE, res.clone());
    return res;
  } catch {
    return sinConexion();
  }
}

async function recursoApp(peticion) {
  const cache = await caches.open(CACHE_APP);
  const guardada = await cache.match(peticion, { ignoreVary: true });
  if (guardada) return guardada;
  try {
    const res = await red(peticion);
    if (res.ok) await cache.put(peticion, res.clone());
    return res;
  } catch (err) {
    /* Otra versión del mismo fichero (cambió el ?v=) mejor que nada */
    const parecida = await cache.match(peticion, { ignoreSearch: true, ignoreVary: true });
    if (parecida) return parecida;
    throw err;
  }
}

async function primeroCache(peticion, nombre) {
  const guardada = await caches.match(peticion, { ignoreVary: true });
  if (guardada) return guardada;
  const res = await red(peticion);
  if (res.ok || res.type === "opaque") await guardar(nombre, peticion, res.clone());
  return res;
}

// ------------------------------------------------------------- datos de la API
function claveDatos(url) {
  const u = new URL(url);
  PARAMETROS_HORA.forEach((p) => u.searchParams.delete(p));
  u.hash = "";
  return u.href;
}

/* URL con la que se vuelve a pedir una clave: los parámetros de hora, al día. */
function urlRefresco(respuesta, clave) {
  const original = respuesta.headers.get("x-totem-url") || clave;
  const u = new URL(original);
  PARAMETROS_HORA.forEach((p) => { if (u.searchParams.has(p)) u.searchParams.set(p, new Date().toISOString()); });
  return u.href;
}

function fechaGuardado(respuesta) {
  return Number(respuesta && respuesta.headers.get("x-totem-guardado")) || 0;
}

const enCurso = new Map();
/* Pide la URL a la red y actualiza la caché. Devuelve la respuesta de red (o
 * null si se acaba de pedir). Avisa a la página si el contenido ha cambiado. */
function revalidar(url, clave) {
  if (enCurso.has(clave)) return enCurso.get(clave);
  const tarea = (async () => {
    const cache = await caches.open(CACHE_DATOS);
    const previa = await cache.match(clave, { ignoreVary: true });
    if (previa && Date.now() - fechaGuardado(previa) < NO_REPETIR_MS) return null;
    const res = await red(url, { credentials: "same-origin" });
    if (res.status === 404 || res.status === 410) {
      await cache.delete(clave);   /* despublicado: no se sigue mostrando */
      return res;
    }
    const tipo = res.headers.get("content-type") || "";
    if (!res.ok || !tipo.includes("json")) return res;
    const cuerpo = await res.text();
    const cabeceras = new Headers(res.headers);
    cabeceras.set("x-totem-guardado", String(Date.now()));
    cabeceras.set("x-totem-url", url);
    const opciones = { status: res.status, statusText: res.statusText, headers: cabeceras };
    await guardar(CACHE_DATOS, clave, new Response(cuerpo, opciones));
    if (previa && (await previa.text()) !== cuerpo) await avisar({ tipo: "datos-actualizados", url: clave });
    return new Response(cuerpo, opciones);
  })().finally(() => enCurso.delete(clave));
  enCurso.set(clave, tarea);
  return tarea;
}

function sinDatos() {
  return new Response(JSON.stringify({ detail: "Sin conexión y sin copia guardada" }), {
    status: 503,
    headers: { "Content-Type": "application/json" },
  });
}

async function datos(evento) {
  const url = evento.request.url;
  const clave = claveDatos(url);
  const cache = await caches.open(CACHE_DATOS);
  const guardada = await cache.match(clave, { ignoreVary: true });
  const tarea = revalidar(url, clave);
  if (guardada) {
    evento.waitUntil(tarea.catch(() => null));
    return guardada;
  }
  try {
    const res = await tarea;
    if (res) return res;
    const otra = await cache.match(clave, { ignoreVary: true });
    return otra || sinDatos();
  } catch {
    return sinDatos();
  }
}

/* Refresca los listados guardados (mientras el tótem está en reposo). */
let refresco = null;
let otroRefresco = false;
function refrescarTodo() {
  if (refresco) {
    /* Pedido a mitad de otro: se repite al terminar (la lista era la de antes). */
    otroRefresco = true;
    return refresco;
  }
  otroRefresco = false;
  refresco = (async () => {
    const cache = await caches.open(CACHE_DATOS);
    const ahora = Date.now();
    const tareas = [];
    for (const peticion of await cache.keys()) {
      const guardada = await cache.match(peticion);
      const edad = ahora - fechaGuardado(guardada);
      if (edad > CADUCIDAD_DATOS_MS) { await cache.delete(peticion); continue; }
      if (ES_DETALLE.test(new URL(peticion.url).pathname.replace(/\/$/, ""))) continue;
      if (edad < REFRESCO_LISTADOS_MS) continue;
      tareas.push([urlRefresco(guardada, peticion.url), peticion.url]);
    }
    /* De tres en tres para no saturar una conexión lenta. Si fallan todas las de
       una tanda (sin red), se deja para el siguiente refresco; un endpoint lento
       o caído no detiene el resto. */
    let sinRed = false;
    for (let i = 0; i < tareas.length && !sinRed; i += 3) {
      const tanda = tareas.slice(i, i + 3);
      const fallos = await Promise.all(tanda.map(([url, clave]) =>
        revalidar(url, clave).then(() => 0, () => 1)));
      sinRed = fallos.reduce((x, y) => x + y, 0) === tanda.length;
    }
    await recortar(CACHE_DATOS);
    return { pedidos: tareas.length, sinRed };
  })().finally(() => { refresco = null; });
  return refresco.then(async (r) => (otroRefresco && !r.sinRed ? refrescarTodo() : r));
}

// ------------------------------------------------------------------- enrutado
self.addEventListener("fetch", (evento) => {
  const peticion = evento.request;
  if (peticion.method !== "GET") return;
  const url = new URL(peticion.url);

  if (peticion.mode === "navigate") {
    const esIndice = propias(url) && (url.pathname === ALCANCE.pathname || url.pathname === `${ALCANCE.pathname}index.html`);
    if (esIndice) evento.respondWith(navegacion(evento));
    return;
  }
  if (RUTAS_DATOS.test(url.pathname)) {
    evento.respondWith(datos(evento));
    return;
  }
  if (url.hostname === HOST_TESELAS) {
    evento.respondWith(primeroCache(peticion, CACHE_MAPA));
    return;
  }
  if (HOSTS_LIBS.includes(url.hostname)) {
    evento.respondWith(primeroCache(peticion, CACHE_LIBS));
    return;
  }
  if (propias(url)) {
    if (url.pathname.startsWith("/api/") || !(url.pathname.startsWith(ALCANCE.pathname) || url.pathname.startsWith("/shared/"))) return;
    if (url.pathname === `${ALCANCE.pathname}sw.js`) return;
    evento.respondWith(peticion.destination === "image" ? primeroCache(peticion, CACHE_IMAGENES) : recursoApp(peticion));
    return;
  }
  if (peticion.destination === "image") evento.respondWith(primeroCache(peticion, CACHE_IMAGENES));
});

self.addEventListener("message", (evento) => {
  const tipo = evento.data && evento.data.tipo;
  if (tipo === "refrescar") evento.waitUntil(refrescarTodo().catch(() => null));
  else if (tipo === "comprobar-version") evento.waitUntil(comprobarVersion(true));
});
