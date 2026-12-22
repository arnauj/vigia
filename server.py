#!/usr/bin/env python3
"""
VIGIA - Servidor del Profesor (v1.6)
Muestra en tiempo real las pantallas de los alumnos conectados.
Uso: python server.py [puerto]
"""

import os
import sys
import io
import re
import time
import base64
import functools
import html
import itertools
import json
import threading
import urllib.request
import subprocess
import webbrowser
import secrets
import shutil
import platform_utils
# Entorno con el que se abrió el proceso, ANTES de que screen_capture lo
# complete: el lanzador sabe así si este servidor nació fuera de la sesión
# gráfica (antiguo servicio systemd) y debe sustituirlo.
_LAUNCH_GRAPHICAL = bool(os.environ.get('WAYLAND_DISPLAY') or os.environ.get('DISPLAY'))
_LAUNCH_SESSION = os.environ.get('XDG_SESSION_ID', '')
import screen_capture
import kwin_info
import movil
import tunel
import vigia_firma
from vigia_version import VERSION
from streaming import PRESETS, normalize_config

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
            import tempfile
            _vbs = os.path.join(tempfile.gettempdir(), 'vigia_server_launch.vbs')
            _args = [os.path.abspath(sys.argv[0])] + sys.argv[1:]
            _cmd = f'"{_pythonw}" ' + ' '.join(f'"{a}"' for a in _args)
            with open(_vbs, 'w') as _f:
                # En un literal VBScript las comillas van dobladas; sin esto wscript
                # mostraba «Se esperaba un final de instrucción» y no arrancaba nada.
                _f.write('CreateObject("WScript.Shell").Run "%s", 0, False\n'
                         % _cmd.replace('"', '""'))
            os.startfile(_vbs)
            sys.exit(0)
    # Paso 4: redirigir stdout/stderr a log
    _log_dir = os.path.join(os.environ.get('APPDATA', os.path.expanduser('~')), 'vigia')
    os.makedirs(_log_dir, exist_ok=True)
    _log_file = open(os.path.join(_log_dir, 'server.log'), 'a', encoding='utf-8', errors='replace')
    if sys.stdout is None:
        sys.stdout = _log_file
    if sys.stderr is None:
        sys.stderr = _log_file

# Reconfigurar stdout/stderr para UTF-8 en Windows (cp1252 no soporta emojis)
if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

# eventlet depende de greenlet (extensión C) y se rompe con cada salto de
# versión de Python (p.ej. Kubuntu 26.04 / Python nuevo). Si no está instalado
# o no importa, usar threading: Flask-SocketIO funciona igual (WebSocket vía
# simple-websocket si está disponible, long-polling si no).
try:
    import eventlet  # noqa: F401
    async_mode = 'eventlet'
except Exception:
    async_mode = 'threading'

import socket
from datetime import datetime
from flask import Flask, render_template, jsonify, redirect, request, make_response, send_from_directory
from flask_socketio import SocketIO, emit, disconnect, join_room, leave_room

print(f"[*] Iniciando servidor VIGIA (modo: {async_mode})")

app = Flask(__name__)
# Aleatoria en cada arranque: VIGIA no guarda nada en la sesión de Flask, y una
# clave fija en un repositorio público no protege nada.
app.config['SECRET_KEY'] = secrets.token_hex(32)
# Librerías, tipografías e iconos: el panel los pide con ?v=VERSIÓN.
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 7 * 24 * 3600

socketio = SocketIO(
    app,
    cors_allowed_origins="*",
    max_http_buffer_size=20 * 1024 * 1024,  # 20 MB para soportar frames de alta resolución
    async_mode=async_mode,
    async_handlers=False,  # conservar el orden start/offer/stop y de la entrada
    ping_timeout=30,
    ping_interval=10,
)

# Un evento binario ocupa varios paquetes Socket.IO. Evitar que los hilos de
# captura intercalen su cabecera y sus bytes con otros eventos del mismo panel.
_socket_emit = socketio.server.emit
_emit_lock = threading.RLock()


def _serialized_emit(*args, **kwargs):
    with _emit_lock:
        return _socket_emit(*args, **kwargs)


socketio.server.emit = _serialized_emit
_performance_config = dict(PRESETS['balanced'])

# Almacén de alumnos: {sid: {name, ip, screenshot, last_seen, connected_at}}
students = {}

# Quién puede mandar: {sid del panel: 'local' | id del móvil vinculado}. Se
# decide al conectar; los alumnos no están aquí y sus órdenes se ignoran.
_accesos = {}

# Sesiones activas de vista/control: {student_sid: {prof_sid, mode}}
viewers: dict = {}

# Estado de compartir pantalla del profesor
_teacher_capture = {'running': False, 'sid': None, 'sids': None}

# Parámetros de la captura del profesor (fallback sin getDisplayMedia).
# Los ajusta el panel desde «Rendimiento» (update_config).
_share_cfg = {'width': 1600, 'quality': 70, 'sleep': 0.1}

# Pantalla del profesor como VÍDEO COMPRIMIDO (H.264/VP8) en vez de JPEG suelto.
# El panel codifica UNA vez con WebCodecs y el servidor reparte los trozos tal
# cual: la misma topología que el JPEG (un encode, N envíos) pero con
# compresión entre fotogramas, que es ~10× menos tráfico. Estado del emisor
# para que un alumno que se conecte a media clase reciba la configuración.
_teacher_stream = {'active': False, 'sid': None, 'sids': None,
                   'codec': 'h264', 'w': 0, 'h': 0}

# Ajustes del aula que el profesor cambia desde «Configuración» y que los
# alumnos aplican al vuelo. teacher_on_top: la ventana con la pantalla del
# profesor se queda SIEMPRE encima en los alumnos. Por defecto NO: si no, el
# alumno no puede traer al frente su propia ventana para trabajar en paralelo.
# Se guardan en disco para no tener que reactivarlos tras reiniciar.
_CLASS_SETTINGS_DEFAULT = {'teacher_on_top': False}
_CLASS_SETTINGS_FILE = os.path.join(
    os.environ.get('APPDATA') if platform_utils.IS_WINDOWS and os.environ.get('APPDATA')
    else os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config'),
    'vigia', 'aula.json')


def normalize_class_settings(data, current=None):
    settings = dict(_CLASS_SETTINGS_DEFAULT if current is None else current)
    if isinstance(data, dict) and isinstance(data.get('teacher_on_top'), bool):
        settings['teacher_on_top'] = data['teacher_on_top']
    return settings


def _load_class_settings():
    try:
        with open(_CLASS_SETTINGS_FILE, encoding='utf-8') as f:
            return normalize_class_settings(json.load(f))
    except (OSError, ValueError):
        return dict(_CLASS_SETTINGS_DEFAULT)


def _save_class_settings(settings):
    try:
        os.makedirs(os.path.dirname(_CLASS_SETTINGS_FILE), exist_ok=True)
        tmp = _CLASS_SETTINGS_FILE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(settings, f)
        os.replace(tmp, _CLASS_SETTINGS_FILE)
    except OSError as error:
        print(f"[!] No se pudieron guardar los ajustes del aula: {error}")


_class_settings = _load_class_settings()

# Preferencias del PANEL del profesor (no se mandan a los alumnos): tema claro
# u oscuro y tamaño de las tarjetas. En el servidor y no en localStorage porque
# el lanzador abre Chrome con un perfil temporal. La plantilla las recibe ya
# al pintar la página, así que el tema no parpadea al abrir el panel.
_PANEL_THEMES = ('dark', 'light')
_CARD_MIN, _CARD_MAX = 160, 720        # ancho de las tarjetas en px
_CARD_ANTIGUAS = {'s': 200, 'm': 280, 'l': 400}     # «density» hasta la 1.4
_PANEL_SETTINGS_DEFAULT = {'theme': 'dark', 'size': 280}
_PANEL_SETTINGS_FILE = os.path.join(os.path.dirname(_CLASS_SETTINGS_FILE), 'panel.json')


def normalize_panel_settings(data, current=None):
    settings = dict(_PANEL_SETTINGS_DEFAULT if current is None else current)
    if isinstance(data, dict):
        if data.get('theme') in _PANEL_THEMES:
            settings['theme'] = data['theme']
        size = data.get('size', _CARD_ANTIGUAS.get(str(data.get('density'))))
        if isinstance(size, int) and not isinstance(size, bool):
            settings['size'] = max(_CARD_MIN, min(_CARD_MAX, size))
    return settings


def _load_panel_settings():
    try:
        with open(_PANEL_SETTINGS_FILE, encoding='utf-8') as f:
            return normalize_panel_settings(json.load(f))
    except (OSError, ValueError):
        return dict(_PANEL_SETTINGS_DEFAULT)


def _save_panel_settings(settings):
    try:
        os.makedirs(os.path.dirname(_PANEL_SETTINGS_FILE), exist_ok=True)
        tmp = _PANEL_SETTINGS_FILE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(settings, f)
        os.replace(tmp, _PANEL_SETTINGS_FILE)
    except OSError as error:
        print(f"[!] No se pudieron guardar las preferencias del panel: {error}")


_panel_settings = _load_panel_settings()

# Orden de las tarjetas del panel (lista de nombres de alumno; el sid cambia en
# cada conexión, el nombre no). Lo guarda el servidor y no el navegador porque
# el lanzador abre Chrome con un perfil temporal: localStorage se perdería.
_STUDENT_ORDER_FILE = os.path.join(os.path.dirname(_CLASS_SETTINGS_FILE), 'orden.json')
_STUDENT_ORDER_MAX = 1000


def normalize_student_order(data):
    order, seen = [], set()
    for name in data if isinstance(data, list) else []:
        if isinstance(name, str) and name.strip() and name not in seen:
            seen.add(name)
            order.append(name[:200])
            if len(order) >= _STUDENT_ORDER_MAX:
                break
    return order


def _load_student_order():
    try:
        with open(_STUDENT_ORDER_FILE, encoding='utf-8') as f:
            return normalize_student_order(json.load(f))
    except (OSError, ValueError):
        return []


def _save_student_order(order):
    try:
        os.makedirs(os.path.dirname(_STUDENT_ORDER_FILE), exist_ok=True)
        tmp = _STUDENT_ORDER_FILE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(order, f, ensure_ascii=False)
        os.replace(tmp, _STUDENT_ORDER_FILE)
    except OSError as error:
        print(f"[!] No se pudo guardar el orden de los alumnos: {error}")


_student_order = _load_student_order()

# Nombres que el profesor pone a los alumnos ({nombre del equipo: nombre
# visible}). La clave es el nombre con el que se registra el cliente
# («usuario - equipo»), estable entre conexiones; el orden guardado también
# usa esa clave, así que renombrar no descoloca la tarjeta.
# Los nombres van por GRUPOS: en un aula entran grupos distintos cada hora y en
# cada equipo se sienta otra persona, así que cada grupo guarda sus nombres y el
# profesor carga el que toca. Se recuerda el último grupo usado.
# nombres.json = {"actual": grupo, "grupos": {grupo: {clave: nombre}}}; el
# formato antiguo (un solo {clave: nombre}) se lee como el grupo «General».
_STUDENT_ALIASES_FILE = os.path.join(os.path.dirname(_CLASS_SETTINGS_FILE), 'nombres.json')
_STUDENT_ALIAS_MAX_LEN = 60
_STUDENT_GROUP_MAX_LEN = 40
_STUDENT_GROUP_DEFAULT = 'General'


def normalize_student_alias(name):
    if not isinstance(name, str):
        return ''
    return ' '.join(name.split())[:_STUDENT_ALIAS_MAX_LEN]


def normalize_student_group(name):
    if not isinstance(name, str):
        return ''
    return ' '.join(name.split())[:_STUDENT_GROUP_MAX_LEN]


def _normalize_aliases(data):
    aliases = {}
    if isinstance(data, dict):
        for key, name in data.items():
            name = normalize_student_alias(name)
            if isinstance(key, str) and key and name and name != key:
                aliases[key] = name
    return aliases


def _empty_student_groups():
    return {'actual': _STUDENT_GROUP_DEFAULT, 'grupos': {_STUDENT_GROUP_DEFAULT: {}}}


