"""Discover current capture sources without changing the recording backend."""
from gi.repository import Gdk, Gio, GLib


def list_monitors():
    display = Gdk.Display.get_default()
    if display is None:
        return [], None
    primary = display.get_primary_monitor()
    entries = []
    default = None
    for index in range(display.get_n_monitors()):
        monitor = display.get_monitor(index)
        rect = monitor.get_geometry()
        key = str(index)
        name = monitor.get_model() or 'Экран ' + str(index + 1)
        label = f'{name} ({rect.width}×{rect.height})'
        if monitor == primary:
            label = 'Основной: ' + label
            default = key
        entries.append((key, label))
    return entries, default or (entries[0][0] if entries else None)


def list_windows():
    """Use Shell introspection only if the compositor allows this caller."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        result = bus.call_sync(
            'org.gnome.Shell', '/org/gnome/Shell/Introspect',
            'org.gnome.Shell.Introspect', 'GetWindows', None,
            GLib.VariantType.new('(a{ta{sv}})'), Gio.DBusCallFlags.NONE,
            1000, None)
        windows = result.unpack()[0]
        entries = []
        for window_id, props in windows.items():
            title = props.get('title') or props.get('app-id') or str(window_id)
            entries.append((str(window_id), str(title)))
        entries.sort(key=lambda item: item[1].casefold())
        return entries, None
    except (GLib.Error, OSError) as exc:
        return [], str(exc)
