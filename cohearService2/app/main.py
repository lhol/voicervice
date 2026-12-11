import asyncio
import json
import os
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode

import httpx
import uvicorn
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

COHEAR_URL = os.getenv("COHEAR_URL", "http://127.0.0.1:8080").rstrip("/")
API_TOKEN = os.getenv("API_TOKEN", "")
MAX_UPLOAD = int(os.getenv("MAX_UPLOAD_MIB", "256")) * 1024 * 1024
POLL_SECONDS = float(os.getenv("STREAM_POLL_SECONDS", "0.10"))
SEND_BYTES = int(os.getenv("STREAM_SEND_BYTES", "6400"))
DEFAULT_LANGUAGE = os.getenv("DEFAULT_LANGUAGE", "de")
DEFAULT_MODE = os.getenv("DEFAULT_MODE", "verbatim")

app = FastAPI(title="cohear live transcription gateway", version="2.0.0")


def require_token(value: Optional[str]) -> None:
    if API_TOKEN and value != f"Bearer {API_TOKEN}":
        raise HTTPException(status_code=401, detail="Invalid bearer token")


async def ffmpeg_file_to_wav(source: Path, target: Path, profile: str) -> None:
    filters = {
        "none": "anull",
        "light": "highpass=f=70,afftdn=nf=-28",
        "voice": "highpass=f=90,lowpass=f=7800,afftdn=nf=-25",
        "aggressive": "highpass=f=110,lowpass=f=7200,afftdn=nf=-20",
    }
    if profile not in filters:
        raise HTTPException(400, f"Unknown filter_profile: {profile}")
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
        "-af", filters[profile], "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(target),
        stderr=asyncio.subprocess.PIPE,
    )
    _, err = await proc.communicate()
    if proc.returncode:
        raise HTTPException(415, f"FFmpeg could not decode audio: {err.decode(errors='replace')[-1000:]}")


@app.get("/health")
async def health(authorization: Optional[str] = Header(None)):
    require_token(authorization)
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(f"{COHEAR_URL}/v1/health")
    return JSONResponse(r.json(), status_code=r.status_code)


@app.post("/v1/audio/transcriptions")
async def transcription(
    file: UploadFile = File(...),
    language: str = Form(DEFAULT_LANGUAGE),
    mode: str = Form(DEFAULT_MODE),
    filter_profile: str = Form("none"),
    timestamps: int = Form(0),
    authorization: Optional[str] = Header(None),
):
    require_token(authorization)
    raw = await file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(413, "Upload too large")
    with tempfile.TemporaryDirectory() as td:
        source = Path(td) / (file.filename or "audio.bin")
        wav = Path(td) / "normalized.wav"
        source.write_bytes(raw)
        await ffmpeg_file_to_wav(source, wav, filter_profile)
        query = urlencode({"language": language, "mode": mode, "timestamps": timestamps})
        async with httpx.AsyncClient(timeout=None) as client:
            r = await client.post(
                f"{COHEAR_URL}/v1/transcriptions?{query}",
                content=wav.read_bytes(), headers={"Content-Type": "audio/wav"},
            )
    try:
        body = r.json()
    except Exception:
        body = {"error": {"message": r.text, "type": "upstream_error"}}
    return JSONResponse(body, status_code=r.status_code)


async def open_stream(client: httpx.AsyncClient, config: dict) -> dict:
    payload = {
        "language": config.get("language", DEFAULT_LANGUAGE),
        "mode": config.get("mode", DEFAULT_MODE),
        "sample_rate": 16000,
    }
    r = await client.post(f"{COHEAR_URL}/v1/streams", json=payload)
    r.raise_for_status()
    return r.json()


async def send_pcm(client: httpx.AsyncClient, stream_id: str, data: bytes, end: bool = False) -> dict:
    suffix = "?end=1" if end else ""
    r = await client.post(
        f"{COHEAR_URL}/v1/streams/{stream_id}/audio{suffix}",
        content=data, headers={"Content-Type": "application/octet-stream"},
    )
    r.raise_for_status()
    return r.json()


async def wait_final(client: httpx.AsyncClient, stream_id: str) -> dict:
    while True:
        r = await client.get(f"{COHEAR_URL}/v1/streams/{stream_id}")
        r.raise_for_status()
        state = r.json()
        if state.get("done") or state.get("error"):
            return state
        await asyncio.sleep(POLL_SECONDS)


