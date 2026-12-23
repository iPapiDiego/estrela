---
name: debian-paquetes
description: Instalar, quitar, buscar y actualizar programas en Debian, Ubuntu y derivadas con apt y Flatpak. Úsalo cuando el usuario pida instalar una app, actualizar el sistema o le falte un programa.
---

# Paquetes en Debian y Ubuntu

Root solo con `pkexec` (el sistema muestra la ventana de contraseña). Nunca `sudo`, nunca pidas la contraseña en el chat.

## Buscar antes de instalar
- `apt search <palabra>`, `apt show <paquete>`, `apt list --installed`.
- `flatpak search <app>` (si Flatpak está instalado).

## Comandos
| Tarea | Comando |
|---|---|
| Refrescar la lista | `pkexec apt update` |
| Instalar | `pkexec apt install -y <paquete>` |
| Quitar | `pkexec apt remove <paquete>` (antes muestra qué se quitará: `apt-get remove --simulate <paquete>`) |
| Actualizar todo | `pkexec apt update` y después `pkexec apt upgrade -y` |
| Flatpak (sin root) | `flatpak install --user -y flathub <id>`, `flatpak update --user -y` |

## Reglas
- No añadas repositorios ni PPA sin que el usuario lo pida, y nunca de origen dudoso ni sin firma.
- Antes de `remove`, `autoremove` o `full-upgrade`, muestra qué paquetes se van a quitar.
