"""La extensión de GNOME (C5, decisión 6): qué declara, qué no puede usar y cómo se comporta.

La lógica corre en node con dobles de Meta, Gio y GLib (nada de GNOME ni D-Bus reales). Sin node, esa parte se salta.
El contrato de los avisos a la app es el de hoy: `SetActiveWindow(json)` y `SetPanelGeometry(json)`
(system/window_dbus.py), y lo que mandan se lee con el propio `active_window`.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from claude_panel import config
from claude_panel.system import active_window, window_dbus

UUID = "estrela@claudepanel.github.io"
FOLDER = config.ROOT / "gnome-extension"
APP = ":1.50"  # the unique name that owns io.github.claudepanel
INTRUDER = ":1.99"
# method -> arguments it takes, type it returns (.pipeline/logs/mapa-linux.md §3)
METHODS = {
    "Version": ("", "u"),
    "ShowOwn": ("", ""),
    "HideOwn": ("", ""),
    "CoverOwn": ("b", ""),
    "PlaceOwn": ("bii", ""),
    "Activate": ("s", "b"),
}
WINDOWS = [
    {"name": "ours", "wmClass": "claude-panel", "pid": 111, "title": "Estrela"},
    {"name": "firefox", "wmClass": "firefox", "pid": 222, "title": 'Acta, "final" ✓ — Mozilla Firefox'},
    {"name": "files", "wmClass": "org.gnome.Nautilus", "pid": 333, "title": "Documentos"},
]


def extension_folder() -> Path:
    found = sorted(FOLDER.rglob("metadata.json"))
    assert len(found) == 1, f"una sola extensión en gnome-extension/: {found}"
    return found[0].parent


def sources() -> str:
    """Every JavaScript file of the extension, without its comments."""
    text = "\n".join(p.read_text(encoding="utf-8") for p in sorted(extension_folder().rglob("*.js")))
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"(^|[\s;{}(),])//[^\n]*", r"\1", text)


def test_metadata():
    data = json.loads((extension_folder() / "metadata.json").read_text(encoding="utf-8"))
    assert data["uuid"] == UUID and data["name"] and data["description"]
    assert data["shell-version"] == [str(n) for n in range(45, 52)]
    assert "unlock-dialog" not in data.get("session-modes", [])  # nothing of ours with the screen locked


def test_it_is_an_es_module_extension_with_a_synchronous_disable():
    text = sources()
    assert re.search(r"export\s+default\s+class\s+\w+\s+extends\s+Extension\b", text)
    assert re.search(r"\benable\s*\(\)", text) and re.search(r"\bdisable\s*\(\)", text)
    assert not re.search(r"async\s+disable\b", text)
    assert "imports.gi" not in text  # the old form, not loaded by GNOME 45


@pytest.mark.parametrize(
    ("what", "pattern"),
    [
        (
            "captura de pantalla",
            r"Shell\.Screenshot|\bScreenshot\b|capture_area|capture_stage|paint_to_buffer|ScreenCast",
        ),
        ("teclado o ratón virtual", r"create_virtual_device|VirtualInputDevice|notify_key|notify_button|notify_motion"),
        ("portapapeles", r"St\.Clipboard|get_default\(\)\.(get|set)_text|set_clipboard|Meta\.Selection|get_selection"),
        ("ejecutar programas", r"spawn|Gio\.Subprocess|SubprocessLauncher|AppInfo|launch\(|create_from_commandline"),
        ("eval", r"\beval\s*\(|new\s+Function\b|\bFunction\s*\(|GLib\.file_set_contents|\bimport\s*\("),
        ("interfaz propia", r"addToStatusArea|PanelMenu|PopupMenu|addChrome|new\s+St\."),
        ("red", r"gi://Soup|Gio\.SocketClient"),
    ],
)
def test_it_has_no_forbidden_api(what, pattern):
    found = re.search(pattern, sources())
    assert not found, f"{what}: {found.group()}"


def test_the_object_path_is_the_agreed_one():
    assert "/io/github/claudepanel/Shell" in sources()


# ------------------------------------------------------------ its logic, with doubles
HARNESS = r"""
// Doubles of gi://Gio, gi://GLib, gi://Meta, gi://Shell and the shell's own modules, and a driver of scenarios.
import fs from 'node:fs';
import { register } from 'node:module';
import { pathToFileURL } from 'node:url';

