#!/usr/bin/env python3
"""
VIGIA - Cliente del Alumno (v1.6)
Captura la pantalla y la envía al servidor del profesor.
Uso: python client.py [ip_servidor] [puerto]
"""

import sys
import os
import io
import re
import json

# El mismo ejecutable es el servicio de administrador (vigia_agente.py). Antes
# que nada: el resto de este archivo es de la sesión del alumno.
if __name__ == '__main__' and any(a.startswith('--agente') for a in sys.argv[1:]):
    import vigia_agente
    vigia_agente.main(sys.argv[1:])
    sys.exit(0)

# ---------------------------------------------------------------------------
# Windows: ejecutar SIEMPRE sin ventana de consola visible.
# Paso 1: Desconectar la consola heredada (FreeConsole) inmediatamente.
# Paso 2: Si se lanzó con python.exe (no pythonw ni .exe frozen),
#          re-lanzar con pythonw.exe mediante un .vbs para cero destello.
# Paso 3: Redirigir stdout/stderr a log (son None sin consola).
# ---------------------------------------------------------------------------
if sys.platform == 'win32' and __name__ == '__main__':
    import ctypes as _ct
    # Paso 1: OCULTAR la ventana de consola inmediatamente (antes de cualquier otra cosa).
    # GetConsoleWindow + ShowWindow(SW_HIDE) cierra visualmente la ventana al instante,
    # incluso si FreeConsole no la cierra (p.ej. si fue creada por el shell de Windows).
    try:
        _hwnd = _ct.windll.kernel32.GetConsoleWindow()
        if _hwnd:
            _ct.windll.user32.ShowWindow(_hwnd, 0)  # SW_HIDE = 0
    except Exception:
        pass
    # Paso 2: desconectar la consola del proceso
    try:
        _ct.windll.kernel32.FreeConsole()
    except Exception:
        pass
    # Paso 3: si nos lanzaron con python.exe, re-lanzar con pythonw (sin consola)
    _exe = os.path.basename(sys.executable).lower()
    if _exe in ('python.exe', 'python3.exe') and not os.environ.get('VIGIA_NO_RELAUNCH'):
        _pythonw = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe')
        if os.path.isfile(_pythonw):
            import subprocess as _sp, tempfile
            _vbs = os.path.join(tempfile.gettempdir(), 'vigia_client_launch.vbs')
            _args = [os.path.abspath(sys.argv[0])] + sys.argv[1:]
            _cmd = f'"{_pythonw}" ' + ' '.join(f'"{a}"' for a in _args)
            with open(_vbs, 'w') as _f:
                # En un literal VBScript las comillas van dobladas; sin esto wscript
                # mostraba «Se esperaba un final de instrucción» y no arrancaba nada.
                _f.write('CreateObject("WScript.Shell").Run "%s", 0, False\n'
                         % _cmd.replace('"', '""'))
            os.startfile(_vbs)
            sys.exit(0)
    # Paso 4: instancia unica por sesion. El cliente arranca solo al encender
    # el equipo (clave Run de HKLM que crea el instalador); si ademas alguien
    # lo lanza a mano desde el menu de inicio no debe haber dos procesos
    # capturando y registrandose en el servidor. Solo al ejecutar el cliente:
    # importarlo (tests) no debe abortar porque haya un cliente en marcha.
    if __name__ == '__main__':
        try:
            _CreateMutexW = _ct.windll.kernel32.CreateMutexW
            _CreateMutexW.restype = _ct.c_void_p
            _CreateMutexW.argtypes = [_ct.c_void_p, _ct.c_bool, _ct.c_wchar_p]
            _mutex = _CreateMutexW(None, False, 'Local\\VIGIA_Cliente')
            if _ct.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
                sys.exit(0)  # SystemExit no lo captura el except de abajo
        except Exception:
            pass
    # Paso 5: redirigir stdout/stderr a log
    _log_dir = os.path.join(os.environ.get('APPDATA', os.path.expanduser('~')), 'vigia')
    os.makedirs(_log_dir, exist_ok=True)
    _log_file = open(os.path.join(_log_dir, 'client.log'), 'a', encoding='utf-8', errors='replace')
    if sys.stdout is None:
        sys.stdout = _log_file
    if sys.stderr is None:
        sys.stderr = _log_file

# Forzar salida UTF-8 en Windows (cp1252 no soporta emojis/símbolos Unicode)
if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
import time
import socket
import threading
import queue
import base64
import shutil
import subprocess
import ctypes
import ctypes.util
import platform_utils
import screen_capture
import vigia_terminal
from streaming import PRESETS, normalize_config, fit_size, FrameWindow, profile_encoder

_stream_cfg = dict(PRESETS['balanced'])

# ── Importaciones ────────────────────────────────────────────────────────────

def _pip_disponible():
    _kw = {'creationflags': subprocess.CREATE_NO_WINDOW} if platform_utils.IS_WINDOWS else {}
    try:
        if subprocess.run([sys.executable, '-m', 'pip', '--version'],
                          capture_output=True, timeout=2, **_kw).returncode == 0:
            return [sys.executable, '-m', 'pip']
    except Exception: pass
    if shutil.which('pip3'): return ['pip3']
    if shutil.which('pip'): return ['pip']
    return None

def _instalar(paquete):
    print(f"  [VIGIA] Instalando {paquete}...")
    import importlib
    pip_cmd = _pip_disponible()
    if not pip_cmd:
        if platform_utils.IS_LINUX:
            os.system('sudo apt-get update -qq 2>/dev/null && sudo apt-get install -y python3-pip -qq 2>/dev/null')
        pip_cmd = _pip_disponible()
    if pip_cmd:
        _kw = {'creationflags': subprocess.CREATE_NO_WINDOW} if platform_utils.IS_WINDOWS else {}
        try:
            res = subprocess.run(pip_cmd + ['install', '--user', '--break-system-packages', '-q'] + paquete.split(), timeout=60, **_kw)
            if res.returncode == 0:
                importlib.invalidate_caches()
                return True
        except Exception: pass
    importlib.invalidate_caches()
    return False

# Cargar dependencias
try:
    import socketio as sio_module
except ImportError:
    _instalar("python-socketio[client] websocket-client")
    import socketio as sio_module

try:
    import mss
except ImportError:
    _instalar("mss")
    try:
        import mss
    except ImportError:
        # En Wayland (Kubuntu 25.10+/26.04) la captura usa spectacle/grim,
        # así que mss no es imprescindible para arrancar.
        mss = None
        print("  [!] mss no disponible — se usará captura Wayland si existe.")

try:
    from PIL import Image
except ImportError:
    # Pillow es una librería NATIVA: en Linux SIEMPRE por apt (un wheel pip
    # para otro Python falla con "No matching distribution found for Pillow").
    if platform_utils.IS_LINUX:
        os.system('sudo apt-get install -y python3-pil python3-pil.imagetk -qq 2>/dev/null')
    else:
        _instalar("Pillow")
    from PIL import Image

try:
    import tkinter as tk
    TK_OK = True
except Exception:
    TK_OK = False

if TK_OK:
    try:
        from PIL import ImageTk
        IMGTK_OK = True
    except ImportError:
        print("  [*] Falta ImageTk (PIL). Intentando instalar dependencias de sistema...")
        if platform_utils.IS_LINUX:
            os.system('sudo apt-get update -qq 2>/dev/null && sudo apt-get install -y python3-pil.imagetk -qq 2>/dev/null')
        try:
            from PIL import ImageTk
            IMGTK_OK = True
        except ImportError:
            if platform_utils.IS_LINUX:
                # En Linux NO reinstalar Pillow con pip (librería nativa: solo apt).
                print("  [!] ImageTk no disponible. Instala: sudo apt install python3-pil.imagetk")
                IMGTK_OK = False
            else:
                print("  [*] No se pudo cargar ImageTk. Reinstalando Pillow...")
                _instalar("--force-reinstall Pillow")
                try:
                    # Forzar relectura de PIL
                    for _k in list(sys.modules.keys()):
                        if _k == 'PIL' or _k.startswith('PIL.'): del sys.modules[_k]
                    from PIL import Image, ImageTk
                    IMGTK_OK = True
                except ImportError:
                    print("  [!] Error crítico: No se pudo cargar ImageTk.")
                    IMGTK_OK = False
else:
    ImageTk = None; IMGTK_OK = False

