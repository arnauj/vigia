"""Servicio de administrador del equipo del alumno (root en Linux, SYSTEM en Windows).

client.py corre con la cuenta del alumno, que puede matarlo. Este servicio no:

  - Sostiene el bloqueo: en Linux pide a vigia-input que agarre el teclado y el
    ratón; en Windows abre el velo (vigia_bloqueo_win.py) como SYSTEM en la
    sesión del alumno. Solo lo quita una orden firmada del profesor.
  - Da la consola de administrador al profesor (vigia_terminal.py).
  - Vuelve a abrir client.py si alguien lo cierra.

Se conecta al mismo servidor que client.py y se relaciona con él por
platform_utils.machine_key(). Solo obedece órdenes firmadas (vigia_firma.py).

El bloqueo se queda puesto si se corta la red, y no se guarda en disco: tras
reiniciar, el servidor lo repite en cuanto el alumno vuelve a conectarse. Es la
salida de emergencia si el equipo del profesor deja de funcionar.

Linux:   servicio systemd vigia-agente (instalador .deb).
Windows: tarea programada «VIGIA Agente»: vigia-cliente.exe --agente-instalar.
"""

import os
import subprocess
import sys
import threading
import time

import platform_utils
import vigia_firma
import vigia_terminal

_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, 'frozen', False) else __file__))
# Donde solo escribe el administrador: /etc o Archivos de programa.
PIN = os.path.join(_DIR, 'servidor.pub') if platform_utils.IS_WINDOWS else '/etc/vigia/servidor.pub'
PERIODO = 3
# Reabrir client.py solo si falta en dos revisiones: al iniciar sesión lo abre
# el autoarranque.
_FALTAS = 2


# ── Linux ─────────────────────────────────────────────────────────────────────

