"""Post-tool hooks for Codex, Gemini CLI, and Qwen Code.

Each harness sends one JSON event on stdin and reads one JSON answer from
stdout. No answer keeps the original tool result, so every failure is silent
unless ORACLE_VECTOR_AGENT_DEBUG=1.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from typing import Any, Callable, Dict, NamedTuple, Optional, Tuple

import client

# Harness tool names mapped to the engine's tool families.
TOOLS = {
    "Bash": "bash",
    "run_shell_command": "bash",
    "read_file": "read",
    "read_many_files": "read",
    "grep_search": "grep",
    "search_file_content": "grep",
    "glob": "glob",
    "list_directory": "find",
}
# Gemini CLI and Qwen Code wrap command output in labels, and Gemini marks it as
# untrusted. Shape what is inside: the marks must survive, and a label in front
# of a JSON document would hide its format.
_WRAPPER_HEAD = re.compile(
    r"\A(?:<untrusted_context>\n)?(?:Command: .*\n)?(?:Directory: .*\n)?(?:Output(?: \([^)\n]*\))?: )?"
)
_WRAPPER_TAIL = re.compile(
    r"(?:\n(?:Error|Execution Error|Exit Code|Signal|Background PIDs|Process Group PGID): [^\n]*)*(?:\n</untrusted_context>)?\Z"
)
INTENT_MAX_AGE = 7 * 24 * 3600
TRANSCRIPT_TAIL_BYTES = 256 * 1024

Answer = Dict[str, Any]


def _text_of(content: Any) -> Optional[str]:
    """Read text-only tool content; ``None`` when it holds anything else."""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        content = [content]
    if not isinstance(content, list) or not content:
        return None
    parts = []
    for part in content:
        if isinstance(part, str):
            parts.append(part)
        elif isinstance(part, dict) and isinstance(part.get("text"), str):
            parts.append(part["text"])
        else:
            return None
    return "\n".join(parts)


def _codex_text(event: Dict[str, Any]) -> Optional[str]:
    response = event.get("tool_response")
    if isinstance(response, dict):
        return _text_of(response.get("content", response.get("output")))
    return _text_of(response)


def _llm_content(event: Dict[str, Any]) -> Optional[str]:
    response = event.get("tool_response")
    return _text_of(response.get("llmContent")) if isinstance(response, dict) else None


def _codex_answer(text: str) -> Answer:
    # Codex has no output rewrite; a blocking reason replaces the tool result.
    return {"decision": "block", "reason": text}


def _gemini_answer(text: str) -> Answer:
    # Gemini prefixes the reason with "Tool result blocked: ". Say what happened,
    # or the model reads a condensed result as a refused command.
    note = "nothing was blocked; the tool ran, and oracle-vector-agent condensed its output:\n"
    return {"decision": "deny", "reason": note + text, "suppressOutput": True}


def _qwen_answer(text: str) -> Answer:
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": {"llmContent": text}}}


class Harness(NamedTuple):
    read_text: Callable[[Dict[str, Any]], Optional[str]]
    answer: Callable[[str], Answer]


HARNESSES = {
    "codex": Harness(_codex_text, _codex_answer),
    "gemini": Harness(_llm_content, _gemini_answer),
    "qwen": Harness(_llm_content, _qwen_answer),
}
PROMPT_EVENTS = ("UserPromptSubmit", "BeforeAgent")
TOOL_EVENTS = ("PostToolUse", "AfterTool")


def _intent_path(session_id: str) -> Any:
    folder = client.run_dir() / "intents"
    folder.mkdir(exist_ok=True, mode=0o700)
    return folder / hashlib.sha256(session_id.encode()).hexdigest()[:16]


def save_intent(session_id: str, prompt: str) -> None:
    """Remember the prompt: tool events do not carry it."""
    path = _intent_path(session_id)
    path.write_text(prompt[:4000], encoding="utf-8")
    cutoff = time.time() - INTENT_MAX_AGE
    for old in path.parent.iterdir():
        if old.stat().st_mtime < cutoff:
            old.unlink()


def load_intent(session_id: str) -> str:
    path = _intent_path(session_id)
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _message(row: Any) -> Tuple[str, str]:
    """Return the role and text of one transcript row; both may be empty."""
    if not isinstance(row, dict):
        return "", ""
    for key in ("payload", "message"):
        if isinstance(row.get(key), dict):
            row = {"type": row.get("type"), **row[key]}
            break
    role = {"model": "assistant", "gemini": "assistant"}.get(
        str(row.get("role") or row.get("type")), str(row.get("role") or row.get("type"))
    )
    if role not in ("user", "assistant"):
        return "", ""
    content = row.get("content", row.get("parts"))
    if isinstance(content, str):
        return role, content.strip()
    parts = content if isinstance(content, list) else []
    texts = [p["text"] for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str) and not p.get("thought")]
    return role, "\n".join(texts).strip()


def last_said(transcript: Any) -> str:
    """What the agent wrote since the last prompt, from the harness's JSONL transcript.

    It names what the agent looks for now, which the prompt often does not.
    """
    if not isinstance(transcript, str) or not transcript.endswith(".jsonl"):
        return ""
    try:
        with open(transcript, "rb") as handle:
            size = handle.seek(0, 2)
            handle.seek(max(0, size - TRANSCRIPT_TAIL_BYTES))
            rows = handle.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    for line in reversed(rows):
        try:
            role, text = _message(json.loads(line))
        except ValueError:
            continue
        if text:
            return text if role == "assistant" else ""
    return ""


def unwrap(text: str) -> Tuple[str, str, str]:
    """Split a harness's own framing from the output: head, body, tail."""
    start = _WRAPPER_HEAD.match(text).end()  # type: ignore[union-attr]
    end = _WRAPPER_TAIL.search(text, start).start()  # type: ignore[union-attr]
    return text[:start], text[start:end], text[end:]


