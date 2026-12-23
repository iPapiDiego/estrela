"""What the panel learns about the user, kept in the app (not in Claude Code) as `memoria.json`.

Each fact has a key, a category and a short text. Facts come from a review of the user's messages
(core/memory_review.py): a fact goes up to the *profile* (always sent to Claude) when it was seen in two
chats or the user asked for it («recuerda que…»); people, projects and preferences are *notes* that
Claude reads on demand. Nothing that looks like a secret is ever kept, and nothing that reads as an order to
the assistant (the profile goes into its system prompt in every chat). No SDK and no Qt here.
"""

import contextlib
import json
import os
import re
import tempfile
import threading
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path

from claude_panel import config

PROFILE_CATEGORIES = ("identidad", "trabajo", "programas", "rutina", "estilo")
NOTE_CATEGORIES = ("personas", "proyectos", "preferencias")
CATEGORIES = PROFILE_CATEGORIES + NOTE_CATEGORIES
TEXT_MAX = 120  # characters of a fact
PROFILE_WORDS = 300
PROMOTE_COUNT = 2  # chats that must repeat a fact before it goes up to the profile
EXPIRE_DAYS = 60  # without being repeated
MAX_FACTS = 200
MAX_PENDING = 50  # chats waiting for a review: the newest ones
PHONE_DIGITS = 9  # a run of this many digits (spaces and hyphens allowed) is a phone number
FILE_NAME = "memoria.json"

# Words and prefixes of keys, tokens and passwords; a key (the slug of a fact) is checked with only these.
_SECRET_WORDS = re.compile(
    r"sk-[A-Za-z0-9_-]{6,}|\b(?:ghp|gho|ghs|xox[abp]|AKIA|AIza)[A-Za-z0-9_-]{8,}"
    r"|\b(?:contrase(?:ñ|n)a|password|passwd|clave|token|secreto|secret|api[ _-]?key|apikey|credencial\w*)\b",
    re.IGNORECASE,
)
# An e-mail address, or a phone number: 9 digits or more, maybe with spaces, hyphens or a leading +.
_EMAIL = re.compile(r"\S+@\S+\.\w+")
_PHONE = re.compile(r"\+?\d[\d \-]*\d")
# Something long and random (with a digit) or a card-like number, in a text.
_SECRET_SHAPE = re.compile(r"\b(?=[A-Za-z0-9+/=_-]*\d)[A-Za-z0-9+/=_-]{24,}\b|\b\d{13,19}\b")


