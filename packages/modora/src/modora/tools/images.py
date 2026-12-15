# SPDX-License-Identifier: Apache-2.0
"""What an image file is, read from its first bytes: format and size in pixels.

Covers PNG, GIF, JPEG and WebP without decoding the picture (and without an imaging
library). :func:`describe_file` gives a short human description of any file content.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

__all__ = ["ImageInfo", "describe_file", "format_size", "image_info"]


@dataclass(frozen=True, slots=True)
class ImageInfo:
    mimetype: str
    width: int
    height: int

    @property
    def label(self) -> str:
        return self.mimetype.split("/", 1)[1].upper()


def image_info(content: bytes) -> ImageInfo | None:
    """Format and size of ``content`` when it is a PNG, GIF, JPEG or WebP image."""
    try:
        if content.startswith(b"\x89PNG\r\n\x1a\n") and content[12:16] == b"IHDR":
            width, height = struct.unpack(">II", content[16:24])
            return ImageInfo("image/png", width, height)
        if content[:6] in (b"GIF87a", b"GIF89a"):
            width, height = struct.unpack("<HH", content[6:10])
            return ImageInfo("image/gif", width, height)
        if content.startswith(b"\xff\xd8"):
            return _jpeg(content)
        if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
            return _webp(content)
    except struct.error:  # cut short
        return None
    return None


def _jpeg(content: bytes) -> ImageInfo | None:
    pos = 2
    while pos + 4 <= len(content):
        if content[pos] != 0xFF:
            return None
        marker = content[pos + 1]
        if marker == 0xFF:  # fill byte
            pos += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:  # no length
            pos += 2
            continue
        (length,) = struct.unpack(">H", content[pos + 2 : pos + 4])
        # start of frame (baseline, progressive, …), not DHT/JPG/DAC
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack(">HH", content[pos + 5 : pos + 9])
            return ImageInfo("image/jpeg", width, height)
        pos += 2 + length
    return None


def _webp(content: bytes) -> ImageInfo | None:
    chunk = content[12:16]
    if chunk == b"VP8 ":
        width, height = struct.unpack("<HH", content[26:30])
        return ImageInfo("image/webp", width & 0x3FFF, height & 0x3FFF)
    if chunk == b"VP8L":
        bits = int.from_bytes(content[21:25], "little")
        return ImageInfo("image/webp", (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
    if chunk == b"VP8X":
        width = int.from_bytes(content[24:27], "little") + 1
        height = int.from_bytes(content[27:30], "little") + 1
        return ImageInfo("image/webp", width, height)
    return None


def format_size(size: int) -> str:
    """``size`` bytes for people: ``42 bytes``, ``12.3 kB``, ``4.1 MB``."""
    if size < 1000:
        return f"{size} bytes"
    if size < 1_000_000:
        return f"{size / 1000:.1f} kB"
    return f"{size / 1_000_000:.1f} MB"


def describe_file(content: bytes) -> str:
    """``PNG image, 640x480 px, 52.1 kB`` or ``file, 12.3 kB``."""
    info = image_info(content)
    if info is None:
        return f"file, {format_size(len(content))}"
    return f"{info.label} image, {info.width}x{info.height} px, {format_size(len(content))}"
