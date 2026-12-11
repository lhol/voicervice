from __future__ import annotations
import argparse, asyncio, logging, os
from contextlib import suppress
from dataclasses import dataclass
import httpx
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.event import Event
from wyoming.info import AsrModel, AsrProgram, Attribution, Info
from wyoming.server import AsyncEventHandler, AsyncServer
from wyoming.snd import VoiceStarted, VoiceStopped
from wyoming.stt import Transcribe, Transcript
from vad_endpoint import VadEndpointDetector

LOG = logging.getLogger("wyoming-cohear")
COHEAR_URL=os.getenv("COHEAR_URL","http://cohear-engine:8080").rstrip("/")
POLL=float(os.getenv("WYOMING_STREAM_POLL_SECONDS","0.10"))
SEND_BYTES=int(os.getenv("WYOMING_STREAM_SEND_BYTES","6400"))
STREAMING=os.getenv("WYOMING_STREAMING","true").lower() in ("1","true","yes","on")

@dataclass
class Session:
    request: Transcribe|None=None
    stream_id: str|None=None
    pending: bytearray|None=None
    sent_text: str=""
    ended: bool=False

class Handler(AsyncEventHandler):
    def __init__(self,*args,settings,**kw):
        super().__init__(*args,**kw); self.settings=settings; self.vad=VadEndpointDetector(**settings); self.s=Session(pending=bytearray()); self.client=httpx.AsyncClient(timeout=None)
    async def handle_event(self,event:Event)->bool:
        if event.type=="describe":
            info=Info(asr=[AsrProgram(name="cohear",description="cohear live STT with Silero VAD endpointing",attribution=Attribution(name="cohear",url="https://github.com/lhol/cohear"),installed=True,models=[AsrModel(name=os.getenv("COHEAR_MODEL_NAME","cohear"),languages=[os.getenv("COHEAR_LANGUAGE","de")],installed=True)],supports_transcript_streaming=STREAMING,requires_external_vad=False)])
            await self.write_event(info.event()); return True
        if Transcribe.is_type(event.type):
            self.s=Session(request=Transcribe.from_event(event),pending=bytearray()); self.vad.reset(); await self._open();
            if STREAMING: await self.write_event(Event(type="transcript-start",data={"language":self._language()})); return True
        if AudioStart.is_type(event.type):
            a=AudioStart.from_event(event)
            if (a.rate,a.width,a.channels)!=(16000,2,1): raise ValueError(f"Wyoming audio must be 16 kHz mono s16le; got {a.rate}/{a.width}/{a.channels}")
            return True
        if AudioChunk.is_type(event.type) and not self.s.ended:
            c=AudioChunk.from_event(event); self.s.pending.extend(c.audio)
            d=self.vad.process(c.audio)
            if d.voice_started: await self.write_event(VoiceStarted().event())
            await self._flush(False)
            if d.voice_stopped: await self.write_event(VoiceStopped().event())
            if d.endpoint: await self._finish(True)
            return True
        if AudioStop.is_type(event.type):
            if not self.s.ended: await self._finish(False)
            return True
        return True
    def _language(self): return (self.s.request.language if self.s.request else None) or os.getenv("COHEAR_LANGUAGE","de")
    async def _open(self):
        r=await self.client.post(f"{COHEAR_URL}/v1/streams",json={"language":self._language(),"mode":os.getenv("COHEAR_MODE","verbatim"),"sample_rate":16000}); r.raise_for_status(); self.s.stream_id=r.json()["id"]
    async def _state(self):
        r=await self.client.get(f"{COHEAR_URL}/v1/streams/{self.s.stream_id}"); r.raise_for_status(); return r.json()
    async def _emit(self,state):
        # cohear separates immutable final text, stable text and tentative text.
        # Wyoming chunks contain only newly committed immutable text, never tentative words.
        committed=(state.get("final") or "").strip()
        if STREAMING and committed and committed.startswith(self.s.sent_text):
            delta=committed[len(self.s.sent_text):].strip()
            if delta:
                await self.write_event(Event(type="transcript-chunk",data={"text":delta,"language":self._language()})); self.s.sent_text=committed
        return state
    async def _flush(self,force):
        while len(self.s.pending)>=SEND_BYTES or (force and self.s.pending):
            n=SEND_BYTES if len(self.s.pending)>=SEND_BYTES else len(self.s.pending); data=bytes(self.s.pending[:n]); del self.s.pending[:n]
            r=await self.client.post(f"{COHEAR_URL}/v1/streams/{self.s.stream_id}/audio",content=data,headers={"Content-Type":"application/octet-stream"}); r.raise_for_status(); await self._emit(r.json())
    async def _finish(self,endpointed):
        self.s.ended=True; await self._flush(True)
        r=await self.client.post(f"{COHEAR_URL}/v1/streams/{self.s.stream_id}/audio?end=1",content=b"",headers={"Content-Type":"application/octet-stream"}); r.raise_for_status(); await self._emit(r.json())
        while True:
            state=await self._emit(await self._state())
            if state.get("done") or state.get("error"): break
            await asyncio.sleep(POLL)
        text=(state.get("text") or state.get("final") or "").strip()
        if STREAMING:
            await self.write_event(Event(type="transcript-stop",data={"language":self._language()}))
        await self.write_event(Transcript(text=text,language=self._language()).event())
        LOG.info("final endpointed=%s text=%r",endpointed,text)
        with suppress(Exception): await self.client.delete(f"{COHEAR_URL}/v1/streams/{self.s.stream_id}")
    async def disconnect(self):
        with suppress(Exception): await self.client.aclose()

async def main():
    p=argparse.ArgumentParser(); p.add_argument("--uri",default=os.getenv("WYOMING_URI","tcp://0.0.0.0:10300")); a=p.parse_args()
    settings={"threshold":float(os.getenv("VAD_THRESHOLD","0.5")),"start_threshold":float(os.getenv("VAD_START_THRESHOLD","0.5")),"end_threshold":float(os.getenv("VAD_END_THRESHOLD","0.35")),"min_speech_ms":int(os.getenv("VAD_MIN_SPEECH_MS","160")),"endpoint_silence_ms":int(os.getenv("VAD_ENDPOINT_SILENCE_MS","700")),"min_utterance_ms":int(os.getenv("VAD_MIN_UTTERANCE_MS","1000")),"max_utterance_ms":int(os.getenv("VAD_MAX_UTTERANCE_MS","30000")),"speech_pad_ms":int(os.getenv("VAD_SPEECH_PAD_MS","250"))}
    server=AsyncServer.from_uri(a.uri); await server.run(lambda r,w: Handler(r,w,settings=settings))
if __name__=="__main__": logging.basicConfig(level=os.getenv("LOG_LEVEL","INFO")); asyncio.run(main())
