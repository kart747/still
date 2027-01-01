import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Shell from 'gi://Shell';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const PATH = '/dev/timetrack/Focus';
const IFACE = 'dev.timetrack.Focus';
const XML = `<node><interface name="${IFACE}">
  <method name="Get"><arg type="s" direction="out"/><arg type="s" direction="out"/></method>
  <signal name="Changed"><arg type="s"/><arg type="s"/></signal>
</interface></node>`;

export default class StillExtension extends Extension {
    enable() {
        this._window = null;
        this._dbus = Gio.DBusExportedObject.wrapJSObject(XML, {Get: () => this._focus()});
        this._dbus.export(Gio.DBus.session, PATH);
        this._focusId = global.display.connect('notify::focus-window', () => this._changed());
        this._changed();
    }

    disable() {
        global.display.disconnect(this._focusId);
        this._unwatch();
        this._emit(['', '']);
        this._dbus.unexport();
        this._dbus = null;
    }

    _unwatch() {
        this._window?.disconnect(this._titleId);
        this._window = null;
    }

    _changed() {
        this._unwatch();
        this._window = global.display.focus_window;
        if (this._window)
            this._titleId = this._window.connect('notify::title', () => this._emit(this._focus()));
        this._emit(this._focus());
    }

    _focus() {
        const window = this._window;
        if (!window)
            return ['', ''];
        const id = Shell.WindowTracker.get_default().get_window_app(window)?.get_id() ?? '';
        // windows without a .desktop file get a made-up id like "window:5"
        const app = id && !id.startsWith('window:') ? id.replace(/\.desktop$/, '') : window.get_wm_class();
        return [app ?? '', window.get_title() ?? ''];
    }

    _emit(focus) {
        this._dbus.emit_signal('Changed', new GLib.Variant('(ss)', focus));
    }
}
