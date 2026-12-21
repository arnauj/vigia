"""Pizarra y control remoto del panel en Chrome (alumno sintético).

Ejecutar: python3 test_pizarra_browser.py
Requiere dependencias del servidor, playwright y Chrome/Chromium
(VIGIA_TEST_CHROME para indicar el ejecutable).

Comprueba: dock de herramientas, trazos/formas/texto con coordenadas
normalizadas, deshacer, láser y atajos; y en el control remoto: número de
secuencia, coordenadas normalizadas, mouseup aunque se suelte fuera, rueda
acumulada y Esc para el alumno (dos Esc cierran).
"""

import logging
import os
import queue
import shutil
import socket
import tempfile
import threading
import time
from unittest.mock import patch

from playwright.sync_api import sync_playwright
import socketio

import server


def main():
    logging.getLogger('werkzeug').setLevel(logging.ERROR)
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    tmp = tempfile.mkdtemp()
    errors = []
    with patch.object(server, '_PANEL_SETTINGS_FILE', os.path.join(tmp, 'panel.json')), \
         patch.object(server, '_STUDENT_ORDER_FILE', os.path.join(tmp, 'orden.json')), \
         patch.object(server, '_STUDENT_ALIASES_FILE', os.path.join(tmp, 'nombres.json')), \
         patch.object(server, '_student_order', []), \
         patch.object(server, '_student_groups', server._empty_student_groups()):
        threading.Thread(target=lambda: server.socketio.run(
            server.app, host='127.0.0.1', port=port,
            allow_unsafe_werkzeug=True, use_reloader=False), daemon=True).start()
        for _ in range(100):
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.05)
        alumno = socketio.Client()
        eventos = queue.Queue()
        alumno.on('do_input', lambda d: eventos.put(d))
        alumno.on('viewer_start', lambda d: alumno.emit('screen_info', {'w': 1920, 'h': 1080}))
        try:
            alumno.connect(url)
            alumno.emit('register', {'name': 'ana - pc01', 'caps': {'clipboard': True}})

            def esperar(pred, timeout=5):
                fin = time.time() + timeout
                vistos = []
                while time.time() < fin:
                    try:
                        d = eventos.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    vistos.append(d)
                    if pred(d):
                        return d
                raise AssertionError(f'evento no recibido; vistos: {[v.get("type") for v in vistos]}')

            def vaciar():
                while not eventos.empty():
                    eventos.get_nowait()

            with sync_playwright() as p:
                browser = p.chromium.launch(
                    executable_path=os.environ.get('VIGIA_TEST_CHROME') or
                    shutil.which('google-chrome') or shutil.which('chromium'),
                    headless=True, args=['--no-sandbox'])
                page = browser.new_page(viewport={'width': 1600, 'height': 1000})
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.context.grant_permissions(['clipboard-read', 'clipboard-write'])
                page.goto(url, wait_until='networkidle')
                page.wait_for_function('Object.keys(students).length === 1 && socket.connected')
                sid = page.evaluate('Object.keys(students)[0]')
                page.evaluate('(sid) => abrirLiveView(sid, "control")', sid)
                page.wait_for_function('_liveOrigW === 1920')
                assert page.inner_text('#lv-close-label') == 'Cerrar (Esc Esc)'

                # Copia remota, respuesta de otra sesión y pegado de texto local.
                sample = '¡Qué tal! ñ 👋\nsegunda línea\tfin'
                page.keyboard.press('Control+c')
                copied = esperar(lambda d: d.get('type') == 'copy_text')
                alumno.emit('clipboard_data', {'id': copied['id'], 'session': 'antigua', 'text': 'viejo'})
                alumno.emit('clipboard_data', {'id': copied['id'], 'session': copied['session'], 'text': sample})
                page.wait_for_function('async t => (await navigator.clipboard.readText()) === t', arg=sample, timeout=5000)
                for text in [sample, sample * 1000]:
                    page.evaluate('t => navigator.clipboard.writeText(t)', text)
                    page.keyboard.press('Control+v')
                    pasted = esperar(lambda d: d.get('type') == 'paste_text')
                    assert pasted['text'] == text
                    alumno.emit('clipboard_data', {'id': pasted['id'], 'session': pasted['session'], 'pasted': True})
                page.keyboard.press('Control+x')
                cut = esperar(lambda d: d.get('type') == 'copy_text')
                assert cut['cut']
                page.keyboard.press('Control+v')
                esperar(lambda d: d.get('combo') == 'ctrl+v')
                alumno.emit('clipboard_data', {'id': cut['id'], 'session': cut['session'], 'text': sample})
                page.wait_for_function('!clipboardPending')

                # Área de la imagen (16:9 dentro de la vista).
                area = page.evaluate('(() => { const a = _areaContenido(); return [a.cx, a.cy, a.cw, a.ch]; })()')
                cx, cy, cw, ch = area
                def punto(fx, fy):
                    return cx + fx * cw, cy + fy * ch

                # ── Control remoto ──
                vaciar()
                page.mouse.move(*punto(0.25, 0.5))
                d = esperar(lambda d: d.get('type') == 'mousemove')
                assert abs(d['nx'] - 0.25) < 0.01 and abs(d['ny'] - 0.5) < 0.01, d
                assert isinstance(d.get('q'), int)
                # Pulsar dentro y soltar FUERA de la imagen: el mouseup llega.
                page.mouse.down()
                esperar(lambda d: d.get('type') == 'mousedown')
                page.mouse.move(5, 5)
                page.mouse.up()
                up = esperar(lambda d: d.get('type') == 'mouseup')
                assert up['button'] == 'left'
                # Rueda fina (touchpad): se acumula hasta un paso entero.
                page.mouse.move(*punto(0.5, 0.5))
                for _ in range(4):
                    page.mouse.wheel(0, 30)
                sc = esperar(lambda d: d.get('type') == 'scroll')
                assert sc['dy'] == -1, sc
                # Esc va al alumno; dos seguidos cierran la vista.
                page.keyboard.press('Escape')
                d = esperar(lambda d: d.get('type') == 'keypress')
                assert d['key'] == 'esc'
                assert page.is_visible('#liveview-overlay')

                # ── Pizarra ──
                page.click('#lv-overlay-toggle')
                esperar(lambda d: d.get('type') == 'overlay_toggle' and d.get('enabled'))
                assert page.is_visible('#pz-dock')
                assert page.get_attribute('#pz-dock [data-tool="brush"]', 'class').endswith('active')
                # Pincel
                vaciar()
                page.mouse.move(*punto(0.1, 0.1)); page.mouse.down()
                page.mouse.move(*punto(0.3, 0.1), steps=5); page.mouse.up()
                d = esperar(lambda d: d.get('type') == 'overlay_draw' and d['n'][2] > 0.2)
                assert abs(d['n'][3] - 0.1) < 0.01 and d['id']
                # Ningún clic llega al alumno mientras se dibuja.
                time.sleep(0.2)
                assert not any(e.get('type') in ('mousedown', 'mouseup')
                               for e in list(eventos.queue))
                # La goma solo quita la zona recorrida y se deshace de una vez.
                def tinta(x):
                    return page.evaluate("""x => {
                        const [px, py] = _pzPx([x, .1]);
                        return _overlayCtx.getImageData(px, py, 1, 1).data[3];
                    }""", x)
                assert tinta(.2)
                page.keyboard.press('g')
                assert page.is_visible('#pz-dock [data-tool="eraser"].active')
                page.mouse.move(*punto(.2, .07))
                page.mouse.down()
                page.mouse.move(*punto(.2, .13), steps=3)
                page.mouse.up()
                goma = esperar(lambda d: d.get('type') == 'overlay_erase')
                assert not tinta(.2) and tinta(.15)
                page.keyboard.press('Control+z')
                assert esperar(lambda d: d.get('type') == 'overlay_undo')['id'] == goma['id']
                assert tinta(.2)
                # Rectángulo con atajo R
                page.keyboard.press('r')
                assert page.get_attribute('#pz-dock [data-tool="rect"]', 'class').endswith('active')
                page.mouse.move(*punto(0.4, 0.4)); page.mouse.down()
                page.mouse.move(*punto(0.6, 0.7), steps=4); page.mouse.up()
                r = esperar(lambda d: d.get('type') == 'overlay_shape')
                assert r['shape'] == 'rect' and abs(r['n'][2] - 0.6) < 0.01, r
                # Color y grosor desde el dock
                page.click('#pz-dock [data-color="#0a84ff"]')
                page.click('#pz-dock [data-size="12"]')
                # Texto: clic donde escribir, Enter coloca.
                page.keyboard.press('t')
                page.mouse.click(*punto(0.5, 0.2))
                page.wait_for_selector('#lv-floating-text', state='visible')
                page.keyboard.type('Mira aquí')
                page.keyboard.press('Enter')
                t = esperar(lambda d: d.get('type') == 'overlay_text')
                assert t['text'] == 'Mira aquí' and t['color'] == '#0a84ff' and t['size'] == 12
                assert abs(t['n'][0] - 0.5) < 0.01
                # Deshacer el texto
                page.keyboard.press('Control+z')
                u = esperar(lambda d: d.get('type') == 'overlay_undo')
                assert u['id'] == t['id']
                assert page.evaluate('_pzItems.length') == 2
                # Láser
                page.keyboard.press('x')
                page.mouse.move(*punto(0.55, 0.5), steps=3)
                page.wait_for_function("""() => {
                    const [x,y] = _pzPx([.55, .5]);
                    return document.getElementById('pz-laser').getContext('2d')
                        .getImageData(x,y,1,1).data[3] > 100;
                }""", timeout=2000)
                esperar(lambda d: d.get('type') == 'overlay_laser')
                # El lienzo local se redibuja al cambiar el tamaño (no se pierde).
                page.set_viewport_size({'width': 1200, 'height': 900})
                page.wait_for_timeout(200)
                assert page.evaluate('_pzItems.length') == 2
                # M vuelve al ratón: los clics vuelven al alumno.
                page.keyboard.press('m')
                vaciar()
                page.mouse.click(600, 450)
                esperar(lambda d: d.get('type') == 'mousedown')
                # Limpiar
                page.keyboard.press('p')
                page.click('#pz-dock button[title^="Borrar todo"]')
                esperar(lambda d: d.get('type') == 'overlay_clear')
                assert page.evaluate('_pzItems.length') == 0

                # Dos Esc seguidos cierran la vista (y quitan la pizarra al alumno).
                page.keyboard.press('m')
                page.keyboard.press('Escape'); page.keyboard.press('Escape')
                page.wait_for_selector('#liveview-overlay', state='hidden')

                assert not errors, errors
                browser.close()
        finally:
            if alumno.connected:
                alumno.disconnect()
    print('PASS: pizarra (dock, pincel, formas, texto, deshacer, láser, atajos) y control remoto (secuencia, coordenadas, mouseup fuera, rueda, Esc); sin errores JavaScript.')


if __name__ == '__main__':
    main()
