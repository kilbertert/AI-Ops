"""单轮问答完成时传递给持久层的元数据。"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class TurnCompletionMetadata:
    """单轮问答落库与释放生成槽位时的附加元数据。"""

    token_count: int = 0
    status_qa_id: str | None = None
    active_order_no: str | None = None
    attempt_no: int | None = None
    parent_qa_id: str | None = None
    attachment_ids: Iterable[str] | None = None
    citations: Iterable[dict[str, Any]] | None = None
    steps: Iterable[dict[str, Any]] | None = None
    elapsed_ms: int | None = None
    delivery_mode: str | None = None
    preserve_completed: bool = False
    claim_id: str | None = None
