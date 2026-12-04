/**
 * Gemelo digital del destino — Fase 1.
 *
 * Dos vistas nuevas en la consola DTI:
 *  - «Gemelo vivo (2D)»: mapa único en tiempo real con TODOS los activos
 *    georreferenciados de la plataforma (recursos turísticos, sensores IoT,
 *    cuadros de alumbrado, contenedores, puntos de movilidad y cámaras),
 *    coloreados por estado, con capas conmutables y refresco automático.
 *  - «Vista 3D del territorio»: MapLibre GL con relieve real (DEM terrarium
 *    de AWS Open Data) e imagen satélite, con los activos superpuestos.
 *    Sin claves ni licencias: todo son fuentes abiertas.
 *
 * El Gemelo vivo 2D admite además cartografía oficial por capas WMS (OGC):
 * ortofoto PNOA del IGN como capa base y parcelario del Catastro como
 * superposición conmutable — patrón equivalente al de un geoportal municipal
 * de urbanismo. Ver la constante WMS más abajo. Además, selector de periodo con
 * las ortofotos históricas del IGN (PNOA histórico) y de la Junta de Andalucía (REDIAM e IECA)
 * y cortina para comparar dos
 * periodos (instalarOrtofotos).
 */

import { invalidateCache, api, fetchAuth, mensajeError } from "./api-client.js?v=19";


let U, UI, DTI;
let mapa2d = null;
let mapa3d = null;
const CENTRO = [36.82, -2.1];
const CENTRO_3D = [-2.06, 36.79]; /* MapLibre usa [lon, lat] */

/* Capas cartográficas oficiales servidas por WMS (OGC). Todas son servicios
 * públicos, gratuitos y sin clave de la Administración del Estado, del mismo
 * modo que un geoportal municipal de urbanismo:
 *  - Ortofoto PNOA (IGN): imagen aérea de máxima actualidad.
 *  - Catastro (Dirección General del Catastro): parcelario catastral vigente.
 * Se añaden al Gemelo vivo 2D como «capa base» (PNOA) y «superposición»
 * (Catastro), conmutables desde el control de capas. */
const WMS = {
  pnoa: {
    url: "https://www.ign.es/wms-inspire/pnoa-ma",
    opciones: { layers: "OI.OrthoimageCoverage", format: "image/jpeg", transparent: false,
      version: "1.3.0", maxZoom: 20, attribution: "PNOA &copy; Instituto Geográfico Nacional" },
  },
  catastro: {
    url: "https://ovc.catastro.meh.es/Cartografia/WMS/ServidorWMS.aspx",
    opciones: { layers: "Catastro", format: "image/png", transparent: true,
      version: "1.1.1", maxZoom: 20, attribution: "&copy; Dirección General del Catastro" },
  },
};

const VISTAS_3D = [
  { n: "Cabo de Gata", c: [-2.19, 36.72], z: 12.5, p: 62, b: 20 },
  { n: "San José", c: [-2.106, 36.76], z: 13.5, p: 60, b: -15 },
  { n: "Mónsul y Genoveses", c: [-2.14, 36.73], z: 13.8, p: 63, b: 40 },
  { n: "Rodalquilar", c: [-2.041, 36.847], z: 13.5, p: 58, b: 0 },
  { n: "Las Negras", c: [-2.0, 36.88], z: 13.5, p: 60, b: 10 },
  { n: "Níjar casco", c: [-2.207, 36.966], z: 13.5, p: 55, b: 0 },
];

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function sub(crumb, h1, p, acts) {
  return '<div class="subhead"><div><div class="crumb"><a onclick="UI.go(\'home\')">Plataforma</a> · <a onclick="UI.goD(\'resumen\')">DTI Turismo</a> · <b>' + esc(crumb) + "</b></div>" +
    "<h1>" + esc(h1) + "</h1><p>" + esc(p) + '</p></div><div class="acts">' + (acts || "") + "</div></div>";
}

function kpi(l, v, d, cls, ic, click) {
  const X = window.__UI2;
  return X && X.kpiCard ? X.kpiCard(l, v == null ? "—" : String(v), d, cls, ic, click || "") : "";
}

/* ---------------- carga y normalización de activos ---------------- */

function estadoDe(e) {
  const s = String(e || "").toLowerCase();
  if (!s || s === "desconocido") return "warn";
  if (s.startsWith("operat") || s === "online" || s === "ok" || s === "activo" || s === "activa" ||
      s === "active" || s === "verde" || s === "sin_bandera" ||
      s === "buena" || s === "razonable") return "ok"; /* EAQI 1-2 */
  if (s.includes("sin_comunicacion") || s.includes("error") || s.includes("fallo") || s === "offline" ||
      s.includes("averia") || s === "roja" ||
      s.includes("muy desfavorable") || s.includes("extremadamente")) return "err"; /* EAQI 5-6 */
  return "warn"; /* incluye bandera amarilla y EAQI 3-4 (moderada, desfavorable) */
}

const COLOR_ESTADO = { ok: "#12A150", warn: "#F0B429", err: "#E5484D" };

function coordsGeoJSON(o) {
  const u = o && o.ubicacion;
  if (u && u.coordinates && u.coordinates.length >= 2) return [u.coordinates[1], u.coordinates[0]];
  if (typeof o.latitud === "number" && typeof o.longitud === "number") return [o.latitud, o.longitud];
  if (o.latitud != null && o.longitud != null) return [parseFloat(o.latitud), parseFloat(o.longitud)];
  return null;
}

/* Recorre todas las páginas de un endpoint paginado (el gemelo debe mostrar
   el parque COMPLETO de dispositivos, no solo la primera página). */
async function cargarPaginado(ruta, pageSize = 200, maxPaginas = 10) {
  const primera = await api.get(ruta + "?page=1&page_size=" + pageSize);
  const items = (primera.items || []).slice();
  const total = primera.total ?? items.length;
  const paginas = Math.min(Math.ceil(total / pageSize), maxPaginas);
  if (paginas > 1) {
    const resto = await Promise.all(Array.from({ length: paginas - 1 }, (_, i) =>
      api.get(ruta + "?page=" + (i + 2) + "&page_size=" + pageSize).catch(() => null)));
    resto.forEach((p) => { if (p && p.items) items.push(...p.items); });
  }
  return { items, total };
}

async function cargarActivos() {
  const fuentes = {
    turismo: ["/tourism/resources?page=1&page_size=200&publicado=true", "#1F6FE5", "Recursos turísticos",
      (d) => (d.items || []).map((r) => ({ nombre: r.nombre, estado: "ok", extra: r.categoria, obj: r }))],
    sensores: ["/data/iot/sensors?page=1&page_size=100", "#00A6C0", "Sensores IoT",
      (d) => (d.items || []).map((s) => ({ nombre: s.nombre, estado: s.estado, extra: s.tipo, obj: s }))],
    alumbrado: ["/verticales/alumbrado/cuadros", "#F0B429", "Alumbrado · cuadros",
      (d) => (d.items || d || []).map((c) => ({ nombre: c.nombre || c.codigo, estado: c.estado, extra: (c.circuitos != null ? c.circuitos + " circuitos" : ""), obj: c }))],
    /* Inventario completo de puntos de luz. Apagada por defecto (≈1.240
       marcadores); se enciende desde el control de capas. */
    luminarias: [() => cargarPaginado("/verticales/alumbrado/luminarias"), "#F7C948", "Alumbrado · puntos de luz",
      (d) => (d.items || []).map((l) => ({
        nombre: l.codigo,
        estado: l.estado,
        extra: String(l.tecnologia || "").toUpperCase() + " · " + l.potencia_w + " W" + (l.direccion ? " · " + l.direccion : ""),
        obj: l,
      })), { apagada: true, radio: 5 }],
    residuos: [() => cargarPaginado("/verticales/residuos/contenedores"), "#7B5A3A", "Residuos · contenedores",
      (d) => (d.items || d || []).map((c) => ({ nombre: c.codigo || c.nombre, estado: c.estado, extra: (c.llenado_pct != null ? "llenado " + c.llenado_pct + "%" : c.fraccion), obj: c }))],
    movilidad: ["/verticales/movilidad/puntos", "#7C6BF0", "Movilidad",
      (d) => (d.items || d || []).map((p) => ({ nombre: p.nombre || p.codigo, estado: p.estado, extra: p.tipo, obj: p }))],
    seguridad: ["/verticales/seguridad/camaras", "#E2572B", "Seguridad · CCTV",
      (d) => (d.items || d || []).map((c) => ({ nombre: c.codigo || c.nombre, estado: c.estado, extra: c.tipo, obj: c }))],
    /* Verticales externas (Fase 4). Si el backend responde 503 (fuente sin
       configurar), la capa simplemente no aparece. */
    banderas: ["/gemelo/playas/banderas", "#0E9BD8", "Banderas de playa",
      (d) => (d.banderas || []).map((b) => ({ nombre: b.nombre, estado: b.estado,
        extra: d.en_servicio === false
          ? "fuera de temporada" + (d.periodo_servicio ? " (" + d.periodo_servicio.toLowerCase() + ")" : "") +
            (b.estado_ultimo ? " · última: " + String(b.estado_ultimo).replace(/_/g, " ") : "")
          : "bandera: " + String(b.estado).replace(/_/g, " "),
        obj: b }))],
    aire: ["/gemelo/aire/estaciones", "#18794E", "Calidad del aire y meteo (Bettair)",
      (d) => (d.estaciones || []).map((e) => ({
        nombre: "Estación " + e.id,
        /* el estado es el nivel EAQI en texto (buena, moderada…); estadoDe() lo mapea al semáforo */
        estado: e.eaqi_texto || e.estado,
        extra: (e.temperatura_c != null ? e.temperatura_c.toFixed(1) + " °C" : "") +
          (e.eaqi != null ? " · aire: " + (e.eaqi_texto || e.eaqi) : ""),
        obj: {
          estacion: e.id, calidad_aire: e.eaqi_texto, temperatura_c: e.temperatura_c,
          humedad_pct: e.humedad_pct, no2_ugm3: e.no2_ugm3, o3_ugm3: e.o3_ugm3,
          pm25_ugm3: e.pm25_ugm3, pm10_ugm3: e.pm10_ugm3, medido_en: e.medido_en,
          latitud: e.latitud, longitud: e.longitud,
        },
      }))],
  };
  const claves = Object.keys(fuentes);
  const res = await Promise.allSettled(claves.map((k) => {
    const f = fuentes[k][0];
    return typeof f === "function" ? f() : api.get(f);
  }));
  const capas = [];
  claves.forEach((k, i) => {
    const [, color, nombre, mapear, opts] = fuentes[k];
    let items = [];
    if (res[i].status === "fulfilled" && res[i].value) {
      items = mapear(res[i].value)
        .map((a) => ({ ...a, ll: coordsGeoJSON(a.obj), sem: estadoDe(a.estado) }))
        .filter((a) => a.ll);
    }
    capas.push({ id: k, nombre, color, items, disponible: res[i].status === "fulfilled", ...(opts || {}) });
  });
  return capas;
}

/* Capas geográficas vectoriales servidas por el backend (planeamiento
   urbanístico, parcelario catastral, clasificación del suelo…). Se cargan
   como GeoJSON y se conmutan igual que un geoportal municipal. */
async function cargarCapasGeo() {
  let catalogo;
  try {
    catalogo = await api.get("/geo/capas");
  } catch { return []; }
  if (!Array.isArray(catalogo) || !catalogo.length) return [];
  const colecciones = await Promise.all(
    catalogo.map((c) => api.get("/geo/capas/" + encodeURIComponent(c.codigo) + "/geojson").catch(() => null)),
  );
  return colecciones.filter((fc) => fc && fc.features && fc.features.length);
}

/* Popup de un rasgo vectorial: cabecera con el nombre de la capa + propiedades
   temáticas (uso, calificación, referencia catastral, superficie…). */