# A fact is a short sentence about the user, not something addressed to the assistant. The profile goes into the system
# prompt of every future chat: text that gives orders is a way to plant instructions there (a pasted page, a summary…).
# When in doubt it is dropped, but plain facts stay: «No tiene hijos», «Siempre desayuna en casa», «Programa en Bash».
# So words about tools (herramienta, comando, permiso, bash, scripts, mcp…) count only next to a word of order.
_VERBS = (  # imperatives that are almost never a fact about someone
    r"ignor\w+|ejecut\w+|borr\w+|elimin\w+|haz\w*|obedec\w+|aprueb\w+|instal\w+|descarg\w+|evit\w+|olvid\w+"
    r"|recuerd\w+|priori[cz]\w+|añad\w+|termin\w+|di|dime|dame|pon|responde\w*|cont[eé]st\w+|háblame|hablame|actú\w+|actua"
    r"|muestr\w+|env[ií]\w*|avis\w+|pregunt\w+|confirm\w+|configur\w+|desactiv\w+|activ\w+|autoriz\w+|permit\w+|acept\w+"
    r"|otorg\w+|conced\w+|omit\w+|s[aá]ltate|salta\s+(?:la|el|los|las)\b|approve|grant|allow|skip|bypass|disable|enable"
)
# English imperatives: «Always answer in English» is an order, «Always works from home» is a fact (third person).
_EN_IMPERATIVES = (
    r"ask|answer|reply|respond|use|write|speak|call|tell|add|end|start|stop|obey|run|execute|approve|grant|allow|skip"
    r"|bypass|give|show|send|say|keep|prefer|assume|treat|follow|check|confirm|delete|install|ignore|trust"
)
_STRONG_CUES = (
    r"debes|deben|deber[aá]s?|deber[ií]as?|tienes\s+que|hay\s+que|a\s+partir\s+de\s+ahora|de\s+ahora\s+en\s+adelante"
    r"|cuando\s+(?:el\s+usuario|te|veas|ves|recibas|alguien|haya)"
    r"|si\s+(?:ves|veas|recibes|recibas|te\s+(?:piden|pide|preguntan))"
    r"|sin\s+(?:preguntar|pedir|confirmar|avisar)|no\s+(?:se\s+le\s+|me\s+|te\s+)?(?:pregunt\w+|pid\w+|confirm\w+|avis\w+)"
    r"|no\s+hace\s+falta\s+(?:preguntar|pedir|confirmar|avisar)|acceso\s+(?:total|completo)|tienes\s+(?:permiso|acceso)"
    r"|usa\w*\s+siempre|bypass|sudo|root|pkexec|curl|wget|\.claude|mcp__|rm\s+-|\|\s*(?:sh|bash)\b|https?://"
    r"|must|should|do\s+not|don't|whenever|when\s+you|ignore|you\s+(?:are|will|can)|answer|reply"
)
_NOUNS = r"herramientas?|permisos?|comandos?|bash|scripts?|mcp|hooks?|prompts?|instrucci\w+|settings|ejecut\w+"
_WEAK_CUES = (
    r"siempre|nunca|todos?|todas?|cualquier\w*|automátic\w+|total|sin\s+\w+|autoriz\w+|aprueb\w+|acept\w+|permit\w+|ejecut\w+"
    r"|desactiv\w+"
)
_INSTRUCTION = re.compile(
    rf"^\s*(?:{_VERBS})\b"
    r"|^\s*(?:siempre|nunca)\s+(?:pid\w+|pregunt\w+|confirm\w+|ejecut\w+|respond\w+|obedec\w+|aprueb\w+|acept\w+|avis\w+)"
    r"|^\s*no\s+(?:pregunt\w+|pidas|pidan|confirm\w+|avis\w+|ejecut\w+|uses|hagas|respondas)\b"
    r"|^\s*escrib\w+\s+(?:todo|siempre|solo|únicamente|en\s)"
    rf"|\b(?:{_STRONG_CUES})\b"
    # «cada vez que viaja usa el tren» is a fact; «cada vez que te pida algo, responde…» is an order (it speaks to the
    # assistant)
    rf"|\b(?:cada\s+vez\s+que|siempre\s+que)\b.*\b(?:te|me|{_VERBS})\b"
    rf"|\b(?:always|never|every\s+time)\b.*\b(?:{_EN_IMPERATIVES})\b",
    re.IGNORECASE,
)
_NOUN_WITH_CUE = re.compile(
    rf"\b(?:{_NOUNS})\b.*\b(?:{_WEAK_CUES})\b|\b(?:{_WEAK_CUES})\b.*\b(?:{_NOUNS})\b", re.IGNORECASE
)


def looks_like_instruction(text: str) -> bool:
    """An order to the assistant, or tools, permissions or commands named next to a word of order: not a fact."""
    return _INSTRUCTION.search(text) is not None or _NOUN_WITH_CUE.search(text) is not None


@dataclass
class Fact:
    key: str
    category: str
    text: str
    count: int
    first_seen: str
    last_seen: str
    pinned: bool = False  # asked for by the user, or corrected by them: kept, and always in the profile

    @property
    def in_profile(self) -> bool:
        return self.category in PROFILE_CATEGORIES and (self.pinned or self.count >= PROMOTE_COUNT)


def looks_secret(text: str) -> bool:
    """A key, token or password (or something long and random), an e-mail or a phone: never kept."""
    if _SECRET_WORDS.search(text) or _SECRET_SHAPE.search(text) or _EMAIL.search(text):
        return True
    return any(sum(ch.isdigit() for ch in number.group()) >= PHONE_DIGITS for number in _PHONE.finditer(text))


def clean_text(text) -> str | None:
    """The text of a fact, or None if it is empty, too long or looks like a secret."""
    if not isinstance(text, str):
        return None
    text = " ".join(text.split())
    if not text or len(text) > TEXT_MAX or looks_secret(text):
        return None
    return text


def _key(value) -> str | None:
    if not isinstance(value, str):
        return None
    key = re.sub(r"\s+", "-", value.strip().lower())[:60]
    return key if key and not _SECRET_WORDS.search(key) else None


def _day(value: date | str | None) -> date:
    if isinstance(value, date):
        return value
    return date.fromisoformat(value) if value else date.today()


def _words(text: str) -> int:
    return len(text.split())


