"""The real Transcriber: Breeze-ASR-25 (Taiwanese Mandarin with English terms) run through
mlx-whisper on Apple Silicon.

mlx-whisper keeps one model per process and holds the GIL while it decodes, so the model
is loaded when a `BreezeTranscriber` is created, and parallel transcription belongs in
worker processes: each one creates a single `BreezeTranscriber` (e.g. in a process pool
initializer) and reuses it. The class holds no state of its own and returns only plain
`Segment`s, so it can be created and called in a spawned process.
"""

from __future__ import annotations

from pathlib import Path

from youtube_transcript_manager.adapters import Segment, TranscriptionError

# The MLX conversion of MediaTek's Breeze-ASR-25, fetched into the Hugging Face cache.
MODEL_REPO = "eoleedi/Breeze-ASR-25-mlx"
LANGUAGE = "zh"
# Primes the decoder for Traditional Chinese and for keeping English technical terms in
# English rather than transliterating them.
INITIAL_PROMPT = (
    "以下是繁體中文的課程與技術演講，內容包含 machine learning、deep learning、"
    "neural network、gradient descent、Transformer、attention、GPT、LLM、API、"
    "Python、GPU 等英文術語。"
)


class BreezeTranscriber:
    """Transcribes with Breeze-ASR-25. Creating one loads the model (several GB, slow the
    first time); later ones in the same process reuse it."""

    def __init__(self) -> None:
        # Imported here: mlx-whisper pulls in torch, which takes seconds to import.
        import mlx.core as mx
        from mlx_whisper.transcribe import ModelHolder

        try:
            ModelHolder.get_model(MODEL_REPO, mx.float16)
        except Exception as exc:
            raise TranscriptionError(f"Could not load the speech model: {exc}") from exc

    def transcribe(self, media: Path) -> list[Segment]:
        import mlx_whisper

        try:
            result = mlx_whisper.transcribe(
                str(media),
                path_or_hf_repo=MODEL_REPO,
                language=LANGUAGE,
                initial_prompt=INITIAL_PROMPT,
                # Conditioning on earlier text lets one misrecognition repeat for minutes.
                condition_on_previous_text=False,
                verbose=None,
            )
        except (RuntimeError, OSError, ValueError) as exc:
            raise TranscriptionError(f"Could not transcribe {media.name}: {exc}") from exc
        return [
            Segment(start=float(s["start"]), end=float(s["end"]), text=str(s["text"]))
            for s in result["segments"]
        ]