@app.websocket("/v1/audio/live")
async def live(websocket: WebSocket):
    token = websocket.query_params.get("token", "")
    if API_TOKEN and token != API_TOKEN:
        await websocket.close(code=4401)
        return
    await websocket.accept()
    ffmpeg = None
    pump_task = None
    stream_id = None
    try:
        first = await websocket.receive_text()
        config = json.loads(first)
        audio_format = config.get("format", "f32le")
        sample_rate = int(config.get("sample_rate", 16000))
        if sample_rate < 8000 or sample_rate > 192000:
            raise ValueError("sample_rate must be between 8000 and 192000")
        async with httpx.AsyncClient(timeout=None) as client:
            state = await open_stream(client, config)
            stream_id = state["id"]
            await websocket.send_json({"event": "ready", "stream": state})
            queue: asyncio.Queue[Optional[bytes]] = asyncio.Queue(maxsize=32)

            async def post_chunks():
                buf = bytearray()
                last = None
                while True:
                    chunk = await queue.get()
                    if chunk is None:
                        break
                    buf.extend(chunk)
                    while len(buf) >= SEND_BYTES:
                        part = bytes(buf[:SEND_BYTES]); del buf[:SEND_BYTES]
                        current = await send_pcm(client, stream_id, part)
                        signature = (current.get("final"), current.get("stable"), current.get("tentative"), current.get("done"))
                        if signature != last:
                            await websocket.send_json({"event": "partial", **current})
                            last = signature
                if buf:
                    current = await send_pcm(client, stream_id, bytes(buf))
                    await websocket.send_json({"event": "partial", **current})
                await send_pcm(client, stream_id, b"", end=True)
                final = await wait_final(client, stream_id)
                await websocket.send_json({"event": "final", **final})

            post_task = asyncio.create_task(post_chunks())

            if audio_format == "f32le" and sample_rate == 16000:
                async def accept_direct(data: bytes):
                    await queue.put(data)
            else:
                input_args = {
                    "webm": ["-f", "webm"], "ogg": ["-f", "ogg"], "opus": ["-f", "ogg"],
                    "mp3": ["-f", "mp3"], "wav": ["-f", "wav"], "s16le": ["-f", "s16le", "-ar", str(sample_rate), "-ac", "1"],
                    "f32le": ["-f", "f32le", "-ar", str(sample_rate), "-ac", "1"],
                }.get(audio_format)
                if not input_args:
                    raise ValueError("format must be f32le, s16le, wav, mp3, webm, ogg or opus")
                ffmpeg = await asyncio.create_subprocess_exec(
                    "ffmpeg", "-hide_banner", "-loglevel", "error", *input_args, "-i", "pipe:0",
                    "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1",
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                )
                async def pump_output():
                    while True:
                        data = await ffmpeg.stdout.read(SEND_BYTES)
                        if not data:
                            break
                        await queue.put(data)
                pump_task = asyncio.create_task(pump_output())
                async def accept_direct(data: bytes):
                    ffmpeg.stdin.write(data)
                    await ffmpeg.stdin.drain()

            while True:
                msg = await websocket.receive()
                if msg.get("bytes") is not None:
                    await accept_direct(msg["bytes"])
                elif msg.get("text") is not None:
                    command = json.loads(msg["text"])
                    if command.get("event") == "stop":
                        break
            if ffmpeg:
                ffmpeg.stdin.close()
                await ffmpeg.wait()
                if pump_task:
                    await pump_task
                if ffmpeg.returncode:
                    err = (await ffmpeg.stderr.read()).decode(errors="replace")
                    raise RuntimeError(f"FFmpeg stream decoder failed: {err[-1000:]}")
            await queue.put(None)
            await post_task
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        with suppress(Exception):
            await websocket.send_json({"event": "error", "message": str(exc)})
    finally:
        if ffmpeg and ffmpeg.returncode is None:
            ffmpeg.kill()
        if stream_id:
            with suppress(Exception):
                async with httpx.AsyncClient(timeout=5) as client:
                    await client.delete(f"{COHEAR_URL}/v1/streams/{stream_id}")
        with suppress(Exception):
            await websocket.close()


if __name__ == "__main__":
    uvicorn.run("app.main:app", host="0.0.0.0", port=8080, log_level="info")
