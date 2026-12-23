"""Test a provider's API key with the smallest request there is: one token, to its own model; for OpenAI (the codex
engine), the list of models, which costs nothing.

Only the standard library (`urllib`), so the window can run it in a thread without the SDK. The result says
what is wrong in words the user understands; the key is never in the message. The request goes where the
engine will send its own, with the same header (Bearer for OpenAI and the third parties, x-api-key for
Anthropic), so a key that passes here is a key the chat can use.
"""

import http.client
import json
import re
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass

import certifi

from claude_panel import config
from claude_panel.core.providers import API_KEY_VAR, CODEX_ENGINE, Provider

TIMEOUT_S = 15
MAX_BODY = 4096  # of the answer: it is only read to tell the cause apart
ANTHROPIC_VERSION = "2023-06-01"


def _tls_context() -> ssl.SSLContext:
    """The CAs to verify the provider with.

    On macOS the Python that goes inside the .app (uv's, with OpenSSL) does not read the Keychain: OpenSSL's
    default paths are often empty there, and every key would look like «Sin conexión». certifi travels with the
    app (`scripts/claude-panel.spec`), so HTTPS works the same on a Mac as on Linux.
    """
    if config.PLATFORM == "macos":
        return ssl.create_default_context(cafile=certifi.where())
    return ssl.create_default_context()


_NO_BALANCE = re.compile(r"balance|insufficient|credit|quota|billing|recharge|saldo|arrears|overdue", re.IGNORECASE)
_NO_MODEL = re.compile(r"model", re.IGNORECASE)


@dataclass(frozen=True)
class KeyCheck:
    ok: bool
    message: str


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the key to another address: it is an answer like any other, not followed."""

    def redirect_request(self, *args, **kwargs):
        return None


def opener() -> urllib.request.OpenerDirector:
    """What a request with a key goes through: no redirect is followed and the CAs are those of `_tls_context`."""
    return urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=_tls_context()))


def _request(provider: Provider, key: str, model: str) -> urllib.request.Request:
    headers = {"user-agent": f"claude-panel/{config.VERSION}"}
    if provider.engine == CODEX_ENGINE:  # OpenAI: listing the models answers 401 to a bad key and costs nothing
        headers["authorization"] = f"Bearer {key}"
        return urllib.request.Request(provider.base_url.rstrip("/") + "/models", headers=headers, method="GET")
    headers |= {"content-type": "application/json", "anthropic-version": ANTHROPIC_VERSION}
    if provider.key_var == API_KEY_VAR:
        headers["x-api-key"] = key
    else:
        headers["authorization"] = f"Bearer {key}"
    body = {"model": model, "max_tokens": 1, "messages": [{"role": "user", "content": "hola"}]}
    url = provider.base_url.rstrip("/") + "/v1/messages"
    return urllib.request.Request(url, json.dumps(body).encode(), headers, method="POST")


def explain(provider: Provider, model: str, status: int, body: str) -> KeyCheck:
    """What an HTTP answer means for the user."""
    if 200 <= status < 300:
        return KeyCheck(True, f"La key funciona con {provider.name}.")
    if status in (401, 403):
        return KeyCheck(False, "La key no es válida.")
    if status == 429:  # before the text: «quota» in a 429 is the rate limit, not an empty account
        return KeyCheck(False, "Límite de peticiones; prueba en un minuto.")
    if status == 402 or _NO_BALANCE.search(body):
        return KeyCheck(False, "La cuenta no tiene saldo.")
    if status in (400, 404) and _NO_MODEL.search(body):
        return KeyCheck(False, f"El modelo {model} no existe en este proveedor.")
    if status >= 500:
        return KeyCheck(False, f"{provider.name} tiene un problema ahora (HTTP {status}); prueba más tarde.")
    return KeyCheck(False, f"{provider.name} rechazó la prueba (HTTP {status}).")


def check_key(provider: Provider, key: str, model: str | None = None, timeout: float = TIMEOUT_S) -> KeyCheck:
    """Send one token to `model` (the provider's cheapest by default), or ask OpenAI for its models.

    Blocks up to `timeout`: not for the UI thread.
    """
    key = (key or "").strip()
    model = model or provider.probe_model
    if not key:
        return KeyCheck(False, "La key está vacía.")
    send = opener()
    try:
        with send.open(_request(provider, key, model), timeout=timeout) as answer:
            return explain(provider, model, answer.status, "")
    except urllib.error.HTTPError as error:
        try:
            body = error.read(MAX_BODY).decode("utf-8", "replace")
        except (OSError, http.client.HTTPException):
            body = ""
        finally:
            error.close()
        return explain(provider, model, error.code, body)
    except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError):  # no route, cut, timeout, bad URL
        return KeyCheck(False, f"Sin conexión con {provider.name}.")


_API_ERROR = re.compile(r"\b(?:API Error|HTTP|status|Error)\D{0,12}\b([1-5]\d\d)\b")
_OFFLINE = re.compile(
    r"ECONNREFUSED|ECONNRESET|ENOTFOUND|EAI_AGAIN|ETIMEDOUT|Unable to connect|fetch failed|Connection error|timed out",
    re.IGNORECASE,
)


def explain_error(provider: Provider, model: str, text: str) -> str | None:
    """A clear message for an error of the chat (what the SDK or the CLI said), or None if it is not one we know.

    The same words as the key test: an invalid key, no balance, the rate limit, a model that does not exist, no
    connection. The text goes in already without keys (the bridge scrubs it first).
    """
    if _OFFLINE.search(text):
        return f"Sin conexión con {provider.name}."
    found = _API_ERROR.search(text)
    if found:
        check = explain(provider, model, int(found.group(1)), text)
        return None if check.ok else check.message
    if re.search(r"authentication_failed|invalid.{0,10}api key|unauthorized", text, re.IGNORECASE):
        return "La key no es válida."
    if _NO_BALANCE.search(text):
        return "La cuenta no tiene saldo."
    return None
