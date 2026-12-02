"""A data folder the app cannot create must name the folder, not crash silently.

Seen in the wild as the shell's banner "Backend exited unexpectedly (exit code
1). Last output: PermissionError: [WinError 5] Access is denied:
'C:\\Users\\<user>\\AppData\\Roaming\\OmniVoice'" — the backend died at import,
before logging existed, and the user had no folder, no reason, and no next step.
A launcher that runs Sado inside a restricted sandbox/profile produces exactly
that denial even though the user's own data folder (OMNIVOICE_DATA_DIR) is fine.
"""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from core import config  # noqa: E402

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_a_denied_data_dir_raises_the_actionable_error():
    def _denied(*_args, **_kwargs):
        raise PermissionError(13, "Access is denied")

    with pytest.raises(config.DataDirectoryError) as caught:
        config._make_app_dirs(create=_denied)
    message = str(caught.value)
    assert "cannot create its data folder" in message
    assert config.DATA_DIR in message
    assert "Access is denied" in message
    assert "OMNIVOICE_DATA_DIR" in message
    assert "start Sado normally" in message


def test_every_app_folder_is_created():
    created = []
    config._make_app_dirs(create=lambda path, exist_ok=True: created.append(path))
    assert created == [
        config.DATA_DIR,
        config.VOICES_DIR,
        config.OUTPUTS_DIR,
        config.DUB_DIR,
        config.PREVIEW_DIR,
    ]


def test_startup_exits_with_the_message_instead_of_a_traceback(tmp_path):
    """The import-time path must print one actionable line and stop — the shell
    only shows the tail of stderr, so a traceback buries the cause."""
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x", encoding="utf-8")
    env = {
        **os.environ,
        "OMNIVOICE_DATA_DIR": str(blocker / "data"),
        "PYTHONPATH": _BACKEND,
    }
    env.pop("OMNIVOICE_ENV_FILE", None)  # let OMNIVOICE_DATA_DIR decide the root
    proc = subprocess.run(
        [sys.executable, "-c", "import core.config"],
        capture_output=True, text=True, env=env, cwd=_BACKEND, timeout=120,
    )
    assert proc.returncode == 1
    output = proc.stdout + proc.stderr
    assert "cannot create its data folder" in output
    assert "OMNIVOICE_DATA_DIR" in output
    assert "Traceback" not in output
