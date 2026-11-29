"""Discover current capture sources without changing the recording backend."""
from gi.repository import Gdk, Gio, GLib


def list_monitors():
    """Use Mutter connector names rather than GTK monitor indices."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync('org.gnome.Mutter.DisplayConfig',
            '/org/gnome/Mutter/DisplayConfig', 'org.gnome.Mutter.DisplayConfig',
            'GetCurrentState', None, None, Gio.DBusCallFlags.NONE, 2000, None)
        _, monitors, logical, _ = reply.unpack()
        physical = {spec[0]: (spec, modes) for spec, modes, props in monitors}
        entries, default = [], None
        for _, _, _, _, primary, specs, _ in logical:
            for spec in specs:
                connector = spec[0]
                if connector not in physical:
                    continue
                info, modes = physical[connector]
                current = next((m for m in modes if m[-1].get('is-current')), None)
                size = f' ({current[1]}×{current[2]})' if current else ''
                label = f'экран {len(entries)+1}: {info[2] or connector}{size}'
                if primary:
                    label += ' (основной)'
                    if default is None:
                        default = connector
                entries.append((connector, label))
        return entries, default or (entries[0][0] if entries else None)
    except (GLib.Error, OSError, ValueError) as exc:
        print('Monitor discovery:', exc, flush=True)
        return [], None


def list_windows():
    """Use Shell introspection only if the compositor allows this caller."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync(
            'org.gnome.Shell', '/io/github/lancy/GnomeRecorder/Sources',
            'io.github.lancy.GnomeRecorder.Sources', 'ListCaptureWindows', None,
            GLib.VariantType.new('(a(ss))'), Gio.DBusCallFlags.NONE, 1000, None)
        return list(reply.unpack()[0]), None
    except (GLib.Error, OSError) as exc:
        extension_error = str(exc)
    # Version 1 is often still loaded in Shell until the next login.
    # Its stable sequence IDs are suitable for listing, not direct capture.
    try:
        reply = bus.call_sync(
            'org.gnome.Shell', '/io/github/lancy/GnomeRecorder/Sources',
            'io.github.lancy.GnomeRecorder.Sources', 'ListWindows', None,
            GLib.VariantType.new('(a(ss))'), Gio.DBusCallFlags.NONE, 1000, None)
        return [('legacy:' + key, title) for key, title in reply.unpack()[0]], None
    except (GLib.Error, OSError, UnboundLocalError):
        pass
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
        return [], 'Расширение: ' + extension_error + '\nGNOME: ' + str(exc)
