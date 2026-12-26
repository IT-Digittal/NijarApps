/* Alumbrado público con datos reales.
   Sustituye las pantallas de demostración del vertical de alumbrado por las de
   la plataforma: inventario WeLight (luminarias y cuadros), telegestión SOL-X
   (comunicaciones, alarmas y consumo diario por cuadro) y el histórico de
   consumo desde 2025:
     Resumen ejecutivo, Alarmas, Inventario, Cuadros de mando, Consumo energético,
     Coste económico y Sostenibilidad.
   Las pantallas que aún no tienen fuente (mapa simulado, incidencias de
   mantenimiento, circuitos, luminarias individuales, programación, plan de
   renovación, informes…) se quedan como maqueta con un aviso visible.
   Sin datos reales (entorno de demostración) no cambia nada. */

import { api, fetchAuth } from "./api-client.js?v=19";

const BASE = "/verticales/alumbrado";
const MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
const MESES_LARGO = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
  "septiembre", "octubre", "noviembre", "diciembre"];
const MAQUETAS = ["mapa", "incidencias", "circuitos", "luminarias", "programacion", "renovacion", "informes", "documentacion", "configuracion"];
const TEC = { led: "LED", vsap: "VSAP", hm: "Halogenuro metálico", solar: "Solar", desconocida: "Sin dato" };

let datos = null; // /energia
let real = null; // { ov, cuadros, energia } cuando hay inventario real
let filtro = { q: "", orden: "kwh", soloSubidas: false };
let filtroCuadros = { q: "", estado: "", pagina: 1 };
let filtroInv = { zona: "", tecnologia: "", buscar: "", pagina: 1 };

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
function fechaHora(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleDateString("es-ES", { day: "2-digit", month: "2-digit" }) + " " + d.toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" });
}
function pl(n, uno, varios) { return num(n) + " " + (n === 1 ? uno : varios); }
const U = () => window.__U;
const X = () => window.__UI2;
function zonaNombre(id) {
  const z = real && (real.ov.zonas || []).find((x) => x.id === id);
  return z ? z.nombre : id || "—";
}
function aviso(texto) {
  return '<div class="card" style="margin-bottom:16px;border-left:4px solid var(--gold);background:#FFF9EB"><div class="mini" style="color:#7A5A00">' + texto + "</div></div>";
}

async function descargar(ruta, nombre) {
  try {
    const r = await fetchAuth(ruta);
    if (!r.ok) throw new Error("error " + r.status);
    const blob = await r.blob();
    const m = (r.headers.get("content-disposition") || "").match(/filename="([^"]+)"/);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = m ? m[1] : nombre;
    a.click();
    URL.revokeObjectURL(a.href);
  } catch (e) {
    window.UI && UI.toast && UI.toast("No se pudo descargar: " + (e.message || e));
  }
}
window.__alumbradoDescargar = descargar;
window.__alumbradoEnergiaCsv = () => descargar(BASE + "/energia/cuadros.csv", "alumbrado_consumo_cuadros.csv");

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

