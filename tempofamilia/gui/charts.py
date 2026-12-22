"""Widgets desenhados com cairo: gráfico de barras, barra horizontal e grade de horários."""

import math

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, Gtk, PangoCairo  # noqa: E402

from ..config import SLOTS_PER_DAY  # noqa: E402
from ..policy import fmt_duration  # noqa: E402

LIGHT = {"series": "#257de0", "grid": "#e7e7e7", "axis": "#c2c2c2", "ink2": "#666666",
         "ink": "#191919", "hover": "#1b64be", "off": "#efefef", "limit": "#191919"}
DARK = {"series": "#338ced", "grid": "#303030", "axis": "#474747", "ink2": "#9c9c9c",
        "ink": "#efefef", "hover": "#84b9f3", "off": "#383838", "limit": "#efefef"}


def _rgb(hexstr):
    h = hexstr.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def palette_for(widget):
    """Escolhe a paleta clara/escura a partir da cor do texto do tema."""
    fg = widget.get_style_context().get_color(Gtk.StateFlags.NORMAL)
    lum = 0.2126 * fg.red + 0.7152 * fg.green + 0.0722 * fg.blue
    return DARK if lum > 0.5 else LIGHT


def _set(cr, hexstr, alpha=1.0):
    r, g, b = _rgb(hexstr)
    cr.set_source_rgba(r, g, b, alpha)


def _rounded_top(cr, x, y, w, h, r):
    r = min(r, w / 2.0, h)
    if h <= 0 or w <= 0:
        return
    cr.move_to(x, y + h)
    cr.line_to(x, y + r)
    cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    cr.line_to(x + w - r, y)
    cr.arc(x + w - r, y + r, r, 1.5 * math.pi, 2 * math.pi)
    cr.line_to(x + w, y + h)
    cr.close_path()


def _nice_ticks(max_seconds):
    """Retorna (passo em segundos, rótulo) para o eixo Y em minutos ou horas."""
    max_min = max_seconds / 60.0
    for step in (5, 10, 15, 30, 60, 120, 180, 240, 360):
        if max_min / step <= 5:
            return step * 60
    return 720 * 60


