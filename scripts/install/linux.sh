#!/usr/bin/env bash
# Install Estrela (the Claude chat window) on Linux: Fedora, Debian/Ubuntu, Arch, openSUSE and derivatives, on KDE
# Plasma, GNOME, Hyprland or another desktop. Run it through scripts/install.sh, which detects the system. It never
# runs sudo or a package manager: it says which command installs what is missing.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/../.." && pwd)"
SESSION="${XDG_STATE_HOME:-$HOME/.local/state}/claude-panel/session"
APPS_DIR="$HOME/.local/share/applications"
ICONS_DIR="$HOME/.local/share/icons/custom"
DESKTOP="$APPS_DIR/claude-panel.desktop"

ok()   { printf '  \e[32m✓\e[0m %s\n' "$*"; }
fail() { printf '  \e[31m✗\e[0m %s\n' "$*"; }
warn() { printf '  \e[33m!\e[0m %s\n' "$*"; }

# shellcheck source=scripts/dispatch.sh
. "$ROOT/scripts/dispatch.sh"
# CLAUDE_PANEL_OS_RELEASE is only for the tests.
RELEASE=${CLAUDE_PANEL_OS_RELEASE:-/etc/os-release}
FAMILY=$(linux_family "$RELEASE")
DISTRO_ID=""
DISTRO_VERSION=""
if [ -r "$RELEASE" ]; then
  # shellcheck source=/dev/null
  DISTRO_ID=$(ID=""; . "$RELEASE"; echo "$ID")
  # shellcheck source=/dev/null
  DISTRO_VERSION=$(VERSION_ID=""; . "$RELEASE"; echo "$VERSION_ID")
fi
DE=$(linux_desktop)  # kde, gnome, hyprland or other
ATOMIC=no  # Silverblue, Kinoite, Bazzite…: /usr is read-only and packages are layered with rpm-ostree
if [ "$FAMILY" = fedora ] && [ -e /run/ostree-booted ]; then ATOMIC=yes; fi

# Arch, openSUSE and Debian name it qdbus6, and Ubuntu 24.04 only ships it by path: the same calls, with that one.
if ! command -v qdbus-qt6 >/dev/null 2>&1; then
  if command -v qdbus6 >/dev/null 2>&1; then
    qdbus-qt6() { qdbus6 "$@"; }
  elif [ -x /usr/lib/qt6/bin/qdbus ]; then
    qdbus-qt6() { /usr/lib/qt6/bin/qdbus "$@"; }
  fi
fi

package() {  # $1 = program: the name of its package in this family
  case "$1:$FAMILY" in
    qdbus:debian) echo qdbus-qt6 ;;
    qdbus:arch) echo qt6-tools ;;
    qdbus:suse) echo qt6-tools-qdbus ;;
    qdbus:*) echo qt6-qttools ;;
    spectacle:debian) echo kde-spectacle ;;
    *) echo "$1" ;;
  esac
}

install_command() {  # $@ = packages: the command to show, never to run
  if [ "$ATOMIC" = yes ]; then echo "rpm-ostree install $*"; return; fi
  case "$FAMILY" in
    fedora) echo "sudo dnf install $*" ;;
    debian) echo "sudo apt install $*" ;;
    arch) echo "sudo pacman -S --needed $*" ;;
    suse) echo "sudo zypper install $*" ;;
    *) echo "con el gestor de paquetes de tu sistema, instala: $*" ;;
  esac
}

# Whether the repository of this distro has a ydotool that Estrela can use (1.0 or newer) without extra steps.
ydotool_packaged() {
  case "$FAMILY:$DISTRO_ID" in
    fedora:* | arch:*) return 0 ;;
    suse:*leap*) return 1 ;;
    suse:*) return 0 ;;
    debian:ubuntu) [ "${DISTRO_VERSION%%.*}" -ge 26 ] 2>/dev/null ;;
    debian:debian) [ -z "$DISTRO_VERSION" ] || [ "$DISTRO_VERSION" -ge 14 ] 2>/dev/null ;;
    *) return 1 ;;
  esac
}

