"""Consola remota del alumno: terminales de verdad y comandos sueltos.

La usan client.py (con los permisos del alumno) y vigia_agente.py (root/SYSTEM).
Terminal abre una PTY en Linux y una ConPTY en Windows, así que funciona todo lo
interactivo: vim, top, contraseñas de sudo, Ctrl+C, colores…

Órdenes (dict con 'op'): abrir/escribir/tam/cerrar {t,…}, ejecutar {cmd_id, cmd},
parar {cmd_id}. Llegan numeradas ('i') porque python-socketio atiende cada evento
en un hilo: sin eso se desordenarían las teclas.
"""

import os
import queue
import signal
import subprocess
import threading
import time

import platform_utils

# Límite de lo que se manda de un comando suelto (se conserva el final).
MAX_SALIDA = 60000


class _Pty:
    """Shell en una pseudoterminal de Linux."""

    def __init__(self, cols, filas, env):
        import pty
        maestro, esclavo = pty.openpty()
        self._fd = maestro
        self.redimensionar(cols, filas)
        shell = env.get('SHELL') or '/bin/bash'
        if not os.access(shell, os.X_OK):
            shell = '/bin/sh'

        def _controlar():
            import fcntl
            import termios
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)
        try:
            self._p = subprocess.Popen([shell, '-l'], stdin=esclavo, stdout=esclavo, stderr=esclavo,
                                       start_new_session=True, preexec_fn=_controlar,
                                       cwd=os.path.expanduser('~'), env=env)
        except Exception:
            os.close(maestro)
            raise
        finally:
            os.close(esclavo)

    def leer(self):
        try:
            return os.read(self._fd, 32768)
        except OSError:         # EIO: se cerró el último proceso de la terminal
            return b''

    def escribir(self, datos):
        while datos:
            datos = datos[os.write(self._fd, datos):]

    def redimensionar(self, cols, filas):
        import fcntl
        import struct
        import termios
        fcntl.ioctl(self._fd, termios.TIOCSWINSZ, struct.pack('HHHH', filas, cols, 0, 0))

    def terminar(self):
        """Como cerrar la ventana de un terminal: SIGHUP y, si no basta, fin."""
        for senal in (signal.SIGHUP, signal.SIGKILL):
            try:
                os.killpg(self._p.pid, senal)
                self._p.wait(1)
                return
            except subprocess.TimeoutExpired:
                continue
            except OSError:
                return

    def esperar(self):
        """Código de salida; libera la terminal. Solo desde el hilo lector."""
        try:
            codigo = self._p.wait(2)
        except subprocess.TimeoutExpired:
            self.terminar()
            codigo = self._p.poll()
        os.close(self._fd)
        return codigo


