---
name: opensuse-paquetes
description: Instalar, quitar, buscar y actualizar programas en openSUSE (Tumbleweed y Leap) con zypper y Flatpak. Úsalo cuando el usuario pida instalar una app, actualizar el sistema o le falte un programa.
---

# Paquetes en openSUSE

Root solo con `pkexec` (el sistema muestra la ventana de contraseña). Nunca `sudo`, nunca pidas la contraseña en el chat.

## Buscar antes de instalar
- `zypper search <palabra>`, `zypper info <paquete>`, `rpm -qa | grep -i <palabra>` (instalados).

## Comandos
| Tarea | Comando |
|---|---|
| Instalar | `pkexec zypper --non-interactive install <paquete>` |
| Quitar | `pkexec zypper --non-interactive remove <paquete>` (antes muestra qué se quitará: `zypper remove --dry-run <paquete>`) |
| Actualizar Tumbleweed | `pkexec zypper dup` |
| Actualizar Leap | `pkexec zypper update` |
| Flatpak (sin root) | `flatpak install --user -y flathub <id>`, `flatpak update --user -y` |

## Reglas
- En Tumbleweed se actualiza con `dup`, no con `update`. Míralo en `/etc/os-release` antes.
- No añadas repositorios sin que el usuario lo pida y nunca aceptes claves de origen dudoso.
