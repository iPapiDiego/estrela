#!/bin/bash
# Install Estrela (the Claude chat window) on macOS (menu bar icon). No sudo, and it installs no tools
# by itself: it says what is missing. Run it again to update. Works with the bash 3.2 of macOS.
# Usage: scripts/install.sh [--no-autostart | --autostart]   (it detects the system and runs this)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd -P)"
SESSION="${XDG_STATE_HOME:-$HOME/.local/state}/claude-panel/session"
APP="$HOME/Applications/Estrela.app"
LEGACY_APP="$HOME/Applications/Claude Panel.app"  # the name before 1.0: mac_setup.py removes it if it is ours
LABEL="io.github.claudepanel"
AGENT="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/claude-panel.log"

ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
fail() { printf '  \033[31m✗\033[0m %s\n' "$*"; }
usage() {
  echo "Uso: scripts/install.sh [--no-autostart | --autostart]"
  echo "  --no-autostart  no abrir la app al iniciar sesión (se recuerda al actualizar)"
  echo "  --autostart     volver a abrirla al iniciar sesión"
}
# Also look where the installers put things, in case this shell's PATH does not have them.
find_tool() {
  command -v "$1" 2>/dev/null && return 0
  for dir in "$HOME/.local/bin" /opt/homebrew/bin /usr/local/bin; do
    if [ -x "$dir/$1" ]; then echo "$dir/$1"; return 0; fi
  done
  return 1
}

AUTOSTART=""
for arg in "$@"; do
  case "$arg" in
    --no-autostart) AUTOSTART=no ;;
    --autostart) AUTOSTART=yes ;;
    -h|--help) usage; exit 0 ;;
    *) fail "Opción desconocida: $arg"; usage; exit 2 ;;
  esac
done
if [ -z "$AUTOSTART" ]; then  # an update keeps what was chosen
  if { [ -d "$APP" ] || [ -d "$LEGACY_APP" ]; } && [ ! -f "$AGENT" ]; then AUTOSTART=no; else AUTOSTART=yes; fi
fi

if [ "$(uname -s)" != Darwin ]; then
  fail "Este instalador es para macOS. Usa scripts/install.sh, que detecta tu sistema."
  exit 1
fi

echo "== Revisando requisitos"
missing=0
if CLAUDE=$(find_tool claude); then ok "Claude Code ($CLAUDE)"
else
  missing=1
  fail "No está Claude Code. Instálalo (la sesión se inicia después, dentro de Estrela):"
  echo "      curl -fsSL https://claude.ai/install.sh | bash"
fi
if UV=$(find_tool uv); then
  ok "uv"
  # uv's own Python: the app carries a copy of it (a Homebrew one would show up as «Python»).
  if "$UV" python find --managed-python '>=3.12' >/dev/null 2>&1; then ok "Python 3.12 o posterior (de uv)"
  else
    missing=1
    fail "No hay un Python 3.12 o posterior instalado por uv. Instálalo con:"
    echo "      $UV python install 3.12"
  fi
else
  missing=1
  fail "No está uv. Instálalo con:"
  if find_tool brew >/dev/null; then echo "      brew install uv"
  else echo "      curl -LsSf https://astral.sh/uv/install.sh | sh"; fi
fi
if [ "$missing" = 1 ]; then
  echo "  No se instaló nada. Instala lo que falta y vuelve a correr este script."
  exit 1
fi
case "$ROOT/" in
  "$HOME/Documents/"*|"$HOME/Desktop/"*|"$HOME/Downloads/"*)
    echo "  ! El repositorio está en una carpeta protegida: macOS preguntará si «Estrela»"
    echo "    puede acceder a ella. Para evitarlo, clónalo en ~/.local/share/claude-panel" ;;
esac

echo "== Entorno de Python (venv)"
VPY="$ROOT/venv/bin/python"
USABLE='import sys, sysconfig; sys.exit(sys.version_info < (3, 12) or bool(sysconfig.get_config_var("PYTHONFRAMEWORK")))'
if ! "$VPY" -c "$USABLE" >/dev/null 2>&1 \
  || grep -qs '^include-system-site-packages = true' "$ROOT/venv/pyvenv.cfg"; then
  CLEAR=""
  if [ -e "$ROOT/venv" ]; then CLEAR="--clear"; fi
  "$UV" venv --quiet --managed-python $CLEAR --python '>=3.12' "$ROOT/venv"
fi
echo "  Instalando (PySide6 pesa unos cientos de MB la primera vez)…"
"$UV" pip install --quiet --python "$VPY" -e "$ROOT"
ok "venv listo"
# keyring with its Keychain backend: without it the keys of the providers cannot be saved (system/secrets.py).
if "$VPY" -c 'import keyring; from keyring.backends import macOS' >/dev/null 2>&1; then
  ok "llavero (keyring) listo"
else
  fail "Falta keyring (o su backend de macOS) en el venv: vuelve a correr este script."
  exit 1
fi
# The SDK ships its own copy of the claude CLI (~400 MB). The app always uses the
# installed CLI (config.CLAUDE_BIN), so the bundled copy is never run: remove it.
BUNDLED=$("$VPY" -c 'import claude_agent_sdk, pathlib; print(pathlib.Path(claude_agent_sdk.__file__).parent / "_bundled")')
if [ -d "$BUNDLED" ]; then
  rm -rf "$BUNDLED"
  ok "copia sin usar del CLI borrada (~400 MB)"
fi

DOMAIN="gui/$(id -u)"
launchctl bootout "$DOMAIN/$LABEL" >/dev/null 2>&1 || true  # stop it before replacing the app

if [ "$AUTOSTART" = yes ]; then
  "$VPY" "$ROOT/scripts/install/mac_setup.py" --root "$ROOT" --app "$APP" --session "$SESSION" --agent "$AGENT" --log "$LOG"
else
  "$VPY" "$ROOT/scripts/install/mac_setup.py" --root "$ROOT" --app "$APP" --session "$SESSION"
fi

echo "== Abrir al iniciar sesión"
if [ "$AUTOSTART" = yes ]; then
  loaded=no
  for _ in 1 2 3 4 5; do  # bootout may still be finishing
    if launchctl bootstrap "$DOMAIN" "$AGENT" >/dev/null 2>&1; then loaded=yes; break; fi
    sleep 1
  done
  if [ "$loaded" = yes ]; then ok "activado: la app ya está en la barra de menús (registro en $LOG)"
  else
    fail "macOS no cargó el arranque automático. Revisa Ajustes del Sistema > General > Ítems de inicio."
  fi
else
  rm -f "$AGENT"
  ok "desactivado (para activarlo: scripts/install.sh --autostart)"
fi

echo
echo "Listo. Abre «Estrela» desde Spotlight o desde ~/Applications; su icono queda en la barra de menús."
echo "Si ya la tenías abierta, ciérrala con «Salir» y ábrela otra vez para usar la versión nueva."
echo
echo "Atajo de teclado (opcional):"
echo "  · Atajos: crea un atajo, añade la acción «Abrir app», elige Estrela y, en los"
echo "    detalles del atajo (ⓘ), pulsa «Añadir atajo de teclado»."
echo "  · Raycast: busca «Estrela», abre sus acciones y asígnale una tecla («Hotkey»)."
echo "Volver a abrir la app (o usar el atajo) alterna la ventana: la muestra o la oculta."
echo
echo "Permisos: con el primer aviso, macOS preguntará si «Estrela» puede enviar notificaciones:"
echo "pulsa «Permitir». La captura de pantalla necesita «Grabación de pantalla» en Privacidad y seguridad."
