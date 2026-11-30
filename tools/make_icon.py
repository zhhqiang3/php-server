# -*- coding: utf-8 -*-
"""生成「岚栈 LanStack」应用图标（方案 A：层岚）。

设计要素（与 Stitch 设计稿一致）：
- 深蓝渐变底 #2f6fb5 -> #3f92d9，squircle 圆角
- 三层层叠山峰/栈台剪影，白色半透明，越上层越亮
- 峰顶一线蓝白色雾气光晕
产物：assets/icon.ico + assets/icon-{16,24,32,48,64,128,256}.png + assets/icon.svg
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"

S = 256  # 主画布尺寸
CORNER = 58  # 圆角半径
C_DARK = (0x2F, 0x6F, 0xB5)  # 渐变深端
C_LIGHT = (0x3F, 0x92, 0xD9)  # 渐变亮端


def rounded_mask(size: int, radius: int) -> Image.Image:
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    return m


def base_gradient() -> Image.Image:
    img = Image.new("RGBA", (S, S))
    for y in range(S):
        # 垂直渐变：底部深、顶部亮
        t = 1 - y / (S - 1)
        r = round(C_DARK[0] + (C_LIGHT[0] - C_DARK[0]) * t)
        g = round(C_DARK[1] + (C_LIGHT[1] - C_DARK[1]) * t)
        b = round(C_DARK[2] + (C_LIGHT[2] - C_DARK[2]) * t)
        ImageDraw.Draw(img).line([(0, y), (S, y)], fill=(r, g, b, 255))
    return img


def mountains(img: Image.Image) -> None:
    """三层层叠山峰，白色半透明，越上层越亮。"""
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    # 后层（左）：最暗，偏左且尖顶较高
    d.polygon([(16, 212), (86, 96), (150, 212)], fill=(255, 255, 255, 72))
    # 中层（右）：中等亮度
    d.polygon([(128, 212), (196, 118), (252, 212)], fill=(255, 255, 255, 122))
    # 前层（中，最高）：最亮，稍窄以露出两侧山肩
    d.polygon([(70, 212), (146, 76), (212, 212)], fill=(255, 255, 255, 212))
    # 山脚基准线：一条更亮的栈台横线，呼应「栈」的层叠意象
    d.rectangle((0, 212, S, 216), fill=(255, 255, 255, 96))
    img.alpha_composite(layer)

    # 峰顶雾气光晕：前景峰顶附近的柔光
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((104, 32, 192, 112), fill=(214, 235, 255, 96))
    glow = glow.filter(ImageFilter.GaussianBlur(18))
    img.alpha_composite(glow)


def make_master() -> Image.Image:
    img = base_gradient()
    mountains(img)
    # 圆角裁切
    out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    out.paste(img, (0, 0), rounded_mask(S, CORNER))
    return out


def write_pngs(master: Image.Image) -> None:
    for size in (256, 128, 64, 48, 32, 24, 16):
        img = master.resize((size, size), Image.LANCZOS)
        img.save(ASSETS / f"icon-{size}.png")


def write_ico(master: Image.Image) -> None:
    master.save(
        ASSETS / "icon.ico",
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )


def write_svg() -> None:
    svg = """<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256" viewBox="0 0 256 256">
  <defs>
    <linearGradient id="bg" x1="0" y1="1" x2="0" y2="0">
      <stop offset="0" stop-color="#2f6fb5"/>
      <stop offset="1" stop-color="#3f92d9"/>
    </linearGradient>
    <clipPath id="squircle">
      <rect width="256" height="256" rx="58"/>
    </clipPath>
    <filter id="mist" x="-50%" y="-50%" width="200%" height="200%">
      <feGaussianBlur stdDeviation="11"/>
    </filter>
  </defs>
  <g clip-path="url(#squircle)">
    <rect width="256" height="256" fill="url(#bg)"/>
    <polygon points="24,208 96,108 168,208" fill="#ffffff" opacity="0.345"/>
    <polygon points="120,208 192,122 248,208" fill="#ffffff" opacity="0.518"/>
    <ellipse cx="148" cy="86" rx="52" ry="46" fill="#d6ebff" opacity="0.47" filter="url(#mist)"/>
    <polygon points="64,208 140,84 216,208" fill="#ffffff" opacity="0.804"/>
  </g>
</svg>
"""
    (ASSETS / "icon.svg").write_text(svg, encoding="utf-8")


def main() -> None:
    ASSETS.mkdir(exist_ok=True)
    master = make_master()
    write_pngs(master)
    write_ico(master)
    write_svg()
    print(f"icon assets written to {ASSETS}")


if __name__ == "__main__":
    main()