echo "== Revisando requisitos"
missing=()
# Fedora has PySide6 as a package; everywhere else (and on an atomic Fedora without it) it comes from PyPI.
SYSTEM_QT=no
if [ "$FAMILY" = fedora ] && python3 -c 'import PySide6' 2>/dev/null; then SYSTEM_QT=yes; fi
if [ "$SYSTEM_QT" = yes ]; then ok "PySide6"
else ok "PySide6: se instala desde PyPI en el venv"; fi
if [ "$DE" = kde ]; then
  command -v qdbus-qt6 >/dev/null && ok "qdbus-qt6" || missing+=("$(package qdbus)")
  command -v spectacle >/dev/null && ok "spectacle" || missing+=("$(package spectacle)")
  # without it the script would stop half way, at the shortcut and the window rule
  if ! command -v kwriteconfig6 >/dev/null; then
    fail "Falta kwriteconfig6 (KConfig, de KDE Frameworks 6): instálalo con el gestor de tu distro y vuelve a correr este script."
    exit 1
  fi
fi
UV=$(command -v uv || echo "$HOME/.local/bin/uv")
uv_by_hand=no
if [ -x "$UV" ]; then ok "uv"
elif [ "$ATOMIC" = no ] && { [ "$FAMILY" = fedora ] || [ "$FAMILY" = arch ]; }; then missing+=(uv)
else uv_by_hand=yes; fi  # not in the repositories of every distro: its own installer, in the home folder
if [ ${#missing[@]} -gt 0 ] || [ "$uv_by_hand" = yes ]; then
  fail "Faltan paquetes. Instálalos y vuelve a correr este script:"
  if [ ${#missing[@]} -gt 0 ]; then
    echo "      $(install_command "${missing[@]}")"
    if [ "$ATOMIC" = yes ]; then echo "      y reinicia el equipo."; fi
  fi
  if [ "$uv_by_hand" = yes ]; then
    echo "      uv (sin root): curl -LsSf https://astral.sh/uv/install.sh | sh"
  fi
  exit 1
fi
if command -v claude >/dev/null; then ok "Claude Code ($(command -v claude))"
else
  fail "No está Claude Code. Instálalo (la sesión se inicia después, dentro de Estrela):"
  echo "      curl -fsSL https://claude.ai/install.sh | bash"
  exit 1
fi

# Optional: captures on Hyprland, and typing and pressing keys in other apps. They do not stop the install.
if [ "$DE" = hyprland ]; then
  shots=()
  command -v grim >/dev/null || shots+=(grim)
  command -v slurp >/dev/null || shots+=(slurp)
  if [ ${#shots[@]} -gt 0 ]; then
    warn "Sin ${shots[*]} Estrela no puede capturar la pantalla en Hyprland:"
    echo "      $(install_command "${shots[@]}")"
  fi
fi
optional=()
no_ydotool=no
if command -v ydotool >/dev/null; then ok "ydotool (escribir en otras apps)"
elif ydotool_packaged; then optional+=(ydotool)
else no_ydotool=yes; fi
command -v wl-copy >/dev/null && command -v wl-paste >/dev/null && ok "wl-clipboard" || optional+=(wl-clipboard)
if [ ${#optional[@]} -gt 0 ]; then
  warn "Opcional, para que Estrela escriba en otras apps: faltan ${optional[*]}."
  # Ajustes → Activar installs them, except on an atomic system
  if [ "$ATOMIC" = yes ]; then echo "      $(install_command "${optional[@]}")   (y reinicia)"
  else echo "      $(install_command "${optional[@]}")   (o Ajustes → Ver y actuar → Activar, que los instala)"; fi
fi
if [ "$no_ydotool" = yes ]; then
  case "$FAMILY:$DISTRO_ID:$DISTRO_VERSION" in
    debian:debian:13*)
      warn "ydotool 1.0 solo está en trixie-backports. Para escribir en otras apps, con los backports activados:"
      echo "      sudo apt install -t trixie-backports ydotool" ;;
    suse:*)
      warn "openSUSE Leap no trae ydotool: Estrela no podrá escribir en otras apps. Lo demás funciona." ;;
    *)
      warn "Para escribir en otras apps hace falta ydotool 1.0 o más nuevo, y puede que tu versión no lo traiga (las 0.1.x no sirven). Lo demás funciona." ;;
  esac
fi

echo "== Entorno de Python (venv)"
if [ "$SYSTEM_QT" = yes ]; then
  [ -d "$ROOT/venv" ] || "$UV" venv --system-site-packages --quiet "$ROOT/venv"
  "$UV" pip install --quiet --python "$ROOT/venv/bin/python" -e "$ROOT"
else
  # a Python that PySide6 of PyPI has wheels for; uv downloads one if the system has none
  [ -d "$ROOT/venv" ] || "$UV" venv --python '>=3.12,<3.15' --quiet "$ROOT/venv"
  "$UV" pip install --quiet --python "$ROOT/venv/bin/python" -e "$ROOT" pyside6
fi
ok "venv listo"
# Qt from PyPI uses some libraries of the system, which not every install has: say which are missing.
library_package() {  # $1 = library
  case "$1:$FAMILY" in
    libxcb-cursor.so.0:debian | libxcb-cursor.so.0:suse) echo libxcb-cursor0 ;;
    libxcb-cursor.so.0:*) echo xcb-util-cursor ;;
    libxkbcommon.so.0:debian | libxkbcommon.so.0:suse) echo libxkbcommon0 ;;
    libxkbcommon.so.0:*) echo libxkbcommon ;;
    libxkbcommon-x11.so.0:debian | libxkbcommon-x11.so.0:suse) echo libxkbcommon-x11-0 ;;
    libxkbcommon-x11.so.0:*) echo libxkbcommon-x11 ;;
    libEGL.so.1:debian) echo libegl1 ;;
    libEGL.so.1:fedora) echo libglvnd-egl ;;
    libGL.so.1:debian) echo libgl1 ;;
    libGL.so.1:fedora) echo libglvnd-glx ;;
    *) echo libglvnd ;;
  esac
}
if [ "$SYSTEM_QT" = no ] && [ -n "$FAMILY" ]; then
  LIBRARIES=$("$(command -v ldconfig || echo /sbin/ldconfig)" -p 2>/dev/null) || true
  libs=()
  if [ -n "$LIBRARIES" ]; then
    for so in libxcb-cursor.so.0 libxkbcommon.so.0 libxkbcommon-x11.so.0 libEGL.so.1 libGL.so.1; do
      case "$LIBRARIES" in *"$so"*) ;; *) libs+=("$(library_package "$so")") ;; esac
    done
  fi
  if [ ${#libs[@]} -gt 0 ]; then
    warn "Faltan librerías del sistema que Qt necesita para abrir la ventana:"
    echo "      $(install_command "${libs[@]}")"
  fi
fi
# The SDK ships its own copy of the claude CLI (~400 MB). The app always uses the
# installed CLI (config.CLAUDE_BIN), so the bundled copy is never run: remove it.
BUNDLED=$("$ROOT/venv/bin/python" -c 'import claude_agent_sdk, pathlib; print(pathlib.Path(claude_agent_sdk.__file__).parent / "_bundled")')
if [ -d "$BUNDLED" ]; then
  rm -rf "$BUNDLED"
  ok "copia sin usar del CLI borrada (~400 MB)"
fi

# The API keys of the providers (DeepSeek…) are kept only in the system keychain. The venv gets the `keyring`
# package from pip (pyproject.toml), so python3-keyring is not needed; this only says whether a keychain exists.
if "$ROOT/venv/bin/python" -c 'from claude_panel.system import secrets; raise SystemExit(0 if secrets.available() else 1)' 2>/dev/null; then
  ok "llavero del sistema (para las keys de otros proveedores)"
else
  case "$DE" in
    kde) KEYCHAIN="KWallet o Secret Service" ;;
    *) KEYCHAIN="Secret Service: gnome-keyring, por ejemplo" ;;
  esac
  warn "Sin llavero del sistema ($KEYCHAIN): no podrás guardar keys de otros proveedores. Claude por suscripción no lo necesita."
