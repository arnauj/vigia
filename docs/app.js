// Lector de QR de VIGIA (GitHub Pages).
//
// Por qué existe: la cámara solo funciona en páginas HTTPS y el servidor del
// aula es http://IP. Aquí se lee el código y se SALTA a la dirección que
// contiene; el panel móvil lo sirve el equipo del profesor, por su IP o, si el
// móvil está en otra red, por su túnel https://….trycloudflare.com. Esta web
// nunca habla con el aula.
'use strict';

const $ = id => document.getElementById(id);
const CLAVE = 'vigia-aulas';

/** ¿Es una dirección de red local? Un QR ajeno no debe llevar a cualquier web. */
function esRedLocal(host) {
  if (host === 'localhost' || /^[a-z0-9-]+(\.(local|lan|home|internal))?$/i.test(host) && !/^\d+$/.test(host)) return true;
  const n = host.split('.').map(Number);
  if (n.length !== 4 || n.some(x => !Number.isInteger(x) || x < 0 || x > 255)) return false;
  return n[0] === 10 || n[0] === 127 || (n[0] === 192 && n[1] === 168) ||
    (n[0] === 172 && n[1] >= 16 && n[1] <= 31) || (n[0] === 169 && n[1] === 254) || (n[0] === 100 && n[1] >= 64 && n[1] <= 127);
}
/** Dirección del túnel que abre VIGIA para entrar desde otra red (siempre HTTPS). */
const esTunel = u => u.protocol === 'https:' && !u.port && /^[a-z0-9-]+\.trycloudflare\.com$/.test(u.hostname);
/** URL del panel móvil a partir del texto de un QR, o null si no es de VIGIA. */
function direccionDeQr(texto) {
  let u;
  try { u = new URL(String(texto).trim()); } catch { return null; }
  if (!/^https?:$/.test(u.protocol) || u.pathname !== '/movil' || u.username || u.password || !(esRedLocal(u.hostname) || esTunel(u))) return null;
  const codigo = new URLSearchParams(u.hash.slice(1)).get('c') || '';
  if (codigo && !/^[A-Z0-9]{6,20}$/.test(codigo)) return null;
  return { host: u.host, url: `${u.protocol}//${u.host}/movil${codigo ? '#c=' + codigo : ''}` };
}
/** Lo mismo con lo que se escribe a mano: 192.168.1.2, …:5000, http://…/movil */
function direccionAMano(texto) {
  const t = texto.trim().replace(/^https?:\/\//i, '').split('/')[0];
  let u;
  try { u = new URL(`http://${t}`); } catch { return null; }
  if (/\.trycloudflare\.com$/i.test(u.hostname)) return direccionDeQr(`https://${u.host}/movil`);
  if (!t || !esRedLocal(u.hostname)) return null;
  return direccionDeQr(`http://${u.hostname}:${u.port || (/:80$/.test(t) ? 80 : 5000)}/movil`);
}

// ── Aulas recientes: solo la dirección, nunca el código ──
function leerAulas() {
  try {
    const l = JSON.parse(localStorage.getItem(CLAVE) || '[]');
    return Array.isArray(l) ? l.filter(a => a && direccionDeQr(`http://${a.host}/movil`)) : [];
  } catch { return []; }
}
function guardarAulas(l) { try { localStorage.setItem(CLAVE, JSON.stringify(l.slice(0, 6))); } catch { /* modo privado */ } }
function pintarAulas() {
  const aulas = leerAulas();
  $('recientes').hidden = !aulas.length;
  $('lista').replaceChildren(...aulas.map(a => {
    const li = document.createElement('li');
    li.innerHTML = '<button class="ir"><svg class="ico"><use href="#i-monitor"/></svg><span><span></span><small></small></span></button>' +
      '<button class="quitar"><svg class="ico"><use href="#i-trash-2"/></svg></button>';
    li.querySelector('span span').textContent = a.host;
    li.querySelector('small').textContent = 'Último uso: ' + new Date(a.ts).toLocaleDateString('es', { day: 'numeric', month: 'long' });
    li.querySelector('.ir').onclick = () => ir(direccionDeQr(`http://${a.host}/movil`));
    li.querySelector('.quitar').setAttribute('aria-label', `Quitar ${a.host}`);
    li.querySelector('.quitar').onclick = () => { guardarAulas(leerAulas().filter(x => x.host !== a.host)); pintarAulas(); };
    return li;
  }));
}
function ir(destino) {
  // La dirección del túnel cambia en cada clase: no sirve recordarla.
  if (!destino.url.startsWith('https://')) guardarAulas([{ host: destino.host, ts: Date.now() }, ...leerAulas().filter(a => a.host !== destino.host)]);
  location.href = destino.url;
}
function mensaje(t) { $('mensaje').textContent = t; $('mensaje').hidden = !t; }

// ── Lectura: BarcodeDetector si lo hay (Android); si no, jsQR (iPhone) ──
let _detector;
async function detector() {
  if (_detector) return _detector;
  try {
    if ('BarcodeDetector' in window && (await BarcodeDetector.getSupportedFormats()).includes('qr_code')) {
      const d = new BarcodeDetector({ formats: ['qr_code'] });
      return _detector = async lienzo => (await d.detect(lienzo))[0]?.rawValue;
    }
  } catch { /* anunciado pero sin servicio: jsQR */ }
  if (!window.jsQR) await new Promise((ok, mal) => {
    const s = document.createElement('script');
    s.src = 'vendor/jsqr.min.js'; s.onload = ok; s.onerror = () => mal(new Error('No se pudo cargar el lector. Comprueba la conexión.'));
    document.head.append(s);
  });
  return _detector = async lienzo => {
    const { data, width, height } = lienzo.getContext('2d').getImageData(0, 0, lienzo.width, lienzo.height);
    return jsQR(data, width, height)?.data;
  };
}
const _lienzo = document.createElement('canvas');
_lienzo.getContext('2d', { willReadFrequently: true });
function dibujar(fuente, w, h, max) {
  const k = Math.min(1, max / Math.max(w, h));
  _lienzo.width = Math.round(w * k); _lienzo.height = Math.round(h * k);
  _lienzo.getContext('2d').drawImage(fuente, 0, 0, _lienzo.width, _lienzo.height);
  return _lienzo;
}

let _camara = null, _turno = 0;
function cerrarLector() {
  _turno++;
  _camara?.getTracks().forEach(t => t.stop());
  _camara = null;
  $('video').srcObject = null;
  $('lector').hidden = true;
}
async function abrirLector() {
  mensaje('');
  if (!navigator.mediaDevices?.getUserMedia) { mensaje('Este navegador no deja usar la cámara. Usa la app de cámara del teléfono o «Conectar sin cámara».'); return; }
  const turno = ++_turno;
  $('lector').hidden = false;
  $('lector-texto').textContent = 'Apunta al código QR de VIGIA';
  $('cancelar').focus();
  try {
    const flujo = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment', width: { ideal: 1280 }, height: { ideal: 720 } }, audio: false });
    if (turno !== _turno) { flujo.getTracks().forEach(t => t.stop()); return; }
    _camara = flujo;
    $('video').srcObject = flujo;
    await $('video').play();
    const leer = await detector();
    while (turno === _turno) {
      const v = $('video');
      if (v.videoWidth) {
        let texto;
        try { texto = await leer(dibujar(v, v.videoWidth, v.videoHeight, 800)); } catch { _detector = null; }
        if (turno !== _turno) return;
        if (texto) {
          const destino = direccionDeQr(texto);
          if (destino) { try { navigator.vibrate?.(60); } catch { /* sin permiso */ } cerrarLector(); ir(destino); return; }
          $('lector-texto').textContent = 'Ese código no es de VIGIA';
        }
      }
      await new Promise(r => setTimeout(r, 120));
    }
  } catch (e) {
    if (turno !== _turno) return;
    cerrarLector();
    mensaje(e.name === 'NotAllowedError' ? 'No hay permiso para usar la cámara. Actívalo en los ajustes del navegador para esta web.'
      : e.name === 'NotFoundError' ? 'Este dispositivo no tiene cámara. Usa «Conectar sin cámara».' : `No se pudo abrir la cámara: ${e.message}`);
  }
}

$('leer').onclick = abrirLector;
$('cancelar').onclick = cerrarLector;
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('lector').hidden) cerrarLector(); });
document.addEventListener('visibilitychange', () => { if (document.hidden) cerrarLector(); });
window.addEventListener('pageshow', pintarAulas);
$('foto').onclick = () => $('archivo').click();
$('archivo').onchange = async () => {
  const f = $('archivo').files[0];
  $('archivo').value = '';
  if (!f) return;
  mensaje('');
  try {
    const img = await createImageBitmap(f);
    const leer = await detector();
    let texto;
    for (const max of [1000, 1800, 600]) { texto = await leer(dibujar(img, img.width, img.height, max)); if (texto) break; }
    const destino = texto && direccionDeQr(texto);
    if (destino) ir(destino);
    else mensaje(texto ? 'Ese código no es de VIGIA.' : 'No se ve ningún código QR en la foto.');
  } catch { mensaje('No se pudo leer la foto.'); }
};
$('manual').onsubmit = e => {
  e.preventDefault();
  const destino = direccionAMano($('direccion').value);
  if (destino) ir(destino);
  else mensaje('Escribe la dirección del equipo del profesor, por ejemplo 192.168.1.2:5000 o la que termina en trycloudflare.com.');
};
pintarAulas();
if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => {});