function pintarEnergia(el, d) {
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


/* ---------------- estado de los cuadros ---------------- */

function estadoCuadro(c) {
  if (c.comunicaciones === "sin comunicación") return "sincom";
  if (c.comunicaciones === "en línea") return (c.alarmas || []).length ? "alarma" : "linea";
  return "sintele";
}
const ESTADO_TXT = { linea: ["en línea", "ok"], alarma: ["con alarma", "warn"], sincom: ["sin comunicación", "err"], sintele: ["sin telegestión", "mut"] };
function badgeEstado(e) { return '<span class="bdg bdg-' + ESTADO_TXT[e][1] + '">' + ESTADO_TXT[e][0] + "</span>"; }
function cuentaEstados() {
  const n = { linea: 0, alarma: 0, sincom: 0, sintele: 0 };
  (real.cuadros || []).forEach((c) => { n[estadoCuadro(c)] += 1; });
  return n;
}
function kwhPorCuadro() {
  const m = {};
  ((real.energia && real.energia.cuadros) || []).forEach((c) => { m[c.codigo] = c; });
  return m;
}
function ahorroLed() {
  /* kWh/mes que consumiría de más un parque VSAP equivalente (estimado por potencia) */
  const ov = real.ov, e = real.energia;
  if (!e || !e.ultimo_mes || !ov.ahorro_energetico_pct) return null;
  const kwh = e.ultimo_mes.kwh * ov.ahorro_energetico_pct / (100 - ov.ahorro_energetico_pct);
  return { kwh, eur: kwh * e.precio_kwh_eur, co2_t_anio: (kwh * 12 * e.factor_co2_kg_kwh) / 1000 };
}

/* ---------------- RESUMEN EJECUTIVO ---------------- */

function pintarResumen(el) {
  const ov = real.ov, e = real.energia, n = cuentaEstados(), K = X().kpiCard;
  const tele = n.linea + n.alarma + n.sincom;
  const ah = ahorroLed();
  const um = e && e.ultimo_mes;
  let h = X().subhead("Resumen ejecutivo", "Centro de Control de Alumbrado Público",
    "Estado real de la red: inventario WeLight, telegestión SOL-X de los cuadros y consumo medido. Cada indicador lleva a su pantalla de detalle.",
    '<button class="btn btn--pri" onclick="UI.go(\'cuadros\')">' + U().icon("panel") + " Ver cuadros de mando</button>");

  h += '<div class="grid g4" style="margin-bottom:16px">' +
    K("Puntos de luz", num(ov.total_luminarias), num(ov.led) + " LED · " + num(ov.vsap) + " VSAP · " + num(ov.solar) + " solares" + (ov.otras ? " · " + num(ov.otras) + " otras" : ""), "ic-gold", "bulb", "UI.go('inventario')") +
    K("Parque LED", num(ov.pct_led, 1) + " <small>%</small>", num(ov.total_luminarias - ov.led - ov.solar) + " no LED (VSAP y otras) por renovar", "ic-ok", "leaf", "UI.go('inventario')") +
    K("Cuadros de mando", num(ov.cuadros_total), tele ? num(n.linea + n.alarma) + " en línea · " + num(n.sincom) + " sin comunicación · " + num(n.sintele) + " sin telegestión" : "Telegestión pendiente de conectar", "ic-navy", "panel", "UI.go('cuadros')") +
    K("Alarmas activas", num(ov.alarmas_cuadros), ov.telegestion_cuadros ? pl(n.alarma, "cuadro con alarma", "cuadros con alarma") + " · telegestión SOL-X" : "Con la telegestión", "ic-coral", "warn", "UI.go('alertas')") +
    K("Potencia instalada", num(ov.potencia_instalada_kw) + " <small>kW</small>", "LED " + num(ov.potencia_led_kw, 1) + " · VSAP " + num(ov.potencia_vsap_kw, 1) + (ov.potencia_otras_kw ? " · otras " + num(ov.potencia_otras_kw, 1) : "") + " kW", "ic-teal", "bolt", "UI.go('inventario')") +
    K("Consumo de " + (um ? mesLargo(um.periodo) : "último mes"), um ? num(um.kwh) + " <small>kWh</small>" : "—", e && e.interanual ? pct(e.interanual.var_pct) + " vs año anterior (mismos " + e.interanual.cuadros + " cuadros)" : (um ? um.cuadros + " cuadros" : "Sin consumo medido"), "ic-teal", "chart", "UI.go('energia')") +
    K("Coste estimado del mes", um ? num(e.coste_ultimo_mes_eur) + " €" : "—", e ? num(e.precio_kwh_eur, 3) + " €/kWh (precio de referencia)" : "", "ic-gold", "euro", "UI.go('costes')") +
    K("Ahorro del LED", num(ov.ahorro_energetico_pct, 1) + " <small>%</small>", ah ? "≈ " + num(ah.kwh) + " kWh y " + num(ah.eur) + " € al mes frente a VSAP · estimado" : "frente a un parque VSAP · estimado", "ic-ok", "leaf", "UI.go('sostenibilidad')") +
    "</div>";

  h += '<div class="grid c7-5" style="margin-bottom:16px">';
  const pctLinea = tele ? (100 * (n.linea + n.alarma)) / tele : 0;
  h += '<div class="card"><div class="card__h"><div><div class="card__t">Telegestión de los cuadros</div><div class="card__s">SOL-X · ' +
    (tele ? num(tele) + " de " + num(ov.cuadros_total) + " cuadros emparejados" : "sin cuadros emparejados") + "</div></div></div>";
  if (tele) {
    h += '<div class="bars">' +
      U().barRow("En línea", num(n.linea), (100 * n.linea) / tele, "var(--ok)", "UI.__cuadrosFiltro('linea')") +
      U().barRow("Con alarma", num(n.alarma), (100 * n.alarma) / tele, "var(--gold)", "UI.__cuadrosFiltro('alarma')") +
      U().barRow("Sin comunicación", num(n.sincom), (100 * n.sincom) / tele, "var(--err)", "UI.__cuadrosFiltro('sincom')") +
      U().barRow("Sin telegestión", num(n.sintele), (100 * n.sintele) / ov.cuadros_total, "#9AA7BF", "UI.__cuadrosFiltro('sintele')") +
      "</div>" +
      '<div style="display:flex;gap:8px;margin-top:14px;flex-wrap:wrap">' +
      '<span class="bdg bdg-' + (pctLinea >= 95 ? "ok" : pctLinea >= 85 ? "warn" : "err") + '">' + num(pctLinea, 1) + " % de los cuadros en línea</span>" +
      (n.sincom ? '<span class="bdg bdg-err">' + pl(n.sincom, "cuadro sin comunicación", "cuadros sin comunicación") + "</span>" : "") +
      (n.sintele ? '<span class="bdg bdg-mut">' + pl(n.sintele, "cuadro del inventario sin telegestión", "cuadros del inventario sin telegestión") + "</span>" : "") +
      "</div>";
  } else {
    h += '<div class="mini" style="color:var(--muted)">Los cuadros del inventario aún no tienen telegestión conectada: comunicaciones y alarmas llegarán con SOL-X.</div>';
  }
  h += "</div>";
  const horas = (e && e.horas_ultimo_dia) || [];
  const totalDia = horas.reduce((a, b) => a + b, 0);
  h += '<div class="card"><div class="card__h"><div><div class="card__t">Consumo del último día</div><div class="card__s">' +
    (e && e.fecha_curva ? fechaCorta(e.fecha_curva) + " · kWh por hora local, todos los cuadros" : "Sin curva horaria") + "</div></div></div>";
  if (horas.length) {
    const pico = Math.max(...horas);
    h += '<div style="display:flex;align-items:baseline;gap:10px"><span class="tnum" style="font-size:30px;font-weight:800">' + num(totalDia) +
      '</span><span style="color:var(--muted);font-weight:700">kWh</span><span class="bdg bdg-info" style="margin-left:auto">pico ' + num(pico) + " kW medios</span></div>" +
      U().areaChart(horas, { color: "orange", hpx: 150, labels: horas.map((_, i) => (i % 4 === 0 ? i + "h" : "")) }) +
      '<div class="mini" style="color:var(--muted)">Telegestión SOL-X: se actualiza una vez al día con el consumo de ayer (no es tiempo real).</div>';
  }
  h += "</div></div>";

  h += '<div class="grid c7-5" style="margin-bottom:16px">';
  const zonas = (ov.zonas || []).slice(0, 10);
  const maxZ = zonas.length ? zonas[0].luminarias : 1;
  h += '<div class="card"><div class="card__h"><div><div class="card__t">Puntos de luz por núcleo</div><div class="card__s">Los ' + zonas.length + " con más luminarias de " + (ov.zonas || []).length + ' · % LED</div></div><button class="btn btn--sm" onclick="UI.go(\'inventario\')">Inventario completo</button></div><div class="bars">' +
    zonas.map((z) => U().barRow(esc(z.nombre), num(z.luminarias) + " · " + num(z.luminarias ? (100 * z.led) / z.luminarias : 0) + " % LED", (z.luminarias / maxZ) * 100, "var(--gold)", "UI.__invZona('" + esc(z.id) + "')")).join("") +
    "</div></div>";
  h += '<div class="card"><div class="card__h"><div><div class="card__t">Últimas alarmas</div><div class="card__s">Telegestión SOL-X · 7 días</div></div><button class="btn btn--sm" onclick="UI.go(\'alertas\')">Ver todas</button></div><div id="ar-alarmas"><div class="mini">Cargando…</div></div></div>';
  h += "</div>";
  h += '<div class="card"><div class="card__h"><div><div class="card__t">Recomendaciones</div><div class="card__s">Motor de recomendaciones de la plataforma · área Alumbrado público</div></div></div><div id="ar-recs"><div class="mini">Cargando…</div></div></div>';
  el.innerHTML = h;
  U().animateBars(el);
  cargarAlarmas(7, 6).then((items) => {
    const c = el.querySelector("#ar-alarmas");
    if (c) c.innerHTML = listaAlarmas(items, "Sin alarmas ni pérdidas de comunicación en los últimos 7 días.");
  });
  api.get("/direccion/recomendaciones").then((recs) => {
    const c = el.querySelector("#ar-recs");
    if (!c) return;
    const mias = (recs || []).filter((r) => (r.area || "").toLowerCase().includes("alumbrado"));
    c.innerHTML = mias.length ? '<div class="grid g2">' + mias.slice(0, 4).map((r) =>
      '<div class="rec"><div class="rec__top">' + U().prioBadge(r.prioridad === "informativa" ? "baja" : r.prioridad) + '<span class="rec__t">' + esc(r.titulo) + "</span></div>" +
      '<div class="rec__d">' + esc(r.justificacion) + '</div><div class="rec__meta"><span>Impacto: <b>' + esc(r.impacto) + "</b></span></div>" +
      '<div class="rec__d" style="margin-top:6px"><b>Acción:</b> ' + esc(r.accion) + "</div></div>").join("") + "</div>"
      : '<div class="mini" style="color:var(--muted)">Sin recomendaciones abiertas para el alumbrado.</div>';
  }).catch(() => {
    const c = el.querySelector("#ar-recs");
    if (c) c.closest(".card").remove();
  });
}

/* ---------------- ALARMAS ---------------- */

async function cargarAlarmas(dias, limite) {
  const desde = new Date(Date.now() - dias * 86400000).toISOString();
  try {
    const r = await api.get(BASE + "/registros?incluir_demo=false&desde=" + encodeURIComponent(desde) + "&page_size=" + limite);
    return (r.items || []).filter((x) => x.tipo === "alarma" || x.tipo === "estado");
  } catch { return []; }
}
function listaAlarmas(items, vacio) {
  if (!items.length) return '<div class="mini" style="color:var(--muted)">' + vacio + "</div>";
  return items.map((r) =>
    '<div class="kv"><span class="k"><b style="color:var(--blue)">' + esc(r.activo_codigo || "—") + "</b> · " + esc(r.mensaje) +
    '<br><span style="font-size:11.5px">' + fechaHora(r.momento) + (r.activo_nombre ? " · " + esc(r.activo_nombre) : "") + "</span></span>" +
    '<span class="v"><span class="bdg bdg-' + (r.severidad === "critico" ? "err" : r.severidad === "aviso" ? "warn" : "info") + '">' +
    (r.severidad === "critico" ? "crítica" : r.severidad) + "</span></span></div>").join("");
}
function pintarAlarmas(el) {
  const n = cuentaEstados();
  const conAlarma = (real.cuadros || []).filter((c) => (c.alarmas || []).length);
  const sinCom = (real.cuadros || []).filter((c) => estadoCuadro(c) === "sincom");
  let h = X().subhead("Alarmas", "Alarmas de la telegestión",
    "Alarmas activas y pérdidas de comunicación de los cuadros según la telegestión SOL-X (se revisan cada 5 minutos). El histórico completo, con filtros y CSV, está en Registros.",
    '<button class="btn" onclick="UI.go(\'registros\')">' + U().icon("bell") + " Abrir Registros</button>");
  h += '<div class="grid g4" style="margin-bottom:16px">' +
    X().kpiCard("Alarmas activas", num(real.ov.alarmas_cuadros), pl(n.alarma, "cuadro afectado", "cuadros afectados"), "ic-coral", "warn") +
    X().kpiCard("Sin comunicación", num(n.sincom), "cuadros cuya UCA no comunica", "ic-err", "warn", "UI.__cuadrosFiltro('sincom')") +
    X().kpiCard("En línea", num(n.linea + n.alarma), "de " + num(n.linea + n.alarma + n.sincom) + " con telegestión", "ic-ok", "panel", "UI.__cuadrosFiltro('linea')") +
    X().kpiCard("Sin telegestión", num(n.sintele), "cuadros del inventario no emparejados", "ic-navy", "panel", "UI.__cuadrosFiltro('sintele')") + "</div>";
  h += '<div class="grid c7-5">';
  h += '<div class="card"><div class="card__h"><div><div class="card__t">Últimos 7 días</div><div class="card__s">Alarmas y cambios de comunicación</div></div></div><div id="al-lista"><div class="mini">Cargando…</div></div></div>';
  h += '<div class="card"><div class="card__h"><div><div class="card__t">Cuadros que requieren revisión</div><div class="card__s">' + pl(conAlarma.length + sinCom.length, "cuadro", "cuadros") + "</div></div></div>" +
    (conAlarma.concat(sinCom).slice(0, 15).map((c) =>
      '<div class="kv"><span class="k"><b style="color:var(--blue)">' + esc(c.codigo) + "</b> · " + esc(c.nombre) + '<br><span style="font-size:11.5px">' +
      esc((c.alarmas || []).join(", ") || "última comunicación " + fechaHora(c.ultima_comunicacion)) + "</span></span>" +
      '<span class="v">' + badgeEstado(estadoCuadro(c)) + "</span></div>").join("") || '<div class="mini" style="color:var(--muted)">Todos los cuadros con telegestión comunican y sin alarmas.</div>') +
    "</div></div>";
  el.innerHTML = h;
  cargarAlarmas(7, 100).then((items) => {
    const c = el.querySelector("#al-lista");
    if (c) c.innerHTML = listaAlarmas(items, "Sin alarmas ni pérdidas de comunicación en los últimos 7 días.");
  });
}

/* ---------------- CUADROS DE MANDO ---------------- */

const POR_PAGINA = 25;
function tablaCuadrosMando() {
  const q = filtroCuadros.q.trim().toLowerCase();
  const kwh = kwhPorCuadro();
  const filas = (real.cuadros || []).filter((c) =>
    (!filtroCuadros.estado || estadoCuadro(c) === filtroCuadros.estado) &&
    (!q || (c.codigo + " " + c.nombre + " " + zonaNombre(c.zona_id) + " " + (c.ubicacion || "")).toLowerCase().includes(q)));
  const paginas = Math.max(1, Math.ceil(filas.length / POR_PAGINA));
  filtroCuadros.pagina = Math.min(filtroCuadros.pagina, paginas);
  const ini = (filtroCuadros.pagina - 1) * POR_PAGINA;
  const cuerpo = filas.slice(ini, ini + POR_PAGINA).map((c) => {
    const k = kwh[c.codigo];
    return "<tr><td><b>" + esc(c.codigo) + "</b></td><td>" + esc(c.nombre) + "</td><td>" + esc(zonaNombre(c.zona_id)) + "</td>" +
      '<td class="tnum">' + num(c.potencia_kw, 1) + "</td><td>" + badgeEstado(estadoCuadro(c)) + "</td>" +
      '<td class="tnum">' + (c.ultima_comunicacion ? fechaHora(c.ultima_comunicacion) : "—") + "</td>" +
      "<td>" + esc((c.alarmas || []).join(", ") || "—") + "</td>" +
      '<td class="tnum">' + (k ? num(k.kwh) : "—") + '</td><td class="tnum" style="' + colorVar(k && k.var_pct) + '">' + (k ? pct(k.var_pct) : "—") + "</td></tr>";
  }).join("");
  return '<div class="tbl-wrap"><table class="tbl"><thead><tr><th>Cuadro</th><th>Nombre</th><th>Núcleo</th><th>kW</th><th>Telegestión</th><th>Última comunicación</th><th>Alarmas</th><th>kWh mes</th><th>vs año ant.</th></tr></thead><tbody>' +
    (cuerpo || '<tr><td colspan="9" class="mini" style="color:var(--muted)">Ningún cuadro con ese filtro.</td></tr>') + "</tbody></table></div>" +
    '<div style="display:flex;gap:10px;align-items:center;justify-content:flex-end;margin-top:10px" class="mini">' + num(filas.length) + " cuadros · página " + filtroCuadros.pagina + " de " + paginas +
    ' <button class="btn btn--sm" ' + (filtroCuadros.pagina <= 1 ? "disabled" : "") + ' data-pag="-1">Anterior</button><button class="btn btn--sm" ' + (filtroCuadros.pagina >= paginas ? "disabled" : "") + ' data-pag="1">Siguiente</button></div>';
}
function pintarCuadros(el) {
  const n = cuentaEstados(), e = real.energia;
  let h = X().subhead("Cuadros de mando", "Cuadros de mando",
    num(real.ov.cuadros_total) + " cuadros del inventario WeLight. Telegestión SOL-X: comunicaciones y alarmas cada 5 minutos y consumo diario de cada cuadro" + (e && e.ultimo_mes ? " (kWh de " + mesLargo(e.ultimo_mes.periodo) + ")" : "") + ".",
    '<button class="btn" onclick="window.__alumbradoDescargar(\'' + BASE + '/cuadros.csv\',\'alumbrado_cuadros.csv\')">' + U().icon("doc") + " Exportar (CSV)</button>");
  h += '<div class="grid g4" style="margin-bottom:16px">' +
    X().kpiCard("En línea", num(n.linea), "sin alarmas", "ic-ok", "panel", "UI.__cuadrosFiltro('linea')") +
    X().kpiCard("Con alarma", num(n.alarma), num(real.ov.alarmas_cuadros) + " alarmas activas", "ic-coral", "warn", "UI.__cuadrosFiltro('alarma')") +
    X().kpiCard("Sin comunicación", num(n.sincom), "la UCA no comunica", "ic-err", "warn", "UI.__cuadrosFiltro('sincom')") +
    X().kpiCard("Sin telegestión", num(n.sintele), "en el inventario, sin emparejar con SOL-X", "ic-navy", "panel", "UI.__cuadrosFiltro('sintele')") + "</div>";
  h += '<div class="card"><div class="card__h"><div><div class="card__t">Listado de cuadros</div><div class="card__s">Pulsa los indicadores de arriba para filtrar</div></div>' +
    '<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">' +
    '<input class="inp" id="cm-q" aria-label="Buscar cuadro" placeholder="Buscar cuadro, núcleo o calle" style="width:220px" value="' + esc(filtroCuadros.q) + '">' +
    '<select class="sel" id="cm-estado" aria-label="Filtrar por estado"><option value="">Todos los estados</option>' +
    Object.keys(ESTADO_TXT).map((k) => '<option value="' + k + '"' + (filtroCuadros.estado === k ? " selected" : "") + ">" + ESTADO_TXT[k][0] + "</option>").join("") +
    '</select></div></div><div id="cm-tabla">' + tablaCuadrosMando() + "</div></div>";
  el.innerHTML = h;
  const repintar = () => { el.querySelector("#cm-tabla").innerHTML = tablaCuadrosMando(); };
  el.querySelector("#cm-q").addEventListener("input", (ev) => { filtroCuadros.q = ev.target.value; filtroCuadros.pagina = 1; repintar(); });
  el.querySelector("#cm-estado").addEventListener("change", (ev) => { filtroCuadros.estado = ev.target.value; filtroCuadros.pagina = 1; repintar(); });
  el.querySelector("#cm-tabla").addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-pag]");
    if (b) { filtroCuadros.pagina += +b.dataset.pag; repintar(); }
  });
}