fi

echo "== Datos de la versión anterior"
OLD="$ROOT/sesion"
if [ -d "$OLD" ] && [ ! -d "$SESSION" ]; then
  mkdir -p "$(dirname "$SESSION")"
  mv "$OLD" "$SESSION"
  esc() { printf '%s' "$1" | sed 's|[/.]|-|g'; }
  P="$HOME/.claude/projects"
  [ -d "$P/$(esc "$OLD")" ] && [ ! -d "$P/$(esc "$SESSION")" ] && mv "$P/$(esc "$OLD")" "$P/$(esc "$SESSION")"
  ok "sesión e historial movidos a $SESSION"
else ok "nada que mover"; fi
if [ -f "$ROOT/prefs.json" ]; then
  mkdir -p "${XDG_CONFIG_HOME:-$HOME/.config}/claude-panel"
  mv -n "$ROOT/prefs.json" "${XDG_CONFIG_HOME:-$HOME/.config}/claude-panel/prefs.json"
fi

echo "== Notas para Claude ($SESSION/CLAUDE.md)"
USER_NAME=$(getent passwd "${USER:-$(id -un)}" | cut -d: -f5 | cut -d, -f1 | awk '{print $1}') || true
USER_NAME=${USER_NAME:-${USER:-$(id -un)}}
if ((BASH_VERSINFO[0] >= 4)); then USER_NAME="${USER_NAME,,}"; USER_NAME="${USER_NAME^}"; fi
OS_NAME=$(. /etc/os-release && echo "$PRETTY_NAME")
# some processors (ARM) say no model name
CPU=$(grep -m1 'model name' /proc/cpuinfo | cut -d: -f2 | sed 's/^ *//') || true
CPU=${CPU:-desconocida}
# no lspci, or no card in it, must not stop the install (pipefail)
GPU=$(lspci 2>/dev/null | grep -Ei 'vga|3d controller' | sed 's/.*: //' | paste -sd ';' -) || true
GPU=${GPU:-desconocida}
RAM=$(awk '/MemTotal/ {printf "%.0f GB", $2/1048576}' /proc/meminfo)
case "${DE:-}" in
  kde) DESKTOP_NAME="KDE Plasma 6" ;;
  gnome) DESKTOP_NAME="GNOME" ;;
  hyprland) DESKTOP_NAME="Hyprland" ;;
  *) DESKTOP_NAME=${XDG_CURRENT_DESKTOP:-escritorio no reconocido} ;;
