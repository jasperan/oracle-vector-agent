"""LangChain OracleVS integration: vector recall + in-database rerank."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from langchain_oracledb import OracleVS
from langchain_oracledb.vectorstores import DistanceStrategy

from .reranker import OracleOnnxReranker


@dataclass
class RetrievedItem:
    text: str
    score: float
    metadata: dict[str, Any]


class OracleVectorIndex:
    """Thin wrapper over ``langchain_oracledb.OracleVS`` for ranked items."""

    def __init__(
        self,
        conn: Any,
        embedding_function: Any,
        *,
        table_name: str = "VECTOR_AGENT_ITEMS",
        distance_strategy: Any = DistanceStrategy.COSINE,
        mutate_on_duplicate: bool = True,
    ):
        self.conn = conn
        self.table_name = table_name
        self.vs = OracleVS(
            client=conn,
            embedding_function=embedding_function,
            table_name=table_name,
            distance_strategy=distance_strategy,
            mutate_on_duplicate=mutate_on_duplicate,
        )

    def add_items(
        self,
        session_id: str,
        call_id: str | None,
        items: list[str],
        *,
        source: str | None = None,
        metadata: dict[str, Any] | None = None,
        ids: list[str] | None = None,
        run_id: str | None = None,
    ) -> list[str]:
        if not items:
            return []
        run_id = run_id or uuid.uuid4().hex[:8]
        metadatas = []
        for i in range(len(items)):
            meta = {
                "session_id": session_id,
                "call_id": call_id or "",
                "source": (source or "")[:500],
                "ord": i,
                "run_id": run_id,
            }
            if metadata:
                meta.update(metadata)
            metadatas.append(meta)
        if ids is None:
            ids = [f"{session_id}:{call_id or 'x'}:{run_id}:{i}" for i in range(len(items))]
        return self.vs.add_texts(texts=items, metadatas=metadatas, ids=ids)

    def search(
        self,
        query: str,
        k: int = 20,
        *,
        session_id: str | None = None,
        run_id: str | None = None,
    ) -> list[RetrievedItem]:
        where: dict[str, Any] = {}
        if session_id:
            where["session_id"] = session_id
        if run_id:
            where["run_id"] = run_id
        where = where or None
        pairs = self.vs.similarity_search_with_score(query, k=k, filter=where)
        out: list[RetrievedItem] = []
        for doc, score in pairs:
            meta = dict(doc.metadata or {})
            out.append(
                RetrievedItem(
                    text=doc.page_content,
                    # OracleVS returns a distance; COSINE distance is 1 - cosine similarity.
                    score=float(1.0 - score),
                    metadata=meta,
                )
            )
        return out

    def two_stage_rank(
        self,
        query: str,
        items: list[str],
        reranker: OracleOnnxReranker,
        *,
        k: int = 20,
        session_id: str = "scratch",
    ) -> list[tuple[int, float, float]]:
        """Recall the ``k`` nearest items, then rerank them with the cross-encoder.

        Returns ``(original_index, similarity, rerank_score)``, best first. The
        rows only serve this query and are removed again.
        """
        # Oracle stores an empty string as NULL, which cannot be embedded.
        present = [i for i, item in enumerate(items) if item.strip()]
        if not present:
            return []
        similarity = {i: 1.0 for i in present}
        if len(present) > k:
            run_id = uuid.uuid4().hex
            ids = self.add_items(session_id, None, [items[i] for i in present], run_id=run_id)
            try:
                found = self.search(query, k=k, run_id=run_id)
            finally:
                self.vs.delete(ids=ids)
            similarity = {present[int(hit.metadata["ord"])]: hit.score for hit in found}
        candidates = list(similarity)
        scores = reranker.probabilities(query, [items[i] for i in candidates])
        ranked = [(i, similarity[i], score) for i, score in zip(candidates, scores)]
        return sorted(ranked, key=lambda row: row[2], reverse=True)
