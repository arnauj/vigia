#!/usr/bin/env python3
"""
test_remote_control.py — Pruebas de control remoto VIGIA

Verifica que los eventos de ratón y teclado enviados desde el dashboard
se procesan correctamente en el cliente (xdotool/pynput).

Ejecutar:  python3 test_remote_control.py
"""

import sys
import os
import json
import types
import queue
import time
import socket
import tempfile
import unittest
from unittest.mock import patch, MagicMock, call

# ── Preparar mocks ANTES de importar client.py ─────────────────────────────

# mss
_mock_mss = types.ModuleType('mss')
_mock_mss.mss = MagicMock(return_value=MagicMock(
    monitors=[{}, {'width': 1920, 'height': 1080}]
))
sys.modules['mss'] = _mock_mss

# PIL
_mock_pil = types.ModuleType('PIL')
_mock_image = types.ModuleType('PIL.Image')
_mock_image.Image = MagicMock()
_mock_image.LANCZOS = MagicMock()
_mock_pil.Image = _mock_image.Image
sys.modules['PIL'] = _mock_pil
sys.modules['PIL.Image'] = _mock_image
sys.modules['PIL.ImageTk'] = types.ModuleType('PIL.ImageTk')

# socketio — sio.on debe actuar como decorador pass-through para que las
# funciones decoradas (on_do_input, on_viewer_start, etc.) sigan siendo
# las funciones originales y no queden reemplazadas por MagicMock.
_mock_sio_mod = types.ModuleType('socketio')
_fake_client = MagicMock()
_fake_client.on    = lambda event_name: (lambda f: f)  # decorador pass-through
_fake_client.event = lambda f: f                        # @sio.event idem
_mock_sio_mod.Client = MagicMock(return_value=_fake_client)
sys.modules['socketio'] = _mock_sio_mod

# tkinter (simular no disponible → simplifica el test)
sys.modules['tkinter'] = None  # type: ignore

# aiortc (no instalado → WEBRTC_OK = False en el cliente)
# — no añadir a sys.modules: deja que ImportError lo maneje

# ── Mock platform_utils antes de importar client ──────────────────────────────
sys.path.insert(0, os.path.dirname(__file__))
import platform_utils
# Para los tests, forzar comportamiento Linux (xdotool disponible)
platform_utils.IS_LINUX = True
platform_utils.IS_WINDOWS = False

# ── Importar client.py con xdotool mockeado ─────────────────────────────────

import subprocess as _subprocess_real  # referencia antes del patch

with patch('shutil.which', side_effect=lambda x: '/usr/bin/xdotool' if x == 'xdotool' else None), \
     patch('subprocess.run', return_value=MagicMock(returncode=0)):
    import client

# ── Constantes copiadas/verificadas desde client.py ────────────────────────

_XDO_KEY_MAP_EXPECTED = {
    'space': 'space', 'enter': 'Return', 'esc': 'Escape', 'tab': 'Tab',
    'backspace': 'BackSpace', 'delete': 'Delete', 'insert': 'Insert',
    'home': 'Home', 'end': 'End', 'pageup': 'Page_Up', 'pagedown': 'Page_Down',
    'left': 'Left', 'right': 'Right', 'up': 'Up', 'down': 'Down',
    'ctrl': 'Control_L', 'alt': 'Alt_L', 'shift': 'Shift_L', 'win': 'Super_L',
}

_BTN_MAP_EXPECTED = {'left': 1, 'middle': 2, 'right': 3}

# ══════════════════════════════════════════════════════════════════════════════

class TestKeyMaps(unittest.TestCase):
    """Verifica que los mapas de teclas son correctos."""

    def test_xdo_key_map_completo(self):
        for key, expected in _XDO_KEY_MAP_EXPECTED.items():
            with self.subTest(key=key):
                self.assertEqual(client._XDO_KEY_MAP[key], expected,
                                 f"_XDO_KEY_MAP['{key}'] debería ser '{expected}'")

    def test_boton_map_xdo(self):
        for btn, num in _BTN_MAP_EXPECTED.items():
            with self.subTest(button=btn):
                self.assertEqual(client._BTN_MAP_XDO[btn], num)

    def test_teclas_no_mapeadas_pasan_tal_cual(self):
        """Teclas sin mapeo explícito (p.ej. F1, letras) deben pasar sin cambio."""
        key_in = 'f1'
        result = client._XDO_KEY_MAP.get(key_in, key_in)
        self.assertEqual(result, 'f1')

        key_in2 = 'a'
        result2 = client._XDO_KEY_MAP.get(key_in2, key_in2)
        self.assertEqual(result2, 'a')