const [, , extensionPath, scenarioPath] = process.argv;
const scenario = JSON.parse(fs.readFileSync(scenarioPath, 'utf8'));
const out = { steps: [], failures: [] };
let step = { mutations: [], reports: [] };
process.on('unhandledRejection', (e) => out.failures.push(String(e && e.stack || e)));

// ---------------------------------------------------------- signals
const emitters = [];
let nextId = 1;
class Emitter {
  constructor() { this._handlers = new Map(); emitters.push(this); }
  connect(signal, callback) { const id = nextId++; this._handlers.set(id, { signal, callback }); return id; }
  connect_after(signal, callback) { return this.connect(signal, callback); }
  disconnect(id) { this._handlers.delete(id); }
  connectObject(...args) {
    const owner = args.length % 2 ? args[args.length - 1] : null;
    for (let i = 0; i + 1 < args.length; i += 2) {
      if (typeof args[i + 1] !== 'function') break;
      this._handlers.set(nextId++, { signal: args[i], callback: args[i + 1], owner });
    }
  }
  disconnectObject(owner) { for (const [id, h] of this._handlers) if (h.owner === owner) this._handlers.delete(id); }
  emit(signal, ...args) {
    for (const h of [...this._handlers.values()]) if (h.signal === signal) h.callback(this, ...args);
  }
}

// ---------------------------------------------------------- windows
const rect = (x, y, width, height) => ({ x, y, width, height });
const area = rect(0, 0, 1920, 1080);
class Actor extends Emitter {
  constructor(window) { super(); this.meta_window = window; this._opacity = 255; }
  get opacity() { return this._opacity; }
  set opacity(value) { this._opacity = value; step.mutations.push([this.meta_window.name, 'opacity', value]); }
  set_opacity(value) { this.opacity = value; }
  get_opacity() { return this._opacity; }
  get_meta_window() { return this.meta_window; }
  ease(params) { if ('opacity' in params) this.opacity = params.opacity; if (params.onComplete) params.onComplete(); }
  remove_all_transitions() {}
  hide() { step.mutations.push([this.meta_window.name, 'actor_hide']); }
  show() { step.mutations.push([this.meta_window.name, 'actor_show']); }
}
class Window extends Emitter {
  constructor(spec, index) {
    super();
    Object.assign(this, { name: spec.name, _class: spec.wmClass, _pid: spec.pid, _title: spec.title, _id: index + 1 });
    this._rect = rect(10 + index, 20, 400, 600);
    this.minimized = !!spec.minimized;
    this._above = false;
    this._actor = new Actor(this);
  }
  get_wm_class() { return this._class; }
  get wm_class() { return this._class; }
  get_wm_class_instance() { return this._class; }
  get_pid() { return this._pid; }
  get_title() { return this._title; }
  get title() { return this._title; }
  get_id() { return this._id; }
  get_stable_sequence() { return this._id; }
  get_frame_rect() { return this._rect; }
  get_buffer_rect() { return this._rect; }
  get_window_type() { return 0; }
  get window_type() { return 0; }
  get_monitor() { return 0; }
  get_work_area_current_monitor() { return area; }
  get_work_area_for_monitor() { return area; }
  get_work_area_all_monitors() { return area; }
  get_workspace() { return workspace; }
  get_compositor_private() { return this._actor; }
  get_gtk_application_id() { return null; }
  get_sandboxed_app_id() { return ''; }
  get_transient_for() { return null; }
  get_maximized() { return 0; }
  get_user_time() { return this._id; }
  is_above() { return this._above; }
  get above() { return this._above; }
  is_hidden() { return this.minimized; }
  is_override_redirect() { return false; }
  is_skip_taskbar() { return false; }
  is_fullscreen() { return false; }
  is_on_all_workspaces() { return false; }
  has_focus() { return display.focused === this; }
  allows_move() { return true; }
  showing_on_its_workspace() { return !this.minimized; }
  located_on_workspace() { return true; }
}
const MUTATORS = ['activate', 'activate_with_workspace', 'focus', 'minimize', 'unminimize', 'move_frame',
  'move_resize_frame', 'make_above', 'unmake_above', 'stick', 'unstick', 'raise', 'raise_and_make_recent', 'lower',
  'change_workspace', 'hide_from_window_list', 'show_in_window_list', 'delete', 'kill', 'maximize', 'unmaximize',
  'move_to_monitor', 'make_fullscreen'];
