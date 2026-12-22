"""Bloqueo de pantalla en Windows.

  - Filtro: descarta el teclado y el ratón FÍSICOS con ganchos de bajo nivel
    (Alt+Tab, la tecla Windows, Alt+F4, Ctrl+Esc…). Lo que inyecta el control
    remoto del profesor sí pasa: Windows lo marca como «injected».
  - velo(): la pantalla de bloqueo. vigia_agente.py la abre como SYSTEM, así que
    el alumno no puede cerrarla ni con el administrador de tareas.
  - lanzar() y compañía: procesos en la sesión del alumno desde el servicio.

Ctrl+Alt+Supr no se puede interceptar: el servicio deja sin efecto sus opciones
(SistemaWindows._POLITICAS). Se importa también en Linux: nada de WinDLL arriba.
"""

import ctypes as c
import sys
import threading
from ctypes import wintypes as w

INYECTADO_TECLA, INYECTADO_RATON = 0x10, 0x01


def _dll(nombre):
    return c.WinDLL(nombre, use_last_error=True)


class Filtro:
    """Mientras está activo, el teclado y el ratón físicos no hacen nada."""
    REINSTALAR_MS = 4000

    def __init__(self):
        self._hilo_id = 0
        self.activo = False
        self._listo = threading.Event()
        threading.Thread(target=self._bombear, daemon=True, name='vigia-filtro').start()
        self._listo.wait(3)

    def _bombear(self):
        u, k = _dll('user32'), _dll('kernel32')
        PROC = c.WINFUNCTYPE(c.c_ssize_t, c.c_int, c.c_size_t, c.c_void_p)
        u.SetWindowsHookExW.argtypes = [c.c_int, PROC, w.HINSTANCE, w.DWORD]
        u.SetWindowsHookExW.restype = c.c_void_p
        u.UnhookWindowsHookEx.argtypes = [c.c_void_p]
        u.CallNextHookEx.argtypes = [c.c_void_p, c.c_int, c.c_size_t, c.c_void_p]
        u.CallNextHookEx.restype = c.c_ssize_t
        k.GetModuleHandleW.argtypes = [w.LPCWSTR]
        k.GetModuleHandleW.restype = w.HINSTANCE

        # «flags»: KBDLLHOOKSTRUCT {vk, scan, flags} y MSLLHOOKSTRUCT {x, y, data, flags}
        def filtro(posicion, inyectado):
            def gancho(codigo, wp, lp):
                if codigo == 0 and not c.cast(lp, c.POINTER(w.DWORD))[posicion] & inyectado:
                    return 1
                return u.CallNextHookEx(None, codigo, wp, lp)
            return PROC(gancho)
        ganchos = ((13, filtro(2, INYECTADO_TECLA)), (14, filtro(3, INYECTADO_RATON)))
        modulo = k.GetModuleHandleW(None)

        def poner():
            return [u.SetWindowsHookExW(tipo, fn, modulo, 0) for tipo, fn in ganchos]
        puestos = poner()
        self.activo = all(puestos)
        self._hilo_id = k.GetCurrentThreadId()
        # Windows retira sin avisar un gancho que tardó en responder: se renuevan.
        u.SetTimer(None, 0, self.REINSTALAR_MS, None)
        self._listo.set()
        msg = w.MSG()
        while u.GetMessageW(c.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x113:            # WM_TIMER
                viejos, puestos = puestos, poner()
                for h in viejos:
                    u.UnhookWindowsHookEx(h)
        for h in puestos:
            u.UnhookWindowsHookEx(h)
        self.activo = False

    def quitar(self):
        _dll('user32').PostThreadMessageW(self._hilo_id, 0x12, 0, 0)     # WM_QUIT


def escritorio():
    """(x, y, ancho, alto) de todos los monitores juntos."""
    m = _dll('user32').GetSystemMetrics
    return m(76), m(77), m(78), m(79)


def velo(pid_agente):
    """Pantalla de bloqueo. Se cierra sola si el servicio muere: al volver,
    recibe otra vez el estado del servidor y la abre de nuevo."""
    import tkinter as tk
    import platform_utils
    platform_utils.set_dpi_aware()
    k = _dll('kernel32')
    k.OpenProcess.restype = w.HANDLE
    k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    agente = k.OpenProcess(0x100000, False, pid_agente)     # SYNCHRONIZE
    filtro = Filtro()
    raiz = tk.Tk()
    raiz.overrideredirect(True)
    raiz.configure(bg='#0d0e10', cursor='none')
    raiz.protocol('WM_DELETE_WINDOW', lambda: None)
    centro = tk.Frame(raiz, bg='#1a1d21', highlightthickness=1, highlightbackground='#2a2e35', padx=56, pady=44)
    tk.Label(centro, text='Pantalla bloqueada', bg='#1a1d21', fg='#eceef1',
             font=('Segoe UI', 26, 'bold')).pack()
    tk.Label(centro, text='El profesor ha bloqueado este equipo.\nEspera a que lo desbloquee.', bg='#1a1d21',
             fg='#9ba3ae', font=('Segoe UI', 13), justify='center').pack(pady=(10, 0))

    def mantener():
        if agente and k.WaitForSingleObject(agente, 0) == 0:
            raiz.destroy()
            return
        x, y, ancho, alto = escritorio()
        raiz.geometry(f'{ancho}x{alto}{x:+d}{y:+d}')
        # El monitor principal empieza en (0, 0): ahí va el aviso.
        centro.place(x=-x + raiz.winfo_screenwidth() // 2, y=-y + raiz.winfo_screenheight() // 2, anchor='center')
        raiz.attributes('-topmost', True)
        raiz.lift()
        raiz.focus_force()
        raiz.after(250, mantener)
    mantener()
    raiz.mainloop()
    filtro.quitar()
    sys.exit(0)


# ── Procesos en la sesión del alumno (desde SYSTEM) ───────────────────────────

class _STARTUPINFO(c.Structure):
    _fields_ = [('cb', w.DWORD), ('lpReserved', w.LPWSTR), ('lpDesktop', w.LPWSTR), ('lpTitle', w.LPWSTR),
                ('dw', w.DWORD * 8), ('wShowWindow', w.WORD), ('cbReserved2', w.WORD),
                ('lpReserved2', c.c_void_p), ('std', w.HANDLE * 3)]


class _PROCESS_INFORMATION(c.Structure):
    _fields_ = [('hProcess', w.HANDLE), ('hThread', w.HANDLE), ('pid', w.DWORD), ('tid', w.DWORD)]


class _WTS_PROCESS(c.Structure):
    _fields_ = [('sesion', w.DWORD), ('pid', w.DWORD), ('nombre', w.LPWSTR), ('sid', c.c_void_p)]


def sesion_activa():
    s = _dll('kernel32').WTSGetActiveConsoleSessionId() & 0xFFFFFFFF
    return None if s == 0xFFFFFFFF else s


def _testigo_usuario():
    """Testigo del usuario que tiene la sesión activa, o None."""
    wts = _dll('wtsapi32')
    wts.WTSQueryUserToken.argtypes = [w.DWORD, c.POINTER(w.HANDLE)]
    testigo, sesion = w.HANDLE(), sesion_activa()
    if sesion is None or not wts.WTSQueryUserToken(sesion, c.byref(testigo)):
        return None
    return testigo


def usuario_activo():
    """SID (texto) de quien tiene la sesión activa, o None."""
    testigo = _testigo_usuario()
    if testigo is None:
        return None
    a, k = _dll('advapi32'), _dll('kernel32')
    a.GetTokenInformation.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.POINTER(w.DWORD)]
    a.ConvertSidToStringSidW.argtypes = [c.c_void_p, c.POINTER(c.c_void_p)]
    k.LocalFree.argtypes = k.CloseHandle.argtypes = [c.c_void_p]
    buf, n, texto = c.create_string_buffer(256), w.DWORD(), c.c_void_p()
    try:
        if not a.GetTokenInformation(testigo, 1, buf, len(buf), c.byref(n)):     # TokenUser
            return None
        if not a.ConvertSidToStringSidW(c.cast(buf, c.POINTER(c.c_void_p))[0], c.byref(texto)):
            return None
        sid = c.wstring_at(texto.value)
        k.LocalFree(texto)
        return sid
    finally:
        k.CloseHandle(testigo)


def lanzar(orden, de_usuario):
    """Abre un proceso en el escritorio activo, como el alumno o como SYSTEM.
    Devuelve (manejador, pid) o None."""
    a, k, env_dll = _dll('advapi32'), _dll('kernel32'), _dll('userenv')
    k.CloseHandle.argtypes = [w.HANDLE]
    a.DuplicateTokenEx.argtypes = [w.HANDLE, w.DWORD, c.c_void_p, c.c_int, c.c_int, c.POINTER(w.HANDLE)]
    a.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, c.POINTER(w.HANDLE)]
    a.SetTokenInformation.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
    a.CreateProcessAsUserW.argtypes = [w.HANDLE, w.LPCWSTR, w.LPWSTR, c.c_void_p, c.c_void_p, w.BOOL, w.DWORD,
                                       c.c_void_p, w.LPCWSTR, c.c_void_p, c.c_void_p]
    env_dll.CreateEnvironmentBlock.argtypes = [c.POINTER(c.c_void_p), w.HANDLE, w.BOOL]
    env_dll.DestroyEnvironmentBlock.argtypes = [c.c_void_p]
    k.GetCurrentProcess.restype = w.HANDLE
    sesion = sesion_activa()
    if sesion is None:
        return None
    if de_usuario:
        testigo = _testigo_usuario()
        if testigo is None:
            return None
    else:
        propio, testigo = w.HANDLE(), w.HANDLE()
        if not a.OpenProcessToken(k.GetCurrentProcess(), 0xF01FF, c.byref(propio)):
            return None
        a.DuplicateTokenEx(propio, 0x2000000, None, 2, 1, c.byref(testigo))
        k.CloseHandle(propio)
        if not a.SetTokenInformation(testigo, 12, c.byref(w.DWORD(sesion)), 4):  # TokenSessionId
            print(f'[!] SetTokenInformation: {c.get_last_error()}')
            k.CloseHandle(testigo)
            return None
    entorno = c.c_void_p()
    env_dll.CreateEnvironmentBlock(c.byref(entorno), testigo, False)
    si, pi = _STARTUPINFO(), _PROCESS_INFORMATION()
    si.cb, si.lpDesktop = c.sizeof(si), 'winsta0\\default'
    ok = a.CreateProcessAsUserW(testigo, None, c.create_unicode_buffer(orden), None, None, False,
                                0x8000400, entorno, None, c.byref(si), c.byref(pi))
    if not ok:
        print(f'[!] CreateProcessAsUser: {c.get_last_error()}')
    env_dll.DestroyEnvironmentBlock(entorno)
    k.CloseHandle(testigo)
    if not ok:
        return None
    k.CloseHandle(pi.hThread)
    return pi.hProcess, pi.pid


def vivo(manejador):
    k = _dll('kernel32')
    k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    return k.WaitForSingleObject(manejador, 0) != 0


def pid(manejador):
    k = _dll('kernel32')
    k.GetProcessId.argtypes = [w.HANDLE]
    return k.GetProcessId(manejador)


def matar(manejador):
    k = _dll('kernel32')
    k.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
    k.CloseHandle.argtypes = [w.HANDLE]
    k.TerminateProcess(manejador, 0)
    k.CloseHandle(manejador)


def procesos(nombre, sesion):
    """PID de los procesos con ese nombre en una sesión."""
    wts = _dll('wtsapi32')
    lista, n = c.POINTER(_WTS_PROCESS)(), w.DWORD()
    wts.WTSEnumerateProcessesW.argtypes = [w.HANDLE, w.DWORD, w.DWORD, c.c_void_p, c.c_void_p]
    wts.WTSFreeMemory.argtypes = [c.c_void_p]
    if not wts.WTSEnumerateProcessesW(None, 0, 1, c.byref(lista), c.byref(n)):
        return []
    try:
        return [lista[i].pid for i in range(n.value)
                if lista[i].sesion == sesion and (lista[i].nombre or '').lower() == nombre]
    finally:
        wts.WTSFreeMemory(lista)