class TestRemoteClipboard(unittest.TestCase):
    def setUp(self):
        for obj, name, value in [
            (client, '_view_options', {'mode': 'control', 'session': 'actual'}),
            (client, '_procesar_input', MagicMock()),
            (client.sio, 'emit', MagicMock()),
        ]:
            patcher = patch.object(obj, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_paste_only_after_write(self):
        text = '¡Hola! 👋\nsegunda línea'
        with patch.object(platform_utils, 'write_clipboard_linux', return_value=True) as write:
            client._clipboard_input(dict(type='paste_text', session='actual', text=text))
            write.assert_called_once_with(text, client._xdo_env)
            client._procesar_input.assert_called_once_with({'type': 'keycombo', 'combo': 'ctrl+v'})

    def test_failed_write_does_not_paste_previous_text(self):
        with patch.object(platform_utils, 'write_clipboard_linux', return_value=False), \
             patch.object(client, '_tk_clipboard', return_value=None):
            client._clipboard_input(dict(type='paste_text', session='actual', text='nuevo'))
            client._procesar_input.assert_not_called()
            self.assertIn('error', client.sio.emit.call_args.args[1])

    def test_waits_for_new_selection(self):
        with patch.object(client, '_read_clipboard', side_effect=['previo', 'previo', 'cortado']):
            client._clipboard_input(dict(type='copy_text', session='actual', cut=True, id=7))
            client._procesar_input.assert_called_once_with({'type': 'keycombo', 'combo': 'ctrl+x'})
            client.sio.emit.assert_called_once_with('clipboard_data', {
                'session': 'actual', 'id': 7, 'text': 'cortado'})

    def test_stale_session_and_view_only_are_ignored(self):
        with patch.object(client, '_read_clipboard') as read:
            client._clipboard_input(dict(type='copy_text', session='anterior'))
            client._view_options['mode'] = 'view'
            client.on_get_clipboard({'session': 'actual'})
            read.assert_not_called()
            client.sio.emit.assert_not_called()


class TestProcesarInput(unittest.TestCase):
    """Pruebas de _procesar_input usando xdotool mockeado."""

    def setUp(self):
        # Asegurar que xdotool está disponible y pynput no
        client._XDO_CMD = '/usr/bin/xdotool'
        client._YDO_CMD = None
        client._VIGIA_INPUT = None   # forzar ruta xdotool (no uinput)
        client._mouse_ctrl = None
        client._kbd_ctrl   = None
        client._PBtn       = None
        client._xdo_env    = dict(os.environ)
        client._xdo_env.setdefault('DISPLAY', ':0')

    def _run(self, data):
        """Ejecuta _procesar_input con xdotool mockeado y devuelve las llamadas."""
        with patch('subprocess.run', return_value=MagicMock(returncode=0)) as mock_run:
            client._procesar_input(data)
        return mock_run.call_args_list

    def _xdo_args(self, calls):
        """Extrae los args de cada llamada a xdotool."""
        return [c.args[0][1:] for c in calls]  # [1:] quita la ruta de xdotool

    # ── Ratón ─────────────────────────────────────────────────────────────

    def test_mousemove(self):
        calls = self._run({'type': 'mousemove', 'x': 640, 'y': 480})
        args = self._xdo_args(calls)
        self.assertIn(['mousemove', '640', '480'], args,
                      "mousemove debe llamar xdotool mousemove x y")

    def test_mousedown_izquierdo(self):
        calls = self._run({'type': 'mousedown', 'x': 100, 'y': 200, 'button': 'left'})
        args = self._xdo_args(calls)
        self.assertIn(['mousemove', '100', '200'], args)
        self.assertIn(['mousedown', '1'], args,
                      "mousedown left debe llamar xdotool mousedown 1")

    def test_mousedown_derecho(self):
        calls = self._run({'type': 'mousedown', 'x': 100, 'y': 200, 'button': 'right'})
        args = self._xdo_args(calls)
        self.assertIn(['mousedown', '3'], args,
                      "mousedown right debe llamar xdotool mousedown 3")

    def test_mouseup_izquierdo(self):
        calls = self._run({'type': 'mouseup', 'x': 100, 'y': 200, 'button': 'left'})
        args = self._xdo_args(calls)
        self.assertIn(['mouseup', '1'], args,
                      "mouseup left debe llamar xdotool mouseup 1")

    def test_scroll_arriba(self):
        calls = self._run({'type': 'scroll', 'x': 300, 'y': 300, 'dy': 3})
        args = self._xdo_args(calls)
        # dy > 0 → botón 4 (scroll up)
        self.assertTrue(any('click' in a and '4' in a for a in args),
                        f"scroll dy>0 debe usar botón 4; args={args}")

    def test_scroll_abajo(self):
        calls = self._run({'type': 'scroll', 'x': 300, 'y': 300, 'dy': -2})
        args = self._xdo_args(calls)
        # dy < 0 → botón 5 (scroll down)
        self.assertTrue(any('click' in a and '5' in a for a in args),
                        f"scroll dy<0 debe usar botón 5; args={args}")

    # ── Teclado ────────────────────────────────────────────────────────────

    def test_type_caracter(self):
        calls = self._run({'type': 'type', 'char': 'a'})
        args = self._xdo_args(calls)
        self.assertTrue(
            any(a[0] == 'type' and 'a' in a for a in args),
            f"type 'a' debe llamar xdotool type; args={args}"
        )

    def test_type_caracter_especial_unicode(self):
        calls = self._run({'type': 'type', 'char': 'ñ'})
        args = self._xdo_args(calls)
        self.assertTrue(any(a[0] == 'type' for a in args))

    def test_keypress_enter(self):
        calls = self._run({'type': 'keypress', 'key': 'enter'})
        args = self._xdo_args(calls)
        self.assertTrue(
            any(a[0] == 'key' and 'Return' in a for a in args),
            f"keypress enter debe mapear a Return; args={args}"
        )

    def test_keypress_escape(self):
        calls = self._run({'type': 'keypress', 'key': 'esc'})
        args = self._xdo_args(calls)
        self.assertTrue(any(a[0] == 'key' and 'Escape' in a for a in args))

    def test_keypress_flechas(self):
        for key, xdo in [('left', 'Left'), ('right', 'Right'),
                         ('up', 'Up'), ('down', 'Down')]:
            with self.subTest(key=key):
                calls = self._run({'type': 'keypress', 'key': key})
                args = self._xdo_args(calls)
                self.assertTrue(any(a[0] == 'key' and xdo in a for a in args),
                                f"keypress {key} debe mapear a {xdo}")

    def test_keycombo_ctrl_c(self):
        calls = self._run({'type': 'keycombo', 'combo': 'ctrl+c'})
        args = self._xdo_args(calls)
        self.assertTrue(
            any(a[0] == 'key' and 'ctrl+c' in a for a in args),
            f"keycombo ctrl+c debe llamar xdotool key ctrl+c; args={args}"
        )

    def test_keycombo_alt_f4(self):
        calls = self._run({'type': 'keycombo', 'combo': 'alt+f4'})
        args = self._xdo_args(calls)
        self.assertTrue(any(a[0] == 'key' and 'alt+f4' in a for a in args))

    def test_keydown_ctrl(self):
        calls = self._run({'type': 'keydown', 'key': 'ctrl'})
        args = self._xdo_args(calls)
        self.assertTrue(
            any(a[0] == 'keydown' and 'Control_L' in a for a in args),
            f"keydown ctrl debe llamar xdotool keydown Control_L; args={args}"
        )

    def test_keyup_shift(self):
        calls = self._run({'type': 'keyup', 'key': 'shift'})
        args = self._xdo_args(calls)
        self.assertTrue(
            any(a[0] == 'keyup' and 'Shift_L' in a for a in args),
            f"keyup shift debe llamar xdotool keyup Shift_L; args={args}"
        )

    def test_type_sin_char_es_noop(self):
        """type sin 'char' no debe llamar a xdotool."""
        calls = self._run({'type': 'type', 'char': ''})
        self.assertEqual(len(calls), 0, "type con char vacío no debe llamar xdotool")

    def test_evento_desconocido_es_noop(self):
        calls = self._run({'type': 'evento_invalido', 'x': 0, 'y': 0})
        self.assertEqual(len(calls), 0, "evento desconocido no debe llamar xdotool")


class TestInputQueue(unittest.TestCase):
    """
    Pruebas del comportamiento de la cola de entrada.

    Intercepta put/put_nowait sin entregar eventos al worker real: podrían
    procesarse después de retirar el mock y contaminar otra prueba.
    """

    def test_encola_mousemove(self):
        """on_do_input debe llamar put_nowait en la cola para mousemove."""
        encolados = []


        def _fake_put_nowait(item):
            encolados.append(item)

        with patch.object(client._input_q, 'put_nowait', side_effect=_fake_put_nowait):
            client.on_do_input({'type': 'mousemove', 'x': 10, 'y': 20})

            client.on_do_input({'type': 'mousemove', 'x': 11, 'y': 20})
        self.assertEqual([ev['x'] for ev in encolados], [10, 11])
        self.assertEqual(encolados[0]['type'], 'mousemove')

    def test_cola_mousemove_llena_no_bloquea(self):
        """Si put_nowait lanza Full, on_do_input no debe propagar la excepción."""
        import time
        with patch.object(client._input_q, 'put_nowait', side_effect=queue.Full):
            t0 = time.monotonic()
            client.on_do_input({'type': 'mousemove', 'x': 999, 'y': 999})
            elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 0.1, "mousemove con cola llena no debe bloquear > 100ms")

    def test_clicks_usan_put_con_timeout(self):
        """mousedown/mouseup/keypress usan queue.put con timeout (no put_nowait)."""
        encolados = []

        def _fake_put(item, timeout=None):
            encolados.append(item)

        with patch.object(client._input_q, 'put', side_effect=_fake_put):
            client.on_do_input({'type': 'mousedown', 'x': 5, 'y': 5, 'button': 'left'})

        self.assertTrue(len(encolados) > 0, "mousedown debe intentar encolar en _input_q")
        self.assertEqual(encolados[0]['type'], 'mousedown')

    def test_keypress_usa_put_con_timeout(self):
        """keypress usan queue.put con timeout para no perder eventos."""
        encolados = []

        def _fake_put(item, timeout=None):
            encolados.append(item)

        with patch.object(client._input_q, 'put', side_effect=_fake_put):
            client.on_do_input({'type': 'keypress', 'key': 'enter'})

        types = [i['type'] for i in encolados]
        self.assertIn('keypress', types, "keypress debe encolarse mediante queue.put")


