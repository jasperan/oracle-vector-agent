"""High-level facade over shaping, ranking, compaction, and memory."""
from __future__ import annotations

import logging
import os
import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from . import progress, workspace
from .compaction import DEFAULT_TARGET_TOKENS, RECENT_STEPS, CompactionPlan, apply_plan, plan_compaction
from .conversation import call_context
from .documents import NOTEBOOK, open_document
from .images import Fitted, fit
from .misses import RecentCuts
from .oracle import OracleArtifactStore, OracleConfig, OracleOnnxReranker, OracleSink, ensure_schema
from .oracle.config import ENV_PREFIX
from .oracle.store import IMAGE_STEP, RECALL_TOOL, REOPEN_TOOL
from .scorer import DEFAULT_ALPHA, DEFAULT_TEMPERATURE, BlendedScorer
from .shaping.shape import shape_tool_result
from .shaping.types import CallContext, ShapeInput, ShapeOutcome
from .text import parse_artifact_ref
from .tokens import count_tokens, tokens_for

logger = logging.getLogger(__name__)

RECALL_MAX_CHARS = 12_000
RECALL_MAX_LINES = 500


def _known(**values: Any) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


class VectorAgent:
    """Context shaping for one Oracle schema.

    ``oracledb`` provides artifacts, telemetry, and the in-database reranker.
    ``enable_vector`` adds ``langchain-oracledb`` recall and ``enable_memory``
    adds Oracle Agent Memory; both cost startup time.
    """

    def __init__(
        self,
        config: OracleConfig | None = None,
        *,
        conn: Any | None = None,
        session_id: str = "default",
        reranker_model: str | None = None,
        embedder_model: str | None = None,
        alpha: float = DEFAULT_ALPHA,
        temperature: float = DEFAULT_TEMPERATURE,
        max_rerank_items: int = 0,
        enable_vector: bool = True,
        vector_threshold: int = 40,
        enable_memory: bool = True,
        memory_store_id: str = "VECTOR_AGENT",
    ):
        self._owns_conn = conn is None
        if conn is None:
            config = config or OracleConfig.from_env()
            conn = config.connect()
        defaults = config or OracleConfig(user="", password="", dsn="")
        self.conn = conn
        self.session_id = session_id
        self.reranker_model = reranker_model or defaults.reranker_model
        self.embedder_model = embedder_model or defaults.embedder_model
        self.vector_threshold = vector_threshold
        try:
            ensure_schema(conn)
            self.store = OracleArtifactStore(conn)
            self.reranker = OracleOnnxReranker(conn, model_name=self.reranker_model)
            self.scorer = BlendedScorer(
                self.reranker, alpha=alpha, temperature=temperature, max_items=max_rerank_items
            )
            self.vector = self._open_vector() if enable_vector else None
            self.memory = self._open_memory(memory_store_id) if enable_memory else None
        except Exception:
            self._close_conn()
            raise
        self._remembered: dict[str, CallContext] = {}
        # What the ranker can later be trained on. It stays in this database.
        self._cuts = RecentCuts() if os.environ.get(f"{ENV_PREFIX}LEARN") != "0" else None

    def _open_vector(self) -> Any:
        from .oracle.embedder import OracleOnnxEmbedder
        from .oracle.vector import OracleVectorIndex

        return OracleVectorIndex(self.conn, OracleOnnxEmbedder(self.conn, model_name=self.embedder_model))

    def _open_memory(self, store_id: str) -> Any:
        from .oracle.oamp import OracleMemoryAdapter

        try:
            return OracleMemoryAdapter(
                self.conn, reranker=self.reranker, store_id=store_id, embedder_model=self.embedder_model
            )
        except Exception:
            logger.warning("Oracle Agent Memory is unavailable; continuing without it", exc_info=True)
            return None

    def shape(
        self,
        value: ShapeInput | Mapping[str, Any],
        *,
        messages: Sequence[Any] | None = None,
        intent: str | None = None,
        session_id: str | None = None,
        input_price: float | None = None,
        model: str | None = None,
    ) -> ShapeOutcome:
        """Shape one tool result and store the original in Oracle.

        ``input_price`` is the model's price in USD per million input tokens,
        used by ``stats``. ``model`` is its name, which decides how many
        characters count as a token. Raises when the original cannot be stored;
        keep the raw result then.
        """
        input_ = ShapeInput.parse(value)
        given = input_.text
        sid = session_id or self.session_id
        call_id = input_.tool_call_id or f"call-{uuid.uuid4().hex[:12]}"
        source = input_.command or input_.path or input_.tool
        document = open_document(input_)
        # Counted from its text on: what the harness showed was no use to anyone.
        input_ = document or input_
        context = call_context(messages or [], source, intent, input_.purpose)
        sink = OracleSink(self.store, sid, call_id, model)
        outcome = shape_tool_result(input_, context, self.scorer, sink)
        # A notebook that stays whole is better as the harness showed it.
        if document and (outcome.steps or not input_.path.endswith(NOTEBOOK)):
            outcome.steps.append("document")
        if outcome.artifact_ref and sink.saved != given:
            outcome.original = sink.saved
        artifact_id = parse_artifact_ref(outcome.artifact_ref)[0] if outcome.artifact_ref else None
        if artifact_id is None:
            self.record_reopened(input_, session_id=sid)
        if note := self.observe(input_, session_id=sid):
            outcome.text = f"{note}\n{outcome.text}"
            outcome.steps.append("progress")
        before = outcome.in_tokens = count_tokens(input_.text, model)
        after = outcome.out_tokens = count_tokens(outcome.text, model)
        if input_.shown_chars is not None:
            before = min(before, tokens_for(input_.shown_chars, model))
            after = min(after, before)
        stats = {**outcome.stats, **_known(input_price=input_price, model=model)}
        place = workspace.locate(input_.cwd) if outcome.artifact_ref else None
        try:
            self.store.record_event(
                sid, call_id, input_.tool, source, before, after, outcome.steps, stats,
                artifact_id=artifact_id,
                project=place.project if place else None,
                query=context.question if artifact_id is not None and self._cuts else None,
                kept=outcome.kept,
                ranker=self.reranker_model,
            )
            if self._cuts and artifact_id is not None:
                self._cuts.add(sid, input_, artifact_id, sink.saved, outcome.kept)
            if self.memory is not None and self._remembered.get(sid) != context:
                self.memory.remember_call_context(sid, context)
                self._remembered[sid] = context
        except Exception:
            # Telemetry and memory must not cost the caller a finished result.
            logger.warning("could not record a shaping event", exc_info=True)
        return outcome

    def fit_image(
        self,
        data: str,
        *,
        path: str | None = None,
        tool_call_id: str | None = None,
        session_id: str | None = None,
        input_price: float | None = None,
        model: str | None = None,
    ) -> Fitted | None:
        """Return a smaller picture that shows the same, or ``None`` to keep this one."""
        fitted = fit(data, model)
        if fitted is None:
            return None
        try:
            self.store.record_event(
                session_id or self.session_id, tool_call_id, "read", path, fitted.in_tokens, fitted.out_tokens,
                [IMAGE_STEP], _known(input_price=input_price, model=model),
            )
        except Exception:
            logger.warning("could not record a picture", exc_info=True)
        return fitted

    def observe(self, value: ShapeInput | Mapping[str, Any], *, session_id: str | None = None) -> str:
        """Compare a check, such as a test run, with its previous run.

        Returns a note for the model, or an empty string. Needs the complete
        output, the command, and the working directory.
        """
        try:
            return progress.observe(ShapeInput.parse(value), session_id or self.session_id, self.store)
        except Exception:
            logger.warning("could not compare a check with its last run", exc_info=True)
            return ""

    def rank_items(
        self, items: list[str], *, query: str = "", session_id: str | None = None
    ) -> list[float]:
        """Score items against a query, with vector recall for long lists."""
        if self.vector is not None and query.strip() and len(items) > self.vector_threshold:
            floor = 0.0
            scores = [floor] * len(items)
            ranked = self.vector.two_stage_rank(
                query, items, self.reranker, k=min(24, len(items)), session_id=session_id or self.session_id
            )
            for index, _similarity, score in ranked:
                scores[index] = score
            return scores
        return self.scorer.score(items, CallContext(intent=query))

    def record_recall(
        self,
        ref: str,
        chars: int,
        *,
        session_id: str | None = None,
        input_price: float | None = None,
        model: str | None = None,
    ) -> None:
        """Count omitted text that the model read after all against the savings.

        Without a ``model``, it counts like the cut it takes back.
        """
        try:
            artifact_id = parse_artifact_ref(ref)[0]
            model = model or self.store.cut_model(artifact_id)
            self.store.record_event(
                session_id or self.session_id, None, RECALL_TOOL, ref, 0, tokens_for(chars, model), [],
                _known(input_price=input_price, model=model),
                artifact_id=artifact_id,
            )
        except Exception:
            logger.warning("could not record a recall", exc_info=True)

    def record_reopened(self, value: ShapeInput | Mapping[str, Any], *, session_id: str | None = None) -> None:
        """Note which omitted lines a read shows after all, to train the ranker on."""
        if self._cuts is None:
            return
        sid = session_id or self.session_id
        try:
            for ref in self._cuts.reopened(sid, ShapeInput.parse(value)):
                self.store.record_event(
                    sid, None, REOPEN_TOOL, ref, 0, 0, [], {}, artifact_id=parse_artifact_ref(ref)[0]
                )
        except Exception:
            logger.warning("could not record reopened lines", exc_info=True)

    def read_artifact(
        self,
        ref: str,
        *,
        offset: int | None = None,
        limit: int | None = None,
        for_model: bool = False,
        input_price: float | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        """Return stored lines for ``local://<id>.log[:start-end]``.

        ``offset`` and ``limit`` page inside the range the reference names.
        ``for_model`` counts the returned text against the savings.
        """
        artifact_id, start, end = parse_artifact_ref(ref)
        artifact = self.store.get_artifact(artifact_id)
        if artifact is None:
            raise ValueError(f"artifact not found: {ref}")
        lines = artifact.text.split("\n")
        first = (start or 1) + (max(1, offset) - 1 if offset else 0)
        last = min(end or len(lines), len(lines), first + min(limit or RECALL_MAX_LINES, RECALL_MAX_LINES) - 1)
        if not 1 <= first <= len(lines):
            raise ValueError(f"line {first} is outside the artifact ({len(lines)} lines)")
        selected: list[str] = []
        used = 0
        for line in lines[first - 1 : last]:
            if selected and used + len(line) > RECALL_MAX_CHARS:
                break
            if len(line) > RECALL_MAX_CHARS:
                line = f"{line[:RECALL_MAX_CHARS]} … [+{len(line) - RECALL_MAX_CHARS} chars]"
            selected.append(line)
            used += len(line) + 1
        shown = first + len(selected) - 1
        text = "\n".join(selected)
        if for_model:
            self.record_recall(
                ref, len(text), session_id=artifact.session_id, input_price=input_price, model=model
            )
        return {
            "ref": ref,
            "text": text,
            "start": first,
            "end": shown,
            "total_lines": len(lines),
            "truncated": shown < min(end or len(lines), len(lines)),
        }

    def compact(
        self,
        messages: Sequence[Any],
        *,
        query: str | None = None,
        target_tokens: int = DEFAULT_TARGET_TOKENS,
        protected_steps: int = RECENT_STEPS,
        session_id: str | None = None,
        model: str | None = None,
    ) -> tuple[list[Any], CompactionPlan]:
        """Return the compacted conversation and the plan behind it.

        ``model`` is the name of the model that will read it, for its token size.
        """
        plan = plan_compaction(
            messages,
            scorer=self.scorer,
            query=query,
            target_tokens=target_tokens,
            protected_steps=protected_steps,
            model=model,
        )
        sid = session_id or self.session_id
        summary = plan.summary()
        try:
            self.store.save_compaction(sid, target_tokens, plan.tokens_before, plan.tokens_after, summary)
            if self.memory is not None and (plan.compact or plan.drop):
                self.memory.remember_compaction(sid, summary)
        except Exception:
            logger.warning("could not record a compaction plan", exc_info=True)
        return apply_plan(plan), plan

    def recall(self, query: str, *, session_id: str | None = None, max_results: int = 8) -> list[dict[str, Any]]:
        if self.memory is None:
            return []
        return self.memory.recall(query, session_id or self.session_id, max_results=max_results)

    def stats(self, session_id: str | None = None) -> dict[str, Any]:
        return self.store.stats(session_id or self.session_id)

    def close(self) -> None:
        if self.memory is not None:
            self.memory.close()
        self._close_conn()

    def _close_conn(self) -> None:
        if self._owns_conn:
            try:
                self.conn.close()
            except Exception:
                logger.debug("closing a broken connection failed", exc_info=True)


class ShapedTool:
    """Wrap a Python tool function so its text result is shaped."""

    def __init__(
        self,
        agent: VectorAgent,
        *,
        tool: str,
        session_id: str | None = None,
        messages: Callable[[], Sequence[Any]] | None = None,
    ):
        self.agent = agent
        self.tool = tool
        self.session_id = session_id
        self.messages = messages

    def __call__(self, fn: Callable[..., str]) -> Callable[..., str]:
        def wrapped(*args: Any, **kwargs: Any) -> str:
            text = fn(*args, **kwargs)
            input_ = ShapeInput(tool=self.tool, text=text, command=kwargs.get("command"), path=kwargs.get("path"))
            try:
                return self.agent.shape(
                    input_, messages=self.messages() if self.messages else None, session_id=self.session_id
                ).text
            except Exception:
                logger.warning("shaping failed; returning the original result", exc_info=True)
                return text

        return wrapped