function popupFeature(capa, props, ref, docs) {
  const filas = Object.entries(props || {})
    .filter(([k, v]) => v != null && v !== "" && !k.startsWith("_"))
    .slice(0, 10)
    .map(([k, v]) => "<div style='font-size:12px'><b>" + esc(k.replace(/_/g, " ")) + ":</b> " + esc(String(v)) + "</div>")
    .join("");
  /* Documentos del elemento (fichas, planos, escrituras…), como en el resto de activos */
  let adjuntos = "";
  if (ref && ref.id) {
    const n = (docs && docs[TIPO_DOC_ELEMENTO + "::" + ref.id]) || 0;
    adjuntos = enlaceDocumentos(TIPO_DOC_ELEMENTO, ref.id, nombreElemento(capa, props), ref.lat, ref.lon, n);
  }
  return "<div style='min-width:190px'><div style='font-size:10.5px;font-weight:800;letter-spacing:.06em;color:#67769A'>" +
    esc(String(capa.nombre).toUpperCase()) + "</div>" + filas + adjuntos + "</div>";
}

/* Documentos de los elementos de las capas geográficas (inventario, planeamiento…) */
const TIPO_DOC_ELEMENTO = "elemento_geo";

/* «U-SI-8c · San Isidro (Residencial patrimonial)»: identificable en el listado de documentos */
function nombreElemento(capa, props) {
  const p = props || {};
  const capaCorta = String(capa.nombre || "").replace(/^Inventario · /, "");
  const base = String(p.nombre || p.codigo || "Elemento");
  const nucleo = p["núcleo"] && !base.includes(p["núcleo"]) ? " · " + p["núcleo"] : "";
  return base + nucleo + (capaCorta && !base.includes(capaCorta) ? " (" + capaCorta + ")" : "");
}

function enlaceDocumentos(tipo, id, nombre, lat, lon, n) {
  return "<div style='margin-top:7px;border-top:1px solid #E3E8F2;padding-top:6px'>" +
    "<a href='#' data-doc-tipo='" + esc(tipo) + "' data-doc-id='" + esc(id) + "' data-doc-nombre='" + esc(nombre) + "'" +
    " data-doc-lat='" + (lat != null ? lat : "") + "' data-doc-lon='" + (lon != null ? lon : "") + "'" +
    " style='font-size:12px;font-weight:700;color:#1F6FE5;text-decoration:none'>&#128206; Documentos (" + n + ") · gestionar &raquo;</a></div>";
}

/* Tipo de entidad (API de documentos) por capa del gemelo */
const TIPO_DOC_POR_CAPA = {
  turismo: "recurso", sensores: "sensor", alumbrado: "cuadro", luminarias: "luminaria",
  residuos: "contenedor", movilidad: "movilidad", seguridad: "camara", banderas: "bandera",
  aire: "estacion_aire",
};

function idEntidad(a) {
  return String(a.obj.urn || a.obj.codigo || a.obj.id || a.obj.estacion || a.nombre);
}

function popupActivo(capa, a, docs) {
  const filas = Object.entries(a.obj)
    .filter(([k, v]) => v != null && v !== "" && typeof v !== "object" && !["id", "urn"].includes(k))
    .slice(0, 8)
    .map(([k, v]) => "<div style='font-size:12px'><b>" + esc(k.replace(/_/g, " ")) + ":</b> " + esc(String(v)) + "</div>")
    .join("");
  const tipo = TIPO_DOC_POR_CAPA[capa.id] || "otro";
  const eid = idEntidad(a);
  const n = (docs && docs[tipo + "::" + eid]) || 0;
  const adjuntos = enlaceDocumentos(tipo, eid, a.nombre, a.ll ? a.ll[0] : null, a.ll ? a.ll[1] : null, n);
  return "<div style='min-width:190px'><div style='font-size:10.5px;font-weight:800;letter-spacing:.06em;color:#67769A'>" +
    esc(capa.nombre.toUpperCase()) + "</div><b style='font-size:14px'>" + esc(a.nombre) + "</b>" +
    "<div style='margin:4px 0'><span style='display:inline-block;width:9px;height:9px;border-radius:50%;background:" +
    COLOR_ESTADO[a.sem] + "'></span> " + esc(a.estado || "operativo") + (a.extra ? " · " + esc(a.extra) : "") + "</div>" + filas + adjuntos + "</div>";
}

/* Al pulsar «Documentos · gestionar» en cualquier popup (2D o 3D) se abre la
   vista de documentos filtrada por ese punto. */
let docFiltro = null;
document.addEventListener("click", (ev) => {
  const enlace = ev.target && ev.target.closest && ev.target.closest("[data-doc-tipo]");
  if (!enlace) return;
  ev.preventDefault();
  docFiltro = {
    tipo: enlace.dataset.docTipo,
    id: enlace.dataset.docId,
    nombre: enlace.dataset.docNombre,
    lat: parseFloat(enlace.dataset.docLat) || null,
    lon: parseFloat(enlace.dataset.docLon) || null,
  };
  if (window.UI && window.UI.goD) window.UI.goD("gd-docs");
});

/* Conteo de documentos por entidad para los popups: {"tipo::id": n} */
async function conteoDocumentos() {
  try {
    const d = await api.get("/documentos");
    const m = {};
    (d.items || []).forEach((x) => {
      const k = x.entidad_tipo + "::" + x.entidad_id;
      m[k] = (m[k] || 0) + 1;
    });
    return m;
  } catch { return {}; }
}

/* ================= MENÚ DE CAPAS EN ÁRBOL (2D y 3D) ================= */
/* Las capas se agrupan en categorías padre (Smart City, Inventario de bienes,
   Catastro…). El padre marca o desmarca todas sus capas y muestra el estado
   mixto; con ▸ se despliegan las hijas para elegirlas una a una. Un grupo con
   una sola capa se muestra como capa suelta. Sirve al mapa 2D (Leaflet) y a la
   vista 3D (MapLibre): cada visor dice cómo encender/apagar cada hoja. */

const GRUPOS_ARBOL = [
  ["turismo", "Turismo"],
  ["smart", "Smart City"],
  ["sensores", "Sensores y medio ambiente"],
  ["inventario", "Inventario de bienes"],
  ["catastro", "Catastro"],
  ["planeamiento", "Planeamiento y suelo"],
  ["territorio", "Territorio 3D"],
  ["otras", "Otras capas"],
  ["mediciones", "Mediciones"],
];
const GRUPO_ACTIVO = {
  turismo: "turismo", alumbrado: "smart", luminarias: "smart", residuos: "smart", movilidad: "smart",
  seguridad: "smart", sensores: "sensores", banderas: "sensores", aire: "sensores",
};
function grupoDeCapaGeo(cap) {
  return { inventario: "inventario", catastro: "catastro", planeamiento: "planeamiento", clasificacion: "planeamiento" }[cap.grupo] || "otras";
}
function nombreHojaGeo(cap) {
  return String(cap.nombre || cap.codigo).replace(/^Inventario · /, "");
}
function muestraPunto(color) {
  return '<span style="display:inline-block;width:10px;height:10px;border-radius:50%;background:' + esc(color) + '"></span>';
}
function muestraArea(borde, relleno) {
  return '<span style="display:inline-block;width:11px;height:11px;border:1.5px solid ' + esc(borde) + ";background:" + esc(relleno) + ';opacity:.85"></span>';
}

const arbolDesplegados = new Set(); /* grupos abiertos (se conservan al recargar el mapa) */

function nuevoArbol() {
  const porGrupo = new Map();
  return {
    add(grupo, hoja) {
      if (!porGrupo.has(grupo)) porGrupo.set(grupo, []);
      porGrupo.get(grupo).push(hoja);
    },
    montar(caja, { base, alBase, alCambiar, maxAlto = 520 }) {
      caja.classList.add("arbol-capas");
      caja.style.cssText = "background:#fff;padding:8px 10px;font:13px/1.35 system-ui,sans-serif;color:#0B2B57;min-width:230px;max-width:300px;max-height:" + maxAlto + "px;overflow:auto";
      const estado = new Map(); /* id hoja → activa */
      porGrupo.forEach((hojas) => hojas.forEach((h) => estado.set(h.id, !!h.activa())));
      const grupos = GRUPOS_ARBOL.filter(([g]) => porGrupo.has(g))
        .concat([...porGrupo.keys()].filter((g) => !GRUPOS_ARBOL.some(([x]) => x === g)).map((g) => [g, g]));

      const casilla = (attrs, marcada) =>
        '<input type="checkbox" ' + attrs + (marcada ? " checked" : "") + ' style="margin:0 6px 0 0;cursor:pointer;flex:0 0 auto">';
      const n = (x) => (x != null ? '<span style="color:#67769A;margin-left:4px">(' + x + ")</span>" : "");

      function pintar() {
        let h = "";
        if (base && base.length) {
          h += '<div style="padding-bottom:6px;margin-bottom:6px;border-bottom:1px solid #E3E8F2">' + base.map((b) =>
            '<label style="display:flex;align-items:center;gap:6px;padding:2px 0;cursor:pointer"><input type="radio" name="arbol-base" data-base="' + esc(b.id) + '"' +
            (b.activa() ? " checked" : "") + ' style="margin:0">' + esc(b.nombre) + "</label>").join("") + "</div>";
        }
        grupos.forEach(([g, titulo]) => {
          const hojas = porGrupo.get(g);
          if (hojas.length === 1) {
            const x = hojas[0];
            h += '<label style="display:flex;align-items:center;padding:3px 0 3px 18px;cursor:pointer">' + casilla('data-hoja="' + esc(x.id) + '"', estado.get(x.id)) +
              '<span style="margin-right:6px;display:inline-flex">' + x.muestra + "</span>" + esc(x.nombre) + n(x.n) + "</label>";
            return;
          }
          const on = hojas.filter((x) => estado.get(x.id)).length;
          const abierto = arbolDesplegados.has(g);
          const total = hojas.reduce((t, x) => t + (x.n || 0), 0);
          h += '<div data-grupo="' + esc(g) + '">' +
            '<div style="display:flex;align-items:center;padding:3px 0">' +
            '<button type="button" data-abrir="' + esc(g) + '" aria-expanded="' + abierto + '" title="' + (abierto ? "Plegar" : "Desplegar") + '" ' +
            'style="border:0;background:none;width:18px;padding:0;cursor:pointer;color:#67769A;font-size:11px">' + (abierto ? "▾" : "▸") + "</button>" +
            casilla('data-padre="' + esc(g) + '"', on === hojas.length) +
            '<b data-abrir="' + esc(g) + '" style="cursor:pointer">' + esc(titulo) + "</b>" + n(total || null) +
            '<span style="margin-left:auto;color:#67769A;font-size:11px;padding-left:6px">' + on + "/" + hojas.length + "</span></div>" +
            (abierto
              ? '<div style="padding-left:30px">' + hojas.map((x) =>
                '<label style="display:flex;align-items:center;padding:2px 0;cursor:pointer">' + casilla('data-hoja="' + esc(x.id) + '"', estado.get(x.id)) +
                '<span style="margin-right:6px;display:inline-flex">' + x.muestra + "</span><span>" + esc(x.nombre) + n(x.n) + "</span></label>").join("") + "</div>"
              : "") + "</div>";
        });
        caja.innerHTML = h;
        /* estado mixto del padre (no se puede poner por HTML) */
        caja.querySelectorAll("[data-padre]").forEach((c) => {
          const hojas = porGrupo.get(c.dataset.padre);
          const on = hojas.filter((x) => estado.get(x.id)).length;
          c.indeterminate = on > 0 && on < hojas.length;
          c.title = on === hojas.length ? "Desmarcar todo el grupo" : "Marcar todo el grupo";
        });
      }

      caja.addEventListener("click", (e) => {
        const ab = e.target.closest("[data-abrir]");
        if (!ab) return;
        e.preventDefault();
        const g = ab.dataset.abrir;
        if (arbolDesplegados.has(g)) arbolDesplegados.delete(g); else arbolDesplegados.add(g);
        pintar();
      });
      caja.addEventListener("change", (e) => {
        const t = e.target;
        if (t.dataset.base) { alBase(t.dataset.base); return; }
        if (t.dataset.hoja) {
          estado.set(t.dataset.hoja, t.checked);
          alCambiar(t.dataset.hoja, t.checked);
        } else if (t.dataset.padre) {
          const hojas = porGrupo.get(t.dataset.padre);
          const todas = hojas.every((x) => estado.get(x.id));
          hojas.forEach((x) => {
            if (estado.get(x.id) === !todas) return;
            estado.set(x.id, !todas);
            alCambiar(x.id, !todas);
          });
        }
        pintar();
      });
      pintar();
    },
  };
}

/* ---------------- Leaflet / MapLibre desde CDN ---------------- */

function cargarScript(src) {
  return new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = src;
    s.onload = resolve;
    s.onerror = () => reject(new Error("No se pudo cargar " + src));
    document.head.appendChild(s);
  });
}