# ── WebRTC con aiortc (opcional, instalado via apt en instalar_cliente.sh) ───
WEBRTC_OK = False
WEBRTC_H264 = False   # True si se pudo preferir H.264 (x264) sobre VP8
try:
    import asyncio, fractions
    import numpy as np
    from concurrent.futures import ThreadPoolExecutor
    from aiortc import RTCPeerConnection, RTCSessionDescription, VideoStreamTrack, RTCConfiguration
    import av
    WEBRTC_OK = True
    print("  [✓] aiortc disponible — WebRTC habilitado.")
    # aiortc capa el encoder a 1.5 Mbps (MAX_BITRATE): a 1080p la imagen sale
    # borrosa y el control de tasa hunde los fps. Se elevan los topes al rango
    # que usa RustDesk en LAN; el REMB del navegador sigue autorregulando el
    # bitrate real según el ancho de banda disponible.
    # OJO: en aiortc ≥1.x el encoder VP8 vive en `aiortc.codecs.vpx`
    # (`aiortc.codecs.vp8` NO existe y el parche se perdía en silencio: el vídeo
    # seguía capado a 1.5 Mbps). Se prueban ambos nombres.
    import importlib
    _patched = []
    for _codec_mod in ('vpx', 'vp8', 'h264'):
        try:
            _cm = importlib.import_module(f'aiortc.codecs.{_codec_mod}')
        except Exception:
            continue
        if not hasattr(_cm, 'MAX_BITRATE'):
            continue
        _cm.DEFAULT_BITRATE = 3_000_000
        _cm.MIN_BITRATE     = 500_000
        _cm.MAX_BITRATE     = 8_000_000
        _patched.append(_codec_mod)
    if _patched:
        print(f"  [✓] Bitrate WebRTC adaptable por perfil ({', '.join(_patched)}).")
    else:
        print("  [!] No se pudo elevar el tope de bitrate de aiortc "
              "(la imagen puede verse borrosa a 1080p).")

    # libvpx en tiempo real es de un solo hilo salvo que se le diga lo
    # contrario: aiortc reparte hilos con `number_of_threads()`, que en un PC de
    # aula de 4 núcleos deja el encoder VP8 de 1080p con SOLO 2 hilos (~15 fps).
    # Se sustituye por un reparto que usa todos los núcleos disponibles (libvpx
    # admite hasta 8 y no rinde más allá), sin tocar el resto del encoder.
    try:
        _vpx = importlib.import_module('aiortc.codecs.vpx')

        def _vigia_threads(pixels, cpus):
            if pixels > 1280 * 720:
                return max(1, min(8, cpus))
            if pixels > 640 * 480:
                return max(1, min(4, cpus))
            return max(1, min(2, cpus))

        if hasattr(_vpx, 'number_of_threads'):
            _vpx.number_of_threads = _vigia_threads
            import multiprocessing as _mp
            print(f"  [✓] Encoder VP8 multihilo ({_mp.cpu_count()} núcleos).")
    except Exception:
        pass

    def _crf_para(bitrate):
        """Calidad constante de x264 según el perfil (menos = más nítido)."""
        if bitrate >= 6_000_000:
            return 18        # Calidad
        if bitrate >= 2_500_000:
            return 23        # Equilibrado
        return 25            # Ligero

    def _tope_video(encoder):
        """Tope de bitrate: REMB del navegador, pero nunca < ½ del perfil.

        Chrome arranca el REMB bajo (~300 kbps) y solo lo sube si hay tráfico;
        con la pantalla quieta casi no lo hay, así que se quedaba bajo y el
        siguiente cambio salía borroso. En el aula la red sobra: el suelo evita
        ese falso límite y el REMB sigue recortando hasta la mitad si hay
        congestión de verdad.
        """
        return max(encoder.target_bitrate, _stream_cfg['webrtc_bitrate'] // 2)

    class _Recreacion:
        """Decide cuándo rehacer el códec (tamaño, fps, perfil o tope ×1.5).

        aiortc lo rehacía cada vez que el REMB variaba >10 % —varias veces por
        minuto—: cada vez, fotograma clave completo con el control de tasa
        desde cero = imagen borrosa que se quedaba en las zonas quietas.
        """
        _FACTOR, _SEG = 1.5, 5.0

        def __init__(self):
            self.clave = self.tope = None
            self.creado = 0.0

        def hace_falta(self, codec, clave, tope):
            if codec is None or clave != self.clave:
                return True
            cambio = max(tope, self.tope) / max(1, min(tope, self.tope))
            return (cambio >= self._FACTOR
                    and time.monotonic() - self.creado >= self._SEG)

        def hecho(self, clave, tope):
            self.clave, self.tope, self.creado = clave, tope, time.monotonic()

    import aiortc.codecs as _codecs
    _Vp8Base = _codecs.Vp8Encoder
    try:
        _vpx_mod = importlib.import_module('aiortc.codecs.vpx')
        if not hasattr(_vpx_mod, 'CodecContext'):
            raise ImportError('VP8 de aiortc antiguo (cffi)')

        class _Vp8EncoderNitido(_Vp8Base):
            """VP8 (aiortc ≥1.10, sobre PyAV) apto para texto de pantalla.

            El original: CBR estricto, se rehace con cada cambio de REMB y
            activa el filtro de ruido (noise-sensitivity=4), que difumina el
            texto fino. Aquí: calidad constrained (crf + tope), sin filtro de
            ruido, modo contenido de pantalla y recreación con histéresis.
            """

            def encode(self, frame, force_keyframe=False, config=None):
                if frame.format.name != 'yuv420p':
                    frame = frame.reformat(format='yuv420p')
                if not hasattr(self, '_vigia_rec'):
                    self._vigia_rec = _Recreacion()
                tope = _tope_video(self)
                clave = (frame.width, frame.height, _stream_cfg['webrtc_bitrate'])
                if self._vigia_rec.hace_falta(self.codec, clave, tope):
                    c = av.CodecContext.create('libvpx', 'w')
                    c.width, c.height = frame.width, frame.height
                    c.bit_rate = tope
                    c.pix_fmt = 'yuv420p'
                    c.gop_size = 3000
                    c.qmin, c.qmax = 2, 50
                    c.options = {
                        'crf': str(_crf_para(_stream_cfg['webrtc_bitrate']) // 2),
                        'maxrate': str(tope), 'bufsize': str(tope * 2),
                        'cpu-used': '-6', 'deadline': 'realtime',
                        'lag-in-frames': '0', 'noise-sensitivity': '0',
                        'screen-content-mode': '1', 'partitions': '0',
                        'static-thresh': '0', 'undershoot-pct': '100',
                        'overshoot-pct': '50',
                    }
                    c.thread_count = _vpx_mod.number_of_threads(
                        frame.width * frame.height, os.cpu_count() or 1)
                    self.codec = c
                    self._vigia_rec.hecho(clave, tope)
                frame.pict_type = (av.video.frame.PictureType.I if force_keyframe
                                   else av.video.frame.PictureType.NONE)
                data = b''.join(bytes(p) for p in self.codec.encode(frame))
                if config is None:
                    payloads = self._packetize(data, self.picture_id)
                else:           # aiortc nuevo: el tamaño del paquete lo da él
                    payloads = self._packetize(
                        data, max_payload_size=config.max_payload_size,
                        picture_id=self.picture_id)
                ts = _vpx_mod.convert_timebase(frame.pts, frame.time_base,
                                               _vpx_mod.VIDEO_TIME_BASE)
                self.picture_id = (self.picture_id + 1) % (1 << 15)
                return payloads, ts

        _Vp8Base = _Vp8EncoderNitido
    except Exception:
        pass
    _codecs.Vp8Encoder = profile_encoder(
        _Vp8Base, lambda: _stream_cfg['webrtc_bitrate'])

    # ── H.264 en vez de VP8 ──────────────────────────────────────────────────
    # x264 con preset ultrafast + tune zerolatency codifica 1080p de escritorio
    # en ~3 ms/frame; libvpx-VP8 en tiempo real necesita ~9 ms con los mismos
    # hilos (medido). aiortc, sin embargo: (a) deja que el navegador imponga el
    # orden de códecs —y Chrome pone VP8 primero—, y (b) crea el x264 SIN
    # preset, es decir con «medium», que es de codificación offline.
    # Aquí se corrigen las dos cosas, pero solo si libx264 existe de verdad en
    # el libavcodec del equipo: si no, se sigue con VP8 (nunca vídeo negro).
    try:
        import aiortc.codecs as _codecs
        from aiortc.codecs.h264 import H264Encoder as _H264Base
        av.CodecContext.create('libx264', 'w')   # lanza si no está compilado

        class _H264EncoderRapido(_H264Base):
            """H264Encoder de aiortc con calidad constante y multihilo.

            Por qué no se usa el _encode_frame de aiortc (la imagen se ponía
            borrosa «a ratos» en TODOS los perfiles):
              1. Recreaba x264 cada vez que el REMB del navegador variaba más
                 de un 10 % (varias veces por minuto). Cada recreación es un
                 fotograma clave completo con el control de tasa desde cero:
                 sale borroso y, como las zonas quietas se codifican como
                 «skip», esa borrosidad se quedaba hasta que la zona cambiaba.
              2. Tasa media (ABR): un cambio grande de pantalla (scroll, abrir
                 una ventana) no cabía en el presupuesto de UN frame y salía
                 borroso; la pantalla quieta ya no lo refinaba.
            Aquí: CRF (calidad constante) con tope VBV = bitrate del perfil /
            REMB, y el códec solo se recrea si cambian tamaño/fps o el tope
            varía de verdad (×1.5, como mucho cada 5 s).
            """
            def _crear_codec(self, frame, tope):
                c = av.CodecContext.create('libx264', 'w')
                c.width, c.height = frame.width, frame.height
                c.pix_fmt = 'yuv420p'
                c.framerate = fractions.Fraction(_stream_cfg['webrtc_fps'], 1)
                # Conservar el reloj real también dentro de x264: una
                # base de 1/fps redondea dos frames cercanos al mismo PTS.
                c.time_base = fractions.Fraction(1, 90000)
                c.thread_count = max(1, min(8, os.cpu_count() or 1))
                # Sin 'level': x264 elige el que corresponda a la
                # resolución (el 3.1 fijo de aiortc se queda corto a 1080p).
                # bufsize = 2 s de tope: un cambio de pantalla completo cabe
                # en UN frame nítido (~3 Mbit: ~3 ms en gigabit, ~30 ms en
                # 100 Mbps). Con ½ s el frame del cambio salía muy borroso y
                # tardaba 5-10 frames en afinarse (medido).
                c.options = {'preset': 'ultrafast', 'tune': 'zerolatency',
                             'crf': str(_crf_para(_stream_cfg['webrtc_bitrate'])),
                             'maxrate': str(int(tope)),
                             'bufsize': str(int(tope * 2))}
                c.profile = 'Baseline'
                self.codec = c
                self.codec_buffering = False

            def _encode_frame(self, frame, force_keyframe, **_nuevo):
                # aiortc nuevo pasa también target_bitrate; el tope ya lo da
                # self.target_bitrate (profile_encoder).
                if not hasattr(self, '_vigia_rec'):
                    self._vigia_rec = _Recreacion()
                tope = _tope_video(self)
                clave = (frame.width, frame.height, _stream_cfg['webrtc_fps'],
                         _stream_cfg['webrtc_bitrate'])
                if self._vigia_rec.hace_falta(self.codec, clave, tope):
                    self._crear_codec(frame, tope)
                    self._vigia_rec.hecho(clave, tope)
                frame.pict_type = (av.video.frame.PictureType.I if force_keyframe
                                   else av.video.frame.PictureType.NONE)
                data = b''.join(bytes(p) for p in self.codec.encode(frame))
                if data:
                    yield from self._split_bitstream(data)

        _codecs.H264Encoder = profile_encoder(
            _H264EncoderRapido, lambda: _stream_cfg['webrtc_bitrate'])
        WEBRTC_H264 = True
        print("  [✓] Encoder H.264 (x264 ultrafast) preferido sobre VP8.")
    except Exception as _e:
        print(f"  [*] H.264 no disponible ({_e}); se usará VP8.")
except ImportError:
    print("  [!] aiortc no instalado — usando fallback JPEG.")

# ── Descodificador de la pantalla del profesor (vídeo comprimido) ────────────
# El panel del profesor codifica su pantalla UNA vez con WebCodecs (H.264/VP8)
# y el servidor reparte los trozos. Aquí se descodifican con PyAV (el mismo
# libavcodec que ya usa aiortc), que es C y va sobrado: un fotograma 1600p
# cuesta ~3 ms frente a los ~150-250 KB de JPEG por fotograma que llegaban
# antes por la red para CADA alumno.
try:
    import av as _av
    _AV_OK = True
except Exception:
    _av = None
    _AV_OK = False

# ── Control remoto (Pynput + Xdotool en X11, ydotool en Wayland) ──────────────
_mouse_ctrl = None
_kbd_ctrl   = None
_PBtn       = None
_XDO_CMD    = shutil.which('xdotool') if platform_utils.IS_LINUX else None
_YDO_CMD    = None   # ydotool (Wayland) — se detecta en _init_input
_YDO_TYPE_ARGS = []  # flags extra para `ydotool type` (p.ej. --key-delay 0)
_ydo_env    = None   # entorno con YDOTOOL_SOCKET resuelto
_xdo_env    = None   # entorno precalculado para xdotool (evita copiar os.environ en cada evento)
_mon_left   = 0      # offset X del monitor capturado en el espacio virtual X11
_mon_top    = 0      # offset Y del monitor capturado en el espacio virtual X11
_mon_width  = 1920   # ancho del monitor capturado (para normalizar coords abs)
_mon_height = 1080   # alto  del monitor capturado (para normalizar coords abs)
_mon_valido = False  # True cuando la geometría viene de una captura real
_mon_zona   = None   # zona LÓGICA del monitor capturado (portal), si se conoce
_mapa_abs   = None   # (zona, escritorio) para el ratón absoluto de uinput
_mapa_abs_ts = 0.0

# Inyección de input absoluto en Wayland vía demonio uinput root (vigia_input).
# Resuelve el bug del ratón pegado en la esquina (ydotool no tiene eje absoluto).
_VIGIA_INPUT = None
_VI_ABS_MAX  = 32767
_VI_TECLADO  = False   # True si el demonio acepta teclas (evita ydotool por tecla)
_VI_KB_PROBE = 0.0     # último saludo al demonio buscando soporte de teclado
_ES_WAYLAND  = False   # se resuelve en _init_input()

# ── Pizarra overlay (subproceso GTK+Cairo) ────────────────────────────────────
_overlay_proc = None   # subprocess.Popen del proceso vigia_overlay.py

def _send_overlay_cmd(cmd: dict):
    """Envía un comando JSON al subproceso de la pizarra vía stdin."""
    global _overlay_proc
    if _overlay_proc is None or _overlay_proc.poll() is not None:
        return
    try:
        _overlay_proc.stdin.write(json.dumps(cmd) + '\n')
        _overlay_proc.stdin.flush()
    except Exception:
        _overlay_proc = None

def _start_overlay_proc() -> bool:
    """Inicia vigia_overlay.py si no está ya corriendo. Retorna True si OK."""
    global _overlay_proc
    if _overlay_proc and _overlay_proc.poll() is None:
        return True
    if _ES_WAYLAND and _mon_zona:
        # Zona LÓGICA del monitor compartido (portal): la del vídeo va en
        # píxeles físicos y con escalado HiDPI la ventana se salía de la pantalla.
        mon = _mon_zona
    else:
        mon = screen_capture.get_monitor_geometry()
    l = mon.get('left', 0); t = mon.get('top', 0)
    w = mon['width'];       h = mon['height']
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'vigia_overlay.py')
    if not os.path.exists(script):
        print(f"  [!] vigia_overlay.py no encontrado en {script}")
        return False
    env = dict(os.environ)
    if platform_utils.IS_LINUX:
        env.setdefault('DISPLAY', ':0')
    if platform_utils.IS_WINDOWS:
        # En Windows no se usa el overlay GTK; se usa _VentanaPizarra tkinter inline
        print("  [*] Overlay GTK no disponible en Windows; usando pizarra tkinter.")
        return False
    try:
        _overlay_proc = subprocess.Popen(
            [sys.executable, script, str(l), str(t), str(w), str(h)],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=open(platform_utils.get_temp_path('vigia_pizarra.log'), 'w'),
            text=True,
            env=env,
        )
        print(f"  [✓] Pizarra GTK iniciada (pid {_overlay_proc.pid}).")
        return True
    except Exception as e:
        print(f"  [!] No se pudo iniciar pizarra: {e}")
        return False

def _stop_overlay_proc():
    """Cierra el subproceso de la pizarra si está corriendo."""
    global _overlay_proc
    if _overlay_proc and _overlay_proc.poll() is None:
        try:
            _overlay_proc.stdin.close()
        except Exception:
            pass
    _overlay_proc = None
# ─────────────────────────────────────────────────────────────────────────────

def _xdo_sync(*args):
    """Ejecuta xdotool de forma síncrona (bloqueante). Usar solo desde el hilo de entrada."""
    try:
        subprocess.run([_XDO_CMD] + [str(a) for a in args],
                       env=_xdo_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=2)
    except Exception as e:
        print(f"  [!] xdotool {args}: {e}")

def _ydo_sync(*args):
    """Ejecuta ydotool de forma síncrona. Usar solo desde el hilo de entrada."""
    global _ydo_env
    # Re-resolver el socket si aún no se encontró o desapareció: ydotoold
    # puede arrancar DESPUÉS que el cliente (carrera en el login de sesión).
    sock = (_ydo_env or {}).get('YDOTOOL_SOCKET')
    if not sock or not os.path.exists(sock):
        _ydo_env = _ydo_resolver_socket()
    try:
        subprocess.run([_YDO_CMD] + [str(a) for a in args],
                       env=_ydo_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=2)
    except Exception as e:
        print(f"  [!] ydotool {args}: {e}")

def _detectar_ydo_type_args():
    """Añade `--key-delay 0` a `ydotool type` si esa versión lo admite.

    Por defecto ydotool espera ~12-20 ms ENTRE cada tecla: escribir «hola» por
    control remoto costaba casi 100 ms de más. Se prueba con una cadena vacía
    (no escribe nada) y solo se usa el flag si el comando termina bien.
    """
    global _YDO_TYPE_ARGS
    try:
        r = subprocess.run([_YDO_CMD, 'type', '--key-delay', '0', '--', ''],
                           env=_ydo_env, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=3)
        if r.returncode == 0:
            _YDO_TYPE_ARGS = ['--key-delay', '0']
    except Exception:
        pass

def _ydo_resolver_socket():
    """Devuelve un entorno con YDOTOOL_SOCKET apuntando al socket de ydotoold."""
    env = dict(os.environ)
    if 'YDOTOOL_SOCKET' not in env:
        candidatos = [
            '/run/ydotoold/socket',                      # vigia-ydotoold.service (root)
            f"/run/user/{os.getuid()}/.ydotool_socket",  # ydotoold de usuario
            '/tmp/.ydotool_socket',                      # ydotoold lanzado a mano
        ]
        for cand in candidatos:
            if os.path.exists(cand):
                env['YDOTOOL_SOCKET'] = cand
                break
    return env

def _init_input():
    global _mouse_ctrl, _kbd_ctrl, _PBtn, _XDO_CMD, _xdo_env, _YDO_CMD, _ydo_env
    global _ES_WAYLAND
    _ES_WAYLAND = platform_utils.IS_LINUX and screen_capture.is_wayland()
    # 1. pynput
    try:
        from pynput.mouse import Controller as MouseController, Button
        from pynput.keyboard import Controller as KbdController
        _mouse_ctrl = MouseController()
        _kbd_ctrl = KbdController()
        _PBtn = Button
        print("  [✓] pynput inicializado.")
    except Exception as e:
        print(f"  [!] pynput no disponible: {e}")
        import traceback; traceback.print_exc()

    # 2. xdotool (solo Linux)
    if platform_utils.IS_LINUX:
        if not _XDO_CMD:
            _XDO_CMD = shutil.which('xdotool')
        if not _XDO_CMD and os.path.exists('/usr/bin/xdotool'):
            _XDO_CMD = '/usr/bin/xdotool'

    if _XDO_CMD:
        print(f"  [✓] xdotool detectado en {_XDO_CMD}.")
    else:
        print("  [!] xdotool no detectado — pynput manejará todo el control remoto.")

    # 3. ydotool (Wayland): xdotool/pynput solo inyectan en XWayland, no en el
    #    escritorio Wayland real. ydotool usa uinput y funciona en ambos.
    if platform_utils.IS_LINUX and screen_capture.is_wayland():
        _YDO_CMD = shutil.which('ydotool')
        if _YDO_CMD:
            _ydo_env = _ydo_resolver_socket()
            _detectar_ydo_type_args()
            print(f"  [✓] Sesión Wayland: control remoto vía ydotool ({_YDO_CMD}).")
        else:
            print("  [!] Sesión Wayland sin ydotool: el control remoto solo "
                  "afectará a apps XWayland. Instala 'ydotool' y habilita su "
                  "servicio para control completo.")

    # 4. vigia_input (Wayland): dispositivo uinput ABSOLUTO propio (demonio root).
    #    Es el ÚNICO que posiciona el ratón correctamente en Wayland; ydotool no
    #    tiene eje absoluto y deja el cursor pegado en la esquina. El puntero y el
    #    bloqueo (EVIOCGRAB) van por aquí; el teclado sigue por ydotool.
    global _VIGIA_INPUT, _VI_TECLADO
    if platform_utils.IS_LINUX:
        try:
            import vigia_input
            vi = vigia_input.VigiaInput()
            _VIGIA_INPUT = vi
            global _VI_ABS_MAX
            _VI_ABS_MAX = vigia_input.ABS_MAX
            if vi.available():
                # Si el demonio anuncia 'kb', el teclado también va por uinput:
                # una escritura en el socket (~0,05 ms) en lugar de un proceso
                # ydotool por pulsación (~20-30 ms de fork+exec). Solo en
                # Wayland: en X11 xdotool ya inyecta bien y con --clearmodifiers.
                _VI_TECLADO = _ES_WAYLAND and 'kb' in vi.features()
                print("  [✓] Control de ratón vía vigia_input (uinput absoluto)"
                      + (" + teclado." if _VI_TECLADO else "."))
            else:
                print("  [!] vigia_input aún sin demonio (se reintenta al usarlo).")
        except Exception as e:
            print(f"  [!] vigia_input no disponible: {e}")

    # Precalcular entorno para xdotool (se reutiliza en cada evento)
    _xdo_env = dict(os.environ)
    if platform_utils.IS_LINUX and 'DISPLAY' not in _xdo_env:
        _xdo_env['DISPLAY'] = ':0'

    return ((_mouse_ctrl is not None) or (_XDO_CMD is not None)
            or (_YDO_CMD is not None) or (_VIGIA_INPUT is not None))

INPUT_OK = _init_input()

_XDO_KEY_MAP = {
    'space': 'space', 'enter': 'Return', 'esc': 'Escape', 'tab': 'Tab',
    'backspace': 'BackSpace', 'delete': 'Delete', 'insert': 'Insert',
    'home': 'Home', 'end': 'End', 'pageup': 'Page_Up', 'pagedown': 'Page_Down',
    'left': 'Left', 'right': 'Right', 'up': 'Up', 'down': 'Down',
    'ctrl': 'Control_L', 'alt': 'Alt_L', 'shift': 'Shift_L', 'win': 'Super_L'
}
_BTN_MAP_XDO = {'left': 1, 'middle': 2, 'right': 3}

# ── Mapas ydotool (códigos de tecla del kernel: linux/input-event-codes.h) ────
_YDO_KEY_MAP = {
    'esc': 1, '1': 2, '2': 3, '3': 4, '4': 5, '5': 6, '6': 7, '7': 8,
    '8': 9, '9': 10, '0': 11, 'minus': 12, 'equal': 13, 'backspace': 14,
    'tab': 15, 'q': 16, 'w': 17, 'e': 18, 'r': 19, 't': 20, 'y': 21,
    'u': 22, 'i': 23, 'o': 24, 'p': 25, 'enter': 28, 'ctrl': 29,
    'a': 30, 's': 31, 'd': 32, 'f': 33, 'g': 34, 'h': 35, 'j': 36,
    'k': 37, 'l': 38, 'shift': 42, 'z': 44, 'x': 45, 'c': 46, 'v': 47,
    'b': 48, 'n': 49, 'm': 50, 'alt': 56, 'space': 57,
    'f1': 59, 'f2': 60, 'f3': 61, 'f4': 62, 'f5': 63, 'f6': 64,
    'f7': 65, 'f8': 66, 'f9': 67, 'f10': 68, 'f11': 87, 'f12': 88,
    'home': 102, 'up': 103, 'pageup': 104, 'left': 105, 'right': 106,
    'end': 107, 'down': 108, 'pagedown': 109, 'insert': 110, 'delete': 111,
    'win': 125,
}

# ── Distribución de teclado ESPAÑOL (España) para escribir en Wayland ─────────
# uinput y ydotool inyectan CÓDIGOS FÍSICOS de tecla, no caracteres: KWin los
# traduce con la distribución del alumno (es). `ydotool type` asume un teclado
# US, así que «/» salía como KEY_SLASH = «-» en español, «(» como «)», etc.
# Aquí cada carácter se traduce a la(s) pulsación(es) que lo producen en un
# teclado español: lista de pasos (modificadoras, código). Varios pasos = tecla
# muerta (á = ´ + a).
_KC_SHIFT, _KC_ALTGR = 42, 100          # KEY_LEFTSHIFT, KEY_RIGHTALT (AltGr)
_KC_ACUTE, _KC_GRAVE, _KC_SPACE = 40, 26, 57

def _construir_layout_es():
    S, A = (_KC_SHIFT,), (_KC_ALTGR,)
    m = {}
    for c, code in _YDO_KEY_MAP.items():
        if len(c) == 1:                       # letras y dígitos
            m[c] = [((), code)]
            if c.isalpha():
                m[c.upper()] = [(S, code)]
    m[' '] = [((), _KC_SPACE)]
    base = {'º': 41, "'": 12, '¡': 13, '+': 27, 'ñ': 39, 'ç': 43,
            '<': 86, ',': 51, '.': 52, '-': 53}
    shift = {'ª': 41, '!': 2, '"': 3, '·': 4, '$': 5, '%': 6, '&': 7,
             '/': 8, '(': 9, ')': 10, '=': 11, '?': 12, '¿': 13, '*': 27,
             'Ñ': 39, 'Ç': 43, '>': 86, ';': 51, ':': 52, '_': 53}
    altgr = {'\\': 41, '|': 2, '@': 3, '#': 4, '~': 5, '½': 6, '¬': 7,
             '€': 18, '[': 26, ']': 27, '{': 40, '}': 43}
    for tabla, mods in ((base, ()), (shift, S), (altgr, A)):
        for c, code in tabla.items():
            m[c] = [(mods, code)]
    # Teclas muertas: ´ (40), ¨ (Shift+40), ` (26), ^ (Shift+26)
    muertas = (((), _KC_ACUTE, 'áéíóú', '´'), (S, _KC_ACUTE, 'äëïöü', '¨'),
               ((), _KC_GRAVE, 'àèìòù', '`'), (S, _KC_GRAVE, 'âêîôû', '^'))
    for mods, code, vocales, suelta in muertas:
        for acentuada, vocal in zip(vocales, 'aeiou'):
            v = _YDO_KEY_MAP[vocal]
            m[acentuada] = [(mods, code), ((), v)]
            m[acentuada.upper()] = [(mods, code), (S, v)]
        m[suelta] = [(mods, code), ((), _KC_SPACE)]
    return m

_LAYOUT_ES = _construir_layout_es()

def _codigo_tecla(nombre):
    """Código de kernel de una tecla de un keycombo ('ctrl', 'a', '-'…)."""
    code = _YDO_KEY_MAP.get(nombre.lower())
    if code is None and len(nombre) == 1:
        pasos = _LAYOUT_ES.get(nombre.lower()) or _LAYOUT_ES.get(nombre)
        if pasos and len(pasos) == 1 and not pasos[0][0]:
            code = pasos[0][1]
    return code

def _pulsaciones_es(texto):
    """Traduce texto a eventos (código, estado) para un teclado español.

    Devuelve None si algún carácter no existe en el teclado español (se deja
    entonces a `ydotool type` como último recurso).
    """
    eventos = []
    for ch in texto:
        pasos = _LAYOUT_ES.get(ch)
        if pasos is None:
            return None
        for mods, code in pasos:
            eventos += [(mm, 1) for mm in mods]
            eventos += [(code, 1), (code, 0)]
            eventos += [(mm, 0) for mm in reversed(mods)]
    return eventos

# Botones de ratón ydotool: código base | 0x40 (down) / 0x80 (up)
_BTN_MAP_YDO = {'left': 0x00, 'right': 0x01, 'middle': 0x02}

# ── Cola de entrada dedicada ───────────────────────────────────────────────────
# Todos los eventos de ratón/teclado pasan por esta cola y son procesados
# en orden estricto por un único hilo. Esto evita:
#   - Ejecuciones paralelas de xdotool que llegan fuera de orden
#   - Race conditions en pynput (controladores Xlib no thread-safe entre hilos)
#   - Movimientos de ratón estancados por HOL blocking en el DataChannel
_input_q: queue.Queue = queue.Queue(maxsize=400)
_INPUT_RESET = {}  # marcador interno, comprobado por identidad


def _reset_input():
    # Descartar trabajo atrasado antes de liberar botones en el propio worker.
    while True:
        try:
            _input_q.get_nowait()
        except queue.Empty:
            break
    _input_q.put_nowait(_INPUT_RESET)

_input_ultimo_q = -1   # secuencia (q) del último evento ejecutado; ver _input_worker

def _input_worker():
    """Hilo dedicado: ejecuta eventos de entrada uno a uno, en orden."""
    pendiente = None
    pulsados = set()
    while True:
        data = pendiente if pendiente is not None else _input_q.get()
        pendiente = None
        try:
            tipo = data.get('type')
            if data is _INPUT_RESET:
                # Una desconexión a mitad de un arrastre pierde el mouseup.
                for button in pulsados:
                    _procesar_input({'type': 'mouseup', 'button': button})
                pulsados.clear()
                continue
            # Coalescing de mousemove: si hay más moves en cola, descartar los
            # viejos y ejecutar solo el más reciente.
            if tipo == 'mousemove':
                while True:
                    try:
                        nxt = _input_q.get_nowait()
                    except queue.Empty:
                        break
                    if nxt.get('type') == 'mousemove' and nxt.get('session') == data.get('session'):
                        # El canal de ratón puede entregar 12, 14, 13.
                        if (not isinstance(nxt.get('q'), int) or not isinstance(data.get('q'), int)
                                or nxt['q'] > data['q']):
                            data = nxt
                    else:
                        pendiente = nxt     # se procesará en la vuelta siguiente
                        break
            # Escritura: agrupar los caracteres consecutivos en una sola
            # llamada. Al escribir rápido se acumulan varios eventos 'type' y
            # cada uno costaba un proceso ydotool/xdotool completo.
            elif tipo == 'type':
                chars = [data.get('char', '')]
                while sum(len(c) for c in chars) < 64:
                    try:
                        nxt = _input_q.get_nowait()
                    except queue.Empty:
                        break
                    if nxt.get('type') == 'type' and nxt.get('session') == data.get('session'):
                        data = nxt
                        chars.append(nxt.get('char', ''))
                    else:
                        pendiente = nxt
                        break
                if len(chars) > 1:
                    data = dict(data, char=''.join(chars))
            # El ratón viaja por un canal SIN orden y clics/teclas por otro
            # ordenado: un movimiento más viejo que el último evento ejecutado
            # movería el cursor hacia atrás (p. ej. con el botón ya pulsado).
            if 'session' in data and data['session'] != _view_options.get('session'):
                continue
            global _input_ultimo_q
            q = data.get('q')
            if isinstance(q, int):
                if tipo == 'mousemove' and q <= _input_ultimo_q:
                    continue
                if q > _input_ultimo_q:
                    _input_ultimo_q = q
            if tipo in ('copy_text', 'paste_text'):
                _clipboard_input(data)
                continue
            _procesar_input(data)
            if tipo == 'mousedown':
                pulsados.add(data.get('button', 'left'))
            elif tipo == 'mouseup':
                pulsados.discard(data.get('button', 'left'))
        except Exception:
            pass

threading.Thread(target=_input_worker, daemon=True, name='vigia-input').start()

def _get_pynput_key(key):
    try:
        from pynput.keyboard import Key
        m = {
            'enter': Key.enter, 'esc': Key.esc, 'tab': Key.tab, 'space': Key.space,
            'backspace': Key.backspace, 'delete': Key.delete, 'insert': Key.insert,
            'home': Key.home, 'end': Key.end, 'pageup': Key.page_up, 'pagedown': Key.page_down,
            'left': Key.left, 'right': Key.right, 'up': Key.up, 'down': Key.down,
            'ctrl': Key.ctrl, 'alt': Key.alt, 'shift': Key.shift, 'win': Key.cmd
        }
        return m.get(key.lower(), key)
    except: return key

# ── Configuración (valores por defecto, ajustables desde el dashboard) ───────
# Las miniaturas se ven en tarjetas de ~280 px (y en el modal a ~900 px): 960 px
# sobra para ambas y recorta ~45% de los bytes que cada alumno envía cada
# segundo — con 30 alumnos es lo que hacía ir a tirones la rejilla del panel.
ANCHO_IMAGEN      = _stream_cfg['thumb_width']
CALIDAD_JPEG      = _stream_cfg['thumb_quality']
INTERVALO_SEG     = _stream_cfg['thumb_interval']
REINTENTOS_ESPERA = 5
_LIVE_FPS_SLEEP   = 1.0 / _stream_cfg['live_fps']
_LIVE_QUALITY     = _stream_cfg['live_quality']
_WEBRTC_FPS       = _stream_cfg['webrtc_fps']

# ── Estado ───────────────────────────────────────────────────────────────────
sio = sio_module.Client(reconnection=True, reconnection_attempts=0)
_socket_emit = sio.emit
_emit_lock = threading.RLock()


def _serialized_emit(*args, **kwargs):
    # Los JPEG binarios llevan cabecera + bytes: no intercalarlos con los
    # mensajes de otros hilos (python-socketio.Client.emit no es thread-safe).
    with _emit_lock:
        return _socket_emit(*args, **kwargs)


sio.emit = _serialized_emit
_capture_wake = threading.Event()
_frame_window = FrameWindow()
_view_options = {}
_cola_profesor      = queue.Queue(maxsize=2)
# (bloqueado, lo cubre vigia_agente.py). No es una cola: solo cuenta lo último.
_bloqueo            = (False, False)
_cola_mensajes      = queue.Queue(maxsize=20)
_cola_chat          = queue.Queue(maxsize=100)
_cola_clipboard_req = queue.Queue(maxsize=1)
_cola_overlay       = queue.Queue(maxsize=300)
_en_observacion = False
_webrtc_loop   = None   # event loop asyncio dedicado
_webrtc_pc     = None   # RTCPeerConnection activa
_webrtc_track  = None   # ScreenStreamTrack activo (cerrarlo libera la captura)
_webrtc_prof   = None   # prof_sid del profesor conectado
_webrtc_activo = False  # True cuando P2P establecido
_pending_ice   = []     # ICE candidates recibidos antes del offer

def _b64(jpeg: bytes) -> str:
    return 'data:image/jpeg;base64,' + base64.b64encode(jpeg).decode()


# ── Pantalla del profesor recibida como vídeo ────────────────────────────────
_cola_stream  = queue.Queue(maxsize=12)   # trozos codificados por descodificar
_stream_perdido = False                   # se descartó algo: esperar al próximo key
_prof_destino = [0, 0]                    # tamaño útil de la ventana del alumno
# El profesor decide en «Configuración» si su pantalla se queda siempre encima.
# Por defecto NO: así el alumno puede traer al frente sus ventanas y trabajar.
_prof_encima = False


def _poner_profesor(item):
    """Encola un fotograma para la ventana del profesor, descartando el viejo."""
    try:
        _cola_profesor.put_nowait(item)
    except queue.Full:
        try:
            _cola_profesor.get_nowait()
            _cola_profesor.put_nowait(item)
        except Exception:
            pass


def _stream_put(item):
    global _stream_perdido
    try:
        _cola_stream.put_nowait(item)
    except queue.Full:
        # Perder un trozo rompe la cadena de fotogramas diferenciales: se marca
        # y el descodificador espera al siguiente fotograma clave (≤2 s) en vez
        # de pintar basura.
        _stream_perdido = True


def _bucle_stream_profesor():
    """Descodifica el vídeo de la pantalla del profesor y lo pasa a la ventana."""
    global _stream_perdido
    dec = None
    codec = 'h264'
    while True:
        item = _cola_stream.get()
        try:
            tipo = item[0]
            if tipo == 'start':
                codec = item[1]
                dec = None
                _stream_perdido = False
                continue
            if tipo == 'stop':
                dec = None
                _poner_profesor({'activa': False})
                continue

            _, datos, es_clave = item
            if es_clave:
                _stream_perdido = False
            elif dec is None or _stream_perdido:
                continue          # sin clave todavía: no hay nada que pintar
            if dec is None:
                dec = _av.CodecContext.create(codec, 'r')
                dec.thread_count = max(1, min(4, os.cpu_count() or 1))
            for frame in dec.decode(_av.Packet(datos)):
                ancho, alto = _prof_destino
                if ancho and alto and frame.width > ancho:
                    # swscale escala y convierte en una pasada; hacerlo aquí
                    # evita que PIL redimensione después en el hilo de Tk.
                    escala = min(ancho / frame.width, alto / frame.height)
                    frame = frame.reformat(
                        max(2, int(frame.width * escala)),
                        max(2, int(frame.height * escala)), 'rgb24')
                _poner_profesor({'activa': True, 'pil': frame.to_image()})
        except Exception as e:
            print(f"  [!] Vídeo del profesor: {e}")
            dec = None
            _stream_perdido = True


if _AV_OK:
    threading.Thread(target=_bucle_stream_profesor, daemon=True,
                     name='vigia-stream').start()

if WEBRTC_OK:
    class ScreenStreamTrack(VideoStreamTrack):
        kind = "video"
        _CLOCK_RATE = 90000
        _MAX_W      = 1920   # tope de anchura codificada (1080p)
        # Escalones de anchura para la adaptación automática. Si el equipo del
        # alumno no da abasto (captura + codificación más lentas que el objetivo
        # de fps), se baja un escalón: es preferible 1280p fluido a 1080p a
        # tirones. Al recuperar holgura se vuelve a subir.
        _ESCALONES  = (1920, 1600, 1280, 1024, 800)
        _BAJAR_SEG  = 4.0    # espera mínima antes de bajar un escalón
        _SUBIR_SEG  = 15.0   # subir cuesta más: evita el sube-y-baja constante
        _MUESTRAS   = 30     # frames de rodaje antes de hacer caso a la media
        _CONGELAR   = 60.0   # pausa de la adaptación cuando bajar no sirve

        @property
        def _TARGET_FPS(self):
            return max(1, _WEBRTC_FPS)

        def __init__(self):
            super().__init__()
            self._cap        = None   # backend de screen_capture
            self._t0         = None
            self._next       = 0.0    # instante previsto del próximo frame
            self._last_pts   = -1
            self._last_frame = None   # último frame válido; se sirve si la captura falla
            self._nivel      = 0      # índice en _ESCALONES
            self._profile    = None
            self._ewma       = None   # media móvil del intervalo real entre frames
            self._ult_ajuste = 0.0
            self._ult_recv   = None
            self._t_grab     = 0.0    # espera+copia de la última captura (s)
            self._muestras   = 0
            self._ewma_antes = None   # ritmo previo a la última bajada
            self._congelado  = 0.0    # instante hasta el que no se adapta
            self._congelar   = self._CONGELAR
            # Executor propio de un hilo: la captura no compite con otras tareas
            # del pool por defecto y los frames se producen siempre en orden.
            self._pool = ThreadPoolExecutor(max_workers=1,
                                            thread_name_prefix='vigia-cap')

        def _sync_profile(self, ahora):
            profile = (_stream_cfg['live_width'], _WEBRTC_FPS)
            if profile != self._profile:
                self._profile = profile
                self._ESCALONES = tuple(w for w in (1920, 1600, 1280, 1024, 960, 800, 640)
                                        if w < profile[0])
                self._ESCALONES = (profile[0],) + self._ESCALONES
                self._nivel = 0
                self._ewma = self._ult_recv = self._ewma_antes = None
                self._muestras = 0
                self._congelado = 0.0
                self._congelar = self._CONGELAR
                self._ult_ajuste = ahora
                self._next = ahora

        async def recv(self):
            loop = asyncio.get_event_loop()
            ahora = loop.time()
            self._sync_profile(ahora)
            if self._t0 is None:
                self._t0 = ahora
                self._next = ahora
                self._ult_ajuste = ahora
            periodo = 1.0 / self._TARGET_FPS

            espera = self._next - ahora
            if espera > 0:
                await asyncio.sleep(espera)
                ahora = loop.time()
            self._next += periodo
            # Si vamos con retraso (equipo lento), SALTAR los instantes perdidos
            # en vez de arrastrarlos: así no se acumula latencia.
            if self._next < ahora:
                self._next = ahora + periodo

            self._medir(ahora, periodo)
            frame = await loop.run_in_executor(self._pool, self._capturar)

            # PTS tomado del reloj REAL, no de un contador de frames. Con el
            # contador, un equipo que solo alcanzaba 15 de los 30 fps objetivo
            # marcaba los frames con el doble de duración de la que tenían: el
            # navegador los reproducía a cámara lenta y el retardo del control
            # remoto crecía sin parar. Con reloj real el vídeo va siempre «al
            # día» aunque caigan fps.
            pts = int((loop.time() - self._t0) * self._CLOCK_RATE)
            if pts <= self._last_pts:
                pts = self._last_pts + 1
            self._last_pts  = pts
            frame.pts       = pts
            frame.time_base = fractions.Fraction(1, self._CLOCK_RATE)
            return frame

        def _medir(self, ahora, periodo):
            """Vigila el ritmo real y ajusta la resolución si el equipo no llega.

            El intervalo entre llamadas a recv() incluye captura, escalado y
            codificación. Se DESCUENTA el tiempo de la captura: PipeWire bloquea
            hasta que la pantalla cambia (con la pantalla quieta KWin solo manda
            el keepalive de 1 fps) y eso no es lentitud del equipo. Antes esa
            espera se leía como «no llego», se bajaba la resolución, no mejoraba
            y se volvía a subir: la calidad oscilaba sola. Bajar la resolución
            solo abarata escalado + codificación, así que es lo único a medir.
            """
            if self._ult_recv is not None:
                dt = max(0.0, ahora - self._ult_recv - self._t_grab)
                base = periodo if self._ewma is None else self._ewma
                # Media lenta (memoria ~12 frames): un tirón puntual del equipo
                # no debe bastar para cambiar de resolución.
                self._ewma = base * 0.92 + dt * 0.08
                self._muestras += 1
            self._ult_recv = ahora
            # Rodaje: los primeros frames incluyen el arranque del encoder y de
            # la captura; decidir con ellos bajaba la resolución sin motivo.
            if self._muestras < self._MUESTRAS or ahora < self._congelado:
                return
            transcurrido = ahora - self._ult_ajuste
            nivel = self._nivel

            # ¿Sirvió de algo la última bajada? Si el cuello de botella no es la
            # resolución (p. ej. captura por spectacle a 2 fps, o el propio
            # compositor), seguir bajando solo empeora la imagen sin ganar
            # fluidez: se vuelve al escalón anterior y se deja de tocar un rato.
            if self._ewma_antes is not None and transcurrido >= self._BAJAR_SEG:
                mejoro = self._ewma < self._ewma_antes * 0.9
                self._ewma_antes = None
                if not mejoro:
                    self._congelado = ahora + self._congelar
                    # Cada intento fallido espera el doble: si el límite es la
                    # captura (o los fps pedidos superan lo que da el
                    # compositor), no tiene sentido reintentarlo cada minuto.
                    self._congelar = min(self._congelar * 2, 600.0)
                    self._cambiar_nivel(nivel - 1, ahora, periodo,
                                        'bajar no mejoró el ritmo')
                    return
                self._congelar = self._CONGELAR

            if self._ewma > periodo * 1.6 and nivel < len(self._ESCALONES) - 1 \
                    and transcurrido >= self._BAJAR_SEG:
                self._ewma_antes = self._ewma
                self._cambiar_nivel(nivel + 1, ahora, periodo,
                                    f'{1/max(1e-6, self._ewma):.0f} fps reales')
            elif self._ewma < periodo * 1.25 and nivel > 0 \
                    and transcurrido >= self._SUBIR_SEG:
                self._cambiar_nivel(nivel - 1, ahora, periodo,
                                    f'{1/max(1e-6, self._ewma):.0f} fps reales')

        def _cambiar_nivel(self, nivel, ahora, periodo, motivo):
            nivel = max(0, min(len(self._ESCALONES) - 1, nivel))
            if nivel == self._nivel:
                return
            self._nivel = nivel
            self._ult_ajuste = ahora
            self._ewma = periodo   # empezar de cero tras el cambio
            self._muestras = 0
            print(f"  [WebRTC] {motivo} → anchura {self._ESCALONES[nivel]} px")

        def _out_size(self, w, h):
            """Tamaño de salida: tope adaptativo y dimensiones pares (yuv420p)."""
            tope = min(self._MAX_W, self._ESCALONES[self._nivel])
            return fit_size(w, h, min(tope, _stream_cfg['live_width']), even=True)

        def thumbnail(self):
            frame = self._last_frame
            if frame is None:
                return None
            w, h = fit_size(frame.width, frame.height, ANCHO_IMAGEN)
            return frame.reformat(w, h, 'rgb24').to_image()

        def _a_frame(self, arr, fmt):
            """ndarray → av.VideoFrame yuv420p ya escalado.

            swscale (libav) hace conversión de color + escala en UN paso SIMD;
            el encoder VP8 de aiortc recibe yuv420p y no vuelve a convertir.
            Esto sustituye la cadena PIL resize → numpy → conversión del
            encoder, que consumía la CPU del alumno a 30 fps."""
            frame = av.VideoFrame.from_ndarray(arr, format=fmt)
            out_w, out_h = self._out_size(frame.width, frame.height)
            try:
                return frame.reformat(out_w, out_h, 'yuv420p',
                                      interpolation=('BICUBIC' if _stream_cfg['live_quality'] >= 90
                                                     and out_w < frame.width else 'FAST_BILINEAR'))
            except (TypeError, ValueError):
                return frame.reformat(out_w, out_h, 'yuv420p')

        def _capturar(self):
            try:
                if self._cap is None:
                    self._cap = screen_capture.create_capturer(verbose=False)
                mon = self._cap.monitor()
                # Mantener offset/tamaño sincronizados para el mapeo de coordenadas
                global _mon_left, _mon_top, _mon_width, _mon_height, _mon_valido
                _mon_left = mon.get('left', 0)
                _mon_top  = mon.get('top',  0)
                _mon_width  = mon.get('width',  _mon_width)
                _mon_height = mon.get('height', _mon_height)
                _mon_valido = True
                _anotar_zona(self._cap)
                if hasattr(self._cap, 'grab_raw'):
                    # Vía rápida (PipeWire en Wayland, mss en X11): frame BGRx
                    # crudo, sin PIL. Igual que RustDesk: captura nativa → swscale.
                    t_grab = time.perf_counter()
                    data, w, h, stride = self._cap.grab_raw()
                    self._t_grab = time.perf_counter() - t_grab
                    arr = np.frombuffer(data, dtype=np.uint8)
                    if stride == w * 4:
                        arr = arr.reshape(h, w, 4)
                    else:  # filas con padding: compactar
                        arr = np.ascontiguousarray(
                            arr.reshape(h, stride)[:, :w * 4]).reshape(h, w, 4)
                    frame = self._a_frame(arr, 'bgra')
                else:
                    # Backends CLI (spectacle/grim): siguen entregando PIL
                    t_grab = time.perf_counter()
                    img = self._cap.grab()
                    self._t_grab = time.perf_counter() - t_grab
                    frame = self._a_frame(np.asarray(img), 'rgb24')
                self._last_frame = frame
                return frame
            except Exception as e:
                print(f"  [WebRTC] Captura: {e}")
                if self._cap:
                    try: self._cap.close()
                    except: pass
                    self._cap = None
                # Devolver el último frame válido (imagen congelada) en lugar de negro
                if self._last_frame is not None:
                    return self._last_frame
                return self._a_frame(np.zeros((720, 1280, 3), dtype=np.uint8),
                                     'rgb24')

        def _close_capture(self):
            if self._cap:
                try: self._cap.close()
                except Exception: pass
                self._cap = None

        def stop(self):
            if self.readyState == 'ended':
                return
            super().stop()
            # mss crea recursos ligados a su hilo; cerrar después de la
            # captura pendiente, en ese mismo hilo, evita fugas y carreras.
            self._pool.submit(self._close_capture)
            self._pool.shutdown(wait=False)

def _asyncio_runner():
    global _webrtc_loop
    _webrtc_loop = asyncio.new_event_loop()
    asyncio.set_event_loop(_webrtc_loop)
    _webrtc_loop.run_forever()

def _wrtc(coro):
    """Encola una coroutine en el loop asyncio desde threads síncronos."""
    if _webrtc_loop and _webrtc_loop.is_running():
        return asyncio.run_coroutine_threadsafe(coro, _webrtc_loop)
    coro.close()

def bucle_capturas():
    _ultimo_screenshot = 0.0
    _proximo_live = 0.0
    _aviso_captura = 0.0
    cap = None
    while True:
        if not sio.connected:
            time.sleep(0.5); continue
        if cap is None:
            try:
                cap = screen_capture.create_capturer()
            except Exception as e:
                # Avisar como mucho una vez por minuto para no inundar el log
                if time.monotonic() - _aviso_captura > 60:
                    print(f"  [!] Captura de pantalla no disponible: {e}")
                    _aviso_captura = time.monotonic()
                time.sleep(5); continue

        now = time.monotonic()
        options = _view_options
        jpeg = _en_observacion and not _webrtc_activo
        sequence = None
        send_live = jpeg and now >= _proximo_live
        if send_live and options.get('frame_ack'):
            sequence = _frame_window.reserve()
            send_live = sequence is not None
        send_thumb = now - _ultimo_screenshot >= INTERVALO_SEG
        # Si el panel no consume el directo, no añadir miniaturas detrás de
        # los dos JPEG pendientes. El resto de alumnos conserva su cadencia.
        if jpeg and not send_live:
            send_thumb = False
        try:
            monitor = cap.monitor()
            orig_w, orig_h = monitor['width'], monitor['height']
            # Actualizar offset global del monitor para el mapeo de coordenadas
            global _mon_left, _mon_top, _mon_width, _mon_height, _mon_valido
            _mon_left = monitor.get('left', 0)
            _mon_top  = monitor.get('top',  0)
            _mon_width  = orig_w
            _mon_height = orig_h
            _mon_valido = True
            _anotar_zona(cap)

            img = None
            if send_live:
                # Una sola captura para directo y miniatura; reservar ANTES
                # de capturar evita trabajar para una red que no da abasto.
                img = cap.grab()
                size = fit_size(img.width, img.height, _stream_cfg['live_width'])
                live = img.resize(size, Image.BILINEAR) if img.size != size else img
                buf = io.BytesIO()
                # 4:4:4 conserva los bordes de texto de color en alta calidad.
                live.save(buf, format='JPEG', quality=_LIVE_QUALITY,
                          subsampling=0 if _LIVE_QUALITY >= 90 else 2)
                payload = {
                    'image': buf.getvalue() if options.get('binary_frames') else _b64(buf.getvalue()),
                    'orig_w': orig_w, 'orig_h': orig_h,
                    'seq': sequence, 'session': options.get('session'),
                }
                if options is _view_options and _en_observacion and not _webrtc_activo:
                    sio.emit('remote_frame', payload)
                elif sequence is not None:
                    _frame_window.acknowledge(sequence)
                # Descontar captura + codificación del periodo, sin recuperar
                # frames atrasados mediante ráfagas que añadan latencia.
                _proximo_live = max(now + _LIVE_FPS_SLEEP, time.monotonic())

            if send_thumb:
                track = _webrtc_track
                if img is None and _webrtc_activo and track is not None:
                    img = track.thumbnail()
                if img is None:
                    img = screen_capture.grab_shared(cap, max_age=INTERVALO_SEG * 0.5)
                if img.width > ANCHO_IMAGEN:
                    # BILINEAR con reducing_gap: prefiltra por bloques y luego
                    # interpola. Calidad casi idéntica a LANCZOS para una
                    # miniatura y ~5× más rápido (esto corría en cada alumno
                    # una vez por segundo, compitiendo con el vídeo en vivo).
                    alto = max(1, int(img.height * ANCHO_IMAGEN / img.width))
                    img = img.resize((ANCHO_IMAGEN, alto), Image.BILINEAR,
                                     reducing_gap=2.0)
                buf = io.BytesIO(); img.save(buf, format='JPEG', quality=CALIDAD_JPEG)
                sio.emit('screenshot', {'image': _b64(buf.getvalue())})
                _ultimo_screenshot = now

            delay = (_proximo_live - time.monotonic()) if jpeg else INTERVALO_SEG
            if jpeg and not send_live and now >= _proximo_live:
                delay = 0.2  # ventana llena: despertar cuando llegue un ACK
            _capture_wake.wait(max(0.005, min(0.2, delay)))
            _capture_wake.clear()
        except Exception:
            if sequence is not None:
                _frame_window.acknowledge(sequence)
            try: cap.close()
            except: pass
            cap = None; time.sleep(1)

# ── Manejo de entrada ─────────────────────────────────────────────────────────

def _procesar_input_ydo(tipo, data, x, y):
    """Ejecuta un evento de entrada vía ydotool (sesiones Wayland)."""
    if tipo == 'mousemove':
        _ydo_sync('mousemove', '-a', '-x', x, '-y', y)
        return
    if tipo == 'scroll':
        dy = int(data.get('dy', 0))
        _ydo_sync('mousemove', '-w', '-x', 0, '-y', dy)
        return
    btn = _BTN_MAP_YDO.get(data.get('button', 'left'), 0x00)
    if tipo == 'mousedown':
        _ydo_sync('mousemove', '-a', '-x', x, '-y', y)
        _ydo_sync('click', f'{0x40 | btn:#04x}')
        return
    if tipo == 'mouseup':
        _ydo_sync('click', f'{0x80 | btn:#04x}')
        return
    if tipo == 'type':
        char = data.get('char', '')
        if not char:
            return
        eventos = _pulsaciones_es(char)
        if eventos:
            # Códigos físicos del teclado español: `ydotool type` asume US.
            _ydo_sync('key', *[f'{c}:{st}' for c, st in eventos])
        else:
            _ydo_sync('type', *_YDO_TYPE_ARGS, '--', char)
        return
    if tipo in ('keypress', 'keydown', 'keyup'):
        code = _codigo_tecla(data.get('key', ''))
        if code is None:
            return
        if tipo == 'keypress':
            _ydo_sync('key', f'{code}:1', f'{code}:0')
        elif tipo == 'keydown':
            _ydo_sync('key', f'{code}:1')
        else:
            _ydo_sync('key', f'{code}:0')
        return
    if tipo == 'keycombo':
        combo = data.get('combo', '')
        codes = [_codigo_tecla(p) for p in combo.split('+') if p]
        if not codes or None in codes:
            return
        args = [f'{c}:1' for c in codes] + [f'{c}:0' for c in reversed(codes)]
        _ydo_sync('key', *args)


def _fraccion(data):
    """Posición del ratón como fracción 0..1 de la imagen del alumno.

    El panel nuevo la manda ya calculada (nx, ny); con uno antiguo se deduce de
    los píxeles x, y sobre el tamaño del monitor capturado."""
    try:
        if data.get('nx') is not None and data.get('ny') is not None:
            fx, fy = float(data['nx']), float(data['ny'])
        else:
            fx = int(data.get('x', 0)) / max(1, _mon_width or 1920)
            fy = int(data.get('y', 0)) / max(1, _mon_height or 1080)
    except (TypeError, ValueError):
        fx = fy = 0.0
    return min(1.0, max(0.0, fx)), min(1.0, max(0.0, fy))


def _px_desde_fraccion(data):
    """(x, y) en píxeles del espacio de entrada (X11/Windows): offset del
    monitor capturado + fracción × su tamaño."""
    fx, fy = _fraccion(data)
    w = _mon_width or 1920
    h = _mon_height or 1080
    return (_mon_left + min(w - 1, round(fx * w)),
            _mon_top + min(h - 1, round(fy * h)))


def _anotar_zona(cap):
    """Guarda la zona lógica del monitor capturado; si cambia, recalcula el
    mapa del ratón absoluto en segundo plano."""
    global _mon_zona
    try:
        zona = cap.zona_logica() if hasattr(cap, 'zona_logica') else None
    except Exception:
        zona = None
    if zona != _mon_zona:
        _mon_zona = zona
        if _ES_WAYLAND:
            threading.Thread(target=_actualizar_mapa_abs, args=(True,),
                             daemon=True).start()


def _calcular_mapa_abs():
    """(zona del monitor capturado, caja de todo el escritorio), lógicas.

    KWin reparte el eje ABSOLUTO del dispositivo uinput (0..32767) por TODO el
    escritorio, pero PipeWire captura UN monitor: con dos pantallas (o un
    proyector) el cursor caía desplazado respecto a lo que ve el profesor.
    Devuelve None si solo hay un monitor o no se sabe (mapeo directo)."""
    try:
        mons = screen_capture.wayland_monitors()
    except Exception:
        mons = []
    if len(mons) < 2:
        return None
    caja = screen_capture.caja_total(mons)
    zona = _mon_zona
    if zona is None:
        # El portal no dijo qué monitor es: deducirlo por la relación de
        # aspecto del vídeo (con varios candidatos, el principal).
        ar = (_mon_width or 1) / max(1, _mon_height or 1)
        cand = [m for m in mons
                if abs(m['width'] / max(1, m['height']) - ar) < 0.01 * ar]
        if len(cand) > 1:
            cand = [m for m in cand if m.get('primary')] or []
        zona = cand[0] if len(cand) == 1 else None
    if zona is None or zona == caja:
        return None
    return zona, caja


def _actualizar_mapa_abs(forzar=False):
    """Recalcula el mapa (como mucho cada 10 s; consulta KWin/kscreen-doctor)."""
    global _mapa_abs, _mapa_abs_ts
    if not forzar and time.monotonic() - _mapa_abs_ts < 10.0:
        return
    _mapa_abs_ts = time.monotonic()
    try:
        _mapa_abs = _calcular_mapa_abs()
    except Exception as e:
        print(f"  [!] Geometría de monitores para el ratón: {e}")
        _mapa_abs = None
    if _mapa_abs:
        z, c = _mapa_abs
        print(f"[*] Ratón remoto: monitor {z['width']}×{z['height']}+{z['left']}+{z['top']} "
              f"dentro de un escritorio {c['width']}×{c['height']}")


def _procesar_pointer_vigia(tipo, data):
    """Enruta eventos de ratón al demonio uinput absoluto (vigia_input).

    La posición (fracción de la imagen capturada) se lleva a 0..ABS_MAX, que
    KWin reparte por TODO el escritorio. Si se captura un solo monitor de
    varios, se sitúa dentro de la caja del escritorio (ver _calcular_mapa_abs).
    Devuelve True si se inyectó.
    """
    fx, fy = _fraccion(data)
    mapa = _mapa_abs
    if mapa:
        zona, caja = mapa
        fx = (zona['left'] - caja['left'] + fx * zona['width']) / max(1, caja['width'])
        fy = (zona['top'] - caja['top'] + fy * zona['height']) / max(1, caja['height'])
    xn = max(0, min(_VI_ABS_MAX, round(fx * _VI_ABS_MAX)))
    yn = max(0, min(_VI_ABS_MAX, round(fy * _VI_ABS_MAX)))
    if tipo == 'mousemove':
        return _VIGIA_INPUT.move(xn, yn)
    if tipo == 'scroll':
        _VIGIA_INPUT.move(xn, yn)
        return _VIGIA_INPUT.scroll(int(data.get('dy', 0)))
    if tipo == 'mousedown':
        _VIGIA_INPUT.move(xn, yn)
        return _VIGIA_INPUT.button(data.get('button', 'left'), 1)
    if tipo == 'mouseup':
        # Soltar donde dice el panel: si el último movimiento se perdió (canal
        # sin retransmisión), el arrastre terminaría en otro sitio.
        if data.get('nx') is not None or 'x' in data:
            _VIGIA_INPUT.move(xn, yn)
        return _VIGIA_INPUT.button(data.get('button', 'left'), 0)
    return False


def _vi_teclado_disponible():
    """True si el demonio uinput acepta teclas.

    Reintenta el saludo cada 30 s: el demonio `vigia-input` puede arrancar
    DESPUÉS que el cliente (carrera típica en el arranque de la sesión), y sin
    reintento el teclado se quedaría en ydotool hasta reiniciar el cliente.
    """
    global _VI_TECLADO, _VI_KB_PROBE
    if _VI_TECLADO:
        return True
    if not (_ES_WAYLAND and _VIGIA_INPUT is not None):
        return False
    ahora = time.monotonic()
    if ahora - _VI_KB_PROBE < 30.0:
        return False
    _VI_KB_PROBE = ahora
    try:
        _VI_TECLADO = 'kb' in _VIGIA_INPUT.features()
    except Exception:
        _VI_TECLADO = False
    return _VI_TECLADO


def _procesar_teclado_vigia(tipo, data):
    """Inyecta teclas por el demonio uinput (Wayland). True si se inyectó.

    Usa los mismos códigos de kernel que ydotool, así que el comportamiento es
    idéntico — pero sin lanzar un proceso por pulsación. Las teclas que no estén
    en el mapa se devuelven como no tratadas para que las haga ydotool.
    """
    if tipo == 'type':
        eventos = _pulsaciones_es(data.get('char', ''))
        if not eventos:
            return False
        ok = True
        for code, estado in eventos:
            ok = _VIGIA_INPUT.key(code, estado) and ok
        return ok
    if tipo in ('keypress', 'keydown', 'keyup'):
        code = _codigo_tecla(data.get('key', ''))
        if code is None:
            return False
        if tipo == 'keypress':
            return bool(_VIGIA_INPUT.key(code, 1) and _VIGIA_INPUT.key(code, 0))
        return _VIGIA_INPUT.key(code, 1 if tipo == 'keydown' else 0)
    if tipo == 'keycombo':
        codes = [_codigo_tecla(p)
                 for p in data.get('combo', '').split('+') if p]
        if not codes or None in codes:
            return False
        ok = True
        for c in codes:
            ok = _VIGIA_INPUT.key(c, 1) and ok
        for c in reversed(codes):
            ok = _VIGIA_INPUT.key(c, 0) and ok
        return ok
    return False


def _procesar_input(data):
    """Ejecuta un evento de entrada. Llamar SOLO desde el hilo _input_worker."""
    tipo = data.get('type', '')
    # Coordenadas absolutas del espacio virtual (X11/Windows): offset del
    # monitor capturado + fracción de la imagen × su tamaño.
    x, y = _px_desde_fraccion(data)

    # Ratón en Wayland: SIEMPRE vía vigia_input (uinput absoluto). Si el demonio
    # estuviera caído, _send devuelve False y caemos a ydotool/pynput.
    if _VIGIA_INPUT is not None and tipo in (
            'mousemove', 'mousedown', 'mouseup', 'scroll'):
        if _procesar_pointer_vigia(tipo, data):
            return

    # Teclas por el mismo demonio uinput si lo soporta: ahorra un fork+exec de
    # ydotool por pulsación (lo que hacía «pegajoso» escribir en remoto).
    if tipo in ('type', 'keypress', 'keydown', 'keyup', 'keycombo') \
            and _vi_teclado_disponible():
        if _procesar_teclado_vigia(tipo, data):
            return

    # En Wayland, ydotool inyecta teclado (y ratón solo como fallback)
    if _YDO_CMD:
        _procesar_input_ydo(tipo, data, x, y)
        return

    # ── ratón ─────────────────────────────────────────────────────────────────
    if tipo == 'mousemove':
        if _mouse_ctrl:
            try: _mouse_ctrl.position = (x, y); return
            except: pass
        if _XDO_CMD:
            # No --sync: fire-and-forget is faster; X11 processes these in order anyway
            _xdo_sync('mousemove', x, y)
        return

    if tipo == 'scroll':
        dy = int(data.get('dy', 0))
        if _mouse_ctrl:
            try: _mouse_ctrl.position = (x, y); _mouse_ctrl.scroll(0, dy); return
            except Exception as e: print(f"  [!] pynput scroll: {e}")
        if _XDO_CMD:
            btn = 4 if dy > 0 else 5
            _xdo_sync('mousemove', x, y)
            for _ in range(abs(dy) or 1): _xdo_sync('click', btn)
        return

    _btn_map_pyn = {'left': _PBtn.left, 'middle': _PBtn.middle, 'right': _PBtn.right} if _PBtn else {}
    button = data.get('button', 'left')

    if tipo == 'mousedown':
        mods = data.get('mods', [])
        if _mouse_ctrl and _PBtn:
            try: _mouse_ctrl.position = (x, y); _mouse_ctrl.press(_btn_map_pyn.get(button, _PBtn.left)); return
            except Exception as e: print(f"  [!] pynput mousedown: {e}")
        if _XDO_CMD:
            _xdo_sync('mousemove', x, y)
            for m in mods: _xdo_sync('keydown', m)
            _xdo_sync('mousedown', _BTN_MAP_XDO.get(button, 1))
            for m in reversed(mods): _xdo_sync('keyup', m)
        return

    if tipo == 'mouseup':
        if _mouse_ctrl and _PBtn:
            try:
                if 'x' in data or 'nx' in data:
                    _mouse_ctrl.position = (x, y)
                _mouse_ctrl.release(_btn_map_pyn.get(button, _PBtn.left))
                return
            except Exception as e: print(f"  [!] pynput mouseup: {e}")
        if _XDO_CMD:
            if 'x' in data or 'nx' in data:
                _xdo_sync('mousemove', x, y)
            _xdo_sync('mouseup', _BTN_MAP_XDO.get(button, 1))
        return

    # ── teclado ───────────────────────────────────────────────────────────────
    if tipo == 'type':
        char = data.get('char', '')
        if not char: return
        if _XDO_CMD:
            _xdo_sync('type', '--clearmodifiers', '--delay', '0', '--', char); return
        if _kbd_ctrl:
            try: _kbd_ctrl.type(char)
            except Exception as e: print(f"  [!] pynput type: {e}")
        return

    if tipo == 'keypress':
        k = _XDO_KEY_MAP.get(data.get('key', '').lower(), data.get('key'))
        if _XDO_CMD:
            _xdo_sync('key', '--clearmodifiers', k); return
        if _kbd_ctrl:
            pk = _get_pynput_key(data.get('key'))
            try: _kbd_ctrl.press(pk); _kbd_ctrl.release(pk)
            except Exception as e: print(f"  [!] pynput keypress: {e}")
        return

    if tipo == 'keycombo':
        combo = data.get('combo', '')
        if not combo: return
        if _XDO_CMD:
            _xdo_sync('key', combo); return
        if _kbd_ctrl:
            parts = combo.split('+')
            keys  = [_get_pynput_key(p) for p in parts]
            try:
                for k in keys:            _kbd_ctrl.press(k)
                for k in reversed(keys): _kbd_ctrl.release(k)
            except Exception as e: print(f"  [!] pynput keycombo: {e}")
        return

    if tipo == 'keydown':
        k = _XDO_KEY_MAP.get(data.get('key', '').lower(), data.get('key'))
        if _XDO_CMD:
            _xdo_sync('keydown', k); return
        if _kbd_ctrl:
            try: _kbd_ctrl.press(_get_pynput_key(data.get('key')))
            except Exception as e: print(f"  [!] pynput keydown: {e}")
        return

    if tipo == 'keyup':
        k = _XDO_KEY_MAP.get(data.get('key', '').lower(), data.get('key'))
        if _XDO_CMD:
            _xdo_sync('keyup', k); return
        if _kbd_ctrl:
            try: _kbd_ctrl.release(_get_pynput_key(data.get('key')))
            except Exception as e: print(f"  [!] pynput keyup: {e}")


@sio.on('do_input')
def on_do_input(data):
    """Encola el evento; el hilo vigia-input lo ejecuta en orden estricto."""
    if 'session' in data and data['session'] != _view_options.get('session'):
        return
    tipo = data.get('type', '')
    if tipo.startswith('overlay_'):
        # El overlay usa subproceso GTK independiente de TK_OK
        try:
            _cola_overlay.put_nowait(data)
        except queue.Full:
            try:
                _cola_overlay.get_nowait()
                _cola_overlay.put_nowait(data)
            except Exception:
                pass
        return
    if not INPUT_OK:
        return
    if tipo == 'mousemove':
        # El panel ya limita a 100 Hz. El worker agrupa ráfagas sin perder
        # la posición final cuando llegan dos paquetes juntos.
        try: _input_q.put_nowait(data)
        except queue.Full: pass
    else:
        # Clicks y teclado: pequeño timeout para no perderlos
        try: _input_q.put(data, timeout=0.05)
        except queue.Full: pass

# Consola remota con los permisos del alumno; la de administrador, vigia_agente.py.
_consola = vigia_terminal.Consola(sio)

# ── Eventos Socket.IO ─────────────────────────────────────────────────────────
@sio.event
def connect():
    _consola.reiniciar()
    print(f"[✓] Conectado al servidor.")
    # 'caps' anuncia lo que sabe hacer este alumno; el panel solo emite su
    # pantalla como vídeo si TODOS los destinatarios saben descodificarlo.
    sio.emit('register', {
        'name': f"{platform_utils.get_username()} - {socket.gethostname()}",
        'caps': {'vstream': _AV_OK, 'webrtc': WEBRTC_OK, 'clipboard': True, 'consola': True,
                 'id': platform_utils.machine_key()},
    })


@sio.event
def disconnect(*_args):
    _consola.reiniciar()
    on_teacher_pointer({})
    on_viewer_stop({})

@sio.on('viewer_start')
def on_viewer_start(data):
    global _en_observacion, _view_options, _webrtc_activo
    if WEBRTC_OK and _webrtc_pc is not None:
        _wrtc(_cerrar_webrtc(_webrtc_pc))
    _view_options = dict(data)
    _reset_input()
    _frame_window.reset()
    _webrtc_activo = False
    _en_observacion = True
    if data.get('config'):
        on_config_update(data['config'])
    _capture_wake.set()
    print(f"[*] El profesor está observando/controlando.")
    global _input_ultimo_q
    _input_ultimo_q = -1   # el panel empieza a numerar de nuevo
    if _ES_WAYLAND and _VIGIA_INPUT is not None:
        # La disposición de monitores puede haber cambiado (proyector, etc.).
        threading.Thread(target=_actualizar_mapa_abs, daemon=True).start()
    # Enviar resolución real de pantalla para que el profesor mapee coordenadas
    # correctamente. Se usa la geometría que ya conoce el bucle de captura: abrir
    # un capturador nuevo aquí costaba un handshake completo del portal
    # ScreenCast (~0,5 s) justo al pulsar «ver/controlar».
    try:
        global _mon_left, _mon_top
        if _mon_valido:
            sio.emit('screen_info', {'w': _mon_width, 'h': _mon_height})
        else:
            _mon = screen_capture.get_monitor_geometry()
            _mon_left = _mon.get('left', 0)
            _mon_top  = _mon.get('top',  0)
            sio.emit('screen_info', {'w': _mon['width'], 'h': _mon['height']})
    except Exception:
        pass

@sio.on('viewer_stop')
def on_viewer_stop(_data):
    global _en_observacion, _view_options, _webrtc_activo
    if 'session' in _data and _data['session'] != _view_options.get('session'):
        return
    _en_observacion = False
    _webrtc_activo = False
    _view_options = {}
    _reset_input()
    _frame_window.reset()
    _capture_wake.set()
    print(f"[*] Fin de observación.")
    try:
        _cola_overlay.put_nowait({'type': 'overlay_toggle', 'enabled': False})
    except Exception:
        pass
    if WEBRTC_OK:
        _wrtc(_cerrar_webrtc(_webrtc_pc))


@sio.on('remote_frame_ack')
def on_remote_frame_ack(data):
    if data.get('session') == _view_options.get('session') and isinstance(data.get('seq'), int):
        _frame_window.acknowledge(data['seq'])
        _capture_wake.set()


@sio.on('viewer_transport')
def on_viewer_transport(data):
    global _webrtc_activo
    if not _en_observacion or data.get('session') != _view_options.get('session'):
        return
    if data.get('transport') == 'webrtc':
        # Confirmación del primer frame reproducido: nunca apagar JPEG solo
        # porque ICE conectó si el navegador aún no puede mostrar vídeo.
        _webrtc_activo = _webrtc_pc is not None
    elif data.get('transport') == 'jpeg':
        _webrtc_activo = False
        if WEBRTC_OK:
            _wrtc(_cerrar_webrtc(_webrtc_pc))
    _capture_wake.set()

@sio.on('quit_app')
def on_quit_app(_data):
    platform_utils.shutdown_system()

@sio.on('show_message')
def on_show_message(data): _cola_mensajes.put_nowait(data)

def _encolar_chat(item):
    try:
        _cola_chat.put_nowait(item)
    except queue.Full:
        pass

@sio.on('chat_open')
def on_chat_open(data):
    _encolar_chat({'op': 'open', 'messages': (data or {}).get('messages', [])})

@sio.on('chat_message')
def on_chat_message(data):
    if (data or {}).get('msg'):
        _encolar_chat({'op': 'msg', 'msg': data['msg']})

@sio.on('chat_close')
def on_chat_close(_data=None):
    _encolar_chat({'op': 'close'})

@sio.on('lock_screen')
def on_lock_screen(data):
    global _bloqueo
    _bloqueo = (True, bool((data or {}).get('agente')))

@sio.on('unlock_screen')
def on_unlock_screen(_data):
    global _bloqueo
    _bloqueo = (False, False)

@sio.on('config_update')
def on_config_update(data):
    global INTERVALO_SEG, CALIDAD_JPEG, ANCHO_IMAGEN, _LIVE_FPS_SLEEP, _LIVE_QUALITY, _WEBRTC_FPS, _stream_cfg
    _stream_cfg = normalize_config(data, _stream_cfg)
    INTERVALO_SEG  = _stream_cfg['thumb_interval']
    CALIDAD_JPEG   = _stream_cfg['thumb_quality']
    ANCHO_IMAGEN   = _stream_cfg['thumb_width']
    live_fps      = _stream_cfg['live_fps']
    _LIVE_FPS_SLEEP = 1.0 / live_fps
    _LIVE_QUALITY  = _stream_cfg['live_quality']
    _WEBRTC_FPS    = _stream_cfg['webrtc_fps']
    _capture_wake.set()
    print(f"[*] Config actualizada: intervalo={INTERVALO_SEG}s, "
          f"live={live_fps}fps, webrtc={_WEBRTC_FPS}fps")

@sio.on('class_settings')
def on_class_settings(data):
    global _prof_encima
    if isinstance(data, dict) and isinstance(data.get('teacher_on_top'), bool):
        # Lo aplica el hilo de Tk (check) sobre la ventana abierta, si la hay.
        _prof_encima = data['teacher_on_top']

_teacher_point = None
_teacher_waves = ()


@sio.on('teacher_pointer')
def on_teacher_pointer(data):
    global _teacher_point, _teacher_waves
    _teacher_point = data.get('point')
    if _teacher_point is None:
        _teacher_waves = ()
    elif data.get('click'):
        # Conservar el lugar del clic aunque llegue un movimiento antes del repintado.
        _teacher_waves = (*_teacher_waves[-2:], (time.monotonic(), _teacher_point))


@sio.on('teacher_screen')
def on_teacher_screen(data):
    if not data.get('activa'):
        on_teacher_pointer({})
    _poner_profesor(data)

@sio.on('teacher_stream_start')
def on_teacher_stream_start(data):
    if not _AV_OK:
        return
    codec = 'vp8' if str(data.get('codec', 'h264')).lower() == 'vp8' else 'h264'
    print(f"[*] Pantalla del profesor por vídeo {codec.upper()} "
          f"{data.get('w')}x{data.get('h')}")
    _stream_put(('start', codec))

@sio.on('teacher_stream_chunk')
def on_teacher_stream_chunk(data):
    if not _AV_OK:
        return
    datos = data.get('d')
    if isinstance(datos, (bytes, bytearray, memoryview)):
        _stream_put(('chunk', bytes(datos), bool(data.get('k'))))

@sio.on('teacher_stream_stop')
def on_teacher_stream_stop(_data=None):
    on_teacher_pointer({})
    if _AV_OK:
        _stream_put(('stop',))
    else:
        _poner_profesor({'activa': False})

@sio.on('exec_command')
def on_exec_command(data):
    cmd = data.get('command', '').strip()
    if cmd:
        _consola.ejecutar(cmd, data.get('cmd_id', ''))

@sio.on('consola')
def on_consola(data):
    """Terminal interactiva con los permisos del alumno (vigia_terminal.py)."""
    _consola.recibir(data)

def _tk_clipboard(text=None):
    if not TK_OK:
        return None
    reply = queue.Queue(maxsize=1)
    try:
        _cola_clipboard_req.put_nowait((text, reply, _view_options.get('session'), time.monotonic() + 2))
        return reply.get(timeout=2)
    except (queue.Empty, queue.Full):
        return None


def _read_clipboard():
    return platform_utils.get_clipboard_text(_xdo_env) or _tk_clipboard() or ''


def _clipboard_reply(data, **result):
    if (_view_options.get('mode') == 'control'
            and data.get('session') == _view_options.get('session')):
        if len(result.get('text', '')) > 500000:
            result = {'error': 'El texto supera los 500 000 caracteres.'}
        sio.emit('clipboard_data', {'session': data.get('session'),
                                    'id': data.get('id'), **result})


def _clipboard_input(data):
    """El worker ordena Ctrl+C/X, lectura y pegado con el resto del teclado."""
    session = data.get('session')
    if not session or session != _view_options.get('session') or _view_options.get('mode') != 'control':
        return
    if data['type'] == 'paste_text':
        text = data.get('text')
        if not isinstance(text, str) or not text or len(text) > 500000 or '\x00' in text:
            return _clipboard_reply(data, error='Texto vacío, demasiado largo o no válido.')
        written = (platform_utils.IS_LINUX and platform_utils.write_clipboard_linux(text, _xdo_env))
        if not written and not _tk_clipboard(text):
            return _clipboard_reply(data, error='No se pudo escribir en el portapapeles del alumno.')
        if session == _view_options.get('session'):
            _procesar_input({'type': 'keycombo', 'combo': 'ctrl+v'})
            _clipboard_reply(data, pasted=True)
        return

    before = _read_clipboard()
    revision = platform_utils.clipboard_revision()
    if session != _view_options.get('session'):
        return
    _procesar_input({'type': 'keycombo', 'combo': 'ctrl+x' if data.get('cut') else 'ctrl+c'})
    # Las aplicaciones publican la selección de forma asíncrona. No transferir
    # el contenido anterior si Ctrl+C no produjo texto (p. ej. en un terminal).
    for delay in (.04, .06, .1, .16):
        time.sleep(delay)
        if session != _view_options.get('session'):
            return
        text = _read_clipboard()
        if text and (text != before or platform_utils.clipboard_revision() != revision):
            return _clipboard_reply(data, text=text)
    _clipboard_reply(data, unchanged=True)


@sio.on('get_clipboard')
def on_get_clipboard(data):
    if _view_options.get('mode') != 'control':
        return
    session = data.get('session', _view_options.get('session'))
    if session == _view_options.get('session'):
        _clipboard_reply(dict(data, session=session), text=_read_clipboard())


# ── WebRTC Socket.IO handlers ─────────────────────────────────────────────────
if WEBRTC_OK:
    _negotiation_lock = asyncio.Lock()

    @sio.on('webrtc_offer')
    def on_webrtc_offer(data):
        async def negotiate():
            async with _negotiation_lock:
                try:
                    await _procesar_offer(data)
                except Exception as e:
                    print(f"  [WebRTC] Negociación: {e}")
                    if data.get('session') == _view_options.get('session'):
                        await _cerrar_webrtc(_webrtc_pc)
        _wrtc(negotiate())

    def _preferir_h264(pc):
        """Pone H.264 delante de VP8 en la negociación de códecs.

        aiortc respeta el orden que propone el navegador (Chrome pone VP8
        primero) salvo que el transceiver declare preferencias. VP8 queda al
        final de la lista, así que si el navegador no ofreciera H.264 —una
        compilación de Chromium sin códecs propietarios— la negociación sigue
        funcionando con VP8. Debe llamarse ANTES de setRemoteDescription.
        """
        if not WEBRTC_H264:
            return
        try:
            from aiortc import RTCRtpSender
            caps = RTCRtpSender.getCapabilities('video').codecs
            h264 = [c for c in caps if c.mimeType.lower() == 'video/h264']
            resto = [c for c in caps if c.mimeType.lower() != 'video/h264']
            if not h264:
                return
            for t in pc.getTransceivers():
                if t.kind == 'video':
                    t.setCodecPreferences(h264 + resto)
        except Exception as e:
            print(f"  [!] No se pudo preferir H.264: {e}")

    async def _procesar_offer(data):
        global _webrtc_pc, _webrtc_track, _webrtc_prof, _webrtc_activo, _pending_ice
        session = data.get('session')
        if not _en_observacion or session != _view_options.get('session'):
            return
        await _cerrar_webrtc(_webrtc_pc)
        if not _en_observacion or session != _view_options.get('session'):
            return

        prof_sid = data.get('prof_sid')
        _webrtc_prof = prof_sid

        # El aula es una LAN: los candidatos locales evitan esperar al STUN
        # público cuando Internet está filtrado o no está disponible.
        pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        _webrtc_pc = pc
        _webrtc_track = ScreenStreamTrack()
        pc._vigia_track = _webrtc_track
        pc._vigia_session = session
        pc.addTrack(_webrtc_track)
        _preferir_h264(pc)

        @pc.on("datachannel")
        def on_dc(channel):
            # Acepta ambos canales: vigia-mouse (ratón, UDP-like) y vigia-input (teclado, fiable)
            @channel.on("message")
            def on_msg(msg):
                if (pc is not _webrtc_pc or session != _view_options.get('session')
                        or _view_options.get('mode') != 'control'):
                    return
                try: on_do_input(json.loads(msg))
                except Exception: pass

        @pc.on("iceconnectionstatechange")
        async def on_ice_state():
            global _webrtc_activo
            if pc is not _webrtc_pc:
                return
            state = pc.iceConnectionState
            if state in ('connected', 'completed') and not _view_options.get('frame_ack'):
                # Compatibilidad con paneles antiguos que no confirman vídeo.
                _webrtc_activo = True
            elif state in ("failed", "closed", "disconnected"):
                _webrtc_activo = False
                _capture_wake.set()

        await pc.setRemoteDescription(RTCSessionDescription(**data['sdp']))
        pending, _pending_ice = _pending_ice, []
        for candidate in pending:
            if candidate.get('session') == session:
                await _add_ice(pc, candidate['candidate'])
        answer = await pc.createAnswer()
        await pc.setLocalDescription(answer)
        if pc is not _webrtc_pc or not _en_observacion or session != _view_options.get('session'):
            await _cerrar_webrtc(pc)
            return
        sio.emit('webrtc_answer', {
            'prof_sid': prof_sid,
            'session': session,
            'sdp': {'sdp': pc.localDescription.sdp, 'type': pc.localDescription.type}
        })

    @sio.on('webrtc_ice')
    def on_webrtc_ice(data):
        c = data.get('candidate')
        if not c or data.get('session') != _view_options.get('session'):
            return
        pc = _webrtc_pc
        if pc and pc._vigia_session == data.get('session') and pc.remoteDescription:
            _wrtc(_add_ice(pc, c))
        elif len(_pending_ice) < 64:
            _pending_ice.append(data)

    async def _add_ice(pc, c):
        from aioice.candidate import Candidate as AioiceCand
        try:
            raw = c.get('candidate', '').replace('candidate:', '', 1)
            if not raw: return
            ac = AioiceCand.from_sdp(raw)
            from aiortc import RTCIceCandidate
            rtc_c = RTCIceCandidate(
                component=ac.component, foundation=ac.foundation,
                ip=ac.host, port=ac.port, priority=ac.priority,
                protocol=ac.transport.lower(), type=ac.type,
                sdpMid=c.get('sdpMid'), sdpMLineIndex=c.get('sdpMLineIndex'),
            )
            if pc is _webrtc_pc: await pc.addIceCandidate(rtc_c)
        except Exception:
            pass  # Candidatos inválidos/tardíos: ignorar silenciosamente

    async def _cerrar_webrtc(pc):
        global _webrtc_pc, _webrtc_track, _webrtc_activo, _webrtc_prof
        if pc is None:
            return
        if pc is _webrtc_pc:
            _webrtc_pc = None; _webrtc_track = None
            _webrtc_activo = False; _webrtc_prof = None
            _capture_wake.set()
        track = getattr(pc, '_vigia_track', None)
        if track:
            track.stop()
        await pc.close()

# ── Overlay pizarra (cliente) ───────────────────────────────────────────────
# Click-through ahora delegado a platform_utils.set_clickthrough()

# ── Tema visual (el mismo del panel del profesor) ──────────────────────────
# Colores del tema OSCURO del panel (templates/dashboard.html, :root dark) y su
# acento lima. Tk no tiene transparencias: los «-soft» del panel se calculan
# mezclando el color con su fondo (_mezcla). Cualquier ventana nueva del
# alumno debe usar _T y los ayudantes _ui_* para no desentonar.
def _mezcla(color, alfa, fondo):
    c = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    f = [int(fondo[i:i + 2], 16) for i in (1, 3, 5)]
    return '#%02x%02x%02x' % tuple(round(alfa * a + (1 - alfa) * b) for a, b in zip(c, f))


class _T:
    BG        = '#0d0e10'   # fondo
    BG_SOFT   = '#141619'   # barras y zonas hundidas
    CARD      = '#1a1d21'   # tarjetas y ventanas
    CARD_2    = '#22262b'   # elevado / hover
    FIELD     = '#111316'   # campos de texto
    BORDER    = '#2a2e35'
    BORDER_STRONG = '#636a75'
    TEXT      = '#eceef1'
    TEXT_2    = '#c9ced6'
    MUTED     = '#9ba3ae'
    FAINT     = '#858d98'
    ACCENT    = '#c3f53c'
    ON_ACCENT = '#0d0e10'
    ACCENT_HOVER = '#d2f86a'
    ACCENT_SOFT = _mezcla('#c3f53c', .12, '#1a1d21')
    GREEN     = '#3ecf8e'
    RED       = '#ff6b5b'
    RED_SOFT  = _mezcla('#ff6b5b', .14, '#0d0e10')
    LIVE_BG, LIVE_BORDER, LIVE_TEXT = '#1f1311', '#4a201b', '#ffb4ab'
    SCREEN    = '#0b0c0e'
    CODE_BG   = '#0a0b0d'
    CODE_OUT  = '#b5d3a5'
    # Familias: las del panel si están instaladas; si no, la mejor del sistema.
    UI   = 'Segoe UI'
    MONO = 'DejaVu Sans Mono'


_UI_FAMILIAS = ('Geist', 'Inter', 'Segoe UI Variable Text', 'Segoe UI',
                'Noto Sans', 'Cantarell', 'Ubuntu', 'DejaVu Sans')
_MONO_FAMILIAS = ('Geist Mono', 'JetBrains Mono', 'Cascadia Code', 'Fira Code',
                  'Ubuntu Mono', 'Noto Sans Mono', 'DejaVu Sans Mono', 'Consolas')


def _ui_init(root):
    """Elige las fuentes disponibles (necesita una raíz Tk ya creada)."""
    try:
        import tkinter.font as tkfont
        hay = set(tkfont.families(root))
        _T.UI = next((f for f in _UI_FAMILIAS if f in hay), _T.UI)
        _T.MONO = next((f for f in _MONO_FAMILIAS if f in hay), _T.MONO)
    except Exception:
        pass


def _f(size=10, peso='normal'):
    return (_T.UI, size, peso)


def _fm(size=10, peso='normal'):
    return (_T.MONO, size, peso)


def _ui_boton(padre, texto, comando, tipo='secundario', **kw):
    """Botón con el aspecto del panel: «primario» (lima), «secundario»
    (contorno), «fantasma» (sin fondo) o «peligro»."""
    estilos = {
        'primario':   (_T.ACCENT, _T.ON_ACCENT, _T.ACCENT_HOVER, _T.ACCENT),
        'secundario': (_T.CARD, _T.TEXT_2, _T.CARD_2, _T.BORDER),
        'fantasma':   (_T.CARD, _T.MUTED, _T.CARD_2, _T.CARD),
        'peligro':    (_T.CARD, _T.RED, _T.RED_SOFT, _T.BORDER),
    }
    bg, fg, hover, borde = estilos.get(tipo, estilos['secundario'])
    bg = kw.pop('bg', bg)
    b = tk.Button(padre, text=texto, command=comando, bg=bg, fg=fg,
                  activebackground=hover, activeforeground=fg, relief='flat',
                  bd=0, highlightthickness=1, highlightbackground=borde,
                  highlightcolor=borde, cursor='hand2',
                  font=kw.pop('font', _f(10, 'bold' if tipo == 'primario' else 'normal')),
                  padx=kw.pop('padx', 14), pady=kw.pop('pady', 6), **kw)
    b.bind('<Enter>', lambda _e: b.config(bg=hover))
    b.bind('<Leave>', lambda _e: b.config(bg=bg))
    return b


def _ui_cabecera(padre, titulo, subtitulo='', chip=None, bg=None):
    """Barra superior como la del panel: marca VIGIA, título, subtítulo en
    gris y un «chip» opcional (texto, fg, fondo, borde). Devuelve el marco
    derecho para añadir botones."""
    bg = bg or _T.BG_SOFT
    barra = tk.Frame(padre, bg=bg)
    barra.pack(fill='x', side='top')
    dentro = tk.Frame(barra, bg=bg, padx=16, pady=11)
    dentro.pack(fill='x')
    tk.Label(dentro, text='VIGIA', bg=bg, fg=_T.ACCENT,
             font=_fm(9, 'bold')).pack(side='left', padx=(0, 12))
    tk.Frame(dentro, bg=_T.BORDER, width=1, height=18).pack(side='left', padx=(0, 12))
    textos = tk.Frame(dentro, bg=bg)
    textos.pack(side='left')
    tk.Label(textos, text=titulo, bg=bg, fg=_T.TEXT, font=_f(11, 'bold')).pack(anchor='w')
    if subtitulo:
        tk.Label(textos, text=subtitulo, bg=bg, fg=_T.MUTED, font=_f(9)).pack(anchor='w')
    if chip:
        texto, cfg, cbg, cborde = chip
        tk.Label(dentro, text=texto, bg=cbg, fg=cfg, font=_fm(8, 'bold'), padx=9, pady=2,
                 highlightthickness=1, highlightbackground=cborde).pack(side='left', padx=12)
    derecha = tk.Frame(dentro, bg=bg)
    derecha.pack(side='right')
    tk.Frame(barra, bg=_T.BORDER, height=1).pack(fill='x')
    return derecha


def _ui_campo(padre, **kw):
    """tk.Text con el aspecto de un campo del panel (borde que se ilumina)."""
    return tk.Text(padre, bg=_T.FIELD, fg=_T.TEXT, insertbackground=_T.TEXT,
                   selectbackground=_T.ACCENT_SOFT, selectforeground=_T.TEXT,
                   relief='flat', bd=0, highlightthickness=1,
                   highlightbackground=_T.BORDER, highlightcolor=_T.ACCENT,
                   font=kw.pop('font', _f(11)), padx=kw.pop('padx', 10),
                   pady=kw.pop('pady', 8), **kw)


def _ui_scrollbar(padre, **kw):
    return tk.Scrollbar(padre, bg=_T.CARD_2, troughcolor=_T.BG_SOFT,
                        activebackground=_T.BORDER_STRONG, relief='flat', bd=0,
                        highlightthickness=0, elementborderwidth=0, width=10, **kw)


def _ui_centrar(top, w, h):
    try:
        top.update_idletasks()
        x = max(0, (top.winfo_screenwidth() - w) // 2)
        y = max(0, (top.winfo_screenheight() - h) // 3)
        top.geometry(f'{w}x{h}+{x}+{y}')
    except tk.TclError:
        top.geometry(f'{w}x{h}')


# ── Interfaz UI ──────────────────────────────────────────────────────────────
def _pointer_sprite(frame=None):
    """Aro o fotograma de onda con bordes suavizados a 4×."""
    from PIL import ImageDraw, ImageFilter
    size = 56 if frame is None else 112
    scale = 4
    center = size * scale // 2
    sprite = Image.new('RGBA', (2 * center, 2 * center))
    draw = ImageDraw.Draw(sprite)

    def circle(radius, color, width=0):
        r = round(radius * scale)
        rect = (center - r, center - r, center + r - 1, center + r - 1)
        if width:
            draw.ellipse(rect, outline=color, width=round(width * scale))
        else:
            draw.ellipse(rect, fill=color)

    if frame is None:
        circle(17, (255, 24, 80, 135), 6)
        glow = sprite.getchannel('A').filter(ImageFilter.GaussianBlur(3 * scale))
        sprite = Image.new('RGBA', sprite.size, '#ff2058')
        sprite.putalpha(glow)
        draw = ImageDraw.Draw(sprite)
        circle(16, (54, 7, 37, 145), 1)
        circle(15, 'white', 1.5)
        circle(13.5, '#ff2058', 3)
        circle(10.5, (255, 255, 255, 215), 1)
        circle(4, 'white')
        circle(2.75, '#ff2058')
    else:
        t = frame / 20
        radius = 15 + 37 * (1 - (1 - t) ** 2)
        alpha = round(255 * (1 - t))
        circle(radius, (255, 255, 255, alpha), 1.5)
        circle(radius - 1.5, (255, 32, 88, alpha), 3.5 - 2 * t)
    return sprite.resize((size, size), Image.LANCZOS)


class _VentanaProfesor:
    def __init__(self, root):
        self.top = tk.Toplevel(root); self.top.title("VIGIA · Pantalla del profesor"); self.top.configure(bg=_T.SCREEN)
        if platform_utils.IS_WINDOWS:
            self.top.state('zoomed')
        else:
            self.top.attributes('-zoomed', True)
        self.encima = None
        self.fijar_encima(_prof_encima)
        _ui_cabecera(self.top, 'Pantalla del profesor',
                     'El profesor está compartiendo su pantalla',
                     chip=('●  EN DIRECTO', _T.LIVE_TEXT, _T.LIVE_BG, _T.LIVE_BORDER))
        self._label = tk.Canvas(self.top, bg=_T.SCREEN, highlightthickness=0, bd=0)
        self._image_id = self._label.create_image(0, 0)
        self._point = None
        self._sprites = {}
        self._waves = [self._label.create_image(0, 0, state='hidden') for _ in range(3)]
        self._pointer_id = self._label.create_image(0, 0, state='hidden')
        self._wave_frames = []
        self._label.pack(expand=True, fill='both')
        self._foto = None
        self._img_raw = None   # PIL Image original sin redimensionar
        # Tamaño de partida para el descodificador hasta que llegue <Configure>
        # (la ventana se abre maximizada).
        _prof_destino[0] = self.top.winfo_screenwidth()
        _prof_destino[1] = self.top.winfo_screenheight()
        self._after_id = None  # ID del after de redibujado pendiente
        self.top.protocol("WM_DELETE_WINDOW", self.destruir)
        self.top.bind('<Configure>', self._on_resize)

    def puntero(self, point, force=False):
        now = time.monotonic()
        frames = [(int((now - start) * 30), pos) for start, pos in _teacher_waves
                  if 0 <= now - start < 20 / 30]
        if not self._foto or not self.top.winfo_exists():
            return
        if not force and point == self._point and frames == self._wave_frames:
            return
        self._point, self._wave_frames = point, frames
        cx, cy = self._label.coords(self._image_id)

        def place(item, pos, frame=None):
            if frame not in self._sprites:
                self._sprites[frame] = ImageTk.PhotoImage(_pointer_sprite(frame))
            x = cx + (pos[0] - 0.5) * self._foto.width()
            y = cy + (pos[1] - 0.5) * self._foto.height()
            self._label.coords(item, round(x), round(y))
            self._label.itemconfigure(item, image=self._sprites[frame], state='normal')

        for i, item in enumerate(self._waves):
            if i < len(frames):
                frame, pos = frames[i]
                place(item, pos, frame)
            else:
                self._label.itemconfigure(item, state='hidden')
        if point is None:
            self._label.itemconfigure(self._pointer_id, state='hidden')
        else:
            place(self._pointer_id, point)

    def _on_resize(self, event):
        # Publicar el tamaño útil para que el descodificador de vídeo escale
        # con swscale (una pasada SIMD) en vez de dejárselo a PIL aquí.
        _prof_destino[0] = max(self._label.winfo_width(), 1)
        _prof_destino[1] = max(self._label.winfo_height(), 1)
        if self._img_raw is None: return
        if self._after_id: self.top.after_cancel(self._after_id)
        self._after_id = self.top.after(120, self._render)

    def _render(self):
        self._after_id = None
        if self._img_raw is None: return
        try:
            w = max(self._label.winfo_width(), 1)
            h = max(self._label.winfo_height(), 1)
            img = self._img_raw
            # Escalar solo si hace falta de verdad. Redimensionar con LANCZOS en
            # CADA frame (10 fps) se comía un núcleo del equipo del alumno y
            # dejaba la imagen del profesor a tirones; BILINEAR sobre una imagen
            # que ya viene casi al tamaño de la ventana es visualmente igual.
            escala = min(w / img.width, h / img.height)
            if escala < 0.98:
                destino = (max(1, int(img.width * escala)),
                           max(1, int(img.height * escala)))
                img = img.resize(destino, Image.BILINEAR, reducing_gap=2.0)
            self._foto = ImageTk.PhotoImage(img)
            self._label.coords(self._image_id, w // 2, h // 2)
            self._label.itemconfigure(self._image_id, image=self._foto)
            self.puntero(_teacher_point, force=True)
        except: pass

    def actualizar_pil(self, img):
        """Fotograma ya descodificado (vía vídeo comprimido): solo pintarlo."""
        self._img_raw = img
        self._render()

    def actualizar(self, b64):
        try:
            if not b64 or ',' not in b64:
                return
            img = Image.open(io.BytesIO(base64.b64decode(b64.split(',', 1)[1])))
            # draft(): el decodificador JPEG entrega la imagen ya reducida (1/2,
            # 1/4…) directamente desde los coeficientes DCT. Descomprimir a
            # tamaño completo para luego encoger era el grueso del coste.
            w = max(self.top.winfo_width(), 1)
            h = max(self.top.winfo_height(), 1)
            try:
                img.draft('RGB', (w, h))
            except Exception:
                pass
            img.load()
            self._img_raw = img
            self._render()
        except Exception as e:
            print(f"  [!] Error actualizando pantalla del profesor: {e}")

    def fijar_encima(self, encima):
        """Siempre encima (el profesor lo exige) o ventana normal que el alumno
        puede dejar detrás de las suyas."""
        encima = bool(encima)
        if encima == self.encima:
            return
        self.encima = encima
        try:
            self.top.attributes('-topmost', encima)
            if encima:
                self.top.lift()
        except tk.TclError:
            pass

    def destruir(self): self.top.destroy()

def _render_html_mensaje(txt, html_src, prefijo=''):
    """Renderiza un subconjunto de HTML (negrita, cursiva, subrayado, listas,
    enlaces, títulos, colores, código) en un tk.Text usando tags de estilo.
    Es el formato que genera el compositor contenteditable del dashboard.

    `prefijo` distingue los tags de cada llamada: el chat pinta muchos mensajes
    en el MISMO Text y, sin él, el estilo «st0» de un mensaje nuevo cambiaba el
    de los anteriores. Los bloques <pre> salen con aspecto de consola."""
    from html.parser import HTMLParser

    class _R(HTMLParser):
        _H = {'h1': 18, 'h2': 15, 'h3': 13, 'h4': 12}

        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.bold = 0; self.italic = 0; self.under = 0
            self.strike = 0; self.mono = 0; self.pre = 0; self.bloque = 0
            self.sizes = [11]; self.colors = [_T.TEXT]
            self.lists = []          # [tipo, contador] por nivel (ul/ol)
            self.href = None; self._nlink = 0
            self.elems = []          # pila (tag, ops_de_deshacer)
            self.tags = {}           # estilo → nombre de tag ya configurado

        def _linestart(self):
            return txt.index('end-1c').split('.')[1] == '0'

        def _nl(self):
            if not self._linestart():
                txt.insert('end', '\n')

        def _emit(self, s):
            if not s:
                return
            key = (self.bold > 0, self.italic > 0, self.under > 0,
                   self.strike > 0, self.mono > 0, self.sizes[-1], self.colors[-1])
            name = self.tags.get(key)
            if name is None:
                name = f'{prefijo}st{len(self.tags)}'
                fam = _T.MONO if self.mono else _T.UI
                style = (('bold ' if self.bold else '') +
                         ('italic' if self.italic else '')).strip() or 'normal'
                color = self.colors[-1]
                try: txt.winfo_rgb(color)
                except Exception: color = _T.TEXT
                txt.tag_configure(name, font=(fam, self.sizes[-1], style),
                                  foreground=color,
                                  underline=bool(self.under),
                                  overstrike=bool(self.strike))
                self.tags[key] = name
            tags = (name,)
            if self.bloque:
                tags += ('vigia_consola',)
            elif self.mono:
                tags += ('vigia_codigo',)
            if self.href:
                ln = f'{prefijo}lnk{self._nlink}'; self._nlink += 1
                txt.tag_configure(ln, foreground=_T.ACCENT, underline=True)
                url = self.href
                txt.tag_bind(ln, '<Button-1>',
                             lambda _e, u=url: __import__('webbrowser').open(u))
                txt.tag_bind(ln, '<Enter>', lambda _e: txt.config(cursor='hand2'))
                txt.tag_bind(ln, '<Leave>', lambda _e: txt.config(cursor=''))
                tags = tags + (ln,)
            txt.insert('end', s, tags)

        @staticmethod
        def _color_de(attrs):
            c = attrs.get('color')
            m = re.search(r'(?:^|;)\s*color\s*:\s*([^;]+)', attrs.get('style', ''))
            if m: c = m.group(1).strip()
            if not c: return None
            m = re.match(r'rgba?\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)', c)
            if m: c = '#%02x%02x%02x' % tuple(int(v) for v in m.groups())
            return c

        def handle_starttag(self, tag, attrs):
            a = dict(attrs); undo = []
            if tag in ('b', 'strong'): self.bold += 1; undo.append('bold')
            elif tag in ('i', 'em'): self.italic += 1; undo.append('italic')
            elif tag in ('u', 'ins'): self.under += 1; undo.append('under')
            elif tag in ('s', 'strike', 'del'): self.strike += 1; undo.append('strike')
            elif tag in ('code', 'tt', 'kbd'): self.mono += 1; undo.append('mono')
            elif tag == 'pre':
                self._nl(); self.mono += 1; self.pre += 1; self.bloque += 1
                undo += ['mono', 'pre', 'bloque']
            elif tag in self._H:
                self._nl(); self.bold += 1; self.sizes.append(self._H[tag])
                undo += ['bold', 'size']
            elif tag in ('p', 'div', 'blockquote', 'tr'):
                self._nl()
            if re.search(r'white-space\s*:\s*pre(?!-line)', a.get('style', '')):
                # <span style="white-space:pre">\t</span>: así protege el
                # compositor las tabulaciones (y Chrome sus «tab spans»).
                self.pre += 1; undo.append('pre')
            elif tag == 'br':
                txt.insert('end', '\n')
            elif tag in ('ul', 'ol'):
                self._nl(); self.lists.append([tag, 0]); undo.append('list')
            elif tag == 'li':
                self._nl()
                indent = '   ' * max(0, len(self.lists) - 1)
                if self.lists and self.lists[-1][0] == 'ol':
                    self.lists[-1][1] += 1
                    self._emit(f'{indent}{self.lists[-1][1]}. ')
                else:
                    self._emit(f'{indent}• ')
            elif tag == 'a':
                self.href = a.get('href'); undo.append('href')
            c = self._color_de(a)
            if c:
                self.colors.append(c); undo.append('color')
            self.elems.append((tag, undo))

        def handle_endtag(self, tag):
            for i in range(len(self.elems) - 1, -1, -1):
                if self.elems[i][0] == tag:
                    _t, undo = self.elems.pop(i)
                    for op in undo:
                        if op == 'bold': self.bold -= 1
                        elif op == 'italic': self.italic -= 1
                        elif op == 'under': self.under -= 1
                        elif op == 'strike': self.strike -= 1
                        elif op == 'mono': self.mono -= 1
                        elif op == 'pre': self.pre -= 1
                        elif op == 'bloque': self.bloque -= 1
                        elif op == 'size': self.sizes.pop()
                        elif op == 'color': self.colors.pop()
                        elif op == 'list': self.lists and self.lists.pop()
                        elif op == 'href': self.href = None
                    break
            if tag in ('p', 'div', 'blockquote', 'tr', 'li', 'ul', 'ol',
                       'pre', 'h1', 'h2', 'h3', 'h4'):
                self._nl()

        def handle_data(self, data):
            if self.pre:
                self._emit(data)
                return
            # Colapsar solo el espacio en blanco del HTML: las tabulaciones
            # y los &nbsp; los ha escrito el profesor y deben llegar tal cual.
            s = re.sub(r'[ \n\r\f\v]+', ' ', data)
            if self._linestart():
                s = s.lstrip(' ')
            self._emit(s)

    # Consola (bloques <pre>) y código en línea: fondo propio, por encima del
    # color de cada tramo (tag_raise: gana el tag más alto).
    txt.tag_configure('vigia_consola', background=_T.CODE_BG, foreground=_T.CODE_OUT,
                      font=_fm(10), lmargin1=12, lmargin2=12,
                      rmargin=12, spacing1=1, spacing3=1)
    txt.tag_configure('vigia_codigo', background=_T.CODE_BG, foreground=_T.ACCENT,
                      font=_fm(10))
    _R().feed(html_src)
    txt.tag_raise('vigia_codigo')
    txt.tag_raise('vigia_consola')


def _guardar_adjunto(att, descargas=None):
    """Guarda un adjunto {name, data base64} en Descargas sin pisar nada y
    devuelve la ruta."""
    import pathlib
    descargas = descargas or platform_utils.get_downloads_dir()
    nombre = os.path.basename(str(att.get('name') or 'archivo')) or 'archivo'
    dest = descargas / nombre
    counter = 1
    while dest.exists():
        p = pathlib.Path(nombre)
        dest = descargas / f"{p.stem}_{counter}{p.suffix}"
        counter += 1
    dest.write_bytes(base64.b64decode(att['data']))
    return dest


class _VentanaChat:
    """Conversación con el profesor (chat), con el aspecto del panel: burbujas
    (las del alumno a la derecha en lima suave, las del profesor a la
    izquierda), adjuntos y un campo de escritura. RESPALDO de ui/chat.html
    (vigia_ui.py) para equipos sin WebKit2GTK.

    Enter envía (Mayús+Enter: salto de línea). No va siempre encima: un
    mensaje nuevo del profesor la trae al frente un momento."""

    MAX_BYTES = 10 * 1024 * 1024
    ANCHO_BURBUJA = 0.78          # fracción del ancho de la conversación

    def __init__(self, root):
        import tkinter.font as tkfont
        self.root = root
        self._n = 0                 # contador de mensajes (prefijo de tags)
        self._vistos = set()        # ids ya pintados
        self._adjuntos = []         # [(ruta, tamaño)] pendientes de enviar
        self._burbujas = []         # [(Text, ancho_px_natural)] para reajustar
        self._fuente = tkfont.Font(font=_f(11))
        t = self.top = tk.Toplevel(root)
        t.title('VIGIA · Chat con el profesor')
        t.configure(bg=_T.CARD)
        _ui_centrar(t, 560, 660)
        t.minsize(400, 420)
        t.protocol('WM_DELETE_WINDOW', self.ocultar)

        _ui_cabecera(t, 'Chat con el profesor', 'Escribe tus dudas o envía archivos')

        # ── Pie (se empaqueta antes que la conversación para que no se oculte)
        pie = tk.Frame(t, bg=_T.BG_SOFT)
        pie.pack(fill='x', side='bottom')
        tk.Frame(pie, bg=_T.BORDER, height=1).pack(fill='x')
        barra = tk.Frame(pie, bg=_T.BG_SOFT, padx=12, pady=8)
        barra.pack(fill='x')
        _ui_boton(barra, '📎  Adjuntar', self._elegir_archivos, 'secundario',
                  font=_f(9), padx=10, pady=3).pack(side='left', padx=(0, 6))
        self.lbl_adj = tk.Label(barra, text='', bg=_T.BG_SOFT, fg=_T.MUTED,
                                font=_f(9), anchor='w')
        self.lbl_adj.pack(side='left', fill='x', expand=True)
        fila = tk.Frame(pie, bg=_T.BG_SOFT, padx=12)
        fila.pack(fill='x')
        self.entrada = _ui_campo(fila, height=3, wrap='word')
        self.entrada.pack(side='left', fill='both', expand=True)
        _ui_boton(fila, 'Enviar', self.enviar, 'primario', padx=18
                  ).pack(side='left', padx=(8, 0), fill='y')
        self.lbl_ayuda = tk.Label(pie, text='', bg=_T.BG_SOFT, fg=_T.FAINT,
                                  font=_f(8), anchor='w', padx=12, pady=6)
        self.lbl_ayuda.pack(fill='x')
        self.entrada.bind('<Return>', self._tecla_enter)

        # ── Conversación desplazable
        marco = tk.Frame(t, bg=_T.BG_SOFT)
        marco.pack(fill='both', expand=True)
        self.lienzo = tk.Canvas(marco, bg=_T.BG_SOFT, highlightthickness=0, bd=0)
        sb = _ui_scrollbar(marco, orient='vertical', command=self.lienzo.yview)
        sb.pack(side='right', fill='y')
        self.lienzo.pack(side='left', fill='both', expand=True)
        self.lienzo.configure(yscrollcommand=sb.set)
        self.lista = tk.Frame(self.lienzo, bg=_T.BG_SOFT, padx=14, pady=10)
        self._ventana_lista = self.lienzo.create_window(0, 0, window=self.lista, anchor='nw')
        self.lista.bind('<Configure>', lambda _e: self.lienzo.configure(
            scrollregion=self.lienzo.bbox('all')))
        self.lienzo.bind('<Configure>', self._al_redimensionar)
        self._redim_id = None
        for ev in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
            t.bind(ev, self._rueda, add='+')
        self._vacio = None
        self._mostrar_vacio()
        self.lbl_ayuda.config(text='Enter envía · Mayús+Enter salto de línea')
        self.entrada.focus_set()

    # ── Disposición ─────────────────────────────────────────────────────────
    def _al_redimensionar(self, e):
        self.lienzo.itemconfigure(self._ventana_lista, width=e.width)
        if self._redim_id:
            self.top.after_cancel(self._redim_id)
        self._redim_id = self.top.after(120, self._reajustar_todo)

    def _reajustar_todo(self):
        self._redim_id = None
        for txt, natural in self._burbujas:
            self._ajustar(txt, natural)

    def _ancho_max(self):
        ancho = self.lienzo.winfo_width()
        if ancho < 50:
            ancho = 520
        return max(160, int((ancho - 28) * self.ANCHO_BURBUJA) - 26)

    def _ajustar(self, txt, natural):
        """Ancho de la burbuja según su texto (las cortas, estrechas) y alto
        según las líneas que ocupa de verdad al ajustar."""
        try:
            px = min(natural, self._ancho_max())
            cero = max(1, self._fuente.measure('0'))
            txt.config(width=max(4, int(px / cero) + 1))
            txt.update_idletasks()
            lineas = txt.count('1.0', 'end-1c', 'displaylines')
            lineas = (lineas[0] if isinstance(lineas, tuple) else lineas) or 0
            txt.config(height=max(1, lineas + 1 if txt.get('end-2c') == '\n' else lineas + 1))
        except tk.TclError:
            pass

    def _rueda(self, e):
        try:
            w = self.top.winfo_containing(e.x_root, e.y_root)
        except (tk.TclError, KeyError):
            return
        if w is None or not str(w).startswith(str(self.lienzo)):
            return
        paso = -1 if (getattr(e, 'num', 0) == 4 or getattr(e, 'delta', 0) > 0) else 1
        self.lienzo.yview_scroll(paso * 3, 'units')

    def _al_final(self):
        self.top.update_idletasks()
        self.lienzo.yview_moveto(1.0)

    def _mostrar_vacio(self):
        self._vacio = tk.Label(self.lista, text='Aún no hay mensajes.\nEl profesor te escribirá aquí.',
                               bg=_T.BG_SOFT, fg=_T.FAINT, font=_f(10), justify='center')
        self._vacio.pack(pady=60)

    # ── Entrada ──────────────────────────────────────────────────────────────
    def _tecla_enter(self, e):
        if e.state & 0x1:                             # Mayús: salto de línea
            return None
        self.enviar()
        return 'break'

    def _elegir_archivos(self):
        from tkinter import filedialog
        rutas = filedialog.askopenfilenames(parent=self.top, title='Adjuntar archivos')
        total = sum(t for _r, t in self._adjuntos)
        for r in rutas or ():
            try:
                tam = os.path.getsize(r)
            except OSError:
                continue
            if total + tam > self.MAX_BYTES:
                self._nota(f'Límite de 10 MB: no se adjunta {os.path.basename(r)}')
                continue
            self._adjuntos.append((r, tam))
            total += tam
        self._pintar_adjuntos()

    def _pintar_adjuntos(self):
        nombres = [os.path.basename(r) for r, _t in self._adjuntos]
        self.lbl_adj.config(text=('📄 ' + ', '.join(nombres)) if nombres else '')

    def enviar(self):
        texto = self.entrada.get('1.0', 'end-1c')
        adjuntos = list(self._adjuntos)
        if not texto.strip() and not adjuntos:
            return
        self.entrada.delete('1.0', 'end')
        self._adjuntos = []
        self._pintar_adjuntos()

        def _tarea():
            files = []
            for ruta, tam in adjuntos:
                try:
                    with open(ruta, 'rb') as f:
                        files.append({'name': os.path.basename(ruta), 'size': tam,
                                      'type': 'application/octet-stream',
                                      'data': base64.b64encode(f.read()).decode()})
                except OSError as e:
                    print(f"  [!] Chat: no se pudo leer {ruta}: {e}")
            try:
                sio.emit('chat_reply', {'text': texto, 'code': False, 'files': files})
            except Exception as e:
                print(f"  [!] Chat: no se pudo enviar: {e}")
        # Leer y codificar archivos grandes fuera del hilo de Tk.
        threading.Thread(target=_tarea, daemon=True).start()

    # ── Conversación ─────────────────────────────────────────────────────────
    def _nota(self, texto):
        self._quitar_vacio()
        tk.Label(self.lista, text=texto, bg=_T.BG_SOFT, fg=_T.MUTED,
                 font=_f(9, 'italic')).pack(pady=4)
        self._al_final()

    def _quitar_vacio(self):
        if self._vacio is not None:
            self._vacio.destroy()
            self._vacio = None

    def cargar(self, mensajes):
        for w in self.lista.winfo_children():
            w.destroy()
        self._burbujas.clear()
        self._vistos.clear()
        self._vacio = None
        if not mensajes:
            self._mostrar_vacio()
        for m in mensajes or []:
            self.agregar(m, guardar=False)

    def agregar(self, msg, guardar=True):
        mid = msg.get('id')
        if mid is not None and mid in self._vistos:
            return
        self._vistos.add(mid)
        self._quitar_vacio()
        self._n += 1
        prof = msg.get('from') == 'prof'
        lado = 'w' if prof else 'e'
        fondo = _T.CARD_2 if prof else _T.ACCENT_SOFT
        borde = _T.BORDER if prof else fondo

        caja = tk.Frame(self.lista, bg=_T.BG_SOFT)
        caja.pack(fill='x', pady=5)
        tk.Label(caja, text=('Profesor' if prof else 'Tú') + f"  ·  {msg.get('ts', '')}",
                 bg=_T.BG_SOFT, fg=_T.FAINT, font=_f(8)).pack(anchor=lado, padx=4)
        burbuja = tk.Frame(caja, bg=fondo, padx=12, pady=8, highlightthickness=1,
                           highlightbackground=borde)
        burbuja.pack(anchor=lado, pady=(2, 0))
        self.burbuja = burbuja   # (para pruebas)

        cuerpo = msg.get('html') or ''
        if cuerpo:
            txt = tk.Text(burbuja, bg=fondo, fg=_T.TEXT, font=_f(11), wrap='word',
                          relief='flat', bd=0, highlightthickness=0, padx=0, pady=0,
                          width=10, height=1, cursor='arrow', spacing1=1, spacing3=1,
                          selectbackground=_T.BORDER_STRONG)
            try:
                txt.config(tabs=(self._fuente.measure('    '),))
            except tk.TclError:
                pass
            try:
                _render_html_mensaje(txt, cuerpo, prefijo=f'm{self._n}_')
            except Exception:
                txt.insert('end', re.sub(r'<[^>]+>', '', cuerpo))
            # Quitar el salto final que dejan los bloques (<p>, <pre>…).
            while txt.get('end-2c', 'end-1c') == '\n':
                txt.delete('end-2c', 'end-1c')
            txt.config(state='disabled')
            txt.pack(anchor='w')
            natural = 0
            for linea in txt.get('1.0', 'end-1c').split('\n'):
                natural = max(natural, self._fuente.measure(linea.replace('\t', '    ')) + 8)
            if 'vigia_consola' in txt.tag_names() and txt.tag_ranges('vigia_consola'):
                natural = 10 ** 6          # el código usa todo el ancho
            self._burbujas.append((txt, natural))
            self._ajustar(txt, natural)
            self.txt = txt   # último cuerpo (para pruebas)

        for att in msg.get('files') or []:
            nombre = att.get('name', 'archivo')
            if att.get('data') and guardar and prof:
                try:
                    dest = _guardar_adjunto(att)
                    _fila_adjunto(burbuja, nombre, dest, fondo)
                except Exception as e:
                    tk.Label(burbuja, text=f'No se pudo guardar {nombre}: {e}', bg=fondo,
                             fg=_T.RED, font=_f(9)).pack(anchor='w')
            else:
                tk.Label(burbuja, text=f'📄  {nombre}', bg=fondo, fg=_T.TEXT_2,
                         font=_f(9)).pack(anchor='w', pady=(4, 0))
        self._al_final()
        if prof and guardar:
            self.mostrar(avisar=True)

    def mostrar(self, avisar=False):
        try:
            self.top.deiconify()
            self.top.lift()
            if avisar:
                # Al frente un momento, sin quedarse siempre encima.
                self.top.attributes('-topmost', True)
                self.top.after(400, lambda: self.top.attributes('-topmost', False))
                self.top.bell()
        except tk.TclError:
            pass

    def ocultar(self):
        try:
            self.top.withdraw()
        except tk.TclError:
            pass

    def destruir(self):
        try:
            self.top.destroy()
        except tk.TclError:
            pass


class _VentanaMensaje:
    """Mensaje del profesor: tarjeta con cabecera, texto enriquecido y
    adjuntos (guardados en Descargas), con el aspecto del panel."""

    def __init__(self, root, msg):
        t = self.top = tk.Toplevel(root)
        titulo = msg.get('title') or 'Mensaje del profesor'
        t.title(f'VIGIA · {titulo}')
        t.configure(bg=_T.CARD)
        t.attributes('-topmost', True)
        t.resizable(True, True)
        _ui_cabecera(t, titulo, 'Mensaje del profesor · ' + time.strftime('%H:%M'),
                     bg=_T.BG_SOFT)
        c = tk.Frame(t, bg=_T.CARD, padx=22, pady=18)
        c.pack(fill='both', expand=True)
        body_html = msg.get('body', '')
        body_text = re.sub(r'<[^>]+>', '', body_html).strip()
        if body_text:
            txt = tk.Text(c, bg=_T.CARD, fg=_T.TEXT, font=_f(11), wrap='word',
                          height=6, width=56, relief='flat', bd=0,
                          highlightthickness=0, spacing1=2, spacing3=2,
                          selectbackground=_T.ACCENT_SOFT, cursor='arrow')
            try:
                # Tabulaciones de 4 espacios, como en el compositor del panel.
                import tkinter.font as tkfont
                txt.config(tabs=(tkfont.Font(font=txt['font']).measure('    '),))
            except Exception:
                pass
            try:
                _render_html_mensaje(txt, body_html)
            except Exception:
                txt.delete('1.0', 'end')
                txt.insert('end', body_text)
            # Altura adaptativa al contenido renderizado
            lineas = int(txt.index('end-1c').split('.')[0])
            txt.config(height=max(3, min(18, lineas + 1)), state='disabled')
            txt.pack(fill='both', expand=True)
        adjuntos = msg.get('attachments', [])
        if adjuntos:
            descargas = platform_utils.get_downloads_dir()
            tk.Label(c, text='ARCHIVOS ADJUNTOS', bg=_T.CARD, fg=_T.FAINT,
                     font=_fm(8, 'bold')).pack(anchor='w', pady=(14 if body_text else 0, 6))
            for att in adjuntos:
                try:
                    dest = _guardar_adjunto(att, descargas)
                    _fila_adjunto(c, att.get('name', 'archivo'), dest, _T.CARD)
                except Exception as exc:
                    tk.Label(c, text=f'No se pudo guardar {att.get("name", "?")}: {exc}',
                             bg=_T.CARD, fg=_T.RED, font=_f(9)).pack(anchor='w')
        pie = tk.Frame(t, bg=_T.BG_SOFT)
        pie.pack(fill='x', side='bottom')
        tk.Frame(pie, bg=_T.BORDER, height=1).pack(fill='x')
        dentro = tk.Frame(pie, bg=_T.BG_SOFT, padx=16, pady=10)
        dentro.pack(fill='x')
        b = _ui_boton(dentro, 'Aceptar', t.destroy, 'primario')
        b.pack(side='right')
        t.bind('<Return>', lambda _e: t.destroy())
        t.bind('<Escape>', lambda _e: t.destroy())
        b.focus_set()


def _fila_adjunto(padre, nombre, ruta, bg):
    """Adjunto como en el panel: chip con el nombre que abre el archivo, y la
    carpeta donde se ha guardado en gris."""
    fila = tk.Frame(padre, bg=bg)
    fila.pack(fill='x', anchor='w', pady=2)
    _ui_boton(fila, f'📄  {nombre}', lambda p=ruta: platform_utils.open_file(p),
              'secundario', font=_f(9), padx=10, pady=4).pack(side='left')
    tk.Label(fila, text=f'Guardado en {ruta.parent}', bg=bg, fg=_T.FAINT,
             font=_f(8)).pack(side='left', padx=(8, 0))
    return fila


# ── Ventanas HTML del alumno (vigia_ui.py: GTK + WebKit2GTK) ─────────────────
# Mensajes, chat y bloqueo se pintan con HTML/CSS, igual que el panel del
# profesor (ui/*.html con los mismos tokens de diseño). Van en un proceso
# aparte, como la pizarra. Si no hay GTK/WebKit2GTK (Windows, o faltan
# paquetes) se usan las ventanas Tk de siempre.
class _UiHtml:
    MAX_ARRANQUES = 3

    def __init__(self):
        self.proc = None
        self._listo = threading.Event()
        self._arranques = 0
        self.desactivada = platform_utils.IS_WINDOWS

    def _script(self):
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'vigia_ui.py')

    def disponible(self):
        """Arranca vigia_ui.py si hace falta. False = usar las ventanas Tk."""
        if self.desactivada:
            return False
        if self.proc and self.proc.poll() is None and self._listo.is_set():
            return True
        if self._arranques >= self.MAX_ARRANQUES or not os.path.exists(self._script()):
            self.desactivada = True
            return False
        self._arranques += 1
        self._listo.clear()
        try:
            env = dict(os.environ)
            env.setdefault('DISPLAY', ':0')
            self.proc = subprocess.Popen(
                [sys.executable, self._script()], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, text=True, env=env, bufsize=1,
                stderr=open(platform_utils.get_temp_path('vigia_ui.log'), 'w'))
        except Exception as e:
            print(f"  [!] Ventanas HTML no disponibles: {e}")
            self.desactivada = True
            return False
        threading.Thread(target=self._leer, args=(self.proc,), daemon=True,
                         name='vigia-ui').start()
        # GTK + WebKit cargan en ~0,5 s; solo se espera la primera vez.
        if not self._listo.wait(8) or self.proc.poll() is not None:
            codigo = self.proc.poll()
            print(f"  [!] Ventanas HTML no disponibles (código {codigo}); se usa Tk.")
            if codigo == 3:          # sin GTK/WebKit2GTK: no reintentar
                self.desactivada = True
            self._matar()
            return False
        print("  [✓] Ventanas del alumno en HTML (WebKit2GTK).")
        return True

    def enviar(self, cmd):
        if not self.disponible():
            return False
        try:
            self.proc.stdin.write(json.dumps(cmd) + '\n')
            self.proc.stdin.flush()
            return True
        except (OSError, ValueError):
            self._matar()
            return False

    def _matar(self):
        p, self.proc = self.proc, None
        if p:
            try:
                p.stdin.close()
            except Exception:
                pass
            try:
                p.wait(2)
            except Exception:
                p.kill()

    def _leer(self, proc):
        for linea in proc.stdout:
            try:
                d = json.loads(linea)
            except ValueError:
                continue
            ev = d.get('ev')
            if ev == 'listo':
                self._listo.set()
            elif ev == 'chat_enviar':
                try:
                    sio.emit('chat_reply', {'text': d.get('text', ''), 'code': False,
                                            'files': d.get('files') or []})
                except Exception as e:
                    print(f"  [!] Chat: no se pudo enviar: {e}")
            elif ev == 'abrir' and d.get('ruta'):
                # Solo archivos guardados por VIGIA en Descargas.
                ruta = os.path.realpath(d['ruta'])
                if ruta.startswith(os.path.realpath(str(platform_utils.get_downloads_dir()))):
                    platform_utils.open_file(ruta)
            elif ev == 'abrir_url':
                url = str(d.get('url') or '')
                if url.startswith(('http://', 'https://', 'mailto:')):
                    try:
                        import webbrowser
                        webbrowser.open(url)
                    except Exception:
                        pass

    def cerrar(self):
        self._matar()


_UI_HTML = _UiHtml()


def _adjuntos_para_html(files, guardar):
    """Guarda en Descargas los adjuntos con datos y devuelve la lista que se
    pasa a la página: {name, size, ruta?} (nunca los datos en base64)."""
    out = []
    for att in files or []:
        item = {'name': att.get('name', 'archivo'), 'size': att.get('size') or 0}
        if guardar and att.get('data'):
            try:
                ruta = _guardar_adjunto(att)
                item['ruta'] = str(ruta)
                item['size'] = item['size'] or ruta.stat().st_size
            except Exception as e:
                print(f"  [!] No se pudo guardar {item['name']}: {e}")
        out.append(item)
    return out


def _mensaje_html(msg):
    return _UI_HTML.enviar({
        'cmd': 'mensaje', 'id': f'{time.time():.6f}',
        'title': msg.get('title') or 'Mensaje del profesor',
        'body': msg.get('body', ''), 'ts': time.strftime('%H:%M'),
        'files': _adjuntos_para_html(msg.get('attachments'), True)})


def _chat_html(d):
    """Lleva una operación del chat (_cola_chat) a la ventana HTML."""
    op = d['op']
    if op == 'close':
        return _UI_HTML.enviar({'cmd': 'chat_cerrar'})
    if op == 'open':
        msgs = [dict(m, files=_adjuntos_para_html(m.get('files'), False))
                for m in d.get('messages') or []]
        return _UI_HTML.enviar({'cmd': 'chat', 'tipo': 'historial', 'messages': msgs,
                                'mostrar': True, 'avisar': True})
    m = d['msg']
    prof = m.get('from') == 'prof'
    m = dict(m, files=_adjuntos_para_html(m.get('files'), prof))
    return _UI_HTML.enviar({'cmd': 'chat', 'tipo': 'mensaje', 'msg': m, 'avisar': prof})


class _BloqueoHtml:
    """Bloqueo con la página HTML. El bloqueo REAL del teclado y el ratón en
    Wayland lo sigue haciendo el demonio vigia-input (EVIOCGRAB)."""

    def __init__(self):
        self._vi_grab = _agarrar_input(True)
        self.ok = _UI_HTML.enviar({'cmd': 'bloquear'})
        if not self.ok and self._vi_grab:
            _agarrar_input(False)
            self._vi_grab = False

    def desbloquear(self):
        _UI_HTML.enviar({'cmd': 'desbloquear'})
        if self._vi_grab:
            _agarrar_input(False)
            self._vi_grab = False


def _agarrar_input(on):
    if _VIGIA_INPUT is None:
        return False
    try:
        if _VIGIA_INPUT.grab(on):
            if on:
                print("  [✓] Pantalla bloqueada (input físico agarrado).")
            return True
        if on:
            print("  [!] Bloqueo: el demonio vigia-input no respondió.")
    except Exception as e:
        print(f"  [!] Bloqueo: fallo con el input: {e}")
    return False


class _VentanaBloqueo:
    def __init__(self, root):
        # Bloqueo REAL en Wayland PRIMERO (antes del overlay): agarrar (EVIOCGRAB)
        # el teclado/ratón físicos del alumno vía el demonio root. Así el input
        # queda bloqueado aunque la creación del overlay Tkinter falle.
        # grab_set_global() solo funciona en X11.
        self._vi_grab = _agarrar_input(True)
        self.top = tk.Toplevel(root); self.top.attributes('-fullscreen', True, '-topmost', True); self.top.configure(bg=_T.BG); self.top.overrideredirect(True)
        # Velo siempre oscuro (como en el panel) con una tarjeta central.
        tarjeta = tk.Frame(self.top, bg=_T.CARD, highlightthickness=1,
                           highlightbackground=_T.BORDER, padx=56, pady=40)
        tarjeta.place(relx=0.5, rely=0.5, anchor='center')
        icono = tk.Canvas(tarjeta, width=104, height=104, bg=_T.CARD, highlightthickness=0)
        icono.pack()
        icono.create_oval(4, 4, 100, 100, fill=_T.RED_SOFT, outline=_T.RED, width=2)
        # Candado dibujado (no depende de que haya fuente de emojis).
        icono.create_arc(36, 26, 68, 62, start=0, extent=180, style='arc',
                         outline=_T.RED, width=5)
        icono.create_line(36, 44, 36, 50, fill=_T.RED, width=5)
        icono.create_line(68, 44, 68, 50, fill=_T.RED, width=5)
        icono.create_rectangle(30, 48, 74, 80, fill=_T.RED, outline=_T.RED)
        icono.create_oval(48, 57, 56, 65, fill=_T.RED_SOFT, outline='')
        icono.create_rectangle(51, 62, 53, 72, fill=_T.RED_SOFT, outline='')
        tk.Label(tarjeta, text='Pantalla bloqueada', bg=_T.CARD, fg=_T.TEXT,
                 font=_f(24, 'bold')).pack(pady=(22, 6))
        tk.Label(tarjeta, text='El profesor ha bloqueado este equipo.\nEspera a que lo desbloquee.',
                 bg=_T.CARD, fg=_T.MUTED, font=_f(12), justify='center').pack()
        tk.Label(self.top, text='VIGIA', bg=_T.BG, fg=_T.ACCENT,
                 font=_fm(10, 'bold')).place(relx=0.5, rely=0.94, anchor='center')
        self._filtro = None
        if platform_utils.IS_WINDOWS:
            # grab_set_global no detiene Alt+Tab ni la tecla Windows, y la
            # pantalla completa solo cubre un monitor.
            import vigia_bloqueo_win
            self._filtro = vigia_bloqueo_win.Filtro()
            self.top.attributes('-fullscreen', False)
            x, y, ancho, alto = vigia_bloqueo_win.escritorio()
            self.top.geometry(f'{ancho}x{alto}{x:+d}{y:+d}')
            tarjeta.place(relx=0, rely=0, x=-x + root.winfo_screenwidth() // 2,
                          y=-y + root.winfo_screenheight() // 2, anchor='center')
        self.top.update(); self.top.focus_force()
        try: self.top.grab_set_global()
        except: self.top.grab_set()
        self._activa = True; self._mantener()
    def _mantener(self):
        if self._activa:
            try: self.top.lift(); self.top.focus_force(); self.top.after(100, self._mantener)
            except: pass
    def desbloquear(self):
        self._activa = False
        if self._vi_grab:
            _agarrar_input(False)
            self._vi_grab = False
        if self._filtro:
            self._filtro.quitar()
        self.top.destroy()

class _VentanaPizarra:
    """Overlay visual para anotaciones del profesor (click-through en X11)."""

    def __init__(self, root):
        self.top = tk.Toplevel(root)
        self.top.overrideredirect(True)
        # NO usar -fullscreen: con overrideredirect el WM no gestiona la ventana
        # y el hint se ignora, dejando la ventana en su tamaño por defecto (300×150).
        # La geometría se establece explícitamente en mostrar().
        self._transparent = '#010203'
        self.top.configure(bg=self._transparent)
        self.canvas = tk.Canvas(self.top, bg=self._transparent, highlightthickness=0, bd=0)
        self.canvas.pack(fill='both', expand=True)

        self._clickthrough_checked = False
        self._clickthrough_ok = False
        self._visible = False
        self.top.withdraw()

    def _ensure_clickthrough(self):
        if self._clickthrough_checked:
            return self._clickthrough_ok
        try:
            self.top.update_idletasks()
            if platform_utils.IS_WINDOWS:
                # En Windows, winfo_id() devuelve el HWND del frame hijo de Tkinter,
                # no del toplevel real. Necesitamos el HWND padre para set_clickthrough.
                import ctypes
                child_hwnd = int(self.top.winfo_id())
                hwnd = ctypes.windll.user32.GetParent(child_hwnd)
                if not hwnd:
                    hwnd = child_hwnd
                self._clickthrough_ok = platform_utils.set_clickthrough(hwnd)
            else:
                self._clickthrough_ok = platform_utils.set_clickthrough(int(self.top.winfo_id()))
        except Exception:
            self._clickthrough_ok = False
        self._clickthrough_checked = True
        if not self._clickthrough_ok:
            print("  [!] No se pudo activar click-through; pizarra en modo degradado.")
        return self._clickthrough_ok

    def mostrar(self):
        # Posicionar la ventana sobre el monitor que se está capturando
        try:
            mon = screen_capture.get_monitor_geometry()
            w = mon['width']; h = mon['height']
            l = mon.get('left', 0); t = mon.get('top', 0)
        except Exception:
            l, t = 0, 0
            w = self.top.winfo_screenwidth()
            h = self.top.winfo_screenheight()
        self.top.geometry(f"{w}x{h}+{l}+{t}")
        # La transparencia debe aplicarse con la ventana ya visible para que
        # el compositor del WM (KWin/Mutter) la tenga en cuenta.
        # En Windows: -transparentcolor configura WS_EX_LAYERED + LWA_COLORKEY
        # internamente en Tk. Debe ir ANTES de set_clickthrough para que
        # WS_EX_TRANSPARENT se añada sobre WS_EX_LAYERED ya existente.
        try:
            self.top.wm_attributes('-transparentcolor', self._transparent)
        except Exception:
            pass
        self.top.deiconify()
        self.top.lift()
        self.top.attributes('-topmost', True)
        self.top.update_idletasks()
        # Resetear estado de click-through (el HWND puede haber cambiado)
        self._clickthrough_checked = False
        if not self._ensure_clickthrough():
            self.top.withdraw()
            self._visible = False
            return False
        self._visible = True
        return True

    def ocultar(self):
        self.top.withdraw()
        self._visible = False

    def visible(self):
        return self._visible

    def limpiar(self):
        self.canvas.delete('all')

    def dibujar(self, x0, y0, x1, y1, color='#ff3b30', size=6):
        if not self._visible:
            return
        w = max(1, int(size))
        self.canvas.create_line(
            int(x0), int(y0), int(x1), int(y1),
            fill=color, width=w, capstyle='round', smooth=True, splinesteps=12
        )

    def texto(self, x, y, text, color='#ff3b30', size=6):
        if not self._visible or not text:
            return
        fs = max(14, int(size) * 3)
        self.canvas.create_text(
            int(x), int(y), text=str(text), anchor='nw',
            fill=color, font=('Segoe UI', fs, 'bold')
        )

    # ── Comandos nuevos del panel (coordenadas normalizadas, formas, deshacer,
    # láser). Cada elemento lleva el tag «i<id>» para poder deshacerlo.
    def comando(self, d):
        if not self._visible:
            return
        tipo = d.get('type', '')
        W = max(1, self.canvas.winfo_width())
        H = max(1, self.canvas.winfo_height())
        n = d.get('n') if isinstance(d.get('n'), (list, tuple)) else None
        tag = f"i{d.get('id')}" if d.get('id') is not None else ''
        color = str(d.get('color') or '#ff3b30')
        try:
            ancho = max(1, int(float(d.get('size', 6))))
        except (TypeError, ValueError):
            ancho = 6
        c = self.canvas
        try:
            if tipo == 'overlay_clear':
                c.delete('all')
            elif tipo == 'overlay_undo':
                if tag:
                    c.delete(tag)
            elif tipo == 'overlay_laser' and n and len(n) >= 2:
                x, y = float(n[0]) * W, float(n[1]) * H
                pid = c.create_oval(x - 12, y - 12, x + 12, y + 12, fill='#ff2d55', outline='white', width=2)
                c.after(700, lambda: c.delete(pid))
            elif tipo in ('overlay_draw', 'overlay_erase'):
                if n and len(n) >= 4:
                    x0, y0, x1, y1 = n[0] * W, n[1] * H, n[2] * W, n[3] * H
                else:
                    x0, y0, x1, y1 = (float(d.get(k, 0)) for k in ('x0', 'y0', 'x1', 'y1'))
                if tipo == 'overlay_erase':
                    color = self._transparent
                # Tk no tiene transparencia por elemento: el rotulador se
                # simula con un punteado.
                extra = {'stipple': 'gray50'} if float(d.get('alpha', 1) or 1) < 1 else {}
                c.create_line(x0, y0, x1 + (0.5 if (x0, y0) == (x1, y1) else 0), y1,
                              fill=color, width=ancho, capstyle='round', tags=tag, **extra)
            elif tipo == 'overlay_text':
                if n and len(n) >= 2:
                    x, y = n[0] * W, n[1] * H
                else:
                    x, y = float(d.get('x', 0)), float(d.get('y', 0))
                c.create_text(x, y, text=str(d.get('text', ''))[:200], anchor='nw', fill=color,
                              font=('Segoe UI', max(14, ancho * 3), 'bold'), tags=tag)
            elif tipo == 'overlay_shape' and n and len(n) >= 4:
                x0, y0, x1, y1 = n[0] * W, n[1] * H, n[2] * W, n[3] * H
                forma = d.get('shape')
                if forma == 'rect':
                    c.create_rectangle(x0, y0, x1, y1, outline=color, width=ancho, tags=tag)
                elif forma == 'ellipse':
                    c.create_oval(x0, y0, x1, y1, outline=color, width=ancho, tags=tag)
                elif forma in ('line', 'arrow'):
                    c.create_line(x0, y0, x1, y1, fill=color, width=ancho, capstyle='round',
                                  arrow='last' if forma == 'arrow' else 'none',
                                  arrowshape=(ancho * 4, ancho * 5, ancho * 2), tags=tag)
        except (tk.TclError, TypeError, ValueError) as e:
            print(f"  [!] Pizarra: comando no válido ({tipo}): {e}")

def ejecutar_interfaz():
    root = tk.Tk(); root.withdraw(); v_prof = None; v_bloq = None; v_pizarra = None
    _ui_init(root)
    v_chat = None
    overlay_activa = False
    prox_grab = 0
    def check():
        nonlocal v_prof, v_bloq, v_pizarra, overlay_activa, v_chat, prox_grab
        try:
            while not _cola_chat.empty():
                d = _cola_chat.get_nowait()
                if v_chat is None and _chat_html(d):
                    continue
                if d['op'] == 'close':
                    if v_chat: v_chat.destruir(); v_chat = None
                    continue
                if not v_chat: v_chat = _VentanaChat(root)
                if d['op'] == 'open':
                    v_chat.cargar(d.get('messages'))
                    v_chat.mostrar(avisar=True)
                else:
                    v_chat.agregar(d['msg'])
            while not _cola_profesor.empty():
                d = _cola_profesor.get_nowait()
                if d.get('activa'):
                    if not v_prof: v_prof = _VentanaProfesor(root)
                    if d.get('pil') is not None:
                        v_prof.actualizar_pil(d['pil'])
                    else:
                        v_prof.actualizar(d.get('image'))
                elif v_prof:
                    v_prof.destruir(); v_prof = None
                    _prof_destino[0] = _prof_destino[1] = 0
            if v_prof:
                v_prof.fijar_encima(_prof_encima)
                v_prof.puntero(_teacher_point)
            pedido, agente = _bloqueo
            if platform_utils.IS_WINDOWS and agente:
                pedido = False      # el velo lo pone el servicio, como SYSTEM
            if pedido and not v_bloq:
                v_bloq = _BloqueoHtml()
                if not v_bloq.ok:
                    v_bloq = _VentanaBloqueo(root)
            elif v_bloq and not pedido:
                v_bloq.desbloquear(); v_bloq = None
            elif v_bloq and _VIGIA_INPUT is not None and time.monotonic() > prox_grab:
                # Si vigia-input se reinició, perdió la petición: repetirla.
                prox_grab = time.monotonic() + 2
                v_bloq._vi_grab = _VIGIA_INPUT.grab(True)
            if isinstance(v_bloq, _BloqueoHtml) and (
                    _UI_HTML.proc is None or _UI_HTML.proc.poll() is not None):
                # Se cayó el proceso de las ventanas HTML con la pantalla
                # bloqueada: volver a mostrar el bloqueo (o el de Tk).
                v_bloq.desbloquear()
                v_bloq = _BloqueoHtml()
                if not v_bloq.ok:
                    v_bloq = _VentanaBloqueo(root)
            while not _cola_mensajes.empty():
                m = _cola_mensajes.get_nowait()
                if not _mensaje_html(m):
                    _VentanaMensaje(root, m)
            while not _cola_overlay.empty():
                d = _cola_overlay.get_nowait()
                tipo = d.get('type', '')
                if tipo == 'overlay_toggle':
                    overlay_activa = bool(d.get('enabled', False))
                    if overlay_activa:
                        if _start_overlay_proc():
                            _send_overlay_cmd(d)   # Linux GTK: toggle enabled=True → show()
                        elif platform_utils.IS_WINDOWS:
                            # Fallback: pizarra tkinter en Windows
                            if not v_pizarra:
                                v_pizarra = _VentanaPizarra(root)
                            v_pizarra.mostrar()
                        else:
                            overlay_activa = False
                    else:
                        if v_pizarra and v_pizarra.visible():
                            v_pizarra.ocultar()
                            v_pizarra.limpiar()
                        _send_overlay_cmd(d)        # toggle enabled=False → hide()
                        _stop_overlay_proc()
                else:
                    if overlay_activa:
                        if v_pizarra and v_pizarra.visible():
                            # Pizarra tkinter (Windows)
                            v_pizarra.comando(d)
                        else:
                            _send_overlay_cmd(d)     # Linux GTK
            while not _cola_clipboard_req.empty():
                text, reply, session, deadline = _cola_clipboard_req.get_nowait()
                try:
                    if time.monotonic() > deadline or session != _view_options.get('session'):
                        reply.put_nowait(None)
                    elif text is None:
                        reply.put_nowait(root.clipboard_get())
                    else:
                        root.clipboard_clear()
                        root.clipboard_append(text)
                        root.update_idletasks()
                        reply.put_nowait(True)
                except tk.TclError:
                    reply.put_nowait(None)
        except: pass
        root.after(33, check)
    check(); root.mainloop()

if __name__ == '__main__':
    platform_utils.set_dpi_aware()
    ip = sys.argv[1].strip() if len(sys.argv) > 1 else None

    # Sin IP por argumento: leer la config del instalador. Se prueban todas las
    # rutas candidatas (por usuario y la de maquina en %ProgramData%) para que
    # el arranque automatico funcione con cualquier cuenta del equipo.
    if not ip:
        for _conf_path in platform_utils.get_config_paths():
            try:
                with open(_conf_path, 'r') as f:
                    ip = f.read().strip()
                if ip:
                    break
            except Exception:
                continue

    # Ultimo recurso: preguntar por consola. Como .exe sin consola no hay stdin,
    # asi que cualquier fallo cae al loopback en vez de reventar el arranque.
    if not ip:
        try:
            ip = input("IP Servidor: ").strip()
        except Exception:
            ip = ""

    if not ip: ip = "127.0.0.1"
    if WEBRTC_OK:
        threading.Thread(target=_asyncio_runner, name='WebRTC-Loop', daemon=True).start()
        time.sleep(0.1)   # Dar tiempo al loop a arrancar
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 5000
    def _conectar(ip):
        while True:
            try:
                sio.connect(f"http://{ip}:{port}", transports=['polling', 'websocket'])
                return
            except Exception as e:
                print(f"[VIGIA] Sin conexión con {ip}:{port}, reintentando en 5 s… ({e})")
                time.sleep(5)
    threading.Thread(target=lambda: _conectar(ip), daemon=True).start()
    threading.Thread(target=bucle_capturas, daemon=True).start()
    if TK_OK: ejecutar_interfaz()
    else: 
        try: 
            while True: time.sleep(1)
        except KeyboardInterrupt: pass
