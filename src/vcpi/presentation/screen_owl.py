"""Moonlit clearing, neon owl, and phase-locking spirals for the USB splash."""

from collections.abc import Sequence
from math import cos, sin, tau
from random import Random

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from vcpi.presentation.logo import LOGO, PIMPERNEL_ORANGE, logo_cell_colour, logo_colour

EYE_BOX = (160, 96, 320, 176)  # Packet-aligned strip containing both eyes.
LAST_FRAME = 13
_SCALE = 2
_EYES = ((201, 140), (279, 134))
_YELLOW, _GREEN, _PURPLE = (f"#{bytes(logo_colour(i, i, 3, 3)).hex()}" for i in range(3))
_INK = "#10102b"
_Point = tuple[float, float]

# DOS Rebel, the daemon banner font (Valerie Mates, based on Ron Bliss).
# Solid strokes (#) and the font's shaded offset (+) use separate orange tones.
_TAGLINE_ART = (
    (".#####............................................."
     "..............................###...#####..................####................###............"
     ".....#####.................................#####................................................."
     ".....####............................................."),
    ("++###.............................................."
     ".............................+++...++###..................++###...............+++............."
     "....++###.................................++###.................................................."
     "....++###............................................."),
    (".+#######....######.....#####....#####...#####.####"
     ".....#####.####..########....####...+###.#####...######....+###...########....####....########"
     ".....+#######.....######....########....#######...#####.###.#####...######....########....######."
     ".....+###....######....#####.####...######...########."),
    (".+###++###..+++++###...###++....###++...++###.+###."
     "....++###.+###..++###++###..++###...+###++###...+++++###...+###..++###++###..++###...###++###."
     ".....+###++###...+++++###..++###++###..###++###..++###.+###++###...+++++###..++###++###..###++###"
     ".....+###...+++++###..++###.+###...###++###.++###++###"),
    (".+###.+###...#######..++#####..++#####...+###.+###."
     ".....+###.+###...+###.+###...+###...+######+.....#######...+###...+###.+###...+###..+###.+###."
     ".....+###.+###....#######...+###.+++..+###.+###...+###.+###.+###....#######...+###.+++..+#######."
     ".....+###....#######...+###.+###..+#######...+###.+++."),
    (".+###.+###..###++###...++++###..++++###..+###.+###."
     ".....+###.+###...+###.+###...+###...+###++###...###++###...+###...+###.+###...+###..+###.+###."
     ".....+###.+###...###++###...+###......+###.+###...++###########....###++###...+###......+###+++.."
     ".....+###...###++###...+###.+###..+###+++....+###....."),
    (".########..++########..######...######...++#######."
     ".....++########..####.#####..#####..####.#####.++########..#####..####.#####..#####.++#######."
     ".....####.#####.++########..#####.....++########...++####+####....++########..#####.....++######."
     ".....#####.++########..++#######..++######...#####...."),
    ("++++++++....++++++++..++++++...++++++.....+++++###."
     "......++++++++..++++.+++++..+++++..++++.+++++...++++++++..+++++..++++.+++++..+++++...+++++###."
     "....++++.+++++...++++++++..+++++.......++++++++.....++++.++++......++++++++..+++++.......++++++.."
     "....+++++...++++++++....+++++###...++++++...+++++....."),
    ("..........................................###.+###."
     ".........................................................................................+###."
     "................................................................................................."
     "........................###.+###......................"),
    (".........................................++######.."
     ".........................................................................................#####"
     "................................................................................................."
     ".......................++######......................."),
    ("..........................................++++++..."
     "........................................................................................+++++."
     "................................................................................................."
     "........................++++++........................"),
)


def _scaled(*coords: float) -> tuple[int, ...]:
    return tuple(round(coord * _SCALE) for coord in coords)


def _contour(points: Sequence[_Point], *, closed: bool = True) -> list[_Point]:
    """Interpolate a smooth stroke through the artist's guide points."""
    path: list[_Point] = []
    n = len(points)
    for i in range(n if closed else n - 1):
        a = points[i - 1] if closed or i else points[0]
        b, c = points[i], points[(i + 1) % n]
        d = points[(i + 2) % n] if closed or i + 2 < n else points[-1]
        for step in range(8):
            t = step / 8
            x, y = (0.5 * (2 * q + (r - p) * t + (2 * p - 5 * q + 4 * r - s) * t**2
                           + (3 * (q - r) + s - p) * t**3)
                    for p, q, r, s in zip(a, b, c, d))
            path.append((x, y))
    path.append(points[0] if closed else points[-1])
    return path