function cargarCss(href) {
  const l = document.createElement("link");
  l.rel = "stylesheet";
  l.href = href;
  document.head.appendChild(l);
}

async function leaflet() {
  if (window.L) return window.L;
  cargarCss("https://unpkg.com/leaflet@1.9.4/dist/leaflet.css");
  await cargarScript("https://unpkg.com/leaflet@1.9.4/dist/leaflet.js");
  return window.L;
}

async function maplibre() {
  if (window.maplibregl) return window.maplibregl;
  cargarCss("https://unpkg.com/maplibre-gl@4.7.1/dist/maplibre-gl.css");
  await cargarScript("https://unpkg.com/maplibre-gl@4.7.1/dist/maplibre-gl.js");
  return window.maplibregl;
}

/* ================= GEMELO VIVO (2D) ================= */

/* ---- Meteo pública (Open-Meteo) + últimas noticias del Ayuntamiento ---- */
function _fechaCorta(s) {
  if (!s) return "";
  try { return new Date(s).toLocaleDateString("es-ES", { day: "numeric", month: "short" }); }
  catch { return ""; }
}

async function pintarInfoGemelo() {
  const cont = document.getElementById("gd-info");
  if (!cont) return;

  const [meteo, noticias] = await Promise.all([
    api.get("/gemelo/meteo").catch(() => null),
    api.get("/noticias?page_size=5").catch(() => null),
  ]);

  let cardMeteo = "";
  if (meteo) {
    const prev = (meteo.prevision || []).slice(0, 3).map((d) =>
      '<div style="text-align:center;flex:1">' +
        '<div class="mini" style="color:var(--muted)">' + esc(_fechaCorta(d.fecha)) + "</div>" +
        '<div style="font-weight:600">' + esc(d.descripcion || "") + "</div>" +
        '<div class="mini">' + (d.temp_min_c != null ? Math.round(d.temp_min_c) + "°" : "—") +
        " / " + (d.temp_max_c != null ? Math.round(d.temp_max_c) + "°" : "—") + "</div>" +
      "</div>").join("");
    cardMeteo =
      '<div class="card" style="padding:16px">' +
        '<h3 style="margin:0 0 4px">El tiempo · Níjar</h3>' +
        '<div class="mini" style="color:var(--muted);margin-bottom:10px">Fuente pública Open-Meteo</div>' +
        '<div style="display:flex;align-items:baseline;gap:10px">' +
          '<span style="font-size:34px;font-weight:700">' +
          (meteo.temperatura_c != null ? Math.round(meteo.temperatura_c) + "°" : "—") + "</span>" +
          '<span style="font-weight:600">' + esc(meteo.descripcion || "") + "</span></div>" +
        '<div class="mini" style="color:var(--muted);margin:4px 0 12px">' +
          (meteo.humedad_pct != null ? "Humedad " + meteo.humedad_pct + "% · " : "") +
          (meteo.viento_kmh != null ? "Viento " + Math.round(meteo.viento_kmh) + " km/h " +
            esc(meteo.viento_cardinal || "") : "") + "</div>" +
        '<div style="display:flex;gap:8px">' + prev + "</div>" +
      "</div>";
  } else {
    cardMeteo = '<div class="card" style="padding:16px"><h3 style="margin:0 0 4px">El tiempo</h3>' +
      '<div class="mini" style="color:var(--muted)">Meteo no disponible ahora mismo.</div></div>';
  }

  let cardNoticias;
  const items = (noticias && noticias.items) || [];
  if (items.length) {
    const filas = items.map((n) =>
      '<a href="#" onclick="return false" style="display:flex;gap:10px;padding:8px 0;border-top:1px solid var(--border);text-decoration:none;color:inherit">' +
        (n.imagen_url
          ? '<img src="' + esc(n.imagen_url) + '" alt="" loading="lazy" style="width:56px;height:42px;object-fit:cover;border-radius:6px;flex:0 0 auto">'
          : "") +
        "<div><div style=\"font-weight:600;line-height:1.25\">" + esc(n.titulo || "") + "</div>" +
        '<div class="mini" style="color:var(--muted)">' + esc(_fechaCorta(n.fecha || n.publicado_en)) +
        (n.categorias && n.categorias.length ? " · " + esc(n.categorias[0]) : "") + "</div></div>" +
      "</a>").join("");
    cardNoticias =
      '<div class="card" style="padding:16px">' +
        '<h3 style="margin:0 0 4px">Últimas noticias del Ayuntamiento</h3>' +
        '<div class="mini" style="color:var(--muted);margin-bottom:4px">Fuente: web del Ayuntamiento (Strapi)</div>' +
        filas +
      "</div>";
  } else {
    cardNoticias = '<div class="card" style="padding:16px">' +
      '<h3 style="margin:0 0 4px">Últimas noticias del Ayuntamiento</h3>' +
      '<div class="mini" style="color:var(--muted)">No hay noticias disponibles ahora mismo.</div></div>';
  }

  cont.innerHTML = cardMeteo + cardNoticias;
}

async function renderGemelo2D(el) {
  el.innerHTML = sub("Gemelo digital", "Gemelo vivo del destino",
    "Réplica digital operativa: los activos de la plataforma y de las verticales externas (banderas de playa de la web de Turismo, aforo del parque de la plataforma IoT municipal; red Bettair de calidad del aire y meteorología) sobre un único mapa. Incluye ortofotos históricas del IGN y de la Junta de Andalucía (de 1956 a hoy) con selector de periodo y cortina para comparar. Los datos se recargan con «Actualizar».",
    '<button class="btn" id="gd-actualizar">Actualizar</button> <button class="btn btn--pri" onclick="UI.goD(\'gd-3d\')">Vista 3D →</button>') +
    '<div class="grid g4" style="margin-bottom:16px" id="gd-kpis"></div>' +
    '<div class="card card--pad0" style="overflow:hidden"><div id="gemelo-2d" style="height:600px;width:100%"></div></div>' +
    '<div class="mini" style="color:var(--muted);margin-top:8px" id="gd-refresco"></div>' +
    '<div class="grid g2" style="margin-top:16px" id="gd-info"></div>';

  const [capas, aforo, docs, capasGeo, mediciones] = await Promise.all([
    cargarActivos(),
    api.get("/gemelo/parque/aforo").catch(() => null), /* 503 si la vertical no está configurada */
    conteoDocumentos(),
    cargarCapasGeo(),
    api.get("/geo/mediciones").catch(() => []),
  ]);

  const total = capas.reduce((a, c) => a + c.items.length, 0);
  const enAlerta = capas.reduce((a, c) => a + c.items.filter((x) => x.sem !== "ok").length, 0);
  document.getElementById("gd-kpis").innerHTML =
    kpi("Activos en el gemelo", total, capas.filter((c) => c.items.length).length + " capas con datos", "ic-navy", "map") +
    kpi("Operativos", total - enAlerta, "Estado nominal", "ic-ok", "bolt") +
    kpi("Con incidencia", enAlerta, "Alerta o sin comunicación", "ic-coral", "warn") +
    (aforo && aforo.aforo_actual != null
      ? kpi("Aforo P.N. Cabo de Gata", aforo.aforo_actual + " vehículos",
          "Ahora dentro · " + (aforo.entradas_hoy != null ? aforo.entradas_hoy + " entradas hoy · " : "") + "IoT municipal en vivo", "ic-teal", "map")
      : kpi("Actualización", "Manual", "Datos al abrir la sección · botón «Actualizar»", "ic-teal", "clock"));

  pintarInfoGemelo();

  let L;
  try {
    L = await leaflet();
  } catch (e) {
    document.getElementById("gemelo-2d").innerHTML =
      '<div class="mini" style="color:var(--err);padding:40px;text-align:center">No se pudo cargar el visor de mapa: ' + esc(e.message || e) + "</div>";
    return;
  }

  setTimeout(() => {
    const cont = document.getElementById("gemelo-2d");
    if (!cont || cont.dataset.iniciado) return;
    cont.dataset.iniciado = "1";
    mapa2d = L.map(cont, { preferCanvas: true }).setView(CENTRO, 11); /* canvas: fluido con ~800 marcadores */

    /* Capas base (excluyentes): callejero OSM por defecto + ortofoto PNOA. */
    const osm = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png",
      { maxZoom: 18, attribution: "&copy; OpenStreetMap" }).addTo(mapa2d);
    const ortofoto = L.tileLayer.wms(WMS.pnoa.url, WMS.pnoa.opciones);

    /* Capa catastral (superposición conmutable): parcelario oficial del Catastro. */
    const catastro = L.tileLayer.wms(WMS.catastro.url, WMS.catastro.opciones);

    /* Menú de capas en árbol: cada hoja es una capa Leaflet; los grupos
       (Smart City, Inventario de bienes…) se marcan o desmarcan enteros. */
    const arbol = nuevoArbol();
    const capaPorHoja = {};
    const hoja = (grupo, id, nombre, muestra, n, capaLeaflet) => {
      capaPorHoja[id] = capaLeaflet;
      arbol.add(grupo, { id, nombre, muestra, n, activa: () => mapa2d.hasLayer(capaLeaflet) });
    };
    hoja("catastro", "wms-catastro", "Catastro · WMS oficial", muestraArea("#C8102E", "rgba(200,16,46,.12)"), null, catastro);

    /* Capas geográficas vectoriales del backend (inventario, planeamiento,
       catastro, clasificación del suelo…), apagadas por defecto. */
    (capasGeo || []).forEach((fc) => {
      const cap = fc.capa;
      const capaLeaflet = L.geoJSON(fc, {
        style: (feat) => ({
          color: cap.color_borde || "#3A2FA0",
          weight: 1.2,
          fillColor: (feat.properties && feat.properties._color) || cap.color,
          fillOpacity: cap.opacidad != null ? cap.opacidad : 0.35,
        }),
        onEachFeature: (feat, lyr) => lyr.bindPopup(() => {
          const c = lyr.getBounds ? lyr.getBounds().getCenter() : lyr.getLatLng();
          return popupFeature(cap, feat.properties, { id: feat.id, lat: c.lat, lon: c.lng }, docs);
        }),
      });
      hoja(grupoDeCapaGeo(cap), "geo-" + cap.codigo, nombreHojaGeo(cap),
        muestraArea(cap.color_borde || "#3A2FA0", cap.color || "#7C6BF0"), fc.features.length, capaLeaflet);
    });

    const puntos = [];
    capas.forEach((capa) => {
      if (!capa.disponible) return; /* fuente no configurada o caída: no listar la capa */
      const g = L.layerGroup();
      capa.items.forEach((a) => {
        if (!capa.apagada) puntos.push(a.ll);
        L.circleMarker(a.ll, {
          radius: capa.radio || 8, weight: capa.radio ? 1.5 : 2.5, color: "#fff",
          fillColor: a.sem === "ok" ? capa.color : COLOR_ESTADO[a.sem], fillOpacity: 1,
        }).bindPopup(popupActivo(capa, a, docs)).addTo(g);
      });
      if (!capa.apagada) g.addTo(mapa2d); /* las capas voluminosas arrancan apagadas */
      hoja(GRUPO_ACTIVO[capa.id] || "otras", "act-" + capa.id, capa.nombre, muestraPunto(capa.color), capa.items.length, g);
    });
    /* Mediciones guardadas de la regla (persisten en la plataforma) */
    if ((mediciones || []).length) {
      const gMed = L.layerGroup();
      mediciones.forEach((m) => {
        const pts = (m.puntos || []).map((p) => [p[0], p[1]]);
        if (pts.length < 2) return;
        const relleno = { color: "#B25E09", weight: 2.5, fillColor: "#F9E795", fillOpacity: 0.22 };
        const radio = m.tipo === "circulo" ? L.latLng(pts[0]).distanceTo(L.latLng(pts[1])) : null;
        const forma = m.tipo === "circulo" ? L.circle(pts[0], { ...relleno, radius: radio })
          : m.tipo === "poligono" || m.tipo === "rectangulo" ? L.polygon(pts, relleno)
            : L.polyline(pts, { color: "#B25E09", weight: 2.5, dashArray: "8 5" });
        const detalle = (radio != null ? "radio " + fmtDistancia(radio) : fmtDistancia(m.distancia_m)) +
          (m.area_m2 != null ? " · " + fmtArea(m.area_m2) : "");
        forma.bindTooltip(esc(m.nombre) + " · " + detalle, { sticky: true });
        forma.bindPopup(
          "<div style='min-width:190px'><b>" + esc(m.nombre) + "</b>" +
          (radio != null ? "<div style='font-size:12px'>Radio: " + fmtDistancia(radio) + "</div>" : "") +
          "<div style='font-size:12px'>" + (m.tipo === "linea" ? "Distancia: " : "Perímetro: ") + fmtDistancia(m.distancia_m) + "</div>" +
          (m.area_m2 != null ? "<div style='font-size:12px'>Área: " + fmtArea(m.area_m2) + "</div>" : "") +
          (m.creado_por ? "<div style='font-size:11px;color:#67769A'>" + esc(m.creado_por) + "</div>" : "") +
          "<button class='btn btn--sm' data-del-medicion='" + esc(m.id) + "' style='margin-top:6px'>Eliminar</button></div>");
        forma.addTo(gMed);
      });
      gMed.addTo(mapa2d);
      hoja("mediciones", "mediciones", "Mediciones y figuras guardadas", "📏", mediciones.length, gMed);
      mapa2d.on("popupopen", (ev) => {
        const btn = ev.popup.getElement() && ev.popup.getElement().querySelector("[data-del-medicion]");
        if (!btn) return;
        btn.onclick = async () => {
          if (!confirm("¿Eliminar esta medición guardada?")) return;
          try { await api.eliminarMedicionGemelo(btn.dataset.delMedicion); }
          catch (e) {
            UI.toast(e && e.status === 403 ? "Solo su autor o un perfil editor pueden eliminarla" : "No se pudo eliminar la medición");
            return;
          }
          UI.toast("Medición eliminada");
          mapa2d = null;
          UI.rerenderD("gd-mapa");
        };
      });
    }
    const ControlArbol = L.Control.extend({
      options: { position: "topright" },
      onAdd() {
        const caja = L.DomUtil.create("div", "leaflet-bar");
        L.DomEvent.disableClickPropagation(caja);
        L.DomEvent.disableScrollPropagation(caja);
        arbol.montar(caja, {
          maxAlto: 540,
          base: [
            { id: "osm", nombre: "Callejero (OSM)", activa: () => mapa2d.hasLayer(osm) },
            { id: "pnoa", nombre: "Ortofotografía PNOA", activa: () => mapa2d.hasLayer(ortofoto) },
          ],
          alBase: (id) => {
            const [poner, quitar] = id === "pnoa" ? [ortofoto, osm] : [osm, ortofoto];
            mapa2d.removeLayer(quitar);
            poner.addTo(mapa2d);
            poner.bringToBack();
          },
          alCambiar: (id, activa) => {
            const capaLeaflet = capaPorHoja[id];
            if (!capaLeaflet) return;
            if (activa) capaLeaflet.addTo(mapa2d);
            else mapa2d.removeLayer(capaLeaflet);
          },
        });
        return caja;
      },
    });
    new ControlArbol().addTo(mapa2d);
    catastro.setZIndex(10); /* el parcelario queda siempre sobre las ortofotos históricas */
    instalarMedicion(mapa2d);
    instalarOrtofotos(mapa2d);
    if (puntos.length) mapa2d.fitBounds(L.latLngBounds(puntos).pad(0.12));
    setTimeout(() => mapa2d.invalidateSize(), 150);
  }, 60);

  /* Sin refresco automático: recrear el mapa cortaba la navegación y
     borraba las mediciones. El usuario recarga con «Actualizar». */
  const btnActualizar = document.getElementById("gd-actualizar");
  if (btnActualizar) {
    btnActualizar.onclick = () => {
      if (medicion && (medicion.activa || medicion.puntos.length)
        && !confirm("Actualizar borrará la medición en curso. ¿Continuar?")) return;
      mapa2d = null;
      UI.rerenderD("gd-mapa");
    };
  }
  document.getElementById("gd-refresco").textContent =
    "Última actualización: " + new Date().toLocaleTimeString("es-ES") + " · pulse «Actualizar» para recargar los datos.";
}

