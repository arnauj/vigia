"""Terminal del panel en Chrome contra el servicio de administrador de verdad.

    python3 test_consola_browser.py [CARPETA_CAPTURAS]
"""

import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from unittest.mock import patch

os.environ['XDG_CONFIG_HOME'] = tempfile.mkdtemp()

import socketio
from playwright.sync_api import sync_playwright

import platform_utils
import server
import vigia_agente
import vigia_firma
import vigia_terminal
from test_consola import _Sistema

CAPTURAS = sys.argv[1] if len(sys.argv) > 1 else None
TEXTO = ("[...Array(_consola.xterm.buffer.active.length).keys()].map(i => "
         "_consola.xterm.buffer.active.getLine(i).translateToString(true)).join('\\n')")


def main():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    threading.Thread(target=lambda: server.socketio.run(server.app, host='127.0.0.1', port=port,
                     allow_unsafe_werkzeug=True, use_reloader=False), daemon=True).start()
    time.sleep(1)
    tmp = tempfile.mkdtemp()
    server._firmante = vigia_firma.Firmante([os.path.join(tmp, 'k')])

    def alumno(nombre, equipo):
        c = socketio.Client()
        consola = vigia_terminal.Consola(c)
        c.on('consola', consola.recibir)
        c.on('exec_command', lambda d: consola.ejecutar(d['command'], d['cmd_id']))
        c.connect(url, transports=['websocket'])
        c.call('register', {'name': nombre, 'caps': {'id': equipo, 'consola': True}})
        return c
    ana, bea = alumno('ana - pc01', platform_utils.machine_key()), alumno('bea - pc02', 'otro')
    agente = vigia_agente.Agente(_Sistema(), os.path.join(tmp, 'pub'))
    agente.sio.connect(url, transports=['websocket'])
    errores = []
    try:
        with sync_playwright() as p, patch.dict(os.environ, PS1='$ '):
            b = p.chromium.launch(executable_path=os.environ.get('VIGIA_TEST_CHROME') or shutil.which('google-chrome'),
                                  args=['--no-sandbox'])
            pag = b.new_page(viewport={'width': 1280, 'height': 800})
            pag.on('pageerror', lambda e: errores.append(str(e)))
            pag.goto(url)
            pag.wait_for_function('Object.keys(students).length === 2')
            def ver(texto):
                try:
                    pag.wait_for_function(f'{TEXTO}.includes({texto!r})', timeout=8000)
                except Exception:
                    print(texto, pag.evaluate(TEXTO)[-1500:])
                    raise
            pag.evaluate('sid => abrirTerminal(sid)', ana.get_sid())
            pag.wait_for_function('_consola && _consola.t')
            assert not pag.is_visible('#terminal-aviso') and not pag.is_visible('#terminal-cmd')
            pag.keyboard.type('echo "ñandú $((6*7))"; stty size', delay=5)
            pag.keyboard.press('Enter')
            ver('ñandú 42')
            ver(pag.evaluate('`${_consola.xterm.rows} ${_consola.xterm.cols}`'))
            # Programa a pantalla completa: Esc es suyo, no cierra la ventana.
            pag.keyboard.type('printf "uno\\ndos\\n" | less -+F\n', delay=5)
            ver('(END)')
            pag.keyboard.press('Escape')
            pag.keyboard.press('q')         # para less, Esc+q es una orden (nula)
            pag.keyboard.press('q')
            assert pag.is_visible('#terminal-xterm')
            pag.keyboard.type('sleep 50\n', delay=5)
            time.sleep(.3)
            pag.keyboard.press('Control+c')
            pag.keyboard.type('echo vivo-$?\n', delay=5)
            ver('vivo-130')
            pag.keyboard.type('ls --color=always /\n', delay=5)
            time.sleep(.5)
            if CAPTURAS:
                pag.screenshot(path=f'{CAPTURAS}/terminal.png')
            antes = pag.evaluate('_consola.xterm.cols')
            pag.set_viewport_size({'width': 800, 'height': 600})
            pag.wait_for_function(f'_consola.xterm.cols < {antes}')
            pag.keyboard.type('clear; stty size\n', delay=5)
            ver(pag.evaluate('`${_consola.xterm.rows} ${_consola.xterm.cols}`'))
            pag.set_viewport_size({'width': 1280, 'height': 800})
            pag.click('[data-como="usuario"]')
            pag.wait_for_function('_consola && _consola.t')
            pag.keyboard.type('exit\n', delay=5)
            pag.wait_for_selector('#terminal-aviso:has-text("ha terminado")')
            # Sin servicio de administrador: se abre como alumno y lo dice.
            pag.click('[data-como="admin"]')
            pag.evaluate('sid => abrirTerminal(sid)', bea.get_sid())
            pag.wait_for_selector('#terminal-aviso:has-text("Sin permisos")')
            pag.click('#terminal-header button')
            assert pag.evaluate('_consola === null')
            # Toda la clase: salida en directo y botón Parar.
            pag.keyboard.press('t')
            pag.fill('#terminal-cmd', 'echo empieza; sleep 50')
            pag.keyboard.press('Enter')
            pag.wait_for_function('[...document.querySelectorAll(".term-stdout")].filter(e => e.textContent.includes("empieza")).length === 2')
            if CAPTURAS:
                pag.screenshot(path=f'{CAPTURAS}/terminal-clase.png')
            pag.click('#terminal-parar')
            pag.wait_for_function('document.querySelectorAll(".term-badge-err").length === 2')
            assert not pag.is_visible('#terminal-parar')
            pag.keyboard.press('Escape')
            assert not pag.is_visible('#terminal-overlay')
            assert not errores, errores
            b.close()
    finally:
        for c in (ana, bea, agente.sio):
            c.disconnect()
    print('PASS: terminal interactiva (teclas, colores, Esc, Ctrl+C, tamaño), permisos y comandos a toda la clase')


if __name__ == '__main__':
    main()
    os._exit(0)
