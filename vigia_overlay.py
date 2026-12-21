#!/usr/bin/env python3
"""
VIGIA - Pizarra overlay transparente (GTK+Cairo).
Se lanza como subproceso del cliente. Lee comandos JSON de stdin (uno por línea).
Uso: python3 vigia_overlay.py <left> <top> <width> <height>
"""

import sys
import os
import json
import math
import time
import threading
import ctypes
import ctypes.util

os.environ.setdefault('DISPLAY', ':0')
os.environ.setdefault('LIBGL_ALWAYS_SOFTWARE', '1')
os.environ.setdefault('GDK_BACKEND', 'x11')

try:
    import gi
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk, Gdk, GLib
    import cairo
except Exception as e:
    print(f"[vigia_overlay] GTK no disponible: {e}", file=sys.stderr)
    sys.exit(1)


LASER_VIDA = 0.8   # segundos que tarda en desvanecerse el rastro del láser


def _hex_rgb(color):
    c = str(color).lstrip('#')
    if len(c) == 3:
        c = ''.join(ch * 2 for ch in c)
    try:
        return int(c[0:2], 16) / 255.0, int(c[2:4], 16) / 255.0, int(c[4:6], 16) / 255.0
    except ValueError:
        return 1.0, 0.23, 0.19


def _set_clickthrough(xid):
    """Hace la ventana click-through usando XFixes (input shape vacía)."""
    try:
        x11  = ctypes.cdll.LoadLibrary(ctypes.util.find_library('X11'))
        xfix = ctypes.cdll.LoadLibrary(ctypes.util.find_library('Xfixes'))
        x11.XOpenDisplay.argtypes  = [ctypes.c_char_p]
        x11.XOpenDisplay.restype   = ctypes.c_void_p
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XFlush.argtypes        = [ctypes.c_void_p]
        xfix.XFixesCreateRegion.argtypes         = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
        xfix.XFixesCreateRegion.restype          = ctypes.c_ulong
        xfix.XFixesSetWindowShapeRegion.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int,
                                                    ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
        xfix.XFixesDestroyRegion.argtypes        = [ctypes.c_void_p, ctypes.c_ulong]
        dpy = x11.XOpenDisplay(None)
        if not dpy:
            return
        reg = xfix.XFixesCreateRegion(dpy, None, 0)
        xfix.XFixesSetWindowShapeRegion(dpy, ctypes.c_ulong(xid), 2, 0, 0, reg)
        xfix.XFixesDestroyRegion(dpy, reg)
        x11.XFlush(dpy)
        x11.XCloseDisplay(dpy)
        print("[vigia_overlay] click-through activado.", file=sys.stderr)
    except Exception as e:
        print(f"[vigia_overlay] click-through fallido: {e}", file=sys.stderr)


