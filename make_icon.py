"""Draws soundboard.ico: a dark tile with a grid of bright buttons, like the app."""

import os
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
BG, EDGE = (22, 22, 29), (48, 48, 64)
COLORS = ["#00e5ff", "#76ff03", "#ffea00", "#ff9100", "#ff1744", "#f50baf", "#b04dff", "#2979ff"]
# Hand-picked color order (indexes into COLORS) so neighbours never match
CELL_ORDER = [0, 1, 2, 3, 4, 5, 6, 7, 2, 0, 3, 1, 7, 4, 1, 5]
SS = 4  # supersampling for smooth edges


def draw(size, cols, sound_rows, obs_row):
    s = size * SS
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=s * 0.2, fill=BG,
                        outline=EDGE, width=max(SS, s // 64))

    pad = s * (0.12 if size >= 24 else 0.1)
    gap = s * (0.045 if size >= 48 else 0.06)
    section_gap = gap * 1.4 if obs_row else 0
    rows = sound_rows + (1 if obs_row else 0)
    cell = (s - 2 * pad - gap * (cols - 1)) / cols
    cell_h = (s - 2 * pad - gap * (rows - 1) - section_gap) / rows
    radius = cell * 0.22

    y = pad
    for r in range(rows):
        for c in range(cols):
            x = pad + c * (cell + gap)
            color = COLORS[CELL_ORDER[(r * cols + c) % len(CELL_ORDER)]]
            box = (x, y, x + cell, y + cell_h)
            d.rounded_rectangle(box, radius=radius, fill=color)
            if obs_row and r == 0 and c == 0:
                # play triangle on the first OBS button
                cx, cy, t = x + cell / 2, y + cell_h / 2, min(cell, cell_h) * 0.28
                d.polygon([(cx - t * 0.8, cy - t), (cx - t * 0.8, cy + t), (cx + t, cy)],
                          fill=(17, 17, 17))
        y += cell_h + gap + (section_gap if obs_row and r == 0 else 0)
    return img.resize((size, size), Image.LANCZOS)


def main():
    sizes = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]
    images = []
    for size in sizes:
        if size <= 24:
            images.append(draw(size, 3, 3, False))
        elif size <= 48:
            images.append(draw(size, 3, 2, True))
        else:
            images.append(draw(size, 4, 3, True))
    big = images[-1]
    big.save(os.path.join(HERE, "soundboard.ico"), sizes=[(s, s) for s in sizes],
             append_images=images[:-1])
    big.save(os.path.join(HERE, "soundboard_icon.png"))


if __name__ == "__main__":
    main()
