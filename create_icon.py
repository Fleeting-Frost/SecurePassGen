"""Generate a multi-resolution anti-aliased app icon (.ico)."""

import os
from PIL import Image, ImageDraw


def _lerp_color(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int, int]:
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
        255,
    )


def create_icon(output_path: str) -> str:
    """Render a supersampled 512x512 shield + padlock icon and export multi-size ICO."""
    s = 512
    cx = s // 2

    # Build diagonal indigo -> violet gradient
    grad = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    px = grad.load()
    c_top = (99, 102, 241)     # Indigo #6366F1
    c_bot = (124, 58, 237)     # Violet #7C3AED
    for y in range(s):
        for x in range(s):
            t = (x * 0.35 + y * 0.65) / s
            px[x, y] = _lerp_color(c_top, c_bot, min(1.0, max(0.0, t)))

    # Shield mask
    mask = Image.new("L", (s, s), 0)
    md = ImageDraw.Draw(mask)
    shield_pts = [
        (cx, 38),
        (s - 66, 98),
        (s - 72, 266),
        (cx, s - 38),
        (72, 266),
        (66, 98),
    ]
    md.polygon(shield_pts, fill=255)
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)

    draw = ImageDraw.Draw(img)
    inner_pts = [
        (cx, 58),
        (s - 86, 112),
        (s - 92, 262),
        (cx, s - 60),
        (92, 262),
        (86, 112),
    ]
    draw.line(inner_pts + [inner_pts[0]], fill=(255, 255, 255, 70), width=6)

    # Padlock shackle
    sh_w, sh_h = 112, 116
    sh_left = cx - sh_w // 2
    sh_top = 148
    draw.arc([sh_left, sh_top, sh_left + sh_w, sh_top + sh_h], start=180, end=0,
             fill=(255, 255, 255, 255), width=26)
    draw.rectangle([sh_left, sh_top + sh_h // 2 - 4, sh_left + 25, 238], fill=(255, 255, 255, 255))
    draw.rectangle([sh_left + sh_w - 26, sh_top + sh_h // 2 - 4, sh_left + sh_w - 1, 238],
                   fill=(255, 255, 255, 255))

    # Padlock body
    body_w, body_h = 168, 134
    body_left = cx - body_w // 2
    body_top = 228
    draw.rounded_rectangle(
        [body_left, body_top, body_left + body_w, body_top + body_h],
        radius=26,
        fill=(255, 255, 255, 255),
    )

    # Keyhole
    kh_y = body_top + 52
    kh_r = 18
    draw.ellipse([cx - kh_r, kh_y - kh_r, cx + kh_r, kh_y + kh_r], fill=(91, 79, 239, 255))
    draw.polygon([
        (cx - 9, kh_y + 10),
        (cx + 9, kh_y + 10),
        (cx + 13, body_top + 104),
        (cx - 13, body_top + 104),
    ], fill=(91, 79, 239, 255))

    base = img.resize((256, 256), Image.LANCZOS)
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    base.save(output_path, format="ICO", sizes=sizes)
    return output_path


if __name__ == "__main__":
    out = create_icon(os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "icon.ico"))
    print(f"Icon saved to {out} ({os.path.getsize(out)} bytes)")
