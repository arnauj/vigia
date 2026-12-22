// Panel de VIGIA para el teléfono. Habla con server.py por los MISMOS eventos
// Socket.IO que templates/dashboard.html (ver la tabla de CLAUDE.md); aquí solo
// cambia la interfaz. La página se sirve por http://IP del aula, que no es un
// «contexto seguro»: nada de getUserMedia, getDisplayMedia ni Clipboard API.
'use strict';

const $ = id => document.getElementById(id);

// ── Utilidades ───────────────────────────────────────────────────────────────
/** Crea un elemento. Los textos entran siempre como texto, nunca como HTML. */
function h(etiqueta, props = {}, ...hijos) {
  const el = document.createElement(etiqueta);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) el[k] = v;
    else if (k === 'class') el.className = v;
    else if (k in el && k !== 'list') el[k] = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  el.append(...hijos.flat().filter(x => x != null && x !== false));
  return el;
}
function ico(nombre, clase = '') {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', `ico ${clase}`);
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', `#i-${nombre}`);
  svg.append(use);
  return svg;
}
const plural = (n, uno, varios = uno + 's') => `${n} ${n === 1 ? uno : varios}`;
const escapar = s => h('i', {}, s).innerHTML;
const htmlDeTexto = s => escapar(s).replace(/\n/g, '<br>');
const vibrar = ms => { try { navigator.vibrate?.(ms); } catch { /* sin permiso */ } };

function aviso(texto, mal = false) {
  const el = h('div', { class: 'aviso' + (mal ? ' mal' : '') }, texto);
  $('avisos').append(el);
  while ($('avisos').children.length > 3) $('avisos').firstChild.remove();
  setTimeout(() => el.remove(), mal ? 5000 : 3000);
}

