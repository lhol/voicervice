from __future__ import annotations

import argparse
import asyncio
import logging
import os
from dataclasses import dataclass, field

from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.event import Event
from wyoming.info import AsrModel, AsrProgram, Attribution, Info
from wyoming.server import AsyncEventHandler, AsyncServer
from wyoming.snd import VoiceStarted, VoiceStopped
from wyoming.stt import Transcribe, Transcript

from vad_endpoint import VadEndpointDetector

_LOGGER = logging.getLogger(__name__)


@dataclass
class Session:
    transcribe: Transcribe | None = None
    audio: bytearray = field(default_factory=bytearray)
    ended: bool = False


class WyomingHandler(AsyncEventHandler):
    def __init__(self, *args, transcriber, settings, **kwargs):
        super().__init__(*args, **kwargs)
        self.transcriber = transcriber
        self.settings = settings
        self.session = Session()
        self.vad = VadEndpointDetector(**settings)

    async def handle_event(self, event: Event) -> bool:
        if event.type == "describe":
            info = Info(asr=[AsrProgram(
                name="cohear",
                description="cohear streaming transcription with server-side Silero VAD endpointing",
                attribution=Attribution(name="cohear", url="https://github.com/lhol/cohear"),
                installed=True,
                models=[AsrModel(name=os.getenv("COHEAR_MODEL_NAME", "cohear"), languages=[os.getenv("COHEAR_LANGUAGE", "de")], installed=True)],
                supports_transcript_streaming=True,
                requires_external_vad=False,
            )])
            await self.write_event(info.event())
            return True

        if Transcribe.is_type(event.type):
            self.session = Session(transcribe=Transcribe.from_event(event))
            self.vad.reset()
            return True

        if AudioStart.is_type(event.type):
            audio_start = AudioStart.from_event(event)
            if (audio_start.rate, audio_start.width, audio_start.channels) != (16000, 2, 1):
                raise ValueError("Wyoming VAD requires 16 kHz, 16-bit, mono PCM")
            return True

        if AudioChunk.is_type(event.type):
            if self.session.ended:
                return True
            chunk = AudioChunk.from_event(event)
            self.session.audio.extend(chunk.audio)
            for decision in self.vad.process(chunk.audio):
                if decision.voice_started:
                    await self.write_event(VoiceStarted().event())
                if decision.voice_stopped:
                    await self.write_event(VoiceStopped().event())
                if decision.endpoint:
                    await self._finish(endpointed=True)
                    break
            return True

        if AudioStop.is_type(event.type):
            if not self.session.ended:
                await self._finish(endpointed=False)
            return True

        return True

    async def _finish(self, endpointed: bool) -> None:
        self.session.ended = True
        language = (self.session.transcribe.language if self.session.transcribe else None) or os.getenv("COHEAR_LANGUAGE", "de")
        text = await self.transcriber(bytes(self.session.audio), language)
        await self.write_event(Transcript(text=text, language=language).event())
        _LOGGER.info("Transcription complete endpointed=%s audio_bytes=%d", endpointed, len(self.session.audio))


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--uri", default=os.getenv("WYOMING_URI", "tcp://0.0.0.0:10300"))
    args = parser.parse_args()

    # Import the existing gateway adapter here. It must expose async transcribe_pcm(pcm, language).
    from transcriber_adapter import transcribe_pcm

    settings = {
        "threshold": float(os.getenv("VAD_THRESHOLD", "0.5")),
        "start_threshold": float(os.getenv("VAD_START_THRESHOLD", "0.5")),
        "end_threshold": float(os.getenv("VAD_END_THRESHOLD", "0.35")),
        "min_speech_ms": int(os.getenv("VAD_MIN_SPEECH_MS", "160")),
        "endpoint_silence_ms": int(os.getenv("VAD_ENDPOINT_SILENCE_MS", "700")),
        "min_utterance_ms": int(os.getenv("VAD_MIN_UTTERANCE_MS", "1000")),
        "max_utterance_ms": int(os.getenv("VAD_MAX_UTTERANCE_MS", "30000")),
        "speech_pad_ms": int(os.getenv("VAD_SPEECH_PAD_MS", "250")),
    }

    server = AsyncServer.from_uri(args.uri)
    await server.run(lambda reader, writer: WyomingHandler(reader, writer, transcriber=transcribe_pcm, settings=settings))


if __name__ == "__main__":
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    asyncio.run(main())
