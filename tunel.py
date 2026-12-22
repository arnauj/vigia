"""Acceso al panel móvil desde fuera de la red del aula (túnel de Cloudflare).

El equipo del profesor casi nunca es alcanzable desde Internet (router, NAT,
cortafuegos del centro). `cloudflared` abre una conexión SALIENTE y Cloudflare
da una dirección https://algo-aleatorio.trycloudflare.com que llega hasta aquí:
sin cuenta, sin abrir puertos y con HTTPS hasta Cloudflare.

  - Solo se abre cuando el profesor lo activa, y se cierra con VIGIA.
  - La dirección cambia cada vez: no hay nada que descubrir ni que mantener.
  - Lo que entra por el túnel llega desde 127.0.0.1. NUNCA debe pasar por
    «local»: ver movil.por_tunel / movil.es_local.

El programa (~40 MB) se descarga la primera vez de las versiones oficiales de
Cloudflare en GitHub, con la versión y el SHA-256 fijados aquí. Para subir de
versión: cambiar VERSION y los tres hashes (sha256sum de cada archivo).
"""

import atexit
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

VERSION = '2026.12.2'
_ARCHIVOS = {
    ('linux', 'amd64'): ('cloudflared-linux-amd64',
                         '758796d8fdea3c095a6899865e50a7a80b99d12d63a6e0e881ac14dcb1da51c2'),
    ('linux', 'arm64'): ('cloudflared-linux-arm64',
                         '4dcab96c353485a9b7f3919c2762f2875560553469460c821a696b6f16e2d947'),
    ('win32', 'amd64'): ('cloudflared-windows-amd64.exe',
                         '6957105acaf646bd45a85f651057bde93738a7124dc41d6324f8abfe530a7264'),
}
_ARQUITECTURAS = {'x86_64': 'amd64', 'amd64': 'amd64', 'aarch64': 'arm64', 'arm64': 'arm64'}
_DESCARGA = 'https://github.com/cloudflare/cloudflared/releases/download'
_WINDOWS = sys.platform == 'win32'
# Nombre propio: en Windows se cierra por nombre sin tocar otro cloudflared.
_EJECUTABLE = 'vigia-tunel.exe' if _WINDOWS else 'vigia-tunel'
_URL = re.compile(r'https://((?!api\.)[a-z0-9-]+\.trycloudflare\.com)\b')
ESPERA_S = 60


class ErrorTunel(Exception):
    """Con un texto que entiende el profesor."""


def _sha256(ruta):
    h = hashlib.sha256()
    with open(ruta, 'rb') as f:
        for bloque in iter(lambda: f.read(1 << 20), b''):
            h.update(bloque)
    return h.hexdigest()


