"""MCP over stdio: a recall server, or a proxy that shapes another server.

``mcp`` serves one tool, ``read_artifact``. ``mcp -- <command>`` starts another
MCP server and relays every message unchanged, except that text results of
``tools/call`` are shaped and ``read_artifact`` is added to the tool list.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import uuid
from typing import Any, Dict, List, Optional

import client

TOOL_NAME = "read_artifact"
TOOL = {
    "name": TOOL_NAME,
    "title": "Read omitted tool output",
    "description": (
        "Read lines that oracle-vector-agent omitted from an earlier tool result. "
        'Pass the reference from that result with a narrow line range, such as "local://000101.log:9-80".'
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "ref": {"type": "string", "description": "local://<id>.log:START-END"},
        },
        "required": ["ref"],
    },
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
}
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

Message = Dict[str, Any]


def _reply(message_id: Any, result: Any) -> Message:
    return {"jsonrpc": "2.0", "id": message_id, "result": result}


def _error(message_id: Any, code: int, text: str) -> Message:
    return {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": text}}


def read_artifact(arguments: Any) -> Dict[str, Any]:
    """Answer the recall tool; failures are tool errors the model can read."""
    ref = arguments.get("ref") if isinstance(arguments, dict) else None
    try:
        if not isinstance(ref, str):
            raise client.Unavailable("ref must be a string such as local://000101.log:9-80")
        found = client.request("read_artifact", ref=ref)
    except client.Unavailable as exc:
        return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    text = found["text"]
    if found["truncated"]:
        text += "\n[showing lines {start}-{end} of {total_lines}; request a later range for more]".format(**found)
    return {"content": [{"type": "text", "text": text}], "isError": False}


class Output:
    """Serializes writes: the proxy answers from two threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def send(self, message: Any) -> None:
        self.send_line(json.dumps(message).encode("ascii") + b"\n")

    def send_line(self, line: bytes) -> None:
        with self._lock:
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()


def _calls_recall(message: Any) -> bool:
    return (
        isinstance(message, dict)
        and message.get("method") == "tools/call"
        and (message.get("params") or {}).get("name") == TOOL_NAME
    )


def serve() -> int:
    """Serve ``read_artifact`` alone."""
    output = Output()
    for line in sys.stdin.buffer:
        try:
            message = json.loads(line)
        except ValueError:
            output.send(_error(None, -32700, "parse error"))
            continue
        if not isinstance(message, dict) or "id" not in message or "method" not in message:
            continue  # Notifications need no answer.
        message_id, method, params = message["id"], message["method"], message.get("params") or {}
        if method == "initialize":
            asked = params.get("protocolVersion")
            output.send(
                _reply(
                    message_id,
                    {
                        "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "oracle-vector-agent", "version": "0.5.1"},
                    },
                )
            )
        elif method == "ping":
            output.send(_reply(message_id, {}))
        elif method == "tools/list":
            output.send(_reply(message_id, {"tools": [TOOL]}))
        elif _calls_recall(message):
            output.send(_reply(message_id, read_artifact(params.get("arguments"))))
        elif method == "tools/call":
            output.send(_error(message_id, -32602, "unknown tool: {}".format(params.get("name"))))
        else:
            output.send(_error(message_id, -32601, "method not found: {}".format(method)))
    return 0


class Proxy:
    def __init__(self, command: List[str]):
        self.output = Output()
        self.session_id = "mcp-" + uuid.uuid4().hex[:12]
        self.pending: Dict[str, Message] = {}
        self.upstream = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def run(self) -> int:
        threading.Thread(target=self._relay_requests, daemon=True).start()
        assert self.upstream.stdout is not None
        for line in self.upstream.stdout:
            self.output.send_line(self._response(line))
        return self.upstream.wait()

    def _relay_requests(self) -> None:
        assert self.upstream.stdin is not None
        for line in sys.stdin.buffer:
            try:
                message = json.loads(line)
            except ValueError:
                message = None
            if _calls_recall(message):
                # Off this thread: a slow database must not stall other calls.
                threading.Thread(target=self._answer_recall, args=(message,), daemon=True).start()
                continue
            if isinstance(message, dict) and message.get("method") in ("tools/call", "tools/list"):
                self.pending[json.dumps(message.get("id"))] = message
            try:
                self.upstream.stdin.write(line)
                self.upstream.stdin.flush()
            except OSError:
                break
        try:
            self.upstream.stdin.close()
        except OSError:
            pass

    def _answer_recall(self, message: Message) -> None:
        params = message.get("params") or {}
        self.output.send(_reply(message.get("id"), read_artifact(params.get("arguments"))))

    def _response(self, line: bytes) -> bytes:
        """Return the line to forward; the original bytes unless we changed it."""
        try:
            message = json.loads(line)
        except ValueError:
            return line
        if not isinstance(message, dict) or "method" in message:
            return line
        asked = self.pending.pop(json.dumps(message.get("id")), None)
        result = message.get("result")
        if asked is None or not isinstance(result, dict):
            return line
        if asked["method"] == "tools/list":
            # Listed once, on the last page.
            if result.get("nextCursor") or not isinstance(result.get("tools"), list):
                return line
            result["tools"].append(TOOL)
        elif not self._shape(asked.get("params") or {}, result):
            return line
        return json.dumps(message).encode("ascii") + b"\n"

    def _shape(self, params: Dict[str, Any], result: Dict[str, Any]) -> bool:
        content = result.get("content")
        if not isinstance(content, list):
            return False
        changed = False
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "text" or not isinstance(block.get("text"), str):
                continue
            given = params.get("arguments") or {}
            path = given.get("path") if isinstance(given, dict) else None
            described = {
                "tool": "mcp",
                "text": block["text"],
                "path": path if isinstance(path, str) else None,
                "command": params.get("name"),
            }
            intent = "{} {}".format(params.get("name") or "", json.dumps(given)[:500])
            try:
                shaped = client.shape(described, self.session_id, intent)
            except client.Unavailable as exc:
                client.debug(str(exc))
                return changed
            if shaped is not None:
                block["text"] = shaped
                changed = True
        # Clients may show structured output instead of the text it duplicates.
        if changed:
            result.pop("structuredContent", None)
        return changed


def main(arguments: List[str]) -> int:
    command: Optional[List[str]] = None
    if arguments and arguments[0] == "--":
        command = arguments[1:]
    if arguments and not command:
        print("usage: oracle-vector-agent mcp [-- <mcp server command> ...]", file=sys.stderr)
        return 2
    try:
        client.warm()
    except (client.Unavailable, OSError) as exc:
        client.debug(str(exc))
    if command is None:
        return serve()
    try:
        code = Proxy(command).run()
    except OSError as exc:
        print("oracle-vector-agent: cannot start {}: {}".format(command[0], exc), file=sys.stderr)
        return 127
    sys.stdout.flush()
    os._exit(code & 0xFF)