class TestCoordenadas(unittest.TestCase):
    """
    Prueba la lógica de traducción de coordenadas (equivalente a _traducirCoords del dashboard).
    Verifica el mapeo píxel-a-píxel para letterboxing y pillarboxing.
    """

    @staticmethod
    def traducir_coords(client_x, client_y, rect_left, rect_top, rect_w, rect_h,
                        orig_w, orig_h):
        """
        Replica exacta de la función _traducirCoords del dashboard.html.
        rect_* = getBoundingClientRect() del elemento de vídeo/imagen.
        orig_w/orig_h = resolución real de la pantalla del alumno (screen_info).
        """
        content_ar = orig_w / orig_h
        box_ar = rect_w / rect_h
        if box_ar > content_ar:
            # Pillarboxing (barras laterales)
            ch = rect_h
            cw = ch * content_ar
            cx = rect_left + (rect_w - cw) / 2
            cy = rect_top
        else:
            # Letterboxing (barras arriba/abajo)
            cw = rect_w
            ch = cw / content_ar
            cx = rect_left
            cy = rect_top + (rect_h - ch) / 2
        x = round((client_x - cx) / cw * orig_w)
        y = round((client_y - cy) / ch * orig_h)
        return x, y

    def test_centro_pantalla_1920x1080(self):
        """Clic en el centro del vídeo debe mapear al centro de la pantalla."""
        # Elemento ocupa toda la pantalla del monitor del profesor (1920×1080)
        x, y = self.traducir_coords(960, 540, 0, 0, 1920, 1080, 1920, 1080)
        self.assertEqual((x, y), (960, 540))

    def test_centro_pantalla_2560x1440_con_letterbox(self):
        """
        Pantalla del alumno 2560×1440; vídeo del stream 1920×1080 (AR igual).
        El elemento de vídeo tiene 1400×900 (pillarbox dentro del elemento).
        El clic en el centro del contenido debe mapear a (1280, 720).
        """
        # AR original: 2560/1440 = 1.777...
        # Elemento: 1400×900 → box_ar = 1.555... < content_ar → letterboxing
        #   cw = 1400, ch = 1400 / (2560/1440) = 787.5
        #   cy = 0 + (900 - 787.5) / 2 = 56.25
        # Centro del contenido: client_x = 700, client_y = 56.25 + 787.5/2 = 450
        x, y = self.traducir_coords(700, 450, 0, 0, 1400, 900, 2560, 1440)
        self.assertAlmostEqual(x, 1280, delta=2)
        self.assertAlmostEqual(y, 720, delta=2)

    def test_esquina_superior_izquierda(self):
        """Clic en la esquina del contenido debe mapear a (0, 0)."""
        # Pillarboxing: pantalla 4:3 (1024×768), elemento 1400×900
        #   box_ar = 1.555... > content_ar = 1.333... → pillarboxing
        #   ch = 900, cw = 900 * (1024/768) = 1200
        #   cx = (1400 - 1200) / 2 = 100
        x, y = self.traducir_coords(100, 0, 0, 0, 1400, 900, 1024, 768)
        self.assertEqual((x, y), (0, 0))

    def test_esquina_inferior_derecha(self):
        """Clic en la esquina inferior derecha del contenido → (orig_w, orig_h)."""
        # Sin letterbox ni pillarbox: elemento 1920×1080, pantalla 1920×1080
        x, y = self.traducir_coords(1919, 1079, 0, 0, 1920, 1080, 1920, 1080)
        self.assertEqual((x, y), (1919, 1079))

    def test_offset_elemento(self):
        """El elemento no empieza en (0,0) del viewport."""
        # Elemento en (50, 100), sin letterboxing
        x, y = self.traducir_coords(550, 580, 50, 100, 1920, 1080, 1920, 1080)
        self.assertEqual((x, y), (500, 480))

    def test_coordenada_negativa_fuera_del_contenido(self):
        """Clic fuera del área de contenido (barra negra) → coordenada negativa."""
        # Pillarboxing: elemento 1400×900, pantalla 4:3 → cx = 100
        # Clic en x=50 (dentro de la barra izquierda)
        x, y = self.traducir_coords(50, 450, 0, 0, 1400, 900, 1024, 768)
        self.assertLess(x, 0, "Clic en barra negra debe dar coordenada negativa")


