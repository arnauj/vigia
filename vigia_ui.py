#!/usr/bin/env python3
"""
VIGIA — ventanas del alumno en HTML (GTK + WebKit2GTK).

Misma tecnología que el panel del profesor: páginas HTML/CSS con los mismos
tokens de diseño (ui/vigia.css), pintadas por WebKit2GTK (el motor que usa el
lanzador del panel como respaldo de Chrome). Lo lanza client.py como proceso
aparte (igual que la pizarra, vigia_overlay.py) para no mezclar el bucle de
GTK con el de Tk ni con Socket.IO.

Protocolo: JSON por líneas.
  client.py → stdin:
    {"cmd":"mensaje","id","title","body","ts","files":[{name,size,ruta}]}
    {"cmd":"chat","tipo":"historial"|"mensaje"|"nota", messages|msg|texto,
     "mostrar":bool, "avisar":bool}
    {"cmd":"chat_cerrar"}
    {"cmd":"bloquear"} / {"cmd":"desbloquear"}
    {"cmd":"ping"}
  stdout → client.py:
    {"ev":"listo"}                         GTK y WebKit cargados
    {"ev":"chat_enviar","text","files"}    el alumno escribe en el chat
    {"ev":"abrir","ruta"}                  abrir un adjunto guardado
    {"ev":"abrir_url","url"}               enlace de un mensaje
    {"ev":"pong"}
Si GTK o WebKit2GTK no están, sale con código 3 y client.py usa las ventanas
Tk de respaldo.

Pruebas: VIGIA_UI_PRUEBA=1 crea las ventanas fuera de pantalla
(Gtk.OffscreenWindow) y acepta {"cmd":"evaluar","clave","js"} →
{"ev":"resultado","valor"} para inspeccionar las páginas.
"""

import json
import os
import sys
import threading

# Igual que el lanzador del panel: sin GPU/DMA-buf (WebKit2GTK puede bloquear
# KWin y dejar la ventana en negro). Backend X11 (XWayland en Wayland): en
# Wayland nativo GTK3 no puede poner una ventana «siempre encima», y el
# bloqueo y los mensajes lo necesitan.
os.environ.setdefault('WEBKIT_DISABLE_DMABUF_RENDERER', '1')
os.environ.setdefault('WEBKIT_DISABLE_COMPOSITING_MODE', '1')
os.environ.setdefault('GDK_BACKEND', 'x11')
os.environ.setdefault('DISPLAY', ':0')

DIR = os.path.dirname(os.path.abspath(__file__))
UI_DIR = os.path.join(DIR, 'ui')
ICONO = os.path.join(DIR, 'img', 'logo2_mini.png')
PRUEBA = os.environ.get('VIGIA_UI_PRUEBA') == '1'

try:
    import gi
    gi.require_version('Gtk', '3.0')
    gi.require_version('Gdk', '3.0')
    for _ver in ('4.1', '4.0'):
        try:
            gi.require_version('WebKit2', _ver)
            break
        except ValueError:
            continue
    from gi.repository import Gdk, GLib, Gtk, WebKit2
except Exception as e:                       # sin GTK/WebKit: respaldo Tk
    print(f'[vigia_ui] GTK/WebKit2GTK no disponible: {e}', file=sys.stderr)
    sys.exit(3)

_salida = threading.Lock()


def emitir(obj):
    with _salida:
        try:
            sys.stdout.write(json.dumps(obj) + '\n')
            sys.stdout.flush()
        except (BrokenPipeError, ValueError):
            pass


def _texto_js(res):
    """Texto de un mensaje de la página (WebKit 4.0/4.1 y versiones nuevas)."""
    valor = res.get_js_value() if hasattr(res, 'get_js_value') else res
    return valor.to_string()