class _Canvas:
    def __init__(self, image: Image.Image):
        self.draw: ImageDraw.ImageDraw = ImageDraw.Draw(image)

    def oval(self, x: float, y: float, rx: float, ry: float, colour: str) -> None:
        self.draw.ellipse(_scaled(x - rx, y - ry, x + rx, y + ry), fill=colour)

    def line(self, points: Sequence[_Point], colour: str, width: float = 1) -> None:
        self.draw.line([_scaled(x, y) for x, y in points], fill=colour,
                       width=round(width * _SCALE), joint="curve")

    def shape(self, points: Sequence[_Point], colour: str, edge: str | None = None,
              width: float = 2) -> None:
        path = _contour(points)
        self.draw.polygon([_scaled(x, y) for x, y in path], fill=colour)
        if edge is not None:
            self.line((*path, path[0]), edge, width)

    def leaf(self, x: float, y: float, dx: float, dy: float, colour: str) -> None:
        mx, my = x + dx * 0.53, y + dy * 0.53
        self.shape(((x, y), (mx - dy * 0.20, my + dx * 0.20), (x + dx, y + dy),
                    (mx + dy * 0.20, my - dx * 0.20)), colour)
        self.line(((x, y), (mx, my), (x + dx * 0.86, y + dy * 0.86)), "#1c5269", 0.5)

    def bloom(self, x: float, y: float, radius: float, colour: str, phase: float) -> None:
        # Five broad petals, a violet eye and a small cluster of yellow anthers.
        points = []
        for i in range(5):
            for offset, scale in ((-0.5, 0.53), (-0.27, 0.94), (0, 1), (0.27, 0.94)):
                a = phase + (i + offset) * tau / 5
                points.append((x + radius * scale * cos(a), y + radius * scale * sin(a)))
        self.shape(points, colour)
        self.oval(x, y, radius * 0.28, radius * 0.28, "#6e285d")
        for dx, dy in ((-0.10, 0.03), (0.05, -0.10), (0.11, 0.09)):
            self.oval(x + dx * radius, y + dy * radius, radius * 0.075, radius * 0.075, _YELLOW)


def _clearing(image: Image.Image, rng: Random) -> Image.Image:
    glow = Image.new("RGB", image.size)
    light = _Canvas(glow)
    light.oval(228, 320, 275, 117, "#101d30")
    light.oval(142, 41, 195, 86, "#0e0a1e")
    light.oval(226, 160, 104, 88, "#102e1d")
    light.oval(375, 66, 27, 24, "#4c4125")
    lights = [(rng.randrange(12, 469), rng.randrange(18, 296), rng.uniform(0.7, 2.3),
               rng.choice(("#8ee884", "#eec379", "#a96dea", "#d0a6fb"))) for _ in range(75)]
    for x, y, r, colour in lights:
        light.oval(x, y, r * 2.7, r * 2.7, colour)
    image = ImageChops.screen(image, glow.filter(ImageFilter.GaussianBlur(10)))
    canvas = _Canvas(image)
    for x, y, r, colour in lights:
        canvas.oval(x, y, r, r, colour)
        if r > 1.9:
            canvas.line(((x - 4, y), (x + 4, y)), colour)
            canvas.line(((x, y - 4), (x, y + 4)), colour)

    # Leave the night sky visible through the crescent's cutout.
    moon = Image.new("L", image.size)
    stamp = ImageDraw.Draw(moon)
    stamp.ellipse(_scaled(353, 47, 398, 92), fill=255)
    stamp.ellipse(_scaled(368, 39, 405, 80), fill=0)
    image.paste("#fff0ab", mask=moon)

    # Keep the canopy open while leaving the small blossoms above the vines.
    midpoint = image.height / (2 * _SCALE)
    for side in (-1, 1):
        edge = 0 if side == 1 else 480
        for y, length, radius, petal in (
            (18, 130, 5, "#a85c3c"), (63, 81, 6, "#7957a2"), (161, 67, 7, "#b45638"),
            (233, 108, 6, "#aa8f41"), (303, 85, 5, "#8c513e"),
        ):
            tip_x, tip_y = edge + side * length, y + 27
            if y >= midpoint:
                canvas.line(((edge, y), (edge + side * length * 0.58, y + 9),
                             (tip_x, tip_y)), "#165364", 3)
                for i in range(1, 6):
                    x = edge + side * length * i / 6
                    stem = y + 26 * (i / 6) ** 1.5
                    for direction in (-1, 1):
                        dx = side * rng.uniform(8, 27)
                        dy = direction * rng.uniform(10, 25)
                        colour = rng.choice(("#257647", "#329152", "#3c6b59", "#674491", "#56b975"))
                        if stem + dy >= midpoint:
                            canvas.leaf(x, stem, dx, dy, colour)
                canvas.leaf(tip_x, tip_y, side * 16, 8, "#326a4b")
                canvas.leaf(tip_x, tip_y, side * 9, -15, "#3d8055")
            canvas.bloom(tip_x, tip_y, radius, petal, side * y)
    return image


