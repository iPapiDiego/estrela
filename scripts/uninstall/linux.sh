#!/usr/bin/env bash
# Remove what scripts/install/linux.sh installed: launcher, icons, the shortcut, the KWin or Hyprland rule, the GNOME
# extension and the venv. It goes by what is there, whatever desktop the session is now.
# Your data (chats, notes, preferences, skills, memory, cache) stays unless you ask. Usage: scripts/uninstall.sh [--purge-data]
# Running it again is fine: it only removes what is still there.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd -P)"
DESKTOP="$HOME/.local/share/applications/claude-panel.desktop"
ICONS_DIR="$HOME/.local/share/icons/custom"
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
AUTOSTART="$CONFIG/autostart/claude-panel.desktop"  # «Abrir al iniciar sesión», which the user ticks in the app
RULES="$CONFIG/kwinrulesrc"
PIDF="${XDG_RUNTIME_DIR:-/tmp}/claude-panel.pid"  # written by scripts/toggle.sh
# The service the app's "Activar" button (Ajustes > Ver y actuar) installs as root; only to look for it.
SERVICE=claude-panel-ydotoold.service
UNIT="${CLAUDE_PANEL_SYSTEMD_DIR:-/etc/systemd/system}/$SERVICE"
DATA=(
  "${XDG_STATE_HOME:-$HOME/.local/state}/claude-panel"
  "$CONFIG/claude-panel"
  "${XDG_CACHE_HOME:-$HOME/.cache}/claude-panel"
)

ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  ! %s\n' "$*"; }

# Arch, openSUSE and Debian name it qdbus6, and Ubuntu 24.04 only ships it by path.
if ! command -v qdbus-qt6 >/dev/null 2>&1; then
  if command -v qdbus6 >/dev/null 2>&1; then
    qdbus-qt6() { qdbus6 "$@"; }
  elif [ -x /usr/lib/qt6/bin/qdbus ]; then
    qdbus-qt6() { /usr/lib/qt6/bin/qdbus "$@"; }
  fi
fi

PURGE=no
for arg in "$@"; do
  case "$arg" in
    --purge-data) PURGE=yes ;;
    *) echo "Uso: scripts/uninstall.sh [--purge-data]"
       echo "  --purge-data  borra también los chats, notas, preferencias, skills, memoria y caché de claude-panel"
       if [ "$arg" = -h ] || [ "$arg" = --help ]; then exit 0; else exit 2; fi ;;
  esac
done

# The keys of the providers live in the system keychain, not in the data folders: with --purge-data they go too. They
# are deleted with the app's own code (venv/bin/python), so this runs before the venv is removed. It never prints a key.
forget_keys() {
  local py="$ROOT/venv/bin/python"
  if [ ! -x "$py" ]; then
    warn "No hay venv: si guardaste la key de un proveedor, sigue en el llavero (servicio «claude-panel»): bórralas en KWalletManager o en Contraseñas y claves."
    return 0
  fi
  if "$py" -I -c '
from claude_panel.core import providers
from claude_panel.system import secrets

failed = 0
for provider in providers.PROVIDERS:
    if provider.uses_key:
        try:
            secrets.delete_key(provider.id)
        except Exception:
            failed = 1
raise SystemExit(failed)
' >/dev/null 2>&1; then
    ok "keys de los proveedores borradas del llavero"
  else
    warn "No pude borrar las keys de los proveedores del llavero (¿está bloqueado?): siguen en él (servicio «claude-panel»): bórralas en KWalletManager o en Contraseñas y claves."
  fi
}

echo "== Quitando claude-panel"
PID=$(cat "$PIDF" 2>/dev/null || true)
# Only if that number is still the app: after a crash it may belong to another program.
if [ -n "$PID" ] && ps -p "$PID" -o args= 2>/dev/null | grep -q claude_panel; then
  kill "$PID" 2>/dev/null || true
  ok "app cerrada"
fi
rm -f "$PIDF" "${PIDF%.pid}.log"

rm -f "$DESKTOP" "$ICONS_DIR/claude-chat.svg" "$ICONS_DIR/estrela-icon.svg" "$ICONS_DIR/claude-panel-icon.svg"
ok "lanzador e iconos"
rm -f "$AUTOSTART"
ok "inicio automático"

if command -v kwriteconfig6 >/dev/null; then
  if grep -qs claude-panel.desktop "$CONFIG/kglobalshortcutsrc"; then
    kwriteconfig6 --file kglobalshortcutsrc --group services --group claude-panel.desktop --key _launch --delete
  fi
  ok "atajo Meta+C"
elif grep -qs claude-panel.desktop "$CONFIG/kglobalshortcutsrc"; then
  warn "No está kwriteconfig6: quita el atajo Meta+C en Preferencias del sistema > Atajos."
fi
if command -v kbuildsycoca6 >/dev/null; then kbuildsycoca6 >/dev/null 2>&1 || true; fi