class PizarraOverlay:
    def __init__(self, l, t, w, h):
        self.l, self.t, self.w, self.h = l, t, w, h
        self.win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        self.win.set_decorated(False)
        self.win.set_skip_taskbar_hint(True)
        self.win.set_skip_pager_hint(True)
        self.win.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)

        screen = self.win.get_screen()
        visual = screen.get_rgba_visual()
        if visual and screen.is_composited():
            self.win.set_visual(visual)
            print("[vigia_overlay] RGBA visual activado (compositor detectado).", file=sys.stderr)
        else:
            print("[vigia_overlay] Sin compositor RGBA; transparencia limitada.", file=sys.stderr)

        # Forzar fondo transparente via CSS (evita que el tema GTK pinte fondo opaco)
        css = Gtk.CssProvider()
        css.load_from_data(b"window { background-color: transparent; background: transparent; }")
        Gtk.StyleContext.add_provider_for_screen(
            screen, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        self.win.set_app_paintable(True)
        self.win.connect('draw', self._on_draw)

        # Realizar la ventana ANTES de moverla/redimensionarla para que el WM
        # respete la posición y el tamaño solicitados.
        self.win.realize()
        self.win.move(l, t)
        self.win.resize(w, h)

        self._capa = None
        self._items = []
        self._laser = []        # [(nx, ny, t)] puntero láser
        self._laser_timer = None
        self._W, self._H = w, h
        print(f"[vigia_overlay] Overlay creado en ({l},{t}) {w}×{h}.", file=sys.stderr)

    # ── Dibujo ───────────────────────────────────────────────────────────────
    # Cada elemento guarda coordenadas NORMALIZADAS (0..1) si el panel las manda
    # («n»): se convierten al tamaño REAL de la ventana en cada repintado, así
    # cuadran aunque la resolución del vídeo o la escala HiDPI no coincidan con
    # el tamaño de la ventana. Sin «n» (panel antiguo) se usan los píxeles.
    def _xy(self, item, nx, ny, px, py):
        if item.get('n') is not None:
            return nx * self._W, ny * self._H
        return float(px), float(py)

    def _on_draw(self, widget, ctx):
        self._W = max(1, widget.get_allocated_width())
        self._H = max(1, widget.get_allocated_height())
        ctx.set_operator(cairo.OPERATOR_CLEAR)
        ctx.paint()
        ctx.set_operator(cairo.OPERATOR_OVER)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.set_line_join(cairo.LINE_JOIN_ROUND)
        # Conserva los trazos entre fotogramas. Deshacer y redimensionar
        # invalidan la capa, el láser se compone por separado.
        if self._capa is None or self._tam != (self._W, self._H):
            self._tam = (self._W, self._H)
            self._capa = cairo.ImageSurface(cairo.FORMAT_ARGB32, *self._tam)
            self._pintados = 0
        tinta = cairo.Context(self._capa)
        tinta.set_line_cap(cairo.LINE_CAP_ROUND)
        tinta.set_line_join(cairo.LINE_JOIN_ROUND)
        for item in self._items[self._pintados:]:
            try:
                self._pintar(tinta, item)
            except Exception as e:
                print(f"[vigia_overlay] elemento no válido: {e}", file=sys.stderr)
        self._pintados = len(self._items)
        ctx.set_source_surface(self._capa, 0, 0)
        ctx.paint()
        self._pintar_laser(ctx)
        return False

    def _pintar(self, ctx, it):
        r, g, b = _hex_rgb(it.get('color', '#ff3b30'))
        ctx.set_source_rgba(r, g, b, float(it.get('alpha', 1.0) or 1.0))
        ctx.set_line_width(max(1.0, float(it.get('size', 6))))
        kind = it['kind']
        n = it.get('n') or [0, 0, 0, 0]
        if kind == 'line':
            x0, y0 = self._xy(it, n[0], n[1], it.get('x0', 0), it.get('y0', 0))
            x1, y1 = self._xy(it, n[2], n[3], it.get('x1', 0), it.get('y1', 0))
            ctx.move_to(x0, y0)
            ctx.line_to(x1 + (0.01 if (x0, y0) == (x1, y1) else 0), y1)
            ctx.save()
            if it.get('erase'):
                ctx.set_operator(cairo.OPERATOR_DEST_OUT)
            ctx.stroke()
            ctx.restore()
        elif kind == 'text':
            x, y = self._xy(it, n[0], n[1], it.get('x', 0), it.get('y', 0))
            fs = max(14.0, float(it.get('size', 6)) * 3)
            ctx.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            ctx.set_font_size(fs)
            # El panel coloca el texto con su esquina superior izquierda.
            ctx.move_to(x, y + (fs * 0.85 if it.get('n') is not None else 0))
            ctx.show_text(str(it.get('text', '')))
        elif kind in ('rect', 'ellipse', 'arrow', 'linea'):
            x0, y0 = n[0] * self._W, n[1] * self._H
            x1, y1 = n[2] * self._W, n[3] * self._H
            if kind == 'rect':
                ctx.rectangle(min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))
            elif kind == 'ellipse':
                rx, ry = max(abs(x1 - x0) / 2, 0.5), max(abs(y1 - y0) / 2, 0.5)
                ctx.save()
                ctx.translate((x0 + x1) / 2, (y0 + y1) / 2)
                ctx.scale(rx, ry)
                ctx.arc(0, 0, 1, 0, 2 * math.pi)
                ctx.restore()
            else:
                ctx.move_to(x0, y0)
                ctx.line_to(x1, y1)
                if kind == 'arrow':
                    ang = math.atan2(y1 - y0, x1 - x0)
                    largo = max(14.0, ctx.get_line_width() * 4)
                    for d in (-0.45, 0.45):
                        ctx.move_to(x1, y1)
                        ctx.line_to(x1 - largo * math.cos(ang + d), y1 - largo * math.sin(ang + d))
            ctx.stroke()

    def _pintar_laser(self, ctx):
        ahora = time.monotonic()
        self._laser = [p for p in self._laser if ahora - p[2] < LASER_VIDA]
        total = len(self._laser)
        for i, (nx, ny, t) in enumerate(self._laser):
            vida = 1 - (ahora - t) / LASER_VIDA
            x, y = nx * self._W, ny * self._H
            radio = (13 if i == total - 1 else 5) * vida + 1.5
            ctx.set_source_rgba(1, 0.18, 0.33, 0.25 * vida)
            ctx.arc(x, y, radio * 2.2, 0, 2 * math.pi)
            ctx.fill()
            ctx.set_source_rgba(1, 0.18, 0.33, vida)
            ctx.arc(x, y, radio, 0, 2 * math.pi)
            ctx.fill_preserve()
            ctx.set_source_rgba(1, 1, 1, vida)
            ctx.set_line_width(2)
            ctx.stroke()

    def show(self):
        self.win.show_all()
        self.win.set_keep_above(True)
        # Reaplicar posición tras mostrar (el WM puede moverla al mapear)
        self.win.move(self.l, self.t)
        self.win.resize(self.w, self.h)
        GLib.idle_add(self._apply_clickthrough)

    def _apply_clickthrough(self):
        # Volver a poner encima y aplicar click-through tras el primer ciclo del WM
        self.win.set_keep_above(True)
        gdk_win = self.win.get_window()
        if gdk_win:
            gdk_win.raise_()
            _set_clickthrough(gdk_win.get_xid())
        return False

    def hide(self):
        self.win.hide()

    def add(self, item):
        self._items.append(item)
        self.win.queue_draw()

    def undo(self, item_id):
        if item_id is None:
            return
        self._capa = None
        self._items = [it for it in self._items if it.get('id') != item_id]
        self.win.queue_draw()

    def laser(self, nx, ny):
        self._laser.append((float(nx), float(ny), time.monotonic()))
        self.win.queue_draw()
        if not self._laser_timer:
            # Repintar a ~40 fps mientras quede rastro: se desvanece solo.
            self._laser_timer = GLib.timeout_add(25, self._tick_laser)

    def _tick_laser(self):
        self.win.queue_draw()
        if self._laser:
            return True
        self._laser_timer = None
        return False

    def clear(self):
        self._capa = None
        self._items = []
        self._laser = []
        self.win.queue_draw()