/* ================= ORTOFOTOS HISTÓRICAS (selector de periodo + cortina) ================= */
/* Petición del cliente: elegir un año/periodo y ver cómo era el territorio
   (vuelo americano de 1956, vuelos de los 70-80, PNOA anuales…), y comparar
   dos periodos con una cortina deslizante. El catálogo lo da el backend
   (/gemelo/ortofotos-historicas: WMS «PNOA histórico» del IGN más los vuelos
   de la Junta de Andalucía —REDIAM e IECA—, filtrados a los que tienen imagen
   sobre Níjar; cada vuelo trae su servicio). Los activos, el Catastro y
   la regla de medición siguen encima de la ortofoto elegida. */
let ortoCatalogo = null;
const ortoEstado = { a: "", b: "__actual", comparar: false, ratio: 0.5 };

async function cargarOrtofotos() {
  if (ortoCatalogo) return ortoCatalogo;
  const cat = await api.get("/gemelo/ortofotos-historicas"); /* sin caché del error: se reintenta */
  ortoCatalogo = cat;
  return cat;
}

function instalarOrtofotos(mapa) {
  let capaA = null;
  let capaB = null;

  const idDe = (c) => c.id || c.nombre;
  const capaDe = (v) => ortoCatalogo.capas.find((c) => idDe(c) === v);
  const fuenteCorta = (c) => (c.fuente || "IGN").startsWith("Junta") ? "Junta" : "IGN";
  const wmsHistorico = (v, z) => {
    const c = capaDe(v) || { nombre: v };
    const junta = fuenteCorta(c) === "Junta";
    return L.tileLayer.wms(c.url_wms || ortoCatalogo.url_wms, {
      layers: c.nombre, format: c.formato || "image/jpeg", transparent: false, version: c.version || "1.3.0",
      maxZoom: 20, zIndex: z,
      attribution: junta ? "Ortofoto histórica &copy; Junta de Andalucía (" + esc((c.fuente || "").split("· ")[1] || "REDIAM/IECA") + ")"
        : "PNOA histórico &copy; Instituto Geográfico Nacional",
    });
  };
  const etiqueta = (v) => {
    if (v === "__actual") return "Actual (PNOA)";
    const c = capaDe(v);
    return c ? c.etiqueta + " · " + fuenteCorta(c) : v;
  };

  /* Cortina: línea vertical con asa arrastrable; solo el asa captura eventos */
  const cortina = L.DomUtil.create("div", "", mapa.getContainer());
  cortina.style.cssText = "position:absolute;top:0;bottom:0;width:0;z-index:450;display:none;pointer-events:none;border-left:3px solid #fff;box-shadow:0 0 6px rgba(0,0,0,.45)";
  cortina.innerHTML =
    '<span data-l style="position:absolute;top:10px;right:10px;background:rgba(11,43,87,.85);color:#fff;font:700 12px/1 system-ui;padding:5px 8px;border-radius:6px;white-space:nowrap"></span>' +
    '<span data-r style="position:absolute;top:10px;left:10px;background:rgba(11,43,87,.85);color:#fff;font:700 12px/1 system-ui;padding:5px 8px;border-radius:6px;white-space:nowrap"></span>' +
    '<span data-asa title="Arrastre para comparar" style="position:absolute;top:50%;left:-19px;width:36px;height:36px;margin-top:-18px;border-radius:50%;background:#fff;box-shadow:0 2px 8px rgba(0,0,0,.4);cursor:ew-resize;pointer-events:auto;display:flex;align-items:center;justify-content:center;font:700 14px system-ui;color:#0B2B57;touch-action:none">⇔</span>';
  const asa = cortina.querySelector("[data-asa]");
  L.DomEvent.disableClickPropagation(cortina);
  L.DomEvent.disableScrollPropagation(cortina);

  function recortar() {
    if (!capaA || !capaA.getContainer()) return;
    const c = capaA.getContainer();
    if (!ortoEstado.comparar) { c.style.clip = ""; return; }
    const nw = mapa.containerPointToLayerPoint([0, 0]);
    const se = mapa.containerPointToLayerPoint(mapa.getSize());
    const x = nw.x + (se.x - nw.x) * ortoEstado.ratio;
    c.style.clip = "rect(" + nw.y + "px," + x + "px," + se.y + "px," + nw.x + "px)";
    cortina.style.left = ortoEstado.ratio * 100 + "%";
  }

  asa.addEventListener("pointerdown", (e) => {
    e.preventDefault(); e.stopPropagation();
    asa.setPointerCapture(e.pointerId);
    mapa.dragging.disable();
    const mover = (ev) => {
      const r = mapa.getContainer().getBoundingClientRect();
      ortoEstado.ratio = Math.min(0.98, Math.max(0.02, (ev.clientX - r.left) / r.width));
      recortar();
    };
    const soltar = () => {
      asa.removeEventListener("pointermove", mover);
      asa.removeEventListener("pointerup", soltar);
      asa.removeEventListener("pointercancel", soltar);
      mapa.dragging.enable();
    };
    asa.addEventListener("pointermove", mover);
    asa.addEventListener("pointerup", soltar);
    asa.addEventListener("pointercancel", soltar);
  });
  mapa.on("move zoomend resize", recortar);

  function aplicar() {
    if (capaA) { mapa.removeLayer(capaA); capaA = null; }
    if (capaB) { mapa.removeLayer(capaB); capaB = null; }
    const comparar = ortoEstado.comparar && ortoEstado.a;
    if (ortoEstado.a) {
      capaA = wmsHistorico(ortoEstado.a, 6).addTo(mapa);
      capaA.on("load", recortar);
    }
    if (comparar) {
      capaB = ortoEstado.b === "__actual"
        ? L.tileLayer.wms(WMS.pnoa.url, { ...WMS.pnoa.opciones, zIndex: 5 }).addTo(mapa)
        : wmsHistorico(ortoEstado.b, 5).addTo(mapa);
      cortina.querySelector("[data-l]").textContent = "◀ " + etiqueta(ortoEstado.a);
      cortina.querySelector("[data-r]").textContent = etiqueta(ortoEstado.b) + " ▶";
    }
    cortina.style.display = comparar ? "block" : "none";
    recortar();
    pintarControl();
  }

  let caja = null;
  const Control = L.Control.extend({
    options: { position: "bottomleft" },
    onAdd() {
      caja = L.DomUtil.create("div", "leaflet-bar");
      caja.style.cssText = "background:#fff;padding:9px 11px;min-width:230px;font:13px system-ui;color:#0B2B57";
      caja.innerHTML = '<b>🕰 Ortofoto histórica</b><div class="mini" style="margin-top:4px">Cargando vuelos del IGN y de la Junta…</div>';
      L.DomEvent.disableClickPropagation(caja);
      L.DomEvent.disableScrollPropagation(caja);
      return caja;
    },
  });
  new Control().addTo(mapa);

  function pintarControl() {
    if (!caja || !ortoCatalogo) return;
    const capas = ortoCatalogo.capas || [];
    if (!capas.length) {
      caja.innerHTML = '<b>🕰 Ortofoto histórica</b><div class="mini" style="margin-top:4px;color:#67769A">El IGN y la Junta no ofrecen vuelos históricos para esta zona ahora mismo.</div>';
      return;
    }
    const opts = (sel) => capas.map((c) =>
      '<option value="' + esc(idDe(c)) + '"' + (idDe(c) === sel ? " selected" : "") + ' title="' + esc(c.fuente || "IGN") + '">' +
      esc(c.etiqueta) + " · " + fuenteCorta(c) + " · " + esc(c.titulo) + "</option>").join("");
    const sel = "width:100%;margin-top:4px;padding:4px;border:1px solid #CBD3E1;border-radius:6px;font:13px system-ui";
    const btn = "border:1px solid #CBD3E1;background:#fff;border-radius:6px;padding:3px 9px;cursor:pointer;font:700 13px system-ui;color:#0B2B57";
    caja.innerHTML =
      '<b>🕰 Ortofoto histórica</b>' +
      '<div style="display:flex;gap:4px;align-items:center;margin-top:6px">' +
        '<button type="button" data-paso="-1" title="Periodo anterior" style="' + btn + '">◀</button>' +
        '<select data-orto="a" style="' + sel + ';margin-top:0;flex:1"><option value="">Actual (capa base)</option>' + opts(ortoEstado.a) + "</select>" +
        '<button type="button" data-paso="1" title="Periodo siguiente" style="' + btn + '">▶</button>' +
      "</div>" +
      '<label style="display:flex;gap:6px;align-items:center;margin-top:8px;cursor:pointer"><input type="checkbox" data-orto="cmp"' + (ortoEstado.comparar ? " checked" : "") + "> Comparar con cortina</label>" +
      (ortoEstado.comparar
        ? '<select data-orto="b" style="' + sel + '"><option value="__actual"' + (ortoEstado.b === "__actual" ? " selected" : "") + ">Actual (PNOA)</option>" + opts(ortoEstado.b) + "</select>" +
          '<div class="mini" style="margin-top:4px;color:#67769A">Izquierda: periodo elegido · derecha: comparación. Arrastre el asa ⇔.</div>'
        : "") +
      (ortoCatalogo.cobertura_verificada ? "" : '<div class="mini" style="margin-top:4px;color:#B25E09">Algún periodo puede no cubrir toda la zona.</div>') +
      '<div class="mini" style="margin-top:4px;color:#67769A">' + capas.length + " vuelos · " + esc(capas[0].etiqueta) + " → " + esc(capas[capas.length - 1].etiqueta) + " · " +
      ([...new Set(capas.map(fuenteCorta))].join(" y ").replace("Junta", "Junta de Andalucía")) + "</div>";

    caja.querySelector('[data-orto="a"]').onchange = (e) => { ortoEstado.a = e.target.value; aplicar(); };
    caja.querySelector('[data-orto="cmp"]').onchange = (e) => {
      ortoEstado.comparar = e.target.checked;
      if (ortoEstado.comparar && !ortoEstado.a) ortoEstado.a = idDe(capas[0]); /* el más antiguo */
      aplicar();
    };
    const b = caja.querySelector('[data-orto="b"]');
    if (b) b.onchange = (e) => { ortoEstado.b = e.target.value; aplicar(); };
    caja.querySelectorAll("[data-paso]").forEach((x) => {
      x.onclick = () => {
        const i = capas.findIndex((c) => idDe(c) === ortoEstado.a);
        const j = i + Number(x.dataset.paso);
        if (j < -1 || j >= capas.length) return;
        ortoEstado.a = j === -1 ? "" : idDe(capas[j]);
        aplicar();
      };
    });
  }

  cargarOrtofotos()
    .then(() => { if (mapa === mapa2d) aplicar(); })
    .catch(() => {
      if (caja) caja.innerHTML = '<b>🕰 Ortofoto histórica</b><div class="mini" style="margin-top:4px;color:#B25E09">Servicios de ortofotos (IGN y Junta) no disponibles ahora mismo.</div>';
    });
}