class _ConPty:
    """PowerShell en una pseudoconsola de Windows (10 1809 o posterior)."""

    def __init__(self, cols, filas, env):
        import ctypes as c
        from ctypes import wintypes as w
        self._c = c
        k = self._k = c.WinDLL('kernel32', use_last_error=True)

        class COORD(c.Structure):
            _fields_ = [('X', c.c_short), ('Y', c.c_short)]
        self._COORD = COORD

        class STARTUPINFO(c.Structure):
            _fields_ = [('cb', w.DWORD), ('lpReserved', w.LPWSTR), ('lpDesktop', w.LPWSTR),
                        ('lpTitle', w.LPWSTR), ('dwX', w.DWORD), ('dwY', w.DWORD),
                        ('dwXSize', w.DWORD), ('dwYSize', w.DWORD), ('dwXCountChars', w.DWORD),
                        ('dwYCountChars', w.DWORD), ('dwFillAttribute', w.DWORD), ('dwFlags', w.DWORD),
                        ('wShowWindow', w.WORD), ('cbReserved2', w.WORD), ('lpReserved2', c.c_void_p),
                        ('hStdInput', w.HANDLE), ('hStdOutput', w.HANDLE), ('hStdError', w.HANDLE),
                        ('lpAttributeList', c.c_void_p)]

        class PROCESS_INFORMATION(c.Structure):
            _fields_ = [('hProcess', w.HANDLE), ('hThread', w.HANDLE), ('pid', w.DWORD), ('tid', w.DWORD)]
        k.CreatePseudoConsole.argtypes = [COORD, w.HANDLE, w.HANDLE, w.DWORD, c.POINTER(c.c_void_p)]
        k.CreatePseudoConsole.restype = c.c_long
        k.ResizePseudoConsole.argtypes = [c.c_void_p, COORD]
        k.ClosePseudoConsole.argtypes = [c.c_void_p]
        k.ClosePseudoConsole.restype = None
        k.CreatePipe.argtypes = [c.POINTER(w.HANDLE), c.POINTER(w.HANDLE), c.c_void_p, w.DWORD]
        k.InitializeProcThreadAttributeList.argtypes = [c.c_void_p, w.DWORD, w.DWORD, c.POINTER(c.c_size_t)]
        k.UpdateProcThreadAttribute.argtypes = [c.c_void_p, w.DWORD, c.c_size_t, c.c_void_p, c.c_size_t,
                                                c.c_void_p, c.c_void_p]
        k.CreateProcessW.argtypes = [w.LPCWSTR, w.LPWSTR, c.c_void_p, c.c_void_p, w.BOOL, w.DWORD, c.c_void_p,
                                     w.LPCWSTR, c.c_void_p, c.c_void_p]
        k.ReadFile.argtypes = k.WriteFile.argtypes = [w.HANDLE, c.c_void_p, w.DWORD, c.POINTER(w.DWORD), c.c_void_p]
        k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
        k.GetExitCodeProcess.argtypes = [w.HANDLE, c.POINTER(w.DWORD)]
        k.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
        k.CloseHandle.argtypes = [w.HANDLE]

        ent_l, self._entrada, self._salida, sal_e = (w.HANDLE() for _ in range(4))
        self._hpc = c.c_void_p()
        if not (k.CreatePipe(c.byref(ent_l), c.byref(self._entrada), None, 0)
                and k.CreatePipe(c.byref(self._salida), c.byref(sal_e), None, 0)):
            raise c.WinError(c.get_last_error())
        hr = k.CreatePseudoConsole(COORD(cols, filas), ent_l, sal_e, 0, c.byref(self._hpc))
        k.CloseHandle(ent_l)
        k.CloseHandle(sal_e)
        if hr:
            raise OSError(f'CreatePseudoConsole: {hr & 0xffffffff:#x}')
        tam = c.c_size_t()
        k.InitializeProcThreadAttributeList(None, 1, 0, c.byref(tam))
        lista = c.create_string_buffer(tam.value)
        si = STARTUPINFO()
        si.cb = c.sizeof(si)
        # Sin esto el hijo hereda la salida del proceso padre y no la consola.
        si.dwFlags = 0x100                                  # STARTF_USESTDHANDLES
        si.lpAttributeList = c.cast(lista, c.c_void_p)
        pi = PROCESS_INFORMATION()
        bloque = c.create_unicode_buffer(''.join(f'{a}={b}\0' for a, b in sorted(env.items())) + '\0')
        orden = c.create_unicode_buffer('powershell.exe -NoLogo -ExecutionPolicy Bypass')
        if not (k.InitializeProcThreadAttributeList(lista, 1, 0, c.byref(tam))
                and k.UpdateProcThreadAttribute(lista, 0, 0x20016, self._hpc, c.sizeof(c.c_void_p), None, None)
                # EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT
                and k.CreateProcessW(None, orden, None, None, False, 0x80400, bloque,
                                     os.path.expanduser('~'), c.byref(si), c.byref(pi))):
            error = c.WinError(c.get_last_error())
            k.ClosePseudoConsole(self._hpc)
            raise error
        k.CloseHandle(pi.hThread)
        self._proceso = pi.hProcess
        self._cierre = threading.Lock()
        # La tubería de salida no se cierra al acabar el proceso, sino la consola.
        threading.Thread(target=self._vigilar, daemon=True).start()

    def _vigilar(self):
        self._k.WaitForSingleObject(self._proceso, 0xFFFFFFFF)
        with self._cierre:
            hpc, self._hpc = self._hpc, None
        self._k.ClosePseudoConsole(hpc)

    def leer(self):
        buf, n = self._c.create_string_buffer(32768), self._c.c_ulong()
        ok = self._k.ReadFile(self._salida, buf, len(buf), self._c.byref(n), None)
        return buf.raw[:n.value] if ok else b''

    def escribir(self, datos):
        n = self._c.c_ulong()
        self._k.WriteFile(self._entrada, datos, len(datos), self._c.byref(n), None)

    def redimensionar(self, cols, filas):
        with self._cierre:
            if self._hpc:
                self._k.ResizePseudoConsole(self._hpc, self._COORD(cols, filas))

    def terminar(self):
        self._k.TerminateProcess(self._proceso, 1)

    def esperar(self):
        codigo = self._c.c_ulong()
        self._k.WaitForSingleObject(self._proceso, 2000)
        self._k.GetExitCodeProcess(self._proceso, self._c.byref(codigo))
        for h in (self._entrada, self._salida, self._proceso):
            self._k.CloseHandle(h)
        return codigo.value


def _medida(valor, minimo, maximo, defecto):
    return max(minimo, min(maximo, valor)) if isinstance(valor, int) else defecto