def _tick_label(seconds):
    m = int(round(seconds / 60))
    if m == 0:
        return "0"
    if m % 60 == 0:
        return "%dh" % (m // 60)
    if m < 60:
        return "%dmin" % m
    return "%dh%02d" % divmod(m, 60)


class BarChart(Gtk.DrawingArea):
    """Barras verticais de tempo (segundos), com linha de limite opcional por barra."""

    def __init__(self, height=230):
        super().__init__()
        self.set_size_request(-1, height)
        self.bars = []          # [(rótulo_eixo, segundos, rótulo_completo, limite_seg|None)]
        self.highlight = None   # índice destacado (ex.: hoje)
        self.hover = None
        self.empty_text = "Sem uso registrado neste período"
        self.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.set_has_tooltip(True)
        self.connect("draw", self._draw)
        self.connect("motion-notify-event", self._motion)
        self.connect("leave-notify-event", self._leave)
        self.connect("query-tooltip", self._tooltip)
        self._geom = None

    def set_data(self, bars, highlight=None):
        self.bars = bars
        self.highlight = highlight
        self.queue_draw()

    # geometria compartilhada entre desenho e hit-test
    def _layout(self, w, h):
        left, right, top, bottom = 48, 12, 12, 26
        n = max(1, len(self.bars))
        plot_w = w - left - right
        slot = plot_w / n
        return left, right, top, bottom, slot

    def _index_at(self, x):
        if not self._geom or not self.bars:
            return None
        left, slot = self._geom
        i = int((x - left) // slot)
        return i if 0 <= i < len(self.bars) else None

    def _motion(self, _w, ev):
        i = self._index_at(ev.x)
        if i != self.hover:
            self.hover = i
            self.queue_draw()

    def _leave(self, *_):
        self.hover = None
        self.queue_draw()

    def _tooltip(self, _w, x, _y, _kb, tooltip):
        i = self._index_at(x)
        if i is None:
            return False
        _lbl, secs, full, limit = self.bars[i]
        text = "<b>%s</b>\n%s" % (full, fmt_duration(secs))
        if limit is not None:
            text += "  (limite %s)" % fmt_duration(limit)
        tooltip.set_markup(text)
        return True

    def _draw(self, widget, cr):
        pal = palette_for(widget)
        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        left, right, top, bottom, slot = self._layout(w, h)
        self._geom = (left, slot)
        plot_h = h - top - bottom
        layout = widget.create_pango_layout("")

        def text(x, y, s, color, align="left", size=None):
            layout.set_text(s, -1)
            tw, th = layout.get_pixel_size()
            if align == "center":
                x -= tw / 2
            elif align == "right":
                x -= tw
            _set(cr, color)
            cr.move_to(x, y - th / 2)
            PangoCairo.show_layout(cr, layout)

        values = [b[1] for b in self.bars] + [b[3] for b in self.bars if b[3] is not None]
        vmax = max(values) if values else 0
        if vmax <= 0:
            vmax = 3600
        step = _nice_ticks(vmax)
        top_val = math.ceil(vmax / step) * step

        def ypos(v):
            return top + plot_h * (1 - v / top_val)

        # grade e rótulos do eixo Y
        cr.set_line_width(1)
        v = 0
        while v <= top_val + 1:
            y = round(ypos(v)) + 0.5
            _set(cr, pal["axis"] if v == 0 else pal["grid"])
            cr.move_to(left, y)
            cr.line_to(w - right, y)
            cr.stroke()
            text(left - 6, y, _tick_label(v), pal["ink2"], "right")
            v += step

        if not any(b[1] for b in self.bars):
            text(left + (w - left - right) / 2, top + plot_h / 2, self.empty_text, pal["ink2"], "center")

        # barras
        n = len(self.bars)
        bar_w = max(2.0, min(36.0, slot - 2))
        label_every = max(1, int(math.ceil(n / max(1.0, (w - left - right) / 34.0))))
        for i, (lbl, secs, _full, limit) in enumerate(self.bars):
            cx = left + slot * i + slot / 2
            x = cx - bar_w / 2
            if self.hover == i:
                _set(cr, pal["grid"], 0.6)
                cr.rectangle(left + slot * i, top, slot, plot_h)
                cr.fill()
            if secs > 0:
                y = ypos(secs)
                _rounded_top(cr, x, y, bar_w, ypos(0) - y, 4 if bar_w >= 8 else 1)
                color = pal["hover"] if self.hover == i else pal["series"]
                alpha = 1.0 if (self.highlight is None or self.highlight == i) else 0.55
                _set(cr, color, alpha)
                cr.fill()
            if limit is not None:
                y = round(ypos(limit)) + 0.5
                _set(cr, pal["limit"], 0.8)
                cr.set_dash([3, 2])
                cr.set_line_width(1.5)
                cr.move_to(cx - slot / 2 + 1, y)
                cr.line_to(cx + slot / 2 - 1, y)
                cr.stroke()
                cr.set_dash([])
                cr.set_line_width(1)
            if i % label_every == 0:
                bold = self.highlight == i
                text(cx, h - bottom / 2, lbl, pal["ink"] if bold else pal["ink2"], "center")
        return False


class ShareBar(Gtk.DrawingArea):
    """Barra horizontal fina que mostra a participação de um app no total."""

    def __init__(self, fraction):
        super().__init__()
        self.fraction = max(0.0, min(1.0, fraction))
        self.set_size_request(120, 8)
        self.set_valign(Gtk.Align.CENTER)
        self.connect("draw", self._draw)

    def _draw(self, widget, cr):
        pal = palette_for(widget)
        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        _set(cr, pal["grid"])
        _rounded_full(cr, 0, 0, w, h, h / 2)
        cr.fill()
        if self.fraction > 0:
            _set(cr, pal["series"])
            _rounded_full(cr, 0, 0, max(h, w * self.fraction), h, h / 2)
            cr.fill()
        return False


def _rounded_full(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    cr.close_path()


class ScheduleGrid(Gtk.DrawingArea):
    """Grade 7 dias x 48 blocos de 30 min. Clique e arraste para permitir/bloquear."""

    def __init__(self, day_names, on_change=None):
        super().__init__()
        self.day_names = day_names
        self.slots = [[False] * SLOTS_PER_DAY for _ in range(7)]
        self.on_change = on_change
        self.paint_value = None
        self.hover = None
        self.left, self.top, self.row_h = 76, 22, 30
        self.set_size_request(-1, self.top + self.row_h * 7 + 4)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                        | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.set_has_tooltip(True)
        self.connect("draw", self._draw)
        self.connect("button-press-event", self._press)
        self.connect("button-release-event", self._release)
        self.connect("motion-notify-event", self._motion)
        self.connect("leave-notify-event", self._leave)
        self.connect("query-tooltip", self._tooltip)

    def set_slots(self, slots):
        self.slots = [list(s) for s in slots]
        self.queue_draw()

    def _cell(self, x, y):
        w = self.get_allocated_width()
        cw = (w - self.left - 4) / SLOTS_PER_DAY
        c = int((x - self.left) // cw)
        r = int((y - self.top) // self.row_h)
        if 0 <= r < 7 and 0 <= c < SLOTS_PER_DAY:
            return r, c
        if 0 <= r < 7 and x < self.left:
            return r, None  # clique no nome do dia
        return None

    def _apply(self, cell):
        r, c = cell
        if c is None:
            return
        if self.slots[r][c] != self.paint_value:
            self.slots[r][c] = self.paint_value
            self.queue_draw()
            if self.on_change:
                self.on_change()

    def _press(self, _w, ev):
        cell = self._cell(ev.x, ev.y)
        if not cell:
            return False
        r, c = cell
        if c is None:  # alterna o dia inteiro
            value = not all(self.slots[r])
            self.slots[r] = [value] * SLOTS_PER_DAY
            self.queue_draw()
            if self.on_change:
                self.on_change()
            return True
        self.paint_value = not self.slots[r][c]
        self._apply(cell)
        return True

    def _release(self, *_):
        self.paint_value = None
        return True

    def _motion(self, _w, ev):
        cell = self._cell(ev.x, ev.y)
        if cell != self.hover:
            self.hover = cell
            self.queue_draw()
        if self.paint_value is not None and cell:
            self._apply(cell)
        return True

    def _leave(self, *_):
        self.hover = None
        self.queue_draw()

    def _tooltip(self, _w, x, y, _kb, tooltip):
        cell = self._cell(x, y)
        if not cell:
            return False
        r, c = cell
        if c is None:
            tooltip.set_text("Clique para permitir/bloquear %s inteiro" % self.day_names[r].lower())
            return True
        start = c * 30
        state = "permitido" if self.slots[r][c] else "bloqueado"
        tooltip.set_text("%s %02d:%02d–%02d:%02d: %s" % (self.day_names[r], start // 60, start % 60,
                                                        (start + 30) // 60 % 24, (start + 30) % 60, state))
        return True

    def _draw(self, widget, cr):
        pal = palette_for(widget)
        w = widget.get_allocated_width()
        cw = (w - self.left - 4) / SLOTS_PER_DAY
        layout = widget.create_pango_layout("")

        def text(x, y, s, color, center=False):
            layout.set_text(s, -1)
            tw, th = layout.get_pixel_size()
            _set(cr, color)
            cr.move_to(x - (tw / 2 if center else 0), y - th / 2)
            PangoCairo.show_layout(cr, layout)

        for hour in range(0, 25, 3):
            text(self.left + hour * 2 * cw, self.top / 2, "%02dh" % (hour % 24) if hour < 24 else "24h",
                 pal["ink2"], center=True)
        for r in range(7):
            y = self.top + r * self.row_h
            text(4, y + self.row_h / 2, self.day_names[r], pal["ink"])
            for c in range(SLOTS_PER_DAY):
                x = self.left + c * cw
                on = self.slots[r][c]
                _set(cr, pal["series"] if on else pal["off"])
                cr.rectangle(x + 1, y + 2, cw - 2, self.row_h - 4)
                cr.fill()
                if self.hover == (r, c):
                    _set(cr, pal["ink"], 0.35)
                    cr.set_line_width(1.5)
                    cr.rectangle(x + 1, y + 2, cw - 2, self.row_h - 4)
                    cr.stroke()
        # marcações das horas
        _set(cr, pal["axis"])
        cr.set_line_width(1)
        for hour in range(0, 25, 3):
            x = round(self.left + hour * 2 * cw) + 0.5
            cr.move_to(x, self.top - 2)
            cr.line_to(x, self.top + 2)
            cr.stroke()
        return False
