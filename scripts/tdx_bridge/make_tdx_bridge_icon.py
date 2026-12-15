# -*- coding: utf-8 -*-
"""生成 tdx_bridge_agent.ico（蓝底白字 T，与托盘一致）。"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent / "tdx_bridge_agent.ico"
SIZES = (16, 24, 32, 48, 64, 128, 256)
FONT_CANDIDATES = (
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\msyhbd.ttc",
)


def make(size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    pad = max(1, size // 16)
    radius = max(2, size // 5)
    draw.rounded_rectangle(
        (pad, pad, size - pad - 1, size - pad - 1),
        radius=radius,
        fill=(30, 104, 210, 255),
    )
    font = None
    font_size = max(10, int(size * 0.58))
    for name in FONT_CANDIDATES:
        try:
            font = ImageFont.truetype(name, font_size)
            break
        except Exception:
            pass
    if font is None:
        tw, th = size // 3, size // 2
        x0 = (size - tw) // 2
        y0 = (size - th) // 2
        draw.rectangle((x0, y0, x0 + tw, y0 + max(2, size // 12)), fill=(255, 255, 255, 255))
        stem_w = max(2, size // 10)
        draw.rectangle(
            (size // 2 - stem_w // 2, y0, size // 2 + stem_w // 2, y0 + th),
            fill=(255, 255, 255, 255),
        )
    else:
        bbox = draw.textbbox((0, 0), "T", font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        x = (size - tw) / 2 - bbox[0]
        y = (size - th) / 2 - bbox[1] - size * 0.03
        draw.text((x, y), "T", font=font, fill=(255, 255, 255, 255))
    return img


def main() -> int:
    imgs = [make(s) for s in SIZES]
    imgs[-1].save(OUT, format="ICO", sizes=[(s, s) for s in SIZES])
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
