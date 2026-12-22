"""Instala el cliente DE VERDAD y prueba el bloqueo y la consola de administrador.

Solo en máquinas desechables de GitHub Actions (equipo.yml y build.yml):
  Linux:   el .deb de dist/, systemd y un teclado de mentira hecho con uinput.
  Windows: el instalador de dist/installers y la tarea programada como SYSTEM.
"""

import glob
import os
import subprocess
import sys
import tempfile
import threading
import time

os.environ['XDG_CONFIG_HOME'] = tempfile.mkdtemp()

import socketio

import platform_utils
import server

WINDOWS = sys.platform == 'win32'


def orden(*args, **k):
    r = subprocess.run(args, capture_output=True, text=True, errors='replace', timeout=600, **k)
    return r.returncode, (r.stdout + r.stderr).strip()


def hasta(cond, que, t=60):
    fin = time.time() + t
    while True:
        v = cond()
        if v:
            return v
        assert time.time() < fin, que
        time.sleep(.2)


class Aula:
    """Servidor, panel y un alumno sintético en este mismo equipo."""

    def __init__(self):
        threading.Thread(target=lambda: server.socketio.run(server.app, host='0.0.0.0', port=5000,
                         allow_unsafe_werkzeug=True, use_reloader=False), daemon=True).start()
        time.sleep(1.5)
        self.salidas, self.fines, self.resultados = {}, {}, {}
        self.panel = socketio.Client()
        self.panel.on('consola_salida', lambda d: self.salidas.__setitem__(d['t'], self.salidas.get(d['t'], b'') + d['d']))
        self.panel.on('consola_fin', lambda d: self.fines.__setitem__(d['t'], d))
        self.panel.on('command_result', lambda d: self.resultados.__setitem__(d['cmd_id'], d))
        self.panel.connect('http://127.0.0.1:5000', transports=['websocket'])
        self.panel.call('register_teacher')
        self.alumno = socketio.Client()
        self.alumno.connect('http://127.0.0.1:5000', transports=['websocket'])
        self.alumno.call('register', {'name': 'prueba', 'caps': {'id': platform_utils.machine_key(), 'consola': True}})
        self.sid = self.alumno.get_sid()

    def comando(self, cmd, t=60):
        i = str(time.time())
        self.panel.emit('run_command', {'sids': [self.sid], 'command': cmd, 'cmd_id': i, 'como': 'admin'})
        return hasta(lambda: self.resultados.get(i), cmd, t)

    def bloquear(self, on):
        self.panel.emit('lock_student', {'sid': self.sid, 'locked': on})

    def terminal(self, texto, espera):
        r = self.panel.call('consola_abrir', {'sid': self.sid, 'como': 'admin', 'cols': 120, 'filas': 30})
        assert r.get('admin'), r
        t = r['t']
        ver = lambda: self.salidas.get(t, b'').decode('utf-8', 'replace')
        try:
            hasta(ver, 'la terminal no pinta nada', 30)
            time.sleep(2)
            self.panel.call('consola_orden', {'t': t, 'op': 'escribir', 'd': texto + '\r'})
            hasta(lambda: espera in ver(), 'salida', 30)
            self.panel.call('consola_orden', {'t': t, 'op': 'escribir', 'd': 'exit\r'})
            hasta(lambda: t in self.fines, 'cierre', 20)
        except AssertionError:
            print(repr(ver()[-1500:]), self.fines.get(t))
            raise


