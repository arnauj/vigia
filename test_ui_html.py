#!/usr/bin/env python3
"""Ventanas HTML del alumno (vigia_ui.py + ui/).

1. Los tokens de color de ui/vigia.css son los del panel (dashboard.html):
   si alguien cambia la paleta del panel, este test lo avisa.
2. Con WebKit2GTK instalado (si no, se omite): mensaje, chat y bloqueo se
   pintan fuera de pantalla (VIGIA_UI_PRUEBA=1), el HTML del profesor se sanea
   y los clics del alumno llegan a Python.

    python3 test_ui_html.py
"""

import json
import os
import queue
import re
import subprocess
import sys
import threading
import unittest

DIR = os.path.dirname(os.path.abspath(__file__))


def _tokens(texto, selector):
    i = texto.index(selector)
    bloque = texto[i:texto.index('}', i)]
    return dict(re.findall(r'(--[\w-]+):\s*([^;]+);', bloque))


class TokensIguales(unittest.TestCase):
    def test_paleta_igual_que_el_panel(self):
        panel = open(os.path.join(DIR, 'templates', 'dashboard.html'), encoding='utf-8').read()
        css = open(os.path.join(DIR, 'ui', 'vigia.css'), encoding='utf-8').read()
        for sel_panel, sel_css in ((':root, :root[data-theme="dark"] {', ':root, :root[data-theme="dark"] {'),
                                   (':root[data-theme="light"] {', ':root[data-theme="light"] {')):
            a, b = _tokens(panel, sel_panel), _tokens(css, sel_css)
            self.assertTrue(a)
            self.assertEqual(a, b, f'ui/vigia.css se ha separado del panel en {sel_panel}')

    def test_mismos_emojis_que_el_panel(self):
        panel = open(os.path.join(DIR, 'templates', 'dashboard.html'), encoding='utf-8').read()
        comun = open(os.path.join(DIR, 'ui', 'comun.js'), encoding='utf-8').read()
        lista = lambda t: re.findall(r"\['([^']+)', '([^']+)'\]", t[t.index('const EMOJIS'):])[:4]
        self.assertEqual(len(lista(panel)), 4)
        self.assertEqual(lista(panel), lista(comun))

    def test_sin_colores_literales_en_las_reglas(self):
        css = open(os.path.join(DIR, 'ui', 'vigia.css'), encoding='utf-8').read()
        reglas = css[css.index('* { box-sizing'):]
        self.assertFalse(re.findall(r'#[0-9a-fA-F]{3,8}\b|rgba?\(', reglas))


