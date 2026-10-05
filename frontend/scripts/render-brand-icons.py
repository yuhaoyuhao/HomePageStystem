"""Rasterize the repository's simple SVG brand mark into PWA PNG assets.

Requires Pillow for artifact generation only. Production serves the generated PNGs.
"""
import re
from pathlib import Path
from xml.etree import ElementTree
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
svg = ElementTree.parse(ROOT / "public" / "favicon.svg").getroot()
rect, group = list(svg)
translation = [float(x) for x in re.search(r"translate\(([^)]+)\)", group.attrib["transform"])[1].split()]
scale = float(re.search(r"scale\(([^)]+)\)", group.attrib["transform"])[1])
stroke = group.attrib["stroke"]
stroke_width = float(group.attrib["stroke-width"])

def points(path):
    tokens = re.findall(r"[MmLlHhVvZz]|-?\d+(?:\.\d+)?", path)
    result, position, origin = [], [0., 0.], [0., 0.]
    command, index = None, 0
    while index < len(tokens):
        if tokens[index].isalpha():
            command = tokens[index]
            index += 1
            if command.lower() == "z":
                result.append(origin[:])
                position = origin[:]
                continue
        relative = command.islower()
        kind = command.lower()
        if kind in ("m", "l"):
            x, y = float(tokens[index]), float(tokens[index + 1])
            index += 2
            position = [x + (position[0] if relative else 0), y + (position[1] if relative else 0)]
            if kind == "m":
                origin = position[:]
                command = "l" if relative else "L"
        elif kind in ("h", "v"):
            dimension = 0 if kind == "h" else 1
            value = float(tokens[index])
            index += 1
            position[dimension] = value + (position[dimension] if relative else 0)
        else:
            raise ValueError("Unsupported SVG command")
        result.append(position[:])
    return result

for name, size in (("pwa-192.png", 192), ("pwa-512.png", 512), ("apple-touch-icon.png", 180)):
    factor = size * 4 / 64
    image = Image.new("RGBA", (size * 4, size * 4))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, size * 4 - 1, size * 4 - 1), radius=float(rect.attrib["rx"]) * factor, fill=rect.attrib["fill"])
    for path in group:
        outline = [((x * scale + translation[0]) * factor, (y * scale + translation[1]) * factor) for x, y in points(path.attrib["d"])]
        draw.line(outline, fill=stroke, width=round(stroke_width * scale * factor), joint="curve")
    image.resize((size, size), Image.Resampling.LANCZOS).save(ROOT / "public" / name)
    print(name, size, size)

