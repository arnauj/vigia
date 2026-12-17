"""Chat profesor ↔ alumno en el servidor (sin red ni navegador).

Ejecutar: python3 test_chat.py
"""

import base64
import unittest

import server


class TestChat(unittest.TestCase):
    def setUp(self):
        server._chats.clear()
        server._chat_abiertos.clear()
        self.panel = server.socketio.test_client(server.app)
        self.panel.emit('register_teacher')
        self.alumno = server.socketio.test_client(server.app)
        self.alumno.emit('register', {'name': 'ana - pc01'})
        self.sid = next(s for s, st in server.students.items() if st['key'] == 'ana - pc01')
        self.panel.get_received(); self.alumno.get_received()

    def tearDown(self):
        for c in (self.panel, self.alumno):
            if c.is_connected():
                c.disconnect()

    @staticmethod
    def _eventos(cliente, nombre):
        return [e['args'][0] for e in cliente.get_received() if e['name'] == nombre]

    def test_abrir_envia_historial_y_abre_ventana(self):
        self.panel.emit('chat_open', {'sid': self.sid})
        hist = self._eventos(self.panel, 'chat_history')
        self.assertEqual(hist, [{'sid': self.sid, 'key': 'ana - pc01', 'messages': []}])
        self.assertEqual(self._eventos(self.alumno, 'chat_open'), [{'messages': []}])

    def test_profesor_envia_html_y_adjunto(self):
        data = base64.b64encode(b'hola').decode()
        self.panel.emit('chat_send', {'sid': self.sid, 'html': '<b>Hola</b><pre><code>ls</code></pre>',
                                      'files': [{'name': '../../x.txt', 'size': 4, 'data': data}]})
        msg = self._eventos(self.alumno, 'chat_message')[0]['msg']
        self.assertEqual(msg['from'], 'prof')
        self.assertIn('<pre><code>ls</code></pre>', msg['html'])
        self.assertEqual(msg['files'][0]['name'], 'x.txt')        # sin rutas
        self.assertEqual(msg['files'][0]['data'], data)
        self.assertEqual(self._eventos(self.panel, 'chat_message')[0]['key'], 'ana - pc01')

    def test_respuesta_del_alumno_se_escapa(self):
        self.alumno.emit('chat_reply', {'text': '<img src=x onerror=alert(1)>\nhola'})
        msg = self._eventos(self.panel, 'chat_message')[0]['msg']
        self.assertEqual(msg['from'], 'alumno')
        self.assertNotIn('<img', msg['html'])
        self.assertIn('&lt;img', msg['html'])
        self.assertIn('<br>', msg['html'])

    def test_respuesta_codigo_va_en_pre(self):
        self.alumno.emit('chat_reply', {'text': 'for i in x:\n\tprint(i)', 'code': True})
        msg = self._eventos(self.panel, 'chat_message')[0]['msg']
        self.assertEqual(msg['html'], '<pre><code>for i in x:\n\tprint(i)</code></pre>')
        # El alumno recibe su propio mensaje (eco) para pintarlo.
        self.assertEqual(len(self._eventos(self.alumno, 'chat_message')), 1)

    def test_un_alumno_no_puede_mandar_como_profesor(self):
        self.alumno.emit('chat_send', {'sid': self.sid, 'html': 'falso'})
        self.alumno.emit('chat_open', {'sid': self.sid})
        self.assertEqual(server._chats, {})
        self.assertEqual(self._eventos(self.alumno, 'chat_open'), [])

    def test_historial_por_clave_y_reapertura_al_reconectar(self):
        self.panel.emit('chat_open', {'sid': self.sid})
        self.panel.emit('chat_send', {'sid': self.sid, 'html': 'uno'})
        self.alumno.disconnect()
        nuevo = server.socketio.test_client(server.app)
        nuevo.emit('register', {'name': 'ana - pc01'})
        abiertos = self._eventos(nuevo, 'chat_open')
        self.assertEqual([m['html'] for m in abiertos[0]['messages']], ['uno'])
        nuevo.disconnect()

    def test_terminar_cierra_la_ventana_y_conserva_historial(self):
        self.panel.emit('chat_open', {'sid': self.sid})
        self.panel.emit('chat_send', {'sid': self.sid, 'html': 'uno'})
        self.alumno.get_received()
        self.panel.emit('chat_end', {'sid': self.sid})
        self.assertEqual(self._eventos(self.alumno, 'chat_close'), [{}])
        self.assertNotIn('ana - pc01', server._chat_abiertos)
        self.assertEqual(len(server._chats['ana - pc01']), 1)

    def test_borrar_historial(self):
        self.panel.emit('chat_send', {'sid': self.sid, 'html': 'uno'})
        self.panel.emit('chat_clear', {'key': 'ana - pc01', 'sid': self.sid})
        self.assertNotIn('ana - pc01', server._chats)

    def test_adjuntos_antiguos_sueltan_los_datos(self):
        data = base64.b64encode(b'x').decode()
        for i in range(server.CHAT_MAX_ADJUNTOS_VIVOS + 2):
            self.panel.emit('chat_send', {'sid': self.sid, 'html': str(i),
                                          'files': [{'name': f'{i}.txt', 'size': 1, 'data': data}]})
        hist = server._chats['ana - pc01']
        self.assertTrue(hist[0]['files'][0].get('expired'))
        self.assertNotIn('data', hist[0]['files'][0])
        self.assertEqual(hist[-1]['files'][0]['data'], data)

    def test_limite_de_10_mb(self):
        grande = {'name': 'g.bin', 'size': server.CHAT_MAX_BYTES, 'data': 'AA=='}
        files = server._chat_adjuntos([grande, {'name': 'p.bin', 'size': 1, 'data': 'AA=='}])
        self.assertEqual([f['name'] for f in files], ['g.bin'])


if __name__ == '__main__':
    unittest.main()