def _webkit():
    try:
        r = subprocess.run([sys.executable, '-c',
                            "import gi; gi.require_version('Gtk','3.0');"
                            "gi.require_version('WebKit2','4.1');"
                            "from gi.repository import Gtk, WebKit2"],
                           capture_output=True, timeout=20)
        return r.returncode == 0 and bool(os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'))
    except Exception:
        return False


@unittest.skipUnless(_webkit(), 'requiere WebKit2GTK y una pantalla')
class PaginasWebKit(unittest.TestCase):
    def setUp(self):
        env = dict(os.environ, VIGIA_UI_PRUEBA='1')
        self.p = subprocess.Popen([sys.executable, os.path.join(DIR, 'vigia_ui.py')],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, env=env)
        self.q = queue.Queue()
        threading.Thread(target=lambda: [self.q.put(json.loads(l)) for l in self.p.stdout],
                         daemon=True).start()
        self.assertEqual(self.ev()['ev'], 'listo')

    def tearDown(self):
        self.p.stdin.close()
        self.p.wait(10)

    def ev(self, tipo=None, t=15):
        while True:
            d = self.q.get(timeout=t)
            if tipo is None or d.get('ev') == tipo:
                return d

    def send(self, o):
        self.p.stdin.write(json.dumps(o) + '\n')
        self.p.stdin.flush()

    def evaluar(self, js, clave=None, intentos=30):
        """Evalúa JS; reintenta hasta que la página haya cargado y devuelva algo."""
        for _ in range(intentos):
            self.send({'cmd': 'evaluar', 'clave': clave, 'js': js})
            v = self.ev('resultado').get('valor')
            if v not in (None, '', 0, '[]'):
                return v
            threading.Event().wait(0.2)
        return v

    def test_mensaje_html_saneado_y_adjunto(self):
        self.send({'cmd': 'mensaje', 'id': 1, 'title': 'Examen', 'ts': '10:30',
                   'body': '<p><b>Hola</b></p><img src=x onerror="vigia.enviar({ev:\'xss\'})">'
                           '<script>vigia.enviar({ev:"xss"})</script><pre><code>ls</code></pre>',
                   'files': [{'name': 'a.pdf', 'size': 10, 'ruta': '/tmp/a.pdf'}]})
        v = json.loads(self.evaluar(
            'document.getElementById("asunto").textContent && JSON.stringify(['
            'document.getElementById("asunto").textContent,'
            'document.getElementById("cuerpo").innerHTML,'
            'getComputedStyle(document.querySelector(".btn.primario")).backgroundColor])'))
        self.assertEqual(v[0], 'Examen')
        self.assertIn('<b>Hola</b>', v[1])
        self.assertIn('<pre><code>ls</code></pre>', v[1])
        self.assertNotIn('script', v[1])
        self.assertNotIn('onerror', v[1])
        self.assertEqual(v[2], 'rgb(195, 245, 60)')        # lima del panel
        self.send({'cmd': 'evaluar', 'js': 'document.querySelector("button.adjunto").click(); 1'})
        self.assertEqual(self.ev('abrir')['ruta'], '/tmp/a.pdf')

    def test_chat_sin_boton_de_consola_y_envio(self):
        self.send({'cmd': 'chat', 'tipo': 'historial', 'mostrar': True, 'messages': [
            {'id': 1, 'from': 'prof', 'ts': '1', 'html': 'hola', 'files': []},
            {'id': 2, 'from': 'alumno', 'ts': '2', 'html': 'adios', 'files': []}]})
        clases = json.loads(self.evaluar(
            'JSON.stringify([...document.querySelectorAll(".msg")].map(m => m.className))', 'chat'))
        self.assertEqual(clases, ['msg prof', 'msg yo'])
        botones = self.evaluar('[...document.querySelectorAll("button")].map(b => b.textContent + b.title).join("|")', 'chat')
        self.assertNotIn('onsola', botones)
        self.assertNotIn('ódigo', botones)
        self.send({'cmd': 'evaluar', 'clave': 'chat',
                   'js': 'const t = document.getElementById("texto"); t.value = "duda";'
                         't.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", bubbles: true})); 1'})
        d = self.ev('chat_enviar')
        self.assertEqual(d['text'], 'duda')
        self.assertEqual(d['files'], [])

    def test_chat_emojis(self):
        self.send({'cmd': 'chat', 'tipo': 'historial', 'mostrar': True, 'messages': [
            {'id': 1, 'from': 'prof', 'ts': '1', 'html': '👍', 'files': []}]})
        self.assertTrue(self.evaluar('!!document.querySelector(".burbuja.solo-emoji")', 'chat'))
        self.send({'cmd': 'evaluar', 'clave': 'chat', 'js':
                   'const t = document.getElementById("texto"); t.value = "ok "; t.setSelectionRange(3, 3);'
                   'document.getElementById("emoji").click();'
                   'const pop = document.getElementById("emojis");'
                   'pop.querySelector(".emoji-grid button[title=\'😀\']").click();'
                   'JSON.stringify([pop.hidden, t.value, pop.querySelectorAll(".emoji-tabs button").length])'})
        self.assertEqual(json.loads(self.ev('resultado')['valor']), [False, 'ok 😀', 4])
        self.send({'cmd': 'evaluar', 'clave': 'chat',
                   'js': 'document.getElementById("enviar").click(); document.getElementById("emojis").hidden'})
        self.assertEqual(self.ev('chat_enviar')['text'], 'ok 😀')
        self.assertTrue(self.ev('resultado')['valor'])

    def test_bloqueo(self):
        self.send({'cmd': 'bloquear'})
        self.assertEqual(self.evaluar('document.querySelector("h1").textContent', 'bloqueo'),
                         'Pantalla bloqueada')
        self.send({'cmd': 'desbloquear'})
        self.send({'cmd': 'ping'})
        self.ev('pong')


if __name__ == '__main__':
    unittest.main(verbosity=2)