/* ---------------- INVENTARIO (luminarias) ---------------- */

async function tablaInventario(cont) {
  cont.innerHTML = '<div class="mini">Cargando luminarias…</div>';
  const p = new URLSearchParams({ page: filtroInv.pagina, page_size: POR_PAGINA });
  if (filtroInv.zona) p.set("zona", filtroInv.zona);
  if (filtroInv.tecnologia) p.set("tecnologia", filtroInv.tecnologia);
  if (filtroInv.buscar.trim()) p.set("buscar", filtroInv.buscar.trim());
  let r;
  try { r = await api.get(BASE + "/luminarias?" + p.toString()); } catch (e) {
    cont.innerHTML = '<div class="mini" style="color:var(--err)">No se pudo cargar: ' + esc(e.message || e) + "</div>";
    return;
  }
  const paginas = Math.max(1, Math.ceil(r.total / POR_PAGINA));
  cont.innerHTML = '<div class="tbl-wrap"><table class="tbl"><thead><tr><th>Código</th><th>Núcleo</th><th>Cuadro</th><th>Dirección</th><th>Tecnología</th><th>Potencia</th><th>Modelo</th><th>Año</th></tr></thead><tbody>' +
    (r.items.map((l) => "<tr><td><b>" + esc(l.codigo) + "</b></td><td>" + esc(zonaNombre(l.zona_id)) + "</td><td>" + esc(l.cuadro_codigo || "—") + "</td><td>" + esc(l.direccion || "—") +
      "</td><td>" + esc(TEC[l.tecnologia] || l.tecnologia) + '</td><td class="tnum">' + num(l.potencia_w) + " W</td><td>" + esc(l.marca_modelo || "—") + '</td><td class="tnum">' + (l.anio_instalacion || "—") + "</td></tr>").join("") ||
      '<tr><td colspan="8" class="mini" style="color:var(--muted)">Ninguna luminaria con ese filtro.</td></tr>') +
    "</tbody></table></div>" +
    '<div style="display:flex;gap:10px;align-items:center;justify-content:flex-end;margin-top:10px" class="mini">' + num(r.total) + " luminarias · página " + filtroInv.pagina + " de " + num(paginas) +
    ' <button class="btn btn--sm" ' + (filtroInv.pagina <= 1 ? "disabled" : "") + ' data-pag="-1">Anterior</button><button class="btn btn--sm" ' + (filtroInv.pagina >= paginas ? "disabled" : "") + ' data-pag="1">Siguiente</button></div>';
}
function pintarInventario(el) {
  const ov = real.ov;
  let h = X().subhead("Inventario", "Inventario de alumbrado",
    "Inventario WeLight: " + num(ov.total_luminarias) + " puntos de luz en " + num(ov.cuadros_total) + " cuadros y " + (ov.zonas || []).length + " núcleos. Sin telegestión punto a punto, el estado de cada luminaria no se conoce todavía.",
    '<button class="btn" onclick="window.__alumbradoDescargar(\'' + BASE + '/luminarias.csv\',\'alumbrado_luminarias.csv\')">' + U().icon("doc") + " Exportar (CSV)</button>");
  h += '<div class="grid g4" style="margin-bottom:16px">' +
    X().kpiCard("LED", num(ov.led), num(ov.pct_led, 1) + " % · " + num(ov.potencia_led_kw, 1) + " kW", "ic-ok", "bulb") +
    X().kpiCard("VSAP", num(ov.vsap), num(ov.potencia_vsap_kw, 1) + " kW · a renovar", "ic-gold", "bulb") +
    X().kpiCard("Otras tecnologías", num(ov.otras), "halogenuro metálico o sin dato" + (ov.potencia_otras_kw ? " · " + num(ov.potencia_otras_kw, 1) + " kW" : ""), "ic-violet", "bulb") +
    X().kpiCard("Solares", num(ov.solar), "no consumen de la red", "ic-teal", "leaf") + "</div>";
  h += '<div class="card"><div class="card__h"><div><div class="card__t">Luminarias</div><div class="card__s">Filtra por núcleo, tecnología o texto (código, calle, modelo)</div></div>' +
    '<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">' +
    '<select class="sel" id="inv-zona" aria-label="Núcleo"><option value="">Todos los núcleos</option>' +
    (ov.zonas || []).slice().sort((a, b) => a.nombre.localeCompare(b.nombre)).map((z) => '<option value="' + esc(z.id) + '"' + (filtroInv.zona === z.id ? " selected" : "") + ">" + esc(z.nombre) + " (" + num(z.luminarias) + ")</option>").join("") +
    '</select><select class="sel" id="inv-tec" aria-label="Tecnología"><option value="">Todas las tecnologías</option>' +
    Object.keys(TEC).map((t) => '<option value="' + t + '"' + (filtroInv.tecnologia === t ? " selected" : "") + ">" + TEC[t] + "</option>").join("") +
    '</select><input class="inp" id="inv-q" aria-label="Buscar luminaria" placeholder="Buscar" style="width:180px" value="' + esc(filtroInv.buscar) + '"></div></div><div id="inv-tabla"></div></div>';
  el.innerHTML = h;
  const cont = el.querySelector("#inv-tabla");
  const recargar = () => tablaInventario(cont);
  let t = null;
  el.querySelector("#inv-zona").addEventListener("change", (ev) => { filtroInv.zona = ev.target.value; filtroInv.pagina = 1; recargar(); });
  el.querySelector("#inv-tec").addEventListener("change", (ev) => { filtroInv.tecnologia = ev.target.value; filtroInv.pagina = 1; recargar(); });
  el.querySelector("#inv-q").addEventListener("input", (ev) => { filtroInv.buscar = ev.target.value; filtroInv.pagina = 1; clearTimeout(t); t = setTimeout(recargar, 350); });
  cont.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-pag]");
    if (b) { filtroInv.pagina += +b.dataset.pag; recargar(); }
  });
  recargar();
}