# The window rule is the group of kwinrulesrc whose wmclass is claude-panel. Other rules stay.
ids=""
if [ -f "$RULES" ]; then
  ids=$(awk '/^\[.*\]$/ { group = substr($0, 2, length($0) - 2); next }
             $0 == "wmclass=claude-panel" && group != "General" { print group }' "$RULES")
fi
if [ -n "$ids" ] && ! command -v kwriteconfig6 >/dev/null; then
  warn "No se quitó la regla de ventana: hazlo en Preferencias del sistema > Reglas de ventanas."
elif [ -n "$ids" ]; then
  cp "$RULES" "$RULES.bak-claude-uninstall"
  for id in $ids; do
    # drop the group (its header and every line up to the next one)
    GROUP="[$id]" awk '/^\[/ { skip = ($0 == ENVIRON["GROUP"]) } !skip' "$RULES" > "$RULES.tmp"
    cat "$RULES.tmp" > "$RULES"  # keeps the permissions of the file (and a link, if it is one)
    rm -f "$RULES.tmp"
    # and take it out of the lists: the installer writes Order, KWin itself reads rules (with count)
    for key in Order rules; do
      list=$(kreadconfig6 --file kwinrulesrc --group General --key "$key")
      rest=",$list,"
      rest=${rest//,"$id",/,}
      rest=${rest#,}
      rest=${rest%,}
      if [ -z "$list" ] || [ "$rest" = "$list" ]; then continue; fi
      if [ -n "$rest" ]; then
        kwriteconfig6 --file kwinrulesrc --group General --key "$key" "$rest"
      else
        kwriteconfig6 --file kwinrulesrc --group General --key "$key" --delete
      fi
      if [ "$key" = rules ] && [ -n "$(kreadconfig6 --file kwinrulesrc --group General --key count)" ]; then
        if [ -n "$rest" ]; then
          commas=${rest//[^,]/}
          kwriteconfig6 --file kwinrulesrc --group General --key count "$((${#commas} + 1))"
        else
          kwriteconfig6 --file kwinrulesrc --group General --key count --delete
        fi
      fi
    done
  done
  if command -v qdbus-qt6 >/dev/null; then qdbus-qt6 org.kde.KWin /KWin reconfigure >/dev/null 2>&1 || true; fi
  ok "regla de ventana de KWin (copia anterior en $RULES.bak-claude-uninstall)"
elif [ -f "$RULES" ]; then
  ok "no había regla de ventana de KWin"
fi

# GNOME and Hyprland, if the installer set something up there (before the venv goes: it may be the only python).
desktop_setup() {  # $1 = gnome-remove | hypr-remove
  local py
  py=$(command -v python3 || echo "$ROOT/venv/bin/python")
  "$py" "$ROOT/scripts/linux_desktop.py" "$1" "$ROOT" || warn "No pude quitar lo de ${1%-remove}: revísalo a mano."
}
if [ -e "${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions/estrela@claudepanel.github.io" ] ||
  command -v gsettings >/dev/null 2>&1; then
  desktop_setup gnome-remove
fi
if [ -d "$CONFIG/hypr" ]; then desktop_setup hypr-remove; fi

if [ "$PURGE" = yes ]; then forget_keys; fi
rm -rf "$ROOT/venv"
ok "venv"

# That service belongs to root, so this script (which never uses sudo) cannot remove it: it says how.
if [ -e "$UNIT" ]; then
  warn "Queda el servicio $SERVICE (lo instaló «Activar» para escribir en otras apps; necesita root)."
  echo "    Para quitarlo, con la ventana de contraseña del sistema:"
  echo "    pkexec /bin/sh -c 'systemctl disable --now $SERVICE; rm -f /etc/systemd/system/$SERVICE /etc/modules-load.d/claude-panel-uinput.conf; systemctl daemon-reload'"
fi

if [ "$PURGE" = yes ]; then
  for dir in "${DATA[@]}"; do rm -rf "$dir"; ok "borrado $dir"; done
else
  echo "Se conservan tus datos (bórralos con --purge-data):"
  for dir in "${DATA[@]}"; do if [ -e "$dir" ]; then echo "  $dir"; fi; done
fi
if [ "$PURGE" = yes ]; then
  echo "Se borraron también los chats de Estrela y su inicio de sesión. Lo de Claude Code (~/.claude) no se toca."
else
  echo "Tus chats de Estrela van con sus datos. Lo de Claude Code (~/.claude) no se toca."
fi
if command -v kwriteconfig6 >/dev/null; then  # only Plasma had it
  echo
  echo "Si una versión vieja dejó el icono de la barra de arriba, quítalo a mano: clic derecho en el panel >"
  echo "«Entrar en modo de edición», pasa el ratón por el icono de Claude y pulsa «Quitar»."
fi