def obtener_programa(carpeta, progreso=lambda porcentaje: None, cancelado=lambda: False):
    """Ruta a cloudflared: el ya descargado, o lo baja y comprueba su hash."""
    clave = ('win32' if _WINDOWS else sys.platform, _ARQUITECTURAS.get(platform.machine().lower()))
    if clave not in _ARCHIVOS:
        raise ErrorTunel('El acceso desde fuera no está disponible para este tipo de equipo.')
    nombre, sha = _ARCHIVOS[clave]
    destino = os.path.join(carpeta, _EJECUTABLE)
    if os.path.isfile(destino) and _sha256(destino) == sha:
        return destino
    os.makedirs(carpeta, exist_ok=True)
    parcial = destino + '.parcial'
    try:
        with urllib.request.urlopen(f'{_DESCARGA}/{VERSION}/{nombre}', timeout=20) as r, open(parcial, 'wb') as f:
            total, hecho = int(r.headers.get('Content-Length') or 0), 0
            for bloque in iter(lambda: r.read(1 << 18), b''):
                if cancelado():
                    raise ErrorTunel('Cancelado')
                f.write(bloque)
                hecho += len(bloque)
                if total:
                    progreso(hecho * 100 // total)
        if _sha256(parcial) != sha:
            raise ErrorTunel('La descarga del programa del túnel no es correcta. Vuelve a intentarlo.')
        os.chmod(parcial, 0o755)
        os.replace(parcial, destino)
    except OSError as error:
        print(f'[!] Túnel: no se pudo descargar cloudflared: {error}')
        raise ErrorTunel('No se pudo descargar el programa del túnel. Comprueba la conexión a Internet.') from error
    finally:
        if os.path.exists(parcial):
            os.remove(parcial)
    return destino


def _morir_con_el_padre():
    """Linux: si el servidor muere de golpe, el túnel no se queda abierto."""
    try:
        import ctypes
        ctypes.CDLL(None).prctl(1, 15)      # PR_SET_PDEATHSIG, SIGTERM
    except (OSError, AttributeError):
        pass


class Tunel:
    """estado: apagado → descargando → conectando → activo, o error."""

    def __init__(self, carpeta, al_cambiar=lambda estado: None):
        self._carpeta = carpeta
        self._al_cambiar = al_cambiar
        self._lock = threading.RLock()
        self._turno = 0
        self._proceso = None
        self._estado = {'estado': 'apagado'}
        self.host = None        # el que aceptan las peticiones; None = cerrado
        atexit.register(self.parar, avisar=False)

    def estado(self):
        return dict(self._estado)

    def _poner(self, turno, estado, **datos):
        with self._lock:
            if turno != self._turno:
                return False
            self._estado = {'estado': estado, **datos}
        self._al_cambiar(self.estado())
        return True

    def iniciar(self, puerto):
        with self._lock:
            if self._estado['estado'] in ('descargando', 'conectando', 'activo'):
                return
            self._turno += 1
            turno = self._turno
            self._estado = {'estado': 'descargando', 'progreso': 0}
        self._al_cambiar(self.estado())
        threading.Thread(target=self._ejecutar, args=(turno, puerto), daemon=True, name='vigia-tunel').start()

    def parar(self, avisar=True):
        with self._lock:
            self._turno += 1
            proceso, self._proceso, self.host = self._proceso, None, None
            self._estado = {'estado': 'apagado'}
        self._terminar(proceso)
        if avisar:
            self._al_cambiar(self.estado())

    @staticmethod
    def _terminar(proceso):
        if proceso is None or proceso.poll() is not None:
            return
        proceso.terminate()
        try:
            proceso.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proceso.kill()

    def _ejecutar(self, turno, puerto):
        proceso = None
        try:
            ultimo = [-10]

            def progreso(p):
                if p - ultimo[0] >= 5:
                    ultimo[0] = p
                    self._poner(turno, 'descargando', progreso=p)
            if _WINDOWS:        # el de un VIGIA que se cerró a la fuerza
                subprocess.run(['taskkill', '/F', '/IM', _EJECUTABLE], capture_output=True,
                               creationflags=subprocess.CREATE_NO_WINDOW, check=False)
            programa = obtener_programa(self._carpeta, progreso, lambda: turno != self._turno)
            if not self._poner(turno, 'conectando'):
                return
            # Configuración propia y vacía: la de ~/.cloudflared, si el equipo
            # ya usa cloudflared para otra cosa, impide los túneles rápidos.
            config = os.path.join(self._carpeta, 'tunel.yml')
            with open(config, 'w', encoding='utf-8') as f:
                f.write('# VIGIA\n')
            opciones = ({'creationflags': subprocess.CREATE_NO_WINDOW} if _WINDOWS
                        else {'preexec_fn': _morir_con_el_padre} if sys.platform == 'linux' else {})
            with self._lock:
                if turno != self._turno:
                    return
                proceso = self._proceso = subprocess.Popen(
                    [programa, 'tunnel', '--config', config, '--no-autoupdate',
                     '--url', f'http://127.0.0.1:{puerto}'],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    text=True, encoding='utf-8', errors='replace', **opciones)
            # Sin conexión, cloudflared reintenta para siempre: poner un límite.
            limite = threading.Timer(ESPERA_S, self._terminar, args=(proceso,))
            limite.daemon = True
            limite.start()
            host, activo, cola = None, False, []
            for linea in proceso.stderr:
                cola = (cola + [linea.strip()])[-8:]
                if not host and (m := _URL.search(linea)):
                    host = m.group(1)
                if host and not activo and 'Registered tunnel connection' in linea:
                    limite.cancel()
                    activo = True
                    # El nombre acaba de crearse: si el móvil lo pide antes de
                    # que esté en el DNS, su operador recuerda el «no existe».
                    time.sleep(4)
                    with self._lock:
                        if turno != self._turno:
                            return
                        self.host = host
                    print(f'[*] Acceso desde fuera del aula abierto: https://{host}')
                    self._poner(turno, 'activo', url=f'https://{host}')
            limite.cancel()
            if turno != self._turno:
                return
            print('[!] Túnel cerrado:', *cola, sep='\n    ')
            raise ErrorTunel('Se ha cortado el acceso desde fuera. Vuelve a activarlo.' if activo else
                             'No se pudo abrir el acceso desde fuera. Puede que la red del centro bloquee el túnel (puerto 7844).')
        except ErrorTunel as error:
            self._fallo(turno, str(error))
        except Exception as error:
            print(f'[!] Túnel: {error!r}')
            self._fallo(turno, 'No se pudo abrir el acceso desde fuera.')
        finally:
            self._terminar(proceso)

    def _fallo(self, turno, texto):
        with self._lock:
            if turno != self._turno:
                return
            self.host = self._proceso = None
        self._poner(turno, 'error', error=texto)
