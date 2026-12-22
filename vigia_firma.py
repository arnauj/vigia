"""Firma de las órdenes del profesor al servicio de administrador del alumno.

vigia_agente.py ejecuta como root/SYSTEM lo que le pide el servidor. La red del
aula no es de fiar (un alumno puede ponerse la IP del profesor), así que cada
orden va firmada con Ed25519 y numerada:

  - El servidor guarda su clave privada, la misma para todos los profesores que
    usan ese equipo (rutas_clave()).
  - El alumno guarda la primera clave pública que ve y no acepta otra. Para
    cambiar de servidor se reinstala el cliente, que la olvida.
"""

import json
import os
import sys

try:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
    DISPONIBLE = True
except ImportError:             # sin python3-cryptography no hay administrador
    DISPONIBLE = False


def rutas_clave():
    """Primero la del equipo (la crea el instalador); si no, la del usuario."""
    if sys.platform == 'win32':
        return [os.path.join(os.environ.get('ProgramData', r'C:\ProgramData'), 'vigia', 'servidor.key')]
    propio = os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config')
    return ['/etc/vigia/servidor.key', os.path.join(propio, 'vigia', 'servidor.key')]


def _leer(ruta):
    try:
        with open(ruta, encoding='ascii') as f:
            return bytes.fromhex(f.read().strip())
    except (OSError, ValueError):
        return b''


class Firmante:
    """Lado del servidor. La clave se lee o se crea la primera vez que hace falta."""

    def __init__(self, rutas=None):
        self._rutas = rutas
        self._clave = None

    def _privada(self):
        if self._clave is None:
            rutas = self._rutas or rutas_clave()
            datos = next((d for d in map(_leer, rutas) if len(d) == 32), None)
            if datos is None:
                datos = os.urandom(32)
                os.makedirs(os.path.dirname(rutas[-1]), exist_ok=True)
                with open(os.open(rutas[-1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w',
                          encoding='ascii') as f:
                    f.write(datos.hex())
            self._clave = Ed25519PrivateKey.from_private_bytes(datos)
        return self._clave

    def publica(self):
        """Clave pública en hexadecimal, o '' si aquí no se puede firmar."""
        if not DISPONIBLE:
            return ''
        try:
            return self._privada().public_key().public_bytes_raw().hex()
        except OSError as error:
            print(f'[!] No se pudo guardar la clave del servidor: {error}')
            return ''

    def firmar(self, datos):
        texto = json.dumps(datos)
        return {'m': texto, 'f': self._privada().sign(texto.encode()).hex()}


class Verificador:
    """Lado del alumno: una conexión (nonce) y órdenes en su orden (i)."""

    def __init__(self, archivo):
        self.archivo = archivo
        self.nonce = ''
        self._publica = None

    def aceptar_clave(self, publica):
        """True si es la clave guardada, o la primera que se ve."""
        try:
            nueva = bytes.fromhex(publica)
            clave = Ed25519PublicKey.from_public_bytes(nueva)
        except (ValueError, TypeError, NameError):
            return False
        guardada = _leer(self.archivo)
        if guardada and guardada != nueva:
            return False
        if not guardada:
            if os.path.exists(self.archivo):    # ilegible o a medias: no adivinar
                return False
            os.makedirs(os.path.dirname(self.archivo), exist_ok=True)
            tmp = self.archivo + '.tmp'
            with open(tmp, 'w', encoding='ascii') as f:
                f.write(publica)
            os.replace(tmp, self.archivo)
        self._publica = clave
        return True

    def abrir(self, sobre):
        """La orden, o None si no la ha firmado el servidor para esta conexión."""
        if self._publica is None or not isinstance(sobre, dict):
            return None
        try:
            texto = sobre['m']
            self._publica.verify(bytes.fromhex(sobre['f']), texto.encode())
            datos = json.loads(texto)
        except (InvalidSignature, KeyError, ValueError, TypeError, AttributeError):
            return None
        return datos if datos.get('n') == self.nonce else None