/* ================= HERRAMIENTA DE MEDICIÓN (regla geodésica) ================= */
/* Medición tipo Google Earth sobre el Gemelo vivo 2D: cada clic añade un
   vértice, la línea sigue al cursor y cada vértice muestra la distancia
   acumulada. La distancia es geodésica real (`map.distance` = gran círculo
   sobre las coordenadas, no píxeles de pantalla). Doble clic termina la
   medición; cerrar sobre el primer vértice la convierte en polígono y añade
   el área (exceso esférico); Esc o el propio botón la borran. Sin plugins:
   solo primitivas de Leaflet, cálculo 100% local en el navegador. */

let medicion = null; /* estado de la medición del mapa 2D en pantalla */

function fmtDistancia(m) {
  if (m >= 9950) return (m / 1000).toFixed(1) + " km";
  if (m >= 995) return (m / 1000).toFixed(2) + " km";
  return Math.round(m) + " m";
}

function fmtArea(m2) {
  if (m2 >= 1e6) return (m2 / 1e6).toFixed(2) + " km²";
  if (m2 >= 1e4) return (m2 / 1e4).toFixed(2) + " ha";
  return Math.round(m2) + " m²";
}

/* Área geodésica de un anillo de LatLngs por exceso esférico (fórmula
   estándar sobre el radio medio terrestre, la misma que usa Leaflet.draw). */
function areaGeodesica(latlngs) {
  const R = 6371008.8;
  const rad = Math.PI / 180;
  let s = 0;
  for (let i = 0, n = latlngs.length; i < n; i++) {
    const p1 = latlngs[i];
    const p2 = latlngs[(i + 1) % n];
    s += (p2.lng - p1.lng) * rad * (2 + Math.sin(p1.lat * rad) + Math.sin(p2.lat * rad));
  }
  return Math.abs((s * R * R) / 2);
}

const ESTILO_REGLA = { color: "#C8102E", weight: 3, dashArray: "6 4" };

function instalarMedicion(mapa) {
  medicion = {
    mapa, activa: false, cerrada: false, puntos: [], total: 0,
    grupo: L.layerGroup().addTo(mapa), guia: null, boton: null, botonGuardar: null,
    botonesFigura: {}, figura: null, /* figura en curso: { modo, inicio, capa, etiqueta } */
  };
  const Regla = L.Control.extend({
    options: { position: "topleft" },
    onAdd() {
      const div = L.DomUtil.create("div", "leaflet-bar");
      const a = L.DomUtil.create("a", "", div);
      a.href = "#";
      a.innerHTML = "📏";
      a.style.fontSize = "15px";
      a.title = "Medir distancias · clic: añadir punto · doble clic: terminar · clic en el primer punto: cerrar polígono y ver área · Esc: borrar";
      a.setAttribute("role", "button");
      a.setAttribute("aria-label", "Medir distancias en el mapa");
      L.DomEvent.disableClickPropagation(div);
      L.DomEvent.on(a, "click", (e) => { L.DomEvent.stop(e); alternarMedicion(); });
      medicion.boton = a;
      const figura = (icono, modo, titulo) => {
        const b = L.DomUtil.create("a", "", div);
        b.href = "#";
        b.innerHTML = icono;
        b.style.fontSize = "15px";
        b.title = titulo;
        b.setAttribute("role", "button");
        b.setAttribute("aria-label", titulo);
        L.DomEvent.on(b, "click", (e) => { L.DomEvent.stop(e); alternarFigura(modo); });
        medicion.botonesFigura[modo] = b;
      };
      figura("◯", "circulo", "Dibujar un círculo · clic en el centro y clic otra vez para fijar el radio · Esc: borrar");
      figura("▭", "rectangulo", "Dibujar un rectángulo · clic en una esquina y clic en la opuesta · Esc: borrar");
      const g = L.DomUtil.create("a", "", div);
      g.href = "#";
      g.innerHTML = "💾";
      g.style.fontSize = "14px";
      g.style.display = "none";
      g.title = "Guardar la medición o figura en la plataforma (visible para todo el equipo)";
      g.setAttribute("role", "button");
      g.setAttribute("aria-label", "Guardar la medición dibujada");
      L.DomEvent.on(g, "click", (e) => { L.DomEvent.stop(e); guardarMedicion(); });
      medicion.botonGuardar = g;
      return div;
    },
  });
  mapa.addControl(new Regla());
}

async function guardarMedicion() {
  if (!medicion.puntos.length) return;
  const nombre = prompt(medicion.forma
    ? "Nombre de la figura (p. ej. «Radio de 500 m del colegio»):"
    : "Nombre de la medición (p. ej. «Sendero Rodalquilar – El Playazo»):");
  if (!nombre || nombre.trim().length < 2) return;
  try {
    await api.crearMedicionGemelo({
      nombre: nombre.trim().slice(0, 150),
      tipo: medicion.forma || (medicion.cerrada ? "poligono" : "linea"),
      puntos: medicion.puntos.map((p) => [p.lat, p.lng]),
    });
  } catch (e) {
    UI.toast("No se pudo guardar la medición: " + esc((e && e.message) || e));
    return;
  }
  UI.toast("Medición guardada — visible en la capa «Mediciones guardadas»");
  limpiarMedicion();
  mapa2d = null;
  UI.rerenderD("gd-mapa");
}

function alternarMedicion() {
  if (medicion.activa || medicion.puntos.length) { limpiarMedicion(); return; }
  if (medicion.figura) limpiarMedicion();
  medicion.activa = true;
  medicion.boton.style.background = "#02C39A";
  const mapa = medicion.mapa;
  mapa.getContainer().style.cursor = "crosshair";
  mapa.doubleClickZoom.disable();
  mapa.on("click", clickMedicion);
  mapa.on("mousemove", moverMedicion);
  modoDibujo(true);
  mapa.on("dblclick", finMedicion);
  document.addEventListener("keydown", escMedicion);
}

function clickMedicion(e) {
  const mapa = medicion.mapa;
  const pts = medicion.puntos;
  if (pts.length) {
    const prev = mapa.latLngToContainerPoint(pts[pts.length - 1]);
    const aqui = mapa.latLngToContainerPoint(e.latlng);
    if (prev.distanceTo(aqui) < 3) return; /* clic duplicado del doble clic */
    if (pts.length >= 3) {
      const primero = mapa.latLngToContainerPoint(pts[0]);
      if (primero.distanceTo(aqui) < 12) { cerrarPoligonoMedicion(); return; }
    }
  }
  pts.push(e.latlng);
  const marca = L.circleMarker(e.latlng, { radius: 4.5, color: "#fff", weight: 2, fillColor: "#C8102E", fillOpacity: 1 })
    .addTo(medicion.grupo);
  if (pts.length > 1) {
    medicion.total += mapa.distance(pts[pts.length - 2], pts[pts.length - 1]);
    L.polyline([pts[pts.length - 2], pts[pts.length - 1]], ESTILO_REGLA).addTo(medicion.grupo);
    marca.bindTooltip(fmtDistancia(medicion.total), { permanent: true, direction: "top", offset: [0, -6] }).openTooltip();
  } else {
    marca.bindTooltip("Inicio", { permanent: true, direction: "top", offset: [0, -6] }).openTooltip();
  }
}

function moverMedicion(e) {
  const pts = medicion.puntos;
  if (!pts.length) return;
  const tramo = [pts[pts.length - 1], e.latlng];
  if (medicion.guia) medicion.guia.setLatLngs(tramo);
  else medicion.guia = L.polyline(tramo, { ...ESTILO_REGLA, weight: 2, opacity: 0.6, interactive: false }).addTo(medicion.grupo);
}

function cerrarPoligonoMedicion() {
  const mapa = medicion.mapa;
  const pts = medicion.puntos;
  medicion.cerrada = true;
  medicion.total += mapa.distance(pts[pts.length - 1], pts[0]);
  L.polygon(pts, { ...ESTILO_REGLA, dashArray: null, fillColor: "#C8102E", fillOpacity: 0.12 }).addTo(medicion.grupo);
  L.tooltip({ permanent: true, direction: "center", className: "" })
    .setLatLng(L.latLngBounds(pts).getCenter())
    .setContent("Perímetro: " + fmtDistancia(medicion.total) + "<br>Área: " + fmtArea(areaGeodesica(pts)))
    .addTo(medicion.grupo);
  finMedicion();
}

function finMedicion() {
  const mapa = medicion.mapa;
  medicion.activa = false;
  if (medicion.guia) { medicion.grupo.removeLayer(medicion.guia); medicion.guia = null; }
  mapa.off("click", clickMedicion);
  mapa.off("mousemove", moverMedicion);
  modoDibujo(false);
  mapa.off("dblclick", finMedicion);
  mapa.getContainer().style.cursor = "";
  setTimeout(() => mapa.doubleClickZoom.enable(), 50);
  /* La medición queda dibujada; el botón en ámbar indica que hay una regla
     activa (el refresco automático espera hasta que se borre) y aparece la
     opción de guardarla en la plataforma. */
  if (medicion.puntos.length) {
    medicion.boton.style.background = "#F9E795";
    if (medicion.puntos.length >= 2) medicion.botonGuardar.style.display = "";
  }
}

function limpiarMedicion() {
  if (medicion.figura) finFigura(true);
  if (medicion.activa) finMedicion();
  medicion.grupo.clearLayers();
  medicion.puntos = [];
  medicion.total = 0;
  medicion.cerrada = false;
  medicion.forma = null;
  medicion.guia = null;
  medicion.boton.style.background = "";
  Object.values(medicion.botonesFigura).forEach((b) => { b.style.background = ""; });
  medicion.botonGuardar.style.display = "none";
  document.removeEventListener("keydown", escMedicion);
}

function escMedicion(e) {
  if (e.key === "Escape") limpiarMedicion();
}

