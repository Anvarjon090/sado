"""Decode memory must come from the VRAM that is actually free, not a budget.

On an RTX 2070 SUPER (8 GB) with a TTS engine and the watermark model resident,
the Sado ASR v1 pipeline loaded with ~3.9 GB free and then a word-timestamp
transcribe of a 12-second clip ran for minutes at 100 % GPU. Windows did not
raise OOM: it backed the overflowing cross-attention tensors with shared system
RAM, so the batch ladder never stepped down and the pool worker wedged (#730).
Segment timestamps decode the same clip in seconds, so the engine now sizes the
batch from free VRAM and skips the alignment pass it cannot afford.
"""
from __future__ import annotations

import os
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from services import asr_backend  # noqa: E402

_GB = 1024 ** 3


class _RecordingPipe:
    def __init__(self, device="cuda:0"):
        self.device = device
        self.model = types.SimpleNamespace(
            config=types.SimpleNamespace(use_cache=True),
            generation_config=types.SimpleNamespace(use_cache=None),
            name_or_path="aisha-org/sado-asr-v1",
        )
        self.calls: list[dict] = []

    def __call__(self, _inputs, **kwargs):
        self.calls.append(kwargs)
        return {"text": "salom", "chunks": []}


def _wav(seconds: float = 0.5) -> str:
    import tempfile

    import numpy as np
    import soundfile as sf

    scratch = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        ".tmp",
    )
    os.makedirs(scratch, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix="asr-vram-", suffix=".wav", dir=scratch)
    os.close(fd)
    sf.write(path, np.zeros(int(16000 * seconds), dtype="float32"), 16000)
    return path


@pytest.fixture
def free_vram(monkeypatch):
    def _set(gb: float):
        import torch

        monkeypatch.setattr(
            torch.cuda, "mem_get_info",
            lambda: (int(gb * _GB), 8 * _GB),
            raising=False,
        )

    return _set


def test_word_timestamps_are_skipped_when_the_alignment_pass_cannot_fit(free_vram):
    free_vram(3.9)
    pipe = _RecordingPipe()
    asr_backend.PyTorchWhisperBackend(asr_pipe=pipe).transcribe(
        _wav(), word_timestamps=True,
    )
    assert pipe.calls, "the pipeline was never called"
    assert pipe.calls[0]["return_timestamps"] is True  # segments, not "word"


def test_word_timestamps_are_kept_when_there_is_room(free_vram):
    free_vram(6.0)
    pipe = _RecordingPipe()
    asr_backend.PyTorchWhisperBackend(asr_pipe=pipe).transcribe(
        _wav(), word_timestamps=True,
    )
    assert pipe.calls[0]["return_timestamps"] == "word"


def test_a_cpu_pipeline_keeps_word_timestamps(free_vram):
    free_vram(0.2)  # would starve a CUDA alignment pass
    pipe = _RecordingPipe(device="cpu")
    asr_backend.PyTorchWhisperBackend(asr_pipe=pipe).transcribe(
        _wav(), word_timestamps=True,
    )
    assert pipe.calls[0]["return_timestamps"] == "word"


def test_the_batch_ladder_is_capped_by_free_vram(free_vram):
    free_vram(2.0)  # plenty for the weights, not for batch 16's workspace
    ladder = asr_backend.PyTorchWhisperBackend(asr_pipe=_RecordingPipe())._cuda_ladder(
        word_timestamps=False
    )
    assert ladder == (4, 1)


def test_a_roomy_card_keeps_the_full_ladder(free_vram):
    free_vram(7.0)
    ladder = asr_backend.PyTorchWhisperBackend(asr_pipe=_RecordingPipe())._cuda_ladder(
        word_timestamps=False
    )
    assert ladder == asr_backend.PyTorchWhisperBackend._CUDA_BATCH_LADDER
