/* Alumbrado · Consumo energético con datos reales de la telegestión WeLight (SOL-X).
   Sustituye la pantalla de demostración «Consumo energético» del vertical de
   alumbrado por /verticales/alumbrado/energia: kWh por mes (histórico desde
   2025), por día, por núcleo y por cuadro, la curva horaria del último día y
   la comparación con el mismo mes del año anterior (solo cuadros comunes).
   Sin datos de WeLight se queda la pantalla original. */

import { api, fetchAuth } from "./api-client.js?v=19";

const RUTA = "/verticales/alumbrado/energia";
const MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
const MESES_LARGO = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
  "septiembre", "octubre", "noviembre", "diciembre"];

let datos = null;
let filtro = { q: "", orden: "kwh", soloSubidas: false };

function esc(t) {
  return String(t == null ? "" : t).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function num(n, d) {
  if (n == null || isNaN(n)) return "—";
  const [ent, dec] = Math.abs(Number(n)).toFixed(d || 0).split(".");
  return (Number(n) < 0 ? "−" : "") + ent.replace(/\B(?=(\d{3})+(?!\d))/g, ".") + (dec ? "," + dec : "");
}
function pct(v) { return v == null ? "—" : (v > 0 ? "+" : "") + num(v, 1) + " %"; }
function colorVar(v) {
  if (v == null || Math.abs(v) < 0.5) return "";
  return v < 0 ? "color:var(--ok);font-weight:700" : "color:var(--err);font-weight:700";
}
function mesCorto(p) { return MESES[+p.slice(5, 7) - 1] + " " + p.slice(2, 4); }
function mesLargo(p) { return p ? MESES_LARGO[+p.slice(5, 7) - 1] + " de " + p.slice(0, 4) : ""; }
function fechaCorta(iso) { return iso ? iso.slice(8, 10) + "/" + iso.slice(5, 7) : ""; }

async function descargarCsv() {
  try {
    const r = await fetchAuth(RUTA + "/cuadros.csv");
    if (!r.ok) throw new Error("error " + r.status);
    const blob = await r.blob();
    const m = (r.headers.get("content-disposition") || "").match(/filename="([^"]+)"/);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = m ? m[1] : "alumbrado_consumo_cuadros.csv";
    a.click();
    URL.revokeObjectURL(a.href);
  } catch (e) {
    window.UI && UI.toast && UI.toast("No se pudo descargar: " + (e.message || e));
  }
}
window.__alumbradoEnergiaCsv = descargarCsv;

/* Barras mensuales con el mes incompleto más claro y título por barra */
function barrasMeses(meses) {
  const w = 640, h = 200, pad = 8, base = 22;
  const n = meses.length || 1;
  const max = Math.max(...meses.map((m) => m.kwh), 1) * 1.1;
  const gap = Math.max(3, 50 / n), bw = (w - 2 * pad - (n - 1) * gap) / n;
  let s = '<svg viewBox="0 0 ' + w + " " + h + '" style="width:100%;height:200px" preserveAspectRatio="none" role="img" aria-label="Consumo mensual del alumbrado">';
  meses.forEach((m, i) => {
    const x = pad + i * (bw + gap);
    const bh = (m.kwh / max) * (h - base - 8);
    s += '<rect x="' + x.toFixed(1) + '" y="' + (h - base - bh).toFixed(1) + '" width="' + bw.toFixed(1) + '" height="' + bh.toFixed(1) +
      '" rx="2" fill="#F0B429" opacity="' + (m.completo ? 1 : 0.4) + '"><title>' + mesCorto(m.periodo) + " · " + num(m.kwh) + " kWh · " + m.cuadros + " cuadros" +
      (m.completo ? "" : " (incompleto)") + "</title></rect>";
    if (n <= 14 || i % 2 === 0) s += '<text x="' + (x + bw / 2) + '" y="' + (h - 6) + '" font-size="10" fill="#9AA7BF" text-anchor="middle" font-family="Inter,sans-serif">' + mesCorto(m.periodo) + "</text>";
  });
  return s + "</svg>";
}

