"""
The dictation language (``dictation.language``) reaches every recogniser that
takes one, so speech is never transcribed in a language the model guessed.

Reported from an Uzbek desktop: dictation "translated" speech into another
language. Nothing translated — every capture path decoded with auto-detect
(the sherpa Whisper recognizer hard-coded ``language=""`` and ``/transcribe``
ignored its ``language`` field), and Whisper Tiny hears Uzbek as Azerbaijani.
The same clip decodes as Uzbek once the language is named.
"""
import os

import pytest

os.environ.setdefault("OMNIVOICE_MODEL", "test")
os.environ.setdefault("OMNIVOICE_DISABLE_FILE_LOG", "1")

pytestmark = pytest.mark.usefixtures("asr_model_installed")

SADO_ASR = "aisha-org/sado-asr-v1"


class _WhisperLike:
    id = "whisper-like"

    def __init__(self):
        self.languages = []

    def transcribe(self, _path, *, word_timestamps=True, language=None,
                   initial_prompt=None, temperature=None, task="transcribe"):
        self.languages.append(language)
        return {"text": "ok", "segments": [{"start": 0.0, "end": 1.0, "text": "ok"}],
                "language": language or "en"}


class _NoLanguage:
    """A recogniser with no language to pin — NeMo, Moonshine, CTC."""
    id = "no-language"

    def transcribe(self, _path, *, word_timestamps=True):
        return {"text": "ok", "segments": [], "language": "en"}


@pytest.fixture
def store(monkeypatch):
    from api.routers import dictation as dr

    data: dict = {}
    monkeypatch.setattr(dr.prefs, "get", lambda k, d=None: data.get(k, d))
    monkeypatch.setattr(dr.prefs, "set_", lambda k, v: data.__setitem__(k, v))
    return data


# ── The setting ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value,expected", [
    ("uz", "uz"), ("UZ", "uz"), ("uz-UZ", "uz"), ("uz_UZ", "uz"), ("Uzbek", "uz"),
    ("auto", None), ("", None), (None, None), ("xx", None), ("not a language", None),
])
def test_language_values_normalise_to_a_whisper_code(value, expected):
    from services.asr_backend import normalize_speech_language

    assert normalize_speech_language(value) == expected


def test_language_defaults_to_auto_and_round_trips(store):
    from api.routers import dictation as dr

    assert dr.get_dictation_prefs()["language"] == "auto"
    offered = dr.list_dictation_languages()["languages"]
    assert "uz" in offered and "auto" not in offered

    assert dr.set_dictation_prefs(dr.DictationPrefsUpdate(language="uz"))["language"] == "uz"
    assert store[dr.PREF_LANGUAGE] == "uz"
    assert dr.set_dictation_prefs(dr.DictationPrefsUpdate(language="auto"))["language"] == "auto"


def test_an_unknown_language_is_refused_and_not_saved(store):
    from fastapi import HTTPException
    from api.routers import dictation as dr

    with pytest.raises(HTTPException) as caught:
        dr.set_dictation_prefs(dr.DictationPrefsUpdate(language="klingon"))
    assert caught.value.status_code == 400
    assert dr.PREF_LANGUAGE not in store


def test_changing_the_language_keeps_the_loaded_capture_model(store):
    """Read per transcription, like the prompt: no model reload for a pick."""
    from api.routers import dictation as dr
    from services import asr_backend

    sentinel = object()
    asr_backend._capture_backend = sentinel
    try:
        dr.set_dictation_prefs(dr.DictationPrefsUpdate(language="uz"))
        assert asr_backend._capture_backend is sentinel
    finally:
        asr_backend._capture_backend = None


def test_dictation_kwargs_carry_the_language_only_to_engines_that_take_one(store):
    from api.routers import dictation as dr

    assert dr.dictation_transcribe_kwargs(_WhisperLike()) == {}
    store[dr.PREF_LANGUAGE] = "uz"
    assert dr.dictation_transcribe_kwargs(_WhisperLike()) == {"language": "uz"}
    assert dr.dictation_transcribe_kwargs(_NoLanguage()) == {}


# ── Sherpa dictation engine ──────────────────────────────────────────────────

class _FakeStream:
    def __init__(self, text):
        self.result = type("R", (), {"text": text})()

    def accept_waveform(self, _sr, _samples):
        pass


class _FakeRecognizer:
    def __init__(self, language):
        self.language = language

    def create_stream(self):
        return _FakeStream(f"decoded:{self.language or 'auto'}")

    def decode_stream(self, _stream):
        pass


@pytest.fixture
def built(monkeypatch):
    """Record every recognizer the sherpa backend builds, without sherpa-onnx."""
    from services import sherpa_dictation as sd

    builds: list[str] = []

    def build(spec, *, download=True, language=""):
        builds.append(language)
        return _FakeRecognizer(language)

    monkeypatch.setattr(sd, "build_offline_recognizer", build)
    return builds