esac
SYSTEM="$OS_NAME, $DESKTOP_NAME (${XDG_SESSION_TYPE:-wayland}), CPU $CPU, GPU $GPU, RAM $RAM."
mkdir -p "$SESSION"
# v0.4 notes said "no sudo": replace them (backup kept) so Claude knows about pkexec.
if [ -f "$SESSION/CLAUDE.md" ] && grep -q "No puedes usar sudo" "$SESSION/CLAUDE.md"; then
  mv "$SESSION/CLAUDE.md" "$SESSION/CLAUDE.md.bak-$(date +%Y%m%d-%H%M%S)"
  ok "notas viejas respaldadas (ahora usa pkexec)"
fi
# {SESSION} in the template is the absolute session folder: with it the RAM script runs without asking.
SESSION_SED=$(printf '%s' "$SESSION" | sed 's/[&|\\]/\\&/g')
if [ ! -f "$SESSION/CLAUDE.md" ]; then
  SYSTEM_SED=${SYSTEM//&/\\&}; SYSTEM_SED=${SYSTEM_SED//|/\\|}
  case "${DE:-}" in
    kde) HOW="el icono"; WHERE=" en la barra superior de Plasma (o Meta+C)"; POLKIT="KDE"; SKILLS_OF="KDE Plasma, " ;;
    gnome) HOW="el lanzador"; WHERE=" (o con Super+C; si estaba ocupado, Super+Shift+C)"; POLKIT="GNOME"; SKILLS_OF="GNOME, " ;;
    hyprland) HOW="el lanzador"; WHERE=" (o con Super+C; si estaba ocupado, Super+Shift+C)"; POLKIT="El sistema"; SKILLS_OF="Hyprland, " ;;
    *) HOW="el lanzador"; WHERE=""; POLKIT="El sistema"; SKILLS_OF="" ;;
  esac
  case "${FAMILY:-}" in
    fedora) SKILLS_OF+="paquetes de Fedora, " ;;
    debian) SKILLS_OF+="paquetes de Debian y Ubuntu, " ;;
    arch) SKILLS_OF+="paquetes de Arch, " ;;
    suse) SKILLS_OF+="paquetes de openSUSE, " ;;
  esac
  sed -e "s|{NAME}|$USER_NAME|g" -e "s|{SYSTEM}|$SYSTEM_SED|" -e "s|{SESSION}|$SESSION_SED|g" \
    -e "s|{HOW}|$HOW|" -e "s|{WHERE}|$WHERE|" -e "s|{POLKIT}|$POLKIT|" -e "s|{SKILLS}|$SKILLS_OF|" \
    "$ROOT/templates/session-CLAUDE.linux.md" > "$SESSION/CLAUDE.md"
  ok "creado"
