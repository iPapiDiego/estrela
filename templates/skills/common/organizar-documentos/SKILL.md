---
name: organizar-documentos
description: Ordenar carpetas y archivos (Descargas, Documentos, Imágenes) - clasificar por tipo o fecha, renombrar, encontrar duplicados, unir o convertir PDFs y documentos de oficina. Úsalo cuando el usuario pida organizar, limpiar, renombrar o convertir archivos.
---

# Organizar documentos

## Flujo obligatorio
1. **Mirar** (con `-xdev` para no entrar en Google Drive ni otros montajes, salvo que te los pidan): `find <carpeta> -xdev -maxdepth 2 -type f | head -200`, `du -shx`, contar por extensión:
   `find <carpeta> -xdev -type f | sed 's/.*\.//' | sort | uniq -c | sort -rn | head`.
   En macOS `find -xdev` y `du -x` sirven igual, pero **no** saltan `~/Library/CloudStorage` ni iCloud Drive (están en el mismo disco): no mires ahí.
2. **Proponer**: muestra el plan (qué carpetas, qué va a dónde, cuántos archivos) y espera el OK.
3. **Hacer**, con registro para deshacer: anota cada movimiento en
   `~/.local/state/claude-panel/movimientos-$(date +%Y%m%d-%H%M%S).tsv` (`origen<TAB>destino`).
4. **Resumir**: cuántos archivos se movieron y cómo deshacerlo.

## Reglas
- Nunca borres: manda a la papelera.
  - Linux: `gio trash <archivo>`.
  - macOS: `trash <archivo>`; si el comando no existe, con Finder:
    `osascript -e 'tell application "Finder" to delete POSIX file "/ruta/absoluta"'`.
- Nunca sobrescribas: `mv -n` y revisa nombres repetidos.
- No toques carpetas ocultas, proyectos con `.git`, ni `~/.config` y `~/.local`.
  En macOS tampoco `~/Library`, ni por dentro de apps (`.app`) o fototecas (`.photoslibrary`).
- Ignora `~/GoogleDrive` y cualquier montaje de nube o red (en macOS también `~/Library/CloudStorage` y `~/Library/Mobile Documents`), salvo que el usuario pida ordenar justo esa carpeta.

## Herramientas
La tabla es para Linux; mira abajo lo que cambia en macOS. Los nombres de paquete pueden variar entre distros.

| Tarea | Comando |
|---|---|
| Duplicados | `fdupes -r <carpeta>` (sin montajes de nube) (paquete `fdupes`) o `find … -type f -exec sha256sum {} + | sort | uniq -w64 -D` |
| Fecha de una foto | `exiftool -DateTimeOriginal <foto>` (paquete `perl-Image-ExifTool`) |
| Renombrar por fecha | patrón `AAAA-MM-DD descripción.ext` |
| Texto de un PDF | `pdftotext archivo.pdf - | head` (paquete `poppler-utils`) |
| Unir PDFs | `qpdf --empty --pages a.pdf b.pdf -- unido.pdf` |
| Word/Excel a PDF | `libreoffice --headless --convert-to pdf archivo.docx` |
| Imágenes | `magick entrada.png -resize 50% salida.jpg` (paquete `ImageMagick`) |

### En macOS
- Las herramientas se instalan con Homebrew (sin root): `brew install fdupes exiftool poppler qpdf imagemagick`; LibreOffice: `brew install --cask libreoffice`.
- Duplicados sin `fdupes` (el `uniq` de macOS no tiene `-w`):
  `find <carpeta> -xdev -type f -exec shasum -a 256 {} + | awk '{n[$1]++; l[$1]=l[$1] $0 "\n"} END {for (h in n) if (n[h]>1) printf "%s", l[h]}'`
- Word/Excel a PDF: `/Applications/LibreOffice.app/Contents/MacOS/soffice --headless --convert-to pdf archivo.docx`.
- Sin instalar nada: `sips -Z 1600 entrada.png --out salida.png` (reducir), `sips -s format jpeg entrada.png --out salida.jpg` (convertir),
  `textutil -convert txt archivo.docx -output archivo.txt` (leer un Word).

Para clasificar por contenido (facturas, contratos…), lee el texto con `pdftotext` y agrupa. Si dudas de un archivo, déjalo en una carpeta `Revisar/`.
