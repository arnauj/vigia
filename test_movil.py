#!/usr/bin/env python3
"""Acceso al panel: solo el equipo del profesor y los móviles vinculados.

    python3 test_movil.py
"""

import os
import re
import tempfile
import time
import unittest
from unittest.mock import patch

import movil
import server

DIR = os.path.dirname(os.path.abspath(__file__))
LAN = {'REMOTE_ADDR': '192.0.2.25', 'HTTP_HOST': '192.0.2.2:5000'}


class Emparejamiento(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.archivo = os.path.join(tmp.name, 'vigia', 'moviles.json')
        self.d = movil.Dispositivos(self.archivo)

    def test_codigo_de_un_solo_uso_y_tecleable(self):
        codigo = self.d.nuevo_codigo()
        clave, error = self.d.canjear(f' {codigo[:5].lower()}-{codigo[5:]} ', '  Mi   móvil ')
        self.assertIsNone(error)
        ident = self.d.validar(clave)
        self.assertEqual(self.d.nombre(ident), 'Mi móvil')
        self.assertIsNone(self.d.canjear(codigo, 'Otro')[0])

    def test_codigo_caduca_se_anula_y_se_sustituye(self):
        viejo = self.d.nuevo_codigo()
        nuevo = self.d.nuevo_codigo()
        self.assertIsNone(self.d.canjear(viejo, 'x')[0])
        with patch.object(movil.time, 'monotonic', return_value=time.monotonic() + movil.CODIGO_SEGUNDOS + 1):
            self.assertIsNone(self.d.canjear(nuevo, 'x')[0])
        codigo = self.d.nuevo_codigo()
        self.d.anular_codigo()
        self.assertIsNone(self.d.canjear(codigo, 'x')[0])
        for basura in (None, '', 7, [], {}, 'ñ' * 500):
            self.assertIsNone(self.d.canjear(basura, None)[0])

    def test_limite_de_intentos_por_direccion(self):
        codigo = self.d.nuevo_codigo()
        for _ in range(movil._MAX_FALLOS):
            self.d.canjear('MAL', 'x', '192.0.2.9')
        self.assertIn('intentos', self.d.canjear(codigo, 'x', '192.0.2.9')[1])
        self.assertIsNotNone(self.d.canjear(codigo, 'x', '192.0.2.10')[0])

    def test_persiste_sin_guardar_la_clave_y_se_revoca(self):
        clave, _ = self.d.canjear(self.d.nuevo_codigo(), 'Móvil')
        with open(self.archivo, encoding='utf-8') as f:
            self.assertNotIn(clave.partition('.')[2], f.read())
        if os.name == 'posix':
            self.assertEqual(os.stat(self.archivo).st_mode & 0o077, 0)
        otra = movil.Dispositivos(self.archivo)
        ident = otra.validar(clave)
        self.assertTrue(ident)
        self.assertIsNone(otra.validar(clave + 'x'))
        self.assertTrue(otra.revocar(ident))
        self.assertIsNone(movil.Dispositivos(self.archivo).validar(clave))
        for mala in (None, '', '.', 'x', ident + '.'):
            self.assertIsNone(otra.validar(mala))

    def test_archivo_estropeado_no_impide_arrancar(self):
        os.makedirs(os.path.dirname(self.archivo))
        for texto in ('', '[]', '{"a": 1, "b": {"nombre": "sin hash"}}'):
            with open(self.archivo, 'w', encoding='utf-8') as f:
                f.write(texto)
            self.assertEqual(movil.Dispositivos(self.archivo).listar(), [])


class QuienPide(unittest.TestCase):
    def local(self, **environ):
        with patch.object(movil, 'ips_locales', return_value=['192.0.2.2']):
            return movil.es_local({'REMOTE_ADDR': '127.0.0.1', 'HTTP_HOST': 'localhost:5000', **environ})

    def test_solo_este_equipo_es_local(self):
        self.assertTrue(self.local())
        self.assertTrue(self.local(REMOTE_ADDR='::1', HTTP_HOST='[::1]:5000'))
        self.assertTrue(self.local(REMOTE_ADDR='::ffff:127.0.0.1'))
        self.assertTrue(self.local(REMOTE_ADDR='192.0.2.2', HTTP_HOST='192.0.2.2:5000'))
        self.assertFalse(self.local(REMOTE_ADDR='192.0.2.25'))
        # La cabecera la escribe quien llama: no da permisos.
        self.assertFalse(self.local(REMOTE_ADDR='192.0.2.25', HTTP_X_FORWARDED_FOR='127.0.0.1'))

    def test_otra_web_en_el_equipo_del_profesor_no_manda(self):
        self.assertTrue(self.local(HTTP_ORIGIN='http://localhost:5000'))
        self.assertFalse(self.local(HTTP_ORIGIN='https://malo.example'))
        self.assertFalse(self.local(HTTP_ORIGIN='null'))
        self.assertFalse(self.local(HTTP_HOST='malo.example:5000'))      # DNS rebinding


class Servidor(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.moviles = movil.Dispositivos(os.path.join(tmp.name, 'moviles.json'))
        for p in (patch.object(server, '_moviles', self.moviles),
                  patch.object(movil, 'ips_locales', return_value=['192.0.2.2'])):
            p.start()
            self.addCleanup(p.stop)
        server.students.clear()
        server._accesos.clear()
        server._teacher_capture['running'] = False
        self.peers = []
        self.addCleanup(lambda: [p.disconnect() for p in self.peers if p.is_connected()])

    def cliente(self, ip=None, cookie=None, origen=None):
        """Socket desde otra dirección (el cliente de pruebas no deja elegirla)."""
        headers = {'Host': '192.0.2.2:5000'} if ip else {}
        if cookie:
            headers['Cookie'] = f'{movil.COOKIE}={cookie}'
        if origen:
            headers['Origin'] = origen
        with patch.object(movil, 'es_local', return_value=False) if ip else patch.object(server, 'viewers', server.viewers):
            p = server.socketio.test_client(server.app, headers=headers)
        self.peers.append(p)
        return p

    def eventos(self, p, nombre):
        return [e['args'][0] for e in p.get_received() if e['name'] == nombre]

    def alumno(self):
        a = self.cliente(ip='192.0.2.50')
        a.emit('register', {'name': 'ana - pc01'})
        a.get_received()
        return a, next(iter(server.students))

    def vincular(self, nombre='Móvil'):
        return self.moviles.canjear(self.moviles.nuevo_codigo(), nombre)[0]

    def test_un_alumno_no_puede_mandar(self):
        alumno, sid = self.alumno()
        intruso = self.cliente(ip='192.0.2.51')
        intruso.emit('register_teacher')
        self.assertEqual(len(self.eventos(intruso, 'acceso_denegado')), 1)
        for evento, datos in [('run_command', {'sids': [sid], 'command': 'id'}), ('lock_student', {'sid': sid}),
                              ('quit_all_students', {}), ('send_message', {'body': 'hola'}),
                              ('start_view', {'sid': sid, 'mode': 'control'}), ('request_students', {}),
                              ('get_screens', None), ('start_teacher_capture', {}), ('movil_codigo', {})]:
            intruso.emit(evento, datos) if datos is not None else intruso.emit(evento)
        self.assertEqual(alumno.get_received(), [])
        self.assertEqual(intruso.get_received(), [])
        self.assertFalse(server.students[sid]['locked'])
        self.assertFalse(server._teacher_capture['running'])

    def test_todo_evento_de_control_esta_protegido(self):
        """Un evento nuevo sin @solo_profesor sería un agujero: decidirlo aquí."""
        libres = {'connect', 'disconnect', 'register_teacher', 'register', 'screenshot', 'chat_reply',
                  'command_output', 'command_partial', 'register_agente', 'agente_listo', 'consola_salida', 'consola_fin',
                  'remote_frame', 'screen_info', 'clipboard_data',
                  'webrtc_answer', 'webrtc_ice'}     # del alumno, o con su propia comprobación
        with open(os.path.join(DIR, 'server.py'), encoding='utf-8') as f:
            pares = re.findall(r"@socketio\.on\('(\w+)'\)\n(\S+)", f.read())
        self.assertGreater(len(pares), 40)
        self.assertEqual({e for e, sig in pares if not sig.startswith('@solo_')}, libres)

    def test_http_sin_vincular(self):
        c = server.app.test_client()
        r = c.get('/', environ_base=LAN)
        self.assertEqual((r.status_code, r.location), (302, '/movil'))
        self.assertEqual(c.get('/api/students', environ_base=LAN).status_code, 403)
        self.assertEqual(c.get('/movil', environ_base=LAN).status_code, 200)
        self.assertFalse(c.get('/api/movil/estado', environ_base=LAN).json['vinculado'])

    def test_vincular_usar_y_desvincular(self):
        panel = self.cliente()
        panel.emit('register_teacher')
        panel.get_received()
        panel.emit('movil_codigo')
        datos = self.eventos(panel, 'movil_codigo')[0]
        self.assertEqual(datos['ips'], ['192.0.2.2'])
        c = server.app.test_client()
        r = c.post('/api/movil/vincular', json={'codigo': datos['codigo'], 'nombre': 'Pixel'}, environ_base=LAN)
        self.assertTrue(r.json['ok'])
        self.assertIn('HttpOnly', r.headers['Set-Cookie'])
        cookie = re.search(movil.COOKIE + '=([^;]+)', r.headers['Set-Cookie']).group(1)
        self.assertEqual(self.eventos(panel, 'movil_vinculado'), [{'nombre': 'Pixel'}])

        alumno, sid = self.alumno()
        m = self.cliente(ip='192.0.2.25', cookie=cookie)
        m.emit('register_teacher', {'movil': True})
        self.assertFalse(self.eventos(m, 'acceso_denegado'))
        m.emit('lock_student', {'sid': sid, 'locked': True})
        self.assertTrue(server.students[sid]['locked'])
        lista = self.eventos(panel, 'moviles')[-1]
        self.assertEqual([(d['nombre'], d['conectado']) for d in lista], [('Pixel', True)])
        m.emit('movil_codigo')                       # un móvil no reparte accesos
        self.assertEqual(self.eventos(m, 'movil_codigo'), [])

        panel.emit('movil_desvincular', {'id': lista[0]['id']})
        self.assertFalse(m.is_connected())
        self.assertEqual(self.eventos(panel, 'moviles')[-1], [])
        otra_vez = self.cliente(ip='192.0.2.25', cookie=cookie)
        otra_vez.emit('register_teacher')
        self.assertEqual(len(self.eventos(otra_vez, 'acceso_denegado')), 1)

    def test_vincular_desde_otra_web_no_vale(self):
        codigo = self.moviles.nuevo_codigo()
        r = server.app.test_client().post('/api/movil/vincular', json={'codigo': codigo}, environ_base=LAN,
                                          headers={'Origin': 'https://malo.example'})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.moviles.listar(), [])

    def test_miniaturas_del_movil_espaciadas_y_sin_repetir(self):
        panel = self.cliente()
        panel.emit('register_teacher')
        m = self.cliente(ip='192.0.2.25', cookie=self.vincular())
        m.emit('register_teacher', {'movil': True})
        alumno, sid = self.alumno()
        panel.get_received(); m.get_received()
        for imagen in ('a', 'a', 'b'):
            alumno.emit('screenshot', {'image': imagen})
        self.assertEqual([e.get('image') for e in self.eventos(panel, 'update_screenshot')], ['a', None, 'b'])
        self.assertEqual([e.get('image') for e in self.eventos(m, 'update_screenshot')], ['a'])
        server.students[sid]['movil_ts'] = 0
        alumno.emit('screenshot', {'image': 'b'})
        self.assertEqual([e.get('image') for e in self.eventos(m, 'update_screenshot')], ['b'])
        m.emit('movil_visible', {'visible': False})
        server.students[sid]['movil_ts'] = 0
        alumno.emit('screenshot', {'image': 'c'})
        self.assertEqual(self.eventos(m, 'update_screenshot'), [])

    def test_compartir_sigue_aunque_el_movil_se_apague(self):
        cookie = self.vincular()
        panel = self.cliente()
        panel.emit('register_teacher')
        m = self.cliente(ip='192.0.2.25', cookie=cookie)
        m.emit('register_teacher', {'movil': True})
        panel.get_received()
        with patch.object(server.socketio, 'start_background_task'):
            m.emit('start_teacher_capture', {'type': 'monitor', 'monitor': 0})
        self.assertEqual(self.eventos(panel, 'compartir_estado')[-1], {'activo': True, 'captura': True, 'movil': True})
        m.disconnect()
        self.assertTrue(server._teacher_capture['running'])
        vuelve = self.cliente(ip='192.0.2.25', cookie=cookie)
        vuelve.emit('register_teacher', {'movil': True})
        self.assertTrue(self.eventos(vuelve, 'compartir_estado')[-1]['activo'])
        alumno, _ = self.alumno()
        vuelve.emit('parar_compartir', {})
        self.assertFalse(server._teacher_capture['running'])
        self.assertEqual(self.eventos(alumno, 'teacher_screen'), [{'activa': False}])

    def test_parar_desde_el_movil_lo_que_emite_el_panel(self):
        panel = self.cliente()
        panel.emit('register_teacher')
        m = self.cliente(ip='192.0.2.25', cookie=self.vincular())
        m.emit('register_teacher', {'movil': True})
        panel.emit('teacher_stream_start', {'codec': 'h264', 'w': 1280, 'h': 720})
        self.assertTrue(self.eventos(m, 'compartir_estado')[-1]['activo'])
        panel.get_received()
        m.emit('parar_compartir', {})
        self.assertEqual(self.eventos(panel, 'detener_compartir'), [{}])
        panel.emit('teacher_stream_stop')
        self.assertFalse(self.eventos(m, 'compartir_estado')[-1]['activo'])


class Archivos(unittest.TestCase):
    def leer(self, *ruta):
        with open(os.path.join(DIR, *ruta), encoding='utf-8') as f:
            return f.read()

    def test_paleta_igual_que_el_panel(self):
        def tokens(texto, selector):
            i = texto.index(selector)
            return dict(re.findall(r'(--[\w-]+):\s*([^;]+);', texto[i:texto.index('}', i)]))
        panel, css = self.leer('templates', 'dashboard.html'), self.leer('static', 'movil.css')
        for selector in (':root, :root[data-theme="dark"] {', ':root[data-theme="light"] {'):
            self.assertTrue(tokens(panel, selector))
            self.assertEqual(tokens(panel, selector), tokens(css, selector))

    def test_el_panel_no_depende_de_internet(self):
        for plantilla in ('dashboard.html', 'movil.html'):
            texto = self.leer('templates', plantilla)
            self.assertEqual(re.findall(r'<(?:script|link)[^>]+(?:src|href)="https?://[^"]+"', texto), [], plantilla)
            for ruta in re.findall(r'"/static/([^"?]+)', texto):
                self.assertTrue(os.path.isfile(os.path.join(DIR, 'static', ruta)), ruta)

    def test_iconos_del_movil_existen(self):
        html = self.leer('templates', 'movil.html')
        simbolos = set(re.findall(r'<symbol id="i-([\w-]+)"', html))
        js = self.leer('static', 'movil.js')
        usados = set(re.findall(r'#i-([\w-]+)"', html)) | set(re.findall(r"\b(?:ico|fila|mando)\('([\w-]+)'", js))
        usados |= set(re.findall(r": \['([\w-]+)', '", js))
        self.assertEqual(usados - simbolos, set())


if __name__ == '__main__':
    unittest.main(verbosity=2)