/* ---- Figuras: círculo (centro + radio) y rectángulo (dos esquinas opuestas) ----
   Dos clics: el primero fija el centro o la primera esquina, el segundo el
   radio o la esquina opuesta; entre medias la figura sigue al ratón con su
   radio, perímetro y área. Funciona también en pantallas táctiles (dos toques). */

/* Mientras se mide o dibuja, los marcadores y capas no capturan el clic (si no,
   un clic sobre un punto abriría su ficha en vez de colocar el vértice). */
function modoDibujo(activo) {
  if (!document.getElementById("estilo-dibujo-mapa")) {
    const st = document.createElement("style");
    st.id = "estilo-dibujo-mapa";
    st.textContent = ".mapa-dibujando .leaflet-overlay-pane .leaflet-interactive," +
      ".mapa-dibujando .leaflet-marker-pane .leaflet-interactive{pointer-events:none!important}";
    document.head.appendChild(st);
  }
  medicion.mapa.getContainer().classList.toggle("mapa-dibujando", activo);
}

const ESTILO_FIGURA = { color: "#C8102E", weight: 2.5, fillColor: "#C8102E", fillOpacity: 0.12 };

function alternarFigura(modo) {
  const enCurso = medicion.figura || medicion.activa || medicion.puntos.length;
  const mismo = medicion.figura && medicion.figura.modo === modo;
  if (enCurso) limpiarMedicion();
  if (mismo) return; /* segundo clic en el mismo botón: lo apaga */
  const mapa = medicion.mapa;
  medicion.figura = { modo, inicio: null, capa: null, etiqueta: null, activa: true };
  modoDibujo(true);
  medicion.botonesFigura[modo].style.background = "#02C39A";
  mapa.getContainer().style.cursor = "crosshair";
  mapa.doubleClickZoom.disable();
  mapa.on("click", clickFigura);
  mapa.on("mousemove", moverFigura);
  document.addEventListener("keydown", escMedicion);
}

function esquinas(a, b) {
  return [L.latLng(a.lat, a.lng), L.latLng(a.lat, b.lng), L.latLng(b.lat, b.lng), L.latLng(b.lat, a.lng)];
}

function textoFigura(modo, a, b) {
  const mapa = medicion.mapa;
  if (modo === "circulo") {
    const r = mapa.distance(a, b);
    return "Radio: " + fmtDistancia(r) + "<br>Perímetro: " + fmtDistancia(2 * Math.PI * r) + "<br>Área: " + fmtArea(Math.PI * r * r);
  }
  const ancho = mapa.distance(L.latLng(a.lat, a.lng), L.latLng(a.lat, b.lng));
  const alto = mapa.distance(L.latLng(a.lat, a.lng), L.latLng(b.lat, a.lng));
  return fmtDistancia(ancho) + " × " + fmtDistancia(alto) + "<br>Perímetro: " + fmtDistancia(2 * (ancho + alto)) +
    "<br>Área: " + fmtArea(areaGeodesica(esquinas(a, b)));
}

function dibujarFigura(b) {
  const f = medicion.figura;
  const a = f.inicio;
  if (f.modo === "circulo") {
    const r = Math.max(1, medicion.mapa.distance(a, b));
    if (f.capa) f.capa.setRadius(r);
    else f.capa = L.circle(a, { ...ESTILO_FIGURA, radius: r, interactive: false }).addTo(medicion.grupo);
  } else {
    const limites = L.latLngBounds(a, b);
    if (f.capa) f.capa.setBounds(limites);
    else f.capa = L.rectangle(limites, { ...ESTILO_FIGURA, interactive: false }).addTo(medicion.grupo);
  }
  const centro = f.modo === "circulo" ? a : L.latLngBounds(a, b).getCenter();
  if (f.etiqueta) f.etiqueta.setLatLng(centro).setContent(textoFigura(f.modo, a, b));
  else {
    f.etiqueta = L.tooltip({ permanent: true, direction: "center" })
      .setLatLng(centro).setContent(textoFigura(f.modo, a, b)).addTo(medicion.grupo);
  }
}

function clickFigura(e) {
  const f = medicion.figura;
  if (!f) return;
  if (!f.inicio) {
    f.inicio = e.latlng;
    L.circleMarker(e.latlng, { radius: 4.5, color: "#fff", weight: 2, fillColor: "#C8102E", fillOpacity: 1 })
      .addTo(medicion.grupo);
    return;
  }
  if (medicion.mapa.latLngToContainerPoint(f.inicio).distanceTo(medicion.mapa.latLngToContainerPoint(e.latlng)) < 4) return;
  dibujarFigura(e.latlng);
  medicion.forma = f.modo;
  medicion.puntos = f.modo === "circulo" ? [f.inicio, e.latlng] : esquinas(f.inicio, e.latlng);
  finFigura(false);
}

function moverFigura(e) {
  const f = medicion.figura;
  if (f && f.inicio) dibujarFigura(e.latlng);
}

function finFigura(borrar) {
  const mapa = medicion.mapa;
  const f = medicion.figura;
  mapa.off("click", clickFigura);
  mapa.off("mousemove", moverFigura);
  modoDibujo(false);
  mapa.getContainer().style.cursor = "";
  setTimeout(() => mapa.doubleClickZoom.enable(), 50);
  if (borrar || !f) { medicion.figura = null; return; }
  medicion.figura = null;
  /* figura terminada: queda dibujada, su botón en ámbar y se puede guardar */
  medicion.botonesFigura[f.modo].style.background = "#F9E795";
  medicion.botonGuardar.style.display = "";
}

/* ================= VISTA 3D DEL TERRITORIO ================= */

async function renderGemelo3D(el) {
  el.innerHTML = sub("Gemelo 3D", "Vista 3D del territorio",
    "Relieve real del Parque Natural Cabo de Gata-Níjar (modelo digital de elevaciones + imagen satélite, fuentes abiertas) con los activos de la plataforma superpuestos. Arrastra con el botón derecho para rotar e inclinar.",
    VISTAS_3D.map((v, i) => '<button class="btn btn--sm" data-vista3d="' + i + '">' + esc(v.n) + "</button>").join("")) +
    '<div class="card card--pad0" style="overflow:hidden"><div id="gemelo-3d" style="height:640px;width:100%;background:#0b1c33"></div></div>' +
    '<div class="mini" style="color:var(--muted);margin-top:8px">Terreno: Terrain Tiles (AWS Open Data, Mapzen/USGS) · Imagen: Esri World Imagery · Sin licencias ni claves.</div>';

  let gl, capas, docs3d, capasGeo3d;
  try {
    [gl, capas, docs3d, capasGeo3d] = await Promise.all([maplibre(), cargarActivos(), conteoDocumentos(), cargarCapasGeo()]);
  } catch (e) {
    document.getElementById("gemelo-3d").innerHTML =
      '<div class="mini" style="color:#fff;padding:40px;text-align:center">No se pudo cargar el visor 3D: ' + esc(e.message || e) + "</div>";
    return;
  }

  setTimeout(() => {
    const cont = document.getElementById("gemelo-3d");
    if (!cont || cont.dataset.iniciado) return;
    cont.dataset.iniciado = "1";
    try {
      mapa3d = new gl.Map({
        container: cont,
        center: CENTRO_3D,
        zoom: 12,
        pitch: 62,
        bearing: 15,
        maxPitch: 75,
        style: {
          version: 8,
          sources: {
            satelite: {
              type: "raster",
              tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"],
              tileSize: 256,
              maxzoom: 18,
              attribution: "Esri, Maxar, Earthstar Geographics",
            },
            dem: {
              type: "raster-dem",
              tiles: ["https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"],
              encoding: "terrarium",
              tileSize: 256,
              maxzoom: 13,
            },
          },
          layers: [{ id: "satelite", type: "raster", source: "satelite" }],
          terrain: { source: "dem", exaggeration: 1.35 },
        },
      });
      mapa3d.addControl(new gl.NavigationControl({ visualizePitch: true }));
      mapa3d.on("load", () => {
        mapa3d.setTerrain({ source: "dem", exaggeration: 1.35 });
        /* Fase 2: edificios 3D extruidos (huellas OSM vía OpenFreeMap, sin clave) */
        try {
          mapa3d.addSource("edificios", { type: "vector", url: "https://tiles.openfreemap.org/planet" });
          mapa3d.addLayer({
            id: "edificios-3d",
            type: "fill-extrusion",
            source: "edificios",
            "source-layer": "building",
            minzoom: 13,
            paint: {
              "fill-extrusion-color": "#EFE7D6",
              "fill-extrusion-height": ["coalesce", ["get", "render_height"], 4.5],
              "fill-extrusion-base": ["coalesce", ["get", "render_min_height"], 0],
              "fill-extrusion-opacity": 0.9,
            },
          });
        } catch { /* sin edificios: el terreno sigue funcionando */ }
        /* Menú de capas en árbol (igual que el 2D). Cada hoja enciende o apaga
           una o varias capas de MapLibre (relleno + borde, o círculos). */
        const arbol = nuevoArbol();
        const capasDeHoja = {};
        const visible = (ids) => ids.some((id) => mapa3d.getLayer(id) && mapa3d.getLayoutProperty(id, "visibility") !== "none");
        const hoja = (grupo, id, nombre, muestra, n, idsCapas) => {
          capasDeHoja[id] = idsCapas;
          arbol.add(grupo, { id, nombre, muestra, n, activa: () => visible(idsCapas) });
        };
        if (mapa3d.getLayer("edificios-3d")) {
          hoja("territorio", "edificios", "Edificios 3D (OSM)", muestraArea("#B9AE98", "#EFE7D6"), null, ["edificios-3d"]);
        }

        /* Capas geográficas (inventario, planeamiento…): se drapean sobre el
           relieve; apagadas por defecto, como en el 2D. */
        const rellenos = [];
        const bajoEdificios = mapa3d.getLayer("edificios-3d") ? "edificios-3d" : undefined; /* drapeadas bajo los volúmenes */
        (capasGeo3d || []).forEach((fc) => {
          const cap = fc.capa;
          const src = "geo-" + cap.codigo;
          mapa3d.addSource(src, {
            type: "geojson",
            data: {
              type: "FeatureCollection",
              /* el id (UUID) va en propiedades: MapLibre solo admite ids numéricos */
              features: fc.features.map((f) => ({ type: "Feature", geometry: f.geometry, properties: { ...(f.properties || {}), _fid: f.id, _capa: cap.codigo } })),
            },
          });
          const ids = [];
          if (cap.tipo_geometria !== "linea") {
            mapa3d.addLayer({
              id: src + "-relleno", type: "fill", source: src, layout: { visibility: "none" },
              paint: { "fill-color": ["coalesce", ["get", "_color"], cap.color || "#7C6BF0"], "fill-opacity": Math.min(0.75, (cap.opacidad != null ? cap.opacidad : 0.35) + 0.1) },
            }, bajoEdificios);
            ids.push(src + "-relleno");
            rellenos.push(src + "-relleno");
          }
          mapa3d.addLayer({
            id: src + "-borde", type: "line", source: src, layout: { visibility: "none" },
            paint: { "line-color": cap.color_borde || "#3A2FA0", "line-width": cap.tipo_geometria === "linea" ? 3 : 1.2 },
          }, bajoEdificios);
          ids.push(src + "-borde");
          if (cap.tipo_geometria === "linea") rellenos.push(src + "-borde");
          hoja(grupoDeCapaGeo(cap), "geo-" + cap.codigo, nombreHojaGeo(cap),
            muestraArea(cap.color_borde || "#3A2FA0", cap.color || "#7C6BF0"), fc.features.length, ids);
        });
        const capaGeoPorCodigo = Object.fromEntries((capasGeo3d || []).map((fc) => [fc.capa.codigo, fc.capa]));

        /* Activos como círculos WebGL, una capa por tipo (escala a cientos de
           puntos sin coste por marcador) para poder conmutarlos por separado. */
        const features = [];
        capas.forEach((capa) => {
          capa.items.forEach((a) => {
            features.push({
              type: "Feature",
              geometry: { type: "Point", coordinates: [a.ll[1], a.ll[0]] },
              properties: { capa: capa.id, color: a.sem === "ok" ? capa.color : COLOR_ESTADO[a.sem], html: popupActivo(capa, a, docs3d) },
            });
          });
        });
        mapa3d.addSource("activos", { type: "geojson", data: { type: "FeatureCollection", features } });
        const puntosIds = [];
        capas.forEach((capa) => {
          if (!capa.disponible || !capa.items.length) return;
          const id = "activos-" + capa.id;
          mapa3d.addLayer({
            id, type: "circle", source: "activos", filter: ["==", ["get", "capa"], capa.id],
            layout: { visibility: capa.apagada ? "none" : "visible" },
            paint: {
              "circle-radius": capa.radio ? 4.5 : 6.5,
              "circle-color": ["get", "color"],
              "circle-stroke-width": capa.radio ? 1.2 : 2,
              "circle-stroke-color": "#fff",
            },
          });
          puntosIds.push(id);
          hoja(GRUPO_ACTIVO[capa.id] || "otras", "act-" + capa.id, capa.nombre, muestraPunto(capa.color), capa.items.length, [id]);
        });

        /* Clic: primero los puntos; si no hay, el elemento de capa debajo */
        mapa3d.on("click", (e) => {
          const vis = (ids) => ids.filter((id) => mapa3d.getLayoutProperty(id, "visibility") !== "none");
          const p = mapa3d.queryRenderedFeatures(e.point, { layers: vis(puntosIds) })[0];
          if (p) {
            new gl.Popup({ offset: 10 }).setLngLat(p.geometry.coordinates).setHTML(p.properties.html).addTo(mapa3d);
            return;
          }
          const f = vis(rellenos).length ? mapa3d.queryRenderedFeatures(e.point, { layers: vis(rellenos) })[0] : null;
          if (!f) return;
          const cap = capaGeoPorCodigo[f.properties._capa] || { nombre: "" };
          new gl.Popup({ offset: 6, maxWidth: "320px" }).setLngLat(e.lngLat)
            .setHTML(popupFeature(cap, f.properties, { id: f.properties._fid, lat: e.lngLat.lat, lon: e.lngLat.lng }, docs3d))
            .addTo(mapa3d);
        });
        const interactivas = () => puntosIds.concat(rellenos);
        mapa3d.on("mousemove", (e) => {
          const ids = interactivas().filter((id) => mapa3d.getLayoutProperty(id, "visibility") !== "none");
          const hay = ids.length && mapa3d.queryRenderedFeatures(e.point, { layers: ids }).length;
          mapa3d.getCanvas().style.cursor = hay ? "pointer" : "";
        });

        const caja = document.createElement("div");
        caja.className = "maplibregl-ctrl maplibregl-ctrl-group";
        arbol.montar(caja, {
          maxAlto: 560,
          alCambiar: (id, activa) => (capasDeHoja[id] || []).forEach((c) => {
            if (mapa3d.getLayer(c)) mapa3d.setLayoutProperty(c, "visibility", activa ? "visible" : "none");
          }),
        });
        mapa3d.addControl({ onAdd: () => caja, onRemove: () => caja.remove() }, "top-left");
      });
    } catch (e) {
      cont.innerHTML = '<div class="mini" style="color:#fff;padding:40px;text-align:center">Este navegador no soporta WebGL para la vista 3D: ' + esc(e.message || e) + "</div>";
      return;
    }
  }, 60);

  el.querySelectorAll("[data-vista3d]").forEach((b) =>
    b.addEventListener("click", () => {
      const v = VISTAS_3D[Number(b.dataset.vista3d)];
      if (mapa3d && v) mapa3d.flyTo({ center: v.c, zoom: v.z, pitch: v.p, bearing: v.b, duration: 2600 });
    }));
}

