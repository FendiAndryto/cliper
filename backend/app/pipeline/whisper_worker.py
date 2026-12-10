import json
import math
import sys
import wave
from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel

from .transcribe import strip_hallucination_loops


def main(audio_path: str, output_path: str) -> None:
    with wave.open(audio_path, "rb") as source:
        if (source.getnchannels(), source.getframerate(), source.getsampwidth()) != (1, 16000, 2):
            raise ValueError("Transkripsi memerlukan WAV PCM mono 16 kHz 16-bit.")
        audio = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2").astype(np.float32)
    audio /= 32768.0
    model = WhisperModel("base", device="cpu", compute_type="int8")
    segments, _ = model.transcribe(
        audio,
        word_timestamps=True,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 400},
        condition_on_previous_text=False,
        repetition_penalty=1.1,
        no_speech_threshold=0.6,
    )
    words = []
    for segment in segments:
        for word in segment.words or []:
            text = word.word.strip()
            if text and 0 <= word.start < word.end and math.isfinite(word.end):
                words.append({"start": word.start, "end": word.end, "word": text})
    words = strip_hallucination_loops(words)
    Path(output_path).write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
