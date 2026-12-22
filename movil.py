"""Acceso al panel desde el móvil: emparejamiento por QR y permisos.

El panel manda órdenes a los equipos del aula, así que solo pueden usarlo:
  - el propio equipo del profesor (conexión local), y
  - los dispositivos que el profesor ha vinculado leyendo un código QR.

El QR contiene http://IP:PUERTO/movil#c=CÓDIGO, o la dirección https del
túnel (tunel.py) si el móvil está en otra red. El código es de un solo uso,
caduca a los pocos minutos y se cambia por una clave propia del dispositivo,
que viaja en una cookie HttpOnly. En disco solo se guarda el hash de la clave.
"""

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

COOKIE = 'vigia_movil'
COOKIE_SEGUNDOS = 180 * 24 * 3600
CODIGO_SEGUNDOS = 5 * 60
CODIGO_LARGO = 10
# Sin 0/O, 1/I/L: también se puede teclear a mano.
_ALFABETO = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
_MAX_DISPOSITIVOS = 20
_MAX_FALLOS = 10            # por dirección…
_VENTANA_FALLOS = 5 * 60    # …en este tiempo


def normalizar_codigo(texto):
    """Lo que se teclea a mano: mayúsculas y sin guiones ni espacios."""
    if not isinstance(texto, str):
        return ''
    return ''.join(c for c in texto[:64].upper() if c.isalnum())


def _hash(clave):
    return hashlib.sha256(clave.encode()).hexdigest()


class Dispositivos:
    """Móviles vinculados (en disco) y código de emparejamiento (en memoria)."""

    def __init__(self, archivo):
        self._archivo = archivo
        self._lock = threading.RLock()
        self._codigo = None
        self._caduca = 0.0
        self._fallos = {}       # {ip: [instantes]}
        self._lista = self._cargar()

    def _cargar(self):
        try:
            with open(self._archivo, encoding='utf-8') as f:
                datos = json.load(f)
        except (OSError, ValueError):
            return {}
        if not isinstance(datos, dict):
            return {}
        return {str(i): {'nombre': str(d.get('nombre') or 'Móvil')[:60],
                         'hash': d['hash'],
                         'creado': int(d.get('creado') or 0),
                         'visto': int(d.get('visto') or 0)}
                for i, d in datos.items()
                # Los del túnel no sobreviven a su dirección: ver olvidar_temporales.
                if isinstance(d, dict) and isinstance(d.get('hash'), str) and not d.get('temporal')}

    def _guardar(self):
        try:
            os.makedirs(os.path.dirname(self._archivo), exist_ok=True)
            tmp = self._archivo + '.tmp'
            # Solo lo lee el profesor (en Windows, los permisos de %APPDATA%).
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(self._lista, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self._archivo)
        except OSError as error:
            print(f"[!] No se pudieron guardar los móviles vinculados: {error}")

    # ── Código de emparejamiento ─────────────────────────────────────────────
    def nuevo_codigo(self):
        with self._lock:
            self._codigo = ''.join(secrets.choice(_ALFABETO) for _ in range(CODIGO_LARGO))
            self._caduca = time.monotonic() + CODIGO_SEGUNDOS
            return self._codigo

    def anular_codigo(self):
        with self._lock:
            self._codigo = None

    def _bloqueada(self, ip):
        ahora = time.monotonic()
        for otra, instantes in list(self._fallos.items()):
            vivos = [t for t in instantes if ahora - t < _VENTANA_FALLOS]
            if vivos:
                self._fallos[otra] = vivos
            else:
                del self._fallos[otra]
        return len(self._fallos.get(ip, ())) >= _MAX_FALLOS

    def canjear(self, codigo, nombre, ip='', temporal=False):
        """(clave para la cookie, None) o (None, motivo).

        temporal: vinculado por el túnel. La cookie es de esa dirección, que
        desaparece al cerrarlo, así que el permiso también."""
        with self._lock:
            if self._bloqueada(ip):
                return None, 'Demasiados intentos. Espera unos minutos.'
            valido = (self._codigo is not None and time.monotonic() < self._caduca
                      and hmac.compare_digest(normalizar_codigo(codigo).encode(),
                                              self._codigo.encode()))
            if not valido:
                self._fallos.setdefault(ip, []).append(time.monotonic())
                return None, 'El código no es válido o ha caducado. Genera otro en Configuración.'
            self._codigo = None     # un solo uso
            ident = secrets.token_hex(6)
            clave = secrets.token_urlsafe(32)
            nombre = ' '.join(str(nombre or '').split())[:60] or 'Móvil'
            ahora = int(time.time())
            while len(self._lista) >= _MAX_DISPOSITIVOS:
                del self._lista[min(self._lista, key=lambda i: self._lista[i]['visto'])]
            self._lista[ident] = {'nombre': nombre, 'hash': _hash(clave),
                                  'creado': ahora, 'visto': ahora}
            if temporal:
                self._lista[ident]['temporal'] = True
            self._guardar()
            return f'{ident}.{clave}', None

    # ── Dispositivos ─────────────────────────────────────────────────────────
    def validar(self, cookie):
        """Identificador del dispositivo si la cookie es buena; si no, None."""
        ident, _, clave = (cookie or '').partition('.')
        with self._lock:
            datos = self._lista.get(ident)
            if not datos or not hmac.compare_digest(_hash(clave), datos['hash']):
                return None
            # Una escritura por hora como mucho, no por petición.
            if time.time() - datos['visto'] > 3600:
                datos['visto'] = int(time.time())
                self._guardar()
            return ident

    def nombre(self, ident):
        with self._lock:
            return self._lista.get(ident, {}).get('nombre', '')

    def listar(self, conectados=()):
        with self._lock:
            return [{'id': i, 'nombre': d['nombre'], 'creado': d['creado'],
                     'visto': d['visto'], 'conectado': i in conectados,
                     'fuera': bool(d.get('temporal'))}
                    for i, d in sorted(self._lista.items(), key=lambda x: -x[1]['creado'])]

    def temporales(self):
        with self._lock:
            return [i for i, d in self._lista.items() if d.get('temporal')]

    def revocar(self, ident):
        with self._lock:
            if self._lista.pop(ident, None) is None:
                return False
            self._guardar()
            return True


