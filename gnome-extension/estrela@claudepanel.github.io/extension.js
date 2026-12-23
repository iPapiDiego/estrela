// What Wayland does not let Estrela do by itself on GNOME: place its own window and keep it on top, say which window
// is in front, and bring an app forward. No screen reading, no input, nothing is run and nothing is evaluated.
// Only the owner of io.github.claudepanel is served, and nothing is watched while nobody owns that name.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const APP_ID = 'claude-panel';
const APP_NAME = 'io.github.claudepanel';
const APP_PATH = '/Window';
const APP_INTERFACE = 'io.github.claudepanel.Window';
const PATH = '/io/github/claudepanel/Shell';
const DENIED = 'io.github.claudepanel.Shell.Error.AccessDenied';
const VERSION = 1;

const INTERFACE = `
<node>
  <interface name="io.github.claudepanel.Shell">
    <method name="Version">
      <arg type="u" direction="out" name="version"/>
    </method>
    <method name="ShowOwn"/>
    <method name="HideOwn"/>
    <method name="CoverOwn">
      <arg type="b" direction="in" name="covered"/>
    </method>
    <method name="PlaceOwn">
      <arg type="b" direction="in" name="has_saved"/>
      <arg type="i" direction="in" name="x"/>
      <arg type="i" direction="in" name="y"/>
    </method>
    <method name="Activate">
      <arg type="s" direction="in" name="name"/>
      <arg type="b" direction="out" name="found"/>
    </method>
  </interface>
</node>`;

const allWindows = () => global.get_window_actors().map(actor => actor.meta_window).filter(window => window);
const isNormal = window => window.get_window_type() === Meta.WindowType.NORMAL;
const isOwn = window => window.get_wm_class() === APP_ID;
const clamp = (value, low, high) => Math.min(Math.max(value, low), high);

export default class EstrelaExtension extends Extension {
    enable() {
        this._owner = null;
        this._reset();
        this._dbus = Gio.DBusExportedObject.wrapJSObject(INTERFACE, this._methods());
        this._dbus.export(Gio.DBus.session, PATH);
        this._watch = Gio.bus_watch_name(Gio.BusType.SESSION, APP_NAME, Gio.BusNameWatcherFlags.NONE,
            (_connection, _name, owner) => this._appeared(owner), () => this._vanished());
    }

    disable() {
        Gio.bus_unwatch_name(this._watch);
        this._vanished();
        this._dbus.unexport();
        this._dbus = null;
        this._watch = null;
    }

    _reset() {
        this._signals = [];  // [object, id] of the display
        this._classless = new Map();  // windows still without a class -> their signals
        this._own = new Map();  // our windows -> {signals, mapped, last, above}
        this._front = null;  // {window, signals}
        this._grabbed = false;
        this._covered = false;
        this._place = null;  // the last PlaceOwn: a window shown again is placed when it appears
        this._show = false;  // ShowOwn arrived before the window did
    }

    _appeared(owner) {
        this._vanished();
        this._owner = owner;
        this._connect(this._signals, global.display, 'notify::focus-window', () => this._focusChanged());
        this._connect(this._signals, global.display, 'window-created', (_display, window) => this._track(window, false));
        this._connect(this._signals, global.display, 'grab-op-begin', () => (this._grabbed = true));
        this._connect(this._signals, global.display, 'grab-op-end', (_display, window) => this._grabEnded(window));
        for (const window of allWindows())
            this._track(window, true);
        // already open (GNOME switches extensions off to lock the screen): on top again, where it is
        const main = this._mainWindow();
        if (main) {
            main.make_above();
            this._own.get(main).above = true;
        }
        this._focusChanged();
    }

    _vanished() {
        this._owner = null;
        this._disconnect(this._signals);
        for (const window of [...this._classless.keys()])
            this._forgetClassless(window);
        this._leaveFront();
        for (const [window, state] of this._own) {
            this._disconnect(state.signals);
            if (this._covered)
                this._setOpacity(window, 255);
            if (state.above)
                window.unmake_above();
        }
        this._reset();
    }

    _connect(list, object, signal, callback) {
        list.push([object, object.connect(signal, callback)]);
    }

    _disconnect(list) {
        for (const [object, id] of list.splice(0))
            object.disconnect(id);
    }

