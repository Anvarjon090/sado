"""The whole-file ASR wall must scale with the audio, not sit at a flat 300 s.

The guard exists to catch a wedged native transcribe (#730). Used as a flat
wall it also abandoned work that was merely long: a 10-minute upload on a CPU
fallback runs at several times realtime, so the request 504'd with "the ASR
model is too heavy for the available compute" while the decode was healthy —
and, on a CUDA host, only because the VRAM preflight had sent it to CPU.
"""
from __future__ import annotations

import asyncio
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from services import asr_backend  # noqa: E402
from services.asr_backend import (  # noqa: E402
    ASRTimeoutError,
    asr_transcribe_budget,
    run_transcribe_guarded,
)

#: The real device probe, captured before the fixture below stubs it out for
#: hermeticity (a dev box with a GPU would otherwise bin these tests differently).
_REAL_BUDGET_DEVICE = asr_backend._asr_budget_device


@pytest.fixture(autouse=True)
def _fresh_state(monkeypatch):
    monkeypatch.setattr(asr_backend, "ASR_TRANSCRIBE_TIMEOUT_S", 300.0)
    monkeypatch.setattr(asr_backend, "_timeout_streak", 0)
    monkeypatch.setattr(asr_backend, "_LAST_PYTORCH_ASR_DEVICE", None)
    monkeypatch.setattr(asr_backend, "_LAST_PYTORCH_ASR_DEVICE_NOTE", None)
    monkeypatch.setattr(asr_backend, "active_backend_id", lambda: "whisperx")
    monkeypatch.setattr(asr_backend, "_asr_budget_device", lambda: "cpu")


def _wav(seconds: float) -> str:
    """A silent 16 kHz clip in the workspace scratch dir."""
    import tempfile

    import numpy as np
    import soundfile as sf

    scratch = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        ".tmp",
    )
    os.makedirs(scratch, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix="asr-budget-", suffix=".wav", dir=scratch)
    os.close(fd)
    sf.write(path, np.zeros(int(16000 * seconds), dtype="float32"), 16000)
    return path


def test_a_short_file_keeps_the_flat_floor():
    # 10 s on CPU costs less than the 300 s floor, so the floor is what bounds it.
    assert asr_transcribe_budget(duration=10) == 300.0


def test_a_long_file_gets_a_budget_proportional_to_its_length():
    # CPU factor is 8 s of budget per second of audio, plus slack.
    assert asr_transcribe_budget(duration=600) == pytest.approx(120 + 600 * 8)


def test_the_budget_is_capped_so_a_wedge_is_eventually_declared():
    assert asr_transcribe_budget(duration=24 * 3600) == asr_backend._ASR_BUDGET_CEILING_S


def test_an_unknown_duration_keeps_the_old_behaviour():
    assert asr_transcribe_budget() == 300.0


def test_the_audio_path_is_measured():
    assert asr_transcribe_budget(_wav(600)) == pytest.approx(120 + 600 * 8)


def test_a_cuda_engine_gets_a_tighter_budget_than_the_same_file_on_cpu(monkeypatch):
    on_cpu = asr_transcribe_budget(duration=900)
    monkeypatch.setattr(asr_backend, "_asr_budget_device", lambda: "cuda")
    on_cuda = asr_transcribe_budget(duration=900)
    assert on_cuda < on_cpu


def test_the_pytorch_device_decision_drives_the_budget(monkeypatch):
    """The VRAM preflight can send a CUDA host to CPU; budgeting from the host's
    theoretical device would abandon that job again."""
    monkeypatch.setattr(asr_backend, "_asr_budget_device", _REAL_BUDGET_DEVICE)
    monkeypatch.setattr(asr_backend, "active_backend_id", lambda: "pytorch-whisper")
    asr_backend._remember_pytorch_device("cpu", None)
    assert asr_backend._asr_budget_device() == "cpu"
    assert asr_backend._asr_budget_factor("cpu") == 8.0
    asr_backend._remember_pytorch_device("cuda:0", None)
    assert asr_backend._asr_budget_device() == "cuda"
    assert asr_backend._asr_budget_factor("cuda:0") == 0.5


def test_guarded_transcribe_uses_the_scaled_budget(monkeypatch):
    """No explicit timeout → the guard measures the file and derives the wall."""
    seen = {}
    real = asr_backend.asr_transcribe_budget

    def _spy(duration=None, **kwargs):
        seen["duration"] = duration
        return real(duration=duration)

    monkeypatch.setattr(asr_backend, "asr_transcribe_budget", _spy)
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        path = _wav(120)

        async def _go():
            return await run_transcribe_guarded(pool, lambda: "ok", audio_path=path)

        assert asyncio.run(_go()) == "ok"
        assert seen["duration"] == pytest.approx(120, abs=0.5)
    finally:
        pool.shutdown(wait=False)


def test_an_explicit_timeout_is_still_honoured():
    pool = ThreadPoolExecutor(max_workers=1)

    def _hang():
        time.sleep(5)
        return "never"

    async def _go():
        with pytest.raises(ASRTimeoutError):
            await run_transcribe_guarded(
                pool, _hang, timeout=0.2, audio_path=_wav(600),
            )

    asyncio.run(_go())
    pool.shutdown(wait=False)


def test_the_timeout_message_names_the_measured_length():
    pool = ThreadPoolExecutor(max_workers=1)

    def _hang():
        time.sleep(5)
        return "never"

    async def _go():
        with pytest.raises(ASRTimeoutError) as ei:
            await run_transcribe_guarded(
                pool, _hang, timeout=0.2, audio_path=_wav(600),
            )
        return str(ei.value)

    msg = asyncio.run(_go())
    pool.shutdown(wait=False)
    assert "10.0 min of audio" in msg
    assert "backend is running" in msg


def test_the_timeout_message_explains_a_cpu_fallback(monkeypatch):
    monkeypatch.setattr(asr_backend, "active_backend_id", lambda: "pytorch-whisper")
    asr_backend._remember_pytorch_device(
        "cpu", "It ran on CPU: only 3.3 GB of VRAM was free."
    )
    pool = ThreadPoolExecutor(max_workers=1)

    def _hang():
        time.sleep(5)
        return "never"

    async def _go():
        with pytest.raises(ASRTimeoutError) as ei:
            await run_transcribe_guarded(pool, _hang, timeout=0.2)
        return str(ei.value)

    msg = asyncio.run(_go())
    pool.shutdown(wait=False)
    assert "It ran on CPU: only 3.3 GB of VRAM was free." in msg


def test_a_stale_cpu_note_is_not_repeated_for_another_engine(monkeypatch):
    asr_backend._remember_pytorch_device("cpu", "It ran on CPU.")
    monkeypatch.setattr(asr_backend, "active_backend_id", lambda: "faster-whisper")
    assert asr_backend._pytorch_asr_device_note() is None
