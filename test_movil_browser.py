"""Control desde el móvil de punta a punta, en Chrome con táctil emulado.

Ejecutar: python3 test_movil_browser.py [CARPETA_CAPTURAS]
Requiere dependencias del servidor, Pillow, playwright y Chrome/Chromium
(VIGIA_TEST_CHROME para indicar el ejecutable).

Recorre el camino real: el panel enseña el QR → el lector de docs/ (GitHub
Pages) lo ve por la CÁMARA (un vídeo con el QR) → salta al servidor por la IP de
la red → el móvil queda vinculado y maneja a dos alumnos sintéticos.
"""

import functools
import http.server
import io
import logging
import os
import queue
import shutil
import socket
import sys
import tempfile
import threading
import time
from unittest.mock import patch

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright
import socketio

import movil
import server

DIR = os.path.dirname(os.path.abspath(__file__))
CAPTURAS = sys.argv[1] if len(sys.argv) > 1 else None


def pantalla(texto, color, ancho=1280):
    img = Image.new('RGB', (1280, 720), color)
    d = ImageDraw.Draw(img)
    d.rectangle((60, 60, 900, 560), fill='white')
    d.rectangle((60, 60, 900, 100), fill='#334')
    d.text((90, 130), texto, fill='black', font_size=48)
    for i in range(6):
        d.rectangle((90, 220 + i * 45, 500 + (i * 137) % 300, 240 + i * 45), fill='#bbc')
    buf = io.BytesIO()
    img.resize((ancho, ancho * 9 // 16)).save(buf, 'JPEG')
    return buf.getvalue()


def uri(jpeg):
    import base64
    return 'data:image/jpeg;base64,' + base64.b64encode(jpeg).decode()


def video_con(png, ruta):
    """Vídeo Y4M de un fotograma: es lo que «ve» la cámara falsa de Chrome."""
    lienzo = Image.new('L', (640, 480), 120)
    qr = Image.open(io.BytesIO(png)).convert('L').resize((300, 300))
    lienzo.paste(qr, (170, 90))
    with open(ruta, 'wb') as f:
        f.write(b'YUV4MPEG2 W640 H480 F10:1 Ip A1:1 C420jpeg\n')
        for _ in range(3):
            f.write(b'FRAME\n' + lienzo.tobytes() + bytes([128]) * (640 * 480 // 2))


def main():
    logging.getLogger('werkzeug').setLevel(logging.ERROR)
    # IP de aula ficticia: Chrome la lleva a la real (la del equipo de pruebas
    # puede no ser privada, y el lector solo acepta direcciones de red local).
    reales = movil.ips_locales()
    assert reales, 'Esta prueba necesita una IP que no sea 127.0.0.1'
    ips = ['192.168.77.10']
    with socket.socket() as probe:
        probe.bind(('0.0.0.0', 0))
        port = probe.getsockname()[1]
    tmp = tempfile.mkdtemp()
    errors, peers = [], []
    solo_loopback = lambda env: movil.es_loopback(env.get('REMOTE_ADDR') or '127.0.0.1') and movil.mismo_origen(env)

    class Silencioso(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args): pass
    lector = http.server.ThreadingHTTPServer(
        ('127.0.0.1', 0), functools.partial(Silencioso, directory=os.path.join(DIR, 'docs')))
    threading.Thread(target=lector.serve_forever, daemon=True).start()

    with patch.object(server, '_PANEL_SETTINGS_FILE', os.path.join(tmp, 'panel.json')), \
         patch.object(server, '_CLASS_SETTINGS_FILE', os.path.join(tmp, 'aula.json')), \
         patch.object(server, '_STUDENT_ORDER_FILE', os.path.join(tmp, 'orden.json')), \
         patch.object(server, '_STUDENT_ALIASES_FILE', os.path.join(tmp, 'nombres.json')), \
         patch.object(server, '_panel_settings', dict(server._PANEL_SETTINGS_DEFAULT)), \
         patch.object(server, '_student_order', []), \
         patch.object(server, '_student_groups', server._empty_student_groups()), \
         patch.object(server, '_moviles', movil.Dispositivos(os.path.join(tmp, 'moviles.json'))), \
         patch.object(movil, 'ips_locales', lambda *a, **k: list(ips)), \
         patch.object(movil, 'es_local', solo_loopback):     # este equipo hace también de móvil
        threading.Thread(target=lambda: server.socketio.run(
            server.app, host='0.0.0.0', port=port, allow_unsafe_werkzeug=True, use_reloader=False), daemon=True).start()
        for _ in range(100):
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.05)
        recibido = queue.Queue()

        def esperar(nombre, cond=lambda d: True, timeout=5):
            fin = time.time() + timeout
            while time.time() < fin:
                try:
                    n, d = recibido.get(timeout=max(.01, fin - time.time()))
                except queue.Empty:
                    break
                if n == nombre and cond(d):
                    return d
            raise AssertionError(f'No llegó {nombre} al alumno')

        def nada(nombre, ms=300):
            time.sleep(ms / 1000)
            llegados = []
            while not recibido.empty():
                llegados.append(recibido.get())
            assert not [d for n, d in llegados if n == nombre], llegados

        try:
            colores = {'ana - pc01': '#28527a', 'bea - pc02': '#7a4a28', 'carlos - pc03': '#2f6b3c', 'dani - pc04': '#5b3a7a'}
            for nombre, color in colores.items():
                peer = socketio.Client()
                if nombre.startswith('ana'):
                    for ev in ('do_input', 'lock_screen', 'unlock_screen', 'show_message', 'chat_open', 'chat_message', 'exec_command', 'viewer_start', 'viewer_stop', 'get_clipboard'):
                        peer.on(ev, lambda d=None, ev=ev: recibido.put((ev, d)))
                peer.connect(f'http://127.0.0.1:{port}', transports=['websocket'])
                peer.emit('register', {'name': nombre, 'caps': {'clipboard': True, 'webrtc': False}})
                peer.emit('screenshot', {'image': uri(pantalla(nombre, color, 720))})
                peers.append(peer)
            ana = peers[0]

            with sync_playwright() as p:
                exe = os.environ.get('VIGIA_TEST_CHROME') or shutil.which('google-chrome') or shutil.which('chromium')
                browser = p.chromium.launch(executable_path=exe, headless=True, args=['--no-sandbox'])
                panel = browser.new_page(viewport={'width': 1440, 'height': 900})
                panel.set_default_timeout(8000)
                panel.on('pageerror', lambda e: errors.append(f'panel: {e}'))
                panel.goto(f'http://127.0.0.1:{port}', wait_until='networkidle')
                panel.wait_for_function('Object.keys(students).length === 4')
                panel.evaluate('abrirSettings()')
                panel.click('#cfg-tab-movil')
                panel.click('#movil-mostrar')
                panel.wait_for_selector('#movil-qr svg')
                if panel.locator('#movil-ip').is_visible():      # solo sale si hay varias redes
                    panel.select_option('#movil-ip', ips[0])
                panel.locator('.settings-movil').scroll_into_view_if_needed()
                if CAPTURAS:
                    panel.screenshot(path=f'{CAPTURAS}/panel-qr.png')
                camara = os.path.join(tmp, 'qr.y4m')
                video_con(panel.locator('#movil-qr').screenshot(), camara)

                # ── El lector de GitHub Pages ve el QR con la cámara ──
                telefono = p.chromium.launch(executable_path=exe, headless=True, args=[
                    '--no-sandbox', f'--host-resolver-rules=MAP {ips[0]} {reales[0]}', '--no-proxy-server', '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream',
                    f'--use-file-for-fake-video-capture={camara}'])
                ctx = telefono.new_context(**{**p.devices['Pixel 7'], 'locale': 'es-ES'}, color_scheme='dark')
                m = ctx.new_page()
                m.set_default_timeout(8000)
                m.on('pageerror', lambda e: errors.append(f'móvil: {e}'))
                foto = lambda n: CAPTURAS and m.screenshot(path=f'{CAPTURAS}/{n}.png', animations='disabled')
                m.goto(f'http://127.0.0.1:{lector.server_port}/', wait_until='networkidle')
                foto('lector')
                # Lo que no es de VIGIA no se abre.
                malas = m.evaluate('''['https://malo.example/movil#c=ABCDEFGH', 'http://8.8.8.8/movil', 'http://192.168.1.2:5000/otra',
                    'javascript:alert(1)', 'http://192.168.1.2@malo.example/movil', 'hola', 'http://192.168.1.2:5000/movil#c=<x>',
                    'http://a-b.trycloudflare.com/movil', 'https://a.trycloudflare.com.malo.example/movil', 'https://malo-trycloudflare.com/movil', 'https://a.trycloudflare.com:8443/movil'].map(direccionDeQr)''')
                assert malas == [None] * 11, malas
                assert m.evaluate("[direccionAMano('192.168.1.2').url, direccionAMano('http://10.0.0.5:8080/').url, direccionAMano('google.com')]") == \
                    ['http://192.168.1.2:5000/movil', 'http://10.0.0.5:8080/movil', None]
                assert m.evaluate("[direccionDeQr('https://uno-dos.trycloudflare.com/movil#c=ABCDEFGH').url, direccionAMano('uno-dos.trycloudflare.com').url]") == \
                    ['https://uno-dos.trycloudflare.com/movil#c=ABCDEFGH', 'https://uno-dos.trycloudflare.com/movil']
                # Acceso desde otra red: el QR pasa a llevar la dirección del túnel.
                with patch.object(server._tunel, 'iniciar', lambda puerto: None):
                    panel.click('label[for=movil-tunel]')
                    for estado in ({'estado': 'descargando', 'progreso': 40}, {'estado': 'activo', 'url': 'https://uno-dos.trycloudflare.com'}):
                        server.socketio.emit('movil_tunel', estado, to='equipo_profesor')
                    panel.wait_for_function("document.getElementById('movil-url').textContent === 'https://uno-dos.trycloudflare.com/movil'")
                    assert panel.locator('#movil-ip option').count() == 2
                    if CAPTURAS:
                        panel.screenshot(path=f'{CAPTURAS}/panel-tunel.png')
                    panel.select_option('#movil-ip', ips[0])
                    video_con(panel.locator('#movil-qr').screenshot(), camara)
                m.tap('#leer')
                m.wait_for_url(f'http://{ips[0]}:{port}/movil', timeout=20000)
                m.wait_for_selector('.tarjeta')
                m.wait_for_function("document.querySelectorAll('.tarjeta img:not([hidden])').length === 4")
                assert m.evaluate('location.hash') == ''
                panel.wait_for_selector('.movil-fila .name-dot.on')
                assert panel.locator('#movil-qr-box').is_hidden(), 'el QR usado sigue a la vista'
                panel.evaluate('cerrarSettings()')
                foto('alumnos')

                # ── Ficha, bloqueo y botón atrás ──
                m.tap('.tarjeta >> nth=0')
                m.wait_for_selector('.hoja')
                foto('ficha')
                m.tap('text=Bloquear pantalla')
                esperar('lock_screen')
                m.wait_for_selector('.tarjeta.bloqueado')
                panel.wait_for_function("document.getElementById('stat-locked').textContent.startsWith('1')")
                m.tap('.tarjeta >> nth=0')
                m.go_back()
                m.wait_for_selector('#hojas', state='hidden')
                assert m.url.endswith('/movil')

                # ── Chat en los dos sentidos ──
                m.tap('.tarjeta >> nth=0')
                m.tap('.hoja .fila:has-text("Chat")')
                esperar('chat_open')
                m.fill('#chat-texto', 'Hola <b>Ana</b>\n¿vas bien?')
                m.tap('#chat-enviar')
                msg = esperar('chat_message')['msg']
                assert msg['html'] == 'Hola &lt;b&gt;Ana&lt;/b&gt;<br>¿vas bien?', msg
                ana.emit('chat_reply', {'text': 'Sí, <img src=x onerror=alert(1)> gracias'})
                m.wait_for_function("document.querySelectorAll('.msg').length === 2")
                assert m.locator('.burbuja img').count() == 0
                foto('chat')
                m.tap('#chat [data-atras]')
                ana.emit('chat_reply', {'text': 'Otra cosa'})
                m.wait_for_selector('#chats-nuevos:not([hidden])')
                m.tap('[data-vista=chats]')
                foto('chats')

                # ── Aula: mensaje a todos, comando, pantallas del profesor ──
                m.tap('[data-vista=aula]')
                foto('aula')
                m.tap('text=Mensaje a todos')
                m.fill('.hoja textarea', 'Guardad el trabajo')
                m.tap('.hoja .boton.principal')
                assert esperar('show_message')['body'] == 'Guardad el trabajo'
                m.tap('text=Comando en todos')
                m.fill('.hoja .orden input', 'hostname')
                m.tap('.hoja .orden button')
                orden = esperar('exec_command')
                ana.emit('command_output', {'cmd_id': orden['cmd_id'], 'command': 'hostname', 'stdout': 'pc01\n', 'returncode': 0})
                m.wait_for_selector('.salida pre')
                foto('comando')
                m.go_back()

                # ── Control remoto ──
                m.tap('[data-vista=alumnos]')
                m.tap('.tarjeta >> nth=0')
                m.tap('.hoja .boton:has-text("Controlar")')
                inicio = esperar('viewer_start')
                assert inicio['mode'] == 'control'
                for seq in range(1, 4):
                    ana.emit('remote_frame', {'image': pantalla('ana - pc01', '#28527a'), 'orig_w': 1920, 'orig_h': 1080, 'seq': seq, 'session': inicio['session']})
                m.wait_for_function('vivo && vivo.w === 1280 && !vivo.img.hidden')
                m.wait_for_timeout(200)
                caja = m.locator('#lienzo').bounding_box()
                assert abs(caja['width'] / caja['height'] - 16 / 9) < .02, caja
                en = lambda x, y: (caja['x'] + caja['width'] * x, caja['y'] + caja['height'] * y)
                foto('control')
                m.touchscreen.tap(*en(.25, .5))
                d = esperar('do_input', lambda d: d['type'] == 'mousedown')
                assert abs(d['nx'] - .25) < .01 and abs(d['ny'] - .5) < .01 and d['button'] == 'left', d
                q = esperar('do_input', lambda d: d['type'] == 'mouseup')['q']
                assert q > d['q']

                cdp = ctx.new_cdp_session(m)

                def dedos(tipo, *puntos):
                    cdp.send('Input.dispatchTouchEvent', {'type': tipo, 'touchPoints': [
                        {'x': x, 'y': y, 'id': i} for i, (x, y) in enumerate(puntos)]})

                # Mantener pulsado = botón derecho; deslizar = rueda.
                dedos('touchStart', en(.5, .5)); time.sleep(.65); dedos('touchEnd')
                assert esperar('do_input', lambda d: d['type'] == 'mousedown')['button'] == 'right'
                esperar('do_input', lambda d: d['type'] == 'mouseup')
                dedos('touchStart', en(.5, .8))
                for i in range(1, 9):
                    dedos('touchMove', (en(.5, .8)[0], en(.5, .8)[1] - i * 14))
                dedos('touchEnd')
                assert esperar('do_input', lambda d: d['type'] == 'scroll')['dy'] < 0
                nada('nunca')

                # Pellizco: zoom, sin mandar clics; y el toque sigue en su sitio.
                (x, y) = en(.5, .5)
                dedos('touchStart', (x - 40, y)); dedos('touchStart', (x - 40, y), (x + 40, y))
                for i in range(1, 6):
                    dedos('touchMove', (x - 40 - i * 16, y), (x + 40 + i * 16, y))
                dedos('touchEnd')
                nada('do_input')
                assert m.evaluate('vivo.z') > 2.5
                m.touchscreen.tap(x, y)
                d = esperar('do_input', lambda d: d['type'] == 'mousedown')
                assert abs(d['nx'] - .5) < .02 and abs(d['ny'] - .5) < .02, d
                m.tap('#vivo-ajustar')
                assert m.evaluate('vivo.z') == 1

                # Arrastrar con el botón pulsado.
                m.tap('.mando:has-text("Arrastrar")')
                dedos('touchStart', en(.2, .2)); dedos('touchMove', en(.4, .4)); time.sleep(.03); dedos('touchMove', en(.6, .6)); dedos('touchEnd')
                esperar('do_input', lambda d: d['type'] == 'mousedown' and abs(d['nx'] - .2) < .02)
                esperar('do_input', lambda d: d['type'] == 'mousemove')
                esperar('do_input', lambda d: d['type'] == 'mouseup' and abs(d['nx'] - .6) < .02)
                m.tap('.mando:has-text("Arrastrar")')

                # Teclado: letras, tilde, corrección del teclado táctil, combinaciones.
                m.tap('.mando:has-text("Teclado")')
                m.keyboard.insert_text('añ')
                assert [esperar('do_input', lambda d: d['type'] == 'type')['char'] for _ in 'añ'] == ['a', 'ñ']
                m.keyboard.press('Backspace')
                assert esperar('do_input', lambda d: d['type'] == 'keypress')['key'] == 'backspace'
                m.evaluate("(() => { const c = $('captador'); c.value = c.value.slice(0, -1) + 'hola'; c.dispatchEvent(new InputEvent('input')); })()")
                assert esperar('do_input', lambda d: d['type'] == 'keypress')['key'] == 'backspace'
                assert ''.join(esperar('do_input', lambda d: d['type'] == 'type')['char'] for _ in range(4)) == 'hola'
                m.tap('.tecla:has-text("Ctrl")')
                assert m.evaluate("document.activeElement.id") == 'captador', 'los mandos cierran el teclado'
                m.keyboard.insert_text('S')
                assert esperar('do_input', lambda d: d['type'] == 'keycombo')['combo'] == 'ctrl+s'
                assert m.locator('.tecla[aria-pressed=true]').count() == 0
                foto('teclado')
                m.tap('.mando:has-text("Teclado")')

                # Pizarra: trazo, forma, deshacer; el segundo dedo cancela el trazo.
                m.tap('.mando:has-text("Pizarra")')
                esperar('do_input', lambda d: d['type'] == 'overlay_toggle' and d['enabled'])
                m.wait_for_timeout(100)
                caja = m.locator('#lienzo').bounding_box()
                dedos('touchStart', en(.2, .3))
                for i in range(1, 8):
                    dedos('touchMove', en(.2 + i * .05, .3 + (i % 2) * .1))
                dedos('touchEnd')
                trazo = esperar('do_input', lambda d: d['type'] == 'overlay_draw' and d['n'][0] != d['n'][2])
                m.tap('[aria-label="Flecha"]'); m.tap('[aria-label="Azul"]')
                dedos('touchStart', en(.8, .8)); dedos('touchMove', en(.5, .5)); dedos('touchEnd')
                forma = esperar('do_input', lambda d: d['type'] == 'overlay_shape')
                assert (forma['shape'], forma['color']) == ('arrow', '#0a84ff') and abs(forma['n'][2] - .5) < .02, forma
                foto('pizarra')
                m.tap('[aria-label="Deshacer"]')
                assert esperar('do_input', lambda d: d['type'] == 'overlay_undo')['id'] == forma['id'] != trazo['id']
                m.tap('.mando:has-text("Pizarra")')

                # Portapapeles.
                m.tap('.mando:has-text("Portapapeles")')
                m.tap('text=Traer lo que ha copiado')
                pide = esperar('get_clipboard')
                ana.emit('clipboard_data', {'text': 'copiado', 'id': pide['id'], 'session': pide['session']})
                m.wait_for_function("document.querySelector('.hoja textarea').value === 'copiado'")
                m.tap('text=Pegar en el alumno')
                assert esperar('do_input', lambda d: d['type'] == 'paste_text')['text'] == 'copiado'
                m.set_viewport_size({'width': 839, 'height': 412})
                m.wait_for_timeout(250)
                foto('control-apaisado')
                m.set_viewport_size({'width': 412, 'height': 839})
                m.go_back()
                esperar('viewer_stop')

                # ── Selección, ajustes y vuelta tras un corte ──
                m.tap('#btn-elegir')
                m.tap('.tarjeta >> nth=0'); m.tap('.tarjeta >> nth=1')
                foto('seleccion')
                m.tap('[data-sel=liberar]')
                esperar('unlock_screen')
                m.tap('#btn-elegir')
                m.tap('[data-vista=ajustes]')
                foto('ajustes')
                m.tap('text=Ligero')
                panel.wait_for_function("_detectPreset(_cfgCurrent) === 'light'")
                m.tap('#vista-ajustes button:has-text("Claro")')
                foto('ajustes-claro')
                m.tap('[data-vista=alumnos]')
                foto('alumnos-claro')
                peers.pop().disconnect()
                m.wait_for_function("document.querySelectorAll('.tarjeta').length === 3")
                ctx.set_offline(True)
                m.evaluate('socket.io.engine.close()')
                m.wait_for_selector('#sin-conexion:not([hidden])')
                peers.pop().disconnect()
                ctx.set_offline(False)
                m.wait_for_selector('#sin-conexion', state='hidden', timeout=10000)
                m.wait_for_function("document.querySelectorAll('.tarjeta').length === 2")
                assert m.evaluate('document.documentElement.scrollWidth <= innerWidth')

                # ── Desvincular desde el panel echa al móvil ──
                panel.on('dialog', lambda d: d.accept())
                panel.evaluate('abrirSettings(); elegirPestana("movil")')
                panel.click('.movil-fila button')
                m.wait_for_selector('#vincular:not([hidden])')
                foto('sin-vincular')
                m.fill('#v-codigo', 'MAL')
                m.tap('#v-enviar')
                m.wait_for_selector('#v-error:not([hidden])')
                assert not errors, errors
                telefono.close(); browser.close()
        finally:
            for peer in peers:
                peer.disconnect()
            lector.shutdown()
    print('PASS: QR del panel leído por la cámara del lector, vinculación, miniaturas, bloqueo, chat, mensajes, '
          'comandos, control táctil, teclado, pizarra, portapapeles, reconexión y desvinculación; sin errores JavaScript.')


if __name__ == '__main__':
    main()