    // ------------------------------------------------------------ our own windows
    _track(window, mapped) {
        if (this._own.has(window))
            return;
        if (!window.get_wm_class()) {  // a new window may not say its class yet
            if (this._classless.has(window))
                return;
            const signals = [];
            this._classless.set(window, signals);
            this._connect(signals, window, 'notify::wm-class', () => this._track(window, mapped));
            this._connect(signals, window, 'unmanaged', () => this._forgetClassless(window));
            return;
        }
        this._forgetClassless(window);
        if (!isOwn(window))
            return;
        const state = {signals: [], mapped, last: window.get_frame_rect(), above: false};
        this._own.set(window, state);
        this._connect(state.signals, window, 'position-changed', () => this._moved(window));
        this._connect(state.signals, window, 'size-changed', () => this._resized(window));
        this._connect(state.signals, window, 'notify::minimized', () => this._reportPanel());
        this._connect(state.signals, window, 'unmanaged', () => this._untrack(window));
        const actor = window.get_compositor_private();
        if (!mapped && actor) {
            // only now does it have its size, and GNOME has already put it somewhere
            this._connect(state.signals, actor, 'first-frame', () => this._shown(window));
        } else {
            state.mapped = true;
            this._reportPanel();
        }
    }

    _forgetClassless(window) {
        const signals = this._classless.get(window);
        if (signals) {
            this._disconnect(signals);
            this._classless.delete(window);
        }
    }

    _shown(window) {
        const state = this._own.get(window);
        if (!state || state.mapped)
            return;
        state.mapped = true;
        if (this._place && window === this._mainWindow())
            this._applyPlace(window);
        if (this._show) {
            this._show = false;
            this._showWindow(window);
        }
        this._reportPanel();
    }

    _untrack(window) {
        const state = this._own.get(window);
        if (!state)
            return;
        this._disconnect(state.signals);
        this._own.delete(window);
        this._reportPanel();
    }

    _mainWindow() {
        for (const [window, state] of this._own) {
            if (state.mapped && isNormal(window) && !window.get_transient_for())
                return window;
        }
        return null;
    }

    _moved(window) {
        const state = this._own.get(window);
        const now = window.get_frame_rect();
        if (now.width === state.last.width)
            state.last = now;
        if (!this._grabbed)
            this._reportPanel();
    }

    // The panel grows with the chat: its top-right corner stays where it was.
    _resized(window) {
        const state = this._own.get(window);
        const now = window.get_frame_rect();
        const last = state.last;
        state.last = now;
        if (this._grabbed)
            return;
        if (state.above && window === this._mainWindow() && now.width !== last.width) {
            const area = window.get_work_area_current_monitor();
            const height = Math.min(now.height, area.y + area.height - last.y - 4);
            const x = last.x + last.width - now.width;
            state.last = {x, y: last.y, width: now.width, height};
            if (height !== now.height)
                window.move_resize_frame(true, x, last.y, now.width, height);
            else if (x !== now.x || last.y !== now.y)
                window.move_frame(true, x, last.y);
        }
        this._reportPanel();
    }

    _grabEnded(window) {
        this._grabbed = false;
        const state = window && this._own.get(window);
        if (state) {
            state.last = window.get_frame_rect();
            if (window === this._mainWindow())
                this._send('SavePosition', `${state.last.x},${state.last.y}`);
            this._reportPanel();
        } else if (window && window === this._front?.window) {
            this._reportFront();
        }
    }

    _applyPlace(window) {
        const {saved, x, y} = this._place;
        const rect = window.get_frame_rect();
        let target = null;
        if (saved) {  // only if it still falls on a screen (a monitor may be gone)
            const cx = x + rect.width / 2;
            const cy = y + 10;
            const monitor = Main.layoutManager.monitors.findIndex(
                m => cx >= m.x && cx < m.x + m.width && cy >= m.y && cy < m.y + m.height);
            if (monitor >= 0) {
                const area = window.get_work_area_for_monitor(monitor);
                const height = Math.min(rect.height, area.height - 8);
                target = {x: clamp(x, area.x, area.x + area.width - rect.width),
                    y: clamp(y, area.y, area.y + area.height - height), height};
            }
        }
        if (!target) {
            const area = window.get_work_area_current_monitor();
            target = {x: area.x + area.width - rect.width, y: area.y + 4, height: Math.min(rect.height, area.height - 8)};
        }
        const state = this._own.get(window);
        state.last = {...target, width: rect.width};
        if (target.height !== rect.height)
            window.move_resize_frame(true, target.x, target.y, rect.width, target.height);
        else
            window.move_frame(true, target.x, target.y);
        window.make_above();
        state.above = true;
    }