/* ---------------- COSTES ---------------- */

function pintarCostes(el) {
  const e = real.energia, ov = real.ov, ah = ahorroLed();
  if (!e || !e.hay_datos || !e.ultimo_mes) { el.innerHTML = aviso("Sin consumo medido todavía: los costes llegarán con el primer mes completo de la telegestión."); return; }
  const completos = e.meses.filter((m) => m.completo).slice(-12);
  const kwh12 = completos.reduce((a, m) => a + m.kwh, 0);
  const porCuadro = (e.cuadros || []).slice(0, 8);
  const zonas = (e.por_zona || []).slice(0, 8);
  const maxZ = zonas.length ? zonas[0].coste_eur : 1, maxC = porCuadro.length ? porCuadro[0].coste_eur : 1;
  let h = X().subhead("Coste económico", "Coste económico del alumbrado",
    "Coste estimado con el consumo real de cada cuadro (telegestión SOL-X) y un precio de referencia de " + num(e.precio_kwh_eur, 3) + " €/kWh. La factura real por CUPS llegará con la facturación de la telegestión o de Datadis.", "");
  h += '<div class="grid g4" style="margin-bottom:16px">' +
    X().kpiCard("Coste de " + mesLargo(e.ultimo_mes.periodo), num(e.coste_ultimo_mes_eur) + " €", num(e.ultimo_mes.kwh) + " kWh · " + e.ultimo_mes.cuadros + " cuadros", "ic-gold", "euro") +
    X().kpiCard("Últimos " + completos.length + " meses", num(kwh12 * e.precio_kwh_eur) + " €", num(kwh12 / 1000, 1) + " MWh medidos", "ic-navy", "chart") +
    X().kpiCard("Coste por punto de luz", num(e.coste_ultimo_mes_eur / (ov.total_luminarias - ov.solar || 1), 2) + " <small>€/mes</small>", "sin contar las solares", "ic-violet", "bulb") +
    X().kpiCard("Ahorro del LED", ah ? num(ah.eur) + " <small>€/mes</small>" : "—", "frente a un parque VSAP equivalente · estimado", "ic-ok", "leaf") + "</div>";
  h += '<div class="grid c7-5">';
  h += '<div class="card"><div class="card__h"><div><div class="card__t">Coste por núcleo</div><div class="card__s">' + mesLargo(e.ultimo_mes.periodo) + " · €</div></div></div><div class=\"bars\">" +
    zonas.map((z) => U().barRow(esc(z.zona), num(z.coste_eur) + " €", (z.coste_eur / maxZ) * 100, "var(--gold)")).join("") + "</div></div>";
  h += '<div class="card"><div class="card__h"><div><div class="card__t">Cuadros con más coste</div><div class="card__s">' + mesLargo(e.ultimo_mes.periodo) + '</div></div><button class="btn btn--sm" onclick="UI.go(\'energia\')">Todos los cuadros</button></div><div class="bars">' +
    porCuadro.map((c) => U().barRow(esc(c.codigo) + ' <small style="color:var(--muted)">' + esc(c.nombre) + "</small>", num(c.coste_eur) + " €", (c.coste_eur / maxC) * 100, "var(--navy)")).join("") + "</div></div>";
  h += "</div>";
  el.innerHTML = h;
  U().animateBars(el);
}