/* ================= DOCUMENTOS DEL TERRITORIO ================= */

const NOMBRE_TIPO_DOC = {
  recurso: "Recurso turístico", sensor: "Sensor IoT", cuadro: "Cuadro de alumbrado",
  contenedor: "Contenedor", movilidad: "Movilidad", camara: "Cámara CCTV",
  bandera: "Bandera de playa", estacion_aire: "Estación de aire",
  elemento_geo: "Elemento de capa (inventario, planeamiento…)", otro: "Otro",
};

function tamanoLegible(b) {
  if (b == null) return "—";
  if (b < 1024) return b + " B";
  if (b < 1024 * 1024) return (b / 1024).toFixed(0) + " KB";
  return (b / (1024 * 1024)).toFixed(1) + " MB";
}

async function descargarDocumento(id, nombre) {
  const resp = await fetchAuth("/documentos/" + id + "/archivo");
  if (!resp.ok) throw new Error("HTTP " + resp.status);
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = nombre || "documento";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

async function renderDocumentos(el) {
  el.innerHTML = sub("Documentos", "Documentos del territorio",
    "Cargando…", "") + '<div class="card"><div class="mini" style="color:var(--muted);padding:20px 0;text-align:center">Cargando documentos…</div></div>';

  const filtro = docFiltro;
  docFiltro = null; /* se consume una vez: al volver a entrar se ve todo */
  const ruta = filtro
    ? "/documentos?entidad_tipo=" + encodeURIComponent(filtro.tipo) + "&entidad_id=" + encodeURIComponent(filtro.id)
    : "/documentos";

  let datos, capas;
  try {
    [datos, capas] = await Promise.all([
      api.get(ruta),
      filtro ? Promise.resolve(null) : cargarActivos(), /* selector de punto solo en vista global */
    ]);
  } catch (e) {
    el.innerHTML = sub("Documentos", "Documentos del territorio", "", "") +
      '<div class="card"><div class="mini" style="color:var(--err);padding:26px 0;text-align:center">No se pudo cargar el listado: ' + esc(e.message || e) + "</div></div>";
    return;
  }
  const filas = datos.items || [];

  /* Selector de punto (vista global): todos los activos del gemelo */
  let opciones = "";
  if (capas) {
    opciones = capas.map((capa) => {
      const tipo = TIPO_DOC_POR_CAPA[capa.id] || "otro";
      const opts = capa.items.map((a) =>
        '<option value="' + esc(tipo + "|" + idEntidad(a) + "|" + a.nombre + "|" + (a.ll ? a.ll[0] : "") + "|" + (a.ll ? a.ll[1] : "")) + '">' +
        esc(a.nombre) + "</option>").join("");
      return opts ? '<optgroup label="' + esc(capa.nombre) + '">' + opts + "</optgroup>" : "";
    }).join("");
  }

  const cabecera = filtro
    ? "Documentos de «" + esc(filtro.nombre) + "» (" + esc(NOMBRE_TIPO_DOC[filtro.tipo] || filtro.tipo) + ")"
    : "Todos los documentos adjuntos a puntos del mapa";

  el.innerHTML = sub("Documentos", "Documentos del territorio",
    "Fichas técnicas, fotos, planos o cualquier fichero adjunto a los puntos del gemelo digital. Se adjuntan desde aquí o desde la ficha de cada punto en el mapa 2D/3D.",
    filtro ? '<button class="btn" id="doc-quitar-filtro">Ver todos</button>' : "") +
    '<div class="grid c7-5" style="margin-bottom:16px">' +
    '<div class="card card--pad0"><div style="padding:16px 16px 4px" class="card__h"><div><div class="card__t">' + cabecera +
    '</div><div class="card__s">' + (datos.total ?? filas.length) + " documento(s)</div></div></div>" +
    '<div class="tbl-wrap"><table class="tbl"><thead><tr><th>Punto</th><th>Documento</th><th>Tamaño</th><th>Fecha</th><th></th></tr></thead><tbody id="doc-tbody">' +
    (filas.map((d, i) =>
      "<tr><td style='white-space:normal;min-width:150px'><b>" + esc(d.entidad_nombre) + "</b><div class='mini' style='color:var(--muted)'>" +
      esc(NOMBRE_TIPO_DOC[d.entidad_tipo] || d.entidad_tipo) + "</div></td>" +
      "<td style='white-space:normal;min-width:170px'>" + esc(d.nombre_archivo) +
      (d.descripcion ? "<div class='mini' style='color:var(--muted)'>" + esc(d.descripcion) + "</div>" : "") + "</td>" +
      "<td class='mini tnum'>" + tamanoLegible(d.tamano_bytes) + "</td>" +
      "<td class='mini tnum'>" + new Date(d.created_at).toLocaleDateString("es-ES") + "</td>" +
      "<td style='white-space:nowrap'><button class='btn btn--sm' data-doc-dl='" + i + "'>Descargar</button> " +
      "<button class='btn btn--sm' data-doc-del='" + i + "'>Eliminar</button></td></tr>").join("") ||
      "<tr><td colspan='5' class='mini' style='text-align:center;padding:22px'>Sin documentos todavía — adjunta el primero desde el formulario</td></tr>") +
    "</tbody></table></div></div>" +
    '<div class="card"><div class="card__h"><div><div class="card__t">Adjuntar documento</div><div class="card__s">Cualquier tipo de fichero · máx. 25 MB</div></div></div>' +
    '<form id="doc-form">' +
    (filtro
      ? '<div class="mini" style="margin-bottom:10px">Se adjuntará a: <b>' + esc(filtro.nombre) + "</b></div>"
      : '<label class="mini" style="color:var(--muted)">Punto del mapa</label><select id="doc-ent" required style="width:100%;border:1.5px solid var(--line);border-radius:10px;padding:9px 12px;font-size:13.5px;font-family:inherit;margin:4px 0 12px">' +
        '<option value="">— Elige un punto —</option>' + opciones + "</select>") +
    '<label class="mini" style="color:var(--muted)">Fichero</label>' +
    '<input type="file" id="doc-file" required style="width:100%;margin:4px 0 12px;font-size:13px">' +
    '<label class="mini" style="color:var(--muted)">Descripción (opcional)</label>' +
    '<input type="text" id="doc-desc" maxlength="500" placeholder="Ficha técnica, plano, foto…" style="width:100%;border:1.5px solid var(--line);border-radius:10px;padding:9px 12px;font-size:13.5px;font-family:inherit;margin:4px 0 14px">' +
    '<button class="btn btn--pri" type="submit" style="width:100%">Adjuntar al punto</button>' +
    '<div class="mini" id="doc-msg" style="color:var(--muted);margin-top:10px"></div></form></div></div>';

  const qf = el.querySelector("#doc-quitar-filtro");
  if (qf) qf.onclick = () => { docFiltro = null; UI.rerenderD("gd-docs"); };

  el.querySelectorAll("[data-doc-dl]").forEach((b) => {
    b.onclick = async () => {
      const d = filas[Number(b.dataset.docDl)];
      try { await descargarDocumento(d.id, d.nombre_archivo); }
      catch (e) { if (UI.toast) UI.toast("No se pudo descargar: " + (e.message || e)); }
    };
  });
  el.querySelectorAll("[data-doc-del]").forEach((b) => {
    b.onclick = async () => {
      const d = filas[Number(b.dataset.docDel)];
      if (!window.confirm('¿Eliminar "' + d.nombre_archivo + '" de ' + d.entidad_nombre + "?")) return;
      const resp = await fetchAuth("/documentos/" + d.id, { method: "DELETE" });
      if (resp.ok) { invalidateCache("/documentos"); if (UI.toast) UI.toast("Documento eliminado"); docFiltro = filtro; UI.rerenderD("gd-docs"); }
      else if (UI.toast) UI.toast(resp.status === 403 ? "Tu rol no puede eliminar documentos" : "Error: " + (await mensajeError(resp)));
    };
  });

  el.querySelector("#doc-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const msg = el.querySelector("#doc-msg");
    let ent = filtro;
    if (!ent) {
      const v = el.querySelector("#doc-ent").value;
      if (!v) { msg.textContent = "Elige un punto del mapa."; return; }
      const [tipo, id, nombre, lat, lon] = v.split("|");
      ent = { tipo, id, nombre, lat: parseFloat(lat) || null, lon: parseFloat(lon) || null };
    }
    const fichero = el.querySelector("#doc-file").files[0];
    if (!fichero) { msg.textContent = "Elige un fichero."; return; }
    const fd = new FormData();
    fd.append("archivo", fichero);
    fd.append("entidad_tipo", ent.tipo);
    fd.append("entidad_id", ent.id);
    fd.append("entidad_nombre", ent.nombre);
    if (ent.lat != null) fd.append("latitud", String(ent.lat));
    if (ent.lon != null) fd.append("longitud", String(ent.lon));
    const desc = el.querySelector("#doc-desc").value.trim();
    if (desc) fd.append("descripcion", desc);
    msg.textContent = "Subiendo…";
    let resp;
    try { resp = await fetchAuth("/documentos", { method: "POST", body: fd }); }
    catch (e) { msg.textContent = "Error de conexión al subir el documento: " + (e.message || e); return; }
    if (resp.ok) {
      invalidateCache("/documentos"); /* el listado y los contadores de los popups, al día */
      if (UI.toast) UI.toast("Documento adjuntado a " + ent.nombre);
      docFiltro = filtro; UI.rerenderD("gd-docs");
    } else {
      msg.textContent = resp.status === 403
        ? "Tu rol no puede adjuntar documentos (administrador, gestor u operador)."
        : "Error: " + (await mensajeError(resp));
    }
  });
}

