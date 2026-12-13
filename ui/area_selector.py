"""Select an area using GNOME Shell's native scene, not a fullscreen GTK surface."""
from gi.repository import Gio, GLib


class AreaSelector:
    BUS = 'org.gnome.Shell'
    PATH = '/io/github/lancy/GnomeRecorder/Sources'
    IFACE = 'io.github.lancy.GnomeRecorder.Sources'

    def __init__(self, parent, done, error=None):
        self.done = done
        self.error = error
        self.finished = False
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.bus.call(self.BUS, self.PATH, self.IFACE, 'SelectArea', None,
                      GLib.VariantType.new('(biiii)'), Gio.DBusCallFlags.NONE,
                      125000, None, self._response, None)

    def _response(self, bus, result, _data):
        if self.finished:
            return
        try:
            ok, x, y, w, h = bus.call_finish(result).unpack()
            self._complete((x, y, w, h) if ok else None)
        except GLib.Error as exc:
            print('Area selection requires GNOME Recorder Sources v4:', exc, flush=True)
            self._complete(None)
            if self.error:
                self.error('Не удалось запустить выделение области. Проверьте, что расширение GNOME Recorder Sources включено и загружено в текущем сеансе.\n\n' + str(exc))

    def _complete(self, rect):
        if not self.finished:
            self.finished = True
            self.done(rect)

    def finish(self, rect):
        if self.finished:
            return
        self.bus.call(self.BUS, self.PATH, self.IFACE, 'CancelArea', None,
                      None, Gio.DBusCallFlags.NONE, 1000, None, None, None)
        self._complete(rect)
