"""
tts.py — speech synthesis, one request per sentence chunk.

Fish Audio is used when FISH_API_KEY is set. Without it (or with
JARVIS_TTS=edge) JARVIS falls back to Microsoft Edge's free neural voices
via the `edge-tts` package: no key, no account, works on Windows/macOS/Linux.
Pick the voice with EDGE_VOICE (default en-GB-RyanNeural, a British male).

The response is streamed so time-to-first-byte can be measured; the chunk is
returned whole because the browser decodes one complete MP3 per chunk.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import Optional

import httpx

log = logging.getLogger("jarvis.tts")

FISH_TTS_URL = "https://api.fish.audio/v1/tts"


EDGE_VOICE = os.getenv("EDGE_VOICE", "en-GB-RyanNeural")
EDGE_RATE = os.getenv("EDGE_RATE", "+0%")      # e.g. "+10%" to speak faster
TTS_ENGINE = os.getenv("JARVIS_TTS", "auto").lower()   # auto | fish | edge


def engine(api_key: str) -> str:
    """Which engine will actually speak: 'fish' or 'edge'."""
    if TTS_ENGINE == "edge":
        return "edge"
    if TTS_ENGINE == "fish":
        return "fish"
    return "fish" if api_key and api_key != "your-fish-audio-api-key-here" else "edge"


@dataclass
class SynthResult:
    audio: bytes
    first_byte_sec: float
    total_sec: float


async def synthesize_chunk(text: str, *, api_key: str, voice_id: str,
                           client: Optional[httpx.AsyncClient] = None,
                           latency: str = "balanced", timeout: float = 15.0) -> Optional[SynthResult]:
    text = (text or "").strip()
    if not text:
        return None
    if engine(api_key) == "edge":
        return await synthesize_edge(text)
    if not api_key:
        return None
    own = client is None
    client = client or httpx.AsyncClient(timeout=timeout)
    t0 = time.monotonic()
    first: Optional[float] = None
    buf = bytearray()
    try:
        async with client.stream(
            "POST", FISH_TTS_URL,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"text": text, "reference_id": voice_id, "format": "mp3", "mp3_bitrate": 128, "latency": latency},
            timeout=timeout,
        ) as resp:
            if resp.status_code != 200:
                log.error(f"TTS {resp.status_code} for {text[:40]!r}")
                return None
            async for part in resp.aiter_bytes():
                if first is None:
                    first = time.monotonic() - t0
                buf.extend(part)
    except (httpx.HTTPError, OSError) as e:
        log.error(f"TTS error: {e}")
        return None
    finally:
        if own:
            try:
                await client.aclose()
            except Exception as e:      # never turn a clean None into an exception
                log.debug(f"TTS client close failed: {e}")
    if not buf:
        return None
    return SynthResult(bytes(buf), first if first is not None else 0.0, time.monotonic() - t0)


async def synthesize_edge(text: str, *, voice: Optional[str] = None,
                          rate: Optional[str] = None) -> Optional[SynthResult]:
    """Free fallback: Microsoft Edge neural TTS, returned as one MP3."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        import edge_tts
    except ImportError:
        log.error("edge-tts is not installed: run `pip install edge-tts` (or set FISH_API_KEY)")
        return None
    t0 = time.monotonic()
    first: Optional[float] = None
    buf = bytearray()
    try:
        comm = edge_tts.Communicate(text, voice or EDGE_VOICE, rate=rate or EDGE_RATE)
        async for part in comm.stream():
            if part.get("type") == "audio":
                if first is None:
                    first = time.monotonic() - t0
                buf.extend(part["data"])
    except Exception as e:
        log.error(f"edge-tts error: {e}")
        return None
    if not buf:
        return None
    return SynthResult(bytes(buf), first if first is not None else 0.0, time.monotonic() - t0)