class Ventana:
    """Una ventana con una página de ui/. Los datos que llegan antes de que
    cargue la página se guardan y se entregan al estar lista."""

    def __init__(self, pagina, titulo, ancho, alto, al_cerrar='destruir', al_destruir=None):
        self.al_cerrar = al_cerrar               # 'destruir' | 'ocultar' | 'nunca'
        self.al_destruir = al_destruir
        self._lista = False
        self._pendientes = []
        self.win = Gtk.OffscreenWindow() if PRUEBA else Gtk.Window(title=titulo)
        if not PRUEBA:
            self.win.set_default_size(ancho, alto)
            self.win.set_position(Gtk.WindowPosition.CENTER)
            self.win.set_wmclass('vigia-alumno', 'VIGIA')
            try:
                self.win.set_icon_from_file(ICONO)
            except GLib.Error:
                pass
            self.win.connect('delete-event', self._cerrar_wm)
            self.win.connect('focus-in-event', lambda w, _e: w.set_urgency_hint(False))
            # Ventana normal: se mueve, se redimensiona y se minimiza con los
            # botones del escritorio (KWin).
            self.win.set_resizable(True)
            self.win.set_type_hint(Gdk.WindowTypeHint.NORMAL)
        else:
            self.win.set_size_request(ancho, alto)
        ucm = WebKit2.UserContentManager()
        ucm.register_script_message_handler('vigia')
        ucm.connect('script-message-received::vigia', self._de_pagina)
        self.web = WebKit2.WebView.new_with_user_content_manager(ucm)
        ajustes = self.web.get_settings()
        try:
            ajustes.set_hardware_acceleration_policy(WebKit2.HardwareAccelerationPolicy.NEVER)
        except AttributeError:
            pass
        ajustes.set_allow_file_access_from_file_urls(True)
        ajustes.set_enable_developer_extras(bool(os.environ.get('VIGIA_UI_DEBUG')))
        # Fondo del tema mientras carga (sin destello blanco).
        fondo = Gdk.RGBA()
        fondo.parse('#1a1d21')
        self.web.set_background_color(fondo)
        self.web.connect('decide-policy', self._politica)
        self.web.connect('context-menu', lambda *_a: True)
        self.win.add(self.web)
        self.web.load_uri(GLib.filename_to_uri(os.path.join(UI_DIR, pagina), None))
        self.win.show_all()

    # ── Página ↔ Python ─────────────────────────────────────────────────────
    def enviar(self, datos):
        if not self._lista:
            self._pendientes.append(datos)
            return
        self.js(f'window.vigia && vigia.recibir({json.dumps(datos)})')

    def js(self, codigo, al_terminar=None):
        if hasattr(self.web, 'evaluate_javascript'):
            self.web.evaluate_javascript(codigo, -1, None, None, None, al_terminar, None)
        else:
            self.web.run_javascript(codigo, None, al_terminar, None)

    def _de_pagina(self, _ucm, res):
        try:
            datos = json.loads(_texto_js(res))
        except (ValueError, AttributeError):
            return
        ev = datos.get('ev')
        if ev == 'pagina_lista':
            self._lista = True
            pend, self._pendientes = self._pendientes, []
            for d in pend:
                self.enviar(d)
        elif ev == 'cerrar':
            self.cerrar()
        elif ev == 'tam':
            self._ajustar_alto(int(datos.get('alto') or 0))
        else:
            emitir(datos)

    def _ajustar_alto(self, alto):
        if PRUEBA or alto <= 0:
            return
        try:
            mon = Gdk.Display.get_default().get_monitor_at_window(self.win.get_window())
            maximo = int(mon.get_workarea().height * 0.85)
        except Exception:
            maximo = 800
        ancho = self.win.get_size()[0]
        self.win.resize(ancho, max(220, min(maximo, alto + 2)))

    def _politica(self, _web, decision, tipo):
        """La ventana nunca navega fuera de ui/: los enlaces van al navegador."""
        if tipo in (WebKit2.PolicyDecisionType.NAVIGATION_ACTION,
                    WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION):
            uri = decision.get_navigation_action().get_request().get_uri() or ''
            if not uri.startswith('file://'):
                decision.ignore()
                if uri.startswith(('http://', 'https://', 'mailto:')):
                    emitir({'ev': 'abrir_url', 'url': uri})
                return True
        return False

    # ── Ventana ─────────────────────────────────────────────────────────────
    def _cerrar_wm(self, *_a):
        if self.al_cerrar == 'nunca':
            return True
        if self.al_cerrar == 'ocultar':
            self.win.hide()
            return True
        self.cerrar()
        return True

    def cerrar(self):
        if self.al_cerrar == 'ocultar':
            self.win.hide()
            return
        self.destruir()

    def destruir(self):
        if self.win is None:
            return
        self.win.destroy()
        self.win = None
        if self.al_destruir:
            self.al_destruir(self)

    def minimizada(self):
        gw = self.win.get_window() if self.win else None
        return bool(gw and gw.get_state() & Gdk.WindowState.ICONIFIED)

    def mostrar(self, avisar=False):
        if PRUEBA or self.win is None:
            return
        if avisar and self.win.get_visible() and self.minimizada():
            # El alumno la ha minimizado: no se la abrimos de golpe, solo
            # parpadea en la barra de tareas hasta que la abra.
            self.win.set_urgency_hint(True)
            return
        self.win.show_all()
        self.win.present()
        if avisar:
            # Al frente un momento, sin quedarse siempre encima.
            self.win.set_urgency_hint(True)
            self.win.set_keep_above(True)
            GLib.timeout_add(500, lambda: (self.win and self.win.set_keep_above(False), False)[1])