def _load_student_groups():
    try:
        with open(_STUDENT_ALIASES_FILE, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return _empty_student_groups()
    if not isinstance(data, dict):
        return _empty_student_groups()
    if not isinstance(data.get('grupos'), dict):
        # Formato antiguo: un único grupo de nombres.
        return {'actual': _STUDENT_GROUP_DEFAULT,
                'grupos': {_STUDENT_GROUP_DEFAULT: _normalize_aliases(data)}}
    groups = {}
    for group, aliases in data['grupos'].items():
        group = normalize_student_group(group)
        if group and group not in groups:
            groups[group] = _normalize_aliases(aliases)
    if not groups:
        return _empty_student_groups()
    current = normalize_student_group(data.get('actual'))
    if current not in groups:
        current = sorted(groups)[0]
    return {'actual': current, 'grupos': groups}


def _save_student_groups(groups):
    try:
        os.makedirs(os.path.dirname(_STUDENT_ALIASES_FILE), exist_ok=True)
        tmp = _STUDENT_ALIASES_FILE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(groups, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _STUDENT_ALIASES_FILE)
    except OSError as error:
        print(f"[!] No se pudieron guardar los nombres de los alumnos: {error}")


def _current_aliases():
    """Nombres del grupo cargado ahora."""
    return _student_groups['grupos'][_student_groups['actual']]


def _student_groups_info():
    return {'groups': sorted(_student_groups['grupos']), 'current': _student_groups['actual']}


_student_groups = _load_student_groups()

_moviles = movil.Dispositivos(os.path.join(os.path.dirname(_CLASS_SETTINGS_FILE), 'moviles.json'))


# Acceso desde fuera del aula: solo mientras el profesor lo tenga activado.
_tunel = tunel.Tunel(os.path.join(os.path.dirname(_CLASS_SETTINGS_FILE), 'tunel'),
                     lambda estado: _al_cambiar_tunel(estado))
# Lo único que ve quien llega por el túnel sin estar vinculado.
_TUNEL_LIBRE = ('/movil', '/movil.webmanifest', '/api/movil/estado', '/api/movil/vincular')


@app.before_request
def _filtrar_tunel():
    """Internet no es el aula: sin vincular, solo la página de vinculación."""
    if not movil.por_tunel(request.environ):
        return None
    host = request.host.split(':')[0].lower()
    ruta = request.path
    if host != _tunel.host or ruta == '/api/session-env':
        return 'No disponible', 403
    if ruta in _TUNEL_LIBRE or ruta.startswith(('/static/', '/img/')) or _acceso_peticion() is not None:
        return None
    return redirect('/movil') if ruta == '/' else ('No autorizado', 403)


@app.after_request
def _cabeceras_tunel(resp):
    if movil.por_tunel(request.environ):
        resp.headers['X-Robots-Tag'] = 'noindex, nofollow'
        resp.headers['X-Frame-Options'] = 'DENY'
        resp.headers['Referrer-Policy'] = 'no-referrer'
    return resp


def _acceso_peticion():
    """'local', el id de un móvil vinculado, o None si no puede usar el panel."""
    if movil.es_local(request.environ):
        return 'local'
    if movil.mismo_origen(request.environ):
        return _moviles.validar(request.cookies.get(movil.COOKIE))
    return None


def solo_profesor(manejador):
    """El evento solo se atiende si viene de un panel autorizado."""
    @functools.wraps(manejador)
    def protegido(*args, **kwargs):
        if request.sid not in _accesos:
            return None
        return manejador(*args, **kwargs)
    return protegido


def solo_equipo_profesor(manejador):
    """Como solo_profesor, pero no vale un móvil: gestiona los permisos."""
    @functools.wraps(manejador)
    def protegido(*args, **kwargs):
        if _accesos.get(request.sid) != 'local':
            return None
        return manejador(*args, **kwargs)
    return protegido


def get_local_ip():
    """IP de esta máquina en la red del aula."""
    return next(iter(movil.ips_locales()), '127.0.0.1')


# ── Rutas HTTP ──────────────────────────────────────────────────────────────

@app.route('/')
def dashboard():
    if _acceso_peticion() is None:
        return redirect('/movil')      # vincular con el código del profesor
    ua = request.headers.get('User-Agent', '')
    # Chrome, Firefox y Chromium se identifican con su nombre en el UA.
    # WebKit2GTK (el launcher) usa AppleWebKit pero sin esos tokens.
    is_launcher = not any(b in ua for b in ('Chrome/', 'Chromium/', 'Firefox/'))
    # El lanzador conoce la sesión gráfica aunque Flask haya arrancado antes
    # del login. Su elección explícita no depende del entorno de systemd.
    capture_mode = request.args.get('capture')
    desktop = os.environ.get('XDG_CURRENT_DESKTOP', '').lower()
    kde_capture = any(d in desktop for d in ('kde', 'plasma')) or (
        not desktop and shutil.which('spectacle') is not None)
    prefer_server_capture = (_acceso_peticion() == 'local' and request.remote_addr in ('127.0.0.1', '::1')
                             and (capture_mode == 'server' or (
                                 capture_mode != 'browser'
                                 and screen_capture.is_wayland() and kde_capture)))
    resp = make_response(render_template('dashboard.html', is_launcher=is_launcher,
                                        vigia_version=VERSION,
                                        prefer_server_capture=prefer_server_capture,
                                        stream_presets=PRESETS,
                                        stream_config=_performance_config,
                                        panel_settings=_panel_settings,
                                        es_local=_acceso_peticion() == 'local'))
    resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    resp.headers['Pragma'] = 'no-cache'
    return resp


@app.route('/api/session-env', methods=['POST'])
def api_session_env():
    """El lanzador, abierto dentro de la sesión gráfica, entrega su entorno.

    El servicio systemd arranca con el equipo, antes del login: sin esto la
    captura directa podía fallar hasta reiniciar el servidor. Solo local."""
    if request.remote_addr not in ('127.0.0.1', '::1'):
        return jsonify(ok=False), 403
    import desktop_session
    ok = desktop_session.set_session_override(request.get_json(silent=True) or {})
    if ok:
        screen_capture.ensure_session_env()
    return jsonify(ok=ok, session=screen_capture.session_type())


def _uid():
    return os.getuid() if hasattr(os, 'getuid') else None


def _user():
    try:
        import getpass
        return getpass.getuser()
    except Exception:
        return ''


@app.route('/api/version')
def api_version():
    response = jsonify(app='vigia-server', version=VERSION, pid=os.getpid(), uid=_uid(), user=_user(),
                       graphical=_LAUNCH_GRAPHICAL, session=_LAUNCH_SESSION)
    response.headers['Cache-Control'] = 'no-store'
    return response


_update_lock = threading.Lock()
_update_next_check = 0
_update_available = None


def _newer_release(tag):
    match = re.fullmatch(r'v?([0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9})', str(tag))
    if match:
        version = match.group(1)
        if tuple(map(int, version.split('.'))) > tuple(map(int, VERSION.split('.'))):
            return version
    return None


@app.route('/api/update')
def api_update():
    """Una consulta por hora para todos los paneles, independiente del arranque."""
    global _update_next_check, _update_available
    if time.monotonic() >= _update_next_check and _update_lock.acquire(blocking=False):
        try:
            _update_next_check = time.monotonic() + 3600
            url = 'https://api.github.com/repos/arnauj/vigia/releases/latest'
            with urllib.request.urlopen(url, timeout=4) as response:
                release = json.loads(response.read(1024 * 1024))
            if isinstance(release, dict) and not (release.get('draft') or release.get('prerelease')):
                _update_available = _newer_release(release.get('tag_name'))
        except (OSError, ValueError):
            pass  # Conservar el último aviso si el aula pierde Internet.
        finally:
            _update_lock.release()
    return jsonify(version=_update_available)


@app.route('/movil')
def panel_movil():
    """Panel para el teléfono. La página no contiene datos: si el dispositivo no
    está vinculado enseña cómo hacerlo."""
    resp = make_response(render_template('movil.html', vigia_version=VERSION,
                                         stream_presets=PRESETS))
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/api/movil/estado')
def api_movil_estado():
    acceso = _acceso_peticion()
    resp = jsonify(vinculado=acceso is not None, local=acceso == 'local',
                   nombre=_moviles.nombre(acceso) if acceso else '')
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/api/movil/vincular', methods=['POST'])
def api_movil_vincular():
    """Cambia el código del QR (un solo uso) por la clave de este dispositivo."""
    if not movil.mismo_origen(request.environ):
        return jsonify(ok=False, error='Origen no permitido'), 403
    datos = request.get_json(silent=True)
    datos = datos if isinstance(datos, dict) else {}
    fuera = movil.por_tunel(request.environ)
    clave, error = _moviles.canjear(datos.get('codigo'), datos.get('nombre'),
                                     movil.ip_cliente(request.environ), temporal=fuera)
    if clave is None:
        return jsonify(ok=False, error=error), 403
    resp = jsonify(ok=True)
    # «secure» solo por el túnel: en el aula el panel va por http://IP. Lax y no Strict para
    # que valga al llegar desde el lector de QR (otro sitio).
    resp.set_cookie(movil.COOKIE, clave, max_age=movil.COOKIE_SEGUNDOS,
                    httponly=True, samesite='Lax', secure=fuera)
    nombre = _moviles.nombre(clave.partition('.')[0])
    print(f"[📱] Móvil vinculado: {nombre} ({movil.ip_cliente(request.environ)})")
    socketio.emit('movil_vinculado', {'nombre': nombre}, to='equipo_profesor')
    _anunciar_moviles()
    return resp


@app.route('/api/movil/desvincular', methods=['POST'])
def api_movil_desvincular():
    """El propio móvil se da de baja."""
    if not movil.mismo_origen(request.environ):
        return jsonify(ok=False), 403
    ident = _moviles.validar(request.cookies.get(movil.COOKIE))
    if ident:
        _desvincular(ident)
    resp = jsonify(ok=True)
    resp.delete_cookie(movil.COOKIE)
    return resp


@app.route('/movil.webmanifest')
def movil_manifest():
    resp = jsonify(name='VIGIA móvil', short_name='VIGIA', start_url='/movil', scope='/',
                   display='standalone', background_color='#0d0e10', theme_color='#141619',
                   icons=[{'src': '/img/icon-192.png', 'sizes': '192x192', 'type': 'image/png'},
                          {'src': '/img/icon-512.png', 'sizes': '512x512', 'type': 'image/png'}])
    resp.headers['Content-Type'] = 'application/manifest+json'
    return resp


@app.route('/img/<path:filename>')
def serve_img(filename):
    img_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'img')
    return send_from_directory(img_dir, filename)


