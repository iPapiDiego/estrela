# shellcheck shell=bash
# What install.sh and uninstall.sh share: detect the system and run its script.
# Sourced by them. It must work with the bash 3.2 of macOS (no ${var,,}, no readlink -f): what
# needs a newer bash lives in install/linux.sh, which only the bash of Linux ever reads.

usage() {  # $1 = install | uninstall
  echo "Uso: scripts/$1.sh [opciones]"
  if [ "$1" = install ]; then
    echo "Detecta el sistema e instala claude-panel; repítelo para actualizar."
    echo
    echo "En macOS:"
    echo "  --no-autostart  no abrir la app al iniciar sesión (se recuerda al actualizar)"
    echo "  --autostart     volver a abrirla al iniciar sesión"
  else
    echo "Detecta el sistema y desinstala claude-panel. Tus notas y preferencias se conservan."
    echo
    echo "En macOS y en Linux:"
    echo "  --purge-data    borrar también las notas, preferencias, skills, memoria y caché de claude-panel"
  fi
  echo "En Linux (Fedora, Debian, Ubuntu, Arch, openSUSE y derivadas; KDE Plasma, GNOME, Hyprland u otro):"
  echo "  --force         intentarlo aunque no se reconozca la distro"
}

check_options() {  # $1 = install | uninstall, $2 = the options of this system, rest = the user's
  local action=$1 allowed=$2 arg
  shift 2
  for arg in "$@"; do
    case " $allowed " in
      *" $arg "*) ;;
      *)
        echo "  ✗ Opción no válida en este sistema: $arg"
        usage "$action"
        exit 2 ;;
    esac
  done
}

# The distro family of an os-release file: fedora, debian, arch, suse or nothing. The ones without systemd are
# nothing too, whatever they say they are like.
linux_family() {  # $1 = os-release
  [ -r "$1" ] || return 0
  local ids
  # shellcheck source=/dev/null
  ids=" $(ID="" ID_LIKE=""; . "$1"; echo "${ID:-} ${ID_LIKE:-}") "
  case "$ids" in *" devuan "* | *" artix "* | *" alpine "* | *" nixos "*) return 0 ;; esac
  case "$ids" in
    *" fedora "*) echo fedora ;;
    *" debian "* | *" ubuntu "*) echo debian ;;
    *" arch "*) echo arch ;;
    *suse*) echo suse ;;
  esac
}

# kde, gnome, hyprland or other: the same table as system/desktop.py (detect) and toggle.sh. From a console with
# no desktop variables, an installed plasmashell still means KDE, as before.
kde_or_other() {  # Plasma 5 has none of what is used of Plasma 6 (KWin 6, kwriteconfig6): it goes as «other»
  if [ "${KDE_SESSION_VERSION:-}" = 5 ]; then echo other; else echo kde; fi
}
linux_desktop() {
  local name names=()
  IFS=: read -ra names <<< "${XDG_CURRENT_DESKTOP:-}"
  for name in ${names[@]+"${names[@]}"}; do
    case "$name" in
      [Kk][Dd][Ee]) kde_or_other; return ;;
      [Gg][Nn][Oo][Mm][Ee]) echo gnome; return ;;
      [Hh][Yy][Pp][Rr][Ll][Aa][Nn][Dd]) echo hyprland; return ;;
    esac
  done
  if [ "${KDE_FULL_SESSION:-}" = true ]; then  # a KDE that does not set XDG_CURRENT_DESKTOP
    kde_or_other
  elif [ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]; then
    echo hyprland
  elif [ -z "${XDG_CURRENT_DESKTOP:-}" ] && command -v plasmashell >/dev/null 2>&1; then
    kde_or_other
  else
    echo other
  fi
}

dispatch_linux() {  # $1 = repository, $2 = install | uninstall, rest = the user's options
  local root=$1 action=$2
  shift 2
  # CLAUDE_PANEL_OS_RELEASE is only for the tests.
  local release=${CLAUDE_PANEL_OS_RELEASE:-/etc/os-release}
  local name="Linux" family allowed="--force" arg label=""
  # shellcheck source=/dev/null
  if [ -r "$release" ]; then
    name=$(NAME=Linux VERSION_ID=""; . "$release"; echo "${NAME% Linux}${VERSION_ID:+ $VERSION_ID}")
  fi
  family=$(linux_family "$release")
  case "$(linux_desktop)" in
    kde) label="KDE Plasma" ;;
    gnome) label="GNOME" ;;
    hyprland) label="Hyprland" ;;
  esac
  echo "Sistema detectado: $name${label:+ · $label}"

  if [ "$action" = uninstall ]; then allowed="--purge-data --force"; fi
  check_options "$action" "$allowed" "$@"
  local force=no args=()
  for arg in "$@"; do
    if [ "$arg" = --force ]; then force=yes; else args+=("$arg"); fi
  done

  if [ -z "$family" ]; then
    echo "  ✗ claude-panel necesita Fedora, Debian, Ubuntu, Arch, openSUSE o una derivada, con systemd."
    echo "      · $name no se reconoce como ninguna de ellas."
    if [ "$force" = no ]; then
      echo "  No se tocó nada. Para intentarlo igualmente: scripts/$action.sh --force"
      exit 1
    fi
    echo "  ! --force: se intenta de todos modos; puede fallar."
  fi
  # ${args[@]+…}: bash 3.2 takes an empty array for an unset variable
  exec bash "$root/scripts/$action/linux.sh" ${args[@]+"${args[@]}"}
}

dispatch() {  # $1 = repository, $2 = install | uninstall, rest = the user's options
  local root=$1 action=$2 system arg allowed="--no-autostart --autostart"
  shift 2
  for arg in "$@"; do
    case "$arg" in -h|--help) usage "$action"; exit 0 ;; esac
  done
  system=$(uname -s)
  case "$system" in
    Darwin)
      echo "Sistema detectado: macOS $(sw_vers -productVersion 2>/dev/null)"
      if [ "$action" = uninstall ]; then allowed="--purge-data"; fi
      check_options "$action" "$allowed" "$@"
      exec /bin/bash "$root/scripts/$action/macos.sh" "$@" ;;
    Linux) dispatch_linux "$root" "$action" "$@" ;;
    *)
      echo "  ✗ claude-panel funciona en macOS y en Linux, no en $system. No se tocó nada."
      exit 1 ;;
  esac
}
