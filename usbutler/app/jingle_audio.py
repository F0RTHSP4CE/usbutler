"""Limits and PCM format shared by the API and isolated decoder."""

import io
import sys
import wave
from array import array

MAX_UPLOAD_BYTES = 10_000_000
MAX_SECONDS = 10
SAMPLE_RATE = 48_000
SAMPLE_WIDTH = 2
MAX_PCM_BYTES = MAX_SECONDS * SAMPLE_RATE * SAMPLE_WIDTH
DECODER_SOCKET = "/run/jingle-decoder/socket/decoder.sock"


def prepare_wav(pcm: bytes) -> tuple[bytes, float]:
    """Apply a fade to mono, little-endian 16-bit PCM and wrap it as WAV."""
    if not pcm or len(pcm) > MAX_PCM_BYTES or len(pcm) % SAMPLE_WIDTH:
        raise ValueError("Invalid decoded audio length")

    samples = array("h")
    samples.frombytes(pcm)
    if sys.byteorder != "little":
        samples.byteswap()

    fade_samples = min(SAMPLE_RATE // 2, len(samples) // 2)
    if fade_samples > 1:
        for index in range(fade_samples):
            gain = (fade_samples - 1 - index) / (fade_samples - 1)
            sample_index = len(samples) - fade_samples + index
            samples[sample_index] = round(samples[sample_index] * gain)
    samples[-1] = 0

    if sys.byteorder != "little":
        samples.byteswap()
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, SAMPLE_WIDTH, SAMPLE_RATE, 0, "NONE", "not compressed"))
        wav.writeframes(samples.tobytes())
    return output.getvalue(), len(samples) / SAMPLE_RATE