@app.route('/manifest.json')
def web_manifest():
    # Mismos colores que el tema guardado del panel (fondo y barra lateral).
    light = _panel_settings.get('theme') == 'light'
    manifest = {
        "name": "VIGIA — Panel del Profesor",
        "short_name": "VIGIA",
        "description": "Supervisión de aula en tiempo real",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#f3f4f6" if light else "#0d0e10",
        "theme_color": "#ffffff" if light else "#141619",
        "icons": [
            {"src": "/img/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/img/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
        ],
    }
    resp = make_response(jsonify(manifest))
    resp.headers['Content-Type'] = 'application/manifest+json'
    return resp


@app.route('/api/students')
def api_students():
    if _acceso_peticion() is None:
        return jsonify(error='No autorizado'), 403
    result = []
    for sid, data in list(students.items()):
        result.append({
            'sid': sid,
            'name': data['name'],
            'ip': data['ip'],
            'last_seen': data['last_seen'],
            'connected_at': data['connected_at'],
            'has_screenshot': data['screenshot'] is not None,
        })
    return jsonify(result)


# ── Eventos Socket.IO ────────────────────────────────────────────────────────

def _get_client_ip():
    return movil.ip_cliente(request.environ) or 'Desconocida'


@socketio.on('connect')
def on_connect():
    client_ip = _get_client_ip()
    acceso = _acceso_peticion()
    # Por el túnel no entran alumnos ni desconocidos: ni siquiera conectan.
    if movil.por_tunel(request.environ) and (acceso is None or request.host.split(':')[0].lower() != _tunel.host):
        return False
    if acceso is not None:
        _accesos[request.sid] = acceso
    print(f"[+] Conexión: {request.sid}  IP: {client_ip}")


@socketio.on('register_teacher')
def on_register_teacher(data=None):
    """Une el panel a la sala 'professors' (avisos solo para el profesor).

    Las miniaturas van aparte: 'miniaturas' las recibe todas y los móviles
    (data={'movil': True}) una versión espaciada, en 'miniaturas_movil'."""
    acceso = _accesos.get(request.sid)
    if acceso is None:
        emit('acceso_denegado', {})
        return
    join_room('professors')
    _teacher_sids.add(request.sid)
    if acceso == 'local':
        join_room('equipo_profesor')
        emit('movil_tunel', _tunel.estado())
    if isinstance(data, dict) and data.get('movil'):
        _miniaturas_movil(True)
        # El móvil que compartía la pantalla vuelve tras apagarse: los avisos
        # de la captura deben llegarle a su conexión nueva.
        if _teacher_capture.get('acceso') == acceso and acceso != 'local':
            _teacher_capture['sid'] = request.sid
    else:
        join_room('miniaturas')
    emit('config_update', _performance_config)
    emit('class_settings', _class_settings)
    emit('panel_settings', _panel_settings)
    emit('student_order', _student_order)
    emit('student_aliases', _current_aliases())
    emit('student_groups', _student_groups_info())
    emit('compartir_estado', _estado_compartir())
    _anunciar_moviles()
    print(f"[👁] Dashboard registrado en sala 'professors': {request.sid}")


@socketio.on('disconnect')
def on_disconnect():
    _stop_pointer(request.sid)
    _jpeg_shares.pop(request.sid, None)
    _teacher_sids.discard(request.sid)
    _fuera.discard(request.sid)
    acceso = _accesos.pop(request.sid, None)
    _limpiar_consolas(request.sid)
    for student_sid, viewer in list(viewers.items()):
        if viewer['prof_sid'] == request.sid:
            viewers.pop(student_sid, None)
            socketio.emit('viewer_stop', {'session': viewer.get('session')}, to=student_sid)
    # Un móvil se desconecta cada vez que se apaga su pantalla: la captura la
    # hace este equipo, así que sigue hasta que alguien la pare.
    if request.sid == _teacher_capture.get('sid') and _teacher_capture.get('acceso') == 'local':
        _teacher_capture['running'] = False
        # socketio.emit sin 'to' ya difunde a todos; broadcast=True provoca
        # TypeError con python-socketio/flask-socketio modernos (apt).
        socketio.emit('teacher_screen', {'activa': False}, to='alumnos')
    # Si se cierra el panel que estaba emitiendo vídeo, cerrar la ventana en
    # los alumnos: si no, se quedan con el último fotograma congelado.
    if _teacher_stream['active'] and request.sid == _teacher_stream.get('sid'):
        _teacher_stream['active'] = False
        _emitir_a_alumnos('teacher_stream_stop', {})
        _teacher_stream['sid'] = None
        _teacher_stream['sids'] = None
    if request.sid in students:
        name = students[request.sid]['name']
        del students[request.sid]
        if request.sid in viewers:
            prof_sid = viewers.pop(request.sid)['prof_sid']
            socketio.emit('student_view_ended', {'sid': request.sid}, to=prof_sid)
        print(f"[-] Desconectado: {name}")
        socketio.emit('student_disconnected', {'sid': request.sid}, to='professors')
    if acceso is not None:
        _anunciar_compartir()
        _anunciar_moviles()


@socketio.on('register')
def on_register(data):
    client_ip = _get_client_ip()
    data = data if isinstance(data, dict) else {}
    join_room('alumnos')
    key = str(data.get('name') or 'Alumno')
    name = _current_aliases().get(key, key)
    now = datetime.now().strftime('%H:%M:%S')
    caps = data.get('caps') or {}
    students[request.sid] = {
        'name': name, 'key': key, 'ip': client_ip, 'screenshot': None,
        'last_seen': now, 'connected_at': now, 'locked': False,
        # 'vstream': el alumno sabe descodificar el vídeo del profesor (PyAV).
        # El panel solo usa esa vía si TODOS los destinatarios pueden.
        'vstream': bool(caps.get('vstream')),
        'clipboard': bool(caps.get('clipboard')),
        'webrtc': caps.get('webrtc'),  # None: cliente anterior, intentar negociar
        'consola': bool(caps.get('consola')),
        'equipo': str(caps.get('id') or f'{client_ip}|{key.rpartition(" - ")[2]}')[:300],
    }
    # El bloqueo es del EQUIPO: ni reiniciar ni entrar con otro usuario lo quita.
    bloqueado = students[request.sid]['equipo'] in _bloqueados
    students[request.sid]['locked'] = bloqueado
    print(f"[+] Registrado: {name}  ({client_ip})")
    emit('registered', {'status': 'ok', 'sid': request.sid})
    if key in _chat_abiertos:
        # Se reconectó con la conversación abierta: volver a abrirle la ventana.
        emit('chat_open', {'messages': _chat_historial_alumno(key)})
    emit('config_update', _performance_config)
    emit('class_settings', _class_settings)
    socketio.emit('student_connected', {
        'sid': request.sid, 'name': name, 'key': key, 'ip': client_ip,
        'connected_at': now, 'vstream': students[request.sid]['vstream'],
        'webrtc': students[request.sid]['webrtc'],
        'clipboard': students[request.sid]['clipboard'],
        'consola': students[request.sid]['consola'], 'locked': bloqueado,
    }, to='professors')
    if bloqueado or caps.get('id'):
        _aplicar_bloqueo(request.sid)
    # Alumno que llega con la clase ya empezada: se le manda la configuración
    # del vídeo; el siguiente fotograma clave (≤2 s) le compone la imagen.
    if _teacher_stream['active'] and not _teacher_stream['sids']:
        emit('teacher_stream_start', {
            'codec': _teacher_stream['codec'],
            'w': _teacher_stream['w'], 'h': _teacher_stream['h'],
        })


# Miniaturas al móvil: como mucho una cada tantos segundos por alumno. Con 30
# equipos a 1 s serían ~2 MB/s de Wi-Fi y de batería para verlas a 170 px.
MINIATURA_MOVIL_S = 2.5
# Desde fuera del aula se gastan datos móviles: más pequeñas y más espaciadas.
MINIATURA_FUERA_S = 6.0
MINIATURA_FUERA_PX = 360
_fuera = set()      # sids que miran las miniaturas por el túnel


def _reducir_miniatura(image):
    """La misma miniatura a 360 px (~4 veces menos datos)."""
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(base64.b64decode(image.partition(',')[2])))
        img.draft('RGB', (MINIATURA_FUERA_PX, MINIATURA_FUERA_PX))
        img.thumbnail((MINIATURA_FUERA_PX, MINIATURA_FUERA_PX))
        buf = io.BytesIO()
        img.convert('RGB').save(buf, 'JPEG', quality=55)
        return 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return image


def _miniaturas_movil(activas):
    fuera = movil.por_tunel(request.environ)
    sala, img = ('miniaturas_fuera', 'fuera_img') if fuera else ('miniaturas_movil', 'movil_img')
    if activas:
        join_room(sala)
        if fuera:
            _fuera.add(request.sid)
        # Recibe la lista completa ahora: que la próxima captura le llegue
        # aunque sea igual a la última que se mandó a otros móviles.
        for student in list(students.values()):
            student[img] = None
    else:
        leave_room(sala)
        _fuera.discard(request.sid)


@socketio.on('movil_visible')
@solo_profesor
def on_movil_visible(data):
    """El móvil deja de recibir miniaturas mientras no las está mirando."""
    _miniaturas_movil(bool(data.get('visible')) if isinstance(data, dict) else False)


@socketio.on('screenshot')
def on_screenshot(data):
    student = students.get(request.sid)
    if student is None or not isinstance(data, dict): return
    now = datetime.now().strftime('%H:%M:%S')
    image = data.get('image')
    payload = {'sid': request.sid, 'last_seen': now}
    # Pantalla quieta: basta la hora, sin repetir la misma imagen cada segundo.
    if image != student['screenshot']:
        payload['image'] = image
    student['screenshot'] = image
    student['last_seen'] = now
    socketio.emit('update_screenshot', payload, to='miniaturas')
    ahora = time.monotonic()
    if ahora - student.get('movil_ts', 0) >= MINIATURA_MOVIL_S:
        student['movil_ts'] = ahora
        payload = {'sid': request.sid, 'last_seen': now}
        if image != student.get('movil_img'):
            payload['image'] = student['movil_img'] = image
        socketio.emit('update_screenshot', payload, to='miniaturas_movil')
    if _fuera and ahora - student.get('fuera_ts', 0) >= MINIATURA_FUERA_S:
        student['fuera_ts'] = ahora
        payload = {'sid': request.sid, 'last_seen': now}
        if image != student.get('fuera_img'):
            student['fuera_img'] = image
            payload['image'] = _reducir_miniatura(image) if isinstance(image, str) else image
        socketio.emit('update_screenshot', payload, to='miniaturas_fuera')


@socketio.on('request_students')
@solo_profesor
def on_request_students(_data=None):
    payload = []
    fuera = movil.por_tunel(request.environ)
    for sid, data in list(students.items()):
        payload.append({
            'sid': sid, 'name': data['name'], 'key': data.get('key', data['name']),
            'ip': data['ip'],
            'last_seen': data['last_seen'], 'connected_at': data['connected_at'],
            'image': _reducir_miniatura(data['screenshot']) if fuera and data['screenshot'] else data['screenshot'],
            'locked': data.get('locked', False),
            'vstream': data.get('vstream', False),
            'webrtc': data.get('webrtc'),
            'clipboard': data.get('clipboard', False),
            'consola': data.get('consola', False),
        })
    emit('full_student_list', payload)


@socketio.on('quit_student')
@solo_profesor
def on_quit_student(data):
    sid = data.get('sid')
    if sid in students:
        _apagar(sid)
        print(f"[*] Apagando equipo: {students[sid]['name']}")


@socketio.on('quit_all_students')
@solo_profesor
def on_quit_all_students(_data):
    for sid in list(students.keys()):
        _apagar(sid)
    print(f"[*] Apagando todos los equipos")


@socketio.on('send_message')
@solo_profesor
def on_send_message(data):
    payload = {
        'title': data.get('title', 'Mensaje'),
        'body': data.get('body', '').strip(),
        'attachments': data.get('attachments', []),
    }
    if payload['body'] or payload['attachments']:
        socketio.emit('show_message', payload, to='alumnos')
        n = len(payload['attachments'])
        print(f"[*] Mensaje enviado a todos: {payload['title']}" + (f" ({n} adjunto(s))" if n else ""))


@socketio.on('send_message_to')
@solo_profesor
def on_send_message_to(data):
    sid = data.get('sid')
    if sid in students:
        payload = {
            'title': data.get('title', 'Mensaje'),
            'body': data.get('body', '').strip(),
            'attachments': data.get('attachments', []),
        }
        socketio.emit('show_message', payload, to=sid)
        n = len(payload['attachments'])
        print(f"[*] Mensaje enviado a {students[sid]['name']}: {payload['title']}" + (f" ({n} adjunto(s))" if n else ""))


# ── Chat profesor ↔ alumno ────────────────────────────────────────────────────
# Conversación por CLAVE del alumno (el sid cambia al reconectar). Solo en
# memoria, como el resto del estado: al cerrar el servidor se pierde.
# Mensaje: {id, from: 'prof'|'alumno', html, files: [{name, type, size, data}],
# ts}. El HTML del profesor sale de su editor; el del alumno lo construye AQUÍ
# a partir de texto plano escapado: un alumno no puede meter HTML en el panel.

_teacher_sids = set()          # paneles registrados (los únicos que pueden chatear)
_chats = {}                    # {clave: [mensaje, …]}
_chat_abiertos = set()         # claves con la ventana de chat abierta en el alumno
_chat_seq = itertools.count(1)
CHAT_MAX_MENSAJES = 200
CHAT_MAX_ADJUNTOS_VIVOS = 15   # mensajes con adjuntos que conservan los datos
CHAT_MAX_BYTES = 10 * 1024 * 1024


