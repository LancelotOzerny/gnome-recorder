import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const XML = '<node><interface name="io.github.lancy.GnomeRecorder.Sources"><method name="ListWindows"><arg type="a(ss)" direction="out"/></method></interface></node>';

export default class RecorderSources extends Extension {
    enable() {
        this._dbus = Gio.DBusExportedObject.wrapJSObject(XML, this);
        this._dbus.export(Gio.DBus.session, '/io/github/lancy/GnomeRecorder/Sources');
    }

    disable() {
        this._dbus?.unexport();
        this._dbus = null;
    }

    ListWindows() {
        return global.display.get_tab_list(Meta.TabList.NORMAL_ALL, null)
            .filter(window => !window.is_skip_taskbar())
            .map(window => [String(window.get_id()), window.get_title() || window.get_wm_class() || 'Окно'])
            .sort((a, b) => a[1].localeCompare(b[1]));
    }
}
