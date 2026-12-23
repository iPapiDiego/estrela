#!/bin/bash
# Remove what scripts/install/macos.sh installed: the login item, the .app, the venv and the log.
# Your data (chats, notes, preferences, skills, memory, cache) stays unless you ask. Usage: scripts/uninstall.sh [--purge-data]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd -P)"
APP="$HOME/Applications/Estrela.app"
LEGACY_APP="$HOME/Applications/Claude Panel.app"  # the name before 1.0
LABEL="io.github.claudepanel"
AGENT="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/claude-panel.log"
LSREGISTER=/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister
DATA=(
  "${XDG_STATE_HOME:-$HOME/.local/state}/claude-panel"
  "${XDG_CONFIG_HOME:-$HOME/.config}/claude-panel"
  "${XDG_CACHE_HOME:-$HOME/.cache}/claude-panel"
)

ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  ! %s\n' "$*"; }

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
    warn "No hay venv: si guardaste la key de un proveedor, sigue en el llavero (servicio «claude-panel»): bórralas en «Acceso a Llaveros»."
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
    warn "No pude borrar las keys de los proveedores del llavero (¿está bloqueado?): siguen en él (servicio «claude-panel»): bórralas en «Acceso a Llaveros»."
  fi
}

echo "== Quitando claude-panel"
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
rm -f "$AGENT"
ok "arranque automático"
for app in "$APP" "$LEGACY_APP"; do
  pkill -f "$app/Contents/MacOS/python" >/dev/null 2>&1 || true  # opened by hand
  if [ -d "$app" ]; then
    if [ "$(defaults read "$app/Contents/Info" CFBundleIdentifier 2>/dev/null)" = "$LABEL" ]; then
      # forget it in LaunchServices too, or Spotlight and Shortcuts keep offering it
      "$LSREGISTER" -u "$app" >/dev/null 2>&1 || true
      rm -rf "$app"
      ok "$app"
    else
      echo "  ! $app no es de claude-panel: no se toca."
    fi
  fi
done
if [ "$PURGE" = yes ]; then forget_keys; fi
rm -rf "$ROOT/venv"
rm -f "$LOG"
TMP="${TMPDIR:-/tmp}"
rm -f "${TMP%/}/claude-panel-$(id -u)"  # single-instance socket (system/single_instance.py)
ok "venv y registro"

if [ "$PURGE" = yes ]; then
  for dir in "${DATA[@]}"; do rm -rf "$dir"; ok "borrado $dir"; done
else
  echo "Se conservan tus datos (bórralos con --purge-data):"
  for dir in "${DATA[@]}"; do if [ -e "$dir" ]; then echo "  $dir"; fi; done
fi
if [ "$PURGE" = yes ]; then
  echo "Se borraron también los chats de Estrela. Lo de Claude Code (~/.claude) no se toca."
  echo "El inicio de sesión de Claude que hiciste en Estrela puede seguir en el llavero del sistema."
else
  echo "Tus chats de Estrela van con sus datos. Lo de Claude Code (~/.claude) no se toca."
fi
