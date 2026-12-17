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
        try:
            alumno.connect(url)
            alumno.emit('register', {'name': 'ana - pc01'})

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
                page = browser.new_page(viewport={'width': 1440, 'height': 900})
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(url, wait_until='networkidle')
                page.wait_for_function('Object.keys(students).length === 1 && socket.connected')

                # Abrir desde el menú «más» de la tarjeta.
                card = page.locator('#grid .student-card').first
                card.locator('.more-btn').click()
                page.click('#card-menu [data-accion="chat"]')
                assert page.is_visible('#chat-panel')
                assert page.inner_text('#chat-name') == 'ana - pc01'
                assert siguiente('open') == {'messages': []}

                # Texto enriquecido: negrita con Ctrl+B, Enter envía.
                page.click('#chat-input')
                page.keyboard.press('Control+b')
                page.keyboard.type('Hola')
                page.keyboard.press('Control+b')
                page.keyboard.type(' mundo')
                page.keyboard.press('Enter')
                msg = siguiente('msg')['msg']
                assert msg['from'] == 'prof' and '<b>Hola</b>' in msg['html'], msg
                page.wait_for_function('document.querySelectorAll("#chat-msgs .chat-msg").length === 1')
                assert page.evaluate('document.getElementById("chat-input").innerHTML') == ''

                # Sin botones de código ni de consola en la barra del chat.
                assert page.locator('#chat-toolbar button:has-text("Consola")').count() == 0
                assert page.locator('#chat-toolbar [onclick*="Codigo"]').count() == 0
                # Mayús+Enter es salto de línea (no envía).
                page.keyboard.type('línea 1')
                page.keyboard.press('Shift+Enter')
                page.keyboard.type('línea 2')
                page.keyboard.press('Enter')
                msg = siguiente('msg')['msg']
                assert 'línea 1' in msg['html'] and 'línea 2' in msg['html'], msg['html']
                page.wait_for_function('document.querySelectorAll("#chat-msgs .chat-msg").length === 2')

                # Adjunto con el selector de archivos.
                ruta = os.path.join(tmp, 'apuntes.txt')
                with open(ruta, 'w') as f:
                    f.write('contenido')
                page.set_input_files('#chat-file-input', ruta)
                page.wait_for_function('_chatFiles.length === 1')
                assert 'apuntes.txt' in page.inner_text('#chat-attach')
                page.click('#chat-send')
                msg = siguiente('msg')['msg']
                assert msg['files'][0]['name'] == 'apuntes.txt'
                assert base64.b64decode(msg['files'][0]['data']) == b'contenido'
                page.wait_for_function('document.querySelector("#chat-msgs a.chat-file[download=\'apuntes.txt\']")')

                # Respuesta del alumno: HTML escapado (no se ejecuta nada).
                alumno.emit('chat_reply', {'text': '<img src=x onerror="window.hackeado=1">vale'})
                page.wait_for_function('document.querySelectorAll("#chat-msgs .chat-msg.alumno").length === 1')
                assert page.evaluate('window.hackeado') is None
                assert '<img src=x' in page.inner_text('#chat-msgs .chat-msg.alumno .chat-bubble')

                # Con el chat oculto, un mensaje nuevo marca la tarjeta.
                page.keyboard.press('Escape')
                assert not page.is_visible('#chat-panel')
                alumno.emit('chat_reply', {'text': 'profe, una duda', 'code': False})
                page.wait_for_selector('#grid .chat-badge.show')
                assert page.inner_text('#grid .chat-badge.show') == '1'
                page.click('#grid .chat-badge.show')
                assert page.is_visible('#chat-panel')
                page.wait_for_function('document.querySelectorAll("#chat-msgs .chat-msg").length === 5')
                assert not page.is_visible('#grid .chat-badge.show')

                # Terminar cierra la ventana del alumno.
                page.click('#chat-header button[title^="Terminar"]')
                siguiente('close')
                assert not page.is_visible('#chat-panel')

                assert not errors, errors
                browser.close()
        finally:
            if alumno.connected:
                alumno.disconnect()
    print('PASS: chat con texto enriquecido, adjuntos, respuesta escapada, avisos y cierre; sin errores JavaScript.')


if __name__ == '__main__':
    main()