def test_sherpa_whisper_decodes_in_the_dictation_language(store, built):
    from api.routers import dictation as dr
    from services.asr_backend import SherpaDictationBackend

    backend = SherpaDictationBackend(model_id="sherpa-whisper-tiny")
    assert backend._decode_offline([0.0], 16000) == "decoded:auto"

    store[dr.PREF_LANGUAGE] = "uz"  # changed in Settings mid-session
    assert backend._decode_offline([0.0], 16000) == "decoded:uz"
    assert backend._decode_offline([0.0], 16000) == "decoded:uz"
    assert built == ["", "uz"]  # rebuilt once for the change, then reused


def test_sherpa_whisper_honours_a_per_call_language_over_the_setting(store, built):
    from api.routers import dictation as dr
    from services.asr_backend import SherpaDictationBackend

    store[dr.PREF_LANGUAGE] = "uz"
    backend = SherpaDictationBackend(model_id="sherpa-whisper-tiny")
    assert backend._ensure_rec("ru").language == "ru"
    assert backend._ensure_rec().language == "uz"


def test_sherpa_models_without_a_language_are_never_given_one(store, built):
    from api.routers import dictation as dr
    from services import sherpa_dictation as sd
    from services.asr_backend import SherpaDictationBackend

    store[dr.PREF_LANGUAGE] = "uz"
    spec = next(s for s in sd.list_specs() if s.kind == "offline-transducer")
    backend = SherpaDictationBackend(model_id=spec.id)
    backend._ensure_rec()
    backend._ensure_rec("ru")
    assert built == [""]


def test_the_sherpa_whisper_recognizer_is_built_with_the_language(monkeypatch, tmp_path):
    import sys
    import types

    from services import sherpa_dictation as sd

    seen = {}
    fake = types.SimpleNamespace(OfflineRecognizer=types.SimpleNamespace(
        from_whisper=lambda **kwargs: seen.update(kwargs) or "rec",
    ))
    monkeypatch.setitem(sys.modules, "sherpa_onnx", fake)
    monkeypatch.setattr(sd, "_resolve_model_dir", lambda spec, download=True: str(tmp_path))
    spec = sd.get_spec("sherpa-whisper-tiny")

    assert sd.build_offline_recognizer(spec, language="uz") == "rec"
    assert (seen["language"], seen["task"]) == ("uz", "transcribe")
    sd.build_offline_recognizer(spec)
    assert seen["language"] == ""


# ── REST /transcribe ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("mode,form_language,expected", [
    ("fast", None, "uz"),          # the saved dictation language
    ("accurate", None, "uz"),
    ("fast", "ru", "ru"),          # an explicit request wins
    # A voice-clone reference clip is in the voice's language, not the user's.
    ("reference", None, None),
    ("reference", "en", "en"),
])
def test_rest_transcribe_names_the_spoken_language(
    monkeypatch, store, mode, form_language, expected,
):
    from fastapi.testclient import TestClient
    from api.routers import dictation as dr

    store[dr.PREF_LANGUAGE] = "uz"
    backend = _WhisperLike()
    for name in ("get_capture_asr_backend", "get_active_asr_backend", "load_active_asr_backend"):
        monkeypatch.setattr(f"services.asr_backend.{name}", lambda **_k: backend)

    from main import app
    client = TestClient(app, client=("127.0.0.1", 50000))
    data = {"mode": mode}
    if form_language is not None:
        data["language"] = form_language
    r = client.post(
        "/transcribe",
        files={"audio": ("a.wav", b"\x00" * 32000, "audio/wav")},
        data=data,
    )
    assert r.status_code == 200, r.text
    assert backend.languages == [expected]


def test_rest_transcribe_stays_on_auto_detect_until_a_language_is_chosen(monkeypatch, store):
    from fastapi.testclient import TestClient

    backend = _WhisperLike()
    monkeypatch.setattr("services.asr_backend.get_capture_asr_backend", lambda **_k: backend)

    from main import app
    client = TestClient(app, client=("127.0.0.1", 50000))
    r = client.post("/transcribe", files={"audio": ("a.wav", b"\x00" * 32000, "audio/wav")})
    assert r.status_code == 200, r.text
    assert backend.languages == [None]


# ── Single-language fine-tunes ───────────────────────────────────────────────

@pytest.mark.parametrize("model,requested,expected", [
    (SADO_ASR, None, "uz"),   # an Uzbek-only model never guesses
    (SADO_ASR, "ru", "ru"),   # an explicit request still wins
    ("openai/whisper-large-v3", None, None),
])
def test_pytorch_whisper_pins_a_single_language_checkpoint(
    monkeypatch, tmp_path, model, requested, expected,
):
    import numpy as np
    import soundfile as sf

    from services import asr_backend as asr

    wav = tmp_path / "clip.wav"
    sf.write(str(wav), np.zeros(1600, dtype="float32"), 16000)
    calls = []

    class _Pipe:
        device = "cpu"

        def __call__(self, _audio, **kwargs):
            calls.append((kwargs.get("generate_kwargs") or {}).get("language"))
            return {"text": "", "chunks": []}

    monkeypatch.setattr(asr.PyTorchWhisperBackend, "_model_name", classmethod(lambda cls: model))
    backend = asr.PyTorchWhisperBackend(asr_pipe=_Pipe())
    backend._pipe_model = model
    backend.transcribe(str(wav), word_timestamps=False, language=requested)
    assert calls == [expected]