for (const method of MUTATORS) {
  Window.prototype[method] = function (...args) {
    step.mutations.push([this.name, method, ...args.filter((a) => ['number', 'boolean'].includes(typeof a))]);
    if (method === 'minimize') this.minimized = true;
    if (method === 'unminimize') this.minimized = false;
    if (method === 'make_above') this._above = true;
    if (method === 'unmake_above') this._above = false;
  };
}
const windows = scenario.windows.map((spec, i) => new Window(spec, i));
const byName = (name) => windows.find((w) => w.name === name) ?? null;

class Display extends Emitter {
  focused = null;
  get_focus_window() { return this.focused; }
  get focus_window() { return this.focused; }
  list_all_windows() { return windows; }
  get_tab_list() { return windows; }
  sort_windows_by_stacking(list) { return list; }
  get_current_time() { return 1; }
  get_current_time_roundtrip() { return 1; }
  get_current_monitor() { return 0; }
  get_primary_monitor() { return 0; }
  get_monitor_geometry() { return area; }
}
const display = new Display();
const workspace = { list_windows: () => windows, activate() {}, index: () => 0, get_work_area_for_monitor: () => area };
const workspaceManager = Object.assign(new Emitter(), {
  get_active_workspace: () => workspace, get_active_workspace_index: () => 0, get_n_workspaces: () => 1,
  get_workspace_by_index: () => workspace,
});
globalThis.global = {
  display, workspace_manager: workspaceManager, stage: new Emitter(), window_manager: new Emitter(),
  get_window_actors: () => windows.map((w) => w._actor), get_current_time: () => 1, screen_width: 1920,
  screen_height: 1080, backend: { get_monitor_manager: () => new Emitter() },
};
globalThis.log = () => {};
globalThis.logError = (e) => out.failures.push('logError: ' + String(e && e.stack || e));

// ---------------------------------------------------------- GLib
const pending = new Map();
class Variant {
  constructor(signature, value) { this.signature = signature; this.value = value; }
  deepUnpack() { return this.value; }
  deep_unpack() { return this.value; }
  unpack() { return this.value; }
  recursiveUnpack() { return this.value; }
  get_type_string() { return this.signature; }
}
class VariantType { constructor(s) { this.s = s; } }
const later = (callback) => { const id = nextId++; pending.set(id, callback); return id; };
const GLib = {
  Variant, VariantType, PRIORITY_DEFAULT: 0, PRIORITY_DEFAULT_IDLE: 200, PRIORITY_LOW: 300, PRIORITY_HIGH: -100,
  SOURCE_REMOVE: false, SOURCE_CONTINUE: true,
  idle_add: (_p, callback) => later(callback),
  timeout_add: (_p, _ms, callback) => later(callback),
  timeout_add_seconds: (_p, _s, callback) => later(callback),
  source_remove: (id) => pending.delete(id),
  Source: { remove: (id) => pending.delete(id) },
  getenv: () => null, get_monotonic_time: () => 0,
};
function flush() {
  for (let round = 0; round < 20 && pending.size; round++) {
    for (const [id, callback] of [...pending]) {
      if (!pending.has(id)) continue;
      if (callback() !== true) pending.delete(id);
    }
    if ([...pending.values()].length === 0) break;
  }
}

