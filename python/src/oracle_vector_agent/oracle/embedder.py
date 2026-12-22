"""In-database ONNX embedding adapter for LangChain."""
from __future__ import annotations

import json
from typing import Any

from langchain_core.embeddings import Embeddings

from .config import acquire, fit_bytes
from .reranker import DEFAULT_EMBEDDER_MODEL, MAX_ITEM_BYTES, model_exists


class OracleOnnxEmbedder(Embeddings):
    """Calls ``VECTOR_EMBEDDING(model USING text AS DATA)`` in Oracle."""

    def __init__(
        self,
        conn: Any,
        model_name: str = DEFAULT_EMBEDDER_MODEL,
        *,
        batch_size: int = 100,
    ):
        self.conn = conn
        self.model_name = model_name
        self.batch_size = batch_size
        self._dimension: int | None = None
        if not model_exists(conn, model_name):
            raise RuntimeError(
                f"Oracle embedding model {model_name!r} is not registered in this schema. "
                "Load it with onnx2oracle (embedding task)."
            )

    def _model_identifier(self) -> str:
        name = self.model_name
        if not name.replace("_", "").isalnum() or not name[0].isalpha():
            raise ValueError(f"Invalid Oracle model name: {name!r}")
        return name

    def _batch_sql(self) -> str:
        return f"""
            SELECT jt.ord,
                   VECTOR_EMBEDDING({self._model_identifier()} USING jt.item AS DATA)
            FROM json_table(:items, '$[*]'
                 COLUMNS (ord FOR ORDINALITY, item VARCHAR2(4000) PATH '$')) jt
            ORDER BY jt.ord
        """

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        # A blank keeps empty texts embeddable: Oracle reads '' as NULL.
        prepared = [fit_bytes(text, MAX_ITEM_BYTES) or " " for text in texts]
        out: list[list[float]] = []
        sql = self._batch_sql()
        with acquire(self.conn) as c:
            cur = c.cursor()
            for start in range(0, len(prepared), self.batch_size):
                chunk = prepared[start : start + self.batch_size]
                cur.execute(sql, items=json.dumps(chunk, ensure_ascii=False))
                for row in cur.fetchall():
                    vec = row[1]
                    values = [float(x) for x in vec]
                    out.append(values)
        if out and self._dimension is None:
            self._dimension = len(out[0])
        return out

    # LangChain Embeddings protocol -----------------------------------------
    def embed_query(self, text: str) -> list[float]:
        return self.embed_texts([text])[0]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self.embed_texts(texts)

    @property
    def embedding_dimension(self) -> int:
        if self._dimension is None:
            self.embed_query("dimension probe")
        assert self._dimension is not None
        return self._dimension
