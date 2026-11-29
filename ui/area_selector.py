"""Fullscreen, transparent drag selection on a single monitor."""
import cairo
from gi.repository import Gtk, Gdk


class AreaSelector:
    def __init__(self, parent, done):
        self.done = done
        self.windows = []
        self.finished = False
        display = Gdk.Display.get_default()
        screen = Gdk.Screen.get_default()
        for index in range(display.get_n_monitors()):
            monitor = display.get_monitor(index)
            geometry = monitor.get_geometry()
            window = Gtk.Window()
            window.set_decorated(False)
            window.set_app_paintable(True)
            css = Gtk.CssProvider()
            css.load_from_data(b'window, drawingarea { background-color: transparent; background-image: none; }')
            window.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            window.set_keep_above(True)
            visual = screen.get_rgba_visual()
            if visual:
                window.set_visual(visual)
            canvas = Gtk.DrawingArea()
            window.add(canvas)
            canvas.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            canvas.add_events(Gdk.EventMask.BUTTON_PRESS_MASK |
                              Gdk.EventMask.BUTTON_RELEASE_MASK |
                              Gdk.EventMask.POINTER_MOTION_MASK)
            state = {'start': None, 'end': None}
            canvas.connect('draw', self._draw, state)
            canvas.connect('button-press-event', self._press, state)
            canvas.connect('motion-notify-event', self._move, state)
            canvas.connect('button-release-event', self._release, state, geometry)
            window.connect('key-press-event', self._key)
            window.connect('delete-event', self._delete)
            self.windows.append(window)
            window.fullscreen_on_monitor(screen, index)
        if not self.windows:
            raise RuntimeError('Нет доступных мониторов')
        for window in self.windows:
            window.show_all()
        self.windows[-1].present()

    @staticmethod
    def _rect(state):
        x, y = state['start']
        u, v = state['end']
        return int(min(x,u)), int(min(y,v)), int(abs(u-x)), int(abs(v-y))

    def _draw(self, widget, cr, state):
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        if state['start'] is not None:
            x,y,w,h = self._rect(state)
            cr.set_operator(cairo.OPERATOR_CLEAR)
            cr.rectangle(x,y,w,h)
            cr.fill()
            cr.set_operator(cairo.OPERATOR_OVER)
            cr.set_source_rgb(0.3,0.65,1)
            cr.set_line_width(2)
            cr.rectangle(x,y,w,h)
            cr.stroke()
        cr.set_source_rgba(0.08,0.08,0.08,0.85)
        cr.rectangle(14,8,470,38)
        cr.fill()
        cr.set_source_rgb(1,1,1)
        cr.select_font_face('Sans')
        cr.set_font_size(18)
        cr.move_to(24,32)
        cr.show_text('Выделите область мышью • Esc — отмена')
        return False

    def _press(self, widget, event, state):
        if event.button == 3:
            self.finish(None)
            return True
        if event.button == 1:
            state['start'] = state['end'] = (event.x,event.y)
            widget.queue_draw()
        return True

    def _move(self, widget, event, state):
        if state['start'] is not None:
            state['end'] = (event.x,event.y)
            widget.queue_draw()
        return True

    def _release(self, widget, event, state, geometry):
        if event.button != 1 or state['start'] is None:
            return True
        state['end'] = (max(0,min(event.x,geometry.width)),max(0,min(event.y,geometry.height)))
        x,y,w,h = self._rect(state)
        if w >= 4 and h >= 4:
            self.finish((geometry.x+x,geometry.y+y,w,h))
        else:
            state['start'] = None
            widget.queue_draw()
        return True

    def _key(self, widget, event):
        if event.keyval == Gdk.KEY_Escape:
            self.finish(None)
            return True
        return False

    def _delete(self, *_):
        self.finish(None)
        return True

    def finish(self, rect):
        if self.finished:
            return
        self.finished = True
        for window in self.windows:
            window.destroy()
        self.windows.clear()
        self.done(rect)
