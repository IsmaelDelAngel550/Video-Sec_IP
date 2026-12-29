import { Reproductor } from "./reproductor.js";

const $ = (s, r = document) => r.querySelector(s);
const rejilla = $("#rejilla"), dialogo = $("#d-camara"), form = $("#f-camara");
let camaras = [], activos = new Map(), ampliada = null, editando = null;

async function api(metodo, ruta, cuerpo) {
  let r;
  try {
    r = await fetch("/api" + ruta, { method: metodo, headers: cuerpo ? { "Content-Type": "application/json" } : {}, body: cuerpo && JSON.stringify(cuerpo) });
  } catch { throw new Error("No hay conexión con el servidor."); }
  const d = await r.json().catch(() => ({}));
  if (r.status === 401 && ruta !== "/entrar") mostrarEntrada();
  if (!r.ok) throw Object.assign(new Error(d.detail || "El servidor no pudo completar la acción."), { campo: d.campo });
  return d;
}

// ---------- sesión
function mostrarEntrada() {
  detenerTodo();
  if (dialogo.open) dialogo.close();
  $("#panel").hidden = true;
  $("#entrada").hidden = false;
}

$("#f-entrar").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target, b = $("button", f);
  b.disabled = true;
  $(".aviso", f).textContent = "";
  try {
    await api("POST", "/entrar", { usuario: f.usuario.value.trim(), clave: f.clave.value });
    f.reset();
    await cargar();
  } catch (err) { $(".aviso", f).textContent = err.message; }
  b.disabled = false;
});

$("#salir").addEventListener("click", async () => { await api("POST", "/salir").catch(() => {}); mostrarEntrada(); });

// ---------- vista en vivo
async function cargar() {
  camaras = await api("GET", "/camaras");
  $("#entrada").hidden = true;
  $("#panel").hidden = false;
  $("#vacio").hidden = camaras.length > 0;
  if (!camaras.some((c) => c.id === ampliada)) ampliada = null;
  pintar();
}

function detenerTodo() {
  activos.forEach((r) => r.detener());
  activos.clear();
}

let comprobando = false;
async function comprobarSesion() {
  if (comprobando) return;
  comprobando = true;
  await api("GET", "/camaras").catch(() => {});
  comprobando = false;
}

function pintar() {
  detenerTodo();
  rejilla.replaceChildren();
  rejilla.classList.toggle("ampliada", ampliada !== null);
  for (const c of camaras) {
    const n = $("#t-camara").content.cloneNode(true).firstElementChild;
    const grande = c.id === ampliada, estado = $(".estado", n);
    $("h2", n).textContent = c.nombre;
    n.classList.toggle("grande", grande);
    const amp = $(".ampliar", n), pc = $(".completa", n);
    amp.textContent = grande ? "Ver todas" : "Ampliar";
    amp.disabled = !c.activa;
    amp.onclick = () => { ampliada = grande ? null : c.id; pintar(); };
    pc.hidden = !grande;
    pc.onclick = () => { const v = $("video", n); (v.requestFullscreen || v.webkitEnterFullscreen)?.call(v); };
    $(".editar", n).onclick = () => abrir(c);
    rejilla.append(n);
    if (!c.activa) estado.textContent = "Cámara desactivada";
    else if (ampliada === null || grande)
      activos.set(c.id, new Reproductor($("video", n), {
        id: c.id, calidad: grande ? "principal" : "sub",
        alEstado: (t) => { if (estado.textContent !== t) estado.textContent = t; },
        alMedir: (t) => { $(".medida", n).textContent = t; },
        alSalir: comprobarSesion,
      }));
  }
}

// Con la pestaña oculta no se gasta red ni CPU
let pausa;
document.addEventListener("visibilitychange", () => {
  clearTimeout(pausa);
  if ($("#panel").hidden) return;
  if (document.hidden) pausa = setTimeout(detenerTodo, 15000);
  else if (!activos.size) pintar();
});

// ---------- alta y edición
function abrir(c) {
  editando = c;
  form.reset();
  avisar("");
  $("#resultado").textContent = "";
  $("h2", form).textContent = c ? "Editar cámara" : "Agregar cámara";
  const v = c || { nombre: "", ip: "", puerto_rtsp: 554, usuario: "admin", ruta_principal: "/live/ch00_0", ruta_sub: "/live/ch00_1", activa: true };
  for (const k of ["nombre", "ip", "puerto_rtsp", "usuario", "ruta_principal", "ruta_sub"]) form[k].value = v[k];
  form.activa.checked = v.activa;
  form.clave.placeholder = c?.tiene_clave ? "Guardada. Escribe para cambiarla" : "";
  $("#borrar").hidden = !c;
  dialogo.showModal();
}

function datos() {
  const d = { activa: form.activa.checked, puerto_onvif: editando?.puerto_onvif ?? null, clave: form.clave.value || null };
  for (const k of ["nombre", "ip", "usuario", "ruta_principal", "ruta_sub"]) d[k] = form[k].value.trim();
  d.puerto_rtsp = Number(form.puerto_rtsp.value) || 0;
  return d;
}

function avisar(texto, campo) {
  $(".aviso", form).textContent = texto;
  for (const i of form.querySelectorAll("input")) i.toggleAttribute("aria-invalid", false);
  const i = campo && form.elements[campo];
  if (i) { i.setAttribute("aria-invalid", "true"); i.focus(); }
}

async function ocupado(boton, texto, tarea) {
  const antes = boton.textContent, botones = form.querySelectorAll("button");
  botones.forEach((b) => (b.disabled = true));
  boton.textContent = texto;
  avisar("");
  let fallo;
  try { await tarea(); } catch (e) { fallo = e; }
  botones.forEach((b) => (b.disabled = false));
  boton.textContent = antes;
  if (fallo) avisar(fallo.message, fallo.campo);
}

$("#agregar").onclick = $("#agregar-vacio").onclick = () => abrir(null);
$("#cancelar").onclick = () => dialogo.close();

$("#probar").onclick = (e) => ocupado(e.target, "Probando…", async () => {
  const caja = $("#resultado");
  caja.textContent = "";
  const r = await api("POST", "/camaras/probar", { ...datos(), nombre: form.nombre.value.trim() || "prueba", id: editando?.id ?? null });
  const lineas = [r.mensaje];
  for (const [n, s] of Object.entries(r.streams))
    if (s) lineas.push(`${n === "sub" ? "Sub-stream" : "Principal"}: ${s.codec}, ${s.ancho}×${s.alto}, ${s.fps ?? "?"} fps, ${s.kbps ?? "?"} kbps`);
  caja.replaceChildren(...lineas.map((t) => Object.assign(document.createElement("p"), { textContent: t })));
});

form.addEventListener("submit", (e) => {
  e.preventDefault();
  ocupado($(".principal", form), "Guardando…", async () => {
    await api(editando ? "PUT" : "POST", "/camaras" + (editando ? `/${editando.id}` : ""), datos());
    dialogo.close();
    await cargar();
  });
});

$("#borrar").onclick = (e) => {
  if (!confirm(`¿Borrar la cámara «${editando.nombre}»?`)) return;
  ocupado(e.target, "Borrando…", async () => {
    await api("DELETE", `/camaras/${editando.id}`);
    dialogo.close();
    await cargar();
  });
};

cargar().catch(() => { if ($("#panel").hidden) mostrarEntrada(); });