function tablaCuadros(d) {
  const sube = new Set(d.subidas || []);
  const q = filtro.q.trim().toLowerCase();
  let filas = (d.cuadros || []).filter((c) =>
    (!q || (c.codigo + " " + c.nombre + " " + c.zona).toLowerCase().includes(q)) &&
    (!filtro.soloSubidas || sube.has(c.codigo)));
  const orden = {
    kwh: (a, b) => b.kwh - a.kwh,
    var: (a, b) => (b.var_pct ?? -1e9) - (a.var_pct ?? -1e9),
    horas: (a, b) => (b.horas_encendido ?? -1) - (a.horas_encendido ?? -1),
    codigo: (a, b) => a.codigo.localeCompare(b.codigo),
  }[filtro.orden];
  filas = filas.slice().sort(orden);
  const cuerpo = filas.map((c) =>
    "<tr" + (sube.has(c.codigo) ? ' style="background:rgba(229,72,77,.06)"' : "") + ">" +
    "<td><b>" + esc(c.codigo) + "</b></td><td>" + esc(c.nombre) + "</td><td>" + esc(c.zona) + "</td>" +
    '<td class="tnum">' + num(c.kwh) + '</td><td class="tnum">' + num(c.coste_eur) + " €</td>" +
    '<td class="tnum">' + (c.kwh_anterior == null ? "—" : num(c.kwh_anterior)) + "</td>" +
    '<td class="tnum" style="' + colorVar(c.var_pct) + '">' + pct(c.var_pct) + "</td>" +
    '<td class="tnum">' + (c.horas_encendido == null ? "—" : num(c.horas_encendido, 1) + " h") + "</td>" +
    '<td class="tnum">' + c.dias + "</td></tr>").join("");
  return '<div class="tbl-wrap"><table class="tbl"><thead><tr><th>Cuadro</th><th>Nombre</th><th>Núcleo</th><th>kWh</th><th>Coste est.</th>' +
    "<th>kWh hace un año</th><th>Variación</th><th>Encendido medio</th><th>Días</th></tr></thead><tbody>" +
    (cuerpo || '<tr><td colspan="9" class="mini" style="color:var(--muted)">Ningún cuadro con ese filtro.</td></tr>') +
    "</tbody></table></div>";
}

