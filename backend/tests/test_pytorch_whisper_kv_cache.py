"""A Whisper checkpoint must decode with the KV cache, however it was exported.

Whisper emits one token at a time. With `use_cache` off, every step re-runs the
whole decoder prefix, so decode cost grows quadratically with the output length:
measured on a 40-token clip (whisper-small, CPU) 225 decoder token-positions and
30.5 s, against 21 and 11.0 s cached.

`aisha-org/sado-asr-v1` — the Uzbek catalogue pick — ships
`"use_cache": false` in its config.json, and transformers inherits that into
`generate()`. Whole-file transcription then took minutes per chunk and the
guard abandoned it with "ASR transcription exceeded 300s — the ASR model is too
heavy". The flag is a runtime choice (same weights, identical text), so the
engine restores it.
"""
from __future__ import annotations

import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from services import asr_backend  # noqa: E402


class _Model:
    def __init__(self, use_cache: bool):
        self.config = types.SimpleNamespace(use_cache=use_cache)
        self.generation_config = types.SimpleNamespace(use_cache=use_cache)
        self.name_or_path = "aisha-org/sado-asr-v1"


def _pipe(use_cache: bool = False):
    return types.SimpleNamespace(model=_Model(use_cache), device="cpu")


def test_a_checkpoint_that_ships_the_cache_disabled_gets_it_back():
    pipe = _pipe(False)
    assert asr_backend.enable_whisper_kv_cache(pipe) is True
    assert pipe.model.config.use_cache is True
    assert pipe.model.generation_config.use_cache is True


def test_only_the_flag_that_is_off_is_touched():
    # A stock checkpoint (cache on) must be left exactly as exported.
    pipe = _pipe(True)
    assert asr_backend.enable_whisper_kv_cache(pipe) is False


def test_a_generation_config_alone_can_disable_it():
    pipe = _pipe(True)
    pipe.model.generation_config.use_cache = False
    assert asr_backend.enable_whisper_kv_cache(pipe) is True
    assert pipe.model.generation_config.use_cache is True


def test_a_pipe_without_a_model_is_a_safe_no_op():
    assert asr_backend.enable_whisper_kv_cache(types.SimpleNamespace()) is False


class _RecordingPipe:
    """Stands in for the transformers ASR pipeline; records the call kwargs."""

    def __init__(self, use_cache: bool = False):
        self.model = _Model(use_cache)
        self.device = "cpu"
        self.calls: list[dict] = []

    def __call__(self, inputs, **kwargs):
        self.calls.append(kwargs)
        return {"text": "salom", "chunks": []}


def _wav(seconds: float = 0.5) -> str:
    """A silent 16 kHz clip in the workspace scratch dir."""
    import tempfile

    import numpy as np
    import soundfile as sf

    scratch = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        ".tmp",
    )
    os.makedirs(scratch, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix="asr-kv-", suffix=".wav", dir=scratch)
    os.close(fd)
    sf.write(path, np.zeros(int(16000 * seconds), dtype="float32"), 16000)
    return path


def test_transcribe_passes_the_cache_choice_to_generate():
    """Fail-before/pass-after: repairing the config alone is not enough, because
    the pipeline resolves the flag when it builds its generation config —
    generate() must be told explicitly."""
    pipe = _RecordingPipe(use_cache=False)
    backend = asr_backend.PyTorchWhisperBackend(asr_pipe=pipe)
    backend.transcribe(_wav(), word_timestamps=False)
    assert pipe.calls, "the pipeline was never called"
    assert pipe.calls[0]["generate_kwargs"]["use_cache"] is True
    # And the loaded model itself is repaired for any other caller.
    assert pipe.model.config.use_cache is True


def test_transcribe_keeps_the_decode_options_alongside_the_cache():
    pipe = _RecordingPipe(use_cache=False)
    backend = asr_backend.PyTorchWhisperBackend(asr_pipe=pipe)
    backend.transcribe(_wav(), word_timestamps=False, language="uz")
    kwargs = pipe.calls[0]["generate_kwargs"]
    assert kwargs["language"] == "uz"
    assert kwargs["use_cache"] is True
