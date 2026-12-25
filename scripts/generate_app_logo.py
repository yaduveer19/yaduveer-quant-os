"""Generate the YADUVEER QUANT OS brand logo (SVG + multi-resolution Windows ICO).

Design: deep obsidian rounded squircle with a crisp luminous cyan-to-gold
quantum diamond / spark emblem.

Outputs:
- desktop/assets/yaduveer_logo.svg
- desktop/assets/yaduveer_logo.ico (16, 32, 48, 64, 128, 256)
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS_DIR = ROOT / "desktop" / "assets"
SVG_PATH = ASSETS_DIR / "yaduveer_logo.svg"
ICO_PATH = ASSETS_DIR / "yaduveer_logo.ico"

SVG_CONTENT = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" width="256" height="256">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#0b1220"/>
      <stop offset="100%" stop-color="#04070d"/>
    </linearGradient>
    <linearGradient id="spark" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#22d3ee"/>
      <stop offset="55%" stop-color="#7dd3fc"/>
      <stop offset="100%" stop-color="#f5c451"/>
    </linearGradient>
    <linearGradient id="edge" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#22d3ee" stop-opacity="0.85"/>
      <stop offset="100%" stop-color="#f5c451" stop-opacity="0.75"/>
    </linearGradient>
    <filter id="glow" x="-30%" y="-30%" width="160%" height="160%">
      <feGaussianBlur stdDeviation="5" result="blur"/>
      <feMerge>
        <feMergeNode in="blur"/>
        <feMergeNode in="SourceGraphic"/>
      </feMerge>
    </filter>
  </defs>
  <rect x="8" y="8" width="240" height="240" rx="56" fill="url(#bg)"/>
  <rect x="8" y="8" width="240" height="240" rx="56" fill="none" stroke="url(#edge)" stroke-width="4"/>
  <g filter="url(#glow)">
    <path d="M128 44 L196 128 L128 212 L60 128 Z" fill="none" stroke="url(#spark)" stroke-width="10" stroke-linejoin="round"/>
    <path d="M128 78 L162 128 L128 178 L94 128 Z" fill="url(#spark)"/>
    <path d="M128 44 L128 78 M128 178 L128 212 M60 128 L94 128 M162 128 L196 128" stroke="url(#spark)" stroke-width="6" stroke-linecap="round" opacity="0.85"/>
  </g>
</svg>
"""


def _draw_icon(size: int):
    """Draw the emblem with Pillow primitives matching the SVG."""
    from PIL import Image, ImageDraw

    scale = 4  # supersample for smooth edges
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    def p(x, y):
        return (x / 256.0 * s, y / 256.0 * s)

    # Rounded obsidian squircle background.
    radius = int(56 / 256.0 * s)
    draw.rounded_rectangle([p(8, 8), p(248, 248)], radius=radius, fill=(9, 16, 29, 255))
    # Gradient-ish border ring (cyan top-left to gold bottom-right via two arcs).
    draw.rounded_rectangle([p(8, 8), p(248, 248)], radius=radius, outline=(34, 211, 238, 220), width=max(1, int(4 / 256.0 * s)))

    # Cyan -> gold diamond spark: draw diamond as two-tone triangles.
    cyan = (34, 211, 238, 255)
    sky = (125, 211, 252, 255)
    gold = (245, 196, 81, 255)
    # Outer diamond ring approximated with thick line segments.
    outer = [p(128, 44), p(196, 128), p(128, 212), p(60, 128)]
    lw = max(1, int(10 / 256.0 * s))
    for i in range(4):
        a = outer[i]
        b = outer[(i + 1) % 4]
        color = [cyan, sky, gold, sky][i]
        draw.line([a, b], fill=color, width=lw, joint="curve")
        # round joins
        r = lw // 2
        draw.ellipse([a[0] - r, a[1] - r, a[0] + r, a[1] + r], fill=color)

    # Inner filled diamond, split left/right for a cyan-to-gold gradient feel.
    top = p(128, 78)
    bottom = p(128, 178)
    left = p(94, 128)
    right = p(162, 128)
    draw.polygon([top, left, bottom], fill=sky)
    draw.polygon([top, right, bottom], fill=gold)

    # Cardinal spark ticks.
    tick_w = max(1, int(6 / 256.0 * s))
    ticks = [
        (p(128, 44), p(128, 78), cyan),
        (p(128, 178), p(128, 212), gold),
        (p(60, 128), p(94, 128), cyan),
        (p(162, 128), p(196, 128), gold),
    ]
    for a, b, color in ticks:
        draw.line([a, b], fill=color, width=tick_w)

    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    SVG_PATH.write_text(SVG_CONTENT, encoding="utf-8")

    from PIL import Image

    sizes = [16, 32, 48, 64, 128, 256]
    base = _draw_icon(256)
    base.save(ICO_PATH, format="ICO", sizes=[(sz, sz) for sz in sizes])
    # Also save a PNG preview for docs/tests.
    base.save(ASSETS_DIR / "yaduveer_logo.png", format="PNG")
    print(f"Wrote {SVG_PATH} ({SVG_PATH.stat().st_size} bytes)")
    print(f"Wrote {ICO_PATH} ({ICO_PATH.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
