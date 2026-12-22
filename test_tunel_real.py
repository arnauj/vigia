"""El túnel de verdad, por Internet. Lo ejecuta GitHub Actions (tunel.yml).

Descarga cloudflared, abre el acceso como lo haría el panel y entra por la
dirección pública como un móvil en otra red. Con playwright y Chrome instalados,
además maneja la página móvil. Uso: python3 test_tunel_real.py [CARPETA_CAPTURAS]
"""

import base64
import http.cookiejar
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

_tmp = tempfile.mkdtemp()
os.environ['XDG_CONFIG_HOME'] = os.environ['APPDATA'] = _tmp

import socketio
from PIL import Image, ImageDraw

import movil
import server


def jpeg(n, ancho=1280):
    img = Image.new('RGB', (1280, 720), '#28527a')
    ImageDraw.Draw(img).rectangle((60 + n * 10 % 600, 60, 700 + n * 10 % 600, 500), fill='white')
    buf = io.BytesIO()
    img.resize((ancho, ancho * 9 // 16)).save(buf, 'JPEG')
    return buf.getvalue()


class SinRedir(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def main():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    threading.Thread(target=lambda: server.socketio.run(server.app, host='127.0.0.1', port=port,
                     allow_unsafe_werkzeug=True, use_reloader=False), daemon=True).start()
    time.sleep(1)
    local = f'http://127.0.0.1:{port}'
    estados, codigos, moviles = [], [], []
    panel = socketio.Client()
    panel.on('movil_tunel', lambda e: (estados.append(e), print('túnel:', e, flush=True)))
    panel.on('movil_codigo', codigos.append)
    panel.on('moviles', moviles.append)
    panel.connect(local, transports=['websocket'])
    panel.emit('register_teacher')
    ana, eventos = socketio.Client(), []
    ana.on('lock_screen', lambda *_: eventos.append('lock'))
    ana.on('do_input', lambda d: eventos.append(d['type']))
    seq = [0]

    def fotograma(sesion):
        seq[0] += 1
        ana.emit('remote_frame', {'image': jpeg(seq[0]), 'orig_w': 1280, 'orig_h': 720, 'seq': seq[0], 'session': sesion})
    ana.on('viewer_start', lambda d: (setattr(ana, 'sesion', d['session']), [fotograma(d['session']) for _ in range(2)]))
    ana.on('remote_frame_ack', lambda d: fotograma(d['session']))
    ana.connect(local, transports=['websocket'])
    ana.emit('register', {'name': 'ana - pc01', 'caps': {'webrtc': True}})
    ana.emit('screenshot', {'image': 'data:image/jpeg;base64,' + base64.b64encode(jpeg(0, 720)).decode()})

    def hasta(cond, que, t=120):
        fin = time.time() + t
        while not cond():
            assert time.time() < fin, f'{que}: {estados[-3:]}'
            time.sleep(.1)
    try:
        panel.emit('movil_tunel', {'activo': True})
        hasta(lambda: estados and estados[-1]['estado'] in ('activo', 'error'), 'no abrió')
        assert estados[-1]['estado'] == 'activo', estados[-1]
        url = estados[-1]['url']
        jar = http.cookiejar.CookieJar()
        web = urllib.request.build_opener(SinRedir, urllib.request.HTTPCookieProcessor(jar))

        def pedir(ruta, datos=None, **cab):
            req = urllib.request.Request(url + ruta, data=None if datos is None else json.dumps(datos).encode(),
                                         headers={'Content-Type': 'application/json', 'User-Agent': 'Mozilla/5.0', **cab})
            try:
                with web.open(req, timeout=20) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                return e.code, e.read()
        for _ in range(15):         # el DNS del corredor puede tardar en verlo
            try:
                if pedir('/movil')[0] == 200:
                    break
            except urllib.error.URLError as e:
                print('  reintento:', e)
            time.sleep(2)
        # Desde Internet, un desconocido no obtiene nada.
        assert pedir('/movil')[0] == 200
        assert pedir('/')[0] == 302
        for ruta in ('/api/students', '/api/version'):
            assert pedir(ruta)[0] == 403, ruta
        assert pedir('/api/session-env', {})[0] == 403
        assert json.loads(pedir('/api/movil/estado')[1]) == {'vinculado': False, 'local': False, 'nombre': ''}
        assert pedir('/api/students', **{'X-Forwarded-For': '127.0.0.1', 'CF-Connecting-IP': '127.0.0.1'})[0] == 403
        intruso = socketio.Client(reconnection=False)
        try:
            intruso.connect(url, transports=['websocket'], wait_timeout=10)
        except socketio.exceptions.ConnectionError:
            pass
        assert not intruso.connected, 'un desconocido conectó'

        # El móvil con el código sí entra, manda y se queda fuera al cerrar.
        panel.emit('movil_codigo')
        hasta(lambda: codigos, 'código', 10)
        estado, cuerpo = pedir('/api/movil/vincular', {'codigo': codigos[-1]['codigo'], 'nombre': 'CI'}, Origin=url)
        assert estado == 200, cuerpo
        cookie = next(c for c in jar if c.name == movil.COOKIE)
        assert cookie.secure
        m, vistos = socketio.Client(reconnection=False), []
        m.on('students_list', vistos.append)
        m.connect(url, transports=['websocket'], headers={'Cookie': f'{cookie.name}={cookie.value}'}, wait_timeout=15)
        m.emit('register_teacher', {'movil': True})
        sid = next(iter(server.students))
        m.emit('lock_student', {'sid': sid, 'locked': True})
        hasta(lambda: 'lock' in eventos, 'bloqueo por el túnel', 10)
        hasta(lambda: moviles and moviles[-1] and moviles[-1][0]['fuera'] and moviles[-1][0]['conectado'], 'lista', 10)
        print('PASS: acceso por Internet, permisos y órdenes')

        exe = shutil.which('google-chrome') or os.environ.get('VIGIA_TEST_CHROME')
        if exe and sys.platform == 'linux':
            navegador(exe, url, panel, codigos, eventos, hasta)

        panel.emit('movil_tunel', {'activo': False})
        hasta(lambda: estados[-1]['estado'] == 'apagado', 'cierre', 15)
        hasta(lambda: not m.connected and moviles[-1] == [], 'el móvil sigue dentro', 15)
        assert server._tunel._proceso is None
        try:
            assert pedir('/movil')[0] != 200, 'sigue abierto'
        except urllib.error.URLError:
            pass
        print('PASS: al cerrarlo no queda nada abierto', flush=True)
    finally:
        server._tunel.parar(avisar=False)
        for c in (panel, ana):
            c.disconnect()


def navegador(exe, url, panel, codigos, eventos, hasta):
    from playwright.sync_api import sync_playwright
    fotos = sys.argv[1] if len(sys.argv) > 1 else None
    codigos.clear(); panel.emit('movil_codigo'); hasta(lambda: codigos, 'código', 10)
    errores = []
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=exe, args=['--no-sandbox'])
        pag = b.new_context(**p.devices['Pixel 7']).new_page()
        pag.on('pageerror', lambda e: errores.append(str(e)))
        pag.goto(f"{url}/movil#c={codigos[-1]['codigo']}")
        pag.wait_for_selector('.tarjeta img:not([hidden])', timeout=20000)
        pag.tap('.tarjeta')
        pag.tap('.hoja .boton:has-text("Controlar")')
        pag.wait_for_function('vivo && !vivo.img.hidden && vivo.w === 1280', timeout=20000)
        time.sleep(5)
        print('En directo por el túnel:', pag.inner_text('#vivo-estado'))
        if fotos:
            os.makedirs(fotos, exist_ok=True)
            pag.screenshot(path=f'{fotos}/control.png')
        eventos.clear()
        pag.tap('#escena', position={'x': 200, 'y': 350})
        hasta(lambda: {'mousedown', 'mouseup'} <= set(eventos), 'clic por el túnel', 10)
        assert not errores, errores
        b.close()
    print('PASS: página móvil por Internet')


if __name__ == '__main__':
    main()
    os._exit(0)
