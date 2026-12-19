"""Turn the Rive renders in art/suju_icon/build/r into ready-to-use icon files.

Rive's --screenshot always draws over an opaque backdrop, so every layer that must be
transparent is rendered twice: on black (<name>_k.png) and on white (<name>_w.png).
For a pixel with straight colour C and alpha a:
    on black: K = a*C          on white: W = a*C + (1 - a)
so  a = 1 - (W - K)  and  C = K / a.   This recovers soft (feathered) edges exactly.

This script only reads/writes PNGs; it never touches the .rml.
Usage: python3 -I make_icon_files.py
"""
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

ART = Path(__file__).resolve().parents[2]          # .../api_monitor/art
R = ART / "suju_icon" / "build" / "r"
OUT = ART / "icons"
PREV = ART / "previews" / "icons"

CONCEPTS = ["face", "peek", "minimal", "moon"]
SPLASH = {"face": "Splash_face", "peek": "Splash_face", "minimal": "Splash_minimal", "moon": "Splash_moon"}
BG_IMAGE = {"face": "BG_face", "peek": "BG_peek", "moon": "BG_moon"}  # minimal = solid colour only
BG_COLOUR = {"face": "#201E4A", "peek": "#322D64", "minimal": "#0B0D14", "moon": "#181837"}
SPLASH_BG = "#0B0D14"


def rgb(name):
    return Image.open(R / f"{name}.png").convert("RGB")


def matte(name):
    k = np.asarray(Image.open(R / f"{name}_k.png").convert("RGB"), dtype=np.float64) / 255
    w = np.asarray(Image.open(R / f"{name}_w.png").convert("RGB"), dtype=np.float64) / 255
    a = np.clip(1.0 - (w - k).mean(axis=2), 0.0, 1.0)
    a[a > 0.985] = 1.0          # the two renders can differ by one level: snap that noise
    a[a < 0.015] = 0.0
    safe = np.where(a > 1e-4, a, 1.0)[..., None]
    c = np.clip(k / safe, 0.0, 1.0)
    c[a <= 1e-4] = 0.0
    out = np.dstack([c, a]) * 255
    return Image.fromarray(np.round(out).astype(np.uint8), "RGBA")


def mask(size, kind):
    m = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(m)
    if kind == "circle":
        d.ellipse([0, 0, size - 1, size - 1], fill=255)
    else:  # squircle-ish / iOS-like rounded square
        d.rounded_rectangle([0, 0, size - 1, size - 1], radius=int(size * 0.225), fill=255)
    return m


def launcher_mock(fg, bg, kind, size=240):
    """Android shows the middle 72dp of the 108dp layers (2/3), masked to the launcher's shape."""
    crop = (1024 - 683) // 2
    layer = Image.alpha_composite(bg.convert("RGBA"), fg).crop((crop, crop, crop + 683, crop + 683))
    layer = layer.resize((size, size), Image.LANCZOS)
    tile = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    tile.paste(layer, (0, 0), mask(size, kind))
    return tile


def themed_mock(mono, size=240):
    """Android 13 themed icon: pale tinted plate + the monochrome alpha in a dark tint."""
    crop = (1024 - 683) // 2
    a = mono.split()[3].crop((crop, crop, crop + 683, crop + 683)).resize((size, size), Image.LANCZOS)
    plate = Image.new("RGBA", (size, size), (222, 214, 250, 255))
    ink = Image.new("RGBA", (size, size), (52, 40, 110, 255))
    plate.paste(ink, (0, 0), a)
    tile = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    tile.paste(plate, (0, 0), mask(size, "circle"))
    return tile


def main():
    PREV.mkdir(parents=True, exist_ok=True)
    mono = matte("Mono")
    sheet_rows = []
    for c in CONCEPTS:
        d = OUT / c
        d.mkdir(parents=True, exist_ok=True)
        icon = rgb(f"Icon_{c}")                      # RGB: no alpha channel at all
        icon.save(d / "icon.png")
        icon.save(PREV / f"{c}.png")
        fg = matte(f"FG_{c}")
        fg.save(d / "adaptive-foreground.png")
        mono.save(d / "adaptive-monochrome.png")
        matte(SPLASH[c]).save(d / "splash-icon.png")
        if c in BG_IMAGE:
            bg = rgb(BG_IMAGE[c])
            bg.save(d / "adaptive-background.png")
        else:
            bg = Image.new("RGB", (1024, 1024), BG_COLOUR[c])
        (d / "colors.txt").write_text(
            f"iOS icon: icon.png (opaque, no alpha channel)\n"
            f"Android adaptiveIcon.backgroundColor: {BG_COLOUR[c]}\n"
            + (f"Android adaptiveIcon.backgroundImage: adaptive-background.png (gradient; overrides the colour)\n"
               if c in BG_IMAGE else "Android adaptiveIcon.backgroundImage: none (solid colour only)\n")
            + f"Splash backgroundColor: {SPLASH_BG}  (app background navy)\n"
            f"Splash image: splash-icon.png (transparent), suggested imageWidth 200\n"
            f"Monochrome: adaptive-monochrome.png (white silhouette on transparent; Android tints it)\n")
        sheet_rows.append((c, icon, fg, bg))

    # Contact sheet: per concept -> iOS icon (rounded), small 60 px, Android circle, squircle, themed, splash
    T = 240
    pad = 24
    cols = 6
    W = pad + cols * (T + pad)
    H = pad + len(sheet_rows) * (T + pad)
    sheet = Image.new("RGBA", (W, H), (24, 26, 36, 255))
    for i, (c, icon, fg, bg) in enumerate(sheet_rows):
        y = pad + i * (T + pad)
        ios = icon.convert("RGBA").resize((T, T), Image.LANCZOS)
        tile = Image.new("RGBA", (T, T), (0, 0, 0, 0))
        tile.paste(ios, (0, 0), mask(T, "squircle"))
        tiles = [tile]
        small = icon.resize((60, 60), Image.LANCZOS).convert("RGBA")
        st = Image.new("RGBA", (T, T), (0, 0, 0, 0))
        sm = Image.new("RGBA", (60, 60), (0, 0, 0, 0))
        sm.paste(small, (0, 0), mask(60, "squircle"))
        st.paste(sm, ((T - 60) // 2, (T - 60) // 2), sm)
        tiles += [st, launcher_mock(fg, bg, "circle"), launcher_mock(fg, bg, "squircle"), themed_mock(mono)]
        sp = Image.new("RGBA", (T, T), (11, 13, 20, 255))
        s_img = Image.open(OUT / c / "splash-icon.png").resize((110, 110), Image.LANCZOS)
        sp.paste(s_img, ((T - 110) // 2, (T - 110) // 2), s_img)
        tiles.append(sp)
        for j, t in enumerate(tiles):
            sheet.alpha_composite(t, (pad + j * (T + pad), y))
    sheet.convert("RGB").save(PREV / "all_icons.png")
    print("done")


if __name__ == "__main__":
    main()
