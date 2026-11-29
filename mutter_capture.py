"""Direct, user-selected GNOME Mutter screencast session."""
from gi.repository import Gio, GLib


class MutterSession:
    BUS = 'org.gnome.Mutter.ScreenCast'
    PATH = '/org/gnome/Mutter/ScreenCast'
    IFACE = BUS

    def __init__(self, done, ended):
        self.done = done
        self.ended = ended
        self.conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.session = None
        self.subscriptions = []
        self.timeout = 0
        self.ready = False

    def _call(self, path, interface, method, params=None, reply=None):
        return self.conn.call_sync(self.BUS, path, interface, method, params,
            GLib.VariantType.new(reply) if reply else None,
            Gio.DBusCallFlags.NONE, 5000, None)

    def start(self, mode, cursor, source):
        self.session = self._call(self.PATH, self.IFACE, 'CreateSession',
            GLib.Variant('(a{sv})', [{}]), '(o)').unpack()[0]
        iface = self.IFACE + '.Session'
        opts = {'cursor-mode': GLib.Variant('u', 1 if cursor else 0)}
        if mode == 'window':
            opts['window-id'] = GLib.Variant('t', int(source))
            method, params = 'RecordWindow', GLib.Variant('(a{sv})', [opts])
        elif mode == 'area':
            method, params = 'RecordArea', GLib.Variant('(iiiia{sv})', [*source, opts])
        else:
            method, params = 'RecordMonitor', GLib.Variant('(sa{sv})', [source, opts])
        stream = self._call(self.session, iface, method, params, '(o)').unpack()[0]
        for path, interface, signal, callback in [
            (stream, self.IFACE + '.Stream', 'PipeWireStreamAdded', self._stream),
            (self.session, iface, 'Closed', self._closed)]:
            self.subscriptions.append(self.conn.signal_subscribe(
                self.BUS, interface, signal, path, None,
                Gio.DBusSignalFlags.NONE, callback))
        self.timeout = GLib.timeout_add_seconds(10, self._timed_out)
        self._call(self.session, iface, 'Start')

    def _stream(self, _conn, _sender, _path, _iface, _signal, params, *_):
        if not self.session or self.ready:
            return
        self.ready = True
        self._clear_timeout()
        self.done((int(params.unpack()[0]), None, None), None)

    def _timed_out(self):
        self.timeout = 0
        self.close()
        self.done(None, 'Mutter не предоставил видеопоток')
        return False

    def _clear_timeout(self):
        if self.timeout:
            GLib.source_remove(self.timeout)
            self.timeout = 0

    def _closed(self, *_):
        if not self.session:
            return
        self.session = None
        self.close()
        if self.ready:
            self.ended()
        else:
            self.done(None, 'Сеанс захвата закрыт')

    def close(self):
        self._clear_timeout()
        for sid in self.subscriptions:
            self.conn.signal_unsubscribe(sid)
        self.subscriptions.clear()
        session, self.session = self.session, None
        if session:
            try:
                self._call(session, self.IFACE + '.Session', 'Stop')
            except GLib.Error:
                pass
