from __future__ import annotations

from collections.abc import AsyncIterator

from .client import MAX_STREAM_EVENT_BYTES, ControlDeckHostClient, HostIdentity

__all__ = ["MAX_STREAM_EVENT_BYTES", "stream_text"]


async def stream_text(
    client: ControlDeckHostClient,
    identity: HostIdentity,
    messages: list[dict],
    *,
    temperature: float = 0.2,
    max_tokens: int = 1024,
    timeout_seconds: int = 120,
) -> AsyncIterator[dict]:
    """Consume provider-neutral text streaming from the ControlDeck gateway.

    ここは以前 `ControlDeckHostClient.ai_stream` と同じ処理をもう 1 本持ち、
    client の私的な `_client` / `_headers` を直接触っていた。片方だけ直すと
    ずれるので、実装は client の 1 本にして、ここは既定値の違い（会話向けの
    temperature）だけを持つ。
    """
    async for event in client.ai_stream(
        identity,
        messages,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout_seconds=timeout_seconds,
    ):
        yield event