class TestDataChannelRouting(unittest.TestCase):
    """
    Verifica la lógica de enrutamiento de _enviarInput del dashboard
    (re-implementada aquí para pruebas unitarias).
    """

    @staticmethod
    def enviar_input_logic(payload, webrtc_activo, dc_mouse_state, dc_kbd_state):
        """
        Replica la lógica de _enviarInput del dashboard.
        Devuelve ('dc_mouse' | 'dc_kbd' | 'socketio').
        """
        tipo = payload.get('type', '')
        es_mouse = tipo in ('mousemove', 'mousedown', 'mouseup', 'scroll')
        if webrtc_activo:
            if es_mouse and dc_mouse_state == 'open':
                return 'dc_mouse'
            if not es_mouse and dc_kbd_state == 'open':
                return 'dc_kbd'
            # fallback: cualquier canal abierto
            if dc_kbd_state == 'open':
                return 'dc_kbd'
            if dc_mouse_state == 'open':
                return 'dc_mouse'
        return 'socketio'

    def test_mousemove_va_por_dc_mouse(self):
        dest = self.enviar_input_logic(
            {'type': 'mousemove'}, True, 'open', 'open')
        self.assertEqual(dest, 'dc_mouse')

    def test_keypress_va_por_dc_kbd(self):
        dest = self.enviar_input_logic(
            {'type': 'keypress'}, True, 'open', 'open')
        self.assertEqual(dest, 'dc_kbd')

    def test_type_va_por_dc_kbd(self):
        dest = self.enviar_input_logic(
            {'type': 'type'}, True, 'open', 'open')
        self.assertEqual(dest, 'dc_kbd')

    def test_mousedown_va_por_dc_mouse(self):
        dest = self.enviar_input_logic(
            {'type': 'mousedown'}, True, 'open', 'open')
        self.assertEqual(dest, 'dc_mouse')

    def test_scroll_va_por_dc_mouse(self):
        dest = self.enviar_input_logic(
            {'type': 'scroll'}, True, 'open', 'open')
        self.assertEqual(dest, 'dc_mouse')

    def test_sin_webrtc_va_por_socketio(self):
        for tipo in ('mousemove', 'mousedown', 'keypress', 'type', 'keycombo'):
            with self.subTest(tipo=tipo):
                dest = self.enviar_input_logic(
                    {'type': tipo}, False, 'open', 'open')
                self.assertEqual(dest, 'socketio')

    def test_dc_mouse_cerrado_mouse_usa_dc_kbd_fallback(self):
        """Si dc_mouse está cerrado, los eventos de ratón van por dc_kbd."""
        dest = self.enviar_input_logic(
            {'type': 'mousemove'}, True, 'connecting', 'open')
        self.assertEqual(dest, 'dc_kbd')

    def test_ambos_canales_cerrados_va_por_socketio(self):
        dest = self.enviar_input_logic(
            {'type': 'mousemove'}, True, 'connecting', 'connecting')
        self.assertEqual(dest, 'socketio')

    def test_webrtc_activo_dc_kbd_cerrado_kbd_usa_dc_mouse(self):
        """Si dc_kbd está cerrado, los eventos de teclado van por dc_mouse."""
        dest = self.enviar_input_logic(
            {'type': 'keypress'}, True, 'open', 'connecting')
        self.assertEqual(dest, 'dc_mouse')


