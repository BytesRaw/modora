# SPDX-License-Identifier: Apache-2.0
"""Image format and size read from a file's first bytes (modora.tools.images)."""

from __future__ import annotations

import base64
import struct

from modora.tests import make_png
from modora.tools.images import describe_file, format_size, image_info

GIF_1PX = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")


def _jpeg(width: int, height: int) -> bytes:
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app0 + sof + b"\xff\xd9"


def _webp_vp8x(width: int, height: int) -> bytes:
    body = b"\x00" * 4 + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    return (
        b"RIFF"
        + struct.pack("<I", 4 + 8 + len(body))
        + b"WEBPVP8X"
        + struct.pack("<I", len(body))
        + body
    )


def test_formats_and_sizes():
    png = image_info(make_png(40, 30))
    assert png is not None and (png.mimetype, png.width, png.height) == ("image/png", 40, 30)
    gif = image_info(GIF_1PX)
    assert gif is not None and (gif.mimetype, gif.width, gif.height) == ("image/gif", 1, 1)
    jpeg = image_info(_jpeg(640, 480))
    assert jpeg is not None and (jpeg.mimetype, jpeg.width, jpeg.height) == ("image/jpeg", 640, 480)
    webp = image_info(_webp_vp8x(300, 200))
    assert webp is not None and (webp.mimetype, webp.width, webp.height) == ("image/webp", 300, 200)


def test_other_and_cut_files_are_not_images():
    assert image_info(b"%PDF-1.4") is None
    assert image_info(b"") is None
    assert image_info(make_png()[:14]) is None
    assert image_info(b"\xff\xd8\xff\xe0\x00") is None


def test_descriptions():
    assert describe_file(GIF_1PX) == "GIF image, 1x1 px, 42 bytes"
    assert describe_file(b"hello") == "file, 5 bytes"
    assert format_size(12_300) == "12.3 kB" and format_size(4_100_000) == "4.1 MB"
