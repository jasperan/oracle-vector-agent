"""Start the plugin's worker with every task container as a project of its own.

All containers share one database, and the plugin knows a repository again in
another container. Without this, an attempt at a task would be shown the fixes
of an earlier one. Version 0.5.0, which was measured, knew a project only by its
path, and all tasks live in `/app`.
"""

import socket
import sys

from oracle_vector_agent.cli import main
from oracle_vector_agent.oracle.store import OracleArtifactStore as Store


def apart(name: str, position: int) -> None:
    original = getattr(Store, name)

    def wrapped(self, *args, **kwargs):
        place = f"{socket.gethostname()}:{args[position]}"
        return original(self, *args[:position], place, *args[position + 1 :], **kwargs)

    setattr(Store, name, wrapped)


apart("last_run", 0)
apart("save_run", 1)
apart("save_fix", 0)
apart("find_fix", 0)
sys.exit(main())
