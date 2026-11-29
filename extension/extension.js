import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import St from 'gi://St';
import GLib from 'gi://GLib';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const XML = '<node><interface name="io.github.lancy.GnomeRecorder.Sources"><method name="ListWindows"><arg type="a(ss)" direction="out"/></method><method name="ListCaptureWindows"><arg type="a(ss)" direction="out"/></method><method name="ShowAreaBorder"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/></method><method name="HideAreaBorder"/></interface></node>';

export default class RecorderSources extends Extension {
    enable() {
        this._dbus = Gio.DBusExportedObject.wrapJSObject(XML, this);
        this._dbus.export(Gio.DBus.session, '/io/github/lancy/GnomeRecorder/Sources');
    }

    disable() {
        this.HideAreaBorder();
        this._dbus?.unexport();
        this._dbus = null;
    }

    ShowAreaBorder(x, y, width, height) {
        if (width < 4 || height < 4 || width > 32768 || height > 32768)
            return;
        const rect = [x, y, width, height];
        if (!this._borderRect || rect.some((v, i) => v !== this._borderRect[i])) {
            this.HideAreaBorder();
            this._borderRect = rect;
            this._border = new St.Widget({
                reactive: false, can_focus: false,
                style: 'border: 2px solid #ff4545; background-color: transparent;',
                x: x - 2, y: y - 2, width: width + 4, height: height + 4,
            });
            Main.uiGroup.add_child(this._border);
        }
        if (this._borderTimeout)
            GLib.source_remove(this._borderTimeout);
        this._borderTimeout = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 4, () => {
            this._borderTimeout = 0;
            this.HideAreaBorder();
            return GLib.SOURCE_REMOVE;
        });
    }

    HideAreaBorder() {
        if (this._borderTimeout)
            GLib.source_remove(this._borderTimeout);
        this._borderTimeout = 0;
        this._border?.destroy();
        this._border = null;
        this._borderRect = null;
    }

    ListWindows() {
        return this.ListCaptureWindows();
    }

    ListCaptureWindows() {
        return global.get_window_actors()
            .map(actor => actor.meta_window)
            .filter(window => window && window.get_window_type() === Meta.WindowType.NORMAL && !window.skip_taskbar)
            .map(window => [String(window.get_id()), window.get_title() || window.get_wm_class() || 'Окно'])
            .sort((a, b) => a[1].localeCompare(b[1]));
    }
}
