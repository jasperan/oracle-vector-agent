"""Oracle Agent Memory (``oracleagentmemory``) adapter for durable session context."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from oracleagentmemory.apis import Message
from oracleagentmemory.apis.reranker import IReranker, RerankResponse, RerankResponseResult
from oracleagentmemory.core import (
    MemoryExtractionConfig,
    OracleAgentMemory,
    SchemaPolicy,
    SearchStrategy,
    TopKMemorySearchConfig,
)
from oracleagentmemory.core.embedders import OracleDBEmbedder

from ..shaping.types import CallContext
from .reranker import DEFAULT_EMBEDDER_MODEL, OracleOnnxReranker

USER_ID = "coding-agent-user"
AGENT_ID = "oracle-vector-agent"


class MemoryReranker(IReranker):
    """Lets agent memory rank with the in-database cross-encoder."""

    def __init__(self, reranker: OracleOnnxReranker):
        self._reranker = reranker

    def rerank(self, query: str, documents: list[str], **kwargs: Any) -> RerankResponse:
        scores = self._reranker.probabilities(query, documents)
        order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
        return RerankResponse(
            results=[
                RerankResponseResult(index=i, relevance_score=scores[i], document=documents[i])
                for i in order[: kwargs.get("top_n")]
            ]
        )

    async def rerank_async(self, query: str, documents: list[str], **kwargs: Any) -> RerankResponse:
        return await asyncio.to_thread(self.rerank, query, documents, **kwargs)


def thread_id_for(session_id: str) -> str:
    return f"vector-agent-{session_id}"


class OracleMemoryAdapter:
    """Stores the task, intent, and compaction history of each session."""

    def __init__(
        self,
        connection: Any,
        *,
        reranker: OracleOnnxReranker,
        store_id: str,
        embedder_model: str = DEFAULT_EMBEDDER_MODEL,
    ):
        self.memory = OracleAgentMemory(
            connection=connection,
            schema_policy=SchemaPolicy.CREATE_IF_NECESSARY,
            memory_store_id=store_id,
            search_strategy=SearchStrategy.HYBRID,
            memory_extraction_config=MemoryExtractionConfig(extract_memories=False),
            search_config=TopKMemorySearchConfig(
                reranker=MemoryReranker(reranker), reranker_max_candidates=24, max_results=8
            ),
            embedder=OracleDBEmbedder(
                connection=connection,
                model=embedder_model,
                embedding_dimension=384,
                max_input_tokens=512,
                batch_size=100,
            ),
        )
        self._threads: dict[str, Any] = {}

    def _thread(self, session_id: str) -> Any:
        if session_id not in self._threads:
            thread_id = thread_id_for(session_id)
            try:
                thread = self.memory.get_thread(thread_id)
            except Exception:
                thread = self.memory.create_thread(
                    thread_id=thread_id, user_id=USER_ID, agent_id=AGENT_ID, metadata={}
                )
            self._threads[session_id] = thread
        return self._threads[session_id]

    def remember_message(self, session_id: str, role: str, content: str) -> None:
        self._thread(session_id).add_messages(
            [Message(role=role, content=content, timestamp=datetime.now(timezone.utc).isoformat(), metadata={})]
        )

    def remember_fact(self, session_id: str, content: str, *, kind: str) -> None:
        self._thread(session_id)
        self.memory.add_memory(
            content,
            memory_type="fact",
            user_id=USER_ID,
            agent_id=AGENT_ID,
            thread_id=thread_id_for(session_id),
            metadata={"session_id": session_id, "kind": kind},
        )

    def remember_call_context(self, session_id: str, context: CallContext) -> None:
        if context.said:
            self.remember_message(session_id, "assistant", context.said)
        if context.intent:
            self.remember_fact(session_id, context.intent, kind="intent")

    def remember_compaction(self, session_id: str, summary: dict[str, Any]) -> None:
        self.remember_fact(
            session_id,
            "Compacted the session: kept {kept} steps, folded {compacted}, dropped {dropped}; "
            "tokens {tokens_before} -> {tokens_after}.".format(**summary),
            kind="compaction",
        )

    def recall(self, query: str, session_id: str, *, max_results: int = 8) -> list[dict[str, Any]]:
        self._thread(session_id)  # a search from a session that stored nothing yet needs its thread
        results = self.memory.search(query, thread_id=thread_id_for(session_id), max_results=max_results)
        return [
            {
                "content": getattr(result, "content", None) or str(result),
                "id": getattr(result, "id", None),
                "metadata": getattr(result, "metadata", None) or {},
            }
            for result in results
        ]

    def close(self) -> None:
        self.memory.close()