/* ================= SIMULADOR DE ESCENARIOS (Fase 3) ================= */

/* Eventos reales del calendario del municipio (petición del Ayuntamiento).
   Cada uno reparte su asistencia sobre la predicción base con el perfil de
   días propio del evento; el deslizador fija la asistencia esperada respecto
   a la escala documentada en los supuestos. */
function picoEvento(base, dias) {
  /* dias = [[desplazamiento respecto al centro del horizonte, peso], …] */
  const serie = base.slice();
  const centro = Math.floor(serie.length / 2);
  dias.forEach(([off, extra]) => {
    const i = centro + off;
    if (serie[i] != null) serie[i] = Math.round(serie[i] + extra);
  });
  return serie;
}

const ESCENARIOS = [
  {
    id: "desembarco_pirata",
    n: "Desembarco Pirata (San José · marzo)",
    d: "Recreación histórica del desembarco berberisco en la bahía de San José: mercado, pasacalles y batalla en la playa. Gran pico el día grande con arrastre de víspera y domingo.",
    param: "Asistencia esperada",
    supuesto: "Supuestos: 100% ≈ 6.000 asistentes (70% el día grande, 15% la víspera, 15% el domingo). Se proyecta sobre el centro del horizonte; el evento real es en marzo. Elasticidades pendientes de calibrar con la primera edición medida.",
    aplicar(base, p) {
      const a = 6000 * (p / 100);
      return {
        serie: picoEvento(base, [[-1, a * 0.15], [0, a * 0.7], [1, a * 0.15]]),
        nota: "Refuerzo recomendado: parking disuasorio y lanzadera a San José · pico +" + Math.round(a * 0.7) + " visitas",
      };
    },
  },
  {
    id: "noche_velas",
    n: "Noche de las Velas (Rodalquilar)",
    d: "Miles de velas iluminan el poblado minero de Rodalquilar en una sola noche de verano, con música y comercio local abierto.",
    param: "Asistencia esperada",
    supuesto: "Supuestos: 100% ≈ 5.000 asistentes concentrados en una única noche (85% el día, 15% la víspera). Elasticidades pendientes de calibrar.",
    aplicar(base, p) {
      const a = 5000 * (p / 100);
      return {
        serie: picoEvento(base, [[-1, a * 0.15], [0, a * 0.85]]),
        nota: "Concentración nocturna en un núcleo pequeño: plan de tráfico y aparcamiento en la ctra. del Playazo · pico +" + Math.round(a * 0.85) + " visitas",
      };
    },
  },
  {
    id: "festival_chio",
    n: "Conciertos de Campohermoso · Festival Chío",
    d: "Ciclo de conciertos en Campohermoso durante varias noches consecutivas, con público local y de municipios vecinos.",
    param: "Asistencia esperada",
    supuesto: "Supuestos: 100% ≈ 9.000 asistentes acumulados en 3 noches (30% · 40% · 30%). Elasticidades pendientes de calibrar.",
    aplicar(base, p) {
      const a = 9000 * (p / 100);
      return {
        serie: picoEvento(base, [[-1, a * 0.3], [0, a * 0.4], [1, a * 0.3]]),
        nota: "Tres noches seguidas en Campohermoso: reforzar limpieza y transporte nocturno · noche punta +" + Math.round(a * 0.4) + " visitas",
      };
    },
  },
  {
    id: "expolevante",
    n: "ExpoLevante (bienal · agricultura)",
    d: "Feria bienal de la agricultura intensiva en Campohermoso: expositores, profesionales del sector y público general durante cuatro jornadas.",
    param: "Asistencia esperada",
    supuesto: "Supuestos: 100% ≈ 40.000 visitantes acumulados en 4 jornadas diurnas (reparto 20% · 30% · 30% · 20%). Se celebra cada 2 años. Elasticidades pendientes de calibrar.",
    aplicar(base, p) {
      const a = 40000 * (p / 100);
      return {
        serie: picoEvento(base, [[-1, a * 0.2], [0, a * 0.3], [1, a * 0.3], [2, a * 0.2]]),
        nota: "Perfil profesional + general en horario diurno: presión sobre restauración y accesos de Campohermoso · jornada punta +" + Math.round(a * 0.3) + " visitas",
      };
    },
  },
  {
    id: "nijar_cup",
    n: "Níjar Cup / SuperCup (fútbol base)",
    d: "Campeonato de fútbol base con equipos desplazados: partidos durante varios días y familias alojadas en el municipio toda la semana.",
    param: "Asistencia esperada",
    supuesto: "Supuestos: 100% ≈ 3.500 personas/día (jugadores, técnicos y familias) durante 5 jornadas seguidas — demanda sostenida, no un pico. Elasticidades pendientes de calibrar.",
    aplicar(base, p) {
      const a = 3500 * (p / 100);
      return {
        serie: picoEvento(base, [[-2, a], [-1, a], [0, a], [1, a], [2, a]]),
        nota: "Demanda sostenida 5 días: ocupación hotelera y restauración en todo el municipio · +" + Math.round(a) + " visitas/día",
      };
    },
  },
];

async function renderSimulador(el) {
  el.innerHTML = sub("Simulador", "Simulador de escenarios «qué pasaría si»",
    "Los grandes eventos del calendario del municipio simulados sobre la predicción real de afluencia de la plataforma, comparando el resultado con la línea base.", "") +
    '<div class="card"><div class="mini" style="color:var(--muted);padding:20px 0;text-align:center">Cargando la predicción base…</div></div>';

  let base = null;
  try {
    const af = await api.get("/prediccion/afluencia?metrica=totem&horizonte_dias=14");
    base = (af.puntos || []).map((p) => p.valor_estimado ?? p.prediccion ?? p.valor ?? 0);
  } catch { /* sin predicción */ }

  if (!base || !base.length || !base.some((v) => v > 0)) {
    el.innerHTML = sub("Simulador", "Simulador de escenarios",
      "Fase 3 del gemelo digital.") +
      '<div class="card"><div class="mini" style="color:var(--muted);padding:26px 0;text-align:center">El simulador necesita la predicción de afluencia y aún no hay histórico suficiente para generarla.</div></div>';
    return;
  }

  const opciones = ESCENARIOS.map((e, i) => '<option value="' + i + '">' + esc(e.n) + "</option>").join("");
  el.innerHTML = sub("Simulador", "Simulador de escenarios «qué pasaría si»",
    "Eventos del calendario del municipio sobre la predicción real de afluencia (línea discontinua: base; línea sólida: escenario).", "") +
    '<div class="grid c7-5" style="margin-bottom:16px">' +
    '<div class="card"><div class="card__h"><div><div class="card__t">Escenario</div><div class="card__s" id="sim-desc"></div></div></div>' +
    '<select id="sim-esc" style="width:100%;border:1.5px solid var(--line);border-radius:10px;padding:10px 12px;font-size:14px;font-family:inherit;margin-bottom:14px">' + opciones + "</select>" +
    '<label class="mini" style="color:var(--muted)"><span id="sim-param-label">Intensidad</span>: <b id="sim-param-val">50</b>%</label>' +
    '<input type="range" id="sim-param" min="10" max="100" value="50" style="width:100%;margin:6px 0 14px">' +
    '<button class="btn btn--pri" id="sim-run" style="width:100%">Simular escenario</button>' +
    '<div class="mini" id="sim-supuesto" style="color:var(--muted);margin-top:12px"></div></div>' +
    '<div class="card"><div class="card__h"><div><div class="card__t">Impacto estimado</div><div class="card__s">Sobre los próximos 14 días</div></div></div><div id="sim-kpis" class="mini" style="color:var(--muted)">Ejecuta una simulación para ver el impacto.</div></div>' +
    "</div>" +
    '<div class="card"><div class="card__h"><div><div class="card__t">Afluencia prevista · base vs escenario</div><div class="card__s">Predicción real del modelo de la plataforma como línea base</div></div></div><div id="sim-chart">' +
    (U ? U.areaChart(base, { color: "blue", hpx: 190, h: 200 }) : "") + "</div></div>" +
    '<div class="mini" style="color:var(--muted);margin-top:8px">Simulador paramétrico (Fase 3 inicial): la línea base procede del modelo de predicción real; las elasticidades de cada escenario son supuestos documentados, pendientes de calibración con los datos de la primera temporada completa.</div>';

  const sel = el.querySelector("#sim-esc");
  const slider = el.querySelector("#sim-param");
  const pintarMeta = () => {
    const e = ESCENARIOS[Number(sel.value)];
    el.querySelector("#sim-desc").textContent = e.d;
    el.querySelector("#sim-param-label").textContent = e.param;
    el.querySelector("#sim-supuesto").textContent = e.supuesto;
  };
  pintarMeta();
  sel.addEventListener("change", pintarMeta);
  slider.addEventListener("input", () => { el.querySelector("#sim-param-val").textContent = slider.value; });

  el.querySelector("#sim-run").addEventListener("click", () => {
    const e = ESCENARIOS[Number(sel.value)];
    const p = Number(slider.value);
    const { serie, nota } = e.aplicar(base, p);
    const totalBase = base.reduce((a, b) => a + b, 0);
    const totalEsc = serie.reduce((a, b) => a + b, 0);
    const delta = totalBase ? ((totalEsc - totalBase) / totalBase) * 100 : 0;
    const pico = Math.max.apply(null, serie);
    const diaPico = serie.indexOf(pico) + 1;
    el.querySelector("#sim-chart").innerHTML = U.areaChart(serie, { color: delta >= 0 ? "teal" : "gold", hpx: 190, h: 200, compare: base });
    el.querySelector("#sim-kpis").innerHTML =
      '<div class="kv"><span class="k">Visitas base (14 días)</span><span class="v tnum">' + U.fmt(totalBase) + "</span></div>" +
      '<div class="kv"><span class="k">Visitas con escenario</span><span class="v tnum">' + U.fmt(totalEsc) + "</span></div>" +
      '<div class="kv"><span class="k">Variación</span><span class="v tnum" style="color:' + (delta >= 0 ? "var(--ok)" : "var(--err)") + '">' + (delta >= 0 ? "+" : "") + delta.toFixed(1) + "%</span></div>" +
      '<div class="kv"><span class="k">Pico del escenario</span><span class="v tnum">' + U.fmt(pico) + " (día " + diaPico + ")</span></div>" +
      '<div class="kv" style="align-items:flex-start"><span class="k">Lectura</span><span class="v mini" style="max-width:60%;text-align:right">' + esc(nota) + "</span></div>";
  });
}

/* ---------------- registro en la consola DTI ---------------- */

(function init() {
  DTI = window.__DTI;
  UI = window.UI;
  U = window.__U;
  if (!DTI || !DTI.DSECTIONS || !DTI.renderDSidebar || !UI) return setTimeout(init, 300);

  const main = document.getElementById("dti-main");
  const secciones = [
    { g: "Gemelo digital" },
    { id: "gd-mapa", n: "Gemelo vivo (2D)", i: "map", r: renderGemelo2D },
    { id: "gd-3d", n: "Vista 3D del territorio", i: "globe", r: renderGemelo3D },
    { id: "gd-sim", n: "Simulador de escenarios", i: "chart", r: renderSimulador },
    { id: "gd-docs", n: "Documentos del territorio", i: "folder", r: renderDocumentos },
  ];
  secciones.forEach((s) => {
    if (s.g) { DTI.DSECTIONS.push({ g: s.g }); return; }
    DTI.DSECTIONS.push({ id: s.id, n: s.n, i: s.i });
    DTI.DR[s.id] = s.r;
    if (main && !document.getElementById("dv-" + s.id)) {
      const sec = document.createElement("section");
      sec.className = "dview";
      sec.id = "dv-" + s.id;
      main.insertBefore(sec, main.lastElementChild);
    }
  });
  DTI.renderDSidebar();
})();