function tamano(n) {
  return !n ? '' : n < 1024 ? `${n} B` : n < 1048576 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`;
}

const LIMITE_ADJUNTOS = 10 * 1024 * 1024;
/** Abre el selector y añade a «lista» [{name, type, size, data}] hasta 10 MB. */
function elegirArchivos(lista, alCambiar) {
  const campo = $('elegir-archivos');
  campo.value = '';
  campo.onchange = async () => {
    for (const f of campo.files) {
      if (lista.reduce((t, a) => t + a.size, f.size) > LIMITE_ADJUNTOS) {
        aviso(`«${f.name}» no cabe: el límite es de 10 MB en total.`, true);
        continue;
      }
      try {
        const url = await new Promise((ok, mal) => {
          const r = new FileReader();
          r.onload = () => ok(r.result); r.onerror = () => mal(r.error);
          r.readAsDataURL(f);
        });
        lista.push({ name: f.name, type: f.type || 'application/octet-stream', size: f.size, data: url.slice(url.indexOf(',') + 1) });
      } catch { aviso(`No se pudo leer «${f.name}».`, true); }
    }
    alCambiar();
  };
  campo.click();
}
function pintarAdjuntos(caja, lista) {
  caja.replaceChildren(...lista.map((f, i) => h('button', {
    class: 'adjunto', type: 'button', 'aria-label': `Quitar ${f.name}`,
    onclick: () => { lista.splice(i, 1); pintarAdjuntos(caja, lista); },
  }, f.name, ico('x'))));
}

// ── Botón «atrás» ────────────────────────────────────────────────────────────
// Hoja, chat y vista en directo se cierran con el gesto de volver del teléfono.
// Hay como mucho UNA entrada extra en el historial mientras quede algo abierto.
const _capas = [];
let _guardia = false;
function abrirCapa(cerrar) {
  _capas.push(cerrar);
  if (!_guardia) { history.pushState({ vigia: 1 }, ''); _guardia = true; }
}
function cerrarCapa(cerrar) {
  const i = _capas.lastIndexOf(cerrar);
  if (i < 0) return;
  _capas.splice(i, 1);
  cerrar();
}
window.addEventListener('popstate', () => {
  _guardia = false;
  _capas.pop()?.();
  if (_capas.length) { history.pushState({ vigia: 1 }, ''); _guardia = true; }
});
document.addEventListener('click', e => {
  if (e.target.closest('[data-atras]') && _capas.length) cerrarCapa(_capas.at(-1));
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && _capas.length && !vivo) cerrarCapa(_capas.at(-1));
});

// ── Hojas ────────────────────────────────────────────────────────────────────
let _hoja = null;       // {cerrar, alCerrar}
function abrirHoja(titulo, contenido, { sub = '', alCerrar = null } = {}) {
  const anterior = _hoja;
  if (anterior) cerrarCapa(anterior.cerrar);
  const hoja = h('div', { class: 'hoja', role: 'dialog', 'aria-modal': 'true', 'aria-label': titulo },
    h('header', {}, h('h2', {}, titulo, sub && h('small', {}, sub)),
      h('button', { class: 'redondo', 'aria-label': 'Cerrar', onclick: () => cerrarHoja() }, ico('x'))),
    contenido);
  const cerrar = () => {
    if (_hoja?.cerrar !== cerrar) return;
    _hoja = null;
    $('hojas').hidden = true;
    $('hojas').replaceChildren();
    alCerrar?.();
  };
  _hoja = { cerrar };
  $('hojas').replaceChildren(hoja);
  $('hojas').hidden = false;
  abrirCapa(cerrar);
  return hoja;
}
function cerrarHoja() { if (_hoja) cerrarCapa(_hoja.cerrar); }
$('hojas').addEventListener('click', e => { if (e.target === $('hojas')) cerrarHoja(); });

function confirmar(titulo, texto, boton) {
  return new Promise(listo => {
    let si = false;
    abrirHoja(titulo, [h('p', {}, texto), h('div', { class: 'dos' },
      h('button', { class: 'boton', onclick: () => cerrarHoja() }, 'Cancelar'),
      h('button', { class: 'boton peligro', onclick: () => { si = true; cerrarHoja(); } }, boton))],
    { alCerrar: () => listo(si) });
  });
}
function pedir(titulo, valor, { boton = 'Guardar', ayuda = '', max = 60 } = {}) {
  return new Promise(listo => {
    let res = null;
    const campo = h('input', { value: valor, maxLength: max, autocomplete: 'off', 'aria-label': titulo });
    abrirHoja(titulo, h('form', {
      style: 'display:grid;gap:14px',
      onsubmit: e => { e.preventDefault(); res = campo.value.trim(); cerrarHoja(); },
    }, campo, ayuda && h('p', {}, ayuda), h('button', { class: 'boton principal' }, boton)),
    { alCerrar: () => listo(res) });
    campo.focus(); campo.select();
  });
}
const fila = (icono, texto, alPulsar, { sub = '', peligro = false, va = false } = {}) =>
  h('button', { class: 'fila' + (peligro ? ' peligro' : ''), onclick: alPulsar }, ico(icono),
    h('span', { class: 'texto' }, texto, sub && h('small', {}, sub)), va && ico('chevron-right', 'va'));

// ── Tema y alto de la página ─────────────────────────────────────────────────
const leer = (k, def) => { try { return localStorage.getItem(k) ?? def; } catch { return def; } };
const guardar = (k, v) => { try { localStorage.setItem(k, v); } catch { /* modo privado */ } };
const _claro = matchMedia('(prefers-color-scheme: light)');
function aplicarTema() {
  const t = leer('vigia-tema', 'auto');
  const tema = t === 'auto' ? (_claro.matches ? 'light' : 'dark') : t;
  document.documentElement.dataset.theme = tema;
  document.querySelector('meta[name="theme-color"]').content =
    getComputedStyle(document.documentElement).getPropertyValue('--bg-soft').trim();
}
_claro.addEventListener('change', aplicarTema);
// En iOS el teclado no encoge la página: sin esto taparía el campo de texto.
function ajustarAlto() {
  const v = window.visualViewport;
  if (!v || v.scale > 1.01) return;
  document.documentElement.style.setProperty('--alto', `${Math.round(v.height)}px`);
  window.scrollTo(0, 0);
}
window.visualViewport?.addEventListener('resize', ajustarAlto);

// ── Estado ───────────────────────────────────────────────────────────────────
const alumnos = {};          // sid → {name, key, ip, image, locked, …}
let orden = [];              // claves, como en el panel
let grupos = { groups: [], current: '' };
let ajustesAula = { teacher_on_top: false };
let config = {};
let compartir = { activo: false };
let vista = 'alumnos';
let eligiendo = false;
const elegidos = new Set();
const nuevos = {};           // clave → mensajes sin leer
const historiales = {};      // clave → [mensaje]
let conversacion = null;     // clave del chat abierto
let vivo = null;             // vista en directo abierta

const conectados = () => Object.keys(alumnos);
const sidDe = clave => conectados().find(s => alumnos[s].key === clave) || null;
function ordenados() {
  const puesto = new Map(orden.map((k, i) => [k, i]));
  return conectados().sort((a, b) =>
    (puesto.get(alumnos[a].key) ?? 1e6) - (puesto.get(alumnos[b].key) ?? 1e6));
}

// ── Conexión ─────────────────────────────────────────────────────────────────
// Por el túnel (otra red) el equipo del alumno no es alcanzable: ni se intenta
// el vídeo directo, las imágenes van por el servidor.
const FUERA = location.protocol === 'https:';
const socket = io({ transports: ['websocket'], autoConnect: false, reconnectionDelayMax: 3000 });

function verMiniaturas() { return !document.hidden && !vivo && vista === 'alumnos'; }
let _mirando = true;
function avisarVisible() {
  const v = verMiniaturas();
  if (v === _mirando || !socket.connected) return;
  _mirando = v;
  socket.emit('movil_visible', { visible: v });
  if (v) socket.emit('request_students');    // lo que cambió mientras tanto
}

socket.on('connect', () => {
  $('sin-conexion').hidden = true;
  _mirando = true;
  socket.emit('register_teacher', { movil: true });
  socket.emit('request_students');
  avisarVisible();
  if (conversacion && sidDe(conversacion)) socket.emit('chat_open', { sid: sidDe(conversacion) });
});
socket.on('disconnect', () => {
  $('sin-conexion').hidden = false;
  if (vivo) { aviso('Se perdió la conexión con el servidor.', true); cerrarVivo(); }
});
socket.on('acceso_denegado', () => location.reload());
socket.on('connect_error', e => { if (/reject/i.test(e.message)) location.reload(); });   // ya no está vinculado
document.addEventListener('visibilitychange', () => {
  // El teléfono congela la página al bloquearse: reconectar en cuanto vuelve,
  // sin esperar al siguiente reintento.
  if (!document.hidden && !socket.connected && !$('app').hidden) socket.connect();
  if (document.hidden && vivo) vivo.soltar();
  avisarVisible();
});

socket.on('full_student_list', lista => {
  const antes = new Set(conectados());
  for (const s of lista) {
    antes.delete(s.sid);
    alumnos[s.sid] = { ...s, key: s.key || s.name };
  }
  antes.forEach(sid => { delete alumnos[sid]; elegidos.delete(sid); _tarjetas.get(sid)?.remove(); _tarjetas.delete(sid); });
  pintarAlumnos();
  repintarVista();
});
socket.on('student_connected', d => {
  alumnos[d.sid] = { ...d, key: d.key || d.name, image: null, locked: !!d.locked };
  pintarAlumnos(); repintarVista(); pintarEstadoChat();
  if (conversacion === alumnos[d.sid].key) socket.emit('chat_open', { sid: d.sid });
});
socket.on('student_disconnected', d => {
  const a = alumnos[d.sid];
  if (!a) return;
  delete alumnos[d.sid];
  elegidos.delete(d.sid);
  _tarjetas.get(d.sid)?.remove(); _tarjetas.delete(d.sid);
  aviso(`${a.name} se ha desconectado`);
  if (vivo?.sid === d.sid) cerrarVivo();
  if (_ficha?.sid === d.sid) cerrarHoja();
  pintarAlumnos(); repintarVista(); pintarEstadoChat();
});
socket.on('update_screenshot', d => {
  const a = alumnos[d.sid];
  if (!a) return;
  a.last_seen = d.last_seen;
  if (!('image' in d)) return;
  a.image = d.image;
  const img = _tarjetas.get(d.sid)?.querySelector('img');
  if (img) { img.src = d.image; img.hidden = false; }
  if (_ficha?.sid === d.sid) { _ficha.img.src = d.image; _ficha.img.hidden = false; }
});
socket.on('student_lock_state', d => {
  if (!alumnos[d.sid]) return;
  alumnos[d.sid].locked = d.locked;
  pintarAlumnos();
  if (_ficha?.sid === d.sid) abrirFicha(d.sid);
});
socket.on('student_renamed', d => {
  if (!alumnos[d.sid]) return;
  alumnos[d.sid].name = d.name;
  pintarAlumnos(); repintarVista(); pintarEstadoChat();
});
socket.on('student_order', o => { orden = o; pintarAlumnos(); });
socket.on('student_groups', g => { grupos = g; repintarVista(); });
socket.on('config_update', c => { config = { ...config, ...c }; repintarVista(); });
socket.on('class_settings', a => { ajustesAula = { ...ajustesAula, ...a }; repintarVista(); });
socket.on('compartir_estado', c => {
  compartir = c;
  $('en-directo').hidden = !c.activo;
  repintarVista();
});
socket.on('teacher_screen_preview', d => {
  const texto = d.error || d.aviso || d.ended;
  if (texto) aviso(texto, !!d.error);
});
$('btn-parar').onclick = () => socket.emit('parar_compartir', {});

// ── Navegación ───────────────────────────────────────────────────────────────
const TITULOS = { alumnos: 'Alumnos', chats: 'Chats', aula: 'Aula', ajustes: 'Ajustes' };
function irA(v) {
  vista = v;
  for (const n of Object.keys(TITULOS)) $(`vista-${n}`).hidden = n !== v;
  document.querySelectorAll('#pestanas button').forEach(b =>
    b.dataset.vista === v ? b.setAttribute('aria-current', 'page') : b.removeAttribute('aria-current'));
  $('titulo').textContent = TITULOS[v];
  $('btn-elegir').hidden = v !== 'alumnos';
  repintarVista();
  avisarVisible();
}
$('pestanas').addEventListener('click', e => {
  const b = e.target.closest('button');
  if (!b) return;
  if (b.dataset.vista === vista) $(`vista-${vista}`).scrollTo({ top: 0, behavior: 'smooth' });
  else irA(b.dataset.vista);
});
function repintarVista() {
  const n = conectados().length;
  const bloqueados = conectados().filter(s => alumnos[s].locked).length;
  $('subtitulo').textContent = plural(n, 'conectado') + (bloqueados ? ` · ${plural(bloqueados, 'bloqueado')}` : '');
  if (vista === 'chats') pintarChats();
  else if (vista === 'aula') pintarAula();
  // No rehacer los ajustes bajo el dedo: un <select> abierto se cerraría.
  else if (vista === 'ajustes' && !$('vista-ajustes').contains(document.activeElement)) pintarAjustes();
  const total = Object.values(nuevos).reduce((a, b) => a + b, 0);
  $('chats-nuevos').hidden = !total;
  $('chats-nuevos').textContent = total > 9 ? '9+' : total;
}

// ── Alumnos ──────────────────────────────────────────────────────────────────
const _tarjetas = new Map();
function tarjeta(sid) {
  let t = _tarjetas.get(sid);
  if (t) return t;
  t = h('button', { class: 'tarjeta' },
    h('div', { class: 'captura' }, ico('loader', 'gira'), h('img', { alt: '', hidden: true }), h('div', { class: 'velo' }, ico('lock'))),
    h('div', { class: 'pie' }, h('strong'), h('span', { class: 'globo', hidden: true })),
    h('div', { class: 'marca' }, ico('check')));
  let larga = null, hecha = false;
  t.addEventListener('pointerdown', () => {
    hecha = false;
    larga = setTimeout(() => { hecha = true; vibrar(20); if (!eligiendo) elegir(true); alternar(sid); }, 480);
  });
  for (const ev of ['pointerup', 'pointercancel', 'pointerleave']) t.addEventListener(ev, () => clearTimeout(larga));
  t.addEventListener('contextmenu', e => e.preventDefault());
  t.onclick = () => { if (hecha) return; eligiendo ? alternar(sid) : abrirFicha(sid); };
  _tarjetas.set(sid, t);
  return t;
}
function pintarAlumnos() {
  const filtro = $('buscar').value.trim().toLowerCase();
  const sids = ordenados();
  let visibles = 0;
  let previo = null;
  for (const sid of sids) {
    const a = alumnos[sid], t = tarjeta(sid);
    t.querySelector('strong').textContent = a.name;
    t.setAttribute('aria-label', a.name + (a.locked ? ', bloqueado' : ''));
    t.classList.toggle('bloqueado', !!a.locked);
    t.classList.toggle('elegida', eligiendo && elegidos.has(sid));
    const g = t.querySelector('.globo');
    g.hidden = !nuevos[a.key]; g.textContent = nuevos[a.key] || '';
    const img = t.querySelector('img');
    if (a.image && img.getAttribute('src') !== a.image) { img.src = a.image; img.hidden = false; }
    const sale = !filtro || `${a.name} ${a.key} ${a.ip}`.toLowerCase().includes(filtro);
    t.hidden = !sale;
    visibles += sale;
    // Mover solo las que no están en su sitio: recolocar todas corta el desplazamiento.
    const sitio = previo ? previo.nextSibling : $('rejilla').firstChild;
    if (t !== sitio) $('rejilla').insertBefore(t, sitio);
    previo = t;
  }
  $('sin-alumnos').hidden = visibles > 0;
  if (!visibles) $('sin-alumnos').replaceChildren(ico(sids.length ? 'search' : 'users'), h('div', {}, sids.length
    ? 'Ningún alumno coincide con la búsqueda.' : 'Aún no hay alumnos conectados. Aparecerán aquí en cuanto enciendan su equipo.'));
}
$('buscar').addEventListener('input', pintarAlumnos);

function elegir(si) {
  eligiendo = si;
  if (!si) elegidos.clear();
  $('rejilla').classList.toggle('eligiendo', si);
  $('barra-seleccion').hidden = !si;
  $('btn-elegir').replaceChildren(ico(si ? 'x' : 'list-checks'));
  $('btn-elegir').setAttribute('aria-label', si ? 'Terminar la selección' : 'Seleccionar varios');
  pintarSeleccion();
}
function alternar(sid) {
  elegidos.has(sid) ? elegidos.delete(sid) : elegidos.add(sid);
  pintarSeleccion();
}
function pintarSeleccion() {
  $('titulo').textContent = eligiendo ? plural(elegidos.size, 'elegido') : TITULOS[vista];
  pintarAlumnos();
}
$('btn-elegir').onclick = () => elegir(!eligiendo);
$('barra-seleccion').addEventListener('click', e => {
  const accion = e.target.closest('button')?.dataset.sel;
  if (!accion) return;
  const sids = [...elegidos].filter(s => alumnos[s]);
  if (!sids.length) { aviso('Toca los alumnos que quieras elegir.'); return; }
  ({
    mensaje: () => redactarMensaje(sids),
    bloquear: () => bloquear(sids, true),
    liberar: () => bloquear(sids, false),
    compartir: () => elegirPantalla(sids),
    comando: () => abrirComando(sids),
  })[accion]();
});

let _ficha = null;
function abrirFicha(sid) {
  const a = alumnos[sid];
  if (!a) return;
  const img = h('img', { alt: `Pantalla de ${a.name}`, src: a.image || '', hidden: !a.image });
  abrirHoja(a.name, [
    h('button', { class: 'captura', 'aria-label': 'Ver en directo', onclick: () => abrirVivo(sid, 'view') }, ico('loader', 'gira'), img),
    h('div', { class: 'dos' },
      h('button', { class: 'boton', onclick: () => abrirVivo(sid, 'view') }, ico('eye'), 'Ver'),
      h('button', { class: 'boton principal', onclick: () => abrirVivo(sid, 'control') }, ico('mouse-pointer-2'), 'Controlar')),
    h('div', { class: 'lista' },
      fila('message-circle', 'Chat', () => { cerrarHoja(); abrirChat(a.key); }, { sub: nuevos[a.key] ? plural(nuevos[a.key], 'mensaje nuevo', 'mensajes nuevos') : '' }),
      fila(a.locked ? 'lock-open' : 'lock', a.locked ? 'Desbloquear pantalla' : 'Bloquear pantalla', () => { bloquear([sid], !a.locked); cerrarHoja(); }),
      fila('mail', 'Enviar mensaje', () => redactarMensaje([sid])),
      fila('terminal', 'Ejecutar comando', () => abrirComando([sid])),
      fila('pencil', 'Cambiar el nombre', async () => {
        const n = await pedir('Nombre del alumno', a.name === a.key ? '' : a.name, { ayuda: `Vacío = el nombre del equipo (${a.key}). Se guarda en el grupo «${grupos.current}».` });
        if (n != null) socket.emit('rename_student', { key: a.key, name: n });
      }),
      fila('power', 'Apagar el equipo', async () => {
        if (await confirmar(`¿Apagar el equipo de ${a.name}?`, 'Se perderá lo que no haya guardado.', 'Apagar')) socket.emit('quit_student', { sid });
      }, { peligro: true })),
  ], { sub: a.name === a.key ? a.ip : `${a.key} · ${a.ip}`, alCerrar: () => { _ficha = null; } });
  _ficha = { sid, img };
}

function bloquear(sids, si) {
  sids.forEach(sid => socket.emit('lock_student', { sid, locked: si }));
  aviso(si ? `Pantalla bloqueada: ${plural(sids.length, 'alumno')}` : `Pantalla liberada: ${plural(sids.length, 'alumno')}`);
}
const nombresDe = sids => !sids ? 'Todos los alumnos'
  : sids.length <= 3 ? sids.map(s => alumnos[s]?.name).filter(Boolean).join(', ') : plural(sids.length, 'alumno');

/** sids = null: a toda la clase. */
function redactarMensaje(sids) {
  const titulo = h('input', { placeholder: 'Título (opcional)', 'aria-label': 'Título', maxLength: 120 });
  const texto = h('textarea', { placeholder: 'Mensaje', 'aria-label': 'Mensaje' });
  const lista = [], caja = h('div', { class: 'adjuntos' });
  abrirHoja('Enviar mensaje', [titulo, texto, caja, h('div', { class: 'dos' },
    h('button', { class: 'boton', onclick: () => elegirArchivos(lista, () => pintarAdjuntos(caja, lista)) }, ico('paperclip'), 'Adjuntar'),
    h('button', { class: 'boton principal', onclick: () => {
      const body = htmlDeTexto(texto.value.trim());
      if (!body && !lista.length) { texto.focus(); return; }
      if (!socket.connected) { aviso('Sin conexión: el mensaje no se ha enviado.', true); return; }
      const m = { title: titulo.value.trim() || 'Mensaje del profesor', body, attachments: lista };
      if (sids) socket.emit('send_message_to_many', { ...m, sids });
      else socket.emit('send_message', m);
      cerrarHoja();
      aviso('Mensaje enviado');
    } }, ico('send'), 'Enviar'))], { sub: `Para: ${nombresDe(sids)}` });
  texto.focus();
}

// ── Comandos ─────────────────────────────────────────────────────────────────
const _salidas = new Map();     // `${cmd_id}-${sid}` → {estado, caja}
function abrirComando(sids) {
  const orden = h('input', { placeholder: 'Comando', 'aria-label': 'Comando', autocomplete: 'off', autocapitalize: 'off', spellcheck: false });
  orden.setAttribute('autocorrect', 'off');
  const caja = h('div');
  abrirHoja('Ejecutar comando', [h('form', { class: 'orden', onsubmit: e => {
    e.preventDefault();
    const command = orden.value.trim();
    const a = (sids || conectados()).filter(s => alumnos[s]);
    if (!command) return;
    if (!a.length) { aviso('No hay alumnos conectados.', true); return; }
    const cmd_id = Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
    a.reverse().forEach(sid => {
      const estado = h('button', { type: 'button', class: 'parar', title: 'Parar', 'aria-label': 'Parar el comando',
        onclick: () => socket.emit('cancel_command', { cmd_id }) }, ico('loader', 'gira')), salida = h('div', { class: 'salida' }, h('b', {}, estado, alumnos[sid].name));
      _salidas.set(`${cmd_id}-${sid}`, { estado, salida });
      caja.prepend(salida);
    });
    socket.emit('run_command', { sids: a, command, cmd_id });
    orden.value = '';
  } }, orden, h('button', { class: 'boton principal', 'aria-label': 'Ejecutar' }, ico('send'))), caja],
  { sub: `En: ${nombresDe(sids)}. Como administrador; toca la rueda para parar.`, alCerrar: () => _salidas.clear() });
  orden.focus();
}
socket.on('command_progress', d => {        // comandos largos: lo que llevan escrito
  const s = _salidas.get(`${d.cmd_id}-${d.sid}`);
  if (!s) return;
  s.salida.querySelectorAll('pre').forEach(p => p.remove());
  s.salida.append(h('pre', {}, (d.stdout + (d.stderr ? '\n' + d.stderr : '')).slice(-4000)));
});
socket.on('command_result', d => {
  const s = _salidas.get(`${d.cmd_id}-${d.sid}`);
  if (!s) return;
  s.estado.replaceChildren(ico(d.returncode === 0 ? 'check' : 'x'));
  s.estado.disabled = true;
  s.salida.querySelectorAll('pre').forEach(p => p.remove());
  if (d.stdout) s.salida.append(h('pre', {}, d.stdout));
  if (d.stderr) s.salida.append(h('pre', { class: 'error' }, d.stderr));
  if (!d.stdout && !d.stderr) s.salida.append(h('pre', {}, `(sin salida, código ${d.returncode})`));
});

// ── Aula: acciones para toda la clase ────────────────────────────────────────
function pintarAula() {
  const n = conectados().length;
  const todos = f => () => { if (!conectados().length) { aviso('No hay alumnos conectados.'); return; } f(); };
  $('vista-aula').replaceChildren(
    h('div', { class: 'lista' },
      compartir.activo
        ? fila('square', 'Dejar de compartir la pantalla', () => socket.emit('parar_compartir', {}), { sub: 'Los alumnos están viendo el equipo del profesor' })
        : fila('screen-share', 'Compartir la pantalla del profesor', () => elegirPantalla(null), { sub: 'Los alumnos ven el equipo del profesor', va: true }),
      fila('mail', 'Mensaje a todos', todos(() => redactarMensaje(null)), { va: true }),
      fila('terminal', 'Comando en todos los equipos', todos(() => abrirComando(null)), { va: true })),
    h('div', { class: 'lista' },
      fila('lock', 'Bloquear todas las pantallas', todos(() => bloquear(conectados(), true))),
      fila('lock-open', 'Desbloquear todas', todos(() => bloquear(conectados(), false)))),
    h('h2', { class: 'titulo-lista' }, 'Nombres del grupo'),
    h('div', { class: 'lista' }, selectorGrupo()),
    h('div', { class: 'lista' }, fila('power', 'Apagar todos los equipos', todos(async () => {
      if (await confirmar(`¿Apagar ${plural(n, 'equipo')}?`, 'Los alumnos perderán lo que no hayan guardado.', 'Apagar todos')) socket.emit('quit_all_students', {});
    }), { peligro: true })));
}
function selectorGrupo() {
  return h('label', { class: 'fila' }, ico('graduation-cap'), h('span', { class: 'texto' }, 'Grupo'),
    h('select', { onchange: e => { socket.emit('select_student_group', { name: e.target.value }); e.target.blur(); } },
      grupos.groups.map(g => h('option', { value: g, selected: g === grupos.current }, g))));
}

let _pantallas = null;
function elegirPantalla(sids) {
  if (compartir.activo) { aviso('Ya se está compartiendo la pantalla. Detenla antes.', true); return; }
  const caja = h('p', {}, 'Buscando las pantallas del equipo del profesor…');
  abrirHoja('Compartir pantalla', caja, { sub: `La verán: ${nombresDe(sids)}`, alCerrar: () => { _pantallas = null; } });
  _pantallas = { sids, caja };
  socket.emit('get_screens');
}
socket.on('screens_status', d => { if (_pantallas) _pantallas.caja.textContent = d.message; });
socket.on('screens_list', d => {
  if (!_pantallas) return;
  const { sids, caja } = _pantallas;
  if (d.error) { caja.textContent = d.error; return; }
  caja.replaceWith(h('div', { class: 'pantallas' }, d.screens.map(s => h('button', { onclick: () => {
    socket.emit('start_teacher_capture', {
      ...(s.type === 'window' ? { type: 'window', wid: s.wid } : { type: 'monitor', monitor: s.index }), sids });
    cerrarHoja();
  } }, s.thumb ? h('img', { src: s.thumb, alt: '' }) : h('div', { class: 'sin' }, ico(s.type === 'window' ? 'app-window' : 'monitor')), h('span', {}, s.label)))));
});

// ── Ajustes ──────────────────────────────────────────────────────────────────
const NOMBRE_PERFIL = { light: 'Ligero', balanced: 'Equilibrado', quality: 'Alta' };
function pintarAjustes() {
  const perfil = Object.keys(PERFILES).find(p => Object.keys(PERFILES[p]).every(k => PERFILES[p][k] === config[k]));
  const tema = leer('vigia-tema', 'auto');
  const segmento = (opciones, actual, alElegir) => h('div', { class: 'seg' }, opciones.map(([v, t]) =>
    h('button', { 'aria-pressed': String(v === actual), onclick: e => { e.currentTarget.blur(); alElegir(v); } }, t)));
  $('vista-ajustes').replaceChildren(
    h('h2', { class: 'titulo-lista' }, 'Vídeo de los alumnos'),
    h('div', { class: 'lista' },
      h('div', { class: 'fila columna' }, segmento(Object.entries(NOMBRE_PERFIL), perfil, p => {
        socket.emit('update_config', PERFILES[p]); aviso(`Calidad: ${NOMBRE_PERFIL[p]}`);
      }), h('span', { class: 'texto' }, h('small', { class: 'largo' }, perfil ? 'Se aplica a todos los equipos, también a lo que se ve en el ordenador.' : 'Ahora hay una calidad personalizada desde el ordenador.'))),
      h('label', { class: 'fila' }, h('span', { class: 'texto' }, 'Pantalla del profesor siempre encima', h('small', { class: 'largo' }, 'Al compartir, los alumnos no pueden taparla con sus ventanas.')),
        h('input', { type: 'checkbox', class: 'interruptor', checked: ajustesAula.teacher_on_top, onchange: e => socket.emit('update_class_settings', { teacher_on_top: e.target.checked }) }))),
    h('h2', { class: 'titulo-lista' }, 'Alumnos'),
    h('div', { class: 'lista' }, selectorGrupo(),
      fila('plus', 'Nuevo grupo', async () => {
        const n = await pedir('Nuevo grupo', '', { boton: 'Crear', max: 40 });
        if (n) socket.emit('select_student_group', { name: n });
      }),
      fila('pencil', 'Renombrar el grupo', async () => {
        const old = grupos.current, n = await pedir('Renombrar el grupo', old, { max: 40 });
        if (!n || n === old) return;
        if (grupos.groups.includes(n)) aviso(`Ya hay un grupo «${n}».`, true);
        else socket.emit('rename_student_group', { old, name: n });
      }),
      fila('arrow-down-a-z', 'Ordenar por nombre', () => {
        socket.emit('update_student_order', conectados().sort((a, b) =>
          alumnos[a].name.localeCompare(alumnos[b].name, 'es', { numeric: true })).map(s => alumnos[s].key));
        aviso('Alumnos ordenados por nombre');
      }),
      grupos.groups.length > 1 && fila('trash-2', 'Eliminar el grupo', async () => {
        const g = grupos.current;
        if (await confirmar(`¿Eliminar el grupo «${g}»?`, 'Se borran los nombres que pusiste en él.', 'Eliminar')) socket.emit('delete_student_group', { name: g });
      }, { peligro: true })),
    h('h2', { class: 'titulo-lista' }, 'Este teléfono'),
    h('div', { class: 'lista' },
      h('div', { class: 'fila columna' }, segmento([['auto', 'Automático'], ['light', 'Claro'], ['dark', 'Oscuro']], tema, t => { guardar('vigia-tema', t); aplicarTema(); pintarAjustes(); })),
      h('a', { class: 'fila', href: '/' }, ico('monitor'), h('span', { class: 'texto' }, 'Abrir el panel completo', h('small', {}, 'El del ordenador, pensado para pantalla grande')), ico('chevron-right', 'va')),
      _estado.local ? null : fila('log-out', 'Desvincular este dispositivo', async () => {
        if (!await confirmar('¿Desvincular este dispositivo?', 'Para volver a usarlo habrá que leer un código QR nuevo.', 'Desvincular')) return;
        await fetch('/api/movil/desvincular', { method: 'POST' }).catch(() => {});
        location.reload();
      }, { peligro: true })),
    h('p', { class: 'vacio', style: 'padding:0' }, `VIGIA ${VERSION}`));
}

// ── Chat ─────────────────────────────────────────────────────────────────────
function pintarChats() {
  const claves = ordenados().map(s => alumnos[s].key);
  // También quien se ha ido con mensajes: la conversación se puede releer.
  for (const k of Object.keys(historiales)) if (historiales[k].length && !claves.includes(k)) claves.push(k);
  claves.sort((a, b) => (nuevos[b] ? 1 : 0) - (nuevos[a] ? 1 : 0));
  if (!claves.length) {
    $('vista-chats').replaceChildren(h('div', { class: 'vacio' }, ico('message-circle'), h('div', {}, 'Cuando haya alumnos conectados podrás escribirles desde aquí.')));
    return;
  }
  $('vista-chats').replaceChildren(h('div', { class: 'lista' }, claves.map(k => {
    const sid = sidDe(k), ultimo = historiales[k]?.at(-1);
    const texto = ultimo ? (ultimo.from === 'prof' ? 'Tú: ' : '') + (textoDe(ultimo.html) || plural(ultimo.files.length, 'archivo')) : 'Sin mensajes';
    return h('button', { class: 'fila', onclick: () => abrirChat(k) }, h('span', { class: 'punto' + (sid ? ' on' : '') }),
      h('span', { class: 'texto' }, sid ? alumnos[sid].name : _nombres[k] || k, h('small', {}, texto)),
      nuevos[k] ? h('span', { class: 'globo' }, String(nuevos[k])) : ico('chevron-right', 'va'));
  })));
}
const _nombres = {};
/** Quita del HTML de un mensaje lo que pueda ejecutar código. */
function nodosSeguros(html) {
  const doc = new DOMParser().parseFromString(String(html || ''), 'text/html');
  doc.querySelectorAll('script,style,iframe,object,embed,form,link,meta,base,svg,math,template').forEach(n => n.remove());
  doc.querySelectorAll('*').forEach(n => [...n.attributes].forEach(a => {
    if (/^on|^srcdoc$|^style$/i.test(a.name) || (/^(href|src|action|formaction|xlink:href)$/i.test(a.name) &&
        !/^(https?:|mailto:|data:image\/(png|jpe?g|gif|webp);)/i.test(a.value.trim()))) n.removeAttribute(a.name);
  }));
  doc.querySelectorAll('a').forEach(a => { a.target = '_blank'; a.rel = 'noopener noreferrer'; });
  return [...doc.body.childNodes];
}
const textoDe = html => h('div', {}, nodosSeguros(html)).textContent.trim();

const _chatAdjuntos = [];
function abrirChat(clave) {
  if (conversacion !== clave) { _chatAdjuntos.length = 0; $('chat-texto').value = ''; }
  conversacion = clave;
  delete nuevos[clave];
  $('chat').hidden = false;
  abrirCapa(ocultarChat);
  pintarAdjuntos($('chat-adjuntos'), _chatAdjuntos);
  pintarEstadoChat(); pintarMensajes(); pintarAlumnos(); repintarVista();
  const sid = sidDe(clave);
  if (sid) socket.emit('chat_open', { sid });
}
function ocultarChat() {
  conversacion = null;
  $('chat').hidden = true;
  $('chat-texto').blur();
  repintarVista();
}
function pintarEstadoChat() {
  if (!conversacion) return;
  const sid = sidDe(conversacion);
  if (sid) _nombres[conversacion] = alumnos[sid].name;
  $('chat-nombre').textContent = sid ? alumnos[sid].name : _nombres[conversacion] || conversacion;
  $('chat-estado').textContent = sid ? 'Conectado' : 'Desconectado';
  $('chat-enviar').disabled = !sid;
}
function nodoMensaje(m) {
  return h('div', { class: `msg ${m.from === 'prof' ? 'prof' : ''}` },
    m.html && h('div', { class: 'burbuja' }, nodosSeguros(m.html)),
    (m.files || []).map(f => {
      if (!f.data) return h('span', { class: 'adjunto' }, ico('file'), `${f.name} (ya no disponible)`);
      const url = `data:${f.type};base64,${f.data}`;
      const baja = h('a', { class: 'adjunto', href: url, download: f.name }, ico('download'), `${f.name} · ${tamano(f.size)}`);
      return /^image\/(png|jpe?g|gif|webp)$/.test(f.type) ? [h('img', { class: 'foto', src: url, alt: f.name }), baja] : baja;
    }),
    h('time', {}, m.ts || ''));
}
function pintarMensajes() {
  const lista = historiales[conversacion] || [];
  $('mensajes').replaceChildren(...(lista.length ? lista.map(nodoMensaje)
    : [h('div', { class: 'vacio' }, 'Escribe para empezar. Al alumno se le abrirá la ventana del chat.')]));
  $('mensajes').scrollTop = 1e9;
}
socket.on('chat_history', d => {
  historiales[d.key] = d.messages || [];
  if (conversacion === d.key) pintarMensajes();
  else repintarVista();
});
socket.on('chat_message', d => {
  const clave = d.key || alumnos[d.sid]?.key;
  if (!clave || !d.msg) return;
  if (d.sid && alumnos[d.sid]) _nombres[clave] = alumnos[d.sid].name;
  const lista = (historiales[clave] ||= []);
  if (lista.some(m => m.id === d.msg.id)) return;
  lista.push(d.msg);
  if (conversacion === clave) pintarMensajes();
  if (d.msg.from === 'alumno' && (conversacion !== clave || document.hidden)) {
    if (conversacion !== clave) nuevos[clave] = (nuevos[clave] || 0) + 1;
    aviso(`${d.name || _nombres[clave] || 'Un alumno'}: ${textoDe(d.msg.html).slice(0, 90) || 'te ha enviado un archivo'}`);
    vibrar(60);
    pintarAlumnos();
  }
  repintarVista();
});
socket.on('chat_error', d => aviso(d.error, true));

function enviarChat() {
  const texto = $('chat-texto').value.trim(), sid = sidDe(conversacion);
  if (!texto && !_chatAdjuntos.length) return;
  // El texto se queda en el campo si no hay a quién mandarlo.
  if (!sid || !socket.connected) { aviso(sid ? 'Sin conexión: no se ha enviado.' : 'El alumno no está conectado.', true); return; }
  socket.emit('chat_send', { sid, html: htmlDeTexto(texto), files: _chatAdjuntos.splice(0) });
  $('chat-texto').value = '';
  crecerTexto();
  pintarAdjuntos($('chat-adjuntos'), _chatAdjuntos);
}
function crecerTexto() {
  const t = $('chat-texto');
  t.style.height = 'auto';
  t.style.height = `${Math.min(130, t.scrollHeight + 2)}px`;
}
$('chat-texto').addEventListener('input', crecerTexto);
$('chat-enviar').addEventListener('pointerdown', e => e.preventDefault());   // que no se cierre el teclado
$('chat-enviar').onclick = enviarChat;
$('chat-adjuntar').onclick = () => elegirArchivos(_chatAdjuntos, () => pintarAdjuntos($('chat-adjuntos'), _chatAdjuntos));
$('chat-mas').onclick = () => {
  const clave = conversacion, sid = sidDe(clave);
  abrirHoja('Conversación', h('div', { class: 'lista' },
    sid && fila('eye', 'Ver su pantalla', () => { abrirVivo(sid, 'view'); }),
    sid && fila('x', 'Terminar la conversación', () => { cerrarHoja(); socket.emit('chat_end', { sid }); cerrarCapa(ocultarChat); }, { sub: 'Se cierra la ventana del alumno' }),
    fila('trash-2', 'Borrar los mensajes', () => { cerrarHoja(); socket.emit('chat_clear', { key: clave, sid }); }, { peligro: true })));
};

// ── En directo y control remoto ──────────────────────────────────────────────
// Un objeto por sesión: al cerrar se desecha entero, sin estado que limpiar.
const PZ = {
  brush: ['pen-line', 'Pincel'], marker: ['highlighter', 'Rotulador'], eraser: ['eraser', 'Goma'],
  line: ['minus', 'Línea'], arrow: ['move-up-right', 'Flecha'], rect: ['square', 'Rectángulo'],
  ellipse: ['circle', 'Elipse'], text: ['type', 'Texto'], laser: ['sparkles', 'Láser'],
};
const PZ_COLORES = { '#ff3b30': 'Rojo', '#ff9500': 'Naranja', '#ffd60a': 'Amarillo', '#34c759': 'Verde', '#0a84ff': 'Azul', '#111111': 'Negro', '#ffffff': 'Blanco' };

class Vivo {
  constructor(sid, modo) {
    this.sid = sid; this.modo = modo;
    this.sesion = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    this.w = 1280; this.h = 720;
    this.z = 1; this.x = 0; this.y = 0;     // zoom y desplazamiento del lienzo
    this.webrtc = false; this.pc = null; this.ice = [];
    this.seq = 0; this.pulsado = null; this.pos = null;
    this.arrastrar = false; this.mods = new Set(); this.teclado = false;
    this.pz = null;                          // pizarra {tool, color, size, items, actual, laser}
    this.frame = null; this.pintando = false; this.url = null;
    this.fps = 0; this.fpsT = performance.now();
    this.dedos = new Map(); this.portapapeles = null;
    this.img = $('vivo-img'); this.video = $('vivo-video');
  }
  get vivo() { return vivo === this; }

  abrir() {
    const a = alumnos[this.sid];
    $('vivo-nombre').textContent = a.name;
    $('vivo-estado').textContent = 'Conectando…';
    this.img.src = a.image || ''; this.img.hidden = !a.image; this.video.hidden = true;
    $('vivo').hidden = false;
    this.pintarMandos();
    this.encajar();
    socket.emit('start_view', { sid: this.sid, mode: this.modo, session: this.sesion, frame_ack: true, binary_frames: true });
    this.conectar();
    if (this.modo === 'control') this.pista('Toca para hacer clic, mantén pulsado para el botón derecho y desliza para desplazar. Con dos dedos, zoom.', 6000);
  }

  cerrar() {
    this.soltar();
    if (this.pz) this.enviar({ type: 'overlay_toggle', enabled: false });
    if (socket.connected) socket.emit('stop_view', { sid: this.sid, session: this.sesion });
    this.confirmar(this.frame); this.frame = null;
    this.cerrarPeer();
    clearTimeout(this.portapapeles?.reloj); clearTimeout(this._larga); clearTimeout(this._pista);
    if (this.url) URL.revokeObjectURL(this.url);
    this.img.removeAttribute('src');
    $('captador').blur();
    $('vivo').hidden = true;
    $('pista').hidden = true;
    $('vivo-pizarra').getContext('2d').clearRect(0, 0, 9999, 9999);
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  }

  pista(texto, ms = 2500) {
    $('pista').textContent = texto; $('pista').hidden = false;
    clearTimeout(this._pista);
    this._pista = setTimeout(() => { $('pista').hidden = true; }, ms);
  }

  // ── Encaje, zoom y coordenadas ──
  // El lienzo mide EXACTAMENTE lo que ocupa la imagen (sin bandas), así que
  // la posición en la pantalla del alumno es una regla de tres.
  encajar(conservar = false) {
    const caja = $('escena').getBoundingClientRect();
    const k = Math.min(caja.width / this.w, caja.height / this.h) || 1;
    this.cw = this.w * k; this.ch = this.h * k;
    this.caja = caja;
    $('lienzo').style.width = `${this.cw}px`; $('lienzo').style.height = `${this.ch}px`;
    const lienzo = $('vivo-pizarra'), dpr = Math.min(2, devicePixelRatio || 1);
    lienzo.width = Math.round(this.cw * dpr); lienzo.height = Math.round(this.ch * dpr);
    if (!conservar) { this.z = 1; this.x = this.y = 0; }
    this.mover();
    this.pintarPizarra();
  }
  mover() {
    const eje = (d, contenido, caja) => contenido <= caja ? (caja - contenido) / 2 : Math.min(0, Math.max(caja - contenido, d));
    this.x = eje(this.x, this.cw * this.z, this.caja.width);
    this.y = eje(this.y, this.ch * this.z, this.caja.height);
    $('lienzo').style.transform = `translate(${this.x}px,${this.y}px) scale(${this.z})`;
  }
  zoom(z, cx, cy) {
    z = Math.min(6, Math.max(1, z));
    this.x = cx - (cx - this.x) * z / this.z;
    this.y = cy - (cy - this.y) * z / this.z;
    this.z = z;
    this.mover();
  }
  norm(p) {
    const n = (v, d, t) => Math.round(Math.min(1, Math.max(0, (v - d) / (t * this.z))) * 1e5) / 1e5;
    return [n(p.x, this.x, this.cw), n(p.y, this.y, this.ch)];
  }
  medidas(w, h) {
    if (!w || !h || (w === this.w && h === this.h)) return;
    // La resolución adaptativa cambia el tamaño, no la forma: no tocar el zoom.
    const misma = Math.abs(w / h - this.w / this.h) < 0.01;
    this.w = w; this.h = h;
    if (!misma) this.encajar();
  }

  // ── Vídeo WebRTC, con los JPEG del servidor como respaldo ──
  async conectar() {
    if (FUERA || typeof RTCPeerConnection === 'undefined' || alumnos[this.sid]?.webrtc === false) return;
    let pc;
    try { pc = new RTCPeerConnection({ iceServers: [], bundlePolicy: 'max-bundle' }); } catch { return; }
    this.pc = pc;
    const mio = () => this.vivo && this.pc === pc;
    try {
      if (this.modo === 'control') {
        this.dcRaton = pc.createDataChannel('vigia-mouse', { ordered: false, maxRetransmits: 0 });
        this.dcFiable = pc.createDataChannel('vigia-input', { ordered: true });
      }
      pc.addTransceiver('video', { direction: 'recvonly' });
      pc.ontrack = ev => {
        if (!mio() || ev.track.kind !== 'video') return;
        const v = this.video;
        v.srcObject = ev.streams[0] || new MediaStream([ev.track]);
        try { if ('jitterBufferTarget' in ev.receiver) ev.receiver.jitterBufferTarget = 0; } catch { /* opcional */ }
        const activar = () => {
          if (!mio() || this.webrtc) return;
          this.webrtc = true;
          clearTimeout(this._espera);
          v.hidden = false; this.img.hidden = true;
          this.confirmar(this.frame); this.frame = null;
          socket.emit('view_transport', { sid: this.sid, session: this.sesion, transport: 'webrtc' });
          this.fps = 0; this.fpsT = performance.now();
          let ultimo = performance.now(), antes = v.currentTime;
          const porFotograma = !!v.requestVideoFrameCallback;
          const cada = () => {
            if (!mio() || !this.webrtc) return;
            ultimo = performance.now();
            this.medidas(v.videoWidth, v.videoHeight);
            this.contar('Vídeo');
            v.requestVideoFrameCallback(cada);
          };
          if (porFotograma) v.requestVideoFrameCallback(cada);
          else this.medidas(v.videoWidth, v.videoHeight);
          this._vigia = setInterval(() => {
            if (document.hidden) { ultimo = performance.now(); return; }
            if (!porFotograma && v.currentTime !== antes) { antes = v.currentTime; ultimo = performance.now(); $('vivo-estado').textContent = 'Vídeo'; }
            if (performance.now() - ultimo > 3500) this.respaldo();
          }, 1000);
        };
        if (v.requestVideoFrameCallback) v.requestVideoFrameCallback(activar); else v.onplaying = activar;
        v.play().catch(() => {});
      };
      pc.onicecandidate = ev => { if (mio() && ev.candidate) socket.emit('webrtc_ice', { sid: this.sid, session: this.sesion, candidate: ev.candidate.toJSON() }); };
      pc.oniceconnectionstatechange = () => {
        clearTimeout(this._corte);
        if (!mio()) return;
        if (pc.iceConnectionState === 'failed') this.respaldo();
        else if (pc.iceConnectionState === 'disconnected') this._corte = setTimeout(() => { if (mio() && pc.iceConnectionState === 'disconnected') this.respaldo(); }, 2000);
      };
      await pc.setLocalDescription(await pc.createOffer());
      if (!mio()) return;
      socket.emit('webrtc_offer', { sid: this.sid, session: this.sesion, sdp: { sdp: pc.localDescription.sdp, type: pc.localDescription.type } });
      this._espera = setTimeout(() => { if (mio() && !this.webrtc) this.respaldo(); }, 8000);
    } catch { if (mio()) this.respaldo(); }
  }
  async respuesta(d) {
    const pc = this.pc;
    if (!pc) return;
    try {
      await pc.setRemoteDescription(d.sdp);
      for (const c of this.ice.splice(0)) await pc.addIceCandidate(c);
    } catch { if (this.pc === pc) this.respaldo(); }
  }
  candidato(d) {
    if (!this.pc || !d.candidate?.candidate) return;
    if (!this.pc.remoteDescription) this.ice.push(d.candidate);
    else this.pc.addIceCandidate(d.candidate).catch(() => { /* llegó tarde */ });
  }
  cerrarPeer() {
    clearTimeout(this._espera); clearTimeout(this._corte); clearInterval(this._vigia);
    const pc = this.pc;
    this.pc = this.dcRaton = this.dcFiable = null;
    this.webrtc = false;
    this.video.onplaying = null; this.video.srcObject = null; this.video.hidden = true;
    if (pc) { pc.ontrack = pc.onicecandidate = pc.oniceconnectionstatechange = null; pc.close(); }
  }
  respaldo() {
    this.cerrarPeer();
    this.img.hidden = !this.img.getAttribute('src');
    socket.emit('view_transport', { sid: this.sid, session: this.sesion, transport: 'jpeg' });
  }
  confirmar(d) { if (d?.seq != null && socket.connected) socket.emit('live_frame_ack', { sid: d.sid, session: d.session, seq: d.seq }); }
  async jpeg(d) {
    if (d) { this.confirmar(this.frame); this.frame = d; }
    if (this.pintando || !this.frame) return;
    this.pintando = true;
    d = this.frame; this.frame = null;
    let url = null;
    try {
      const src = typeof d.image === 'string' ? d.image : (url = URL.createObjectURL(new Blob([d.image], { type: 'image/jpeg' })));
      const listo = new Image();
      listo.src = src;
      await listo.decode();
      if (this.vivo && !this.webrtc) {
        this.img.src = src; this.img.hidden = false;
        if (this.url) URL.revokeObjectURL(this.url);
        this.url = url; url = null;
        this.medidas(listo.naturalWidth, listo.naturalHeight);
        this.contar('Imágenes');
      }
    } catch { /* fotograma dañado: se descarta */ } finally {
      if (url) URL.revokeObjectURL(url);
      this.confirmar(d);
      this.pintando = false;
      if (this.frame) this.jpeg();
    }
  }
  contar(via) {
    this.fps++;
    const t = performance.now() - this.fpsT;
    if (t < 1000) {
      if (!this.visto) { this.visto = true; $('vivo-estado').textContent = via; }   // una pantalla quieta manda un solo fotograma
      return;
    }
    $('vivo-estado').textContent = `${via} · ${Math.round(this.fps * 1000 / t)} fps`;
    this.fps = 0; this.fpsT = performance.now();
  }

  // ── Órdenes al alumno (mismo protocolo que el panel) ──
  enviar(orden, fiable = true) {
    if (this.modo !== 'control') return;
    orden = { ...orden, sid: this.sid, session: this.sesion, q: ++this.seq };
    const canal = !fiable && this.dcRaton?.readyState === 'open' ? this.dcRaton : this.dcFiable;
    if (canal?.readyState === 'open' && !(orden.type === 'paste_text' && orden.text.length > 8000)) {
      if (!fiable && canal.bufferedAmount > 2048) return;
      try { canal.send(JSON.stringify(orden)); return; } catch { /* recién cerrado: por el servidor */ }
    }
    if (socket.connected) (fiable ? socket : socket.volatile).emit('remote_input', orden);
  }
  punto(n) { return { x: Math.round(n[0] * this.w), y: Math.round(n[1] * this.h), nx: n[0], ny: n[1] }; }
  clic(n, boton = 'left') {
    const p = this.punto(n), mods = [...this.mods].filter(m => m !== 'win');
    this.enviar({ type: 'mousedown', button: boton, ...p, ...(mods.length ? { mods } : {}) });
    this.enviar({ type: 'mouseup', button: boton, ...p });
    this.gastarMods();
  }
  soltar() {
    if (!this.pulsado) return;
    this.enviar({ type: 'mouseup', button: 'left', ...this.pulsado });
    this.pulsado = null;
  }
  gastarMods() { if (this.mods.size) { this.mods.clear(); this.pintarMandos(); } }
  tecla(k) {
    if (this.mods.size) this.enviar({ type: 'keycombo', combo: [...this.mods, k].join('+') });
    else this.enviar({ type: 'keypress', key: k });
    this.gastarMods();
  }
  escribir(texto) {
    for (const c of texto) {
      if (c === '\n') this.tecla('enter');
      else if (this.mods.size) this.tecla(c === ' ' ? 'space' : c.toLowerCase());
      else this.enviar({ type: 'type', char: c });
    }
  }

  // ── Dedos ──
  local(e) { return { x: e.clientX - this.caja.left, y: e.clientY - this.caja.top }; }
  marca(p) {
    const el = $('punto-toque');
    el.style.left = `${p.x}px`; el.style.top = `${p.y}px`;
    el.classList.remove('pulsa'); void el.offsetWidth; el.classList.add('pulsa');
  }
  baja(e) {
    this.caja = $('escena').getBoundingClientRect();
    const p = this.local(e);
    this.dedos.set(e.pointerId, p);
    clearTimeout(this._larga);
    if (this.dedos.size === 2) {
      // Segundo dedo: es zoom. Lo empezado con el primero se deshace.
      this.cancelarTrazo(); this.soltar();
      const [a, b] = [...this.dedos.values()];
      this.pinza = { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, z: this.z, cx: (a.x + b.x) / 2, cy: (a.y + b.y) / 2 };
      this.gesto = null;
      return;
    }
    if (this.dedos.size > 2) return;
    this.gesto = { ini: p, ult: p, movido: false, acum: 0 };
    if (this.pz) { this.empezarTrazo(this.norm(p)); return; }
    if (this.modo !== 'control') return;
    if (this.arrastrar) {
      this.pulsado = this.punto(this.norm(p));
      this.enviar({ type: 'mousedown', button: 'left', ...this.pulsado });
      return;
    }
    this._larga = setTimeout(() => {
      if (!this.gesto || this.gesto.movido) return;
      this.gesto = null;
      vibrar(25); this.marca(p);
      this.clic(this.norm(p), 'right');
    }, 520);
  }
  mueve(e) {
    if (!this.dedos.has(e.pointerId)) return;
    const p = this.local(e);
    this.dedos.set(e.pointerId, p);
    if (this.pinza && this.dedos.size >= 2) {
      const [a, b] = [...this.dedos.values()];
      const cx = (a.x + b.x) / 2, cy = (a.y + b.y) / 2;
      this.x += cx - this.pinza.cx; this.y += cy - this.pinza.cy;
      this.pinza.cx = cx; this.pinza.cy = cy;
      this.zoom(this.pinza.z * Math.hypot(a.x - b.x, a.y - b.y) / this.pinza.d, cx, cy);
      return;
    }
    const g = this.gesto;
    if (!g) return;
    if (this.pz) { this.seguirTrazo(this.norm(p)); return; }
    if (!g.movido && Math.hypot(p.x - g.ini.x, p.y - g.ini.y) < 9) return;
    g.movido = true;
    clearTimeout(this._larga);
    const dx = p.x - g.ult.x, dy = p.y - g.ult.y;
    g.ult = p;
    if (this.modo !== 'control') { this.x += dx; this.y += dy; this.mover(); return; }
    if (this.pulsado) {
      this.pulsado = this.punto(this.norm(p));
      const ahora = performance.now();
      if (ahora - (this._mov || 0) >= 12) { this._mov = ahora; this.enviar({ type: 'mousemove', ...this.pulsado }); }
      return;
    }
    // Deslizar = rueda, en el sentido del dedo. Un paso cada 26 px.
    g.acum += dy / 26;
    const pasos = Math.trunc(g.acum);
    if (pasos) { g.acum -= pasos; this.enviar({ type: 'scroll', ...this.punto(this.norm(g.ini)), dy: Math.max(-10, Math.min(10, pasos)) }); }
  }
  sube(e) {
    if (!this.dedos.delete(e.pointerId)) return;
    clearTimeout(this._larga);
    if (this.dedos.size < 2) this.pinza = null;
    const g = this.gesto;
    if (this.dedos.size) return;
    this.gesto = null;
    if (this.pulsado) { this.soltar(); return; }
    if (!g) return;
    if (this.pz) { this.acabarTrazo(e.type === 'pointercancel'); return; }
    if (g.movido || e.type === 'pointercancel') return;
    const ahora = performance.now();
    const doble = this._toque && ahora - this._toque.t < 380 && Math.hypot(g.ini.x - this._toque.p.x, g.ini.y - this._toque.p.y) < 32;
    if (this.modo !== 'control') {
      this._toque = doble ? null : { t: ahora, p: g.ini };
      if (doble) this.zoom(this.z > 1.2 ? 1 : 2.5, g.ini.x, g.ini.y);
      return;
    }
    // Doble toque: el segundo clic va al MISMO punto, o el alumno no lo
    // reconoce como doble clic.
    const p = doble ? this._toque.p : g.ini;
    this._toque = doble ? null : { t: ahora, p };
    this.marca(p);
    this.clic(this.norm(p));
  }

  // ── Pizarra: coordenadas 0..1 y un id por trazo, como en el panel ──
  alternarPizarra() {
    if (this.pz) { this.enviar({ type: 'overlay_toggle', enabled: false }); this.pz = null; }
    else {
      this.pz = { tool: 'brush', color: '#ff3b30', size: 6, items: [], actual: null, laser: [] };
      if (this.teclado) $('captador').blur();
      this.enviar({ type: 'overlay_toggle', enabled: true });
      this.pista('Dibuja con un dedo; con dos, zoom.');
    }
    this.pintarMandos(); this.pintarPizarra();
  }
  idTrazo() { return `${Date.now().toString(36)}-m${++this.seq}`; }
  segmento(a, b) {
    const it = this.pz.actual, [p, q] = [this.punto(a), this.punto(b)];
    this.enviar({ type: it.erase ? 'overlay_erase' : 'overlay_draw', id: it.id, n: [...a, ...b],
      x0: p.x, y0: p.y, x1: q.x, y1: q.y, color: it.color, size: it.size, alpha: it.alpha });
  }
  empezarTrazo(n) {
    const { tool, color, size } = this.pz;
    if (tool === 'laser') { this.laser(n); return; }
    if (tool === 'text') { this.pz.actual = { kind: 'text', n }; return; }
    const id = this.idTrazo();
    if (['brush', 'marker', 'eraser'].includes(tool)) {
      this.pz.actual = { id, color, kind: 'stroke', pts: [n], erase: tool === 'eraser',
        alpha: tool === 'marker' ? .35 : 1, size: size * { brush: 1, marker: 3, eraser: 6 }[tool] };
      this.segmento(n, n);
    } else this.pz.actual = { id, color, size, kind: tool, n: [...n, ...n] };
    this.pintarPizarra();
  }
  seguirTrazo(n) {
    const it = this.pz.actual;
    if (this.pz.tool === 'laser') { this.laser(n); return; }
    if (!it) return;
    if (it.kind === 'text') it.n = n;
    else if (it.kind === 'stroke') {
      const u = it.pts.at(-1);
      if (Math.hypot(n[0] - u[0], n[1] - u[1]) < .0015) return;
      it.pts.push(n); this.segmento(u, n);
    } else it.n = [it.n[0], it.n[1], ...n];
    this.repintar();
  }
  acabarTrazo(cancelado) {
    const it = this.pz.actual;
    if (!it) return;
    if (cancelado) { this.cancelarTrazo(); return; }
    this.pz.actual = null;
    if (it.kind === 'text') {
      const { color, size } = this.pz;
      pedir('Texto en la pizarra', '', { boton: 'Colocar', max: 200 }).then(text => {
        if (!text || !this.vivo || !this.pz) return;
        const t = { id: this.idTrazo(), kind: 'text', n: it.n, text, color, size }, p = this.punto(it.n);
        this.pz.items.push(t);
        this.enviar({ type: 'overlay_text', id: t.id, n: t.n, text, x: p.x, y: p.y, color, size });
        this.pintarPizarra();
      });
      return;
    }
    if (it.kind !== 'stroke') {
      if (Math.hypot(it.n[2] - it.n[0], it.n[3] - it.n[1]) < .003) { this.pintarPizarra(); return; }
      this.enviar({ type: 'overlay_shape', id: it.id, shape: it.kind, n: it.n, color: it.color, size: it.size });
    }
    this.pz.items.push(it);
    this.pintarPizarra();
  }
  cancelarTrazo() {
    const it = this.pz?.actual;
    if (!it) return;
    this.pz.actual = null;
    if (it.kind === 'stroke') this.enviar({ type: 'overlay_undo', id: it.id });
    this.pintarPizarra();
  }
  deshacer() {
    const it = this.pz.items.pop();
    if (it) { this.enviar({ type: 'overlay_undo', id: it.id }); this.pintarPizarra(); }
  }
  limpiar() { this.pz.items = []; this.enviar({ type: 'overlay_clear' }); this.pintarPizarra(); }
  laser(n) {
    const t = performance.now();
    this.pz.laser.push({ n, t });
    if (t - (this._las || 0) >= 33) { this._las = t; this.enviar({ type: 'overlay_laser', n }); }
    this.repintar();
  }
  repintar() { this._raf ||= requestAnimationFrame(() => { this._raf = 0; this.pintarPizarra(); }); }
  pintarPizarra() {
    const c = $('vivo-pizarra'), g = c.getContext('2d'), W = c.width, H = c.height;
    g.clearRect(0, 0, W, H);
    if (!this.pz || !this.vivo) return;
    const k = W / this.w;
    for (const it of [...this.pz.items, this.pz.actual]) {
      if (!it || (it.kind === 'text' && !it.text)) continue;
      g.save();
      g.globalAlpha = it.alpha ?? 1; g.strokeStyle = g.fillStyle = it.color;
      g.lineWidth = Math.max(1, it.size * k); g.lineCap = g.lineJoin = 'round';
      if (it.erase) g.globalCompositeOperation = 'destination-out';
      g.beginPath();
      if (it.kind === 'stroke') {
        g.moveTo(it.pts[0][0] * W, it.pts[0][1] * H);
        if (it.pts.length === 1) g.lineTo(it.pts[0][0] * W + .01, it.pts[0][1] * H);
        for (const p of it.pts.slice(1)) g.lineTo(p[0] * W, p[1] * H);
      } else if (it.kind === 'text') {
        g.font = `bold ${Math.max(10, Math.max(14, it.size * 3) * k)}px "Segoe UI", sans-serif`;
        g.textBaseline = 'top';
        g.fillText(it.text, it.n[0] * W, it.n[1] * H);
      } else {
        const [x0, y0, x1, y1] = [it.n[0] * W, it.n[1] * H, it.n[2] * W, it.n[3] * H];
        if (it.kind === 'rect') g.rect(x0, y0, x1 - x0, y1 - y0);
        else if (it.kind === 'ellipse') g.ellipse((x0 + x1) / 2, (y0 + y1) / 2, Math.abs(x1 - x0) / 2, Math.abs(y1 - y0) / 2, 0, 0, 7);
        else {
          g.moveTo(x0, y0); g.lineTo(x1, y1);
          if (it.kind === 'arrow') {
            const an = Math.atan2(y1 - y0, x1 - x0), L = Math.max(12, g.lineWidth * 4);
            for (const s of [-.45, .45]) { g.moveTo(x1, y1); g.lineTo(x1 - L * Math.cos(an + s), y1 - L * Math.sin(an + s)); }
          }
        }
      }
      if (it.kind !== 'text') g.stroke();
      g.restore();
    }
    const ahora = performance.now();
    this.pz.laser = this.pz.laser.filter(p => ahora - p.t < 800);
    g.fillStyle = '#ff2d55';
    this.pz.laser.forEach((p, i, l) => {
      const vida = 1 - (ahora - p.t) / 800;
      g.globalAlpha = vida;
      g.beginPath(); g.arc(p.n[0] * W, p.n[1] * H, (i === l.length - 1 ? 14 : 6) * vida + 1, 0, 7); g.fill();
    });
    g.globalAlpha = 1;
    if (this.pz.laser.length) this.repintar();
  }

  // ── Mandos ──
  pintarMandos() {
    const mando = (icono, texto, alPulsar, activo) => h('button', { class: 'mando', onclick: alPulsar, 'aria-pressed': activo == null ? null : String(!!activo) }, ico(icono), texto);
    if (this.modo !== 'control') {
      $('mandos').replaceChildren(h('div', { class: 'tira' }, mando('mouse-pointer-2', 'Controlar', () => cambiarVivo('control')),
        mando('message-circle', 'Chat', () => { const k = alumnos[this.sid].key; cerrarVivo(); abrirChat(k); })));
      return;
    }
    const tiras = [];
    if (this.pz) {
      const pz = this.pz, pon = (k, v) => () => { pz[k] = v; this.pintarMandos(); };
      tiras.push(h('div', { class: 'tira' },
        Object.entries(PZ).map(([t, [i, n]]) => h('button', { class: 'pz', 'aria-label': n, title: n, 'aria-pressed': String(pz.tool === t), onclick: pon('tool', t) }, ico(i)))));
      tiras.push(h('div', { class: 'tira' },
        h('button', { class: 'pz', 'aria-label': 'Deshacer', onclick: () => this.deshacer() }, ico('undo-2')),
        h('button', { class: 'pz', 'aria-label': 'Borrar todo', onclick: () => this.limpiar() }, ico('trash-2')),
        Object.entries(PZ_COLORES).map(([c, n]) => h('button', { class: 'color', style: `--c:${c}`, 'aria-label': n, 'aria-pressed': String(pz.color === c), onclick: pon('color', c) })),
        [3, 6, 12].map((g, i) => h('button', { class: 'pz grosor', style: `--g:${5 + i * 5}px`, 'aria-label': `Grosor ${['fino', 'medio', 'grueso'][i]}`, 'aria-pressed': String(pz.size === g), onclick: pon('size', g) }))));
    } else if (this.teclado) {
      const mod = (m, t) => h('button', { class: 'tecla', 'aria-pressed': String(this.mods.has(m)), onclick: () => { this.mods.has(m) ? this.mods.delete(m) : this.mods.add(m); this.pintarMandos(); } }, t);
      const tecla = (k, t, l) => h('button', { class: 'tecla', 'aria-label': l, onclick: () => this.tecla(k) }, t);
      tiras.push(h('div', { class: 'tira' }, mod('ctrl', 'Ctrl'), mod('alt', 'Alt'), mod('shift', 'Mayús'), mod('win', 'Súper'),
        tecla('esc', 'Esc'), tecla('tab', 'Tab'), tecla('left', '←', 'Izquierda'), tecla('up', '↑', 'Arriba'), tecla('down', '↓', 'Abajo'), tecla('right', '→', 'Derecha'),
        tecla('enter', '⏎', 'Intro'), tecla('delete', 'Supr'), tecla('home', 'Inicio'), tecla('end', 'Fin'), tecla('pageup', 'Re Pág'), tecla('pagedown', 'Av Pág'),
        Array.from({ length: 12 }, (_, i) => tecla(`f${i + 1}`, `F${i + 1}`))));
    }
    tiras.push(h('div', { class: 'tira' },
      mando('keyboard', 'Teclado', () => { if (this.pz) this.alternarPizarra(); this.teclado ? $('captador').blur() : this.abrirTeclado(); }, this.teclado),
      mando('grab', 'Arrastrar', () => {
        if (this.pz) this.alternarPizarra();
        this.arrastrar = !this.arrastrar;
        this.pintarMandos();
        this.pista(this.arrastrar ? 'Ahora el dedo arrastra con el botón pulsado: seleccionar, mover ventanas…' : 'El dedo vuelve a desplazar.');
      }, this.arrastrar && !this.pz),
      mando('pen-line', 'Pizarra', () => this.alternarPizarra(), !!this.pz),
      mando('clipboard', 'Portapapeles', () => this.abrirPortapapeles()),
      mando('eye', 'Solo ver', () => cambiarVivo('view'))));
    const antes = $('mandos').offsetHeight;
    // Conservar el desplazamiento de las tiras (la de teclas es larga).
    const desplazadas = [...$('mandos').children].map(t => t.scrollLeft);
    $('mandos').replaceChildren(...tiras);
    tiras.forEach((t, i) => { if (desplazadas.length === tiras.length) t.scrollLeft = desplazadas[i]; });
    if (antes !== $('mandos').offsetHeight && this.caja) this.encajar(true);
  }

  // ── Teclado ──
  // Los teclados táctiles no mandan keydown fiables: componen y corrigen
  // palabras enteras. Se compara lo que había en el campo con lo que hay y se
  // mandan los borrados y los caracteres nuevos. El relleno permite borrar
  // aunque no se haya escrito nada.
  abrirTeclado() {
    this.teclado = true;
    this.rellenar();
    $('captador').focus({ preventScroll: true });
    this.pintarMandos();
  }
  rellenar() { const c = $('captador'); c.value = this.previo = '.'.repeat(24); c.setSelectionRange(24, 24); }
  tecleado(e) {
    const c = $('captador'), antes = [...this.previo], ahora = [...c.value];
    let i = 0;
    while (i < antes.length && i < ahora.length && antes[i] === ahora[i]) i++;
    for (let n = antes.length - i; n > 0; n--) this.tecla('backspace');
    this.escribir(ahora.slice(i).join(''));
    this.previo = c.value;
    if (!e.isComposing && (ahora.length < 6 || ahora.length > 200)) this.rellenar();
  }

  // ── Portapapeles del alumno ──
  abrirPortapapeles() {
    const texto = h('textarea', { placeholder: 'Escribe o pega aquí el texto para el alumno', 'aria-label': 'Texto' });
    abrirHoja('Portapapeles', [
      texto,
      h('button', { class: 'boton principal', onclick: () => {
        const t = texto.value;
        if (!t || t.includes('\0')) return;
        if (t.length > 500000) { aviso('El texto supera los 500 000 caracteres.', true); return; }
        if (!alumnos[this.sid]?.clipboard) this.escribir(t);      // cliente antiguo: tecla a tecla
        else this.enviar({ type: 'paste_text', text: t, id: this.esperar('pegar') });
        cerrarHoja();
      } }, ico('clipboard'), 'Pegar en el alumno'),
      h('button', { class: 'boton', onclick: () => {
        this.campo = texto;
        socket.emit('get_clipboard', { sid: this.sid, session: this.sesion, id: this.esperar('leer') });
      } }, ico('download'), 'Traer lo que ha copiado el alumno')], { alCerrar: () => { this.campo = null; } });
  }
  esperar(op) {
    clearTimeout(this.portapapeles?.reloj);
    const id = ++this.seq;
    this.portapapeles = { id, op, reloj: setTimeout(() => { this.portapapeles = null; aviso('El portapapeles del alumno no ha respondido.', true); }, 6000) };
    return id;
  }
  portapapelesRecibido(d) {
    const p = this.portapapeles;
    if (!p || (d.id !== p.id && alumnos[this.sid]?.clipboard)) return;
    clearTimeout(p.reloj); this.portapapeles = null;
    if (d.error) { aviso(d.error, true); return; }
    if (p.op !== 'leer' || !this.campo) return;
    this.campo.value = d.text || '';
    if (d.text) { this.campo.focus(); this.campo.select(); } else aviso('El portapapeles del alumno está vacío.');
  }
}

function abrirVivo(sid, modo) {
  if (!alumnos[sid]) return;
  if (vivo) cerrarVivo();
  cerrarHoja();
  vivo = new Vivo(sid, modo);
  abrirCapa(_ocultarVivo);
  vivo.abrir();
  avisarVisible();
}
function _ocultarVivo() {
  const v = vivo;
  if (!v) return;
  v.cerrar();
  vivo = null;
  avisarVisible();
}
function cerrarVivo() { cerrarCapa(_ocultarVivo); }
function cambiarVivo(modo) { const { sid } = vivo; abrirVivo(sid, modo); }

const paraVivo = f => d => { if (vivo && d.sid === vivo.sid && d.session === vivo.sesion) f(vivo, d); };
socket.on('webrtc_answer', paraVivo((v, d) => v.respuesta(d)));
socket.on('webrtc_ice', paraVivo((v, d) => v.candidato(d)));
socket.on('clipboard_data', paraVivo((v, d) => v.portapapelesRecibido(d)));
socket.on('live_frame', d => {
  if (vivo && d.sid === vivo.sid && d.session === vivo.sesion && !vivo.webrtc) vivo.jpeg(d);
  else if (d.seq != null) socket.emit('live_frame_ack', { sid: d.sid, session: d.session, seq: d.seq });
});
socket.on('student_view_ended', d => {
  if (vivo?.sid !== d.sid) return;
  cerrarVivo();
  aviso('Otro panel ha tomado la vista de este alumno.');
});

{
  const escena = $('escena'), c = $('captador');
  escena.addEventListener('pointerdown', e => {
    if (!vivo || e.target === c) return;
    e.preventDefault();                   // no quitarle el foco al teclado
    try { escena.setPointerCapture(e.pointerId); } catch { /* puntero ya soltado */ }
    vivo.baja(e);
  });
  escena.addEventListener('mousedown', e => e.preventDefault());
  // Sin esto Chrome calcula una inercia al soltar un trazo rápido y el toque
  // siguiente (una herramienta, «Deshacer»…) solo sirve para pararla: se pierde.
  escena.addEventListener('touchstart', e => { if (e.cancelable && e.target !== c) e.preventDefault(); }, { passive: false });
  escena.addEventListener('pointermove', e => vivo?.mueve(e));
  for (const ev of ['pointerup', 'pointercancel']) escena.addEventListener(ev, e => vivo?.sube(e));
  escena.addEventListener('contextmenu', e => e.preventDefault());
  // Los mandos no deben cerrar el teclado del teléfono al pulsarlos.
  $('mandos').addEventListener('mousedown', e => e.preventDefault());
  c.addEventListener('input', e => vivo?.tecleado(e));
  c.addEventListener('compositionend', () => { if (vivo && [...c.value].length > 200) vivo.rellenar(); });
  c.addEventListener('keydown', e => {
    // Teclado físico (tableta): las teclas que no escriben.
    const k = { Escape: 'esc', Tab: 'tab', ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down', Delete: 'delete', Home: 'home', End: 'end' }[e.key];
    if (k && vivo && !e.isComposing) { e.preventDefault(); vivo.tecla(k); }
  });
  c.addEventListener('blur', () => { if (vivo?.teclado) { vivo.teclado = false; vivo.mods.clear(); vivo.pintarMandos(); } });
  new ResizeObserver(() => { if (vivo) vivo.encajar(true); }).observe(escena);
  $('vivo-ajustar').onclick = () => vivo?.encajar();
  $('vivo-completa').hidden = !document.documentElement.requestFullscreen;
  $('vivo-completa').onclick = async () => {
    if (document.fullscreenElement) { document.exitFullscreen(); return; }
    try {
      await document.documentElement.requestFullscreen();
      await screen.orientation?.lock?.('landscape');
    } catch { /* sin permiso o sin giro: se queda como esté */ }
  };
}

// ── Arranque ─────────────────────────────────────────────────────────────────
let _estado = { vinculado: false, local: false };

function nombreDispositivo() {
  const ua = navigator.userAgent;
  const so = /iPad|Macintosh.*Mobile/.test(ua) ? 'iPad' : /iPhone/.test(ua) ? 'iPhone' : /Android/.test(ua) ? 'Android' : 'Navegador';
  const modelo = /Android [\d.]+; ([^;)]+?)(?: Build|\))/.exec(ua)?.[1];
  return modelo && modelo !== 'K' ? `${so} (${modelo})` : so;
}
async function vincular(codigo) {
  const r = await fetch('/api/movil/vincular', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ codigo, nombre: nombreDispositivo() }) });
  const d = await r.json();
  if (!d.ok) throw new Error(d.error);
}
async function arrancar() {
  aplicarTema();
  const codigo = new URLSearchParams(location.hash.slice(1)).get('c');
  // El código es de un solo uso: fuera de la barra y del historial.
  if (location.hash) history.replaceState(null, '', location.pathname);
  let error = '';
  const estado = async () => (await fetch('/api/movil/estado', { cache: 'no-store' })).json();
  try {
    _estado = await estado();
    if (!_estado.vinculado && codigo) {
      await vincular(codigo);
      _estado = await estado();
      if (!_estado.vinculado) error = 'El navegador no guarda las cookies de VIGIA. Ábrelo fuera del modo privado.';
    }
  } catch (e) { error = e instanceof TypeError ? FUERA ? 'No se pudo hablar con el equipo del profesor. Comprueba que VIGIA sigue abierto y tiene activado el acceso desde cualquier red.'
    : 'No se pudo hablar con el equipo del profesor. Comprueba que el móvil está en la misma Wi-Fi o activa en VIGIA el acceso desde cualquier red.' : e.message; }
  $('vincular').hidden = _estado.vinculado;
  $('app').hidden = !_estado.vinculado;
  if (_estado.vinculado) { irA('alumnos'); pintarAlumnos(); socket.connect(); return; }
  $('v-error').textContent = error; $('v-error').hidden = !error;
}
$('v-form').onsubmit = async e => {
  e.preventDefault();
  $('v-enviar').disabled = true;
  $('v-error').hidden = true;
  try { await vincular($('v-codigo').value); location.reload(); } catch (err) {
    $('v-error').textContent = err instanceof TypeError ? 'No se pudo hablar con el servidor.' : err.message;
    $('v-error').hidden = false;
  }
  $('v-enviar').disabled = false;
};
arrancar();