class TestProcesarInputYdotool(unittest.TestCase):
    """Pruebas de _procesar_input con backend ydotool (sesiones Wayland)."""

    def setUp(self):
        client._YDO_CMD  = '/usr/bin/ydotool'
        client._ydo_env  = dict(os.environ)
        client._XDO_CMD  = '/usr/bin/xdotool'   # presente pero NO debe usarse
        client._VIGIA_INPUT = None              # forzar ruta ydotool (no uinput)
        client._mouse_ctrl = None
        client._kbd_ctrl   = None
        client._PBtn       = None

    def tearDown(self):
        client._YDO_CMD = None

    def _run(self, data):
        with patch('subprocess.run', return_value=MagicMock(returncode=0)) as mock_run:
            client._procesar_input(data)
        return [c.args[0] for c in mock_run.call_args_list]

    def test_mousemove_absoluto(self):
        calls = self._run({'type': 'mousemove', 'x': 640, 'y': 480})
        self.assertEqual(calls, [['/usr/bin/ydotool', 'mousemove', '-a', '-x', '640', '-y', '480']])

    def test_ydotool_tiene_prioridad_sobre_xdotool(self):
        calls = self._run({'type': 'mousemove', 'x': 1, 'y': 2})
        for c in calls:
            self.assertEqual(c[0], '/usr/bin/ydotool')

    def test_mousedown_izquierdo(self):
        calls = self._run({'type': 'mousedown', 'x': 100, 'y': 200, 'button': 'left'})
        self.assertIn(['/usr/bin/ydotool', 'click', '0x40'], calls)

    def test_mouseup_derecho(self):
        calls = self._run({'type': 'mouseup', 'x': 0, 'y': 0, 'button': 'right'})
        self.assertIn(['/usr/bin/ydotool', 'click', '0x81'], calls)

    def test_scroll(self):
        calls = self._run({'type': 'scroll', 'x': 10, 'y': 20, 'dy': -3})
        self.assertIn(['/usr/bin/ydotool', 'mousemove', '-w', '-x', '0', '-y', '-3'], calls)

    def test_type_texto(self):
        # Con códigos físicos del teclado español, no `ydotool type` (US).
        calls = self._run({'type': 'type', 'char': 'hola'})
        self.assertEqual(calls, [['/usr/bin/ydotool', 'key',
                                  '35:1', '35:0', '24:1', '24:0',
                                  '38:1', '38:0', '30:1', '30:0']])

    def test_type_barra_teclado_espanol(self):
        # «/» en español es Shift+7; `ydotool type` pulsaba KEY_SLASH = «-».
        calls = self._run({'type': 'type', 'char': '/'})
        self.assertEqual(calls, [['/usr/bin/ydotool', 'key',
                                  '42:1', '8:1', '8:0', '42:0']])

    def test_type_caracter_fuera_del_teclado_usa_type(self):
        calls = self._run({'type': 'type', 'char': '→'})
        self.assertEqual(calls, [['/usr/bin/ydotool', 'type', '--', '→']])

    def test_keypress_enter(self):
        calls = self._run({'type': 'keypress', 'key': 'enter'})
        self.assertIn(['/usr/bin/ydotool', 'key', '28:1', '28:0'], calls)

    def test_keycombo_ctrl_c(self):
        calls = self._run({'type': 'keycombo', 'combo': 'ctrl+c'})
        self.assertIn(['/usr/bin/ydotool', 'key', '29:1', '46:1', '46:0', '29:0'], calls)

    def test_keydown_keyup_shift(self):
        calls = self._run({'type': 'keydown', 'key': 'shift'})
        self.assertIn(['/usr/bin/ydotool', 'key', '42:1'], calls)
        calls = self._run({'type': 'keyup', 'key': 'shift'})
        self.assertIn(['/usr/bin/ydotool', 'key', '42:0'], calls)

    def test_tecla_no_mapeada_es_noop(self):
        calls = self._run({'type': 'keypress', 'key': 'teclainventada'})
        self.assertEqual(calls, [])


class _FakeVigiaInput:
    """Doble de vigia_input.VigiaInput que registra las llamadas."""
    def __init__(self):
        self.calls = []
    def move(self, xn, yn): self.calls.append(('move', xn, yn)); return True
    def button(self, btn, s): self.calls.append(('button', btn, s)); return True
    def scroll(self, dy, dx=0): self.calls.append(('scroll', dy)); return True
    def key(self, code, s): self.calls.append(('key', code, s)); return True
    def grab(self, on): self.calls.append(('grab', on)); return True


class TestVigiaInputPointer(unittest.TestCase):
    """El puntero en Wayland se enruta a vigia_input con coords absolutas."""

    def setUp(self):
        self.vi = _FakeVigiaInput()
        client._VIGIA_INPUT = self.vi
        client._VI_ABS_MAX = 32767
        client._mon_width = 1920
        client._mon_height = 1080
        client._mapa_abs = None

    def tearDown(self):
        client._VIGIA_INPUT = None
        client._mapa_abs = None

    def test_fraccion_del_panel_tiene_prioridad(self):
        # El panel nuevo manda nx/ny: no depende de screen_info ni del tamaño.
        client._procesar_input({'type': 'mousemove', 'x': 1, 'y': 1,
                                'nx': 0.25, 'ny': 0.75})
        self.assertEqual(self.vi.calls, [('move', round(0.25 * 32767),
                                          round(0.75 * 32767))])

    def test_monitor_derecho_de_dos(self):
        # Se captura el monitor derecho (1920+0) de un escritorio 3840×1080:
        # el centro de la imagen es el 75 % del eje X de uinput.
        client._mapa_abs = ({'left': 1920, 'top': 0, 'width': 1920, 'height': 1080},
                            {'left': 0, 'top': 0, 'width': 3840, 'height': 1080})
        client._procesar_input({'type': 'mousemove', 'nx': 0.5, 'ny': 0.5})
        self.assertEqual(self.vi.calls, [('move', round(0.75 * 32767),
                                          round(0.5 * 32767))])

    def test_mapa_deduce_monitor_por_aspecto(self):
        mons = [{'left': 0, 'top': 0, 'width': 1280, 'height': 1024},
                {'left': 1280, 'top': 0, 'width': 1920, 'height': 1080}]
        client._mon_zona = None
        with patch.object(client.screen_capture, 'wayland_monitors',
                               return_value=mons):
            zona, caja = client._calcular_mapa_abs()
        self.assertEqual(zona, mons[1])
        self.assertEqual(caja, {'left': 0, 'top': 0, 'width': 3200, 'height': 1080})

    def test_un_solo_monitor_sin_mapa(self):
        with patch.object(client.screen_capture, 'wayland_monitors',
                               return_value=[{'left': 0, 'top': 0,
                                              'width': 1920, 'height': 1080}]):
            self.assertIsNone(client._calcular_mapa_abs())

    def test_centro_se_normaliza(self):
        client._procesar_input({'type': 'mousemove', 'x': 960, 'y': 540})
        # 960/1920*32767 = 16383.5 → 16384 ; 540/1080*32767 = 16383.5 → 16384
        self.assertEqual(self.vi.calls, [('move', 16384, 16384)])

    def test_esquina_inferior_derecha_satura_al_max(self):
        client._procesar_input({'type': 'mousemove', 'x': 1920, 'y': 1080})
        self.assertEqual(self.vi.calls, [('move', 32767, 32767)])

    def test_mousedown_mueve_y_pulsa(self):
        client._procesar_input({'type': 'mousedown', 'x': 0, 'y': 0,
                                'button': 'right'})
        self.assertEqual(self.vi.calls,
                         [('move', 0, 0), ('button', 'right', 1)])

    def test_scroll_va_a_vigia_input(self):
        client._procesar_input({'type': 'scroll', 'x': 960, 'y': 540, 'dy': -1})
        self.assertIn(('scroll', -1), self.vi.calls)

    def test_teclado_no_va_a_vigia_input(self):
        # Con un demonio antiguo (sin capacidad 'kb') el teclado sigue por
        # ydotool/xdotool.
        client._VI_TECLADO = False
        client._YDO_CMD = None
        client._XDO_CMD = None
        client._mouse_ctrl = None
        client._kbd_ctrl = None
        client._procesar_input({'type': 'keypress', 'key': 'a'})
        self.assertEqual(self.vi.calls, [])