def _chat_adjuntos(files):
    """Adjuntos válidos ({name, type, size, data base64}); corta en 10 MB."""
    res, total = [], 0
    for f in files or []:
        if not isinstance(f, dict) or not f.get('data'):
            continue
        data = str(f['data'])
        size = int(f.get('size') or len(data) * 3 // 4)
        if total + size > CHAT_MAX_BYTES:
            break
        total += size
        nombre = os.path.basename(str(f.get('name') or 'archivo')) or 'archivo'
        res.append({'name': nombre[:200],
                    'type': str(f.get('type') or 'application/octet-stream')[:100],
                    'size': size, 'data': data})
    return res


def _chat_html_alumno(texto, codigo=False):
    """HTML seguro a partir del texto del alumno (bloque de código si lo pide)."""
    texto = str(texto or '').replace('\r\n', '\n').rstrip()
    if not texto:
        return ''
    esc = html.escape(texto)
    if codigo:
        return f'<pre><code>{esc}</code></pre>'
    return esc.replace('\n', '<br>')


def _chat_guardar(key, msg):
    hist = _chats.setdefault(key, [])
    hist.append(msg)
    del hist[:-CHAT_MAX_MENSAJES]
    # Los datos de los adjuntos antiguos se sueltan (memoria); queda el nombre.
    con_datos = [m for m in hist if any(f.get('data') for f in m['files'])]
    for m in con_datos[:-CHAT_MAX_ADJUNTOS_VIVOS]:
        for f in m['files']:
            f.pop('data', None)
            f['expired'] = True


def _chat_historial_alumno(key):
    """Historial para el alumno: sin datos de adjuntos (ya los tiene guardados)."""
    return [{**m, 'files': [{k: v for k, v in f.items() if k != 'data'}
                            for f in m['files']]}
            for m in _chats.get(key, [])]


def _chat_nuevo(origen, html_txt, files):
    return {'id': next(_chat_seq), 'from': origen, 'html': html_txt,
            'files': files, 'ts': datetime.now().strftime('%H:%M')}


@socketio.on('chat_open')
@solo_profesor
def on_chat_open(data):
    """El profesor abre la conversación con un alumno: historial al panel y
    ventana de chat en el alumno."""
    if request.sid not in _teacher_sids:
        return
    sid = (data or {}).get('sid')
    st = students.get(sid)
    if not st:
        return
    key = st['key']
    emit('chat_history', {'sid': sid, 'key': key, 'messages': _chats.get(key, [])})
    _chat_abiertos.add(key)
    socketio.emit('chat_open', {'messages': _chat_historial_alumno(key)}, to=sid)


@socketio.on('chat_send')
@solo_profesor
def on_chat_send(data):
    if request.sid not in _teacher_sids:
        return
    data = data or {}
    sid = data.get('sid')
    st = students.get(sid)
    if not st:
        emit('chat_error', {'sid': sid, 'error': 'El alumno no está conectado'})
        return
    html_txt = str(data.get('html') or '').strip()
    files = _chat_adjuntos(data.get('files'))
    if not html_txt and not files:
        return
    key = st['key']
    msg = _chat_nuevo('prof', html_txt, files)
    _chat_guardar(key, msg)
    _chat_abiertos.add(key)
    socketio.emit('chat_message', {'msg': msg}, to=sid)
    socketio.emit('chat_message', {'sid': sid, 'key': key, 'msg': msg}, to='professors')
    print(f"[💬] Chat → {st['name']}" + (f" ({len(files)} adjunto(s))" if files else ''))


@socketio.on('chat_reply')
def on_chat_reply(data):
    """Mensaje del alumno: texto plano (o código) y adjuntos."""
    st = students.get(request.sid)
    if not st:
        return
    data = data or {}
    html_txt = _chat_html_alumno(data.get('text'), bool(data.get('code')))
    files = _chat_adjuntos(data.get('files'))
    if not html_txt and not files:
        return
    key = st['key']
    msg = _chat_nuevo('alumno', html_txt, files)
    _chat_guardar(key, msg)
    emit('chat_message', {'msg': {**msg, 'files': [
        {k: v for k, v in f.items() if k != 'data'} for f in files]}})
    socketio.emit('chat_message', {'sid': request.sid, 'key': key, 'name': st['name'],
                                   'msg': msg}, to='professors')
    print(f"[💬] Chat ← {st['name']}" + (f" ({len(files)} adjunto(s))" if files else ''))


@socketio.on('chat_end')
@solo_profesor
def on_chat_end(data):
    """El profesor da la conversación por terminada: se cierra la ventana del
    alumno (el historial se conserva por si se vuelve a abrir)."""
    if request.sid not in _teacher_sids:
        return
    sid = (data or {}).get('sid')
    st = students.get(sid)
    if not st:
        return
    _chat_abiertos.discard(st['key'])
    socketio.emit('chat_close', {}, to=sid)


@socketio.on('chat_clear')
@solo_profesor
def on_chat_clear(data):
    """Borra el historial de una conversación (en el panel)."""
    if request.sid not in _teacher_sids:
        return
    key = (data or {}).get('key')
    if key in _chats:
        del _chats[key]
    socketio.emit('chat_history', {'sid': (data or {}).get('sid'), 'key': key,
                                   'messages': []}, to='professors')


@socketio.on('lock_student')
@solo_profesor
def on_lock_student(data):
    sid = data.get('sid')
    locked = bool(data.get('locked', True))
    if sid in students:
        equipo = students[sid]['equipo']
        (_bloqueados.add if locked else _bloqueados.discard)(equipo)
        # Dos sesiones abiertas en el mismo equipo se bloquean a la vez.
        for otro in [s for s, d in list(students.items()) if d['equipo'] == equipo]:
            students[otro]['locked'] = locked
            _aplicar_bloqueo(otro)
            socketio.emit('student_lock_state', {'sid': otro, 'locked': locked}, to='professors')
        print(f"[*] {students[sid]['name']} -> {'BLOQUEADO' if locked else 'desbloqueado'}")


@socketio.on('update_config')
@solo_profesor
def on_update_config(data):
    """Conserva el perfil y sincroniza alumnos y paneles, incluidos los nuevos."""
    global _performance_config
    cfg = normalize_config(data, _performance_config)
    _performance_config = cfg
    socketio.emit('config_update', cfg)
    # La captura del profesor (fallback sin getDisplayMedia) sigue los mismos
    # ajustes de calidad/fps que el resto del vídeo en vivo.
    _share_cfg['quality'] = max(20, min(95, cfg['live_quality']))
    _share_cfg['sleep']   = 1.0 / max(1, cfg['live_fps'])
    _share_cfg['width']   = cfg['live_width']
    print(f"[*] Configuración actualizada: intervalo={cfg['thumb_interval']}s, "
          f"JPEG live={cfg['live_fps']}fps, WebRTC={cfg['webrtc_fps']}fps")


@socketio.on('update_class_settings')
@solo_profesor
def on_update_class_settings(data):
    """Ajustes del aula (no de rendimiento): se difunden a alumnos y paneles."""
    global _class_settings
    settings = normalize_class_settings(data, _class_settings)
    if settings != _class_settings:
        _class_settings = settings
        _save_class_settings(settings)
    socketio.emit('class_settings', settings)
    print(f"[*] Ventana del profesor en alumnos: "
          f"{'siempre encima' if settings['teacher_on_top'] else 'normal'}")


@socketio.on('update_panel_settings')
@solo_profesor
def on_update_panel_settings(data):
    """Tema/tamaño del panel: se guarda y se avisa solo a los paneles abiertos."""
    global _panel_settings
    settings = normalize_panel_settings(data, _panel_settings)
    if settings != _panel_settings:
        _panel_settings = settings
        _save_panel_settings(settings)
    socketio.emit('panel_settings', settings, to='professors')


@socketio.on('update_student_order')
@solo_profesor
def on_update_student_order(data):
    """El profesor ha reordenado las tarjetas: se guarda y se avisa a los paneles."""
    global _student_order
    order = normalize_student_order(data)
    if order != _student_order:
        _student_order = order
        _save_student_order(order)
    socketio.emit('student_order', order, to='professors')


@socketio.on('rename_student')
@solo_profesor
def on_rename_student(data):
    """El profesor cambia el nombre visible de un alumno (vacío = el original).
    Se guarda en el grupo cargado ahora."""
    if not isinstance(data, dict) or not isinstance(data.get('key'), str) or not data['key']:
        return
    key = data['key']
    aliases = _current_aliases()
    name = normalize_student_alias(data.get('name'))
    if name and name != key:
        aliases[key] = name
    else:
        aliases.pop(key, None)
        name = key
    _save_student_groups(_student_groups)
    for sid, student in list(students.items()):
        if student.get('key', student['name']) == key:
            student['name'] = name
            socketio.emit('student_renamed', {'sid': sid, 'key': key, 'name': name},
                          to='professors')
    socketio.emit('student_aliases', aliases, to='professors')
    print(f"[*] Alumno renombrado ({_student_groups['actual']}): {key} -> {name}")


def _anunciar_grupo():
    """Aplica los nombres del grupo actual a los alumnos conectados y avisa a
    los paneles (student_renamed de los que cambian + student_aliases +
    student_groups)."""
    aliases = _current_aliases()
    for sid, student in list(students.items()):
        key = student.get('key', student['name'])
        name = aliases.get(key, key)
        if name != student['name']:
            student['name'] = name
            socketio.emit('student_renamed', {'sid': sid, 'key': key, 'name': name},
                          to='professors')
    socketio.emit('student_aliases', aliases, to='professors')
    socketio.emit('student_groups', _student_groups_info(), to='professors')


@socketio.on('select_student_group')
@solo_profesor
def on_select_student_group(data):
    """Carga los nombres de un grupo. Si no existe se crea vacío (= «Nuevo
    grupo»): los alumnos vuelven al nombre del equipo hasta que se les ponga uno."""
    name = normalize_student_group((data or {}).get('name') if isinstance(data, dict) else None)
    if not name:
        return
    _student_groups['grupos'].setdefault(name, {})
    _student_groups['actual'] = name
    _save_student_groups(_student_groups)
    _anunciar_grupo()
    print(f"[*] Grupo de nombres cargado: {name}")


@socketio.on('rename_student_group')
@solo_profesor
def on_rename_student_group(data):
    if not isinstance(data, dict):
        return
    old = normalize_student_group(data.get('old'))
    new = normalize_student_group(data.get('name'))
    groups = _student_groups['grupos']
    if old not in groups or not new or new == old or new in groups:
        socketio.emit('student_groups', _student_groups_info(), to=request.sid)
        return
    groups[new] = groups.pop(old)
    if _student_groups['actual'] == old:
        _student_groups['actual'] = new
    _save_student_groups(_student_groups)
    socketio.emit('student_groups', _student_groups_info(), to='professors')


@socketio.on('delete_student_group')
@solo_profesor
def on_delete_student_group(data):
    """Borra un grupo y sus nombres. Siempre queda al menos uno."""
    name = normalize_student_group(data.get('name') if isinstance(data, dict) else None)
    groups = _student_groups['grupos']
    if name not in groups or len(groups) <= 1:
        return
    del groups[name]
    if _student_groups['actual'] == name:
        _student_groups['actual'] = sorted(groups)[0]
    _save_student_groups(_student_groups)
    _anunciar_grupo()


def _get_window_list():
    """Devuelve ventanas visibles (delegado a platform_utils para multiplataforma)."""
    return platform_utils.get_window_list()


def _get_window_region(wid):
    """Devuelve la región actual de una ventana (delegado a platform_utils)."""
    return platform_utils.get_window_region(wid)


class _VentanaWayland:
    """Ventana compartida en Wayland (KDE): ninguna herramienta sin portal
    captura una ventana suelta, así que se recorta de la captura de todo el
    escritorio con la posición que da KWin, releída tras cada captura (se
    puede mover, redimensionar o quedar tapada)."""

    def __init__(self, wid):
        self.wid = str(wid)
        self.zona = None       # rectángulo lógico; None = no se ve (minimizada…)
        self.todo = None       # rectángulo lógico de todo el escritorio
        self.tapada = False    # otra ventana encima: se vería en el recorte
        self.cerrada = False

    def actualizar(self):
        """Relee la ventana de KWin. False si no hay datos (se conserva la
        última posición) o si la ventana ya no existe (cerrada=True)."""
        datos = kwin_info.consultar()
        if datos is None:
            return False
        win = kwin_info.ventana(datos, self.wid)
        if win is None:
            self.cerrada = True
            return False
        self.todo = screen_capture.caja_total(kwin_info.monitores(datos))
        self.zona = win if win['visible'] else None
        self.tapada = kwin_info.tapada(datos, self.wid)
        return True

    def recortar(self, img):
        if self.zona is None or self.tapada:
            return None
        return screen_capture.recortar(img, self.zona, self.todo)


def _escalar_para_compartir(img, max_w):
    """Limita el tamaño por ÁREA (la de max_w a 16:9), no solo por ancho: dos
    monitores juntos (3840×1080) a 1600 px de ancho quedaban en 1600×450 y el
    texto era ilegible en los alumnos con el mismo caudal."""
    from PIL import Image
    escala = min(1.0, ((max_w * max_w * 9 / 16) / (img.width * img.height)) ** 0.5,
                 2 * max_w / img.width)
    if escala >= 1.0:
        return img
    # BILINEAR + reducing_gap: a 10 fps, LANCZOS sobre 1080p consumía un
    # núcleo entero del equipo del profesor.
    return img.resize((max(1, round(img.width * escala)), max(1, round(img.height * escala))),
                      Image.BILINEAR, reducing_gap=2.0)


def _crear_capturador_profesor(verbose=True, intentos=3, espera_max=0.0, al_esperar=None):
    """Capturador directo (sin portal) con reintentos.

    Justo después de encender el equipo Plasma aún está arrancando y la primera
    llamada a spectacle puede fallar aunque segundos después funcione; antes el
    error obligaba a matar el servidor. Cada intento vuelve a leer el entorno
    de la sesión gráfica (screen_capture.session_type → ensure_session_env).
    Con espera_max (s) se sigue reintentando hasta ese plazo; al_esperar(error)
    se llama tras cada fallo para avisar al panel."""
    error = None
    opciones = {'allow_portal': False} if verbose else {'verbose': False, 'allow_portal': False}
    limite = time.monotonic() + espera_max
    intento = 0
    while True:
        try:
            return screen_capture.create_capturer(**opciones)
        except Exception as e:
            error = e
            intento += 1
            print(f'[!] Captura directa (intento {intento}): {e}')
            if intento >= intentos and time.monotonic() >= limite:
                raise error
            if al_esperar is not None:
                al_esperar(e)
            socketio.sleep(min(1.0 + intento, 3.0))


def _teacher_capture_loop(capture):
    """Captura la pantalla del profesor y emite los frames por Socket.IO.
    Usa screen_capture (mss en X11, spectacle/grim en Wayland)."""
    if not capture['running']:
        return
    try:
        from PIL import Image
    except ImportError:
        capture['running'] = False
        socketio.emit('teacher_screen_preview',
                      {'error': 'Instala Pillow en el servidor: sudo apt install python3-pil'},
                      to=capture['sid'])
        return

    capturer = None
    sct = None
    ventana = None
    if capture.get('type') == 'window' and not screen_capture.is_wayland():
        # Captura de ventana en X11/Windows: región de pantalla con mss
        try:
            import mss
            sct = mss.mss()
        except Exception as e:
            if not capture['running']:
                return
            capture['running'] = False
            _anunciar_compartir()
            socketio.emit('teacher_screen_preview',
                          {'error': f'Captura de ventana no disponible (requiere X11): {e}'},
                          to=capture['sid'])
            return
    else:
        try:
            capturer = _crear_capturador_profesor()
            if capture.get('type') == 'window':
                ventana = _VentanaWayland(capture.get('wid'))
                # Se recorta de la captura del escritorio: la ventana tiene que
                # estar delante o los alumnos verían lo que la tape (p. ej. este
                # mismo panel, con las pantallas de sus compañeros).
                kwin_info.activar(ventana.wid)
                if not ventana.actualizar():
                    raise screen_capture.CaptureError(
                        'la ventana ya no está abierta' if ventana.cerrada
                        else 'KWin no informa de dónde está la ventana')
            elif hasattr(capturer, 'set_monitor'):
                capturer.set_monitor(capture.get('monitor', 1))
        except Exception as e:
            if capturer is not None:
                capturer.close()
            if not capture['running']:
                return
            capture['running'] = False
            _anunciar_compartir()
            socketio.emit('teacher_screen_preview',
                          {'error': f'Captura de pantalla no disponible: {e}'},
                          to=capture['sid'])
            return

    ultimo_hash = None
    ultimo_envio = 0.0
    ultima_preview = 0.0
    avisada_tapada = False
    try:
        while capture['running']:
            inicio_frame = time.monotonic()
            try:
                if ventana is not None and ventana.cerrada:
                    socketio.emit('teacher_screen_preview',
                                  {'ended': 'La ventana compartida se ha cerrado'},
                                  to=capture['sid'])
                    break
                if sct is not None:
                    region = _get_window_region(capture['wid'])
                    if region is None:
                        socketio.sleep(0.5)
                        continue
                    cap = sct.grab(region)
                    img = Image.frombytes('RGB', (cap.width, cap.height), cap.bgra, 'raw', 'BGRX')
                else:
                    img = capturer.grab()
                    if ventana is not None:
                        # Posición y apilamiento DESPUÉS de capturar: si algo la
                        # tapaba en la captura, sigue tapándola ahora (~10 ms).
                        ventana.actualizar()
                        tapada = ventana.tapada and not ventana.cerrada
                        if tapada and not avisada_tapada:
                            socketio.emit('teacher_screen_preview', {
                                'aviso': 'Hay otra ventana encima de la que compartes: '
                                         'los alumnos ven la última imagen hasta que la despejes'},
                                to=capture['sid'])
                        avisada_tapada = tapada
                        img = None if ventana.cerrada else ventana.recortar(img)
                # Spectacle puede tardar en volver. No enviar ese fotograma si
                # el profesor paró o inició otra sesión mientras se capturaba.
                if not capture['running']:
                    break
                if img is None:   # ventana minimizada, tapada o en otro escritorio
                    socketio.sleep(0.5)
                    continue
                if sct is not None:
                    capture['area'] = region
                elif ventana is not None:
                    capture['area'] = ventana.zona
                elif hasattr(capturer, 'zona_logica'):
                    capture['area'] = capturer.zona_logica() or next(iter(capturer.monitors()), None)
                elif hasattr(capturer, 'monitor'):
                    capture['area'] = capturer.monitor()
                img = _escalar_para_compartir(img, _share_cfg['width'])
                buf = io.BytesIO()
                img.save(buf, 'JPEG', quality=_share_cfg['quality'])
                jpeg = buf.getvalue()

                # Los frames idénticos (diapositiva fija, documento sin tocar)
                # no se reenvían: es lo que más satura la red del aula, porque
                # cada frame va a TODOS los alumnos. Se refresca igualmente cada
                # 2 s para los alumnos que acaban de conectarse.
                ahora = time.monotonic()
                h = hash(jpeg)
                if h == ultimo_hash and (ahora - ultimo_envio) < 2.0:
                    socketio.sleep(max(0.001, _share_cfg['sleep'] - (time.monotonic() - inicio_frame)))
                    continue
                ultimo_hash = h
                ultimo_envio = ahora

                data_uri = 'data:image/jpeg;base64,' + base64.b64encode(jpeg).decode()
                _sids = capture.get('sids')
                if _sids:
                    for _sid in _sids:
                        socketio.emit('teacher_screen', {'activa': True, 'image': data_uri}, to=_sid)
                else:
                    socketio.emit('teacher_screen', {'activa': True, 'image': data_uri}, to='alumnos')
                # La miniatura de control del profesor no necesita ir a la misma
                # tasa que los alumnos: duplicaba el tráfico del servidor.
                if (ahora - ultima_preview) >= 0.5:
                    ultima_preview = ahora
                    socketio.emit('teacher_screen_preview', {'image': data_uri},
                                  to=capture['sid'])
            except Exception as e:
                print(f'[!] Error capturando pantalla del profesor: {e}')
                if capture['running']:
                    socketio.emit('teacher_screen_preview',
                                  {'error': f'Captura de pantalla interrumpida: {e}'},
                                  to=capture['sid'])
                break
            socketio.sleep(max(0.001, _share_cfg['sleep'] - (time.monotonic() - inicio_frame)))  # cede el event loop (eventlet/threading)
    finally:
        terminada = capture['running']      # sola, no porque la hayan parado
        capture['running'] = False
        if terminada:
            # El panel del equipo la detiene él al recibir el aviso. Un móvil
            # puede estar apagado: sin esto, los alumnos se quedarían con la
            # última imagen congelada.
            if capture.get('acceso') not in (None, 'local'):
                socketio.emit('teacher_screen', {'activa': False}, to='alumnos')
            _anunciar_compartir()
        for c in (capturer, sct):
            try:
                if c is not None:
                    c.close()
            except Exception:
                pass


def _capture_thumb(sct, region, max_w=192):
    """Captura y devuelve un thumbnail JPEG base64 de una región de pantalla."""
    try:
        from PIL import Image
        cap = sct.grab(region)
        img = Image.frombytes('RGB', (cap.width, cap.height), cap.bgra, 'raw', 'BGRX')
        th = max(1, round(max_w * img.height / img.width))
        img = img.resize((max_w, th), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, 'JPEG', quality=60)
        return 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return None


def _capture_window_thumb(wid, max_w=192):
    """Captura thumbnail de ventana.
    Linux: Xlib GetImage (contenido real incluso si está detrás de otras ventanas).
    Windows: fallback a captura de región con mss."""
    if platform_utils.IS_LINUX:
        try:
            from Xlib import display as xlib_display, X
            from PIL import Image
            wid_int = int(wid, 16) if isinstance(wid, str) else int(wid)
            d = xlib_display.Display()
            win = d.create_resource_object('window', wid_int)
            geom = win.get_geometry()
            w, h = geom.width, geom.height
            if w < 1 or h < 1:
                return None
            raw = win.get_image(0, 0, w, h, X.ZPixmap, 0xffffffff)
            img = Image.frombytes('RGBA', (w, h), raw.data, 'raw', 'BGRA')
            img = img.convert('RGB')
            th = max(1, round(max_w * h / w))
            img = img.resize((max_w, th), Image.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, 'JPEG', quality=60)
            return 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode()
        except Exception:
            return None
    else:
        # Windows: captura región via mss (fallback)
        region = _get_window_region(wid)
        if region:
            try:
                import mss
                with mss.mss() as sct:
                    return _capture_thumb(sct, region, max_w)
            except Exception:
                pass
        return None


def _find_desktop_icon(classes):
    """Devuelve el nombre de icono de la app buscando en archivos .desktop por WM_CLASS.
    Solo funciona en Linux; en Windows retorna None."""
    if platform_utils.IS_WINDOWS:
        return None
    lower = [c.lower() for c in classes]
    dirs = [
        '/usr/share/applications',
        os.path.expanduser('~/.local/share/applications'),
        '/usr/local/share/applications',
        '/var/lib/snapd/desktop/applications',
        '/var/lib/flatpak/exports/share/applications',
    ]
    second_pass = []
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for fname in os.listdir(d):
            if not fname.endswith('.desktop'):
                continue
            try:
                with open(os.path.join(d, fname), encoding='utf-8', errors='ignore') as f:
                    text = f.read()
                icon_m = re.search(r'^Icon=(.+)$', text, re.MULTILINE)
                if not icon_m:
                    continue
                icon = icon_m.group(1).strip()
                swm = re.search(r'^StartupWMClass=(.+)$', text, re.MULTILINE)
                if swm and swm.group(1).strip().lower() in lower:
                    return icon
                stem = fname[:-8].lower()
                if stem in lower:
                    second_pass.append(icon)
            except Exception:
                pass
    return second_pass[0] if second_pass else None


def _find_icon_path(name, preferred_size=48):
    """Resuelve un nombre de icono a la ruta del archivo.
    Linux: GTK IconTheme + /usr/share/pixmaps.
    Windows: retorna None (iconos embebidos en .exe no se extraen)."""
    if not name:
        return None
    if os.path.isabs(name):
        return name if os.path.exists(name) else None
    if platform_utils.IS_WINDOWS:
        return None
    base = os.path.splitext(os.path.basename(name))[0]
    try:
        import gi
        gi.require_version('Gtk', '3.0')
        from gi.repository import Gtk
        info = Gtk.IconTheme.get_default().lookup_icon(base, preferred_size, 0)
        if info:
            return info.get_filename()
    except Exception:
        pass
    for n in (name, base):
        for ext in ('png', 'svg', 'xpm'):
            p = f'/usr/share/pixmaps/{n}.{ext}'
            if os.path.exists(p):
                return p
    # Sin GTK (lo normal en KDE): buscar en los temas de iconos a mano.
    for tema in ('/usr/share/icons/hicolor', '/usr/share/icons/breeze',
                 '/var/lib/flatpak/exports/share/icons/hicolor',
                 os.path.expanduser('~/.local/share/icons/hicolor')):
        for sub in ('48x48/apps', 'apps/48', '64x64/apps', 'apps/64', '128x128/apps',
                    '256x256/apps', 'scalable/apps', '32x32/apps', 'apps/32'):
            for ext in ('png', 'svg'):
                p = os.path.join(tema, sub, f'{base}.{ext}')
                if os.path.exists(p):
                    return p
    return None


def _icon_to_b64(path):
    """Convierte un archivo de icono (PNG/SVG/XPM) a data URI base64."""
    if not path:
        return None
    try:
        if path.endswith('.svg'):
            return 'data:image/svg+xml;base64,' + base64.b64encode(
                open(path, 'rb').read()).decode()
        from PIL import Image
        img = Image.open(path).convert('RGBA')
        bg = Image.new('RGBA', img.size, (26, 29, 42, 255))
        bg.paste(img, mask=img.split()[3])
        img = bg.convert('RGB').resize((48, 48), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, 'PNG')
        return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return None


def _get_window_app_icon(wid):
    """Obtiene el icono de la aplicación de una ventana.
    Linux: WM_CLASS + .desktop.  Windows: no implementado (retorna None)."""
    if platform_utils.IS_WINDOWS:
        return None
    try:
        wid_hex = wid if isinstance(wid, str) else hex(wid)
        r = subprocess.run(['xprop', '-id', wid_hex, '-notype', 'WM_CLASS'],
                           capture_output=True, text=True, timeout=1)
        classes = re.findall(r'"([^"]+)"', r.stdout)
        if not classes:
            return None
        return _icono_de_clases(tuple(classes[::-1]))
    except Exception:
        return None


@functools.lru_cache(maxsize=256)
def _icono_de_clases(classes):
    """Icono (data URI) de una aplicación a partir de sus identificadores, del
    más fiable al menos (nombre del .desktop, clase, instancia). Se cachea: el
    selector recorre todos los .desktop por cada ventana."""
    if not classes or platform_utils.IS_WINDOWS:
        return None
    try:
        icon_name = _find_desktop_icon(list(classes)) or classes[0].lower()
        return _icon_to_b64(_find_icon_path(icon_name))
    except Exception:
        return None


def _etiqueta_completa(ancho, alto, n_monitores):
    if n_monitores > 1:
        return f'Pantalla completa: los {n_monitores} monitores ({ancho}×{alto})'
    return f'Pantalla completa ({ancho}×{alto})'


def _thumb_from_image(img, max_w=192):
    """Genera un thumbnail JPEG base64 a partir de una PIL.Image."""
    try:
        th = max(1, round(max_w * img.height / img.width))
        img = img.resize((max_w, th))
        buf = io.BytesIO()
        img.save(buf, 'JPEG', quality=60)
        return 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return None


@socketio.on('get_screens')
@solo_profesor
def on_get_screens():
    try:
        screens = []
        # Este selector es la alternativa al portal del navegador. No abrir
        # otro portal al generar miniaturas ni al comenzar la transmisión.
        sid = request.sid

        def _esperando(_error):
            socketio.emit('screens_status', {
                'message': 'Esperando a que el escritorio termine de arrancar…'}, to=sid)

        # Recién encendido el equipo Plasma tarda en aceptar capturas: esperar
        # hasta 30 s antes de recurrir al selector de Chrome.
        capturer = _crear_capturador_profesor(verbose=False, espera_max=30.0,
                                              al_esperar=_esperando)
        try:
            if capturer.name == 'mss':
                sct = capturer._sct
                n_monitores = len(sct.monitors) - 1
                for i, mon in enumerate(sct.monitors):
                    if i == 0:
                        label = _etiqueta_completa(mon['width'], mon['height'], n_monitores)
                    elif n_monitores == 1:
                        continue    # un solo monitor: la misma imagen que «Pantalla completa»
                    else:
                        label = f'Monitor {i} ({mon["width"]}×{mon["height"]})'
                    screens.append({
                        'type': 'monitor', 'index': i, 'label': label,
                        'thumb': _capture_thumb(sct, mon),
                    })
                for win in _get_window_list():
                    # Capturar via Xlib (contenido real de la ventana, sin solapamiento)
                    # Si falla, usar mss como fallback (región de pantalla)
                    thumb = _capture_window_thumb(win['wid'])
                    if thumb is None:
                        region = {'left': win['x'], 'top': win['y'],
                                  'width': win['w'], 'height': win['h']}
                        thumb = _capture_thumb(sct, region)
                    screens.append({
                        'type': 'window', 'wid': win['wid'], 'label': win['title'],
                        'thumb': thumb,
                        'icon': _get_window_app_icon(win['wid']),
                    })
            else:
                # Wayland (spectacle/grim/gnome-screenshot): la herramienta
                # captura el escritorio entero; cada monitor y cada ventana se
                # recortan de esa misma imagen con la geometría de KWin.
                datos = kwin_info.consultar()      # None fuera de KDE
                mons = capturer.monitors() if hasattr(capturer, 'monitors') else []
                if not isinstance(mons, list):
                    mons = []
                img = capturer.grab()
                n_monitores = max(0, len(mons) - 1)     # [todo, m1, m2, …]
                screens.append({
                    'type': 'monitor', 'index': 0,
                    'label': _etiqueta_completa(img.width, img.height, n_monitores),
                    'thumb': _thumb_from_image(img),
                })
                if n_monitores > 1:
                    for i, mon in enumerate(mons[1:], start=1):
                        parte = screen_capture.recortar(img, mon, mons[0])
                        if parte is None:
                            parte = img
                        nombre = f' — {mon["name"]}' if mon.get('name') else ''
                        principal = ' · principal' if mon.get('primary') else ''
                        screens.append({
                            'type': 'monitor', 'index': i,
                            'label': f'Monitor {i}{nombre} ({parte.width}×{parte.height}){principal}',
                            'thumb': _thumb_from_image(parte),
                        })
                todo = mons[0] if mons else None
                for win in kwin_info.ventanas(datos):
                    if 'VIGIA' in win['title'] or win['width'] < 50 or win['height'] < 50:
                        continue
                    # Minimizada o en otro escritorio: sin miniatura (al
                    # compartirla se trae al frente).
                    parte = screen_capture.recortar(img, win, todo) if win['visible'] else None
                    screens.append({
                        'type': 'window', 'wid': win['wid'], 'label': win['title'],
                        'thumb': _thumb_from_image(parte) if parte is not None else None,
                        'icon': _icono_de_clases(tuple(win['classes'])),
                    })
        finally:
            capturer.close()
        emit('screens_list', {'screens': screens})
    except Exception as e:
        emit('screens_list', {'error': f'Error al obtener pantallas: {e}'})


# El puntero viaja separado de la imagen: funciona incluso con una diapositiva
# estática, sin volver a codificar la pantalla a cada movimiento.
_pointers = {}
_jpeg_shares = {}


def _send_pointer(state, point, click=False):
    for sid in (state['sids'] or list(students)):
        if sid in students:
            socketio.emit('teacher_pointer', {'point': point, 'click': click}, to=sid)


def _stop_pointer(sid):
    state = _pointers.pop(sid, None)
    if state:
        _send_pointer(state, None)


def _pointer_monitor(wayland, width, height):
    if wayland:
        monitors = screen_capture.wayland_monitors()
    else:
        import mss
        with mss.mss() as sct:
            monitors = sct.monitors[1:]
    if len(monitors) == 1:
        return monitors[0]
    # El navegador puede reducir la imagen. Solo inferir la pantalla si
    # la proporción identifica un monitor de forma inequívoca.
    if width and height:
        matches = [m for m in monitors
                   if abs(m['width'] / m['height'] - width / height) < .005]
        if len(matches) == 1:
            return matches[0]
    return None


def _desktop_pointer_loop(sid, state, capture, source):
    cursor = clicks = None
    try:
        wayland = screen_capture.is_wayland()
        window_id = None
        area = None
        if not capture:
            surface = source.get('surface')
            if surface == 'window' and not wayland:
                window_id = str(source.get('windowId', ''))
                if not window_id.isdecimal() or not int(window_id):
                    return
            elif surface == 'monitor' or source.get('desktop'):
                area = _pointer_monitor(wayland, source.get('width'), source.get('height'))
                if not area:
                    return
            else:
                return
        if wayland:
            clicks = kwin_info.clics()
        else:
            cursor = platform_utils.desktop_pointer()
        last, sent, refreshed = None, 0, 0
        pressed = False
        while _pointers.get(sid) is state:
            now = time.monotonic()
            if capture:
                if not capture['running']:
                    return
                area = capture.get('area')
                if not area and 'area' not in capture:
                    socketio.sleep(.05)
                    continue
            elif window_id and now - refreshed >= .15:
                area = _get_window_region(window_id)
                refreshed = now
            if not area or not area['width'] or not area['height']:
                return
            click = False
            if wayland:
                if clicks:
                    try:
                        click = next(clicks)
                    except (RuntimeError, OSError, StopIteration) as exc:
                        print(f'[VIGIA] {exc}')
                        clicks = None
                        socketio.emit('pointer_clicks_unavailable', {}, to=sid)
                pos = (kwin_info.consultar(max_age=0 if click else .03, timeout=1) or {}).get('cursor')
                if not pos:
                    return
            else:
                pos = next(cursor)
                click = pos[2] and not pressed
                pressed = pos[2]
            x = (pos[0] - area['left']) / area['width']
            y = (pos[1] - area['top']) / area['height']
            point = [x, y] if 0 <= x < 1 and 0 <= y < 1 else None
            click = click and point is not None
            changed = point != last and now - sent >= 0.03
            if _pointers.get(sid) is state and (click or changed or now - sent >= 1):
                _send_pointer(state, point, click)
                last, sent = point, now
            socketio.sleep(.032 if wayland else .008)
    except Exception as exc:
        print(f'[VIGIA] Puntero de escritorio no disponible: {exc}')
    finally:
        if cursor:
            cursor.close()
        if clicks:
            clicks.close()
        if _pointers.get(sid) is state:
            _stop_pointer(sid)
            socketio.emit('pointer_unavailable', {}, to=sid)


@socketio.on('teacher_pointer_mode')
@solo_profesor
def on_pointer_mode(data):
    sid = request.sid
    if sid not in _teacher_sids:
        return
    _stop_pointer(sid)
    if not data.get('enabled'):
        return
    capture = _teacher_capture if _teacher_capture['running'] and _teacher_capture['sid'] == sid else None
    if capture:
        targets = capture['sids']
    elif _teacher_stream['active'] and _teacher_stream['sid'] == sid:
        targets = _teacher_stream['sids']
    elif sid in _jpeg_shares:
        targets = _jpeg_shares[sid]
    else:
        return
    if _accesos.get(request.sid) != 'local' or request.remote_addr not in ('127.0.0.1', '::1'):
        emit('pointer_unavailable', {})
        return
    state = {'sids': targets}
    _pointers[sid] = state
    socketio.start_background_task(_desktop_pointer_loop, sid, state, capture, data)


def _estado_compartir():
    """¿Se está compartiendo la pantalla del profesor, y desde dónde se pidió?"""
    if _teacher_capture['running']:
        return {'activo': True, 'captura': True,
                'movil': _teacher_capture.get('acceso') not in (None, 'local')}
    return {'activo': bool(_teacher_stream['active'] or _jpeg_shares),
            'captura': False, 'movil': False}


def _anunciar_compartir():
    socketio.emit('compartir_estado', _estado_compartir(), to='professors')


@socketio.on('parar_compartir')
@solo_profesor
def on_parar_compartir(_data=None):
    """Deja de compartir la pantalla, la haya empezado quien la haya empezado."""
    if _teacher_capture['running']:
        on_stop_teacher_capture()
        return
    # El vídeo lo captura el navegador de un panel: solo él puede pararlo.
    emisores = set(_jpeg_shares)
    if _teacher_stream['active']:
        emisores.add(_teacher_stream['sid'])
    for sid in emisores:
        socketio.emit('detener_compartir', {}, to=sid)


@socketio.on('start_teacher_capture')
@solo_profesor
def on_start_teacher_capture(data=None):
    global _teacher_capture
    _teacher_capture['running'] = False  # detener captura previa si la hubiera
    data = data or {}
    # Cada tarea conserva su propio estado: una captura lenta de una sesión
    # anterior no debe reactivarse al compartir de nuevo.
    _teacher_capture = {
        'sid': request.sid, 'acceso': _accesos.get(request.sid),
        'type': data.get('type', 'monitor'),
        'monitor': data.get('monitor', 1), 'wid': data.get('wid'),
        'sids': data.get('sids') or None, 'running': True,
    }
    # start_background_task crea un green thread de eventlet (no un hilo OS),
    # garantizando que socketio.emit(broadcast=True) llegue a todos los clientes.
    socketio.start_background_task(_teacher_capture_loop, _teacher_capture)
    _anunciar_compartir()
    print('[📺] Compartir pantalla del profesor: iniciado')


@socketio.on('stop_teacher_capture')
@solo_profesor
def on_stop_teacher_capture():
    _stop_pointer(request.sid)
    _teacher_capture['running'] = False
    socketio.emit('teacher_screen', {'activa': False}, to='alumnos')
    _anunciar_compartir()
    print('[📺] Compartir pantalla del profesor: detenido')


def _emitir_a_alumnos(evento, payload):
    """Manda un evento a los alumnos destinatarios del stream del profesor."""
    sids = _teacher_stream.get('sids')
    if sids:
        for sid in sids:
            if sid in students:
                socketio.emit(evento, payload, to=sid)
    else:
        socketio.emit(evento, payload, to='alumnos')


@socketio.on('teacher_stream_start')
@solo_profesor
def on_teacher_stream_start(data):
    """El panel empieza a emitir su pantalla como vídeo comprimido."""
    _teacher_stream.update(
        active=True,
        sid=request.sid,
        sids=data.get('sids') or None,
        codec='vp8' if str(data.get('codec', 'h264')).lower() == 'vp8' else 'h264',
        w=int(data.get('w', 0) or 0),
        h=int(data.get('h', 0) or 0),
    )
    _emitir_a_alumnos('teacher_stream_start', {
        'codec': _teacher_stream['codec'],
        'w': _teacher_stream['w'], 'h': _teacher_stream['h'],
    })
    _anunciar_compartir()
    destinos = len(_teacher_stream['sids']) if _teacher_stream['sids'] else len(students)
    print(f"[*] Pantalla del profesor por vídeo {_teacher_stream['codec'].upper()} "
          f"{_teacher_stream['w']}x{_teacher_stream['h']} → {destinos} alumno(s)")


@socketio.on('teacher_stream_chunk')
@solo_profesor
def on_teacher_stream_chunk(data):
    """Reparte un trozo codificado. Los bytes no se tocan ni se copian."""
    if not _teacher_stream['active'] or request.sid != _teacher_stream['sid']:
        return
    _emitir_a_alumnos('teacher_stream_chunk', data)


@socketio.on('teacher_stream_stop')
@solo_profesor
def on_teacher_stream_stop(_data=None):
    if not _teacher_stream['active']:
        return
    _stop_pointer(_teacher_stream['sid'])
    _teacher_stream['active'] = False
    _emitir_a_alumnos('teacher_stream_stop', {})
    _teacher_stream['sid'] = None
    _teacher_stream['sids'] = None
    _anunciar_compartir()
    print("[*] Fin de la pantalla del profesor (vídeo)")


@socketio.on('teacher_screenshot')
@solo_profesor
def on_teacher_screenshot(data):
    activa = data.get('activa', True)
    if activa:
        nuevo = request.sid not in _jpeg_shares
        _jpeg_shares[request.sid] = data.get('sids')
        if nuevo:
            _anunciar_compartir()
    else:
        _jpeg_shares.pop(request.sid, None)
        _stop_pointer(request.sid)
        _anunciar_compartir()
    payload = {'activa': activa, 'image': data.get('image') if activa else None}
    sids = data.get('sids')
    if sids:
        for sid in sids:
            socketio.emit('teacher_screen', payload, to=sid)
    else:
        socketio.emit('teacher_screen', payload, to='alumnos')


@socketio.on('run_command')
@solo_profesor
def on_run_command(data):
    sids = data.get('sids', [])
    cmd = data.get('command', '').strip()
    cmd_id = str(data.get('cmd_id', ''))
    if not cmd or not sids:
        return
    admin = data.get('como') != 'usuario'
    sent = 0
    for sid in sids:
        if sid in students:
            agente = _agente_de(sid) if admin else None
            _ordenes[(cmd_id, agente or sid)] = sid
            if agente:
                _ordenar(agente, {'op': 'ejecutar', 'cmd': cmd, 'cmd_id': cmd_id})
            else:
                socketio.emit('exec_command', {'command': cmd, 'cmd_id': cmd_id}, to=sid)
            sent += 1
    print(f"[>_] Comando enviado a {sent} cliente(s): {cmd[:80]}")


@socketio.on('cancel_command')
@solo_profesor
def on_cancel_command(data):
    """Para un comando en marcha en los equipos que aún no han terminado."""
    cmd_id = str((data or {}).get('cmd_id', ''))
    for (orden, destino), sid in list(_ordenes.items()):
        if orden == cmd_id and (destino in _agentes or students.get(sid, {}).get('consola')):
            _ordenar(destino, {'op': 'parar', 'cmd_id': cmd_id})


def _resultado_comando(evento, data, terminado):
    clave = (str(data.get('cmd_id', '')), request.sid)
    sid = _ordenes.pop(clave, None) if terminado else _ordenes.get(clave)
    if sid not in students:
        return
    socketio.emit(evento, {
        'sid': sid,
        'name': students[sid]['name'],
        'cmd_id': clave[0],
        'command': data.get('command', ''),
        'stdout': data.get('stdout', ''),
        'stderr': data.get('stderr', ''),
        'returncode': data.get('returncode', -1) if terminado else None,
        'cwd': data.get('cwd', ''),
        'admin': request.sid in _agentes,
    }, to='professors')


@socketio.on('command_partial')
def on_command_partial(data):
    _resultado_comando('command_progress', data, False)


@socketio.on('command_output')
def on_command_output(data):
    _resultado_comando('command_result', data, True)


# ── Servicio de administrador de los alumnos (vigia_agente.py) ───────────────

_firmante = vigia_firma.Firmante()
_agentes = {}           # sid del servicio → {equipo, nonce, i, listo}
_bloqueados = set()     # equipos bloqueados (platform_utils.machine_key)
_consolas = {}          # terminal → {prof, destino}
_ordenes = {}           # (cmd_id, destino) → sid del alumno
_orden_lock = threading.Lock()


def _ordenar(destino, orden):
    """Orden numerada a un servicio (firmada) o al cliente de un alumno."""
    with _orden_lock:
        quien = _agentes.get(destino) or students.get(destino)
        if quien is None:
            return
        quien['i'] = quien.get('i', 0) + 1
        orden = {**orden, 'i': quien['i']}
        if destino in _agentes:
            socketio.emit('agente_orden', _firmante.firmar({**orden, 'n': quien['nonce']}), to=destino)
        else:
            socketio.emit('consola', orden, to=destino)


def _agente_de(sid, listo=True):
    """sid del servicio de administrador del equipo de ese alumno, o None."""
    equipo = students.get(sid, {}).get('equipo')
    return next((a for a, d in list(_agentes.items()) if d['equipo'] == equipo and (d['listo'] or not listo)), None)


def _aplicar_bloqueo(sid):
    locked = students[sid]['locked']
    agente = _agente_de(sid)
    for a, d in list(_agentes.items()):
        if d['listo'] and d['equipo'] == students[sid]['equipo']:
            _ordenar(a, {'op': 'bloqueo', 'on': locked})
    # «agente»: en Windows el velo lo pone el servicio y el cliente no lo repite.
    socketio.emit('lock_screen' if locked else 'unlock_screen', {'agente': bool(agente)} if locked else {}, to=sid)


def _apagar(sid):
    agente = _agente_de(sid)
    if agente:
        _ordenar(agente, {'op': 'apagar'})
    else:
        socketio.emit('quit_app', {}, to=sid)


@socketio.on('register_agente')
def on_register_agente(data):
    data = data if isinstance(data, dict) else {}
    _agentes[request.sid] = {'equipo': str(data.get('id') or '')[:300], 'nonce': str(data.get('nonce') or '')[:100],
                             'i': 0, 'listo': False}
    emit('agente_clave', {'clave': _firmante.publica()})


@socketio.on('agente_listo')
def on_agente_listo(data):
    agente = _agentes.get(request.sid)
    if agente is None:
        return
    agente['listo'] = bool(data.get('ok')) and bool(_firmante.publica())
    print(f"[+] Servicio de administrador de {_get_client_ip()}: "
          f"{'listo' if agente['listo'] else 'está vinculado a otro servidor'}")
    # Se reconecta solo tras un corte: repetirle el estado de su equipo.
    for sid in [s for s, d in list(students.items()) if d['equipo'] == agente['equipo']]:
        if agente['listo']:
            _aplicar_bloqueo(sid)


@socketio.on('consola_abrir')
@solo_profesor
def on_consola_abrir(data):
    """Terminal interactiva en un equipo. Responde (acuse) {t, admin, aviso} o {error}."""
    sid = data.get('sid')
    if sid not in students:
        return {'error': 'El alumno ya no está conectado.'}
    admin = data.get('como') != 'usuario'
    destino = _agente_de(sid) if admin else None
    aviso = ''
    if admin and destino is None:
        aviso = ('Este equipo está vinculado a otro servidor VIGIA. Reinstala el cliente para usar aquí la consola de administrador.'
                 if _agente_de(sid, listo=False) else
                 'Sin permisos de administrador: instala la última versión del cliente en este equipo.')
    if destino is None and not students[sid]['consola']:
        return {'error': 'El cliente de este equipo es antiguo y no tiene consola interactiva.'}
    destino = destino or sid
    t = secrets.token_urlsafe(9)
    _consolas[t] = {'prof': request.sid, 'destino': destino}
    _ordenar(destino, {'op': 'abrir', 't': t, 'cols': data.get('cols'), 'filas': data.get('filas')})
    return {'t': t, 'admin': destino in _agentes, 'aviso': aviso}


@socketio.on('consola_orden')
@solo_profesor
def on_consola_orden(data):
    """Teclas, tamaño o cierre. El panel espera el acuse antes de mandar más."""
    consola = _consolas.get(data.get('t'))
    if consola is None or consola['prof'] != request.sid or data.get('op') not in ('escribir', 'tam', 'cerrar'):
        return False
    orden = {k: data[k] for k in ('op', 't', 'cols', 'filas') if k in data}
    if data['op'] == 'escribir':
        orden['d'] = str(data.get('d', ''))[:200000]
    _ordenar(consola['destino'], orden)
    return True


@socketio.on('consola_salida')
def on_consola_salida(data):
    consola = _consolas.get(data.get('t'))
    if consola and consola['destino'] == request.sid:
        socketio.emit('consola_salida', {'t': data['t'], 'd': data.get('d', b'')}, to=consola['prof'])
    return True


@socketio.on('consola_fin')
def on_consola_fin(data):
    consola = _consolas.get(data.get('t'))
    if consola and consola['destino'] == request.sid:
        _consolas.pop(data['t'], None)
        socketio.emit('consola_fin', {k: data.get(k) for k in ('t', 'codigo', 'error')}, to=consola['prof'])


def _limpiar_consolas(sid):
    """Se fue un panel (cerrar sus terminales) o un equipo (avisar al panel)."""
    agente = _agentes.pop(sid, None)
    for alumno, d in list(students.items()):
        if agente and d['locked'] and d['equipo'] == agente['equipo']:
            _aplicar_bloqueo(alumno)        # que lo cubra al menos el cliente
    for t, consola in list(_consolas.items()):
        if consola['prof'] == sid:
            _consolas.pop(t, None)
            _ordenar(consola['destino'], {'op': 'cerrar', 't': t})
        elif consola['destino'] == sid:
            _consolas.pop(t, None)
            socketio.emit('consola_fin', {'t': t, 'error': 'Se ha perdido la conexión con el equipo.'},
                          to=consola['prof'])
    for clave, alumno in list(_ordenes.items()):
        if clave[1] == sid:
            _ordenes.pop(clave, None)
            if alumno in students:
                socketio.emit('command_result', {
                    'sid': alumno, 'name': students[alumno]['name'], 'cmd_id': clave[0], 'command': '', 'stdout': '',
                    'stderr': 'Se ha perdido la conexión con el equipo.', 'returncode': -1, 'cwd': '',
                    'admin': False}, to='professors')


@socketio.on('send_message_to_many')
@solo_profesor
def on_send_message_to_many(data):
    sids = data.get('sids', [])
    payload = {
        'title': data.get('title', 'Mensaje'),
        'body': data.get('body', '').strip(),
        'attachments': data.get('attachments', []),
    }
    if not (payload['body'] or payload['attachments']):
        return
    n_sent = 0
    for sid in sids:
        if sid in students:
            socketio.emit('show_message', payload, to=sid)
            n_sent += 1
    n = len(payload['attachments'])
    print(f"[*] Mensaje enviado a {n_sent} alumno(s) seleccionados: {payload['title']}" + (f" ({n} adjunto(s))" if n else ""))


@socketio.on('start_view')
@solo_profesor
def on_start_view(data):
    student_sid = data.get('sid')
    mode = data.get('mode', 'view')
    if student_sid in students:
        previous = viewers.get(student_sid)
        if previous and previous['prof_sid'] != request.sid:
            socketio.emit('student_view_ended', {'sid': student_sid}, to=previous['prof_sid'])
        session = data.get('session')
        viewers[student_sid] = {'prof_sid': request.sid, 'mode': mode, 'session': session}
        socketio.emit('viewer_start', {
            'mode': mode, 'session': session, 'config': _performance_config,
            'frame_ack': bool(data.get('frame_ack')),
            'binary_frames': bool(data.get('binary_frames')),
        }, to=student_sid)
        print(f"[👁] Modo {mode} iniciado en: {students[student_sid]['name']}")


@socketio.on('stop_view')
@solo_profesor
def on_stop_view(data):
    student_sid = data.get('sid')
    if student_sid in viewers and viewers[student_sid]['prof_sid'] == request.sid:
        if 'session' in data and data['session'] != viewers[student_sid].get('session'):
            return
        viewer = viewers.pop(student_sid)
        socketio.emit('viewer_stop', {'session': viewer.get('session')}, to=student_sid)
        print(f"[👁] Modo observación finalizado.")


@socketio.on('remote_frame')
def on_remote_frame(data):
    # Retransmitir frame de alumno al profesor que lo observa
    v_data = viewers.get(request.sid)
    if v_data and (data.get('session') is None or data['session'] == v_data.get('session')):
        socketio.emit('live_frame', {
            'sid':    request.sid,
            'image':  data.get('image'),
            'orig_w': data.get('orig_w', 1280),
            'orig_h': data.get('orig_h', 720),
            'seq': data.get('seq'),
            'session': v_data.get('session'),
        }, to=v_data['prof_sid'])


@socketio.on('live_frame_ack')
@solo_profesor
def on_live_frame_ack(data):
    student_sid = data.get('sid')
    viewer = viewers.get(student_sid)
    if viewer and viewer['prof_sid'] == request.sid and data.get('session') == viewer.get('session'):
        socketio.emit('remote_frame_ack', {
            'seq': data.get('seq'), 'session': viewer.get('session'),
        }, to=student_sid)


@socketio.on('view_transport')
@solo_profesor
def on_view_transport(data):
    student_sid = data.get('sid')
    viewer = viewers.get(student_sid)
    if viewer and viewer['prof_sid'] == request.sid and data.get('session') == viewer.get('session'):
        socketio.emit('viewer_transport', {
            'transport': data.get('transport'), 'session': viewer.get('session'),
        }, to=student_sid)


@socketio.on('screen_info')
def on_screen_info(data):
    # El cliente envía su resolución real de pantalla; reenviar al profesor observador
    v_data = viewers.get(request.sid)
    if v_data:
        socketio.emit('screen_info', {
            'sid': request.sid,
            'w':   data.get('w', 1280),
            'h':   data.get('h', 720),
        }, to=v_data['prof_sid'])


@socketio.on('remote_input')
@solo_profesor
def on_remote_input(data):
    student_sid = data.get('sid')
    v_data = viewers.get(student_sid)
    if (v_data and v_data['prof_sid'] == request.sid and v_data['mode'] == 'control'
            and data.get('session', v_data.get('session')) == v_data.get('session')):
        socketio.emit('do_input', data, to=student_sid)


@socketio.on('get_clipboard')
@solo_profesor
def on_get_clipboard(data):
    student_sid = data.get('sid')
    v_data = viewers.get(student_sid)
    if (v_data and v_data['prof_sid'] == request.sid and v_data['mode'] == 'control'
            and data.get('session', v_data.get('session')) == v_data.get('session')):
        socketio.emit('get_clipboard', {'session': v_data.get('session'), 'id': data.get('id')},
                      to=student_sid)


@socketio.on('clipboard_data')
def on_clipboard_data(data):
    view = viewers.get(request.sid)
    if not view or view['mode'] != 'control':
        return
    if data.get('session', view.get('session')) != view.get('session'):
        return
    payload = {key: data[key] for key in ('text', 'error', 'pasted', 'unchanged', 'id') if key in data}
    payload.update(sid=request.sid, session=view.get('session'))
    socketio.emit('clipboard_data', payload, to=view['prof_sid'])


# ── Móviles vinculados ───────────────────────────────────────────────────────

def _anunciar_moviles():
    conectados = set(_accesos.values())
    socketio.emit('moviles', _moviles.listar(conectados), to='equipo_profesor')


def _desvincular(ident):
    """Retira el permiso y corta sus conexiones abiertas."""
    if not _moviles.revocar(ident):
        return
    for sid in [s for s, acceso in list(_accesos.items()) if acceso == ident]:
        _accesos.pop(sid, None)
        socketio.emit('acceso_denegado', {}, to=sid)
        # No flask_socketio.disconnect: aquí se llega también desde el hilo del
        # túnel, sin petición en curso.
        socketio.server.disconnect(sid, namespace='/')
    _anunciar_moviles()


@socketio.on('movil_codigo')
@solo_equipo_profesor
def on_movil_codigo(_data=None):
    """Código nuevo para el QR. El anterior deja de valer."""
    emit('movil_codigo', {
        'codigo': _moviles.nuevo_codigo(), 'segundos': movil.CODIGO_SEGUNDOS,
        'ips': movil.ips_locales(max_age=0), 'puerto': int(request.environ.get('SERVER_PORT') or 5000),
    })


@socketio.on('movil_codigo_anular')
@solo_equipo_profesor
def on_movil_codigo_anular(_data=None):
    _moviles.anular_codigo()


@socketio.on('movil_desvincular')
@solo_equipo_profesor
def on_movil_desvincular(data):
    if isinstance(data, dict) and isinstance(data.get('id'), str):
        _desvincular(data['id'])


# ── Acceso desde fuera del aula ──────────────────────────────────────────────

def _al_cambiar_tunel(estado):
    if estado['estado'] in ('apagado', 'error'):
        # La dirección ya no existe: ni los permisos ni el código que la usaban.
        _moviles.anular_codigo()
        for ident in _moviles.temporales():
            _desvincular(ident)
    socketio.emit('movil_tunel', estado, to='equipo_profesor')


@socketio.on('movil_tunel')
@solo_equipo_profesor
def on_movil_tunel(data):
    if isinstance(data, dict) and data.get('activo') is True:
        _tunel.iniciar(int(request.environ.get('SERVER_PORT') or 5000))
    else:
        _tunel.parar()


# ── Señalización WebRTC ───────────────────────────────────────────────────────

@socketio.on('webrtc_offer')
@solo_profesor
def on_webrtc_offer(data):
    student_sid = data.get('sid')
    viewer = viewers.get(student_sid)
    if not viewer or viewer['prof_sid'] != request.sid or data.get('session') != viewer.get('session'):
        return
    socketio.emit('webrtc_offer', {
        'sdp': data.get('sdp'),
        'prof_sid': request.sid,
        'session': viewer.get('session'),
    }, to=student_sid)

@socketio.on('webrtc_answer')
def on_webrtc_answer(data):
    prof_sid = data.get('prof_sid')
    v_data = viewers.get(request.sid)
    if not v_data or v_data['prof_sid'] != prof_sid or data.get('session') != v_data.get('session'):
        return
    socketio.emit('webrtc_answer', {
        'sid': request.sid,
        'sdp': data.get('sdp'),
        'session': v_data.get('session'),
    }, to=prof_sid)

@socketio.on('webrtc_ice')
def on_webrtc_ice(data):
    if 'sid' in data:  # Dashboard → Cliente
        student_sid = data['sid']
        viewer = viewers.get(student_sid)
        if viewer and viewer['prof_sid'] == request.sid and data.get('session') == viewer.get('session'):
            socketio.emit('webrtc_ice', {'candidate': data.get('candidate'),
                                       'session': viewer.get('session')}, to=student_sid)
    elif 'prof_sid' in data:  # Cliente → Dashboard
        prof_sid = data['prof_sid']
        v_data = viewers.get(request.sid)
        if v_data and v_data['prof_sid'] == prof_sid and data.get('session') == v_data.get('session'):
            socketio.emit('webrtc_ice', {
                'sid': request.sid,
                'candidate': data.get('candidate'),
                'session': v_data.get('session'),
            }, to=prof_sid)


# ── Arranque ─────────────────────────────────────────────────────────────────

def _auto_open_browser(port):
    """En Windows, abre el dashboard en localhost (contexto seguro → getDisplayMedia funciona).
    Busca Chrome/Edge primero para modo --app; si no hay, abre el navegador por defecto."""
    if not platform_utils.IS_WINDOWS:
        return
    import shutil, tempfile
    # Esperar a que el servidor esté listo (max 15s)
    import socket as _sock
    for _ in range(30):
        try:
            with _sock.create_connection(('127.0.0.1', port), timeout=0.5):
                break
        except OSError:
            time.sleep(0.5)
    url = f'http://localhost:{port}/'
    # Buscar Chrome o Edge para modo --app (sin barra de herramientas)
    candidates = []
    for env_var in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
        base = os.environ.get(env_var, '')
        if not base:
            continue
        candidates.append(os.path.join(base, 'Google', 'Chrome', 'Application', 'chrome.exe'))
        candidates.append(os.path.join(base, 'Microsoft', 'Edge', 'Application', 'msedge.exe'))
    browser = None
    for c in candidates:
        if os.path.isfile(c):
            browser = c
            break
    if browser:
        tmpdir = tempfile.mkdtemp(prefix='vigia-chrome-')
        args = [
            browser, f'--app={url}',
            f'--user-data-dir={tmpdir}',
            '--no-first-run', '--no-default-browser-check',
            '--disable-infobars', '--disable-translate',
            '--disable-sync', '--disable-extensions',
            '--disable-background-networking',
        ]
        try:
            # CREATE_NO_WINDOW evita que Chrome herede una consola del padre
            _flags = subprocess.CREATE_NO_WINDOW if platform_utils.IS_WINDOWS else 0
            subprocess.Popen(args, creationflags=_flags)
            print(f'[*] Dashboard abierto en {os.path.basename(browser)} modo app')
        except Exception:
            webbrowser.open(url)
    else:
        webbrowser.open(url)
        print('[*] Dashboard abierto en el navegador del sistema')


if __name__ == '__main__':
    # --no-browser: arrancar sin abrir el dashboard (para tareas programadas / servicios)
    _no_browser = '--no-browser' in sys.argv
    _args = [a for a in sys.argv[1:] if a != '--no-browser']
    port = int(_args[0]) if _args else 5000
    ip = get_local_ip()
    sep = '=' * 52
    print(f"\n{sep}")
    print(f"  VIGIA — Servidor del Profesor")
    print(sep)
    print(f"  Dashboard: http://{ip}:{port}")
    print(f"  Alumnos se conectan a IP: {ip}  puerto: {port}")
    print(f"{sep}\n")

    # En Windows, abrir el navegador automáticamente (salvo --no-browser)
    if platform_utils.IS_WINDOWS and not _no_browser:
        t = threading.Timer(0.5, _auto_open_browser, args=[port])
        t.daemon = True
        t.start()

    # Abierto por el lanzador: morir con él. En un equipo con varios usuarios,
    # un servidor que sobreviviera al cierre de sesión (logout sin cerrar la
    # ventana) ocuparía el puerto y el siguiente usuario no podría capturar.
    _parent = os.environ.get('VIGIA_PARENT_PID', '')
    if _parent.isdecimal() and hasattr(os, 'getppid'):
        def _vigilar_lanzador(parent=int(_parent)):
            while True:
                socketio.sleep(2)
                if os.getppid() != parent:
                    print('[*] El lanzador de VIGIA se ha cerrado: parando el servidor.')
                    os._exit(0)
        socketio.start_background_task(_vigilar_lanzador)

    if async_mode == 'threading':
        # Sin eventlet, flask-socketio usa Werkzeug y exige confirmar su uso
        # fuera de desarrollo (RuntimeError si no). Es el modo soportado en
        # Kubuntu 26 (eventlet/greenlet rotos); WebSocket vía simple-websocket.
        socketio.run(app, host='0.0.0.0', port=port, debug=False,
                     allow_unsafe_werkzeug=True)
    else:
        socketio.run(app, host='0.0.0.0', port=port, debug=False)
