---
name: diagnostico
description: Diagnosticar el sistema - lentitud, RAM, CPU, temperaturas, disco lleno, errores, servicios caídos, arranque lento, batería. Úsalo cuando el usuario diga que algo va lento, falla o quiera saber el estado de su PC.
---

# Diagnóstico del sistema

Empieza leyendo, sin cambiar nada. Usa `timeout` en comandos que puedan tardar y no recorras discos de red ni montajes de nube (Google Drive con rclone, etc.): son lentos. Resume en pocas líneas qué encontraste y qué recomiendas.

Para que se ejecuten sin pedir permiso, escribe cada comando en una línea y sin variables, `$(…)`, bucles ni comentarios; encadena con `|`, `;` o `&&`.

| Qué | Comando |
|---|---|
| RAM y swap | `free -h`, y por aplicación: `python3 memoria-por-app.py` (en la carpeta de esta habilidad) |
| CPU | `uptime`, `ps aux --sort=-%cpu | head -12` |
| Temperaturas | `sensors` (paquete `lm_sensors`) |
| Disco | `timeout 10 df -h -x tmpfs -x devtmpfs -x efivarfs -x fuse.rclone -x fuse.portal -x fuse.sshfs -x nfs -x nfs4 -x cifs`, `timeout 30 du -shx ~/.cache ~/.local/share/* 2>/dev/null | sort -h | tail` |
| Errores del arranque actual | `journalctl -b -p err --no-pager | tail -40` |
| Servicios caídos | `systemctl --failed`, `systemctl --user --failed` |
| Arranque lento | `systemd-analyze`, `systemd-analyze blame | head` |
| Hardware | `inxi -Fz` (si está instalado), `lspci -k`, `lsusb` |
| Batería | `upower -d` (la batería es el bloque `battery_BAT…`) |
| Salud del disco | `pkexec smartctl -a /dev/nvme0n1` (paquete `smartmontools`) |

## RAM por aplicación: cifras exactas
- Usa siempre `memoria-por-app.py` (está junto a este archivo). Llámalo con la **ruta absoluta**
  de la carpeta de esta habilidad: `cd /ruta/absoluta/diagnostico && python3 memoria-por-app.py`.
  Así se ejecuta sin pedir permiso; con una ruta relativa la app le pregunta al usuario.
  Da la **RAM real (PSS)** de cada app sumando todos sus procesos.
- **No sumes la columna RSS de `ps`** ni digas "aproximado" o "inflado": RSS cuenta varias
  veces las bibliotecas compartidas (Chrome o Steam salen hasta 2-3 veces más grandes).
- Da las cifras tal cual salen (p. ej. "Chrome: 951 MB"). Si el total no cuadra con `free -h`
  ("used"), dilo.
- Estrela (esta ventana) y Claude Code en la terminal salen por separado.

## Limpieza segura (pide confirmación)
- Caché de paquetes: `pkexec dnf clean all` (Fedora), `pkexec apt clean` (Debian y Ubuntu), `pkexec pacman -Sc` (Arch) o `pkexec zypper clean` (openSUSE).
- Logs viejos: `pkexec journalctl --vacuum-time=2weeks`.
- Flatpaks sin usar: `flatpak uninstall --unused -y`.
- Nunca borres en `~` sin mostrar antes qué y cuánto.