def _read_range(tool: str, arguments: Dict[str, Any]) -> Tuple[int, bool]:
    """Return the first line a read shows, and whether the model narrowed it."""
    if tool != "read":
        return 1, False
    if arguments.get("start_line") or arguments.get("end_line"):
        return int(arguments.get("start_line") or 1), True
    if arguments.get("offset") is not None or arguments.get("limit") is not None:
        return int(arguments.get("offset") or 0) + 1, True
    return 1, False


def tool_input(event: Dict[str, Any], text: str) -> Optional[Dict[str, Any]]:
    """Describe a harness tool call in the engine's terms."""
    name = str(event.get("tool_name") or "")
    tool = TOOLS.get(name)
    if tool is None:
        # Results of other MCP servers are shaped as plain output; ours are the
        # recall path and must reach the model as they are.
        if not re.match(r"mcp_", name) or "read_artifact" in name:
            return None
        tool = "mcp"
    arguments = event.get("tool_input")
    arguments = arguments if isinstance(arguments, dict) else {}
    first_line, ranged = _read_range(tool, arguments)
    return {
        "tool": tool,
        "text": text,
        # What an MCP result is depends on the tool that gave it.
        "command": {"bash": arguments.get("command"), "mcp": name}.get(tool),
        "path": arguments.get("file_path") or arguments.get("absolute_path") or arguments.get("path"),
        "tool_call_id": event.get("tool_use_id"),
        "first_line": first_line,
        "ranged": ranged,
        "purpose": arguments.get("description") if tool == "bash" else None,
        "cwd": event.get("cwd"),
    }


def answer(harness_name: str, event: Dict[str, Any]) -> Optional[Answer]:
    harness = HARNESSES[harness_name]
    session_id = str(event.get("session_id") or harness_name)
    kind = event.get("hook_event_name")
    if kind in PROMPT_EVENTS:
        save_intent(session_id, str(event.get("prompt") or ""))
        client.warm()
        return None
    if kind not in TOOL_EVENTS:
        return None
    text = harness.read_text(event)
    if text is None:
        return None
    head, body, tail = unwrap(text) if harness_name != "codex" else ("", text, "")
    described = tool_input(event, body)
    if described is None:
        return None
    said = last_said(event.get("transcript_path"))
    model = event.get("model")
    shaped = client.shape(
        described, session_id, load_intent(session_id), (head, tail), said, model if isinstance(model, str) else None
    )
    return harness.answer(shaped) if shaped is not None else None


def main(harness_name: str) -> int:
    try:
        result = answer(harness_name, json.load(sys.stdin))
    except Exception as exc:  # A hook must never break the tool call it follows.
        client.debug("{}: {}".format(type(exc).__name__, exc))
        return 0
    if result is not None:
        json.dump(result, sys.stdout)
    return 0
