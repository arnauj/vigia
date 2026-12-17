// VIGIA — puente entre las páginas del alumno y vigia_ui.py (WebKit2GTK).
// Python → página: vigia_ui llama a window.vigia.recibir(datos).
// Página → Python: vigia.enviar({ev: …}) (postMessage al manejador «vigia»).
(function () {
  'use strict';
  const oyentes = [];
  const vigia = {
    enviar(obj) {
      try { window.webkit.messageHandlers.vigia.postMessage(JSON.stringify(obj)); }
      catch (e) { console.log('[vigia] sin puente:', obj); }
    },
    al_recibir(fn) { oyentes.push(fn); },
    recibir(datos) { oyentes.forEach(fn => { try { fn(datos); } catch (e) { console.error(e); } }); },
  };
  window.vigia = vigia;

  // Iconos de lucide en línea (los alumnos pueden no tener Internet).
  const P = {
    'message-circle': '<path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z"/>',
    'mail': '<rect width="20" height="16" x="2" y="4" rx="2"/><path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/>',
    'send': '<path d="M14.536 21.686a.5.5 0 0 0 .937-.024l6.5-19a.496.496 0 0 0-.635-.635l-19 6.5a.5.5 0 0 0-.024.937l7.93 3.18a2 2 0 0 1 1.112 1.11z"/><path d="m21.854 2.147-10.94 10.939"/>',
    'paperclip': '<path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"/>',
    'file': '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/>',
    'x': '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    'lock': '<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    'check': '<path d="M20 6 9 17l-5-5"/>',
    'smile': '<circle cx="12" cy="12" r="10"/><path d="M8 14s1.5 2 4 2 4-2 4-2"/><line x1="9" x2="9.01" y1="9" y2="9"/><line x1="15" x2="15.01" y1="9" y2="9"/>',
  };
  vigia.icono = (nombre, clase = '') =>
    `<svg class="i ${clase}" viewBox="0 0 24 24" aria-hidden="true">${P[nombre] || ''}</svg>`;

  vigia.esc = (s) => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');

  // HTML del profesor: se pinta tal cual sale de su editor, pero sin nada
  // ejecutable (scripts, iframes, manejadores on*, URLs javascript:).
  vigia.sanear = (html) => {
    const doc = new DOMParser().parseFromString(`<div>${html || ''}</div>`, 'text/html');
    doc.querySelectorAll('script,style,iframe,object,embed,link,meta,form,input,button,textarea,select')
      .forEach(n => n.remove());
    doc.querySelectorAll('*').forEach(el => {
      for (const a of [...el.attributes]) {
        const n = a.name.toLowerCase(), v = a.value.trim().toLowerCase();
        if (n.startsWith('on') || ((n === 'href' || n === 'src') && v.startsWith('javascript:')))
          el.removeAttribute(a.name);
      }
    });
    return doc.body.firstChild.innerHTML;
  };

  vigia.tam = (n) => !n ? '' : n < 1024 ? `${n} B` : n < 1048576 ? `${Math.round(n / 1024)} KB`
    : `${(n / 1048576).toFixed(1)} MB`;

  // Adjunto: botón que abre el archivo ya guardado en Descargas.
  vigia.adjunto = (f) => {
    if (f.ruta) {
      const b = document.createElement('button');
      b.type = 'button'; b.className = 'adjunto';
      b.title = `Abrir · guardado en ${f.ruta}`;
      b.innerHTML = `${vigia.icono('file')}<span>${vigia.esc(f.name)}</span><small>${vigia.tam(f.size)}</small>`;
      b.onclick = () => vigia.enviar({ ev: 'abrir', ruta: f.ruta });
      return b;
    }
    const s = document.createElement('span');
    s.className = 'adjunto inerte';
    s.innerHTML = `${vigia.icono('file')}<span>${vigia.esc(f.name)}</span>`;
    return s;
  };

  // Emojis por categorías (los mismos que el panel, templates/dashboard.html).
  const EMOJIS = [
    ['😀', '😀 😃 😄 😁 😆 😅 😂 🤣 😊 😇 🙂 😉 😍 🥰 😘 😋 😜 🤪 🤓 😎 🥳 🤩 🤔 🤨 😐 😑 😶 🙄 😏 😴 😌 😮 😯 😲 😳 🥺 😢 😭 😤 😠 😡 🤯 😱 😨 😰 😥 🤗 🤫 🤭 😬 🙃 🫠 😵 🤒 🤕 🤧 😷 🥱'],
    ['👍', '👍 👎 👌 ✌️ 🤞 🤟 🤘 👏 🙌 👐 🤲 🙏 ✍️ 💪 👀 👋 🤚 ✋ 🖐️ 👊 ✊ 🤛 🤜 ☝️ 👆 👇 👈 👉 🫶 🤝 💯 ✅ ❌ ❓ ❗ ⚠️ 🚫 ⛔ 🔥 ✨ ⭐ 🌟 💡 🎉 🎊 🏆 🥇 🎯'],
    ['📚', '📚 📖 📝 ✏️ 🖊️ 📌 📎 📏 📐 🗂️ 📁 📄 📊 📈 🗓️ ⏰ ⏳ ⌛ 🔔 💻 🖥️ ⌨️ 🖱️ 🖨️ 💾 💿 🔌 🔋 📱 📷 🎧 🔍 🔒 🔓 🔑 🛠️ 🔧 🐞 🧪 🧮 🧠 🎓 🏫 🚀'],
    ['❤️', '❤️ 🧡 💛 💚 💙 💜 🖤 🤍 💔 💖 💬 💭 🗨️ ➡️ ⬅️ ⬆️ ⬇️ 🔄 ➕ ➖ ✖️ ➗ 🟢 🟡 🔴 🔵 ⚪ ⚫ 🆗 🆕 🆘 ℹ️ ☕ 🍕 🍎 🌈 ☀️ 🌧️ ❄️ 🐱 🐶 🦊 🐼'],
  ];

  function _selectorEmojis(pop, alElegir) {
    // Rellena un .emoji-pop con pestañas de categorías y la rejilla.
    pop.innerHTML = '<div class="emoji-tabs"></div><div class="emoji-grid"></div>';
    const tabs = pop.querySelector('.emoji-tabs'), grid = pop.querySelector('.emoji-grid');
    const mostrar = (i) => {
      tabs.querySelectorAll('button').forEach((b, j) => b.classList.toggle('on', i === j));
      grid.innerHTML = '';
      EMOJIS[i][1].split(' ').forEach(e => {
        const b = document.createElement('button');
        b.type = 'button'; b.textContent = e; b.title = e;
        b.onmousedown = (ev) => ev.preventDefault();      // no robar el foco del editor
        b.onclick = () => alElegir(e);
        grid.appendChild(b);
      });
    };
    EMOJIS.forEach(([icono], i) => {
      const b = document.createElement('button');
      b.type = 'button'; b.textContent = icono;
      b.onmousedown = (ev) => ev.preventDefault();
      b.onclick = () => mostrar(i);
      tabs.appendChild(b);
    });
    mostrar(0);
  }

  function _soloEmojis(html) {
    const t = String(html || '').replace(/<[^>]+>/g, '').replace(/&nbsp;|\s/g, '');
    return t.length > 0 && t.length <= 16 && /^(\p{Extended_Pictographic}|\p{Emoji_Component}|‍|️)+$/u.test(t);
  }
  vigia.selectorEmojis = _selectorEmojis;
  vigia.soloEmojis = _soloEmojis;

  // Los enlaces se abren en el navegador del sistema, no dentro de la ventana.
  document.addEventListener('click', (e) => {
    const a = e.target.closest('a[href]');
    if (!a) return;
    e.preventDefault();
    const url = a.getAttribute('href');
    if (/^(https?|mailto):/i.test(url)) vigia.enviar({ ev: 'abrir_url', url });
  });
  document.addEventListener('contextmenu', (e) => {
    if (!e.target.closest('textarea, input')) e.preventDefault();
  });
  document.addEventListener('DOMContentLoaded', () => vigia.enviar({ ev: 'pagina_lista' }));
})();
