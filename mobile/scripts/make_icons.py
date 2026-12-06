"""
Draws the KTM-WDC app icons (amber tile + navy "warehouse" mark, as on the landing page header).
Run from the mobile/ folder:  ..\\venv\\Scripts\\python.exe scripts\\make_icons.py
App 1 (client): white background.  App 2 (ops): dark navy background.
"""
import os
from PIL import Image, ImageDraw

AMBER = (245, 158, 11, 255)
NAVY = (15, 23, 42, 255)
WHITE = (255, 255, 255, 255)
SS = 4  # supersampling


def mark(size):
    """Amber rounded tile with the navy warehouse glyph (lucide 'warehouse', 24-unit grid)."""
    S = size * SS
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.22), fill=AMBER)
    pad = S * 0.18
    u = (S - 2 * pad) / 24.0

    def P(x, y):
        return (pad + x * u, pad + y * u)

    w = max(2, int(2.1 * u))
    outline = [P(12, 22), P(3, 22), P(2, 21), P(2, 8.35), P(3.26, 6.5), P(12, 3), P(20.74, 6.5), P(22, 8.35),
               P(22, 21), P(21, 22), P(12, 22)]
    d.line(outline, fill=NAVY, width=w, joint="curve")
    d.rectangle([*P(6, 10), *P(18, 22)], outline=NAVY, width=w)
    d.line([P(6, 14), P(18, 14)], fill=NAVY, width=w)
    d.line([P(6, 18), P(18, 18)], fill=NAVY, width=w)
    return img.resize((size, size), Image.LANCZOS)


def on_background(canvas, tile_frac, bg):
    img = Image.new("RGBA", (canvas, canvas), bg)
    t = int(canvas * tile_frac)
    m = mark(t)
    img.alpha_composite(m, ((canvas - t) // 2, (canvas - t) // 2))
    return img


def main():
    root = os.path.join(os.path.dirname(__file__), "..", "assets")
    os.makedirs(root, exist_ok=True)
    mark(512).save(os.path.join(root, "logo-mark.png"))
    for variant, bg in (("client", WHITE), ("ops", NAVY)):
        out = os.path.join(root, variant)
        os.makedirs(out, exist_ok=True)
        on_background(1024, 0.70, bg).convert("RGB").save(os.path.join(out, "icon.png"))
        # Android adaptive icon: foreground must fit inside the centre ~66% safe zone
        on_background(1024, 0.50, (0, 0, 0, 0)).save(os.path.join(out, "adaptive-icon.png"))
        on_background(1024, 0.36, bg).save(os.path.join(out, "splash.png"))
    print("icons written to", os.path.abspath(root))


if __name__ == "__main__":
    main()
