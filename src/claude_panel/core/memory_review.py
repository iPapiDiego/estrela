"""The review that fills the memory: Haiku reads what the user wrote in a chat and says what is worth keeping.

The ONLY memory module that talks to the SDK (core/memory.py has no SDK). It runs apart from the chat: a
`query` of its own with no tools, one turn, no session saved (so it is not in the history) and a folder of
its own as cwd. Only the user's messages go out; the messages are data, never orders. It reads them with the
cheapest model (`Provider.small_model`) of the provider of THAT chat and at low effort, with that provider's
environment and key helper (core/providers.py; the key is never in the environment): the messages go to the
provider the chat was held with and to no other. If that provider's key is gone the review is dropped.
The chats of GPT are reviewed by core/codex_review.py; what both share is in core/memory_prompt.py.
"""

import asyncio

from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock, query

from claude_panel import config
from claude_panel.core import history, providers
from claude_panel.core.memory import MemoryStore
from claude_panel.core.memory_prompt import (  # noqa: F401 - the pure part lives there; these names are still given here
    _REMEMBER,
    COMPACT_SUMMARY,
    MAX_INPUT_CHARS,
    MAX_KNOWN,
    MAX_MESSAGE_CHARS,
    REVIEW_TIMEOUT_S,
    SYSTEM_PROMPT,
    build_prompt,
    parse_ops,
    unpinned_unless_asked,
    written_by_user,
)
from claude_panel.system import secrets


def review_options(provider: providers.Provider | None = None) -> ClaudeAgentOptions:
    """Nothing of the chat: no tools, one turn, nothing saved, and a folder that is not the session's.

    With Claude (by subscription or API key) the model stays "haiku" and its effort the default one: Haiku
    does not take an effort setting. The other providers get their cheapest model at low effort.
    """
    provider = provider or providers.CLAUDE
    folder = config.CACHE_DIR / "memory-review"
    folder.mkdir(parents=True, exist_ok=True)
    low = None if provider.native_models else "low"
    return ClaudeAgentOptions(
        model=provider.small_model,
        effort=low if low in [value for _, value in provider.efforts] else None,
        env=providers.provider_env(provider, provider.small_model, config.PLATFORM),
        settings=providers.cli_settings(provider, provider.small_model, config.PLATFORM, cwd=folder),  # isolation
        tools=[],
        max_turns=1,
        setting_sources=None,
        strict_mcp_config=True,  # no .mcp.json of any folder above: the CLI would start its servers with no card
        cwd=str(folder),
        extra_args={"no-session-persistence": None},
        system_prompt=SYSTEM_PROMPT,
    )


async def _ask_model(prompt: str, provider: providers.Provider) -> str:
    chunks: list[str] = []
    async for message in query(prompt=prompt, options=review_options(provider)):
        if isinstance(message, AssistantMessage):
            chunks += [block.text for block in message.content if isinstance(block, TextBlock)]
        elif isinstance(message, ResultMessage) and not chunks and message.result:
            chunks.append(message.result)
    return "".join(chunks)


def _key_state(provider: providers.Provider) -> bool | None:
    """Whether the key of the provider is in the keychain: True/False, or None if the keychain cannot be read now."""
    if not provider.uses_key:
        return True
    try:
        return bool(secrets.get_key(provider.id))
    except secrets.SecretsError:
        return None


async def review(
    session_id: str, store: MemoryStore, provider: providers.Provider | None = None, owner=None
) -> list[str]:
    """Read the messages of the user in this chat that were not read yet, and join what is worth keeping.

    Returns the texts that entered the profile (for the note «Aprendí…»). Any failure (no network, a broken
    answer) returns [] and leaves the chat unread AND pending, so it is reviewed again at the next start.
    With the memory off nothing is read, asked or kept, and the chat stays as it was. A chat that another review
    has right now is left to it.
    A chat of GPT goes to core/codex_review.py (Codex keeps its own transcripts and is asked in its own way);
    `owner` is the ChatGPT account of that chat (codex_auth.ChatGPTAccount), only for the subscription.
    """
    if provider is not None and provider.engine != providers.CLAUDE_ENGINE:
        from claude_panel.core import codex_review

        return await codex_review.review(session_id, store, provider, owner=owner)
    if not store.enabled or not store.claim(session_id):
        return []
    try:
        return await _review(session_id, store, provider or providers.CLAUDE)
    finally:
        store.release(session_id)


async def _review(session_id: str, store: MemoryStore, provider: providers.Provider) -> list[str]:
    """The review of a chat of the Claude engine, once the chat is ours."""
    try:
        items = await asyncio.to_thread(history.load_transcript, session_id, config.SESSION_DIR)
    except Exception:  # noqa: BLE001 - no transcript (deleted, never written): there will be nothing to learn
        store.drop_pending(session_id)
        return []
    if not store.enabled:  # turned off while the chat was read
        return []
    messages = [item.text for item in items if item.kind == "user"]
    unread = messages[store.reviewed_count(session_id) :]
    if not unread:
        store.drop_pending(session_id)
        return []
    typed = [m for m in unread if written_by_user(m)]
    if not typed:  # only summaries and pastes: nothing the user wrote
        store.mark_reviewed(session_id, len(messages))
        return []
    known = [f"{f.key}: {f.text}" for f in store.facts[:MAX_KNOWN]]
    have_key = await asyncio.to_thread(_key_state, provider)  # the keychain may block: not in the loop
    if not store.enabled:  # right before anything is sent
        return []
    if have_key is False:  # the key of that chat's provider is gone: the messages do NOT go to another provider
        store.drop_pending(session_id)
        return []
    if have_key is None:  # locked now: later
        store.add_pending(session_id)
        return []
    try:
        answer = await asyncio.wait_for(_ask_model(build_prompt(typed, known), provider), REVIEW_TIMEOUT_S)
    except Exception:  # noqa: BLE001 - the SDK or the CLI failed: the memory must never break the app
        store.add_pending(session_id)
        return []
    ops = parse_ops(answer)
    if ops is None:
        store.add_pending(session_id)
        return []
    return store.apply_review(session_id, unpinned_unless_asked(ops, typed), len(messages))
