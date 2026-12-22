#!/usr/bin/env python3
"""Consola remota, servicio de administrador y bloqueo, sin tocar el equipo.

    python3 test_consola.py
La instalación real (systemd, uinput, tarea de Windows) la prueba
test_equipo_real.py en GitHub Actions.
"""

import os
import socket
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

import platform_utils
import server
import vigia_agente
import vigia_firma
import vigia_input

try:
    import socketio
except ImportError:
    socketio = None


class Firma(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.servidor = vigia_firma.Firmante([os.path.join(tmp.name, 'a', 'servidor.key')])
        self.alumno = vigia_firma.Verificador(os.path.join(tmp.name, 'b', 'servidor.pub'))
        self.alumno.nonce = 'n1'

    def test_solo_obedece_al_primer_servidor(self):
        self.assertTrue(self.alumno.aceptar_clave(self.servidor.publica()))
        orden = {'op': 'ejecutar', 'n': 'n1', 'i': 1}
        self.assertEqual(self.alumno.abrir(self.servidor.firmar(orden)), orden)
        intruso = vigia_firma.Firmante([os.path.join(self.dir, 'c', 'k')])
        self.assertIsNone(self.alumno.abrir(intruso.firmar(orden)))
        otro = vigia_firma.Verificador(self.alumno.archivo)
        otro.nonce = 'n1'
        self.assertFalse(otro.aceptar_clave(intruso.publica()))
        self.assertIsNone(otro.abrir(intruso.firmar(orden)))
        self.assertTrue(otro.aceptar_clave(self.servidor.publica()))

    def test_ni_alterada_ni_de_otra_conexion(self):
        self.alumno.aceptar_clave(self.servidor.publica())
        bueno = self.servidor.firmar({'op': 'x', 'n': 'n1', 'i': 1})
        self.assertIsNone(self.alumno.abrir({**bueno, 'm': bueno['m'].replace('"x"', '"y"')}))
        self.assertIsNone(self.alumno.abrir(self.servidor.firmar({'op': 'x', 'n': 'n0', 'i': 1})))
        for malo in (None, {}, {'m': 1, 'f': 2}, {'m': 'x', 'f': 'zz'}):
            self.assertIsNone(self.alumno.abrir(malo))
        for mala in (None, '', 'zz', '00'):
            self.assertFalse(vigia_firma.Verificador(self.alumno.archivo + '2').aceptar_clave(mala))

    def test_la_clave_se_conserva_y_no_la_lee_cualquiera(self):
        publica = self.servidor.publica()
        self.assertEqual(vigia_firma.Firmante(self.servidor._rutas).publica(), publica)
        if os.name != 'nt':
            self.assertEqual(os.stat(self.servidor._rutas[0]).st_mode & 0o77, 0)


class _Dev:
    """Dispositivo de entrada simulado con EVIOCGRAB exclusivo."""
    todos = {}

    def __init__(self, ruta):
        self.ruta, datos = ruta, _Dev.todos[ruta]
        self.name, self.caps, self.datos = datos['name'], datos['caps'], datos
        self.mio = False

    def capabilities(self):
        return self.caps

    def grab(self):
        if self.datos.get('dueno'):
            raise OSError('ocupado')
        self.datos['dueno'], self.mio = self, True

    def close(self):
        if self.mio:
            self.datos['dueno'] = None


class Bloqueo(unittest.TestCase):
    """vigia_input._Grabber: lo que un alumno podría intentar para desbloquear."""

    def setUp(self):
        codes = types.SimpleNamespace(EV_KEY=1, EV_REL=2, REL_X=0, REL_Y=1)
        falso = types.SimpleNamespace(InputDevice=_Dev, list_devices=lambda: list(_Dev.todos), ecodes=codes)
        _Dev.todos = {'/t': {'name': 'teclado', 'caps': {1: [30]}}, '/r': {'name': 'raton', 'caps': {2: [0, 1]}},
                      '/p': {'name': 'Power Button', 'caps': {1: [116]}}, '/j': {'name': 'jack', 'caps': {5: [2]}},
                      '/v': {'name': vigia_input._DEV_NAME, 'caps': {1: [30]}}}
        self.inodos = {}
        for p in (patch.dict(sys.modules, {'evdev': falso}),
                  patch.object(vigia_input.os, 'stat', lambda r: types.SimpleNamespace(st_ino=self.inodos.get(r, 1))),
                  patch.object(vigia_input._Grabber, 'PERIODO', 0.02),
                  patch.object(vigia_input._Grabber, '_avisar', staticmethod(lambda _t: None))):
            p.start()
            self.addCleanup(p.stop)
        self.g = vigia_input._Grabber()
        self.addCleanup(lambda: [self.g.pedir(d, False) for d in list(self.g._duenos)])

    def agarrados(self):
        return {r for r, d in _Dev.todos.items() if d.get('dueno')}

    def test_otra_conexion_no_desbloquea(self):
        self.g.pedir('agente', True)
        self.g.pedir('cliente', True)
        self.assertEqual(self.agarrados(), {'/t', '/r', '/p'})      # el del profesor, libre
        self.g.pedir('programa del alumno', False)
        self.g.pedir('cliente', False)                              # mata client.py
        self.assertEqual(self.agarrados(), {'/t', '/r', '/p'})
        self.g.pedir('agente', False)
        self.assertEqual(self.agarrados(), set())

    def esperar(self, cond):
        fin = time.time() + 3
        while not cond():
            self.assertLess(time.time(), fin)
            time.sleep(.01)

    def test_enchufar_o_reconectar_un_teclado(self):
        ocupante = _Dev('/r')
        ocupante.grab()                     # el alumno lo tenía cogido
        self.g.pedir('agente', True)
        _Dev.todos['/n'] = {'name': 'usb', 'caps': {1: [30]}}
        self.esperar(lambda: '/n' in self.agarrados())
        _Dev.todos['/n'] = {'name': 'usb', 'caps': {1: [30]}}       # misma ruta, otro aparato
        self.inodos['/n'] = 2
        self.esperar(lambda: '/n' in self.agarrados())
        del _Dev.todos['/n']
        ocupante.close()
        self.esperar(lambda: isinstance(_Dev.todos['/r'].get('dueno'), _Dev))
        self.g.pedir('agente', False)
        self.assertEqual(self.agarrados(), set())


class _Sistema:
    def __init__(self):
        self.estados, self.apagado = [], False

    def preparar(self): pass

    def usuarios(self): return ['ana']

    def bloquear(self, on, _usuarios): self.estados.append(on)

    def mantener_cliente(self, _usuarios): pass

    def apagar(self): self.apagado = True


@unittest.skipIf(socketio is None, 'requiere python-socketio[client]')
class DePuntaAPunta(unittest.TestCase):
    """Servidor, servicio, cliente y panel de verdad, por la red."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            cls.puerto = s.getsockname()[1]
        threading.Thread(target=lambda: server.socketio.run(server.app, host='127.0.0.1', port=cls.puerto,
                         allow_unsafe_werkzeug=True, use_reloader=False), daemon=True).start()
        time.sleep(.8)
        cls.url = f'http://127.0.0.1:{cls.puerto}'

    def setUp(self):
        server._bloqueados.clear()
        self.conexiones = []
        self.addCleanup(self.desconectar)
        for p in (patch.object(server, '_firmante', vigia_firma.Firmante([os.path.join(self.tmp.name, 'k')])),
                  patch.object(vigia_agente, 'PERIODO', .1)):
            p.start()
            self.addCleanup(p.stop)
        self.pin = os.path.join(self.tmp.name, f'{self.id()}.pub')
        self.panel, self.ev = self.conectar(), []
        for e in ('consola_salida', 'consola_fin', 'command_result', 'command_progress', 'student_connected'):
            self.panel.on(e, lambda d, e=e: self.ev.append((e, d)))
        self.panel.call('register_teacher')

    def desconectar(self):
        # A la vez: cada cierre espera unos segundos a que acabe su hilo.
        hilos = [threading.Thread(target=c.disconnect) for c in self.conexiones]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join()

    def conectar(self):
        c = socketio.Client(reconnection=False)
        c.connect(self.url, transports=['websocket'])
        self.conexiones.append(c)
        return c

    def alumno(self, **caps):
        a, bloqueos = self.conectar(), []
        a.on('lock_screen', lambda d: bloqueos.append(d['agente']))
        a.on('unlock_screen', lambda _d: bloqueos.append(None))
        a.call('register', {'name': f'ana - {socket.gethostname()}',
                            'caps': {'id': platform_utils.machine_key(), 'consola': True, **caps}})
        a.bloqueos = bloqueos
        return a, a.get_sid()

    def agente(self):
        a = vigia_agente.Agente(_Sistema(), self.pin)
        threading.Thread(target=a.mantener, daemon=True).start()
        a.sio.connect(self.url, transports=['websocket'])
        self.conexiones.append(a.sio)
        self.esperar(lambda: any(d['listo'] for d in server._agentes.values()), 5)
        return a

    def esperar(self, cond, t=8):
        fin = time.time() + t
        while not cond():
            self.assertLess(time.time(), fin, self.ev[-3:])
            time.sleep(.02)

    def salida(self, t):
        return b''.join(d['d'] for e, d in self.ev if e == 'consola_salida' and d['t'] == t).decode('utf-8', 'replace')

    @unittest.skipIf(os.name == 'nt', 'en Windows la prueba test_equipo_real.py')
    def test_terminal_interactiva(self):
        _a, sid = self.alumno()
        self.agente()
        r = self.panel.call('consola_abrir', {'sid': sid, 'como': 'admin', 'cols': 100, 'filas': 30})
        self.assertEqual((r['admin'], r['aviso']), (True, ''))
        t = r['t']

        def escribir(d):
            self.assertTrue(self.panel.call('consola_orden', {'t': t, 'op': 'escribir', 'd': d}))
        escribir('stty size; tty; echo ñ-$((6*7))\r')
        self.esperar(lambda: 'ñ-42' in self.salida(t))
        self.assertIn('30 100', self.salida(t))
        self.assertIn('/dev/pts/', self.salida(t))
        self.panel.call('consola_orden', {'t': t, 'op': 'tam', 'cols': 132, 'filas': 40})
        escribir('stty size\r')
        self.esperar(lambda: '40 132' in self.salida(t))
        # Teclas de una en una, en orden, y Ctrl+C de verdad.
        for c in 'sleep 60 # abcdefghij\r':
            escribir(c)
        self.esperar(lambda: 'sleep 60 # abcdefghij' in self.salida(t))
        time.sleep(.3)
        escribir('\x03')
        escribir('echo sigo-$?\r')
        self.esperar(lambda: 'sigo-130' in self.salida(t))
        escribir('yes | head -200000 | tail -1; echo fin-ya\r')
        self.esperar(lambda: self.salida(t).count('fin-ya') > 1, 15)
        # Nadie más puede escribir en ella.
        otro = self.conectar()
        otro.call('register_teacher')
        self.assertFalse(otro.call('consola_orden', {'t': t, 'op': 'escribir', 'd': 'x'}))
        escribir('exit 3\r')
        self.esperar(lambda: ('consola_fin', {'t': t, 'codigo': 3, 'error': None}) in self.ev)

    @unittest.skipIf(os.name == 'nt', 'procesos de Linux')
    def test_cerrar_el_panel_cierra_la_terminal(self):
        _a, sid = self.alumno()
        ag = self.agente()
        self.panel.call('consola_abrir', {'sid': sid, 'como': 'admin', 'cols': 80, 'filas': 24})
        self.esperar(lambda: ag.consola._terminales)
        proceso = next(iter(ag.consola._terminales.values()))[0]._p
        self.panel.disconnect()
        self.esperar(lambda: proceso.poll() is not None and not ag.consola._terminales)

    def test_sin_servicio_o_de_otro_servidor(self):
        _a, sid = self.alumno()
        r = self.panel.call('consola_abrir', {'sid': sid, 'como': 'admin'})
        self.assertFalse(r['admin'])
        self.assertIn('Sin permisos', r['aviso'])
        with open(self.pin, 'w') as f:
            f.write(vigia_firma.Firmante([os.path.join(self.tmp.name, 'otra')]).publica())
        ag = vigia_agente.Agente(_Sistema(), self.pin)
        ag.sio.connect(self.url, transports=['websocket'])
        self.conexiones.append(ag.sio)
        self.esperar(lambda: server._agentes)
        time.sleep(.3)
        self.assertIn('otro servidor', self.panel.call('consola_abrir', {'sid': sid, 'como': 'admin'})['aviso'])
        _b, viejo = self.alumno(consola=False, id='')
        self.assertIn('antiguo', self.panel.call('consola_abrir', {'sid': viejo, 'como': 'usuario'})['error'])

    def test_codigo_y_carpeta(self):
        fallo = 'cd /d {} && dir nada-de-nada' if os.name == 'nt' else 'cd {} && ls nada-de-nada'
        carpeta = os.path.realpath(self.tmp.name)
        _out, err, codigo, cwd = platform_utils.run_shell(fallo.format(carpeta), os.getcwd())
        self.assertNotEqual(codigo, 0)
        self.assertTrue(err)
        self.assertEqual(os.path.realpath(cwd), carpeta)
        self.assertEqual(platform_utils.run_shell('echo hola', cwd)[:3], ('hola', '', 0))

    def test_comando_largo_y_parar(self):
        _a, sid = self.alumno()
        self.agente()
        largo = 'ping -n 60 127.0.0.1' if os.name == 'nt' else 'echo uno; sleep 60'
        self.panel.emit('run_command', {'sids': [sid], 'command': largo, 'cmd_id': 'c1', 'como': 'admin'})
        self.esperar(lambda: any(e == 'command_progress' and d['stdout'].strip() for e, d in self.ev))
        self.panel.emit('cancel_command', {'cmd_id': 'c1'})
        self.esperar(lambda: any(e == 'command_result' for e, _d in self.ev))
        r = next(d for e, d in self.ev if e == 'command_result')
        self.assertNotEqual(r['returncode'], 0)
        self.assertTrue(r['admin'])
        self.assertEqual(server._ordenes, {})

    def test_el_bloqueo_sobrevive_a_todo(self):
        a, sid = self.alumno()
        ag = self.agente()
        self.panel.emit('lock_student', {'sid': sid, 'locked': True})
        self.esperar(lambda: ag.sistema.estados[-1:] == [True] and a.bloqueos[-1:] == [True])
        a.disconnect()                      # mata su cliente, reinicia…
        time.sleep(.3)
        self.assertTrue(ag.bloqueado)
        b, sid2 = self.alumno()             # …y vuelve
        self.esperar(lambda: b.bloqueos == [True])
        self.assertTrue([d for e, d in self.ev if e == 'student_connected'][-1]['locked'])
        ag.sio.disconnect()                 # sin el servicio, lo cubre el cliente
        self.esperar(lambda: b.bloqueos[-1] is False)
        self.assertTrue(ag.bloqueado, 'un corte de red no desbloquea')
        ag.sio.connect(self.url, transports=['websocket'])
        self.esperar(lambda: b.bloqueos[-1] is True)
        # Un impostor sin la clave no lo quita.
        ag._recibir(vigia_firma.Firmante([os.path.join(self.tmp.name, 'malo')]).firmar(
            {'op': 'bloqueo', 'on': False, 'n': ag._verificador.nonce, 'i': 99}))
        self.panel.emit('lock_student', {'sid': sid2, 'locked': False})
        self.esperar(lambda: ag.sistema.estados[-1] is False and b.bloqueos[-1] is None)
        self.panel.emit('quit_student', {'sid': sid2})
        self.esperar(lambda: ag.sistema.apagado)


if __name__ == '__main__':
    unittest.main(verbosity=2)
