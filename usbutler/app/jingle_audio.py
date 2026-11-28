"""Validate PCM WAV files and adjust their sample levels."""

import struct
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import repeat

MAX_UPLOAD_BYTES = 10_000_000
MAX_JINGLE_SECONDS = 15
MAX_FADE_SECONDS = 5
PCM_SUBFORMAT = bytes.fromhex("0100000000001000800000aa00389b71")


class JingleTooLong(ValueError):
    """The WAV file exceeds the upload duration limit."""


@dataclass(frozen=True)
class PcmWave:
    channels: int
    sample_rate: int
    sample_width: int
    valid_bits: int
    data_start: int
    data_end: int

    @property
    def frame_size(self) -> int:
        return self.channels * self.sample_width

    @property
    def frame_count(self) -> int:
        return (self.data_end - self.data_start) // self.frame_size

    @property
    def duration(self) -> float:
        return self.frame_count / self.sample_rate


def parse_pcm_wav(wav: bytes | bytearray) -> PcmWave:
    if wav[:4] != b"RIFF" or wav[8:12] != b"WAVE":
        raise ValueError("Expected a RIFF WAV file")
    if struct.unpack_from("<I", wav, 4)[0] + 8 != len(wav):
        raise ValueError("Invalid RIFF size")

    fmt = data = None
    offset = 12
    while offset < len(wav):
        if len(wav) - offset < 8:
            raise ValueError("Incomplete WAV chunk header")
        name, size = struct.unpack_from("<4sI", wav, offset)
        start = offset + 8
        end = start + size
        if end > len(wav):
            raise ValueError("Incomplete WAV chunk")
        if name == b"fmt ":
            if fmt is not None or size < 16:
                raise ValueError("Invalid WAV format chunk")
            fmt = (start, size)
        elif name == b"data":
            if fmt is None or data is not None or not size:
                raise ValueError("Invalid WAV data chunk")
            data = (start, end)
        offset = end + (size % 2)

    if fmt is None or data is None:
        raise ValueError("Missing WAV format or data chunk")
    start, size = fmt
    code, channels, rate, _, alignment, bits = struct.unpack_from("<HHIIHH", wav, start)
    valid_bits = bits
    if code == 0xFFFE and size >= 40 and wav[start + 24 : start + 40] == PCM_SUBFORMAT:
        extension_size, valid_bits = struct.unpack_from("<HH", wav, start + 16)
        if not 22 <= extension_size <= size - 18:
            raise ValueError("Invalid PCM format extension")
    elif code != 1:
        raise ValueError("Expected uncompressed integer PCM")
    if (
        bits not in (8, 16, 24, 32)
        or not 1 <= valid_bits <= bits
        or not (channels and rate)
    ):
        raise ValueError("Invalid PCM format")

    pcm = PcmWave(channels, rate, bits // 8, valid_bits, *data)
    if alignment != pcm.frame_size or (pcm.data_end - pcm.data_start) % pcm.frame_size:
        raise ValueError("Invalid PCM frame alignment")
    return pcm


def prepare_wav(upload: bytearray, *, fade: bool = True) -> tuple[bytes, float]:
    pcm = parse_pcm_wav(upload)
    if pcm.frame_count > MAX_JINGLE_SECONDS * pcm.sample_rate:
        raise JingleTooLong(f"Jingles must be {MAX_JINGLE_SECONDS} seconds or shorter")
    duration = pcm.duration
    if fade:
        if duration <= 5:
            fade_seconds = duration / 5
        else:
            portion = (duration - 5) / (MAX_JINGLE_SECONDS - 5)
            fade_seconds = 1 + (MAX_FADE_SECONDS - 1) * portion
        fade_frames = max(1, round(fade_seconds * pcm.sample_rate))
        fade_start = pcm.data_end - fade_frames * pcm.frame_size
        fade_steps = max(1, fade_frames - 1)
        gains = (frame / fade_steps for frame in range(fade_frames - 1, -1, -1))
        _scale_pcm_frames(upload, pcm, fade_start, gains)
    return bytes(upload), duration


def apply_volume(wav: bytes, pcm: PcmWave, volume: int) -> bytes:
    if volume == 100:
        return wav
    adjusted = bytearray(wav)
    _scale_pcm_frames(
        adjusted, pcm, pcm.data_start, repeat(volume / 100, pcm.frame_count)
    )
    return bytes(adjusted)


def _scale_pcm_frames(
    wav: bytearray, pcm: PcmWave, start: int, gains: Iterable[float]
) -> None:
    frame_size = pcm.frame_size
    sample_width = pcm.sample_width
    signed = sample_width != 1
    bias = 0 if signed else 128  # WAV stores 8-bit samples as unsigned PCM.
    padding_bits = sample_width * 8 - pcm.valid_bits

    for frame_start, gain in zip(range(start, pcm.data_end, frame_size), gains):
        for offset in range(frame_start, frame_start + frame_size, sample_width):
            end = offset + sample_width
            sample = int.from_bytes(wav[offset:end], "little", signed=signed) - bias
            adjusted = (round((sample >> padding_bits) * gain) << padding_bits) + bias
            wav[offset:end] = adjusted.to_bytes(sample_width, "little", signed=signed)
