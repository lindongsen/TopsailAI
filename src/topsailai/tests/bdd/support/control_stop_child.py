"""Run the real control server so a stop request can end a real process.

The ``stop`` action calls ``os._exit``, so it cannot be exercised inside the
pytest process: doing so would terminate the test run instead of the agent.
This child starts the production ``ControlServer`` with the production handler
registry and then serves until a stop request ends it, which keeps the exit
inside the assertion boundary without replacing any production component.

Author: DawsonLin
Email: lin_dongsen@126.com
Created: 2026-12-07
Purpose: Host a real control server in its own process for stop scenarios
"""

import json
import os
import sys
import time
from pathlib import Path


def main() -> int:
    """Start the real server, publish readiness, and serve until stopped."""
    request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    socket_path = request["socket_path"]
    session_id = request["session_id"]
    task_folder = request["task_folder"]
    ready_path = Path(request["ready_path"])

    from topsailai.workspace.control_channel.handler import ControlHandlerRegistry
    from topsailai.workspace.control_channel.protocol import ControlContext
    from topsailai.workspace.control_channel.server import ControlServer
    from topsailai.workspace.control_handlers import register_control_handlers

    registry = ControlHandlerRegistry()
    register_control_handlers(registry)
    # A pristine tree has no stop handler, so this assertion is what makes the
    # scenario fail there instead of silently passing on an absent feature.
    assert registry.is_registered("stop"), registry.list_actions()

    context = ControlContext(
        session_id=session_id,
        pid=os.getpid(),
        task_folder=task_folder,
    )
    server = ControlServer(socket_path, registry, context, timeout=0.1)
    server.start()
    assert server.is_running()

    ready_path.write_text(
        json.dumps({"pid": os.getpid(), "socket_path": socket_path}),
        encoding="utf-8",
    )
    # The accept loop runs on a daemon thread, so the main thread must stay
    # alive. A stop request ends the process from the connection thread.
    while True:
        time.sleep(0.05)


if __name__ == "__main__":
    sys.exit(main())