class TestVigiaInputTeclado(unittest.TestCase):
    """Con un demonio que anuncia 'kb', el teclado va por uinput (sin ydotool)."""

    def setUp(self):
        self.vi = _FakeVigiaInput()
        self._ydo = client._YDO_CMD
        client._VIGIA_INPUT = self.vi
        client._VI_TECLADO = True
        client._YDO_CMD = '/usr/bin/ydotool'   # existe, pero no debe usarse

    def tearDown(self):
        client._VIGIA_INPUT = None
        client._VI_TECLADO = False
        client._YDO_CMD = self._ydo

    def test_keypress_pulsa_y_suelta(self):
        with patch('subprocess.run') as run:
            client._procesar_input({'type': 'keypress', 'key': 'a'})
        # 'a' = KEY_A (30) en códigos de kernel
        self.assertEqual(self.vi.calls, [('key', 30, 1), ('key', 30, 0)])
        run.assert_not_called()

    def test_keydown_y_keyup(self):
        client._procesar_input({'type': 'keydown', 'key': 'ctrl'})
        client._procesar_input({'type': 'keyup', 'key': 'ctrl'})
        self.assertEqual(self.vi.calls, [('key', 29, 1), ('key', 29, 0)])

    def test_keycombo_orden_inverso_al_soltar(self):
        client._procesar_input({'type': 'keycombo', 'combo': 'ctrl+c'})
        self.assertEqual(self.vi.calls,
                         [('key', 29, 1), ('key', 46, 1),
                          ('key', 46, 0), ('key', 29, 0)])

    def test_tecla_desconocida_cae_a_ydotool(self):
        with patch.object(client, '_procesar_input_ydo') as ydo:
            client._procesar_input({'type': 'keypress', 'key': 'f13'})
        self.assertEqual(self.vi.calls, [])
        ydo.assert_called_once()

    def test_demonio_que_arranca_tarde_se_detecta_luego(self):
        # El servicio vigia-input puede arrancar DESPUÉS que el cliente: el
        # saludo se reintenta y el teclado pasa a uinput sin reiniciar nada.
        client._VI_TECLADO = False
        # Último sondeo hace 60 s. Con 0.0 fallaba en un equipo (o VM WSL)
        # recién arrancado: time.monotonic() aún no llegaba a los 30 s.
        client._VI_KB_PROBE = client.time.monotonic() - 60
        self.vi.features = lambda timeout=0.8: {'kb'}
        with patch.object(client, '_ES_WAYLAND', True):
            self.assertTrue(client._vi_teclado_disponible())
            client._procesar_input({'type': 'keypress', 'key': 'enter'})
        self.assertEqual(self.vi.calls, [('key', 28, 1), ('key', 28, 0)])

    def test_caracter_fuera_del_teclado_va_por_ydotool(self):
        # Solo lo que no existe en el teclado español cae a `ydotool type`.
        with patch.object(client, '_procesar_input_ydo') as ydo:
            client._procesar_input({'type': 'type', 'char': '→'})
        self.assertEqual(self.vi.calls, [])
        ydo.assert_called_once()

    def _teclas(self, texto):
        client._procesar_input({'type': 'type', 'char': texto})
        return [(c, s) for _, c, s in self.vi.calls]

    def test_simbolos_teclado_espanol(self):
        casos = {
            '/': [(42, 1), (8, 1), (8, 0), (42, 0)],     # Shift+7
            '-': [(53, 1), (53, 0)],                      # tecla junto a Shift der.
            '(': [(42, 1), (9, 1), (9, 0), (42, 0)],      # Shift+8
            '@': [(100, 1), (3, 1), (3, 0), (100, 0)],    # AltGr+2
            'ñ': [(39, 1), (39, 0)],
            'Ñ': [(42, 1), (39, 1), (39, 0), (42, 0)],
        }
        for ch, esperado in casos.items():
            self.vi.calls.clear()
            self.assertEqual(self._teclas(ch), esperado, ch)

    def test_tilde_con_tecla_muerta(self):
        # á = ´ (tecla muerta, código 40) + a
        self.assertEqual(self._teclas('á'), [(40, 1), (40, 0), (30, 1), (30, 0)])

    def test_keycombo_con_simbolo(self):
        client._procesar_input({'type': 'keycombo', 'combo': 'ctrl+-'})
        self.assertEqual(self.vi.calls, [('key', 29, 1), ('key', 53, 1),
                                         ('key', 53, 0), ('key', 29, 0)])


class TestCacheCapturas(unittest.TestCase):
    """grab_shared reutiliza el último frame para no capturar dos veces."""

    def setUp(self):
        import screen_capture
        self.sc = screen_capture

    def test_reutiliza_frame_reciente(self):
        cap = MagicMock()
        cap.grab.return_value = 'frame'
        self.assertEqual(self.sc.grab_shared(cap, max_age=1.0), 'frame')
        cap.grab.assert_called_once_with(max_age=1.0)

    def test_backend_sin_max_age_no_rompe(self):
        cap = MagicMock()
        cap.grab.side_effect = [TypeError('sin max_age'), 'frame']
        self.assertEqual(self.sc.grab_shared(cap, max_age=1.0), 'frame')
        self.assertEqual(cap.grab.call_args_list, [call(max_age=1.0), call()])

    def test_sin_max_age_captura_siempre(self):
        cap = MagicMock()
        cap.grab.return_value = 'frame'
        self.sc.grab_shared(cap)
        cap.grab.assert_called_once_with()


