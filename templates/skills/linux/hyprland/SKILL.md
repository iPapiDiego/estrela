---
name: hyprland
description: Configurar Hyprland (atajos, reglas de ventana, monitores, apariencia) y consultar su estado con hyprctl. Úsalo cuando el usuario pida personalizar o arreglar algo del escritorio.
---

# Hyprland

## Antes de tocar nada
- Mira la versión con `hyprctl version`: la configuración cambia. 0.55 o más nuevo usa Lua (`~/.config/hypr/hyprland.lua`); antes, hyprlang (`hyprland.conf`). 0.57 ya solo admite Lua.
- Copia el archivo: `cp ~/.config/hypr/<archivo> ~/.config/hypr/<archivo>.bak-$(date +%Y%m%d-%H%M%S)`.
- Consulta la wiki de esa versión (https://wiki.hypr.land) antes de escribir reglas: su sintaxis también cambió en 0.53.

## Consultar
| Tarea | Comando |
|---|---|
| Ventanas | `hyprctl clients`, `hyprctl activewindow` |
| Monitores | `hyprctl monitors` |
| Atajos cargados | `hyprctl binds` |
| Errores de la configuración | `hyprctl configerrors` |
| Recargar | `hyprctl reload` |

Con `-j` la salida es JSON.

## Reglas
- Son ajustes del usuario: sin root.
- No edites `estrela.lua` ni `estrela.conf`: los escribe el instalador de Estrela y los reescribe al actualizar.
- `hyprctl dispatch` y `hyprctl eval` actúan sobre la sesión (pueden cerrar ventanas o salir de ella): di qué harán antes de usarlos.