else ok "ya existía, no se toca"; fi
# Older notes run the RAM script by a relative path, which asks for permission: fix that command only.
if grep -qF 'python3 .claude/skills/diagnostico/memoria-por-app.py' "$SESSION/CLAUDE.md"; then
  sed -i.bak-ram "s|python3 \.claude/skills/diagnostico/memoria-por-app\.py|cd '$SESSION_SED/.claude/skills/diagnostico' \&\& python3 memoria-por-app.py|g" "$SESSION/CLAUDE.md"
  ok "orden de RAM actualizada en las notas (copia en CLAUDE.md.bak-ram)"
fi
# Rules added after v0.4: append them to existing notes (once).
if ! grep -q "memoria-por-app" "$SESSION/CLAUDE.md"; then
  grep "memoria-por-app" "$ROOT/templates/session-CLAUDE.linux.md" | sed "s|{SESSION}|$SESSION_SED|g" >> "$SESSION/CLAUDE.md"
  ok "regla de RAM exacta agregada a las notas"
fi

echo "== Habilidades (skills) y root"
# Same function the app uses on every start: a skills folder of your own is never touched.
SKILLS=$("$ROOT/venv/bin/python" - "$SESSION" "$DE" "$FAMILY" <<'EOF'
import sys
from pathlib import Path

from claude_panel.config import PLATFORM, SKILLS_DIR
from claude_panel.core.workspace import link_skills

linked = link_skills(Path(sys.argv[1]), SKILLS_DIR, PLATFORM, tags=sys.argv[2:])
print("own" if linked is None else len(linked))
EOF
)
if [ "$SKILLS" = own ]; then ok "ya tienes tu propia carpeta de skills, no se toca"
else ok "$SKILLS skills enlazados"; fi
case "$DE" in
  kde)
    if command -v pkexec >/dev/null && pgrep -f polkit-kde-authentication-agent >/dev/null; then
      ok "pkexec + ventana de contraseña de KDE"
    elif [ "$FAMILY" = fedora ]; then
      fail "Sin pkexec o sin el agente de polkit de KDE: Estrela no podrá pedir root (sudo dnf install polkit-kde)"
    else
      fail "Sin pkexec o sin el agente de polkit de KDE: Estrela no podrá pedir root."
    fi ;;
  gnome)  # the agent is part of GNOME Shell
    if command -v pkexec >/dev/null; then ok "pkexec + ventana de contraseña de GNOME"
    else fail "Sin pkexec: Estrela no podrá pedir root."; fi ;;
  *)
    if command -v pkexec >/dev/null && pgrep -f 'polkit.*agent|polkit-gnome|lxqt-policykit|lxpolkit' >/dev/null; then
      ok "pkexec + agente de polkit"
    else
      fail "Sin pkexec o sin un agente de polkit en marcha (hyprpolkitagent, lxqt-policykit, mate-polkit…): Estrela no podrá pedir root."
    fi ;;
esac

if [ "$DE" = kde ]; then echo "== Icono y lanzador (Meta+C)"
else echo "== Icono y lanzador"; fi
mkdir -p "$APPS_DIR" "$ICONS_DIR"
cp "$ROOT/assets/claude-chat.svg" "$ROOT/assets/estrela-icon.svg" "$ICONS_DIR/"
rm -f "$ICONS_DIR/claude-panel-icon.svg"  # the icon before the rename
chmod +x "$ROOT/scripts/toggle.sh"
# The Desktop Entry Exec quoting is the same as the login entry's (a repository path may have spaces).
TOGGLE=$("$ROOT/venv/bin/python" -c 'import sys; from claude_panel.system.login_item import quote_exec; print(quote_exec(sys.argv[1]))' "$ROOT/scripts/toggle.sh")
KDE_SHORTCUT=""
if [ "$DE" = kde ]; then KDE_SHORTCUT=$'\nX-KDE-Shortcuts=Meta+C'; fi
cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=Estrela
Comment=Estrela, tu asistente de escritorio (abrir/ocultar)
Exec=$TOGGLE
Icon=$ICONS_DIR/estrela-icon.svg
Terminal=false
Categories=Utility;
StartupNotify=false$KDE_SHORTCUT
Actions=new-chat;settings;quit;