class Consola:
    """Atiende las órdenes de consola que llegan por un cliente Socket.IO."""

    def __init__(self, sio, extra=None):
        self._sio = sio
        self._extra = extra             # órdenes propias de vigia_agente.py
        self._terminales = {}           # t → (terminal, cola de entrada)
        self._ordenes = {}              # cmd_id → proceso (None: aún arrancando)
        self._cwd = os.path.expanduser('~')
        self._lock = threading.Lock()
        self._cola = queue.Queue()
        self._pendientes, self._siguiente = {}, 1
        threading.Thread(target=self._bucle, daemon=True, name='vigia-consola').start()

    def reiniciar(self):
        """Conexión nueva: nadie mira ya las terminales y se numera desde 1.
        Los comandos sueltos en marcha siguen (un «apt upgrade» no se corta)."""
        with self._lock:
            self._pendientes, self._siguiente = {}, 1
            abiertas = [par[0] for par in self._terminales.values()]
        for terminal in abiertas:
            threading.Thread(target=terminal.terminar, daemon=True).start()

    def recibir(self, d):
        with self._lock:
            i = d.get('i')
            if not isinstance(i, int) or i < self._siguiente or len(self._pendientes) > 5000:
                return
            self._pendientes[i] = d
            while self._siguiente in self._pendientes:
                self._cola.put(self._pendientes.pop(self._siguiente))
                self._siguiente += 1

    def _bucle(self):
        while True:
            d = self._cola.get()
            try:
                self._hacer(d)
            except Exception as error:
                print(f"  [!] Consola ({d.get('op')}): {error!r}")

    def _hacer(self, d):
        op, t = d.get('op'), d.get('t')
        if op == 'abrir':
            self._abrir(t, _medida(d.get('cols'), 20, 500, 80), _medida(d.get('filas'), 5, 200, 24))
        elif op == 'ejecutar':
            threading.Thread(target=self.ejecutar, args=(d['cmd'], d['cmd_id']), daemon=True).start()
        elif op == 'parar':
            self.parar(d.get('cmd_id'))
        elif op in ('escribir', 'tam', 'cerrar'):
            par = self._terminales.get(t)
            if par is None:
                return
            if op == 'escribir':
                par[1].put(d['d'].encode('utf-8', 'surrogatepass' if os.name == 'nt' else 'replace'))
            elif op == 'tam':
                par[0].redimensionar(_medida(d.get('cols'), 20, 500, 80), _medida(d.get('filas'), 5, 200, 24))
            else:
                threading.Thread(target=par[0].terminar, daemon=True).start()
        elif self._extra:
            self._extra(d)

    # ── Terminal interactiva ────────────────────────────────────────────────
    def _abrir(self, t, cols, filas):
        env = dict(os.environ, TERM='xterm-256color', COLORTERM='truecolor')
        env.pop('VIRTUAL_ENV', None)
        try:
            terminal = (_ConPty if platform_utils.IS_WINDOWS else _Pty)(cols, filas, env)
        except Exception as error:
            print(f'  [!] No se pudo abrir la consola: {error!r}')
            self._emitir('consola_fin', {'t': t, 'error': str(error)})
            return
        entrada = queue.Queue()
        self._terminales[t] = (terminal, entrada)
        threading.Thread(target=self._teclear, args=(terminal, entrada), daemon=True).start()
        threading.Thread(target=self._leer, args=(t, terminal, entrada), daemon=True).start()

    @staticmethod
    def _teclear(terminal, entrada):
        # En su propio hilo: un programa que no lee su entrada la llena y bloquea.
        while (datos := entrada.get()) is not None:
            try:
                terminal.escribir(datos)
            except OSError:
                return

    def _leer(self, t, terminal, entrada):
        while datos := terminal.leer():
            try:
                # Con acuse: mantiene el orden y frena a un «yes» sin saturar la red.
                self._sio.call('consola_salida', {'t': t, 'd': datos}, timeout=15)
            except Exception:
                terminal.terminar()
                break
            time.sleep(0.008)
        codigo = terminal.esperar()
        entrada.put(None)
        self._terminales.pop(t, None)
        self._emitir('consola_fin', {'t': t, 'codigo': codigo})

    def _emitir(self, evento, datos):
        try:
            self._sio.emit(evento, datos)
        except Exception as error:
            print(f'  [!] Consola: no se pudo enviar {evento}: {error}')

    # ── Comandos sueltos (uno o muchos equipos a la vez) ────────────────────
    def ejecutar(self, cmd, cmd_id):
        self._ordenes[cmd_id] = None

        def arrancado(proceso):
            if self._ordenes.get(cmd_id) == 'parar':
                platform_utils.kill_tree(proceso)
            self._ordenes[cmd_id] = proceso
        out, err, codigo, self._cwd = platform_utils.run_shell(
            cmd, self._cwd, timeout=None, on_start=arrancado,
            on_output=lambda o, e: self._emitir('command_partial', {
                'cmd_id': cmd_id, 'stdout': o[-MAX_SALIDA:], 'stderr': e[-MAX_SALIDA:]}))
        self._ordenes.pop(cmd_id, None)
        self._emitir('command_output', {
            'cmd_id': cmd_id, 'command': cmd, 'stdout': out[-MAX_SALIDA:], 'stderr': err[-MAX_SALIDA:],
            'returncode': codigo, 'cwd': self._cwd})

    def parar(self, cmd_id):
        if cmd_id in self._ordenes:
            proceso, self._ordenes[cmd_id] = self._ordenes[cmd_id], 'parar'
            if proceso not in (None, 'parar'):
                platform_utils.kill_tree(proceso)
