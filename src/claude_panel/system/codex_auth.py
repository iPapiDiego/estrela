"""ChatGPT OAuth and usage for one Estrela app-server. Runs on the bridge's asyncio loop."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from claude_panel.core.codex_client import CodexClient, CodexError
from claude_panel.core.usage import Gauge, codex_rate_limit_gauges

CHECKING = "Comprobando la sesión de ChatGPT…"
SIGN_IN = "Inicia sesión en ChatGPT para enviar mensajes."
EXPIRED = "La sesión de ChatGPT caducó. Vuelve a iniciar sesión."
KEYRING = "Codex no pudo acceder al llavero del sistema. Desbloquéalo e inténtalo de nuevo."
BROWSER = "No pude abrir el navegador. Comprueba el navegador predeterminado e inténtalo de nuevo."
DISCONNECTED = "Codex se cerró. Vuelve a comprobar la sesión de ChatGPT."
_ACCOUNT_ERROR = "No pude comprobar la sesión de ChatGPT. Inténtalo de nuevo."
_LOGIN_ERROR = "No pude iniciar sesión en ChatGPT. Inténtalo de nuevo."
_LOGOUT_ERROR = "No pude cerrar la sesión de ChatGPT. Vuelve a comprobarla."
_CANCEL_ERROR = "No pude confirmar la cancelación. Vuelve a comprobar la sesión de ChatGPT."
_PLANS = {
    "free": "Gratis",
    "go": "Go",
    "plus": "Plus",
    "pro": "Pro",
    "prolite": "Pro Lite",
    "promax": "Pro Max",
    "team": "Team",
    "self_serve_business_prolite": "Business Pro Lite",
    "self_serve_business_usage_based": "Business por consumo",
    "business": "Business",
    "ent26": "Enterprise",
    "hc_consumption": "Healthcare por consumo",
    "law": "Legal",
    "finserv": "Financial Services",
    "enterprise_cbp_automation": "Enterprise Automation",
    "enterprise_cbp_usage_based": "Enterprise por consumo",
    "enterprise": "Enterprise",
    "edu": "Edu",
    "edu_plus": "Edu Plus",
    "edu_pro": "Edu Pro",
    "sci": "Science",
    "sci_plus": "Science Plus",
}


@dataclass(frozen=True)
class ChatGPTAccount:
    email: str = field(default="", repr=False)
    plan: str = ""
    user_id: str = field(default="", repr=False)
    workspace_id: str = field(default="", repr=False)

    def same_owner(self, other: "ChatGPTAccount") -> bool:
        if self.workspace_id and other.workspace_id and self.workspace_id != other.workspace_id:
            return False
        if self.user_id and other.user_id:
            return self.user_id == other.user_id
        return bool(self.email and self.email == other.email)


@dataclass(frozen=True)
class ChatGPTStatus:
    phase: str = "checking"
    account: ChatGPTAccount | None = None
    message: str = CHECKING

    @property
    def signed_in(self) -> bool:
        return self.phase == "signed_in" and self.account is not None

    @property
    def working(self) -> bool:
        return self.phase in ("checking", "signing_in", "canceling", "signing_out")


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def account_from(result: dict) -> ChatGPTAccount | None:
    """The ChatGPT account of an answer to account/read; None if signed out or signed in with something else."""
    data = result.get("account")
    if not isinstance(data, dict) or data.get("type") != "chatgpt":
        return None
    plan = _text(data.get("planType"))
    routing = result.get("workspaceRouting")
    workspace_id = routing.get("chatgptAccountId") if isinstance(routing, dict) else None
    return ChatGPTAccount(
        _text(data.get("email")),
        _PLANS.get(plan, ""),
        _text(result.get("userId")),
        _text(workspace_id),
    )


def _error(value: object, fallback: str) -> str:
    """Match known causes without exposing server errors, which can contain OAuth URLs or account details."""
    message = str(value).lower()
    if any(word in message for word in ("keyring", "keychain", "kwallet", "secret service", "credential store")):
        return KEYRING
    if any(word in message for word in ("401", "unauthorized", "expired", "invalid_grant", "revoked")):
        return EXPIRED
    return fallback


def _official_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return parsed.scheme == "https" and parsed.netloc.lower() in ("auth.openai.com", "auth.openai.com:443")
    except ValueError:
        return False


class CodexAuth:
    """Own the account requests and the login ID of the current app-server."""

    def __init__(
        self,
        client: CodexClient,
        changed: Callable[[ChatGPTStatus], None],
        limits: Callable[[dict[str, Gauge]], None],
        browser: Callable[[str, str], None],
    ):
        self.client = client
        self.changed = changed
        self.limits = limits
        self.browser = browser
        self.status = ChatGPTStatus()
        self.login_id: str | None = None
        self._early: dict[str, dict] = {}
        self._read_task: asyncio.Task | None = None
        self._limits_task: asyncio.Task | None = None
        self._action_task: asyncio.Task | None = None
        self._limits_revision = 0
        self._closed = False
        self._cancel_message = ""

    def _set(self, phase: str, message: str = "", account: ChatGPTAccount | None = None) -> None:
        self.status = ChatGPTStatus(phase, account, message)
        if not self._closed:
            if not self.status.signed_in:
                self._limits_revision += 1
                self.limits({})
            self.changed(self.status)

    def check(self) -> None:
        if (
            self._closed
            or self._read_task is not None
            or self.status.phase in ("signing_in", "canceling", "signing_out")
        ):
            return
        self._set("checking", CHECKING)
        self._read_task = asyncio.create_task(self._read())

    async def wait_for_check(self) -> None:
        if self._read_task is not None:
            await asyncio.shield(self._read_task)

    async def _read(self) -> None:
        try:
            result = await self.client.request("account/read", {"refreshToken": True})
            account = account_from(result)
        except (CodexError, AttributeError) as error:
            message = _error(error, _ACCOUNT_ERROR)
            self._set("signed_out" if message == EXPIRED else "error", message)
        else:
            if account is None:
                self._set("signed_out", SIGN_IN)
            else:
                self._set("signed_in", account=account)
                if self._limits_task is not None:
                    self._limits_task.cancel()
                self._limits_task = asyncio.create_task(self._read_limits(account, self._limits_revision))
        finally:
            self._read_task = None

    async def _read_limits(self, account: ChatGPTAccount, revision: int) -> None:
        try:
            result = await self.client.request("account/rateLimits/read")
        except CodexError:
            return
        if (
            isinstance(result, dict)
            and not self._closed
            and self.status.account is account
            and self._limits_revision == revision
        ):
            if (account_id := result.get("accountId")) and account.workspace_id and account_id != account.workspace_id:
                return
            self.limits(codex_rate_limit_gauges(result, read=True) or {})

    def start(self) -> None:
        if self._closed or self.status.phase != "signed_out":
            return
        self._set("signing_in", "Abriendo el inicio de sesión de ChatGPT…")
        self._action_task = asyncio.create_task(self._start())

    async def _start(self) -> None:
        try:
            result = await self.client.request("account/login/start", {"type": "chatgpt"})
            login_id = _text(result.get("loginId"))
            if result.get("type") != "chatgpt" or not login_id:
                raise CodexError(_LOGIN_ERROR)
        except (CodexError, AttributeError) as error:
            if self.status.phase == "canceling":
                self._set("error", _CANCEL_ERROR)
            else:
                self._set("signed_out", _error(error, _LOGIN_ERROR))
            self._early.clear()
            return
        self.login_id = login_id
        early = self._early.pop(login_id, None)
        self._early.clear()
        if self.status.phase == "canceling":
            await self._cancel(login_id, self._cancel_message)
        elif early is not None:
            self._completed(early)
        elif not _official_url(url := _text(result.get("authUrl"))):
            self.cancel(_LOGIN_ERROR)
        else:
            self._set("signing_in", "Completa el inicio de sesión en el navegador.")
            self.browser(login_id, url)

    def cancel(self, message: str = "Inicio de sesión cancelado.") -> None:
        if self._closed or self.status.phase != "signing_in":
            return
        self._cancel_message = message
        self._set("canceling", "Cancelando el inicio de sesión…")
        if self.login_id is not None:
            self._action_task = asyncio.create_task(self._cancel(self.login_id, message))

    async def _cancel(self, login_id: str, message: str) -> None:
        try:
            result = await self.client.request("account/login/cancel", {"loginId": login_id})
            if result.get("status") != "canceled":
                self._set("error", _CANCEL_ERROR)
            else:
                self._set("signed_out", message)
        except (CodexError, AttributeError):
            self._set("error", _CANCEL_ERROR)
        finally:
            self.login_id = None

    def logout(self) -> None:
        if self._closed or not self.status.signed_in:
            return
        self._set("signing_out", "Cerrando la sesión de ChatGPT…")
        self._action_task = asyncio.create_task(self._logout())

    async def _logout(self) -> None:
        try:
            await self.client.request("account/logout")
        except CodexError as error:
            self._set("error", _error(error, _LOGOUT_ERROR))
        else:
            self._set("signed_out", "Sesión de ChatGPT cerrada en Estrela.")

    def expire(self) -> None:
        if self._read_task is not None:
            self._read_task.cancel()
        self._set("signed_out", EXPIRED)

    def _completed(self, params: dict) -> None:
        login_id = _text(params.get("loginId"))
        if self.status.phase != "signing_in" or not login_id:
            return
        if self.login_id is None:
            # The reader can dispatch a completion before the task receives the start result.
            if len(self._early) < 8:
                self._early[login_id] = params
            return
        if login_id != self.login_id:
            return
        self.login_id = None
        if params.get("success") is True:
            self._set("signed_out")
            self.check()
        else:
            self._set("signed_out", _error(params.get("error"), _LOGIN_ERROR))

    def notification(self, method: str, params: dict) -> None:
        if self._closed:
            return
        if method == "account/login/completed":
            self._completed(params)
        elif method == "account/updated" and self.status.signed_in:
            self.check()
        elif (
            method == "account/rateLimits/updated"
            and self.status.signed_in
            and (gauges := codex_rate_limit_gauges(params)) is not None
        ):
            self._limits_revision += 1
            self.limits(gauges)

    async def close(self, *, cancel_login: bool = True) -> None:
        self._closed = True
        phase, login_id = self.status.phase, self.login_id
        tasks = [task for task in (self._read_task, self._limits_task, self._action_task) if task is not None]
        if cancel_login and phase == "canceling" and login_id is not None and self._action_task is not None:
            # Let an already-sent cancel finish without issuing it twice.
            await asyncio.wait({self._action_task}, timeout=1)
        for task in tasks:
            task.cancel()
        if cancel_login and phase == "signing_in" and login_id is not None:
            try:
                await self.client.request("account/login/cancel", {"loginId": login_id}, timeout=1)
            except CodexError:
                pass  # closing the process also ends its local OAuth listener
