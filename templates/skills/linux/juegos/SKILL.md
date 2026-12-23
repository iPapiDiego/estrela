---
name: juegos
description: Ayuda con juegos en Linux - Steam, Proton, GE-Proton, prefijos, opciones de lanzamiento, MangoHud, GameMode, Lutris/Heroic, drivers y rendimiento. Úsalo cuando el usuario quiera instalar, configurar, arreglar o mejorar el rendimiento de un juego.
---

# Juegos en Linux

## Dónde está todo (Steam nativo; Flatpak entre paréntesis)
- Raíz: `~/.local/share/Steam` (`~/.var/app/com.valvesoftware.Steam/data/Steam`).
- Bibliotecas extra (otros discos): `steamapps/libraryfolders.vdf`, claves `"path"`.
- Juegos instalados: `steamapps/appmanifest_<appid>.acf` (claves `appid`, `name`, `installdir`).
  Lista rápida: `grep -h '"name"' ~/.local/share/Steam/steamapps/appmanifest_*.acf`.
- Prefijo de Proton (el "C:\" del juego): `steamapps/compatdata/<appid>/pfx`.
- Caché de shaders: `steamapps/shadercache/<appid>`.
- Protons extra: `~/.local/share/Steam/compatibilitytools.d/` (GE-Proton). Se gestionan fácil con ProtonUp-Qt (`flatpak install --user -y flathub net.davidotek.pupgui2`).

## Opciones de lanzamiento (Steam > Propiedades > Opciones de lanzamiento)
Dale al usuario la línea para pegar. No edites `localconfig.vdf` con Steam abierto.
- Rendimiento: `gamemoderun %command%` (paquete `gamemode`).
- Overlay de FPS/temperaturas: `mangohud %command%` (paquete `mangohud`).
- Log de Proton para diagnosticar: `PROTON_LOG=1 %command%`. Queda en `~/steam-<appid>.log`.
- Combinadas: `gamemoderun mangohud %command%`.
- Ejemplos de variables: `PROTON_USE_WINED3D=1` (si DXVK falla) y `DXVK_ASYNC=1` (solo en GE-Proton).

## Diagnóstico
- GPU y driver: `lspci -k | grep -A3 -E 'VGA|3D'`, `vulkaninfo --summary`, `glxinfo -B`, `nvidia-smi`.
- Error al abrir un juego: pide `PROTON_LOG=1`, lee el final del log y busca `err:`, `fixme:` repetidos o DLLs que faltan.
- Prefijo roto: proponer borrar `compatdata/<appid>`. Se pierden las partidas que no estén en la nube, así que confirma antes y respalda la carpeta.
- Dependencias de Windows: `protontricks <appid> <verbo>` (Flatpak `com.github.Matoking.protontricks`).
- Compatibilidad de un juego: usa la habilidad `protondb`.

## Otros lanzadores
- Lutris (paquete `lutris` de la distro o Flatpak `net.lutris.Lutris`): Battle.net, EA, emuladores.
- Heroic (Flatpak `com.heroicgameslauncher.hgl`): Epic, GOG, Amazon.

## Reglas
- Nunca toques archivos de partidas guardadas sin respaldo.
- Antitrampas: algunos juegos online no funcionan en Linux. Avisa en vez de buscar trucos para saltarlo.