class TestStreamProfesor(unittest.TestCase):
    """Recepción de la pantalla del profesor como vídeo comprimido."""

    def setUp(self):
        # El hilo descodificador no corre en los tests (no hay PyAV), así que
        # los trozos se quedan en la cola y se pueden inspeccionar.
        self._vaciar(client._cola_stream)
        self._vaciar(client._cola_profesor)
        client._stream_perdido = False

    @staticmethod
    def _vaciar(q):
        while True:
            try:
                q.get_nowait()
            except queue.Empty:
                return

    def test_chunk_se_encola_con_marca_de_clave(self):
        with patch.object(client, '_AV_OK', True):
            client.on_teacher_stream_start({'codec': 'h264', 'w': 1600, 'h': 900})
            client.on_teacher_stream_chunk({'k': 1, 'd': b'abc'})
            client.on_teacher_stream_chunk({'k': 0, 'd': b'de'})
        self.assertEqual(client._cola_stream.get_nowait(), ('start', 'h264'))
        self.assertEqual(client._cola_stream.get_nowait(), ('chunk', b'abc', True))
        self.assertEqual(client._cola_stream.get_nowait(), ('chunk', b'de', False))

    def test_codec_desconocido_cae_a_h264(self):
        with patch.object(client, '_AV_OK', True):
            client.on_teacher_stream_start({'codec': 'av1'})
        self.assertEqual(client._cola_stream.get_nowait(), ('start', 'h264'))

    def test_vp8_se_respeta(self):
        with patch.object(client, '_AV_OK', True):
            client.on_teacher_stream_start({'codec': 'vp8'})
        self.assertEqual(client._cola_stream.get_nowait(), ('start', 'vp8'))

    def test_sin_pyav_se_ignora_el_video(self):
        with patch.object(client, '_AV_OK', False):
            client.on_teacher_stream_start({'codec': 'h264'})
            client.on_teacher_stream_chunk({'k': 1, 'd': b'abc'})
        self.assertTrue(client._cola_stream.empty())

    def test_stop_sin_pyav_cierra_la_ventana(self):
        with patch.object(client, '_AV_OK', False):
            client.on_teacher_stream_stop()
        self.assertEqual(client._cola_profesor.get_nowait(), {'activa': False})

    def test_cola_llena_marca_desincronizado(self):
        # Perder un trozo rompe la cadena de fotogramas diferenciales: hay que
        # esperar al siguiente fotograma clave en vez de pintar basura.
        with patch.object(client, '_AV_OK', True):
            for i in range(client._cola_stream.maxsize + 5):
                client.on_teacher_stream_chunk({'k': 0, 'd': b'x'})
        self.assertTrue(client._stream_perdido)
        self.assertEqual(client._cola_stream.qsize(), client._cola_stream.maxsize)

    def test_fotograma_viejo_se_descarta(self):
        # _cola_profesor tiene hueco para 2: siempre gana el más reciente.
        for i in range(6):
            client._poner_profesor({'activa': True, 'n': i})
        restantes = []
        while not client._cola_profesor.empty():
            restantes.append(client._cola_profesor.get_nowait()['n'])
        self.assertEqual(restantes, [4, 5])


class TestVentanaProfesorEncima(unittest.TestCase):
    """El profesor decide si su pantalla compartida tapa las ventanas del alumno."""

    def setUp(self):
        self._antes = client._prof_encima
        self.addCleanup(setattr, client, '_prof_encima', self._antes)

    def _ventana(self):
        v = object.__new__(client._VentanaProfesor)
        v.top = MagicMock()
        v.encima = None
        return v

    def test_por_defecto_no_se_fija(self):
        import ast
        with open(client.__file__, encoding='utf-8') as f:
            arbol = ast.parse(f.read())
        valores = [n.value.value for n in arbol.body if isinstance(n, ast.Assign)
                   and any(getattr(t, 'id', '') == '_prof_encima' for t in n.targets)]
        self.assertEqual(valores, [False])

    def test_ajuste_del_aula_llega_al_alumno(self):
        client.on_class_settings({'teacher_on_top': True})
        self.assertTrue(client._prof_encima)
        client.on_class_settings({'teacher_on_top': 'si'})  # inválido: se ignora
        self.assertTrue(client._prof_encima)
        client.on_class_settings({'teacher_on_top': False})
        self.assertFalse(client._prof_encima)

    def test_cambia_topmost_solo_cuando_hace_falta(self):
        v = self._ventana()
        v.fijar_encima(False)
        v.top.attributes.assert_called_once_with('-topmost', False)
        v.fijar_encima(False)
        v.top.attributes.assert_called_once()
        v.fijar_encima(True)
        v.top.attributes.assert_called_with('-topmost', True)
        v.top.lift.assert_called_once()


class _TextoFalso:
    """tk.Text mínimo: guarda el texto insertado (sin Tk)."""
    def __init__(self): self.contenido = ''
    def index(self, _pos):
        lineas = self.contenido.split('\n')
        return f'{len(lineas)}.{len(lineas[-1])}'
    def insert(self, _pos, s, *tags):
        self.contenido += s
        self.tags = getattr(self, 'tags', []) + [(s, tags[0] if tags else ())]
    def tag_configure(self, *a, **k): pass
    def tag_raise(self, *a): pass
    def tag_bind(self, *a, **k): pass
    def winfo_rgb(self, _c): return (0, 0, 0)
    def config(self, **k): pass


