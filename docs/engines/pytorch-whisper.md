# Sado — PyTorch Whisper Engine

Whisper through the plain `transformers` pipeline, riding torch itself. No
extra install — transformers ships with the app — and because it runs on
torch's own stack (including torch's bundled cuDNN 9), it works on machines
where the CTranslate2 engines can't load. It is also the engine that
genuinely uses **AMD ROCm** GPUs, so auto-detect picks it on ROCm hosts
([#1529](https://github.com/Anvarjon090/sado/issues/1529)).

## Selecting it

- **Model Catalogue**, ASR tab → **Use** on the PyTorch Whisper
  row, or `OMNIVOICE_ASR_BACKEND=pytorch-whisper`.
- `OMNIVOICE_ASR_BACKEND=omnivoice` is accepted as a compatibility alias and
  selects this same PyTorch-native ASR path on ROCm hosts.
- Auto-detect picks it on ROCm, and as the last resort everywhere else.

## Best at

- **ROCm dubbing/transcription** — the only Whisper engine that uses the HIP
  GPU (CTranslate2 has no HIP build, MLX is Apple-only).
- **Rescue engine** when whisperx/faster-whisper can't load — e.g. the
  missing-cuDNN-8 case
  ([#255](https://github.com/Anvarjon090/sado/issues/255)) — since it
  needs neither CTranslate2 nor cuDNN 8.

For lip-sync-grade word timing prefer [whisperx](whisperx.md) or
[mlx-whisper](mlx-whisper.md); this engine returns the pipeline's own word
timestamps.

## Platform support

CUDA, Apple Silicon (MPS), ROCm (HIP), and CPU — wherever torch runs, on
macOS, Windows, and Linux.

## Model selection

Install a transformers Whisper model in the **Model Catalogue** (ASR tab) and
press **Use**: Sado switches ASR to this engine and loads that model, and a
pipeline already in memory is rebuilt for it. Catalogue choices:

- `openai/whisper-large-v3` — OpenAI's large-v3.
- `aisha-org/sado-asr-v1` — **Sado ASR v1**, an Uzbek fine-tune of Whisper
  large-v3 by AI TECH LLC (voicelab.uz), about 6.2 GB. It is gated and
  licensed for **non-commercial research and personal use only**: request
  access on its [Hugging Face page](https://huggingface.co/aisha-org/sado-asr-v1),
  add your token in **Settings → Hugging Face token**, then install it.

`OMNIVOICE_PYTORCH_ASR_MODEL` pins a model instead (it wins over the
catalogue pick); the default is `openai/whisper-large-v3-turbo`. Any
transformers-format Whisper repo works. Weights download on first load — see
[downloading-models](../downloading-models.md).

## VRAM preflight

Loading a model onto a nearly-full card "succeeds", and then the first
transcribe runs out of memory with zero segments. So on CUDA the engine
checks free VRAM before loading and uses the CPU instead when the card is
too full (flush the TTS model to restore GPU-speed ASR).

For the OpenAI Whisper checkpoints, the budget follows the model it loads in
fp16: the weights, plus about 1.5 GB of working memory and 0.5 GB of
headroom. Any other repository, including a fine-tune, keeps 5 GB.

| Model | Free VRAM needed |
|---|---|
| `openai/whisper-large-v3-turbo` (default) | 3.6 GB |
| `openai/whisper-large`, `-large-v2`, `-large-v3` | 5 GB |
| `openai/whisper-medium` / `-small` / `-base` / `-tiny` (and `.en`) | 3.5 / 2.5 / 2.2 / 2.1 GB |
| any other repository | 5 GB |

A 6 GB card with nothing else loaded runs the default model on the GPU
([#2041](https://github.com/Anvarjon090/sado/issues/2041)). Disable
the check with `OMNIVOICE_ASR_VRAM_PREFLIGHT=0`.

The preflight sizes the weights; the generation workspace grows with the
batch on top. If a transcribe still hits a CUDA out-of-memory, the engine
steps the batch down (16 → 4 → 1, or 8 → 2 → 1 with word timestamps) and
finishes on the CPU rather than dropping the chunk — no silent holes in a
dub transcript.

## Quirks

- If the pipeline fails to import (`AutoFeatureExtractor` errors), the cause
  is either an incomplete transformers install or a torch/torchvision
  version mismatch — the error message names the exact reinstall command;
  the trio has to move together at the pinned versions
  ([#549](https://github.com/Anvarjon090/sado/issues/549),
  [#1376](https://github.com/Anvarjon090/sado/issues/1376)).
- Transcribes are time-bounded like every local engine:
  `OMNIVOICE_TRANSCRIBE_CHUNK_TIMEOUT_S` (default 120 s per dub chunk). The
  whole-file budget (`OMNIVOICE_ASR_TRANSCRIBE_TIMEOUT_S`, default 300 s) is a
  floor: it grows with the recording and the device the engine actually runs on
  (about 8 s of budget per audio second on CPU, 0.5 s on CUDA, capped at 4 h),
  so a long file is not abandoned as "too heavy" mid-transcribe.
- Some fine-tunes ship `"use_cache": false` in `config.json` (Sado ASR v1 does),
  which makes Whisper decode without a KV cache — quadratic in the output and
  several times slower on every device. The engine restores the cache at load
  and passes `use_cache=True` to `generate()`: same weights, same text, normal
  speed.
- Word-level timestamps need a second pass that keeps every decoder layer's
  cross-attention for the whole audio window — about 4 GB of free VRAM on top
  of large-v3's weights. When the card cannot hold it, Windows backs the
  tensors with shared system memory and a 12-second clip can run for minutes at
  100 % GPU. The engine checks free VRAM first, sizes the decode batch to it,
  and returns **segment** timestamps when word timing would not fit (logged as a
  warning) — the transcript comes back in seconds instead of wedging the GPU
  worker. Flush resident models or pick a smaller ASR model for word timing.

Speed comparisons across engines live in [performance](../performance.md).