# ── Direcciones de este equipo ───────────────────────────────────────────────

_ips_cache = (0.0, [])


def _ip_salida(destino):
    """IP con la que este equipo llegaría a «destino» (no envía nada)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((destino, 80))
            return s.getsockname()[0]
    except OSError:
        return None


def ips_locales(max_age=30.0):
    """IPv4 de este equipo, la más probable del aula primero.

    Sin Internet no hay ruta a 8.8.8.8, así que se miran también las interfaces."""
    global _ips_cache
    cuando, ips = _ips_cache
    if cuando and time.monotonic() - cuando < max_age:
        return list(ips)
    candidatas = [_ip_salida('8.8.8.8'), _ip_salida('192.168.255.255'), _ip_salida('10.255.255.255')]
    virtuales = []
    if sys.platform.startswith('linux'):
        try:
            salida = subprocess.run(['ip', '-j', '-4', 'addr'], capture_output=True,
                                    text=True, timeout=2).stdout
            for interfaz in json.loads(salida or '[]'):
                virtual = str(interfaz.get('ifname', '')).startswith(
                    ('docker', 'br-', 'veth', 'virbr', 'vbox', 'vmnet', 'lxc'))
                for dato in interfaz.get('addr_info', []):
                    (virtuales if virtual else candidatas).append(dato.get('local'))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    try:
        candidatas += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    ips = []
    for ip in candidatas + virtuales:
        try:
            dato = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if ip not in ips and not (dato.is_loopback or dato.is_unspecified or dato.is_link_local):
            ips.append(ip)
    _ips_cache = (time.monotonic(), ips)
    return list(ips)


# ── ¿Quién pide? ─────────────────────────────────────────────────────────────

def es_loopback(ip):
    try:
        dato = ipaddress.ip_address((ip or '').split('%')[0])
    except ValueError:
        return False
    return (getattr(dato, 'ipv4_mapped', None) or dato).is_loopback


def mismo_origen(environ):
    """False si la petición sale de una página de OTRO sitio.

    Sin esto, cualquier web abierta en el equipo del profesor podría hablar con
    localhost:5000 y mandar órdenes al aula en su nombre."""
    origen = environ.get('HTTP_ORIGIN')
    if not origen:
        return True         # misma página (GET) o un cliente que no es navegador
    return urlsplit(origen).netloc.lower() == environ.get('HTTP_HOST', '').lower()


def por_tunel(environ):
    """La petición viene de Internet por el túnel de tunel.py.

    cloudflared la entrega desde 127.0.0.1, pero Cloudflare añade siempre estas
    cabeceras y conserva el Host público. Falsificarlas solo quita permisos."""
    host = environ.get('HTTP_HOST', '').split(':')[0].lower().rstrip('.')
    return (host.endswith('.trycloudflare.com')
            or any(c in environ for c in ('HTTP_CF_RAY', 'HTTP_CF_CONNECTING_IP', 'HTTP_CDN_LOOP')))


def ip_cliente(environ):
    """Dirección de quien llama. La cabecera solo vale si la pone el túnel."""
    ip = environ.get('REMOTE_ADDR') or ''
    if por_tunel(environ) and es_loopback(ip):
        return environ.get('HTTP_CF_CONNECTING_IP') or 'túnel'
    return ip


def _host_propio(environ):
    """El Host pedido es este equipo por su nombre local o una IP suya.

    Corta el «DNS rebinding»: un dominio ajeno que resuelve a 127.0.0.1."""
    try:
        host = urlsplit('//' + environ.get('HTTP_HOST', '')).hostname or ''
    except ValueError:
        return False
    if host in ('', 'localhost', socket.gethostname().lower()):
        return True
    return es_loopback(host) or host in ips_locales()


def es_local(environ):
    """La petición nace en el propio equipo del profesor."""
    # Nada que llegue por un túnel o un proxy es de este equipo, aunque la
    # conexión salga de 127.0.0.1.
    if por_tunel(environ) or 'HTTP_X_FORWARDED_FOR' in environ:
        return False
    ip = environ.get('REMOTE_ADDR')
    # Los servidores WSGI siempre ponen REMOTE_ADDR; solo falta en el cliente
    # de pruebas de Flask-SocketIO, que llama dentro del mismo proceso.
    if ip is not None and not es_loopback(ip) and ip not in ips_locales():
        return False
    return mismo_origen(environ) and _host_propio(environ)
