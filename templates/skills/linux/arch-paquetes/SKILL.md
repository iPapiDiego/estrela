---
name: arch-paquetes
description: Instalar, quitar, buscar y actualizar programas en Arch Linux y derivadas con pacman y Flatpak. Úsalo cuando el usuario pida instalar una app, actualizar el sistema o le falte un programa.
---

# Paquetes en Arch

Root solo con `pkexec` (el sistema muestra la ventana de contraseña). Nunca `sudo`, nunca pidas la contraseña en el chat.

## Buscar antes de instalar
- `pacman -Ss <palabra>`, `pacman -Si <paquete>`, `pacman -Qs <palabra>` (instalados), `pacman -F <archivo>` (qué paquete lo trae; antes `pkexec pacman -Fy`).

## Comandos
| Tarea | Comando |
|---|---|
| Instalar | `pkexec pacman -S --needed --noconfirm <paquete>` |
| Quitar | `pkexec pacman -Rs --noconfirm <paquete>` (antes muestra qué se quitará: `pacman -Rs --print <paquete>`) |
| Actualizar todo | `pkexec pacman -Syu --noconfirm` |
| Flatpak (sin root) | `flatpak install --user -y flathub <id>`, `flatpak update --user -y` |

## Reglas
- Nunca `pacman -Sy <paquete>`: las actualizaciones parciales no están soportadas. Si la instalación falla por versiones viejas, actualiza todo con `-Syu`.
- Antes de actualizar todo, avisa de que conviene mirar las noticias de archlinux.org.
- El AUR no está revisado: no instales de ahí sin que el usuario lo pida y vea el PKGBUILD. No ejecutes `makepkg` como root.
