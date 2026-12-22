#!/usr/bin/env python3
"""Acceso desde fuera del aula: permisos y ciclo de vida del túnel.

    python3 test_tunel.py           # sin Internet, con un cloudflared simulado
La conexión de verdad la prueba test_tunel_real.py (GitHub Actions).
"""

import base64
import io
import os
import re
import stat
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import movil
import server
import tunel

HOST = 'aula-de-prueba.trycloudflare.com'
# Así entrega cloudflared una petición de Internet.
CF = {'REMOTE_ADDR': '127.0.0.1', 'HTTP_HOST': HOST, 'HTTP_CF_CONNECTING_IP': '203.0.113.9',
      'HTTP_CF_RAY': 'x', 'HTTP_X_FORWARDED_PROTO': 'https', 'HTTP_X_FORWARDED_FOR': '203.0.113.9'}


class Permisos(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.archivo = os.path.join(tmp.name, 'moviles.json')
        self.moviles = movil.Dispositivos(self.archivo)
        for p in (patch.object(server, '_moviles', self.moviles), patch.object(server._tunel, 'host', HOST)):
            p.start()
            self.addCleanup(p.stop)
        server.students.clear(); server._accesos.clear(); server._fuera.clear()
        self.http = server.app.test_client()
        abrir = self.http.open       # el Host lo pone base_url, no environ_base
        self.http.open = lambda ruta, **k: abrir(
            ruta, base_url='https://' + k['environ_base']['HTTP_HOST'], **k)

    def test_lo_que_llega_por_el_tunel_nunca_es_local(self):
        self.assertFalse(movil.es_local(CF))
        for cambio in ({'HTTP_HOST': 'localhost:5000'}, {'HTTP_HOST': '127.0.0.1'}, {'HTTP_CF_RAY': None},
                       {'HTTP_HOST': 'localhost', 'HTTP_CF_RAY': None, 'HTTP_CF_CONNECTING_IP': None}):
            env = {k: v for k, v in {**CF, **cambio}.items() if v is not None}
            self.assertFalse(movil.es_local(env), cambio)
        self.assertTrue(movil.es_local({'REMOTE_ADDR': '127.0.0.1', 'HTTP_HOST': 'localhost:5000'}))

    def test_sin_vincular_solo_se_ve_la_pagina_de_vincular(self):
        def pedir(ruta, metodo='get', **k):
            return getattr(self.http, metodo)(ruta, environ_base=CF, **k)
        r = pedir('/')
        self.assertEqual((r.status_code, r.location), (302, '/movil'))
        for ruta in ('/api/students', '/api/version', '/api/update', '/manifest.json'):
            self.assertEqual(pedir(ruta).status_code, 403, ruta)
        self.assertEqual(pedir('/movil').status_code, 200)
        self.assertEqual(pedir('/static/movil.js').status_code, 200)
        self.assertEqual(pedir('/api/movil/estado').json, {'vinculado': False, 'local': False, 'nombre': ''})
        self.assertEqual(pedir('/api/session-env', 'post', json={}).status_code, 403)

    def test_tunel_cerrado_o_de_otro_no_responde(self):
        self.assertEqual(self.http.get('/movil', environ_base={**CF, 'HTTP_HOST': 'otro.trycloudflare.com'}).status_code, 403)
        server._tunel.host = None
        self.assertEqual(self.http.get('/movil', environ_base=CF).status_code, 403)

    def vincular(self):
        r = self.http.post('/api/movil/vincular', environ_base=CF, headers={'Origin': f'https://{HOST}'},
                           json={'codigo': self.moviles.nuevo_codigo(), 'nombre': 'Pixel'})
        self.assertTrue(r.json['ok'])
        self.assertIn('Secure', r.headers['Set-Cookie'])
        return re.search(movil.COOKIE + '=([^;]+)', r.headers['Set-Cookie']).group(1)

    def cliente(self, cookie=None):
        cab = {'Host': HOST, 'CF-Ray': 'x', 'CF-Connecting-IP': '203.0.113.9'}
        if cookie:
            cab['Cookie'] = f'{movil.COOKIE}={cookie}'
        return server.socketio.test_client(server.app, headers=cab)

    def test_vinculado_manda_pero_no_reparte_permisos_y_caduca_con_el_tunel(self):
        self.assertFalse(self.cliente().is_connected())
        cookie = self.vincular()
        m = self.cliente(cookie)
        self.assertTrue(m.is_connected())
        m.emit('register_teacher', {'movil': True})
        m.emit('movil_codigo'); m.emit('movil_tunel', {'activo': False})
        self.assertEqual({e['name'] for e in m.get_received()} & {'movil_codigo', 'movil_tunel', 'moviles', 'acceso_denegado'}, set())
        self.assertEqual(server._tunel.host, HOST)
        self.assertEqual(self.http.post('/api/session-env', environ_base=CF, json={},
                                        headers={'Cookie': f'{movil.COOKIE}={cookie}'}).status_code, 403)
        # No vale tras reiniciar VIGIA ni al cerrar el túnel (se llama desde otro hilo).
        self.assertIsNone(movil.Dispositivos(self.archivo).validar(cookie))
        server._al_cambiar_tunel({'estado': 'apagado'})
        self.assertFalse(m.is_connected())
        self.assertEqual(self.moviles.listar(), [])

    def test_el_limite_de_intentos_es_por_direccion_real(self):
        codigo = self.moviles.nuevo_codigo()
        for _ in range(movil._MAX_FALLOS):
            self.http.post('/api/movil/vincular', environ_base=CF, json={'codigo': 'MAL'})
        otro = self.http.post('/api/movil/vincular', environ_base={**CF, 'HTTP_CF_CONNECTING_IP': '203.0.113.10'},
                              json={'codigo': codigo})
        self.assertTrue(otro.json['ok'])
        # En la red del aula la cabecera no vale para esquivarlo.
        self.assertEqual(movil.ip_cliente({**CF, 'REMOTE_ADDR': '192.0.2.7'}), '192.0.2.7')

    def test_miniaturas_reducidas(self):
        from PIL import Image
        buf = io.BytesIO()
        Image.effect_noise((720, 405), 60).convert('RGB').save(buf, 'JPEG', quality=70)
        grande = 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode()
        m = self.cliente(self.vincular())
        m.emit('register_teacher', {'movil': True})
        a = server.socketio.test_client(server.app)
        a.emit('register', {'name': 'ana'})
        m.get_received()
        a.emit('screenshot', {'image': grande}); a.emit('screenshot', {'image': grande + ' '})
        vistas = [e['args'][0]['image'] for e in m.get_received() if e['name'] == 'update_screenshot']
        self.assertEqual(len(vistas), 1)
        self.assertLess(len(vistas[0]), len(grande) / 2.5)
        self.assertEqual(Image.open(io.BytesIO(base64.b64decode(vistas[0].partition(',')[2]))).width, 360)
        self.assertEqual(server._reducir_miniatura('rota'), 'rota')
        m.disconnect(); a.disconnect()
        self.assertEqual(server._fuera, set())


@unittest.skipIf(sys.platform == 'win32', 'el programa simulado es un script')
class Proceso(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir, self.vistos = tmp.name, []
        self.t = tunel.Tunel(self.dir, lambda e: self.vistos.append(e))
        self.addCleanup(self.t.parar)

    def programa(self, cuerpo):
        ruta = os.path.join(self.dir, 'falso')
        with open(ruta, 'w') as f:
            f.write(f'#!{sys.executable}\nimport sys, time\ndef p(t): print(t, file=sys.stderr, flush=True)\n{cuerpo}\n')
        os.chmod(ruta, os.stat(ruta).st_mode | stat.S_IXUSR)
        for p in (patch.object(tunel, 'obtener_programa', return_value=ruta), patch.object(tunel.time, 'sleep')):
            p.start(); self.addCleanup(p.stop)

    def esperar(self, estado):
        fin = time.monotonic() + 8
        while time.monotonic() < fin:
            if self.vistos and self.vistos[-1]['estado'] == estado:
                return self.vistos[-1]
            tunel.threading.Event().wait(.02)
        self.fail(f'{estado}: {self.vistos}')

    def test_abre_y_cierra(self):
        self.programa("p('ERR https://api.trycloudflare.com/tunnel'); p('INF |  https://uno-dos.trycloudflare.com  |')\n"
                      "p('INF Registered tunnel connection connIndex=0'); time.sleep(60)")
        self.t.iniciar(5000)
        self.assertEqual(self.esperar('activo')['url'], 'https://uno-dos.trycloudflare.com')
        self.assertEqual(self.t.host, 'uno-dos.trycloudflare.com')
        proceso = self.t._proceso
        self.t.parar()
        self.assertEqual((self.vistos[-1], self.t.host), ({'estado': 'apagado'}, None))
        self.assertIsNotNone(proceso.poll())
        self.t.iniciar(5000)        # se puede volver a abrir
        self.esperar('activo')

    def test_red_bloqueada_y_corte(self):
        self.programa("p('https://a-b.trycloudflare.com'); time.sleep(60)")
        with patch.object(tunel, 'ESPERA_S', .3):
            self.t.iniciar(5000)
            self.assertIn('7844', self.esperar('error')['error'])
        self.assertIsNone(self.t.host)
        self.programa("p('https://a-b.trycloudflare.com'); p('Registered tunnel connection')")
        self.t.iniciar(5000)
        self.assertIn('cortado', self.esperar('error')['error'])
        self.assertIsNone(self.t.host)


class Descarga(unittest.TestCase):
    def test_no_ejecuta_nada_con_otro_hash(self):
        class Respuesta(io.BytesIO):
            headers = {'Content-Length': '5'}
        with tempfile.TemporaryDirectory() as d, patch.object(tunel.platform, 'machine', return_value='x86_64'), \
             patch.object(tunel.urllib.request, 'urlopen', return_value=Respuesta(b'malo!')):
            with self.assertRaises(tunel.ErrorTunel):
                tunel.obtener_programa(d)
            self.assertEqual(os.listdir(d), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
