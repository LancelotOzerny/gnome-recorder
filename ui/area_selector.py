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
        self.native = False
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
            name = Gio.DBusError.get_remote_error(exc)
            if name in ('org.freedesktop.DBus.Error.UnknownMethod',
                        'org.freedesktop.DBus.Error.UnknownObject',
                        'org.freedesktop.DBus.Error.ServiceUnknown'):
                self._select_native()
                return
            self._failed(exc)

    def _select_native(self):
        self.native = True
        self.bus.call(self.BUS, '/org/gnome/Shell/Screenshot',
                      'org.gnome.Shell.Screenshot', 'SelectArea', None,
                      GLib.VariantType.new('(iiii)'), Gio.DBusCallFlags.NONE,
                      125000, None, self._native_response, None)

    def _native_response(self, bus, result, _data):
        if self.finished:
            return
        try:
            x, y, w, h = bus.call_finish(result).unpack()
            self._complete((x, y, w, h) if w > 0 and h > 0 else None)
        except GLib.Error as exc:
            name = Gio.DBusError.get_remote_error(exc)
            if name in ('org.freedesktop.DBus.Error.Cancelled',
                        'org.gnome.Shell.Screenshot.Error.Cancelled'):
                self._complete(None)
                return
            self._failed(exc)

    def _failed(self, exc):
        print('Area selection failed:', exc, flush=True)
        self._complete(None)
        if self.error:
            self.error('Не удалось запустить выделение области. Обновите расширение GNOME Recorder Sources из папки проекта и перезапустите сеанс GNOME.\n\n' + str(exc))

    def _complete(self, rect):
        if not self.finished:
            self.finished = True
            self.done(rect)

    def finish(self, rect):
        if self.finished:
            return
        if not self.native:
            self.bus.call(self.BUS, self.PATH, self.IFACE, 'CancelArea', None,
                          None, Gio.DBusCallFlags.NONE, 1000, None, None, None)
        self._complete(rect)
