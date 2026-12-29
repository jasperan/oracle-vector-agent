"""Entry point for the dependency-free commands harnesses start."""
from __future__ import annotations

import json
import sys

import client
import hooks
import mcp
import run


def main() -> int:
    command, arguments = sys.argv[1], sys.argv[2:]
    if command == "hook" and len(arguments) == 1 and arguments[0] in hooks.HARNESSES:
        return hooks.main(arguments[0])
    if command == "mcp":
        return mcp.main(arguments)
    if command == "run":
        return run.main(arguments)
    if command == "read" and len(arguments) == 1:
        answer = mcp.read_artifact({"ref": arguments[0]})
        print(answer["content"][0]["text"], file=sys.stderr if answer["isError"] else sys.stdout)
        return int(answer["isError"])
    if command == "intent-json":
        request = json.load(sys.stdin)
        hooks.save_intent(request["session_id"], request["prompt"])
        client.warm()
        return 0
    if command == "warm":
        client.warm()
        return 0
    if command == "shape-json":
        request = json.load(sys.stdin)
        text = client.shape(
            request["input"],
            request["session_id"],
            request["intent"],
            said=request.get("said") or "",
            model=request.get("model"),
        )
        json.dump({"text": text}, sys.stdout)
        return 0
    if command == "image-json":
        json.dump(client.request("fit_image", **json.load(sys.stdin)), sys.stdout)
        return 0
    if command == "expand-json":
        json.dump(mcp.read_artifact(json.load(sys.stdin)), sys.stdout)
        return 0
    print("usage: oracle-vector-agent hook {{{}}}".format(",".join(sorted(hooks.HARNESSES))), file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except client.Unavailable as exc:
        print("oracle-vector-agent: {}".format(exc), file=sys.stderr)
        sys.exit(1)