class TestMensajeTabulaciones(unittest.TestCase):
    """Las tabulaciones del mensaje del profesor llegan al alumno."""

    def _render(self, html):
        t = _TextoFalso()
        client._render_html_mensaje(t, html)
        return t.contenido

    def test_tab_protegida_por_el_compositor(self):
        html = ('<div>Nombre<span style="white-space:pre">\t</span>Nota</div>'
                '<div><span style="white-space: pre;">\t</span>sangrado</div>')
        self.assertEqual(self._render(html), 'Nombre\tNota\n\tsangrado\n')

    def test_tab_suelta_no_se_convierte_en_espacio(self):
        self.assertEqual(self._render('<p>a\tb</p>'), 'a\tb\n')
        self.assertEqual(self._render('<p>\tc</p>'), '\tc\n')

    def test_bloque_de_consola_conserva_formato(self):
        t = _TextoFalso()
        client._render_html_mensaje(t, '<p>Ejecuta:</p><pre><code>ls -la\n\tcd /tmp</code></pre>', prefijo='m1_')
        self.assertEqual(t.contenido, 'Ejecuta:\nls -la\n\tcd /tmp\n')
        tags_ls = next(tg for s, tg in t.tags if 'ls -la' in s)
        self.assertIn('vigia_consola', tags_ls)
        self.assertTrue(tags_ls[0].startswith('m1_'))   # tags propios de cada mensaje

    def test_secuencia_descarta_movimientos_viejos(self):
        hechos = []
        with patch.object(client, '_procesar_input', side_effect=hechos.append):
            client._input_ultimo_q = -1
            for ev in ({'type': 'mousedown', 'q': 5}, {'type': 'mousemove', 'q': 4},
                       {'type': 'mousemove', 'q': 6}, {'type': 'mousemove', 'q': 3}):
                client._input_q.put(ev)
            import threading as _th
            _th.Thread(target=client._input_worker, daemon=True).start()
            for _ in range(100):
                if len(hechos) >= 2: break
                time.sleep(0.01)
        self.assertEqual([h['q'] for h in hechos], [5, 6])

    def test_espacios_del_html_siguen_colapsando(self):
        self.assertEqual(self._render('<p>\n   hola\n   mundo  </p>'), 'hola mundo \n')

    def test_compositor_protege_tabs(self):
        with open(os.path.join(os.path.dirname(__file__), 'templates', 'dashboard.html'),
                  encoding='utf-8') as f:
            html = f.read()
        self.assertIn('<span style="white-space:pre">\\t</span>', html)
        self.assertIn("_protegerTabs(document.getElementById('compose-body'))", html)


class TestScreenCaptureSession(unittest.TestCase):
    """Detección de tipo de sesión en screen_capture (Wayland vs X11)."""

    def setUp(self):
        import screen_capture
        import desktop_session
        self.sc = screen_capture
        runtime = tempfile.TemporaryDirectory()
        self.addCleanup(runtime.cleanup)
        self.runtime = runtime.name
        for mocked in (patch.object(desktop_session, 'manager_environment', return_value={}),
                       patch.object(desktop_session, 'desktop_environments', return_value=[])):
            mocked.start()
            self.addCleanup(mocked.stop)

    def _wayland_socket(self):
        sock = socket.socket(socket.AF_UNIX)
        sock.bind(os.path.join(self.runtime, 'wayland-0'))
        self.addCleanup(sock.close)

    def _with_env(self, env):
        return patch.dict(os.environ, {'XDG_RUNTIME_DIR': self.runtime, **env}, clear=True)

    def test_wayland_por_wayland_display(self):
        self._wayland_socket()
        with self._with_env({'WAYLAND_DISPLAY': 'wayland-0'}):
            self.assertEqual(self.sc.session_type(), 'wayland')
            self.assertTrue(self.sc.is_wayland())

    def test_wayland_por_xdg_session_type(self):
        self._wayland_socket()
        with self._with_env({'XDG_SESSION_TYPE': 'wayland', 'DISPLAY': ':0'}):
            self.assertEqual(self.sc.session_type(), 'wayland')

    def test_x11(self):
        with self._with_env({'XDG_SESSION_TYPE': 'x11', 'DISPLAY': ':0'}):
            self.assertEqual(self.sc.session_type(), 'x11')
            self.assertFalse(self.sc.is_wayland())

    def test_sin_entorno_grafico(self):
        # Runtime temporal vacío: no usar la sesión de la máquina de pruebas.
        with self._with_env({}):
            self.assertEqual(self.sc.session_type(), 'unknown')

    def test_wayland_por_socket_sin_wayland_display(self):
        # Caso real que rompía a los alumnos: lanzado SIN WAYLAND_DISPLAY pero
        # con DISPLAY=:0 (XWayland). El sondeo del socket debe detectar Wayland
        # y fijar WAYLAND_DISPLAY para los procesos hijos (spectacle/ydotool).
        self._wayland_socket()
        with self._with_env({'DISPLAY': ':0'}):
            self.assertEqual(self.sc.session_type(), 'wayland')
            self.assertEqual(os.environ.get('WAYLAND_DISPLAY'), 'wayland-0')

    def test_orden_herramientas_kde(self):
        with self._with_env({'XDG_CURRENT_DESKTOP': 'KDE'}):
            self.assertEqual(self.sc._cli_tool_order()[0], 'spectacle')

    def test_orden_herramientas_gnome(self):
        with self._with_env({'XDG_CURRENT_DESKTOP': 'GNOME'}):
            self.assertEqual(self.sc._cli_tool_order()[0], 'gnome-screenshot')


# ── Punto de entrada ──────────────────────────────────────────────────────────

if __name__ == '__main__':
    print("=" * 60)
    print("VIGIA — Test de control remoto (ratón + teclado)")
    print("=" * 60)
    loader = unittest.TestLoader()
    suite  = unittest.TestSuite()
    for cls in (TestKeyMaps, TestProcesarInput, TestInputQueue,
                TestCoordenadas, TestDataChannelRouting,
                TestProcesarInputYdotool, TestVigiaInputPointer,
                TestVigiaInputTeclado, TestCacheCapturas, TestStreamProfesor,
                TestVentanaProfesorEncima, TestMensajeTabulaciones,
                TestScreenCaptureSession):
        suite.addTests(loader.loadTestsFromTestCase(cls))
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