function pintar(el, d) {
  const U = window.__U, X = window.__UI2;
  const fmtKpi = X.kpiCard, sub = X.subhead;
  const um = d.ultimo_mes, ia = d.interanual;
  let h = sub("Consumo energético", "Consumo energético del alumbrado",
    "Consumo real de cada cuadro de mando medido por la telegestión WeLight (SOL-X): histórico mensual, últimos días, núcleos y cuadros, con la comparación frente al mismo mes del año anterior.",
    '<button class="btn" onclick="window.__alumbradoEnergiaCsv()">' + U.icon("doc") + " Exportar cuadros (CSV)</button>");
  h += '<div class="grid g4" style="margin-bottom:16px">' +
    fmtKpi("Consumo de " + (um ? mesLargo(um.periodo) : "—"), um ? num(um.kwh / 1000, 1) + " <small>MWh</small>" : "—",
      um ? um.cuadros + " cuadros · " + num(d.coste_ultimo_mes_eur) + " € estimados" : "Sin mes completo todavía", "ic-teal", "bolt") +
    fmtKpi("Frente al año anterior", ia ? '<span style="' + colorVar(ia.var_pct) + '">' + pct(ia.var_pct) + "</span>" : "—",
      ia ? "Mismos " + ia.cuadros + " cuadros · " + mesCorto(ia.anterior) + ": " + num(ia.kwh_anterior / 1000, 1) + " MWh" : "Hace falta un año de datos", "ic-blue", "chart") +
    fmtKpi("Mes en curso", d.mes_en_curso ? num(d.mes_en_curso.kwh / 1000, 1) + " <small>MWh</small>" : "—",
      d.mes_en_curso ? d.dias_mes_en_curso + " días" + (d.proyeccion_mes_kwh ? " · al ritmo actual, " + num(d.proyeccion_mes_kwh / 1000, 1) + " MWh" : "") : "Sin datos este mes",
      "ic-violet", "clock") +
    fmtKpi("Acumulado " + (d.anio || ""), d.acumulado_anio_kwh ? num(d.acumulado_anio_kwh / 1000, 1) + " <small>MWh</small>" : "—",
      d.acumulado_anio_kwh ? "≈ " + num(d.acumulado_anio_kwh * d.precio_kwh_eur) + " € a " + num(d.precio_kwh_eur, 3) + " €/kWh" : "", "ic-gold", "euro") +
    "</div>";

  h += '<div class="grid c7-5" style="margin-bottom:16px">';
  h += '<div class="card"><div class="card__h"><div><div class="card__t">Consumo mensual</div><div class="card__s">kWh de todos los cuadros · ' +
    (d.meses.length ? mesCorto(d.meses[0].periodo) + " – " + mesCorto(d.meses[d.meses.length - 1].periodo) : "") +
    " · más claro: mes incompleto</div></div></div>" + barrasMeses(d.meses) +
    '<div class="mini" style="color:var(--muted);margin-top:6px">El número de cuadros con telegestión crece con el tiempo; la variación interanual compara solo los cuadros con el mes completo en los dos años.</div></div>';
  const zonas = (d.por_zona || []).slice(0, 8);
  const maxZ = zonas.length ? zonas[0].kwh : 1;
  h += '<div class="card"><div class="card__h"><div><div class="card__t">Consumo por núcleo</div><div class="card__s">' +
    (um ? mesLargo(um.periodo) : "") + " · kWh y coste estimado</div></div></div><div class=\"bars\">" +
    zonas.map((z) => U.barRow(esc(z.zona) + ' <small style="color:var(--muted)">(' + z.cuadros + ")</small>", num(z.kwh) + " · " + num(z.coste_eur) + " €", (z.kwh / maxZ) * 100, "#F0B429")).join("") +
    "</div></div></div>";

  h += '<div class="grid c7-5" style="margin-bottom:16px">';
  const dias = d.diario || [];
  h += '<div class="card"><div class="card__h"><div><div class="card__t">Últimos ' + dias.length + ' días</div><div class="card__s">kWh al día' +
    (dias.length ? " · " + dias[dias.length - 1].cuadros + " cuadros el " + fechaCorta(dias[dias.length - 1].fecha) : "") + "</div></div></div>" +
    (dias.length > 1 ? U.areaChart(dias.map((x) => x.kwh), { color: "orange", hpx: 200, h: 200, labels: dias.map((x, i) => (i % 5 === 0 || i === dias.length - 1 ? fechaCorta(x.fecha) : "")) }) : '<div class="mini">Sin datos diarios.</div>') +
    "</div>";
  const horas = d.horas_ultimo_dia || [];
  h += '<div class="card"><div class="card__h"><div><div class="card__t">Curva horaria</div><div class="card__s">' +
    (d.fecha_curva ? fechaCorta(d.fecha_curva) + " · kWh por hora local, todos los cuadros" : "Sin curva horaria") + "</div></div></div>" +
    (horas.length ? U.colChart(horas, { color: "gold", hpx: 200, h: 200, labels: horas.map((_, i) => (i % 4 === 0 ? i + "h" : null)) }) : "") +
    '<div class="mini" style="color:var(--muted);margin-top:6px">Consumo de día (8–17 h) apreciable = algún cuadro encendido fuera de horario.</div></div></div>';

  const nSube = (d.subidas || []).length;
  h += '<div class="card"><div class="card__h"><div><div class="card__t">Consumo por cuadro · ' + (um ? mesLargo(um.periodo) : "") + "</div>" +
    '<div class="card__s">' + (d.cuadros || []).length + " cuadros · " + (nSube ? nSube + " con una subida interanual a revisar (en rojo)" : "ninguna subida interanual a revisar") + "</div></div>" +
    '<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">' +
    '<input class="inp" id="ae-q" aria-label="Buscar cuadro o núcleo" placeholder="Buscar cuadro o núcleo" style="width:200px" value="' + esc(filtro.q) + '">' +
    '<select class="sel" id="ae-orden" aria-label="Ordenar cuadros">' +
    [["kwh", "Más consumo"], ["var", "Mayor subida"], ["horas", "Más horas encendido"], ["codigo", "Código"]]
      .map((o) => '<option value="' + o[0] + '"' + (filtro.orden === o[0] ? " selected" : "") + ">" + o[1] + "</option>").join("") +
    "</select>" +
    '<label class="layer" style="font-size:12px"><input type="checkbox" id="ae-sube"' + (filtro.soloSubidas ? " checked" : "") + "> Solo subidas</label></div></div>" +
    '<div id="ae-tabla">' + tablaCuadros(d) + "</div>" +
    '<div class="mini" style="color:var(--muted);margin-top:8px">Coste estimado = kWh × ' + num(d.precio_kwh_eur, 3) +
    " €/kWh. «kWh hace un año» solo si el cuadro tenía ese mes completo. Datos hasta el " + fechaCorta(d.ultimo_dia) + ".</div></div>";
  el.innerHTML = h;
  const repintar = () => { el.querySelector("#ae-tabla").innerHTML = tablaCuadros(d); };
  el.querySelector("#ae-q").addEventListener("input", (e) => { filtro.q = e.target.value; repintar(); });
  el.querySelector("#ae-orden").addEventListener("change", (e) => { filtro.orden = e.target.value; repintar(); });
  el.querySelector("#ae-sube").addEventListener("change", (e) => { filtro.soloSubidas = e.target.checked; repintar(); });
  U.animateBars(el);
}

