# Cómo agregar una función

## Pasos

1. **Lógica pura primero** en `core/` (sin widgets). Escríbele una prueba en `tests/`.
2. **Si necesita el SDK**, añade un método público y una señal en `ClaudeBridge`. La
   corrutina va en privado (`_algo`) y se lanza con `self._submit(...)`.
3. **Widget** en `ui/components/` (o una vista en `ui/views/` si es una pantalla).
   Recibe datos y emite señales. No llama al bridge.
4. **Conectar** en `ui/window.py`.
5. **Estilo**: colores en `theme/palette.py`, fuentes y tamaños con `theme/fonts.py` (nunca pt fijos) y reglas QSS en `theme/style.py` con un
   `objectName`. Los iconos nuevos van en `theme/icons.py:PATHS` (trazo 24×24).
6. `ruff check`, `ruff format`, `pytest` (`pytest -m ""` si tocaste `scripts/`), reiniciar la app y
   tomar una captura.
7. Documentarlo en `docs/componentes.md`.

## Si depende del sistema (Linux y macOS)

1. Lo propio de cada sistema va en `system/`, `scripts/` o `templates/`, nunca en `ui/`. A `core/` se le
   pasa la plataforma como argumento (`read_remote_mounts(platform, home)`).
2. Escribe las **dos ramas**. En Linux, además, piensa en KDE, GNOME, Hyprland y «otro»: el escritorio solo se detecta en
   `system/desktop.py` y lo que dependa de él va en `system/window_backend.py` y sus backends. Lee `config.PLATFORM` al llamar, no al importar, y deja lo que se pueda en
   una función pura que reciba la plataforma (`capture.capture_command`, `notify.command`).
3. Prueba las dos en cualquier máquina:
   - `monkeypatch.setattr(config, "PLATFORM", "macos")` (y `"linux"` para ver que no cambió).
   - Programas falsos con `program()` de `tests/conftest.py`.
   - Parchea las llamadas a `system/macos.py`: en Linux no existe Objective-C.
   - Lo que necesite el sistema de verdad: `@pytest.mark.skipif(sys.platform != "darwin", …)`.
4. Sin esperas fijas: `wait_for` (espera una condición) y `settle` (para comprobar que algo *no* pasa),
   con los plazos como constantes del módulo que la prueba acorta. Si mira que un temporizador corto
   **aún no** ha disparado, que controle ella cuándo corre (`setInterval(60_000)` y `start(0)`): en el CI
   de macOS una pasada de eventos puede tardar más que el temporizador. `CLAUDE_PANEL_SLOW_TESTS=1`
   lo reproduce aquí (`scripts/ci-local.sh` lo corre). Lo que ejecute instaladores de
   verdad lleva `@pytest.mark.slow`.
5. **Pruébalo en los dos sistemas.** CI corre las pruebas en Linux y en macOS, pero no ve la ventana: en
   macOS vuelve a correr `scripts/install.sh`; en Linux reinicia la app (KDE, GNOME y Hyprland se comportan distinto). Si
   no pudiste probar alguno, dilo.
6. Si cambia qué comandos pasan sin preguntar, añade casos a `tests/test_readonly.py` para las dos
   plataformas.
7. Si el instalador pone algo nuevo, va en `scripts/install/<sistema>.sh` y su desinstalador en
   `scripts/uninstall/<sistema>.sh` lo quita. `install.sh`, `uninstall.sh` y `dispatch.sh` solo detectan el
   sistema y deben seguir funcionando con bash 3.2.

## Añadir un proveedor

Primero decide el motor (`Provider.engine`). En los dos casos la key va al llavero, nunca al entorno ni a un archivo.

### Motor `claude` (API compatible con la de Anthropic)

1. Un `Provider` en `core/providers.py` (`base_url`, `auth`, modelos y esfuerzos, modelo por defecto y pequeño, visión,
   `web_search`, `auto_mode`, avisos) y añadirlo a `PROVIDERS`.
2. Su logo en `assets/providers/<id>.svg` (y su origen en `assets/providers/README.md`); sin archivo sale el de Claude.
3. Mira `limitations` e `identity_prompt` (lo que dice que hay detrás) y el texto de privacidad (`limitations_dialog.py`).
4. Pruebas: `tests/test_providers.py`, `tests/test_bridge_providers.py` (cada proveedor tiene su caso de identidad),
   `tests/test_bridge_permissions.py` (recorre solo todos los del motor), `tests/test_key_check.py`, `tests/test_keyhelper.py` y
   `tests/test_provider_section.py`.
