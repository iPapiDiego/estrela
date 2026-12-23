---
name: gnome
description: Cambiar la apariencia y el comportamiento de GNOME (tema claro u oscuro, fondo, fuentes, atajos, extensiones). Úsalo cuando el usuario pida personalizar o arreglar algo del escritorio.
---

# GNOME

## Antes de tocar nada
- Lee el valor actual y apúntalo para deshacer: `gsettings get <esquema> <clave>`.
- Di qué vas a cambiar y cómo deshacerlo (`gsettings set` con el valor anterior, o `gsettings reset <esquema> <clave>`).

## Herramientas
| Tarea | Comando |
|---|---|
| Buscar un ajuste | `gsettings list-schemas`, `gsettings list-recursively <esquema>` |
| Tema oscuro | `gsettings set org.gnome.desktop.interface color-scheme 'prefer-dark'` (claro: `'default'`) |
| Fondo | `gsettings set org.gnome.desktop.background picture-uri 'file:///ruta/imagen.jpg'` (y `picture-uri-dark`) |
| Fuente | `gsettings set org.gnome.desktop.interface font-name 'Cantarell 11'` |
| Extensiones | `gnome-extensions list`, `gnome-extensions info <uuid>`, `gnome-extensions enable <uuid>` / `disable <uuid>` |

## Reglas
- Son ajustes del usuario: sin root.
- No toques la extensión `estrela@claudepanel.github.io` salvo que el usuario quiera quitarla: sin ella Estrela no puede colocar su ventana.
- En Wayland una extensión recién instalada no se carga hasta cerrar sesión y volver a entrar.
- No uses `dconf reset -f`: borra ramas enteras de ajustes.