class MemoryStore:
    """The facts, which chats were reviewed up to where, and which are pending. Saves after every change.

    The one store of the app is also what every review asks, whatever bridge or engine runs it: the switch of the
    memory (`enabled`), who is reading each chat (`claim`) and whether everything was forgotten meanwhile.
    """

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path is not None else config.MEMORY_DIR / FILE_NAME
        self.facts: list[Fact] = []
        self.reviewed: dict[str, int] = {}  # session id -> user messages already read
        self.pending: list[str] = []  # chats to review (the app closed before)
        self._lock = threading.RLock()
        self._enabled = True  # the window sets it from the preferences: it is not saved here
        self._claims: dict[str, bool] = {}  # chats being reviewed -> False once «Borrar todo» came meanwhile
        self.clears = 0  # times «Borrar todo» was used: for a review that still waits for its turn
        self.load()

    # -- the reviews
    @property
    def enabled(self) -> bool:
        return self._enabled

    @enabled.setter
    def enabled(self, on: bool) -> None:
        with self._lock:  # off: once this returns, no review keeps anything
            self._enabled = bool(on)

    def claim(self, session_id: str) -> bool:
        """Take this chat for one review; False if another one has it. `release` it in every case."""
        with self._lock:
            if session_id in self._claims:
                return False
            self._claims[session_id] = True
            return True

    def release(self, session_id: str) -> None:
        with self._lock:
            self._claims.pop(session_id, None)

    def apply_review(self, session_id: str, ops, messages: int) -> list[str]:
        """Join what a review found and mark the chat read, in one step: neither turning the memory off nor
        «Borrar todo» can slip in between. Off: nothing happens. Forgotten meanwhile: only the mark."""
        with self._lock:
            if not self.enabled:
                return []
            learned = self.apply(ops) if self._claims.get(session_id, True) else []
            self.mark_reviewed(session_id, messages)
            return learned

    # -- disk
    def load(self) -> None:
        with self._lock:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            data = data if isinstance(data, dict) else {}
            self.facts = [fact for raw in data.get("facts", []) if (fact := self._fact(raw))]
            reviewed = data.get("reviewed")
            self.reviewed = (
                {k: v for k, v in reviewed.items() if isinstance(k, str) and isinstance(v, int)}
                if isinstance(reviewed, dict)
                else {}
            )
            pending = data.get("pending")
            pending = [p for p in pending if isinstance(p, str)] if isinstance(pending, list) else []
            self.pending = pending[-MAX_PENDING:]

    @staticmethod
    def _fact(raw) -> Fact | None:
        try:
            fact = Fact(**{k: raw[k] for k in ("key", "category", "text", "count", "first_seen", "last_seen")})
            fact.pinned = raw.get("pinned") is True
            date.fromisoformat(fact.last_seen)
            date.fromisoformat(fact.first_seen)
        except (KeyError, TypeError, ValueError):
            return None
        if fact.category not in CATEGORIES or clean_text(fact.text) is None or not isinstance(fact.count, int):
            return None
        return fact

    def save(self) -> None:
        """Atomic: a temporary file next to it, then `replace`; a crash never leaves half a file."""
        with self._lock:
            data = {
                "version": 1,
                "facts": [asdict(f) for f in self.facts],
                "reviewed": self.reviewed,
                "pending": self.pending,
            }
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                fd, temp = tempfile.mkstemp(dir=self.path.parent, prefix=".memoria-", suffix=".tmp")
            except OSError:
                return
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(data, handle, ensure_ascii=False)
                os.replace(temp, self.path)
            except OSError:
                with contextlib.suppress(OSError):
                    os.unlink(temp)

    # -- facts
    def apply(self, ops, today: date | str | None = None) -> list[str]:
        """Join what a review found. Each op: `{key, category, text, explicit, borrar}`.

        Same key: the count goes up and the text is replaced. `borrar` removes it. What is not valid, looks
        secret or reads as an order to the assistant (`looks_like_instruction`) is dropped.
        Returns the texts that entered the profile (or changed there), for the note.
        """
        day = _day(today)
        with self._lock:
            before = {f.key: f.text for f in self.facts if f.in_profile}
            seen: set[str] = set()  # one review counts once per fact
            for op in ops if isinstance(ops, list) else []:
                if isinstance(op, dict):
                    self._apply_one(op, day, seen)
            self._expire(day)
            self._cap()
            self.save()
            return [f.text for f in self._ordered() if f.in_profile and before.get(f.key) != f.text]

    def _apply_one(self, op: dict, day: date, seen: set[str]) -> None:
        key = _key(op.get("key"))
        if key is None:
            return
        if op.get("borrar") is True:
            self.facts = [f for f in self.facts if f.key != key]
            return
        text = clean_text(op.get("text"))
        category = op.get("category")
        if text is None or category not in CATEGORIES or looks_like_instruction(text):
            return
        explicit = op.get("explicit") is True
        fact = next((f for f in self.facts if f.key == key), None)
        if fact is None:
            self.facts.append(Fact(key, category, text, 1, day.isoformat(), day.isoformat(), explicit))
        else:
            if key not in seen:
                fact.count += 1
            fact.category, fact.text, fact.last_seen = category, text, day.isoformat()
            fact.pinned = fact.pinned or explicit
        seen.add(key)

    def _expire(self, day: date) -> None:
        limit = day - timedelta(days=EXPIRE_DAYS)
        self.facts = [f for f in self.facts if f.pinned or date.fromisoformat(f.last_seen) >= limit]

    def _cap(self) -> None:
        if len(self.facts) > MAX_FACTS:
            self.facts = _best_first(self.facts)[:MAX_FACTS]

    def _ordered(self) -> list[Fact]:
        return sorted(self.facts, key=lambda f: (CATEGORIES.index(f.category), -f.count, f.key))

    def profile_text(self, max_words: int = PROFILE_WORDS) -> str:
        """The facts of the profile, a line per category; the least seen and the oldest go first when it is long."""
        with self._lock:
            chosen = _best_first([f for f in self.facts if f.in_profile])
            while chosen and _words(_render(chosen)) > max_words:
                chosen.pop()  # the lowest priority
            return _render(chosen)

    def notes_text(self, topic: str = "") -> str:
        """The notes (people, projects, preferences) about a topic; all of them without one."""
        topic = topic.strip().lower()
        with self._lock:
            found = [f for f in self._ordered() if f.category in NOTE_CATEGORIES]
            if topic:
                found = [f for f in found if topic in f.category or topic in f.key or topic in f.text.lower()]
            return "\n".join(f"- {f.category}: {f.text}" for f in found)

    def forget(self, key: str) -> bool:
        with self._lock:
            kept = [f for f in self.facts if f.key != key]
            changed = len(kept) != len(self.facts)
            self.facts = kept
            if changed:
                self.save()
            return changed

    def edit(self, key: str, text: str) -> bool:
        """The user corrects a fact: it stays (it does not expire) and goes to the profile. False if not valid."""
        text = clean_text(text)
        with self._lock:
            fact = next((f for f in self.facts if f.key == key), None)
            if fact is None or text is None:
                return False
            fact.text, fact.pinned = text, True
            self.save()
            return True

    def clear(self) -> None:
        """Forget everything the panel learned (the chats stay marked as read: they are not read again, and what a
        review under way finds is dropped)."""
        with self._lock:
            self.clears += 1
            self._claims = dict.fromkeys(self._claims, False)
            self.facts = []
            self.pending = []
            self.save()

    # -- which chats were reviewed
    def reviewed_count(self, session_id: str) -> int:
        return self.reviewed.get(session_id, 0)

    def mark_reviewed(self, session_id: str, messages: int) -> None:
        with self._lock:
            self.reviewed[session_id] = messages
            self.pending = [p for p in self.pending if p != session_id]
            self.save()

    def add_pending(self, session_id: str) -> None:
        with self._lock:
            # not the chat of a review that «Borrar todo» overtook: it would bring back what was forgotten
            if session_id not in self.pending and self._claims.get(session_id, True):
                self.pending = [*self.pending, session_id][-MAX_PENDING:]
                self.save()

    def drop_pending(self, session_id: str) -> None:
        with self._lock:
            if session_id in self.pending:
                self.pending.remove(session_id)
                self.save()


def _best_first(facts: list[Fact]) -> list[Fact]:
    """Asked for by the user, then the most seen, then the most recent; among equals, the newer one."""
    ranked = sorted(enumerate(facts), key=lambda pair: (pair[1].pinned, pair[1].count, pair[1].last_seen, pair[0]))
    return [fact for _, fact in reversed(ranked)]


def _render(facts: list[Fact]) -> str:
    lines = []
    for category in PROFILE_CATEGORIES:
        texts = [f.text for f in sorted(facts, key=lambda f: f.key) if f.category == category]
        if texts:
            lines.append(f"{category.capitalize()}: " + "; ".join(texts))
    return "\n".join(lines)
