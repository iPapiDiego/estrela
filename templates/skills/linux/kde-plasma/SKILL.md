---
name: kde-plasma
description: Cambiar la apariencia y el comportamiento de KDE Plasma 6 (tema, colores, fondo, panel, atajos, ventanas/KWin, fuentes, efectos). Úsalo cuando el usuario pida personalizar o arreglar algo del escritorio.
---

# KDE Plasma 6

## Antes de tocar nada
- Respalda el archivo: `cp ~/.config/<archivo> ~/.config/<archivo>.bak-$(date +%Y%m%d-%H%M%S)`.
- Lee el valor actual antes de cambiarlo: `kreadconfig6 --file <archivo> --group <grupo> --key <clave>`.
- Di qué vas a cambiar y cómo deshacerlo.

## Herramientas
| Tarea | Comando |
|---|---|
| Leer/escribir ajustes | `kreadconfig6` / `kwriteconfig6 --file kdeglobals --group General --key font "Inter,10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"` |
| Esquema de colores | `plasma-apply-colorscheme --list-schemes`, `plasma-apply-colorscheme BreezeDark` |
| Tema global | `plasma-apply-lookandfeel --list`, `plasma-apply-lookandfeel -a org.kde.breezedark.desktop` |
| Fondo | `plasma-apply-wallpaperimage /ruta/imagen.jpg` |
| Cursor / tema de Plasma | `plasma-apply-cursortheme`, `plasma-apply-desktoptheme` |
| Recargar KWin | `qdbus-qt6 org.kde.KWin /KWin reconfigure` (fuera de Fedora puede llamarse `qdbus6`) |
| Paneles y widgets (JS) | `qdbus-qt6 org.kde.plasmashell /PlasmaShell evaluateScript '<js>'` |
| Reiniciar plasmashell | `kquitapp6 plasmashell; kstart plasmashell &` (avisa antes: la barra parpadea) |

## Archivos útiles (`~/.config/`)
- `kdeglobals`: colores, fuentes, iconos.
- `kwinrc`: efectos, escritorios virtuales, bordes. Después: `reconfigure`.
- `kwinrulesrc`: reglas por ventana.
- `kglobalshortcutsrc`: atajos globales.
- `plasma-org.kde.plasma.desktop-appletsrc`: paneles y widgets. Mejor cambiarlo con `evaluateScript`, no a mano.
- `kscreenlockerrc`, `powerdevilrc`: bloqueo y energía.

## Reglas
- Ajustes del usuario: sin root. Solo lo de `/etc` necesita `pkexec`.
- No borres archivos de configuración: muévelos a `.bak`.