def _perch(canvas: _Canvas, rng: Random) -> None:
    branch = ((-14, 290), (101, 273), (191, 244), (280, 241), (375, 265), (494, 266),
              (494, 285), (366, 283), (276, 258), (195, 264), (103, 289), (-15, 308))
    canvas.shape(branch, "#294461", "#111932", 4)
    canvas.line(((-8, 292), (101, 274), (193, 247), (277, 244), (375, 269), (491, 269)), "#68a465", 2)
    for x in range(9, 480, 12):
        y = 287 - 38 * max(0, 1 - abs(x - 232) / 179) - 0.045 * x
        canvas.oval(x, y + rng.uniform(1, 7), rng.uniform(2, 6), 1.5, "#447752")
    for x, y, dx, dy, radius, petal in (
        (52, 285, -18, -32, 7, "#ac68e2"),
        (100, 274, -24, -45, 12, PIMPERNEL_ORANGE),
        (153, 259, -18, -34, 8, _YELLOW),
        (336, 258, 16, -35, 10, PIMPERNEL_ORANGE),
        (380, 272, 13, -33, 7, "#ac68e2"),
        (430, 270, 22, -45, 12, PIMPERNEL_ORANGE),
    ):
        mx, my = x + dx * 0.65, y + dy * 0.55
        canvas.line(((x, y), (mx, my), (x + dx, y + dy)), "#4b8e4b", 2)
        canvas.leaf(mx, my, -dx, -17, "#4caa5d")
        canvas.leaf(mx, my, dx, -9, "#86c467")
        canvas.bloom(x + dx, y + dy, radius, petal, dx)


def _neon_owl(image: Image.Image) -> Image.Image:
    canvas = _Canvas(image)
    body = ((169, 112), (161, 145), (158, 158), (151, 165), (160, 165),
            (155, 177), (165, 175), (163, 187), (174, 193), (193, 214), (226, 236),
            (259, 235), (289, 214), (303, 195), (315, 188), (314, 179), (324, 181),
            (319, 169), (327, 169), (320, 157), (319, 147), (307, 105))
    crown = ((168, 111), (162, 88), (177, 95), (194, 94), (220, 82), (249, 82),
             (278, 88), (299, 82), (310, 71), (311, 94), (305, 106))
    canvas.shape((*body, *reversed(crown[1:-1])), _INK)
    for x, y in _EYES:
        canvas.oval(x, y, 34, 34, "#090d23")

    mint, lilac, honey = "#d1ffbe", "#e7d0ff", "#fff4c2"
    strokes: list[tuple[list[_Point], str, str, float]] = []

    def tube(points: Sequence[_Point], colour: str, core: str, width: float = 4) -> None:
        strokes.append((_contour(points, closed=False), colour, core, width))

    tube(body, _GREEN, mint, 4.8)
    tube(crown, _PURPLE, lilac, 4.8)
    # Each brow is a little fan of feathers, with the right one still raised.
    brows = (
        ((171, 125), (174, 117), (164, 111), (179, 109), (173, 101),
         (190, 104), (190, 98), (207, 103), (227, 117), (216, 115), (195, 110), (181, 115)),
        ((250, 116), (260, 100), (274, 92), (284, 92), (293, 88),
         (291, 96), (306, 93), (301, 101), (313, 103), (302, 110), (291, 102), (275, 101)),
    )
    for brow in brows:
        canvas.shape(brow, "#422167")
        tube((*brow, brow[0]), _PURPLE, lilac, 2.8)
    for x, y in _EYES:
        angles = ((-0.09 + i / 100) * tau for i in range(73))
        arc = [(x + 31 * cos(a), y + 31 * sin(a)) for a in angles]
        strokes.append((arc, _PURPLE, lilac, 3.2))
    tube(((234, 151), (240, 145), (248, 149), (245, 158), (240, 163), (234, 151)), _YELLOW, honey, 3.5)

    tube(((175, 177), (178, 191), (187, 200), (185, 194), (195, 204), (204, 211),
          (201, 202), (198, 187)), _GREEN, mint, 2.8)
    tube(((303, 176), (300, 190), (291, 201), (293, 193), (282, 204), (274, 208),
          (278, 197), (282, 181)), _GREEN, mint, 2.8)
    for x, y in ((221, 193), (240, 197), (258, 192), (230, 211), (249, 210)):
        tube(((x - 6, y - 2), (x - 2, y + 3), (x + 2, y + 3), (x + 6, y - 2)),
             _PURPLE, lilac, 2.4)
    peach = "#ffd3c2"
    for x, y in ((218, 234), (262, 233)):
        # Broad, short feet: three toes spread across the branch.
        tube(((x - 3, y), (x - 9, y + 5), (x - 12, y + 10), (x - 10, y + 13)),
             PIMPERNEL_ORANGE, peach, 4)
        tube(((x, y + 1), (x - 1, y + 7), (x, y + 14)), PIMPERNEL_ORANGE, peach, 4)
        tube(((x + 3, y), (x + 9, y + 5), (x + 12, y + 10), (x + 10, y + 13)),
             PIMPERNEL_ORANGE, peach, 4)

    tubes = Image.new("RGBA", image.size)
    neon = _Canvas(tubes)
    for path, colour, _, width in strokes:
        neon.line(path, colour, width)
        for x, y in (path[0], path[-1]):
            neon.oval(x, y, width / 2, width / 2, colour)
    glow = tubes.convert("RGB").filter(ImageFilter.GaussianBlur(6))
    image = ImageChops.screen(image, glow)
    for path, _, core, width in strokes:
        neon.line(path, core, width * 0.42)
    image.paste(tubes, mask=tubes)
    return image


