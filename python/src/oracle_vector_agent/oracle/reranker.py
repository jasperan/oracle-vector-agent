"""In-database ONNX cross-encoder reranker.

The model is loaded into Oracle with ``DBMS_VECTOR.LOAD_ONNX_MODEL`` (for
example via ``onnx2oracle load --from-huggingface cross-encoder/ms-marco-MiniLM-L-12-v2
--task reranker --name MS_MARCO_MINILM_L_12_V2``).  Scoring uses Oracle's
``PREDICTION(model USING :query AS DATA1, :document AS DATA2)``; documents are
batched through ``JSON_TABLE`` so one round trip ranks a whole candidate set.
"""
from __future__ import annotations

import json
import math
from typing import Any

from .config import acquire, fit_bytes

DEFAULT_RERANKER_MODEL = "MS_MARCO_MINILM_L_12_V2"
DEFAULT_EMBEDDER_MODEL = "ALL_MINILM_L6_V2"
# JSON_TABLE yields NULL for items wider than its VARCHAR2(4000) column.
MAX_ITEM_BYTES = 4000
NULL_SCORE = -20.0


def sigmoid(x: float) -> float:
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


def model_exists(conn: Any, model_name: str) -> bool:
    with acquire(conn) as c:
        cur = c.cursor()
        cur.execute(
            "SELECT COUNT(*) FROM user_mining_models WHERE UPPER(model_name) = UPPER(:name)",
            name=model_name,
        )
        return int(cur.fetchone()[0]) > 0


def model_size_bytes(conn: Any, model_name: str) -> int | None:
    with acquire(conn) as c:
        cur = c.cursor()
        cur.execute(
            "SELECT model_size FROM user_mining_models WHERE UPPER(model_name) = UPPER(:name)",
            name=model_name,
        )
        row = cur.fetchone()
        return int(row[0]) if row and row[0] is not None else None


class OracleOnnxReranker:
    """Score documents against a query with a cross-encoder inside Oracle."""

    def __init__(
        self,
        conn: Any,
        model_name: str = DEFAULT_RERANKER_MODEL,
        *,
        temperature: float = 3.3,
        max_query_chars: int = 2000,
        batch_size: int = 100,
        neutral_score: float = 0.5,
    ):
        self.conn = conn
        self.model_name = model_name
        self.temperature = temperature
        self.max_query_chars = max_query_chars
        self.batch_size = batch_size
        self.neutral_score = neutral_score
        self._validate_model()

    def _validate_model(self) -> None:
        # Keep the error early and actionable when a model is missing.
        if not model_exists(self.conn, self.model_name):
            raise RuntimeError(
                f"Oracle mining model {self.model_name!r} is not registered in this schema. "
                "Load it with onnx2oracle (reranker task) before using the plugin."
            )

    def _batch_sql(self) -> str:
        # Model names come from trusted configuration, but validate the identifier
        # shape anyway so a bad env value can never become SQL injection.
        name = self.model_name
        if not name.replace("_", "").isalnum() or not name[0].isalpha():
            raise ValueError(f"Invalid Oracle model name: {name!r}")
        return f"""
            SELECT jt.ord,
                   PREDICTION({name} USING :q AS DATA1, jt.item AS DATA2)
            FROM json_table(:items, '$[*]'
                 COLUMNS (ord FOR ORDINALITY, item VARCHAR2(4000) PATH '$')) jt
            ORDER BY jt.ord
        """

    def raw_scores(self, query: str, documents: list[str]) -> list[float]:
        if not documents:
            return []
        if not query or not query.strip():
            return [0.0] * len(documents)
        q = query.strip()[: self.max_query_chars]
        prepared = [fit_bytes(doc, MAX_ITEM_BYTES) for doc in documents]

        results: list[float] = []
        sql = self._batch_sql()
        with acquire(self.conn) as c:
            cur = c.cursor()
            for start in range(0, len(prepared), self.batch_size):
                chunk = prepared[start : start + self.batch_size]
                cur.execute(sql, q=q, items=json.dumps(chunk, ensure_ascii=False))
                # Oracle reads an empty string as NULL and scores it NULL.
                results.extend(NULL_SCORE if row[1] is None else float(row[1]) for row in cur)
        return results

    def probabilities(self, query: str, documents: list[str]) -> list[float]:
        if not documents:
            return []
        if not query or not query.strip():
            return [self.neutral_score] * len(documents)
        raw = self.raw_scores(query, documents)
        return [sigmoid(value / self.temperature) for value in raw]