/* Resumen del vertical: «Consumo mensual» y «Coste mensual» con el mes real */
function aplicarKpis(d) {
  const K = window.__D && window.__D.KPI;
  if (!K || !d || !d.ultimo_mes) return;
  K.kwhMonth = Math.round(d.ultimo_mes.kwh);
  K.costMonth = Math.round(d.coste_ultimo_mes_eur || 0);
  K.price = d.precio_kwh_eur;
  K.kwhNota = mesLargo(d.ultimo_mes.periodo) + (d.interanual ? " · " + pct(d.interanual.var_pct) + " vs año anterior" : "") + " · WeLight";
  K.costNota = num(d.precio_kwh_eur, 3) + " €/kWh · " + mesLargo(d.ultimo_mes.periodo);
}

function instalar() {
  const X = window.__UI2, UI = window.UI;
  if (!X || !X.RENDER || !window.__U || !UI) { setTimeout(instalar, 200); return; }
  const original = X.RENDER.energia;
  X.RENDER.energia = function (el) {
    if (datos && !datos.hay_datos) { original(el); return; }
    if (datos) { pintar(el, datos); return; }
    el.innerHTML = '<div class="card"><div class="mini">Cargando el consumo de la telegestión…</div></div>';
    cargar().then((d) => (d && d.hay_datos ? pintar(el, d) : original(el))).catch(() => original(el));
  };
  const precargar = () => {
    if (!sessionStorage.getItem("nijar.dti.access")) { setTimeout(precargar, 1500); return; }
    cargar().then((d) => {
      if (!d || !d.hay_datos) return;
      aplicarKpis(d);
      ["resumen", "energia"].forEach((id) => UI.rerender(id));
    }).catch(() => setTimeout(precargar, 60000));
  };
  setTimeout(precargar, 2500);
}

async function cargar() {
  if (!datos) datos = await api.get(RUTA);
  return datos;
}

instalar();