[Desktop Action new-chat]
Name=Nuevo chat
Icon=list-add
Exec=$TOGGLE new-chat

[Desktop Action settings]
Name=Ajustes
Icon=configure
Exec=$TOGGLE settings

[Desktop Action quit]
Name=Cerrar Estrela
Icon=application-exit
Exec=$TOGGLE quit
EOF
if [ "$DE" = kde ]; then
  kwriteconfig6 --file kglobalshortcutsrc --group services --group claude-panel.desktop --key _launch "Meta+C"
fi
# «Abrir al iniciar sesión» is the user's to tick (Ajustes): this never creates it, only points an existing one here.
if [ -n "$("$ROOT/venv/bin/python" -c 'from claude_panel.system import login_item; print(login_item.refresh())' 2>/dev/null || true)" ]; then
  ok "inicio automático: ruta actualizada (sigue como estaba)"
fi
if [ "$DE" = kde ]; then kbuildsycoca6 >/dev/null 2>&1 || true; fi
ok "lanzador instalado"

# Outside KDE there is nothing of KWin nor of Plasma to set up: this is the end.
if [ "$DE" != kde ]; then
  case "$DE" in
    gnome)
      echo "== GNOME (extensión y atajo)"
      "$ROOT/venv/bin/python" "$ROOT/scripts/linux_desktop.py" gnome-install "$ROOT"
      echo "  El icono de la bandeja solo se ve con una extensión AppIndicator; sin ella, abre Estrela con el atajo o el lanzador." ;;
    hyprland)
      echo "== Hyprland (regla de ventana y atajo)"
      "$ROOT/venv/bin/python" "$ROOT/scripts/linux_desktop.py" hypr-install "$ROOT" ;;
  esac
  echo
  echo "Listo. Abre «Estrela» desde el lanzador de aplicaciones."
  if [ "$DE" = other ]; then
    echo "Para un atajo de teclado, créalo en tu escritorio con la orden: $TOGGLE"
  fi
  exit 0
fi

echo "== Regla de ventana de KWin (encima, sin barra de tareas)"
# KWin 6 only reads the rules listed in General/rules (with their number in count).
KWINRULES="${XDG_CONFIG_HOME:-$HOME/.config}/kwinrulesrc"
general() { kreadconfig6 --file kwinrulesrc --group General --key "$1"; }
set_general() { kwriteconfig6 --file kwinrulesrc --group General --key "$1" "$2"; }
rule_key() { kreadconfig6 --file kwinrulesrc --group "$1" --key "$2"; }
set_rule_key() { kwriteconfig6 --file kwinrulesrc --group "$1" --key "$2" "$3"; }
# Every window of the app has the same class (claude-panel) and on Wayland nothing else tells them apart: the exact
# title keeps the rule to the main window, off its dialogs. It is the one the app sets (system/bundle.py: APP_NAME).
TITLE="Estrela"
DESCRIPTION="Ventanita $TITLE (chat)"
OLD_TITLE="Claude"  # the title of the window up to 1.0, and the description of the rule written for it
OLD_DESCRIPTION="Ventanita Claude (chat)"
IDS=""
if [ -f "$KWINRULES" ]; then
  IDS=$(awk '/^\[.*\]$/ { group = substr($0, 2, length($0) - 2); next }
             $0 == "wmclass=claude-panel" && group != "General" { print group }' "$KWINRULES")
fi
LIST=$(general rules)
if [ -z "$LIST" ]; then  # an old file has only count: its rules are the groups 1, 2…
  COUNT=$(general count)
  for ((i = 1; i <= ${COUNT:-0}; i++)); do LIST="${LIST:+$LIST,}$i"; done
fi
# Plasma 6.8 keeps the list in Order: KWin reads it when there is no rules/count, and rewrites Order from
# what it read. So Order is the list KWin reads only when the old keys are gone, and the list written
# back must keep every rule of both (a rule left out is deleted).
ORDER=$(general Order)
READ_LIST="$LIST"
[ -z "$LIST" ] && READ_LIST="$ORDER"
IFS=, read -ra ORDERED <<< "$ORDER"
# bash 3.2 (macOS runs the tests of this script) fails with `set -u` on an empty array: hence the `+`
for id in ${ORDERED[@]+"${ORDERED[@]}"}; do
  case ",$LIST," in *",$id,"*) ;; *) LIST="${LIST:+$LIST,}$id" ;; esac