class Bloqueo:
    """Velo de bloqueo en TODOS los monitores, siempre encima y con el
    teclado/ratón agarrados (X11). En Wayland el bloqueo real lo hace el
    demonio vigia-input (client.py), como con la ventana Tk."""

    def __init__(self):
        self.ventanas = []
        display = Gdk.Display.get_default()
        n = 1 if PRUEBA else max(1, display.get_n_monitors())
        for i in range(n):
            v = Ventana('bloqueo.html', 'Pantalla bloqueada', 800, 600, al_cerrar='nunca')
            if not PRUEBA:
                w = v.win
                w.set_decorated(False)
                w.set_skip_taskbar_hint(True)
                w.set_skip_pager_hint(True)
                w.set_keep_above(True)
                w.fullscreen_on_monitor(w.get_screen(), i)
            self.ventanas.append(v)
        self._agarrado = False
        self._timer = None if PRUEBA else GLib.timeout_add(400, self._mantener)

    def _mantener(self):
        for v in self.ventanas:
            if v.win is not None:
                v.win.set_keep_above(True)
                v.win.present()
        if not self._agarrado:
            self._agarrar()
        return True

    def _agarrar(self):
        v = self.ventanas[0]
        gdkwin = v.win.get_window() if v.win else None
        if gdkwin is None:
            return
        try:
            seat = Gdk.Display.get_default().get_default_seat()
            r = seat.grab(gdkwin, Gdk.SeatCapabilities.ALL, True, None, None, None, None)
            self._agarrado = r == Gdk.GrabStatus.SUCCESS
        except Exception as e:
            print(f'[vigia_ui] grab: {e}', file=sys.stderr)

    def quitar(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = None
        try:
            Gdk.Display.get_default().get_default_seat().ungrab()
        except Exception:
            pass
        for v in self.ventanas:
            v.al_cerrar = 'destruir'
            v.destruir()
        self.ventanas = []


class Gestor:
    def __init__(self):
        self.mensajes = {}
        self.chat = None
        self.bloqueo = None

    def comando(self, c):
        cmd = c.get('cmd')
        try:
            if cmd == 'mensaje':
                self._mensaje(c)
            elif cmd == 'chat':
                self._chat(c)
            elif cmd == 'chat_cerrar':
                if self.chat:
                    self.chat.al_cerrar = 'destruir'
                    self.chat.destruir()
                    self.chat = None
            elif cmd == 'bloquear':
                if self.bloqueo is None:
                    self.bloqueo = Bloqueo()
            elif cmd == 'desbloquear':
                if self.bloqueo is not None:
                    self.bloqueo.quitar()
                    self.bloqueo = None
            elif cmd == 'ping':
                emitir({'ev': 'pong'})
            elif cmd == 'evaluar' and PRUEBA:
                self._evaluar(c)
        except Exception as e:
            print(f'[vigia_ui] {cmd}: {e}', file=sys.stderr)
            emitir({'ev': 'error', 'cmd': cmd, 'error': str(e)})
        return False

    def _mensaje(self, c):
        clave = c.get('id') or len(self.mensajes) + 1
        v = Ventana('mensaje.html', f"VIGIA · {c.get('title') or 'Mensaje del profesor'}",
                    620, 460, al_destruir=lambda _v: self.mensajes.pop(clave, None))
        if not PRUEBA:
            v.win.set_keep_above(True)
        self.mensajes[clave] = v
        v.enviar({k: c.get(k) for k in ('title', 'body', 'ts', 'files')})
        v.mostrar()

    def _chat(self, c):
        nuevo = self.chat is None
        if nuevo:
            self.chat = Ventana('chat.html', 'VIGIA · Chat con el profesor', 560, 680,
                                al_cerrar='ocultar')
            if not PRUEBA:
                geo = Gdk.Geometry()
                geo.min_width, geo.min_height = 340, 360
                self.chat.win.set_geometry_hints(None, geo, Gdk.WindowHints.MIN_SIZE)
        datos = {k: v for k, v in c.items() if k not in ('cmd', 'mostrar', 'avisar')}
        self.chat.enviar(datos)
        if nuevo or c.get('mostrar') or c.get('avisar'):
            self.chat.mostrar(avisar=bool(c.get('avisar')))

    def _evaluar(self, c):
        ventana = {'chat': self.chat}.get(c.get('clave'))
        if ventana is None and c.get('clave') == 'bloqueo' and self.bloqueo:
            ventana = self.bloqueo.ventanas[0]
        if ventana is None and self.mensajes:
            ventana = list(self.mensajes.values())[-1]
        if ventana is None:
            emitir({'ev': 'resultado', 'valor': None})
            return

        def fin(web, res, _d=None):
            try:
                fn = web.evaluate_javascript_finish if hasattr(web, 'evaluate_javascript_finish') \
                    else web.run_javascript_finish
                r = fn(res)
                valor = r.get_js_value() if hasattr(r, 'get_js_value') else r
                emitir({'ev': 'resultado', 'valor': json.loads(valor.to_json(0) or 'null')})
            except Exception as e:
                emitir({'ev': 'resultado', 'error': str(e)})
        ventana.js(c.get('js', 'null'), fin)


def _leer(gestor):
    for linea in sys.stdin:
        linea = linea.strip()
        if not linea:
            continue
        try:
            GLib.idle_add(gestor.comando, json.loads(linea))
        except ValueError:
            continue
    # client.py terminó: cerrar todo (también el bloqueo, como el resto de
    # salvaguardas: el alumno nunca se queda bloqueado sin cliente).
    GLib.idle_add(Gtk.main_quit)


def main():
    ok = Gtk.init_check(sys.argv)
    if isinstance(ok, tuple):
        ok = ok[0]
    if not ok:
        print('[vigia_ui] no se pudo abrir la pantalla', file=sys.stderr)
        sys.exit(3)
    gestor = Gestor()
    threading.Thread(target=_leer, args=(gestor,), daemon=True).start()
    emitir({'ev': 'listo'})
    Gtk.main()


if __name__ == '__main__':
    main()
