"""Real-launcher harness for static and dynamic context delivery.

Each scenario runs the real ``topsailai_launch_agent`` entry point twice against
one workspace: once with ``context_delivery.mode: static`` and once with
``dynamic``. The launched driver is a small recording script that captures what
the launcher actually delivered, so the comparison is made on the bytes the
agent would have received rather than on the launcher's own bookkeeping.

Author: DawsonLin
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

CLI_WORKSPACE = Path(__file__).resolve().parents[2]
SRC_ROOT = Path(__file__).resolve().parents[4]
LAUNCHER_PATH = CLI_WORKSPACE / "topsailai_launch_agent.py"

#: Basename the launcher gives its assembled context file under ``.tmp``.
CONTEXT_FILE_PATTERN = re.compile(
    r"^TOPSAILAI_CONTEXT_USER_MESSAGE\.\d{14}\.data$"
)

#: Environment variables that would let the caller's shell leak into a scenario.
_SCRUBBED_VARIABLES = (
    "TOPSAILAI_CONTEXT_USER_MESSAGE",
    "TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT",
    "TOPSAILAI_CONTEXT_LOAD_USER_MD_ENABLED",
    "TOPSAILAI_PROJECT_WORKSPACE",
    "TOPSAILAI_PROJECT_FOLDER",
    "TOPSAILAI_AGENT_DRIVER",
    "TOPSAILAI_SESSION_ID",
    "SESSION_ID",
    "ENV_PROMPT",
)

_DRIVER_SOURCE = '''"""Record what the launcher delivered to this driver process."""

import json
import os
import re
import subprocess
import sys

from topsailai.context import prompt_env
from topsailai.utils.env_tool import EnvReaderInstance

_CONTEXT_FILE_PATTERN = re.compile(
    r"^TOPSAILAI_CONTEXT_USER_MESSAGE\\.\\d{14}\\.data$"
)


def main() -> None:
    """Write the delivered observation, temporary files and environment fragment."""
    script = os.environ.get("TOPSAILAI_OBTAIN_ENV_PROMPT_SCRIPT", "")
    workspace = os.environ.get("TOPSAILAI_PROJECT_WORKSPACE", "")
    tmp_dir = os.path.join(workspace, ".tmp")
    tmp_files = []
    if os.path.isdir(tmp_dir):
        tmp_files = sorted(
            name for name in os.listdir(tmp_dir)
            if _CONTEXT_FILE_PATTERN.match(name)
        )
    record = {
        "context_user_message_env": os.environ.get(
            "TOPSAILAI_CONTEXT_USER_MESSAGE", ""
        ),
        "obtain_env_prompt_script": script,
        "user_observation": EnvReaderInstance.context_user_message_content,
        "env_script_fragment": prompt_env.get_prompt_by_env_script(),
        "env_prompt": prompt_env.generate_prompt_for_env(),
        "tmp_context_files": tmp_files,
    }
    if script:
        completed = subprocess.run(
            script, shell=True, capture_output=True, text=True
        )
        record["script_returncode"] = completed.returncode
        record["script_stdout"] = completed.stdout
        record["script_stderr"] = completed.stderr
    with open(sys.argv[1], "w", encoding="utf-8") as handle:
        json.dump(record, handle)


main()
'''


def _resolve_python_interpreter() -> str:
    """Resolve a usable Python interpreter for the launcher subprocess."""
    candidates = (
        getattr(sys, "executable", ""),
        getattr(sys, "_base_executable", ""),
    )
    for candidate in candidates:
        path = Path(candidate) if candidate else None
        if path and path.exists() and path.name.lower().startswith("python"):
            return str(path)
    for name in ("python3", "python"):
        resolved = shutil.which(name)
        if resolved:
            return resolved
    raise RuntimeError("No usable Python interpreter found")


class ContextDeliveryScenario:
    """Own one workspace and the records of its static and dynamic launches."""

    def __init__(self, tmp_path: Path):
        """Create the workspace, the recording driver and the isolated home."""
        self.root = tmp_path
        self.home = tmp_path / "topsailai-home"
        self.workspace = tmp_path / "workspace"
        self.records_dir = tmp_path / "records"
        for folder in (self.home, self.workspace, self.records_dir):
            folder.mkdir(parents=True)
        self.python = _resolve_python_interpreter()
        self.driver = tmp_path / "record_driver.py"
        self.driver.write_text(_DRIVER_SOURCE, encoding="utf-8")
        (self.workspace / "base.md").write_text("BASE-CONTEXT", encoding="utf-8")
        (self.workspace / "item.md").write_text("ITEM-CONTEXT", encoding="utf-8")
        self.records: dict[str, dict[str, Any]] = {}
        self.launch_output: dict[str, str] = {}

    def _write_settings(self, mode: str) -> None:
        """Write settings.yaml selecting one context delivery mode."""
        record_path = self.records_dir / f"{mode}.json"
        settings_dir = self.workspace / ".topsailai"
        settings_dir.mkdir(exist_ok=True)
        lines = [
            f'ai_agent_driver: "{self.python} {self.driver} {record_path}"',
            'workspace: "."',
            "context_delivery:",
            f"  mode: {mode}",
            f'  script: "{self.python} {LAUNCHER_PATH}"',
            "context:",
            "  _:",
            '    - "base.md"',
            "  default:",
            '    - "item.md"',
            "environment:",
            "  _: {}",
            "  default: {}",
        ]
        (settings_dir / "settings.yaml").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )

    def _environment(self) -> dict[str, str]:
        """Build a scenario-local environment free of caller context settings."""
        environment = os.environ.copy()
        for name in _SCRUBBED_VARIABLES:
            environment.pop(name, None)
        environment.update(
            {
                "HOME": str(self.root / "user-home"),
                "TOPSAILAI_HOME": str(self.home),
                "PWD": str(self.workspace),
                "TOPSAILAI_PWD": str(self.workspace),
                "PYTHONPATH": f"{CLI_WORKSPACE}{os.pathsep}{SRC_ROOT}",
            }
        )
        Path(environment["HOME"]).mkdir(exist_ok=True)
        return environment

    def launch(self, mode: str) -> None:
        """Run the real launcher once in the requested delivery mode."""
        self._write_settings(mode)
        completed = subprocess.run(
            [
                self.python,
                str(LAUNCHER_PATH),
                "--subprocess",
                "--item",
                "default",
            ],
            cwd=self.workspace,
            env=self._environment(),
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        self.launch_output[mode] = completed.stdout + completed.stderr
        assert completed.returncode == 0, self.launch_output[mode]
        record_path = self.records_dir / f"{mode}.json"
        assert record_path.is_file(), self.launch_output[mode]
        self.records[mode] = json.loads(record_path.read_text(encoding="utf-8"))

    def record(self, mode: str) -> dict[str, Any]:
        """Return the driver record of one completed launch."""
        assert mode in self.records, f"{mode} launch has not run"
        return self.records[mode]

    def dynamic_command(self) -> list[str]:
        """Return the dynamic mode's environment prompt command as argv."""
        return shlex.split(self.record("dynamic")["obtain_env_prompt_script"])

    def rewrite_source(self, name: str, content: str) -> None:
        """Rewrite one context source document while the session is running."""
        (self.workspace / name).write_text(content, encoding="utf-8")

    def run_dynamic_command(self) -> str:
        """Run the dynamic command once more and return its stdout."""
        completed = subprocess.run(
            self.dynamic_command(),
            cwd=self.workspace,
            env=self._environment(),
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        assert completed.returncode == 0, completed.stderr
        return completed.stdout
