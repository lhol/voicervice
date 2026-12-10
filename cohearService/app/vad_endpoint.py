from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from pysilero_vad import SileroVoiceActivityDetector


@dataclass(slots=True)
class VadDecision:
    voice_started: bool = False
    voice_stopped: bool = False
    endpoint: bool = False
    speech_probability: float = 0.0


class VadEndpointDetector:
    """Stateful Silero VAD endpoint detector for 16 kHz, s16le, mono PCM."""

    def __init__(
        self,
        threshold: float = 0.5,
        start_threshold: Optional[float] = None,
        end_threshold: Optional[float] = None,
        min_speech_ms: int = 160,
        endpoint_silence_ms: int = 700,
        min_utterance_ms: int = 1000,
        max_utterance_ms: int = 30000,
        speech_pad_ms: int = 250,
    ) -> None:
        self.detector = SileroVoiceActivityDetector()
        self.threshold = threshold
        self.start_threshold = threshold if start_threshold is None else start_threshold
        self.end_threshold = max(0.0, threshold - 0.15) if end_threshold is None else end_threshold
        self.min_speech_ms = min_speech_ms
        self.endpoint_silence_ms = endpoint_silence_ms
        self.min_utterance_ms = min_utterance_ms
        self.max_utterance_ms = max_utterance_ms
        self.speech_pad_ms = speech_pad_ms
        self.chunk_bytes = self.detector.chunk_bytes()
        self.chunk_samples = self.detector.chunk_samples()
        self.chunk_ms = self.chunk_samples * 1000.0 / 16000.0
        self.reset()

    def reset(self) -> None:
        self.detector.reset()
        self._pending = bytearray()
        self._elapsed_ms = 0.0
        self._speech_ms = 0.0
        self._silence_ms = 0.0
        self._in_speech = False
        self._speech_seen = False
        self._start_candidate_ms = 0.0

    @property
    def speech_seen(self) -> bool:
        return self._speech_seen

    @property
    def elapsed_ms(self) -> float:
        return self._elapsed_ms

    def process(self, pcm_s16le: bytes) -> list[VadDecision]:
        self._pending.extend(pcm_s16le)
        decisions: list[VadDecision] = []

        while len(self._pending) >= self.chunk_bytes:
            chunk = bytes(self._pending[: self.chunk_bytes])
            del self._pending[: self.chunk_bytes]
            probability = float(next(iter(self.detector.process_chunks(chunk))))
            self._elapsed_ms += self.chunk_ms
            decision = VadDecision(speech_probability=probability)

            if not self._in_speech:
                if probability >= self.start_threshold:
                    self._start_candidate_ms += self.chunk_ms
                    if self._start_candidate_ms >= self.min_speech_ms:
                        self._in_speech = True
                        self._speech_seen = True
                        self._speech_ms += self._start_candidate_ms
                        self._silence_ms = 0.0
                        self._start_candidate_ms = 0.0
                        decision.voice_started = True
                else:
                    self._start_candidate_ms = 0.0
            else:
                if probability >= self.end_threshold:
                    self._speech_ms += self.chunk_ms
                    self._silence_ms = 0.0
                else:
                    self._silence_ms += self.chunk_ms
                    if self._silence_ms >= self.endpoint_silence_ms:
                        self._in_speech = False
                        decision.voice_stopped = True
                        if self._elapsed_ms >= self.min_utterance_ms:
                            decision.endpoint = True

            if self._speech_seen and self._elapsed_ms >= self.max_utterance_ms:
                decision.voice_stopped = self._in_speech
                decision.endpoint = True
                self._in_speech = False

            decisions.append(decision)

        return decisions
