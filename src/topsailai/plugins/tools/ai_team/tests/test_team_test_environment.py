"""Regression tests for the isolated team_test member endpoint."""

import os
import subprocess
from pathlib import Path


PROJECT_ROOT = Path(__file__).parents[1]
ENV_FILE = PROJECT_ROOT / "tests" / "fixtures" / "team_test" / "ds-dev.env"


def _source_env(endpoint: str | None) -> subprocess.CompletedProcess[str]:
    """Source the real fixture env in a clean child shell."""
    environment = {"PATH": os.environ["PATH"]}
    if endpoint is not None:
        environment["OPENAI_API_BASE"] = endpoint
    return subprocess.run(
        ["bash", "-c", f"set -e; source {ENV_FILE}; printf '%s|%s|%s\\n' \"$OPENAI_API_BASE\" \"$OPENAI_BASE_URL\" \"$OPENAI_MODEL\""],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


def test_member_env_inherits_mock_endpoint_and_uses_member_model():
    """The member fixture receives the manager's dynamic mock endpoint."""
    result = _source_env("http://127.0.0.1:43123/v1")
    assert result.returncode == 0
    assert result.stdout.strip() == "http://127.0.0.1:43123/v1|http://127.0.0.1:43123/v1|bdd-member"


def test_member_env_fails_closed_without_endpoint():
    """The fixture must never silently use a real provider."""
    result = _source_env(None)
    assert result.returncode != 0
    assert "OPENAI_API_BASE must point to the mock LLM server" in result.stderr