    _showWindow(window) {
        if (this._covered)
            this._setOpacity(window, 255);
        if (window.minimized)
            window.unminimize();
        if (!window.is_on_all_workspaces())
            window.change_workspace(global.workspace_manager.get_active_workspace());
        Main.activateWindow(window);
    }

    _setOpacity(window, opacity) {
        const actor = window.get_compositor_private();
        if (actor)
            actor.opacity = opacity;
    }

    // ------------------------------------------------------------ the window in front
    _focusChanged() {
        const window = global.display.get_focus_window();
        if (!window || window === this._front?.window || !isNormal(window) || isOwn(window))
            return;  // while the panel has the keyboard, what counts is the window under it
        this._leaveFront();
        this._front = {window, signals: []};
        const report = () => this._reportFront();
        const geometry = () => {
            if (!this._grabbed)
                this._reportFront();
        };
        this._connect(this._front.signals, window, 'notify::title', report);
        this._connect(this._front.signals, window, 'notify::minimized', report);
        this._connect(this._front.signals, window, 'position-changed', geometry);
        this._connect(this._front.signals, window, 'size-changed', geometry);
        this._connect(this._front.signals, window, 'unmanaged', () => {
            this._leaveFront();
            this._send('SetActiveWindow', 'null');
        });
        this._reportFront();
    }

    _leaveFront() {
        if (this._front)
            this._disconnect(this._front.signals);
        this._front = null;
    }

    _reportFront() {
        const window = this._front?.window;
        if (!window)
            return;
        let data = null;
        if (!window.minimized) {
            const {x, y, width, height} = window.get_frame_rect();
            data = {caption: String(window.get_title() ?? ''), resourceClass: String(window.get_wm_class() ?? ''),
                pid: window.get_pid(), x, y, width, height,
                vx: 0, vy: 0, vw: global.screen_width, vh: global.screen_height};
        }
        this._send('SetActiveWindow', JSON.stringify(data));
    }

    _reportPanel() {
        const window = this._mainWindow();
        let data = null;
        if (window && !window.minimized) {
            const {x, y, width, height} = window.get_frame_rect();
            data = {x, y, width, height};
        }
        this._send('SetPanelGeometry', JSON.stringify(data));
    }

    _send(method, text) {
        Gio.DBus.session.call(APP_NAME, APP_PATH, APP_INTERFACE, method, new GLib.Variant('(s)', [text]), null,
            Gio.DBusCallFlags.NO_AUTO_START, -1, null, (connection, result) => {
                try {
                    connection.call_finish(result);
                } catch (_error) {
                    // the app is closing: there is nobody to tell
                }
            });
    }

    _activate(name) {
        const target = name.toLowerCase();
        let found = null;
        for (const window of target ? allWindows() : []) {
            if (!isNormal(window) || isOwn(window))
                continue;
            const texts = [window.get_wm_class(), window.get_title()].map(text => String(text ?? '').toLowerCase());
            if (texts.includes(target)) {
                found = window;
                break;
            }
            if (!found && texts.some(text => text.includes(target)))
                found = window;
        }
        if (!found)
            return false;
        if (found.minimized)
            found.unminimize();
        Main.activateWindow(found);
        return true;
    }

    // ------------------------------------------------------------ D-Bus
    _methods() {
        // every method answers only the owner of the app's name
        const method = (signature, handler) => (params, invocation) => {
            if (!this._owner || invocation.get_sender() !== this._owner) {
                invocation.return_dbus_error(DENIED, 'Solo Estrela puede usar esta extensión.');
                return;
            }
            const result = handler(...params);
            invocation.return_value(signature ? new GLib.Variant(signature, [result]) : null);
        };
        return {
            VersionAsync: method('(u)', () => VERSION),
            ShowOwnAsync: method(null, () => {
                this._show = this._own.size === 0 || [...this._own.values()].some(state => !state.mapped);
                for (const [window, state] of this._own) {
                    if (state.mapped)
                        this._showWindow(window);
                }
            }),
            HideOwnAsync: method(null, () => {
                this._show = false;
                for (const window of this._own.keys())
                    window.minimize();
            }),
            CoverOwnAsync: method(null, covered => {
                this._covered = covered;
                for (const window of this._own.keys())
                    this._setOpacity(window, covered ? 0 : 255);
            }),
            PlaceOwnAsync: method(null, (saved, x, y) => {
                this._place = {saved, x, y};
                const window = this._mainWindow();
                if (window)
                    this._applyPlace(window);
            }),
            ActivateAsync: method('(b)', name => this._activate(name)),
        };
    }
}
