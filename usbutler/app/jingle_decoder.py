"""Decode uploads in a separate, unprivileged container over a Unix socket."""

import logging
import socketserver
import subprocess
from pathlib import Path

from app.jingle_audio import (
    DECODER_SOCKET,
    MAX_PCM_BYTES,
    MAX_SECONDS,
    MAX_UPLOAD_BYTES,
    SAMPLE_RATE,
)

logger = logging.getLogger(__name__)

INPUT = [
    "-v",
    "error",
    "-protocol_whitelist",
    "pipe",
    "-format_whitelist",
    "wav,mp3,ogg",
    "-threads",
    "1",
    "-i",
    "pipe:0",
]


def decode_audio(upload: bytes) -> bytes:
    # FFmpeg and FFprobe report errors to the decoder container's stderr.
    probe = subprocess.run(
        ["ffprobe", *INPUT, "-show_entries", "stream=codec_type", "-of", "csv=p=0"],
        input=upload,
        stdout=subprocess.PIPE,
        timeout=5,
    )
    if probe.returncode or probe.stdout.split() != [b"audio"]:
        raise ValueError("Expected a WAV, MP3, or Ogg file with one audio stream")

    decoded = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-xerror",
            "-filter_threads",
            "1",
            *INPUT,
            "-map",
            "0:a:0",
            "-t",
            str(MAX_SECONDS),
            "-ac",
            "1",
            "-ar",
            str(SAMPLE_RATE),
            "-c:a",
            "pcm_s16le",
            "-threads:a",
            "1",
            "-f",
            "s16le",
            "pipe:1",
        ],
        input=upload,
        stdout=subprocess.PIPE,
        timeout=8,
    )
    if decoded.returncode or not 0 < len(decoded.stdout) <= MAX_PCM_BYTES:
        raise ValueError("Could not decode uploaded audio")
    return decoded.stdout


class DecodeRequest(socketserver.StreamRequestHandler):
    timeout = 5

    def handle(self) -> None:
        # The client half-closes after sending the upload. The response begins
        # with a status byte, followed by PCM on success, and ends at EOF.
        try:
            upload = self.rfile.read(MAX_UPLOAD_BYTES + 1)
            if not 0 < len(upload) <= MAX_UPLOAD_BYTES:
                raise ValueError("Invalid upload size")
            response = b"\x00" + decode_audio(upload)
        except ValueError:
            response = b"\x01"
        except (OSError, subprocess.TimeoutExpired):
            logger.exception("Jingle decoder failed")
            response = b"\x02"
        try:
            self.wfile.write(response)
        except OSError:
            pass  # The client timed out or disconnected.


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    socket_path = Path(DECODER_SOCKET)
    socket_path.unlink(missing_ok=True)
    with socketserver.UnixStreamServer(str(socket_path), DecodeRequest) as server:
        socket_path.chmod(0o660)
        server.serve_forever()


if __name__ == "__main__":
    main()
