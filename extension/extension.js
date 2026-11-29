import Gio from 'gi://Gio';
import Clutter from 'gi://Clutter';
import Meta from 'gi://Meta';
import St from 'gi://St';
import GLib from 'gi://GLib';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const XML = '<node><interface name="io.github.lancy.GnomeRecorder.Sources"><method name="ListWindows"><arg type="a(ss)" direction="out"/></method><method name="ListCaptureWindows"><arg type="a(ss)" direction="out"/></method><method name="ShowAreaBorder"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="i" direction="in"/></method><method name="HideAreaBorder"/><method name="SelectArea"><arg type="b" direction="out"/><arg type="i" direction="out"/><arg type="i" direction="out"/><arg type="i" direction="out"/><arg type="i" direction="out"/></method><method name="CancelArea"/></interface></node>';

export default class RecorderSources extends Extension {
    enable() {
        this._dbus = Gio.DBusExportedObject.wrapJSObject(XML, this);
        this._dbus.export(Gio.DBus.session, '/io/github/lancy/GnomeRecorder/Sources');
    }

    disable() {
        this._finishSelection(null);
        this.HideAreaBorder();
        this._dbus?.unexport();
        this._dbus = null;
    }

    SelectAreaAsync(_params, invocation) {
        if (this._selection) {
            invocation.return_dbus_error('io.github.lancy.GnomeRecorder.Busy', 'Selection already active');
            return;
        }
        const overlay = new St.Widget({
            reactive: true, can_focus: true,
            x: 0, y: 0, width: global.stage.width, height: global.stage.height,
        });
        const frame = new St.Widget({
            reactive: false, visible: false,
            style: 'border: 2px solid #55aaff; background-color: transparent;',
        });
        overlay.add_child(frame);
        Main.uiGroup.add_child(overlay);
        const grab = Main.pushModal(overlay);
        this._selection = {overlay, frame, grab, invocation, start: null, timeout: 0};
        if (!grab || grab.get_seat_state() === Clutter.GrabState.NONE) {
            this._finishSelection(null);
            return;
        }
        overlay.grab_key_focus();
        overlay.connect('button-press-event', (_actor, event) => {
            if (event.get_button() === 3) {
                this._finishSelection(null);
                return Clutter.EVENT_STOP;
            }
            if (event.get_button() === 1) {
                const [x, y] = event.get_coords();
                const monitor = Main.layoutManager.monitors.find(m =>
                    x >= m.x && x < m.x + m.width && y >= m.y && y < m.y + m.height);
                if (monitor)
                    this._selection.start = {x, y, monitor};
            }
            return Clutter.EVENT_STOP;
        });
        overlay.connect('motion-event', (_actor, event) => {
            const rect = this._selectionRect(event);
            if (rect) {
                frame.set_position(rect[0], rect[1]);
                frame.set_size(rect[2], rect[3]);
                frame.show();
            }
            return Clutter.EVENT_STOP;
        });
        overlay.connect('button-release-event', (_actor, event) => {
            if (event.get_button() === 1) {
                const rect = this._selectionRect(event);
                if (rect && rect[2] >= 4 && rect[3] >= 4)
                    this._finishSelection(rect);
                else {
                    this._selection.start = null;
                    frame.hide();
                }
            }
            return Clutter.EVENT_STOP;
        });
        overlay.connect('key-press-event', (_actor, event) => {
            if (event.get_key_symbol() === Clutter.KEY_Escape)
                this._finishSelection(null);
            return Clutter.EVENT_STOP;
        });
        this._selection.timeout = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 120, () => {
            this._selection.timeout = 0;
            this._finishSelection(null);
            return GLib.SOURCE_REMOVE;
        });
    }

    _selectionRect(event) {
        const start = this._selection?.start;
        if (!start)
            return null;
        const [px, py] = event.get_coords();
        const m = start.monitor;
        const x = Math.max(m.x, Math.min(px, m.x + m.width));
        const y = Math.max(m.y, Math.min(py, m.y + m.height));
        return [Math.floor(Math.min(start.x, x)), Math.floor(Math.min(start.y, y)),
            Math.floor(Math.abs(x - start.x)), Math.floor(Math.abs(y - start.y))];
    }

    CancelArea() {
        this._finishSelection(null);
    }

    _finishSelection(rect) {
        const selection = this._selection;
        if (!selection)
            return;
        this._selection = null;
        if (selection.timeout)
            GLib.source_remove(selection.timeout);
        if (selection.grab)
            Main.popModal(selection.grab);
        selection.overlay.destroy();
        selection.invocation.return_value(new GLib.Variant('(biiii)',
            [Boolean(rect), ...(rect ?? [0, 0, 0, 0])]));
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
