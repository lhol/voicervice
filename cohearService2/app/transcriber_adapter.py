"""Adapter for the existing cohear gateway.

Replace COHEAR_STREAM_URL if the internal endpoint differs. The endpoint must accept
raw 16 kHz mono s16le PCM and return JSON with a 'text' field.
"""
from __future__ import annotations

import os
import httpx


async def transcribe_pcm(pcm: bytes, language: str) -> str:
    url = os.getenv("COHEAR_TRANSCRIBE_PCM_URL", "http://gateway:8080/internal/transcribe/pcm")
    timeout = float(os.getenv("COHEAR_TRANSCRIBE_TIMEOUT", "120"))
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            url,
            params={"language": language, "sample_rate": 16000, "sample_width": 2, "channels": 1},
            content=pcm,
            headers={"Content-Type": "application/octet-stream"},
        )
        response.raise_for_status()
        return response.json().get("text", "")