/* ---------------- SOSTENIBILIDAD ---------------- */

function pintarSostenibilidad(el) {
  const e = real.energia, ov = real.ov, ah = ahorroLed();
  const completos = e && e.hay_datos ? e.meses.filter((m) => m.completo).slice(-12) : [];
  const kwh12 = completos.reduce((a, m) => a + m.kwh, 0);
  const co2 = e ? (kwh12 * e.factor_co2_kg_kwh) / 1000 : null;
  const puntos = ov.total_luminarias - ov.solar;
  let h = X().subhead("Sostenibilidad", "Sostenibilidad y eficiencia",
    "Indicadores ambientales con el consumo medido y el inventario real. Las emisiones usan el factor de la red eléctrica configurado (" + (e ? num(e.factor_co2_kg_kwh, 2) : "—") + " kg CO₂/kWh); el ahorro del LED es una estimación por potencia instalada.", "");
  h += '<div class="grid g4" style="margin-bottom:16px">' +
    X().kpiCard("Parque LED", num(ov.pct_led, 1) + " <small>%</small>", num(ov.led) + " de " + num(ov.total_luminarias) + " puntos de luz", "ic-ok", "leaf") +
    X().kpiCard("Emisiones (" + completos.length + " meses)", co2 != null && completos.length ? num(co2, 1) + " <small>t CO₂</small>" : "—", completos.length ? num(kwh12 / 1000, 1) + " MWh consumidos" : "Sin consumo medido", "ic-navy", "chart") +
    X().kpiCard("CO₂ evitado por el LED", ah ? num(ah.co2_t_anio, 1) + " <small>t/año</small>" : "—", "frente a un parque VSAP equivalente · estimado", "ic-ok", "leaf") +
    X().kpiCard("Consumo por punto de luz", e && e.ultimo_mes ? num(e.ultimo_mes.kwh / (puntos || 1), 1) + " <small>kWh/mes</small>" : "—", e && e.ultimo_mes ? mesLargo(e.ultimo_mes.periodo) : "", "ic-teal", "bulb") + "</div>";
  const zonas = (ov.zonas || []).filter((z) => z.luminarias >= 50).map((z) => ({ n: z.nombre, p: (100 * z.led) / z.luminarias, l: z.luminarias })).sort((a, b) => a.p - b.p).slice(0, 10);
  h += '<div class="card"><div class="card__h"><div><div class="card__t">Núcleos con menos LED</div><div class="card__s">Núcleos con 50 o más puntos de luz · dónde la renovación ahorra más</div></div></div><div class="bars">' +
    zonas.map((z) => U().barRow(esc(z.n) + ' <small style="color:var(--muted)">(' + num(z.l) + ")</small>", num(z.p, 1) + " % LED", z.p, z.p < 50 ? "var(--err)" : z.p < 80 ? "var(--gold)" : "var(--ok)")).join("") + "</div></div>";
  el.innerHTML = h;
  U().animateBars(el);
}