class SistemaLinux:
    CLIENTE = '/usr/local/bin/vigia-client'     # solo en la instalación por .deb
    _ENTORNO = ('DISPLAY', 'WAYLAND_DISPLAY', 'XDG_SESSION_TYPE', 'XDG_RUNTIME_DIR', 'XDG_CURRENT_DESKTOP',
                'DBUS_SESSION_BUS_ADDRESS', 'XAUTHORITY', 'LANG', 'HOME', 'USER', 'LOGNAME', 'PATH')

    def __init__(self):
        import vigia_input
        self._input = vigia_input.VigiaInput()
        self._agarrado = False
        self._faltas = {}

    def preparar(self):
        """systemd no da idioma ni HOME a un servicio: la consola los necesita."""
        os.environ.setdefault('HOME', '/root')
        os.environ.setdefault('SHELL', '/bin/bash')
        for archivo in ('/etc/default/locale', '/etc/locale.conf'):
            try:
                with open(archivo, encoding='utf-8') as f:
                    for linea in f:
                        clave, sep, valor = linea.strip().partition('=')
                        if sep and clave.startswith(('LANG', 'LC_')):
                            os.environ.setdefault(clave, valor.strip('"\''))
            except OSError:
                continue

    def usuarios(self):
        """Usuarios con sesión gráfica local abierta; None si no se sabe."""
        def loginctl(*args):
            r = subprocess.run(['loginctl', *args], capture_output=True, text=True, timeout=5, check=False)
            if r.returncode:
                raise OSError(r.stderr)
            return r.stdout
        try:
            nombres = []
            for linea in loginctl('list-sessions', '--no-legend', '--no-pager').splitlines():
                if not linea.split():
                    continue
                props = dict(p.split('=', 1) for p in loginctl(
                    'show-session', linea.split()[0], '-p', 'Name', '-p', 'Type', '-p', 'Remote',
                    '-p', 'State', '-p', 'Class').splitlines() if '=' in p)
                if (props.get('Type') in ('wayland', 'x11') and props.get('Remote') == 'no'
                        and props.get('State') != 'closing' and props.get('Class', 'user').startswith('user')
                        and props.get('Name') not in ('root', *nombres)):
                    nombres.append(props['Name'])
            return nombres
        except (OSError, subprocess.SubprocessError):
            return None

    def bloquear(self, on, usuarios):
        # En la pantalla de inicio de sesión no hay cliente ni tarjeta en el
        # panel con que desbloquear: se suelta, y se agarra al entrar.
        on = on and usuarios != []
        if on or self._agarrado:
            # Repetir la petición también la restablece si vigia-input reinició.
            if self._input.grab(on):
                self._agarrado = on
            elif on:
                print('[!] Bloqueo: el servicio vigia-input no responde')

    def mantener_cliente(self, usuarios):
        import pwd
        if not usuarios or not os.path.exists(self.CLIENTE):
            return
        con_cliente = set()
        for pid in filter(str.isdigit, os.listdir('/proc')):
            try:
                with open(f'/proc/{pid}/cmdline', 'rb') as f:
                    if b'/opt/vigia-client/client.py' in f.read():
                        con_cliente.add(os.stat(f'/proc/{pid}').st_uid)
            except OSError:
                continue
        for nombre in usuarios:
            try:
                usuario = pwd.getpwnam(nombre)
            except KeyError:
                continue
            falta = usuario.pw_uid not in con_cliente
            self._faltas[nombre] = self._faltas.get(nombre, 0) + 1 if falta else 0
            if self._faltas[nombre] > _FALTAS:
                self._faltas[nombre] = 0
                self._abrir_cliente(usuario)

    def _abrir_cliente(self, usuario):
        entorno = self._entorno_grafico(usuario.pw_uid)
        if not entorno:
            return
        print(f'[*] Abriendo el cliente de {usuario.pw_name}')
        subprocess.Popen(
            ['/bin/bash', '-c', 'mkdir -p ~/.cache/vigia; exec "$0" >>~/.cache/vigia/cliente.log 2>&1', self.CLIENTE],
            env=entorno, cwd='/', user=usuario.pw_uid, group=usuario.pw_gid,
            extra_groups=os.getgrouplist(usuario.pw_name, usuario.pw_gid), start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _entorno_grafico(self, uid):
        for pid in filter(str.isdigit, os.listdir('/proc')):
            try:
                if os.stat(f'/proc/{pid}').st_uid != uid:
                    continue
                with open(f'/proc/{pid}/environ', encoding='utf-8', errors='replace') as f:
                    todo = dict(v.split('=', 1) for v in f.read().split('\0') if '=' in v)
            except OSError:
                continue
            if 'DISPLAY' in todo or 'WAYLAND_DISPLAY' in todo:
                return {k: todo[k] for k in self._ENTORNO if k in todo}
        return None

    def apagar(self):
        subprocess.run(['systemctl', 'poweroff', '-i'], check=False)


# ── Windows ───────────────────────────────────────────────────────────────────

class SistemaWindows:
    TAREA = 'VIGIA Agente'
    # Lo que ofrece Ctrl+Alt+Supr y saca al alumno del bloqueo. Esa pantalla es de
    # Windows y ningún programa puede taparla: se dejan sin efecto sus opciones.
    _POLITICAS = (
        ('usuario', r'Software\Microsoft\Windows\CurrentVersion\Policies\System',
         ('DisableTaskMgr', 'DisableLockWorkstation', 'DisableChangePassword')),
        ('usuario', r'Software\Microsoft\Windows\CurrentVersion\Policies\Explorer', ('NoLogoff', 'NoClose')),
        ('equipo', r'SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System', ('HideFastUserSwitching',)),
    )

    def __init__(self):
        import vigia_bloqueo_win
        self._win = vigia_bloqueo_win
        self._velo = None               # (manejador del proceso, sesión)
        self._previas = os.path.join(_DIR, 'politicas.json')
        self._faltas = 0

    def preparar(self):
        self._politicas(False)          # restos de un apagado con el equipo bloqueado

    def usuarios(self):
        sid = self._win.usuario_activo()
        return [sid] if sid else []

    def bloquear(self, on, usuarios):
        on = on and bool(usuarios)
        sesion = self._win.sesion_activa()
        if self._velo and (not on or self._velo[1] != sesion or not self._win.vivo(self._velo[0])):
            self._win.matar(self._velo[0])
            self._velo = None
        if on and self._velo is None:
            self._politicas(True, usuarios[0])
            velo = self._win.lanzar(f'{_yo()} --agente-bloqueo {os.getpid()}', de_usuario=False)
            self._velo = velo and (velo[0], sesion)
            if not velo:
                print('[!] Bloqueo: no se pudo abrir el velo en la sesión del alumno')
        elif not on:
            self._politicas(False)

    def _politicas(self, on, sid=None):
        import json
        import winreg
        if on:
            if os.path.exists(self._previas):
                return
            previas = []
            for ambito, ruta, nombres in self._POLITICAS:
                raiz, base = ((winreg.HKEY_USERS, f'{sid}\\') if ambito == 'usuario'
                              else (winreg.HKEY_LOCAL_MACHINE, ''))
                for nombre in nombres:
                    try:
                        with winreg.OpenKey(raiz, base + ruta) as k:
                            valor = winreg.QueryValueEx(k, nombre)[0]
                    except OSError:
                        valor = None
                    previas.append([ambito, base + ruta, nombre, valor])
            with open(self._previas, 'w', encoding='utf-8') as f:
                json.dump(previas, f)
            valores = [(a, r, n, 1) for a, r, n, _ in previas]
        else:
            try:
                with open(self._previas, encoding='utf-8') as f:
                    valores = json.load(f)
            except FileNotFoundError:
                return
            except ValueError:
                valores = []
        for ambito, ruta, nombre, valor in valores:
            raiz = winreg.HKEY_USERS if ambito == 'usuario' else winreg.HKEY_LOCAL_MACHINE
            try:
                with winreg.CreateKeyEx(raiz, ruta, 0, winreg.KEY_SET_VALUE) as k:
                    if valor is None:
                        winreg.DeleteValue(k, nombre)
                    else:
                        winreg.SetValueEx(k, nombre, 0, winreg.REG_DWORD, valor)
            except OSError as error:
                print(f'[!] Directiva {nombre}: {error}')
        if not on:
            os.remove(self._previas)

    def mantener_cliente(self, usuarios):
        if not usuarios or not getattr(sys, 'frozen', False):
            return
        velo = self._win.pid(self._velo[0]) if self._velo else 0
        pids = self._win.procesos('vigia-cliente.exe', self._win.sesion_activa())
        self._faltas = 0 if [p for p in pids if p != velo] else self._faltas + 1
        if self._faltas > _FALTAS:
            self._faltas = 0
            print('[*] Abriendo el cliente del alumno')
            self._win.lanzar(f'{_yo()} {_servidor()[0]}', de_usuario=True)

    def apagar(self):
        platform_utils.shutdown_system()

    # ── Tarea programada ────────────────────────────────────────────────────
    def instalar(self):
        from xml.sax.saxutils import escape
        ejecutable, _, resto = _yo().partition('" ')
        xml = f'''<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers>
    <BootTrigger><Enabled>true</Enabled></BootTrigger>
    <TimeTrigger><Repetition><Interval>PT1M</Interval></Repetition>
      <StartBoundary>2020-01-01T00:00:00</StartBoundary><Enabled>true</Enabled></TimeTrigger>
  </Triggers>
  <Principals><Principal id="Author"><UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>5</Priority>
  </Settings>
  <Actions Context="Author"><Exec><Command>{escape(ejecutable.strip('"'))}</Command>
    <Arguments>{escape((resto + ' --agente').strip())}</Arguments></Exec></Actions>
</Task>'''
        archivo = os.path.join(_DIR, 'agente.xml')
        with open(archivo, 'w', encoding='utf-16') as f:
            f.write(xml)
        try:
            self._schtasks('/Create', '/TN', self.TAREA, '/XML', archivo, '/F')
            self._schtasks('/Run', '/TN', self.TAREA)
        finally:
            os.remove(archivo)

    def quitar(self):
        for orden in ('/End', '/Delete'):
            self._schtasks(orden, '/TN', self.TAREA, *(['/F'] if orden == '/Delete' else []), exigir=False)
        self._politicas(False)

    @staticmethod
    def _schtasks(*args, exigir=True):
        subprocess.run(['schtasks', *args], check=exigir, creationflags=subprocess.CREATE_NO_WINDOW)


# ── Servicio ──────────────────────────────────────────────────────────────────

def _yo():
    """Línea de órdenes para volver a lanzar el cliente."""
    if getattr(sys, 'frozen', False):
        return f'"{sys.executable}"'
    return f'"{sys.executable}" "{os.path.join(_DIR, "client.py")}"'


def _servidor():
    """(ip, puerto) del instalador. Nunca la configuración del usuario."""
    ruta = platform_utils.get_config_paths()[-1]
    try:
        with open(ruta, encoding='utf-8') as f:
            ip, _, puerto = f.read().strip().partition(':')
    except OSError:
        return '', 5000
    return ip, int(puerto) if puerto.isdigit() else 5000


class Agente:
    def __init__(self, sistema, pin=PIN):
        import socketio
        self.sistema = sistema
        self.bloqueado = False
        self._despertar = threading.Event()
        self._verificador = vigia_firma.Verificador(pin)
        self.sio = socketio.Client(reconnection=False)
        self.consola = vigia_terminal.Consola(self.sio, self._orden)
        self.sio.on('connect', self._conectado)
        self.sio.on('disconnect', lambda *_: self.consola.reiniciar())
        self.sio.on('agente_clave', self._clave)
        self.sio.on('agente_orden', self._recibir)

    def _conectado(self):
        self.consola.reiniciar()
        self._verificador.nonce = os.urandom(16).hex()
        self.sio.emit('register_agente', {'id': platform_utils.machine_key(), 'nonce': self._verificador.nonce})

    def _clave(self, d):
        ok = self._verificador.aceptar_clave(d.get('clave') if isinstance(d, dict) else None)
        if not ok:
            print(f'[!] El servidor no es el de este equipo ({self._verificador.archivo}): no se le obedece')
        self.sio.emit('agente_listo', {'ok': ok})

    def _recibir(self, sobre):
        orden = self._verificador.abrir(sobre)
        if orden is None:
            print('[!] Orden rechazada: no la ha firmado el servidor')
            return
        self.consola.recibir(orden)

    def _orden(self, d):
        if d['op'] == 'bloqueo':
            self.bloqueado = bool(d.get('on'))
            print(f"[*] {'Bloqueado' if self.bloqueado else 'Desbloqueado'} por el profesor")
            self._despertar.set()
        elif d['op'] == 'apagar':
            self.sistema.apagar()

    def mantener(self):
        """Repasa el bloqueo y el cliente del alumno cada PERIODO segundos."""
        while True:
            self._despertar.clear()
            try:
                usuarios = self.sistema.usuarios()
                self.sistema.bloquear(self.bloqueado, usuarios)
                self.sistema.mantener_cliente(usuarios)
            except Exception as error:
                print(f'[!] Agente: {error!r}')
            self._despertar.wait(PERIODO)

    def ejecutar(self):
        self.sistema.preparar()
        threading.Thread(target=self.mantener, daemon=True).start()
        while True:
            ip, puerto = _servidor()
            try:
                self.sio.connect(f'http://{ip}:{puerto}', transports=['websocket'], wait_timeout=10)
                self.sio.wait()
            except Exception as error:
                print(f'[*] Sin conexión con {ip}:{puerto}: {error}')
            time.sleep(5)


def main(args):
    accion = next((a for a in args if a.startswith('--agente')), '--agente')
    if accion == '--agente-bloqueo':
        import vigia_bloqueo_win
        vigia_bloqueo_win.velo(int(args[args.index(accion) + 1]))
        return
    if platform_utils.IS_WINDOWS:
        if sys.stdout is None or accion == '--agente':
            registro = open(os.path.join(_DIR, 'agente.log'), 'w', encoding='utf-8', errors='replace', buffering=1)
            sys.stdout = sys.stderr = registro
        sistema = SistemaWindows()
    else:
        sys.stdout.reconfigure(line_buffering=True)
        sistema = SistemaLinux()
    if accion == '--agente-instalar':
        sistema.instalar()
    elif accion == '--agente-quitar':
        sistema.quitar()
    else:
        Agente(sistema).ejecutar()


if __name__ == '__main__':
    main(sys.argv[1:] or ['--agente'])
