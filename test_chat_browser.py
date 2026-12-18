"""Chat del panel en Chrome: abrir, texto enriquecido, consola, adjuntos,
respuesta del alumno escapada y aviso de no leídos.

Ejecutar: python3 test_chat_browser.py
Requiere dependencias del servidor, playwright y Chrome/Chromium
(VIGIA_TEST_CHROME para indicar el ejecutable). El alumno es un cliente
Socket.IO sintético: no se toca ningún equipo del aula.
"""

import base64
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
        recibidos = queue.Queue()
        alumno.on('chat_open', lambda d: recibidos.put(('open', d)))
        alumno.on('chat_message', lambda d: recibidos.put(('msg', d)))
        alumno.on('chat_close', lambda *_: recibidos.put(('close', None)))
        alumno2 = socketio.Client()
        recibidos2 = queue.Queue()
        alumno2.on('chat_open', lambda d: recibidos2.put(('open', d)))
        alumno2.on('chat_message', lambda d: recibidos2.put(('msg', d)))
        try:
            alumno.connect(url)
            alumno.emit('register', {'name': 'ana - pc01'})
            alumno2.connect(url)
            alumno2.emit('register', {'name': 'luis - pc02'})

            def siguiente(tipo):
                while True:
                    t, d = recibidos.get(timeout=5)
                    if t == tipo:
                        return d

            with sync_playwright() as p:
                browser = p.chromium.launch(
                    executable_path=os.environ.get('VIGIA_TEST_CHROME') or
                    shutil.which('google-chrome') or shutil.which('chromium'),
                    headless=True, args=['--no-sandbox'])
                # Dejar espacio al arrastre para que Ana no tape la tarjeta de Luis.
                page = browser.new_page(viewport={'width': 1440, 'height': 1200})
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(url, wait_until='networkidle')
                page.wait_for_function('Object.keys(students).length === 2 && socket.connected')

                W = '.chat-win[data-key="ana - pc01"]'
                W2 = '.chat-win[data-key="luis - pc02"]'
                tarjeta = lambda n: page.locator('#grid .student-card', has_text=n).first

                # Abrir desde el menú «más» de la tarjeta.
                tarjeta('ana - pc01').locator('.more-btn').click()
                page.click('#card-menu [data-accion="chat"]')
                assert page.is_visible(W)
                assert page.inner_text(f'{W} .chat-name') == 'ana - pc01'
                assert siguiente('open') == {'messages': []}

                # Texto enriquecido: negrita con Ctrl+B, Enter envía.
                page.click(f'{W} .chat-input')
                page.keyboard.press('Control+b')
                page.keyboard.type('Hola')
                page.keyboard.press('Control+b')
                page.keyboard.type(' mundo')
                page.keyboard.press('Enter')
                msg = siguiente('msg')['msg']
                assert msg['from'] == 'prof' and '<b>Hola</b>' in msg['html'], msg
                page.wait_for_function(f'document.querySelectorAll(\'{W} .chat-msg\').length === 1')
                assert page.evaluate(f'document.querySelector(\'{W} .chat-input\').innerHTML') == ''

                # Sin botones de código ni de consola en la barra del chat.
                assert page.locator(f'{W} .chat-toolbar button:has-text("Consola")').count() == 0
                # Mayús+Enter es salto de línea (no envía).
                page.keyboard.type('línea 1')
                page.keyboard.press('Shift+Enter')
                page.keyboard.type('línea 2')
                page.keyboard.press('Enter')
                msg = siguiente('msg')['msg']
                assert 'línea 1' in msg['html'] and 'línea 2' in msg['html'], msg['html']

                # Emojis: el selector inserta en el cursor; un mensaje solo de
                # emojis se pinta grande.
                page.click(f'{W} [data-a="emoji"]')
                assert page.is_visible(f'{W} .emoji-pop')
                page.locator(f'{W} .emoji-tabs button').nth(1).click()
                page.click(f'{W} .emoji-grid button[title="👍"]')
                assert page.evaluate(f'document.querySelector(\'{W} .chat-input\').innerText') == '👍'
                page.keyboard.press('Enter')
                assert siguiente('msg')['msg']['html'] == '👍'
                page.wait_for_selector(f'{W} .chat-bubble.solo-emoji')
                assert not page.is_visible(f'{W} .emoji-pop')

                # Adjunto con el selector de archivos.
                ruta = os.path.join(tmp, 'apuntes.txt')
                with open(ruta, 'w') as f:
                    f.write('contenido')
                page.set_input_files(f'{W} .chat-file-input', ruta)
                page.wait_for_function('_chatWins["ana - pc01"].files.length === 1')
                assert 'apuntes.txt' in page.inner_text(f'{W} .chat-attach')
                page.click(f'{W} .chat-send')
                msg = siguiente('msg')['msg']
                assert msg['files'][0]['name'] == 'apuntes.txt'
                assert base64.b64decode(msg['files'][0]['data']) == b'contenido'
                page.wait_for_function(f'document.querySelector(`{W} a.chat-file[download="apuntes.txt"]`)')

                # Respuesta del alumno: HTML escapado (no se ejecuta nada).
                alumno.emit('chat_reply', {'text': '<img src=x onerror="window.hackeado=1">vale'})
                page.wait_for_function(f'document.querySelectorAll(\'{W} .chat-msg.alumno\').length === 1')
                assert page.evaluate('window.hackeado') is None
                assert '<img src=x' in page.inner_text(f'{W} .chat-msg.alumno .chat-bubble')

                # Arrastrar por la cabecera y redimensionar por la esquina.
                caja = page.locator(W).bounding_box()
                cab = page.locator(f'{W} .chat-head').bounding_box()
                page.mouse.move(cab['x'] + 40, cab['y'] + 15)
                page.mouse.down()
                page.mouse.move(cab['x'] - 260, cab['y'] - 200, steps=5)
                page.mouse.up()
                caja2 = page.locator(W).bounding_box()
                assert abs((caja['x'] - caja2['x']) - 300) < 2 and abs((caja['y'] - caja2['y']) - 215) < 2, (caja, caja2)
                esq = page.locator(f'{W} .chat-rz.se').bounding_box()
                page.mouse.move(esq['x'] + 6, esq['y'] + 6)
                page.mouse.down()
                page.mouse.move(esq['x'] + 106, esq['y'] + 56, steps=5)
                page.mouse.up()
                caja3 = page.locator(W).bounding_box()
                assert abs(caja3['width'] - caja2['width'] - 100) < 2 and abs(caja3['height'] - caja2['height'] - 50) < 2, (caja2, caja3)
                assert caja3['x'] == caja2['x'] and caja3['y'] == caja2['y']

                # Un SEGUNDO chat no cierra el primero: las dos ventanas abiertas.
                tarjeta('luis - pc02').locator('.more-btn').click()
                page.click('#card-menu [data-accion="chat"]')
                assert page.is_visible(W2) and page.is_visible(W)
                assert page.inner_text(f'{W2} .chat-name') == 'luis - pc02'
                assert recibidos2.get(timeout=5)[0] == 'open'
                pend = []
                while not recibidos.empty():
                    pend.append(recibidos.get_nowait())
                assert not any(t == "close" for t, _ in pend), pend   # ana no recibe cierre
                page.click(f'{W2} .chat-input')
                page.keyboard.type('hola luis')
                page.keyboard.press('Enter')
                t, d = recibidos2.get(timeout=5)
                assert t == 'msg' and d['msg']['html'] == 'hola luis'
                assert page.locator(f'{W} .chat-msg').count() == 5     # ana intacta
                # La activa queda encima.
                z = page.evaluate(f'[+getComputedStyle(document.querySelector(\'{W}\')).zIndex, +getComputedStyle(document.querySelector(\'{W2}\')).zIndex]')
                assert z[1] > z[0], z

                # Minimizar: queda una pestaña abajo; un mensaje nuevo la marca.
                page.click(f'{W} [data-a="minimizar"]')
                assert not page.is_visible(W)
                assert page.inner_text('#chat-dock .chat-tab .nombre') == 'ana - pc01'
                alumno.emit('chat_reply', {'text': 'profe, una duda', 'code': False})
                page.wait_for_function('document.querySelector("#chat-dock .chat-tab .n").textContent === "1"')
                page.wait_for_selector('#grid .chat-badge.show')
                assert page.inner_text('#grid .chat-badge.show') == '1'
                page.click('#chat-dock .chat-tab')
                assert page.is_visible(W)
                assert page.locator('#chat-dock .chat-tab').count() == 0
                page.wait_for_function(f'document.querySelectorAll(\'{W} .chat-msg\').length === 6')
                assert not page.is_visible('#grid .chat-badge.show')
                # Esc minimiza la ventana activa; el globo de la tarjeta la reabre.
                page.click(f'{W} .chat-input')
                page.keyboard.press('Escape')
                assert not page.is_visible(W)
                alumno.emit('chat_reply', {'text': 'otra', 'code': False})
                page.wait_for_selector('#grid .chat-badge.show')
                page.click('#grid .chat-badge.show')
                assert page.is_visible(W)

                # Terminar cierra la ventana del alumno (y solo esa).
                page.click(f'{W} [data-a="terminar"]')
                siguiente('close')
                assert not page.is_visible(W) and page.is_visible(W2)
                page.click(f'{W2} [data-a="cerrar"]')
                assert page.locator('.chat-win').count() == 0

                assert not errors, errors
                browser.close()
        finally:
            for a in (alumno, alumno2):
                if a.connected:
                    a.disconnect()
    print('PASS: chat con varias ventanas (mover, redimensionar, minimizar), texto enriquecido, emojis, adjuntos, respuesta escapada, avisos y cierre; sin errores JavaScript.')


if __name__ == '__main__':
    main()