/* ---------------- pantallas sin fuente ---------------- */

function marcarMaqueta(R, id, original) {
  R[id] = function (el) {
    original(el);
    el.insertAdjacentHTML("afterbegin", aviso("<b>Pantalla de demostración.</b> Esta vista aún no tiene una fuente de datos integrada (la telegestión SOL-X es de solo lectura y no da circuitos, luminarias individuales, programación ni incidencias de mantenimiento): las cifras son de ejemplo y no deben usarse para decidir."));
  };
}

/* ---------------- instalación ---------------- */

async function cargarReal() {
  const [ov, cuadros, energia] = await Promise.all([
    api.get(BASE + "/overview"),
    api.get(BASE + "/cuadros"),
    api.get(BASE + "/energia").catch(() => null),
  ]);
  datos = energia;
  return { ov, cuadros, energia };
}

function instalar() {
  const UI2 = window.__UI2, UI = window.UI;
  if (!UI2 || !UI2.RENDER || !window.__U || !UI) { setTimeout(instalar, 200); return; }
  const R = UI2.RENDER;
  const original = Object.assign({}, R);
  R.energia = function (el) {
    if (datos && datos.hay_datos) { pintarEnergia(el, datos); return; }
    original.energia(el);
  };
  const precargar = () => {
    if (!sessionStorage.getItem("nijar.dti.access")) { setTimeout(precargar, 1500); return; }
    cargarReal().then((r) => {
      /* Solo con el inventario real de WeLight: en el entorno de demostración no se toca nada */
      if (r.ov.fuente_inventario !== "welight") return;
      real = r;
      const reales = { resumen: pintarResumen, alertas: pintarAlarmas, cuadros: pintarCuadros, inventario: pintarInventario, costes: pintarCostes, sostenibilidad: pintarSostenibilidad };
      Object.keys(reales).forEach((id) => { R[id] = (el) => reales[id](el); });
      MAQUETAS.forEach((id) => { if (original[id]) marcarMaqueta(R, id, original[id]); });
      const n = cuentaEstados();
      (UI2.SECTIONS || []).forEach((s) => {
        if (s.id === "alertas") { s.n = "Alarmas"; s.cnt = () => (real.ov.alarmas_cuadros || ""); }
        if (s.id === "incidencias") s.cnt = null;
        if (s.id === "cuadros") s.cnt = () => (n.sincom || "");
      });
      UI2.renderSidebar();
      const nota = document.querySelector("#lv-nota span");
      if (nota) nota.textContent = "Alumbrado público · Datos reales: inventario WeLight, telegestión SOL-X por cuadro y consumo medido. Las pantallas marcadas como demostración aún no tienen fuente integrada.";
      UI._pillLighting = UI._pillLighting.replace(">propuesta<", ">datos reales<").replace("bdg-info", "bdg-ok");
      const irOriginal = UI.go;
      const textoTele = real.ov.telegestion_cuadros ? "SOL-X " + num(n.linea + n.alarma) + "/" + num(n.linea + n.alarma + n.sincom) + " en línea" : "Telegestión pendiente";
      UI.go = function (id) {
        irOriginal(id);
        const p2 = document.querySelector("#tb-pill2");
        if (p2 && id !== "home") p2.textContent = textoTele;
      };
      UI.__cuadrosFiltro = (estado) => { filtroCuadros = { q: "", estado, pagina: 1 }; UI.rerender("cuadros"); UI.go("cuadros"); };
      UI.__invZona = (zona) => { filtroInv = { zona, tecnologia: "", buscar: "", pagina: 1 }; UI.rerender("inventario"); UI.go("inventario"); };
      aplicarKpis(r.energia);
      Object.keys(reales).concat(MAQUETAS, ["energia"]).forEach((id) => UI.rerender(id));
    }).catch((e) => { console.warn("alumbrado-real:", e); setTimeout(precargar, 60000); });
  };
  setTimeout(precargar, 1500);
}

/* KPIs del vertical que usan otras pantallas de maqueta (coste, consumo) */
function aplicarKpis(d) {
  const K = window.__D && window.__D.KPI;
  if (!K || !d || !d.ultimo_mes) return;
  K.kwhMonth = Math.round(d.ultimo_mes.kwh);
  K.costMonth = Math.round(d.coste_ultimo_mes_eur || 0);
  K.price = d.precio_kwh_eur;
  K.kwhNota = mesLargo(d.ultimo_mes.periodo) + (d.interanual ? " · " + pct(d.interanual.var_pct) + " vs año anterior" : "") + " · WeLight";
  K.costNota = num(d.precio_kwh_eur, 3) + " €/kWh · " + mesLargo(d.ultimo_mes.periodo);
}

instalar();