done
UNLISTED=""  # our rules that KWin is not reading
for id in $IDS; do
  case ",$READ_LIST," in *",$id,"*) ;; *) UNLISTED="$UNLISTED $id" ;; esac
done
# Our rules still written for the old title. Only ours (our description): the user's own rules are left alone.
STALE=""
for id in $IDS; do
  case "$(rule_key "$id" Description)" in
    "$OLD_DESCRIPTION") STALE="$STALE $id" ;;
    "$DESCRIPTION") if [ "$(rule_key "$id" title)" = "$OLD_TITLE" ]; then STALE="$STALE $id"; fi ;;
  esac
done
if [ -n "$IDS" ] && [ -z "$UNLISTED$STALE" ]; then
  ok "ya existía"
else
  [ -f "$KWINRULES" ] && cp "$KWINRULES" "$KWINRULES.bak-claude"
  if [ -z "$IDS" ]; then
    UNLISTED=$(cat /proc/sys/kernel/random/uuid)
    rule() { set_rule_key "$UNLISTED" "$1" "$2"; }
    rule Description "$DESCRIPTION"
    rule wmclass claude-panel; rule wmclassmatch 1
    rule title "$TITLE"; rule titlematch 1
    rule above true; rule aboverule 3
    rule skiptaskbar true; rule skiptaskbarrule 2
    rule skippager true; rule skippagerrule 2
    DONE="regla creada"
  else
    for id in $STALE; do  # a title the user wrote is kept
      if [ "$(rule_key "$id" title)" = "$OLD_TITLE" ]; then set_rule_key "$id" title "$TITLE"; fi
      set_rule_key "$id" Description "$DESCRIPTION"
    done
    DONE="regla actualizada al nombre nuevo"
    if [ -n "$UNLISTED" ]; then DONE="regla reparada: KWin no la estaba leyendo"; fi
  fi
  if [ -n "$UNLISTED" ]; then  # the lists are only rewritten to add a rule to them
    for id in $UNLISTED; do
      case ",$LIST," in *",$id,"*) ;; *) LIST="${LIST:+$LIST,}$id" ;; esac
    done
    set_general rules "$LIST"
    if [ -n "$ORDER" ]; then set_general Order "$LIST"; fi
    COMMAS=${LIST//[^,]/}
    set_general count "$((${#COMMAS} + 1))"
  fi
  qdbus-qt6 org.kde.KWin /KWin reconfigure >/dev/null 2>&1 || true
  ok "$DONE"
fi

echo "== Icono en la bandeja del sistema"
# While the app runs, its icon is in the system tray (click: open / hide; right click: menu), as in
# the macOS menu bar. Older versions put a launcher in the top bar: take it out, with its copies.
REMOVED=$(qdbus-qt6 org.kde.plasmashell /PlasmaShell org.kde.PlasmaShell.evaluateScript "
  var n = 0;
  panels().forEach(function (p) {
    p.widgets('org.kde.plasma.icon').forEach(function (w) {
      w.currentConfigGroup = ['General'];
      var where = String(w.readConfig('localPath', '')) + String(w.readConfig('url', ''));
      if (where.indexOf('claude-panel') >= 0) { w.remove(); n++; }
    });
  });
  print(n);
" 2>/dev/null || true)
rm -f "$HOME/.local/share/plasma_icons"/claude-panel*.desktop
if [ -n "$REMOVED" ] && [ "$REMOVED" != 0 ]; then
  ok "lanzador viejo quitado de la barra de arriba; el icono sale en la bandeja mientras Estrela está abierta"
else
  ok "el icono sale en la bandeja mientras Estrela está abierta"
fi

echo
echo "Listo. Abre con Meta+C (o «Estrela» en el menú de aplicaciones)."
echo "Si Meta+C no responde, cierra sesión y vuelve a entrar."