def owl_face(size: tuple[int, int]) -> Image.Image:
    rng = Random(23)
    image = _clearing(Image.new("RGB", (size[0] * _SCALE, size[1] * _SCALE), "#0b1021"), rng)
    _perch(_Canvas(image), rng)
    image = _neon_owl(image)

    # Keep the wordmark in the static frame, clear of the animated eye strip.
    rows = LOGO.splitlines()
    width = max(map(len, rows))
    cell = 5 * _SCALE
    left = (image.width - width * cell) // 2
    top = 24 * _SCALE
    draw = ImageDraw.Draw(image)
    for row, line in enumerate(rows):
        y = top + row * cell
        for column, glyph in enumerate(line):
            if (colour := logo_cell_colour(glyph, column, row, width, len(rows))) is not None:
                x = left + column * cell
                draw.rectangle((x, y, x + cell - 1, y + cell - 1), fill=colour)

    cell_w, cell_h = 3 * _SCALE // 2, 2 * _SCALE
    left = (image.width - len(_TAGLINE_ART[0]) * cell_w) // 2
    top = 294 * _SCALE - len(_TAGLINE_ART) * cell_h // 2
    colours = {"#": PIMPERNEL_ORANGE, "+": "#9b452e"}
    for row, line in enumerate(_TAGLINE_ART):
        y = top + row * cell_h
        for column, block in enumerate(line):
            if colour := colours.get(block):
                x = left + column * cell_w
                draw.rectangle((x, y, x + cell_w - 1, y + cell_h - 1), fill=colour)
    return image.resize(size, Image.Resampling.LANCZOS)


def owl_eyes(eyes: Image.Image, frame: int) -> Image.Image:
    overlay = Image.new("RGBA", (eyes.width * _SCALE, eyes.height * _SCALE))
    canvas = _Canvas(overlay)
    # Different speeds widen the phase gap until both spirals use the same phase.
    phase = frame * 0.31
    phases = (phase, phase if frame >= 9 else 0.65 + frame * 0.54)
    left, top = EYE_BOX[:2]
    for (cx, cy), angle in zip(_EYES, phases):
        x, y = cx - left, cy - top
        spiral: list[_Point] = []
        for step in range(145):
            radius = step / 6
            a = angle + step * (tau * 2.7 / 144)
            spiral.append((x + radius * cos(a), y + radius * sin(a)))
        canvas.line(spiral, _YELLOW, 3.2)
    overlay = overlay.resize(eyes.size, Image.Resampling.LANCZOS)
    tile = eyes.copy()
    tile.paste(overlay, mask=overlay)
    return tile
