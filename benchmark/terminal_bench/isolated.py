"""Start the plugin's worker with every task container as a project of its own.

All tasks live in `/app` and share one database, and the plugin knows a project
by its path. Without this, a task would be shown the test results and the fixes
of other tasks, and of an earlier attempt at the same one.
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