def linux(aula):
    codigo, texto = orden('sudo', 'env', 'DEBIAN_FRONTEND=noninteractive', 'bash', '-c',
                          'echo "vigia-client vigia-client/server_ip string 127.0.0.1" | debconf-set-selections;'
                          'touch /etc/sudoers.d/vigia-viejo;'
                          f'apt-get install -y --no-install-recommends {os.path.abspath(glob.glob("dist/vigia-client_*.deb")[0])}')
    print(texto[-1800:])
    assert codigo == 0
    # El runner no tiene escritorio, y sin sesión gráfica no se bloquea: simularla.
    with open('/tmp/loginctl', 'w') as f:
        f.write('#!/bin/sh\n[ "$1" = list-sessions ] && echo "7 1001 runner seat0" && exit\n'
                'printf "Name=runner\\nType=wayland\\nRemote=no\\nState=active\\nClass=user\\n"\n')
    orden('sudo', 'bash', '-c', 'echo 127.0.0.1 > /etc/vigia/client.conf;'
          'install -D -m 755 /tmp/loginctl /opt/falso/loginctl; mkdir -p /etc/systemd/system/vigia-agente.service.d;'
          'printf "[Service]\\nEnvironment=PATH=/opt/falso:/usr/sbin:/usr/bin:/sbin:/bin\\n"'
          ' > /etc/systemd/system/vigia-agente.service.d/p.conf; systemctl daemon-reload; systemctl restart vigia-agente')
    hasta(lambda: any(d['listo'] for d in server._agentes.values()), 'el agente no conecta')
    assert not os.path.exists('/etc/sudoers.d/vigia-viejo')
    assert aula.comando('id -u; cat /etc/shadow | wc -l')['stdout'].startswith('0\n')
    aula.terminal('whoami; tty; echo $((40+2))-listo', '42-listo')
    print('PASS: consola de root')

    # Teclado de mentira hecho con uinput; el guion lo lee como lo haría el escritorio.
    guion = os.path.join(tempfile.mkdtemp(), 't.py')
    with open(guion, 'w') as f:
        f.write(GUION)
    p = subprocess.Popen(['sudo', '/usr/bin/python3', '-u', guion], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def leer(esperado):
        linea = p.stdout.readline().strip()
        print('  ', linea)
        assert linea == esperado, f'{linea!r} en vez de {esperado!r}'
    leer('antes True')
    aula.bloquear(True)
    time.sleep(2)
    p.stdin.write('\n'); p.stdin.flush()
    leer('bloqueado False')
    leer('enchufado después False')
    leer('otro programa pide soltar False False')
    leer('reinicio de vigia-input False False')
    aula.alumno.disconnect()                    # matar el cliente
    time.sleep(1)
    p.stdin.write('\n'); p.stdin.flush()
    leer('sin cliente False False')
    aula.alumno.connect('http://127.0.0.1:5000', transports=['websocket'])
    aula.alumno.call('register', {'name': 'prueba', 'caps': {'id': platform_utils.machine_key(), 'consola': True}})
    aula.sid = aula.alumno.get_sid()
    assert server.students[aula.sid]['locked']
    aula.bloquear(False)
    time.sleep(2)
    p.stdin.write('\n'); p.stdin.flush()
    leer('desbloqueado True True')
    print('PASS: bloqueo real del teclado')
    # Con un programa gráfico abierto, el agente abre el cliente de ese usuario.
    escritorio = subprocess.Popen(['sleep', '300'], env={**os.environ, 'DISPLAY': ':77'})
    quien = hasta(lambda: orden('ps', '-o', 'user=', '-p', ','.join(
        orden('pgrep', '-f', '/opt/vigia-client/client.py')[1].split()) or '1')[1].replace('root', '').strip(),
        'el agente no reabre el cliente', 40)
    assert set(quien.split()) == {orden('whoami')[1]}, quien
    escritorio.kill()
    print('PASS: reabre el cliente')
    # Actualizar el cliente desde su propia consola no se corta a la mitad.
    r = aula.comando(f'apt-get install -y --reinstall --no-install-recommends {os.path.abspath(glob.glob("dist/vigia-client_*.deb")[0])}', 200)
    print(r['stdout'][-300:])
    assert r['returncode'] == 0 and 'installed successfully' in r['stdout']
    print('PASS: actualizar desde la consola')


GUION = r'''
import select, socket, subprocess, time
from evdev import UInput, InputDevice, ecodes as e
def teclado(nombre):
    u = UInput({e.EV_KEY: [e.KEY_A, e.KEY_ENTER]}, name=nombre); time.sleep(1)
    return u, InputDevice(u.device.path)
def llega(par):
    u, d = par
    while select.select([d], [], [], 0)[0]: list(d.read())
    u.write(e.EV_KEY, e.KEY_A, 1); u.syn(); u.write(e.EV_KEY, e.KEY_A, 0); u.syn()
    return bool(select.select([d], [], [], .5)[0])
a = teclado("fisico")
print('antes', llega(a)); input()
print('bloqueado', llega(a))
b = teclado("enchufado despues")
print('enchufado después', llega(b))
s = socket.socket(socket.AF_UNIX); s.connect("/run/vigia-input.sock")
s.sendall(b'{"t":"grab","on":true}\n{"t":"grab","on":false}\n'); s.close(); time.sleep(1)
print('otro programa pide soltar', llega(a), llega(b))
subprocess.run(["systemctl", "restart", "vigia-input"]); time.sleep(7)
print('reinicio de vigia-input', llega(a), llega(b)); input()
print('sin cliente', llega(a), llega(b)); input()
print('desbloqueado', llega(a), llega(b))
'''


def windows(aula):
    import winreg
    inst = glob.glob('dist/installers/vigia-client-setup.exe')[0]
    subprocess.run([inst, '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SERVERIP=127.0.0.1'], check=True, timeout=180)
    app = os.path.join(os.environ['ProgramFiles'], 'VIGIA Client')
    registro = os.path.join(app, 'agente.log')
    try:
        hasta(lambda: any(d['listo'] for d in server._agentes.values()), 'el agente no conecta')
        r = aula.comando('whoami')
        assert 'system' in r['stdout'].lower(), r
        r = aula.comando(r'cd C:\Windows && dir /b nada-de-nada')
        assert r['returncode'] != 0 and r['cwd'].lower() == r'c:\windows', r
        aula.terminal('whoami; echo "$(40+2)-listo"', '42-listo')
        print('PASS: consola de SYSTEM')

        import vigia_bloqueo_win as vb
        print('sesión activa:', vb.sesion_activa())
        clientes = lambda: orden('tasklist', '/FI', 'IMAGENAME eq vigia-cliente.exe', '/V', '/FO', 'CSV')[1]
        directiva = r'Software\Microsoft\Windows\CurrentVersion\Policies\System'

        def valor():
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, directiva) as k:
                    return winreg.QueryValueEx(k, 'DisableTaskMgr')[0]
            except OSError:
                return None
        aula.bloquear(True)
        velo = lambda: [l for l in orden('powershell', '-NoProfile', '-Command',
                        "Get-CimInstance Win32_Process -Filter \"name='vigia-cliente.exe'\" | % { "
                        "$o=(Invoke-CimMethod $_ GetOwner).User; \"$($_.ProcessId)|$($_.SessionId)|$o|$($_.CommandLine)\" }")[1].splitlines()
                        if '--agente-bloqueo' in l]
        abierto = hasta(velo, 'no se abrió el velo', 40)
        print('velo:', abierto)
        hasta(lambda: any(f'"{abierto[0].split("|")[0]}"' in l and 'SYSTEM' in l for l in clientes().splitlines()),
              'el velo no es de SYSTEM', 15)
        filtro = vb.Filtro()
        assert filtro.activo, 'Windows no acepta los ganchos de teclado y ratón'
        filtro.quitar()
        hasta(lambda: valor() == 1, 'administrador de tareas activo', 10)
        time.sleep(3)
        try:
            from PIL import ImageGrab
            os.makedirs('capturas', exist_ok=True)
            img = ImageGrab.grab(all_screens=True)
            img.save('capturas/bloqueo-windows.png')
            print('color de fondo:', img.getpixel((5, 5)))
        except OSError as error:
            print('sin captura:', error)
        # Si alguien lo mata, vuelve.
        orden('taskkill', '/F', '/PID', abierto[0].split('|')[0])
        nuevo = hasta(lambda: [v for v in velo() if v.split('|')[0] != abierto[0].split('|')[0]], 'no vuelve', 40)
        print('repuesto:', nuevo)
        aula.bloquear(False)
        hasta(lambda: not velo(), 'el velo no se quita', 20)
        hasta(lambda: valor() is None, 'directiva sin restaurar', 10)
        print('PASS: bloqueo como SYSTEM')
    finally:
        print(open(registro, encoding='utf-8', errors='replace').read()[-3000:] if os.path.exists(registro) else 'sin agente.log')
        print(clientes() if 'clientes' in locals() else '')
    codigo, _ = orden(glob.glob(os.path.join(app, 'unins*.exe'))[0], '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART')
    time.sleep(3)
    assert orden('schtasks', '/Query', '/TN', 'VIGIA Agente')[0] != 0, 'la tarea sigue tras desinstalar'
    print('PASS: desinstalación')


if __name__ == '__main__':
    assert os.environ.get('GITHUB_ACTIONS') == 'true', 'Solo en un runner desechable: instala servicios'
    (windows if WINDOWS else linux)(Aula())
    sys.stdout.flush()
    os._exit(0)