// ---------------------------------------------------------- Gio
let owner = null;
const watches = new Map();
const exported = new Set();
const owned = new Set();
const subscriptions = new Map();
const APP = 'io.github.claudepanel';
function watchName(name, appeared, vanished) {
  const id = nextId++;
  watches.set(id, { name, appeared, vanished });
  later(() => {  // GDBus answers from the main loop, never inside the call
    if (!watches.has(id)) return false;
    if (name === APP && owner) appeared?.(connection, name, owner);
    else vanished?.(connection, name);
    return false;
  });
  return id;
}
const report = (dest, path, iface, method, params) => {
  const value = params instanceof Variant ? params.value : params;
  step.reports.push({ dest, path, iface, method, args: value ?? [] });
};
const connection = {
  call(dest, path, iface, method, params, _type, _flags, _timeout, _cancel, callback) {
    report(dest, path, iface, method, params);
    if (callback) later(() => { callback(connection, {}); return false; });
    else return Promise.resolve(new Variant('()', []));
  },
  call_finish: () => new Variant('()', []),
  call_sync(dest, path, iface, method, params) {
    report(dest, path, iface, method, params);
    return new Variant('()', []);
  },
  watch_name: (name, _flags, appeared, vanished) => watchName(name, appeared, vanished),
  unwatch_name: (id) => watches.delete(id),
  signal_subscribe(...args) { const id = nextId++; subscriptions.set(id, args); return id; },
  signal_unsubscribe: (id) => subscriptions.delete(id),
  emit_signal() {},
  get_unique_name: () => ':1.7',
  own_name: (name) => { const id = nextId++; owned.add(id); return id; },
  unown_name: (id) => owned.delete(id),
};
function methodsOf(xml) {
  return [...String(xml).matchAll(/<method\s+name\s*=\s*["'](\w+)["']/g)].map((m) => m[1]);
}
const Gio = {
  BusType: { SYSTEM: 1, SESSION: 2 },
  BusNameWatcherFlags: { NONE: 0, AUTO_START: 1 },
  BusNameOwnerFlags: { NONE: 0 },
  DBusCallFlags: { NONE: 0, NO_AUTO_START: 1 },
  DBusSignalFlags: { NONE: 0 },
  IOErrorEnum: { FAILED: 0, PERMISSION_DENIED: 14 },
  DBusError: { FAILED: 0, ACCESS_DENIED: 9 },
  io_error_quark: () => 'io', dbus_error_quark: () => 'dbus',
  Cancellable: class { cancel() { this.cancelled = true; } is_cancelled() { return !!this.cancelled; } },
  bus_watch_name: (_type, name, _flags, appeared, vanished) => watchName(name, appeared, vanished),
  bus_watch_name_on_connection: (_c, name, _flags, appeared, vanished) => watchName(name, appeared, vanished),
  bus_unwatch_name: (id) => watches.delete(id),
  bus_own_name: (_t, name) => connection.own_name(name),
  bus_own_name_on_connection: (_c, name) => connection.own_name(name),
  bus_unown_name: (id) => owned.delete(id),
  DBus: {
    session: connection,
    watch_name: (_type, name, _flags, appeared, vanished) => watchName(name, appeared, vanished),
    unwatch_name: (id) => watches.delete(id),
    own_name: (_t, name) => connection.own_name(name),
    unown_name: (id) => owned.delete(id),
  },
  DBusExportedObject: {
    wrapJSObject(xml, object) {
      const skeleton = {
        xml: String(xml), object,
        export(_bus, path) { this.path = path; exported.add(this); },
        unexport() { exported.delete(this); },
        flush() {}, emit_signal() {},
      };
      return skeleton;
    },
  },
  DBusProxy: {
    makeProxyWrapper(xml) {
      return function (_bus, dest, path, callback) {
        const proxy = {};
        const iface = /<interface\s+name\s*=\s*["']([\w.]+)["']/.exec(xml)?.[1];
        for (const method of methodsOf(xml)) {
          proxy[method + 'Remote'] = (...args) => {
            const done = typeof args.at(-1) === 'function' ? args.pop() : null;
            report(dest, path, iface, method, args);
            done?.([], null);
          };
          proxy[method + 'Async'] = async (...args) => { report(dest, path, iface, method, args); return []; };
          proxy[method + 'Sync'] = (...args) => { report(dest, path, iface, method, args); return []; };
        }
        callback?.(proxy, null);
        return proxy;
      };
    },
  },
};
Gio.DBus.session.watch_name = connection.watch_name;

// ---------------------------------------------------------- the rest
const Meta = {
  WindowType: { NORMAL: 0, DESKTOP: 1, DOCK: 2, DIALOG: 3, MODAL_DIALOG: 4 },
  TabList: { NORMAL: 0, DOCKS: 1, NORMAL_ALL: 2, NORMAL_ALL_MRU: 3 },
  MaximizeFlags: { HORIZONTAL: 1, VERTICAL: 2, BOTH: 3 },
  is_wayland_compositor: () => true,
};
const Shell = {
  WindowTracker: {
    get_default: () => Object.assign(new Emitter(), {
      get_window_app: (w) => ({ get_name: () => w.name, get_id: () => w._class + '.desktop' }),
    }),
  },
};
class Extension {
  constructor(metadata) { this.metadata = metadata; this.uuid = metadata?.uuid; this.path = '.'; }
  getSettings() { throw new Error('the extension has no settings'); }
}
const main = {
  Extension,
  gettext: (s) => s,
  layoutManager: Object.assign(new Emitter(), { primaryMonitor: area, monitors: [area] }),
  wm: {}, panel: {}, overview: Object.assign(new Emitter(), { visible: false, hide() {} }), notify() {},
  sessionMode: Object.assign(new Emitter(), { currentMode: 'user', isLocked: false }),
  activateWindow: (w) => w.activate(1),
};
const modules = { 'gi://Gio': Gio, 'gi://GLib': GLib, 'gi://Meta': Meta, 'gi://Shell': Shell };
globalThis.__stub = (specifier) => {
  const key = specifier.split('?')[0];
  if (key in modules) return modules[key];
  if (key.startsWith('resource://')) return main;
  return {};
};

const hooks = [
  'export async function resolve(specifier, context, next) {',
  '  if (specifier.startsWith("gi://") || specifier.startsWith("resource://"))',
  '    return { url: "stub:" + encodeURIComponent(specifier), shortCircuit: true };',
  '  return next(specifier, context);',
  '}',
  'export async function load(url, context, next) {',
  '  if (url.startsWith("stub:")) {',
  '    const spec = JSON.stringify(decodeURIComponent(url.slice(5)));',
  '    const names = ["Extension", "InjectionManager", "gettext", "layoutManager", "wm", "panel", "overview",',
  '      "notify", "sessionMode", "activateWindow"];',
  '    const source = "const m = globalThis.__stub(" + spec + "); export default m;" +',
  '      names.map((n) => " export const " + n + " = m." + n + ";").join("");',
  '    return { format: "module", source, shortCircuit: true };',
  '  }',
  '  if (url.startsWith("file:") && url.endsWith(".js"))',
  '    return { ...(await next(url, { ...context, format: "module" })), format: "module" };',
  '  return next(url, context);',
  '}',
].join('\n');
register('data:text/javascript,' + encodeURIComponent(hooks));

// ---------------------------------------------------------- the driver
// window -> the signals still connected to it
const held = () => Object.fromEntries(windows.map((w) => [w.name, [...w._handlers.values()].map((h) => h.signal)]));
const settle = async () => { for (let i = 0; i < 5; i++) { flush(); await new Promise((r) => setImmediate(r)); } };
const live = () => ({
  signals: emitters.reduce((n, e) => n + e._handlers.size, 0), watches: watches.size, exports: exported.size,
  sources: pending.size, subscriptions: subscriptions.size, names: owned.size,
});

async function call(method, args, sender) {
  const skeleton = [...exported][0];
  if (!skeleton) return { error: 'nothing exported' };
  const reply = { path: skeleton.path };
  const fail = (...a) => { reply.error = a.join(' '); };
  const invocation = {
    get_sender: () => sender, get_method_name: () => method, get_object_path: () => skeleton.path,
    get_connection: () => connection,
    return_value: (v) => { reply.value = v instanceof Variant ? v.value : v; reply.answered = true; },
    return_error_literal: (_d, _c, message) => fail(message), return_dbus_error: (name, message) => fail(name, message),
    return_gerror: (e) => fail(String(e)), take_error: (e) => fail(String(e)),
  };
  try {
    const object = skeleton.object;
    if (typeof object[method + 'Async'] === 'function') await object[method + 'Async'](args, invocation);
    else if (typeof object[method] === 'function') reply.value = await object[method](...args);
    else fail('no such method');
  } catch (e) { fail(String(e)); }
  return reply;
}

const module_ = await import(pathToFileURL(extensionPath).href);
const metadata = new URL('metadata.json', pathToFileURL(extensionPath));
const extension = new module_.default(JSON.parse(fs.readFileSync(metadata)));
owner = scenario.owner ?? null;
extension.enable();
await settle();
const offered = { xml: [...exported].map((s) => s.xml), paths: [...exported].map((s) => s.path) };
out.enabled = { ...step, live: live(), held: held(), ...offered };

for (const action of scenario.steps) {
  step = { mutations: [], reports: [] };
  if (action.op === 'own') {
    owner = action.owner;
    for (const w of [...watches.values()]) if (w.name === APP) w.appeared?.(connection, APP, owner);
  } else if (action.op === 'vanish') {
    owner = null;
    for (const w of [...watches.values()]) if (w.name === APP) w.vanished?.(connection, APP);
  } else if (action.op === 'focus') {
    display.focused = byName(action.window);
    display.emit('notify::focus-window', null);
    display.emit('focus-window', display.focused);
  } else if (action.op === 'title') {
    const w = byName(action.window);
    w._title = action.title;
    w.emit('notify::title', null);
  } else if (action.op === 'call') {
    step.reply = await call(action.method, action.args ?? [], action.sender);
  } else if (action.op === 'disable') {
    extension.disable();
  } else if (action.op === 'enable') {
    extension.enable();
  } else if (action.op === 'resize') {
    const w = byName(action.window);
    w._rect = rect(w._rect.x, w._rect.y, action.width, w._rect.height);
    w.emit('size-changed');
  } else if (action.op === 'class') {
    const w = byName(action.window);
    w._class = action.wmClass;
    w.emit('notify::wm-class', null);
  } else if (action.op === 'close') {
    byName(action.window).emit('unmanaged');
  }
  await settle();
  out.steps.push({ ...step, live: live(), held: held() });
}
process.stdout.write(JSON.stringify(out));
"""


@pytest.fixture
def node() -> str:
    found = shutil.which("node")
    if not found:
        pytest.skip("sin node: la lógica de la extensión no se prueba aquí (ni en esta máquina ni con gjs)")
    return found


@pytest.fixture
def play(node, tmp_path):
    """Enable the extension over the doubles and run the steps; `owner` already owns the name of the app, or None."""

    def run(*steps: dict, owner: str | None = APP, windows: list[dict] = WINDOWS) -> dict:
        folder = tmp_path / "extension"
        shutil.copytree(extension_folder(), folder, dirs_exist_ok=True)
        harness, scenario = tmp_path / "harness.mjs", tmp_path / "scenario.json"
        harness.write_text(HARNESS, encoding="utf-8")
        scenario.write_text(json.dumps({"windows": windows, "steps": list(steps), "owner": owner}))
        command = [node, str(harness), str(folder / "extension.js"), str(scenario)]
        done = subprocess.run(command, capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, done.stderr[-3000:]
        result = json.loads(done.stdout)
        assert not result["failures"], result["failures"]
        return result

    return run


def call(method: str, *args, sender: str = APP) -> dict:
    return {"op": "call", "method": method, "args": list(args), "sender": sender}


def touched(step: dict) -> set[str]:
    return {name for name, *_ in step["mutations"]}


def done_to(step: dict, name: str) -> list[str]:
    return [method for window, method, *_ in step["mutations"] if window == name]


def test_it_offers_only_these_methods(play):
    result = play()
    (xml,) = result["enabled"]["xml"]
    offered = {}
    for name, body in re.findall(r"""<method\s+name=["'](\w+)["']\s*(?:/>|>(.*?)</method>)""", xml, flags=re.S):
        args = re.findall(r"<arg\b[^>]*>", body)
        types = {"in": "", "out": ""}
        for arg in args:
            direction = re.search(r"""direction=["'](in|out)["']""", arg)
            types[direction.group(1) if direction else "in"] += re.search(r"""type=["'](\w+)["']""", arg).group(1)
        offered[name] = (types["in"], types["out"])
    assert offered == METHODS
    assert "<property" not in xml
    assert result["enabled"]["paths"] == ["/io/github/claudepanel/Shell"]


ACTIONS = [
    call("ShowOwn", sender=INTRUDER),
    call("HideOwn", sender=INTRUDER),
    call("CoverOwn", True, sender=INTRUDER),
    call("PlaceOwn", True, 5, 5, sender=INTRUDER),
    call("Activate", "firefox", sender=INTRUDER),
]


def test_another_sender_is_refused_and_moves_nothing(play):
    for step in play(*ACTIONS)["steps"]:
        assert step["mutations"] == [], step
        assert step["reply"].get("error") or step["reply"].get("value") in (False, [False]), step["reply"]


@pytest.mark.parametrize("events", [[], [{"op": "own", "owner": APP}, {"op": "vanish"}]], ids=["nunca", "se-fue"])
def test_without_the_app_nobody_is_served_and_nothing_is_watched(play, events):
    result = play(
        *events,
        call("Activate", "firefox"),
        {"op": "focus", "window": "firefox"},
        {"op": "title", "window": "firefox", "title": "Otro"},
        owner=None,
    )
    for step in result["steps"][len(events) :]:
        assert step["mutations"] == [] and step["reports"] == [], step
    assert result["steps"][-1]["live"]["signals"] == 0, result["steps"][-1]["live"]


def test_hide_and_show_touch_only_our_window(play):
    hide, show = play(call("HideOwn"), call("ShowOwn"))["steps"]
    assert touched(hide) == {"ours"} and "minimize" in done_to(hide, "ours")
    assert touched(show) == {"ours"} and {"activate", "unminimize"} & set(done_to(show, "ours")), show


def test_cover_takes_ours_out_of_sight_without_taking_the_focus(play):
    cover, uncover = play(call("CoverOwn", True), call("CoverOwn", False))["steps"]
    assert touched(cover) == {"ours"} and touched(uncover) == {"ours"}, (cover, uncover)
    for step in (cover, uncover):
        assert not {"activate", "focus"} & set(done_to(step, "ours")), step


@pytest.mark.parametrize(("saved", "x", "y"), [(True, 640, 80), (False, 0, 0)])
def test_place_moves_only_our_window_and_keeps_it_on_top(play, saved, x, y):
    (step,) = play(call("PlaceOwn", saved, x, y))["steps"]
    assert touched(step) == {"ours"}, step
    moves = [m for m in step["mutations"] if m[1] in ("move_frame", "move_resize_frame")]
    assert moves and "make_above" in done_to(step, "ours"), step
    # numbers of the move: (user_op, x, y[, width, height])
    got_x, got_y = moves[-1][3], moves[-1][4]
    if saved:
        assert (got_x, got_y) == (x, y)
    else:  # top-right corner of the screen (1920x1080), where toggle.sh puts it on KDE
        assert got_x == 1920 - 400 and 0 <= got_y <= 8, (got_x, got_y)


def test_without_our_window_nothing_else_is_moved(play):
    others = WINDOWS[1:]
    result = play(
        call("ShowOwn"), call("HideOwn"), call("CoverOwn", True), call("PlaceOwn", False, 0, 0), windows=others
    )
    assert all(step["mutations"] == [] for step in result["steps"])


def test_activate_brings_that_app_and_no_other(play):
    (step,) = play(call("Activate", "firefox"))["steps"]
    assert touched(step) == {"firefox"} and "activate" in done_to(step, "firefox")
    assert step["reply"]["value"] in (True, [True])


@pytest.mark.parametrize("name", ["no-existe", "", "')); global.display", "fire*", ".*"])
def test_activate_of_an_app_that_is_not_there_does_nothing(play, name):
    (step,) = play(call("Activate", name))["steps"]
    assert step["mutations"] == [] and step["reply"].get("value") in (False, [False]), step


def reports(step: dict, method: str) -> list[str]:
    sent = [r for r in step["reports"] if r["method"] == method]
    for report in sent:
        assert (report["dest"], report["path"], report["iface"]) == (
            window_dbus.SERVICE,
            window_dbus.PATH,
            window_dbus.INTERFACE,
        )
    return [r["args"][0] for r in sent]


def test_the_front_window_is_told_to_the_app_as_it_reads_it(play, monkeypatch):
    monkeypatch.setattr(active_window, "_kwin_window", None)
    focus, retitle = play(
        {"op": "focus", "window": "firefox"}, {"op": "title", "window": "firefox", "title": "Otra pestaña"}
    )["steps"]
    active_window.update_from_kwin(reports(focus, "SetActiveWindow")[-1])
    info = active_window._kwin_window
    assert (info.app, info.title, info.pid) == ("firefox", WINDOWS[1]["title"], 222)
    assert len(info.geometry) == 4 and info.screen == (0, 0, 1920, 1080)
    active_window.update_from_kwin(reports(retitle, "SetActiveWindow")[-1])
    assert active_window._kwin_window.title == "Otra pestaña"
    for step in (focus, retitle):
        assert step["mutations"] == []
        assert all(r["dest"] == window_dbus.SERVICE for r in step["reports"])


def test_the_title_of_a_window_left_behind_is_not_followed(play):
    steps = play(
        {"op": "focus", "window": "firefox"},
        {"op": "focus", "window": "files"},
        {"op": "title", "window": "firefox", "title": "ya no está delante"},
    )["steps"]
    assert "ya no está delante" not in json.dumps(steps[-1]["reports"], ensure_ascii=False)


def moves(step: dict) -> list[list]:
    return [m for m in step["mutations"] if m[1] in ("move_frame", "move_resize_frame")]


@pytest.mark.parametrize("placed", [True, False], ids=["placed-before", "never-placed"])
def test_after_the_lock_screen_the_open_panel_is_on_top_and_anchored_without_moving(play, placed):
    """GNOME disables the extension to lock and enables it again: the app, already open, sends nothing (G4)."""
    first = [call("PlaceOwn", True, 640, 80)] if placed else []
    steps = play(*first, {"op": "disable"}, {"op": "enable"}, {"op": "resize", "window": "ours", "width": 500})["steps"]
    again, grown = steps[-2:]
    assert touched(again) == {"ours"} and "make_above" in done_to(again, "ours"), again
    assert not moves(again) and not {"activate", "focus", "unminimize"} & set(done_to(again, "ours")), again
    # anchored: it grows to the left, its top-right corner stays (it was 400 wide at x=10, y=20)
    assert moves(grown), "sin ancla"
    assert moves(grown)[-1][3:5] == [-90, 20], grown  # (user_op, x, y)


LATE = [*WINDOWS, {"name": "late", "wmClass": "", "pid": 444, "title": "Sin título"}]


@pytest.mark.parametrize("wm_class", ["gedit", "claude-panel"])
def test_the_class_of_a_new_window_is_no_longer_watched_once_known(play, wm_class):
    result = play({"op": "class", "window": "late", "wmClass": wm_class}, windows=LATE)
    assert result["enabled"]["held"]["late"].count("notify::wm-class") == 1
    held = result["steps"][-1]["held"]["late"]
    assert "notify::wm-class" not in held, held
    if wm_class != "claude-panel":
        assert held == []  # nothing of a window that is not ours


def test_a_window_that_closes_without_a_class_is_let_go(play):
    """Kept, gnome-shell would hold on to every closed window until Estrela quits (G5)."""
    steps = play({"op": "close", "window": "late"}, {"op": "disable"}, windows=LATE)["steps"]
    assert steps[0]["held"]["late"] == [], steps[0]["held"]


def test_disable_leaves_nothing_connected(play):
    steps = play(
        {"op": "focus", "window": "firefox"},
        call("CoverOwn", True),
        {"op": "disable"},
        {"op": "focus", "window": "files"},
        {"op": "title", "window": "firefox", "title": "x"},
    )["steps"]
    disabled, *after = steps[2:]
    assert disabled["live"] == {
        "signals": 0,
        "watches": 0,
        "exports": 0,
        "sources": 0,
        "subscriptions": 0,
        "names": 0,
    }
    assert all(step["reports"] == [] and step["mutations"] == [] for step in after)