5. Pruébalo con una key real o di en la documentación que no se ha hecho.

### Motor `codex` (CLI de Codex)

1. Un `Provider` con `engine=CODEX_ENGINE`, en `CODEX_PROVIDERS` y, para ofrecerlo, en `PROVIDERS`.
2. Hoy el motor da por hecho que es OpenAI. Si no lo es, revisa `core/codex_config.py` (la entrada de `model_providers`),
   `identity_prompt`, el texto de privacidad, `key_check` (`GET /models` con Bearer) y los mensajes de `core/codex_bridge.py`.
3. No ablandes `config_toml`, `codex_env` ni `thread_params`. Al subir de versión de Codex, repite las pruebas reales antes de
   cambiar `MIN_VERSION` (`system/codex_cli.py`).
4. Pruebas: `tests/test_providers.py`, `tests/test_codex_config.py`, `tests/test_codex_bridge.py`,
   `tests/test_codex_permissions.py`, `tests/test_codex_auth.py`, `tests/test_window_engines.py` y `tests/test_codex_real.py`
   (lenta, se salta sin Codex).
   Esta última tiene que apuntar al servidor local en todo lo que busque el proveedor (`PROVIDERS`, `CODEX_PROVIDERS` y
   `_BY_ID`): si no, sale a la API real.
5. Si el proveedor cambia el flujo de cuenta, revisa los esquemas v2 de la CLI. Los RPC de ChatGPT viven en
   `system/codex_auth.py` y comparten cliente con el chat. Conserva la separación de `chatgpt_login` y `claude_login`,
   el seguimiento del `loginId`, el almacén `keyring` y la selección por duración de las ventanas de Codex.

### Simular vistas de ChatGPT

Con una `QApplication` y el tema de Estrela, se puede montar Ajustes, la tarjeta del chat y los medidores sin puente:

```python
from claude_panel.core.usage import FIVE_HOUR, SEVEN_DAY, Gauge, reset_text
from claude_panel.system.codex_auth import BROWSER, SIGN_IN, ChatGPTAccount, ChatGPTStatus
from claude_panel.ui.components.chatgpt_account import ChatGPTControls
from claude_panel.ui.components.provider_section import ProviderSection
from claude_panel.ui.components.usage import UsageStrip

section = ProviderSection("gpt")
section.chatgpt.show_status(ChatGPTStatus("signed_in", ChatGPTAccount("ana@example.test", "Plus")))
card = ChatGPTControls(card=True)
card.show_status(ChatGPTStatus("signed_out", message=SIGN_IN))
usage = UsageStrip()
usage.set_limits(
    {FIVE_HOUR: Gauge(42, reset_text(1900000000)), SEVEN_DAY: Gauge(16, reset_text(1900300000))},
    replace=True,
)
```

`card.show_status(ChatGPTStatus("signed_out", message=BROWSER))` muestra el error de navegador. `usage.set_limits({}, replace=True)`
deja ambas ventanas sin datos. `section.set_active("gpt-api")` y `usage.set_subscription(False)` muestran el cambio a API.
Para montar la ventana completa usa la configuración de `tests/test_window_engines.py` con `tests/fake_codex.py` y reemplaza
`QDesktopServices.openUrl` como en la prueba de ingreso.

## Ejemplo: botón «Regenerar»

1. `ClaudeBridge.regenerate()` reenvía el último texto. Guárdalo en `send()`.
2. Los botones de una respuesta no viven en `ClaudeReply`: hay una sola barra flotante, `ReplyTools`
   (`ui/components/messages.py`). Añade ahí un `icon_button("refresh", …)` que emita una señal `regenerate`, visible solo
   sobre la última respuesta.
3. Añade `"refresh"` en `PATHS`.
4. En `MainWindow`, conecta esa señal a `self.bridge.regenerate`.

## Ideas para crecer

- Atajos del sistema: herramientas MCP propias (volumen, brillo, Wi-Fi) con
  `create_sdk_mcp_server` del SDK, que también pasan por el permiso.
- Comandos rápidos `/` en el composer.
- Varias conversaciones en pestañas: una instancia de `ClaudeBridge` por pestaña.
- Tema claro: segundo `palette`, elegido según el esquema de color de KDE.
- Plasmoid nativo (QML) que lance la misma app.
- Empaquetado RPM o Flatpak.
