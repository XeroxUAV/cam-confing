"""Run dependency-free browser protocol/unit tests when Node.js is available."""

import shutil
import subprocess
from pathlib import Path

import pytest


def test_browser_protocol_and_rotation_helpers() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js not installed")
    project = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [
            node,
            "--experimental-default-type=module",
            "--test",
            "tests/web/browser.test.mjs",
        ],
        cwd=project,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