_ov = None


def _num(v, defecto=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return defecto


def _n(cmd, cuantos):
    """Coordenadas normalizadas del comando (lista de `cuantos` números en
    0..1) o None si no vienen (panel antiguo)."""
    n = cmd.get('n')
    if not isinstance(n, (list, tuple)) or len(n) < cuantos:
        return None
    return [min(1.0, max(0.0, _num(v))) for v in n[:cuantos]]


def item_de_comando(cmd):
    """Convierte un comando del panel en un elemento dibujable (o None).
    Separado de GTK para poder probarlo sin pantalla."""
    t = cmd.get('type', '')
    comun = {'id': cmd.get('id'), 'color': str(cmd.get('color') or '#ff3b30'),
             'size': max(1.0, min(200.0, _num(cmd.get('size'), 6)))}
    if t in ('overlay_draw', 'overlay_erase'):
        return {**comun, 'kind': 'line', 'n': _n(cmd, 4), 'erase': t == 'overlay_erase',
                'alpha': max(0.05, min(1.0, _num(cmd.get('alpha'), 1.0))),
                'x0': _num(cmd.get('x0')), 'y0': _num(cmd.get('y0')),
                'x1': _num(cmd.get('x1')), 'y1': _num(cmd.get('y1'))}
    if t == 'overlay_text':
        return {**comun, 'kind': 'text', 'n': _n(cmd, 2),
                'text': str(cmd.get('text', ''))[:200],
                'x': _num(cmd.get('x')), 'y': _num(cmd.get('y'))}
    if t == 'overlay_shape':
        forma = cmd.get('shape')
        n = _n(cmd, 4)
        if n is None or forma not in ('line', 'arrow', 'rect', 'ellipse'):
            return None
        return {**comun, 'kind': 'linea' if forma == 'line' else forma, 'n': n}
    return None


def _handle(cmd):
    global _ov
    t = cmd.get('type', '')
    if _ov is None:
        return False
    if t == 'overlay_toggle':
        if cmd.get('enabled'):
            _ov.show()
        else:
            _ov.hide()
            _ov.clear()
    elif t == 'overlay_clear':
        _ov.clear()
    elif t == 'overlay_undo':
        _ov.undo(cmd.get('id'))
    elif t == 'overlay_laser':
        n = _n(cmd, 2)
        if n:
            _ov.laser(*n)
    else:
        item = item_de_comando(cmd)
        if item:
            _ov.add(item)
    return False


def _read_stdin():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            cmd = json.loads(line)
            GLib.idle_add(_handle, cmd)
        except Exception:
            pass
    GLib.idle_add(Gtk.main_quit)


if __name__ == '__main__':
    try:
        l = int(sys.argv[1]) if len(sys.argv) > 1 else 0
        t = int(sys.argv[2]) if len(sys.argv) > 2 else 0
        w = int(sys.argv[3]) if len(sys.argv) > 3 else 1920
        h = int(sys.argv[4]) if len(sys.argv) > 4 else 1080
    except Exception:
        l, t, w, h = 0, 0, 1920, 1080

    # La ventana nunca mayor que el monitor donde cae: si el tamaño llegó en
    # píxeles físicos (HiDPI) se ajusta al monitor (coordenadas de GDK).
    try:
        display = Gdk.Display.get_default()
        mon = display.get_monitor_at_point(l + 1, t + 1) if display else None
        if mon is not None:
            g = mon.get_geometry()
            if w > g.width or h > g.height:
                l, t, w, h = g.x, g.y, g.width, g.height
    except Exception as e:
        print(f"[vigia_overlay] geometría del monitor: {e}", file=sys.stderr)

    _ov = PizarraOverlay(l, t, w, h)
    threading.Thread(target=_read_stdin, daemon=True).start()
    Gtk.main()
