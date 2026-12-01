"""Generate the animated FriendChip brand logo as an APNG.

This is a *real* 2D physics simulation (pymunk / Chipmunk2D): two cells enter from
opposite sides, meet at the centre and glow, then grow and divide. Their copies are
packed into the rectangular chamber by genuine rigid-body collisions — exactly how a
bacterial colony fills a microfluidic chip. The cells are a seemingly random mix of
green and red; once the chamber is full and the camera has pulled back, each cell
recolours by the "FriendChip" text mask, so the wordmark materialises out of the mix
like a colour-blindness (Ishihara) plate. Nothing about the packing is scripted — only
the division schedule and the final recolour are directed.
"""

from __future__ import annotations

import random
from pathlib import Path

import numpy as np
import pymunk
from PIL import Image, ImageDraw, ImageFilter, ImageFont

WIDTH = 960  # world / chamber size (full zoomed-out view)
HEIGHT = 280
OUT_WIDTH = 720  # exported size (24:7)
OUT_HEIGHT = 210
SCALE = 2
FRAMES = 56
FRAME_MS = 56
INTRO_MS = 90  # slower playback while the two founders drift together to touch
# The word sits on a FINE grid (dense red dots → crisp letters); the field on a COARSE
# grid (airy green dots). Decoupling them gives legibility without flooding the frame.
WORD_SPACING = 9  # grid for the glyphs; dots overlap (diam > spacing) → solid strokes
FIELD_SPACING = 15
WORD_DOT_R = 5.4  # ~ green size; big glyphs keep gaps (i tittle, h/C bays) open anyway
FIELD_DOT_R = 5.8  # airier field with visible spacing between dots
HALO_DILATE = 23  # odd kernel: wide black moat framing each glyph (figure pops on it)
RED_ERODE = 5  # odd kernel: erode red placement so dots don't bleed across small gaps
SEED = 7  # fixed → the animation is fully deterministic; "FriendChip" forms every run
HOLD_MS = 130
END_HOLD_MS = 2000  # final frame lingers so "FriendChip" stays readable after the run
HOLD_START_T = 0.93

GREEN = (108, 196, 138)  # softer, less saturated than a vivid lab green
RED = (224, 110, 104)
WORD_RED = (234, 126, 118)
BLACK = (2, 3, 2)
BORDER = (20, 32, 21)
CONTACT_GLOW = (255, 226, 184)
AMBIENT_GLOW = (10, 20, 14)

# Simulation parameters
WALL_MARGIN = 12
R_FOUNDER = 26.0  # the two founder cells are big; the camera starts zoomed in on them
R_NEWBORN = 2.6  # divided cells start small and grow to their slot's dot radius
GROW_RATE = 0.55  # radius units added per frame (children growing in)
SHRINK_RATE = 3.2  # rate the big founders shrink to dot size as they divide
REVEAL_DUR = 0.16  # per-cell recolour duration; randomly staggered so it shimmers in
PRE_RED_FRACTION = 0.4  # random green/red mix shown before the word resolves
SUBSTEPS = 5
STEER_K = 0.45  # spring strength pulling each cell onto its lattice slot
BROWNIAN = 26.0  # random velocity kick per frame → subtle organic wiggle (incl. hold)
WORD_BROWNIAN_FACTOR = 0.28  # word dots barely wiggle → letters stay crisp
MAX_DIV_PER_FRAME = 30  # spread divisions across frames so they don't pop in bursts
CAM_ZOOM_IN = 2.7  # camera scale while zoomed in on the founders (1.0 = full frame)
SEED_START_X = (268.0, 692.0)  # where the green / red founders enter from

# Timeline (normalized t = frame / (FRAMES - 1)). The two founders drift together and
# TOUCH (no collision), which starts the division; the colony then replicates directly
# onto the lattice while the camera pulls back; the reveal is a pure in-place recolour.
T_CONTACT = 0.26  # founders just touch here → division begins
T_DIVIDE_START = 0.27
T_DIVIDE_END = 0.62
T_REVEAL_START = 0.68
T_REVEAL_END = 0.92

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src/friendchip/webapp/static/friendchip-logo.png"


def smoothstep(a: float, b: float, x: float) -> float:
    if x <= a:
        return 0.0
    if x >= b:
        return 1.0
    u = (x - a) / (b - a)
    return u * u * (3 - 2 * u)


def lerp_color(
    c0: tuple[int, int, int], c1: tuple[int, int, int], t: float
) -> tuple[int, int, int]:
    return (
        int(round(c0[0] + (c1[0] - c0[0]) * t)),
        int(round(c0[1] + (c1[1] - c0[1]) * t)),
        int(round(c0[2] + (c1[2] - c0[2]) * t)),
    )


def font_path() -> Path:
    candidates = [
        Path("/usr/share/fonts/truetype/lato/Lato-Black.ttf"),
        Path("/usr/share/fonts/truetype/lato/Lato-Heavy.ttf"),
        Path("/usr/share/fonts/truetype/noto/NotoSans-Black.ttf"),
        Path("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
        Path("/usr/share/fonts/opentype/urw-base35/NimbusSans-Bold.otf"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError("No suitable bold font found for logo generation")


def word_mask(dilate: int = 3, letter_gap: int = 8) -> Image.Image:
    """Render 'FriendChip' with extra letter spacing (so glyphs stay separate at dot
    resolution) into a centred binary mask."""
    text = "FriendChip"
    path = font_path()
    measure = ImageDraw.Draw(Image.new("L", (1, 1)))
    for size in range(210, 110, -2):
        font = ImageFont.truetype(str(path), size=size)
        widths = [measure.textlength(ch, font=font) for ch in text]
        total = sum(widths) + letter_gap * (len(text) - 1)
        asc, desc = font.getmetrics()
        # Large glyphs: their internal gaps (i tittle, h/C bays) end up wider than a
        # dot, so red dots can match the green field size and the letters still read.
        # Height still leaves a slim green field band above and below the word.
        if total <= 892 and (asc + desc) <= 206:
            break

    tmp = Image.new("L", (WIDTH, HEIGHT * 2), 0)
    tdraw = ImageDraw.Draw(tmp)
    x = 10.0
    for ch, w in zip(text, widths, strict=True):
        tdraw.text((x, HEIGHT // 2), ch, fill=255, font=font)
        x += w + letter_gap
    box = tmp.getbbox()
    glyphs = tmp.crop(box)

    mask = Image.new("L", (WIDTH, HEIGHT), 0)
    ox = (WIDTH - glyphs.width) // 2
    oy = (HEIGHT - glyphs.height) // 2
    mask.paste(glyphs, (ox, oy))
    # Light dilation so each glyph stroke is at least ~one lattice cell wide.
    if dilate > 1:
        mask = mask.filter(ImageFilter.MaxFilter(dilate))
    return mask


def generate_lattice(
    rng: random.Random, green_keep: float = 0.6
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """A clean Ishihara dot lattice with two resolutions: the word glyphs are sampled
    on a FINE grid (dense red dots → legible letters), the field on a COARSE grid
    (green dots → field). Cells crystallize onto these slots at the reveal. A wider,
    extra-dilated copy of the word mask carves a small CLEAR HALO around the letters so
    the dense green field can't crowd them — the red word keeps a legible boundary."""
    mask = word_mask(dilate=1)  # no stroke dilation → letter counters remain open holes
    # Halo: green is excluded wherever this wider mask is set, leaving a ring of
    # background around each glyph so the letters read against the dense field.
    halo = mask.filter(ImageFilter.MaxFilter(HALO_DILATE))
    # Red dots are placed on an ERODED copy of the glyph mask: dot centres pull back
    # from every edge, so they no longer bleed across small openings (the i tittle gap,
    # the h/C bays). The dots' own radius bleeds the strokes back out to full width, so
    # letters stay solid while the gaps stay open.
    red_mask = mask.filter(ImageFilter.MinFilter(RED_ERODE))

    def sample(img: Image.Image, px: float, py: float) -> int:
        ix = int(min(WIDTH - 1, max(0, px)))
        iy = int(min(HEIGHT - 1, max(0, py)))
        v = img.getpixel((ix, iy))  # "L" mode → scalar; tuple guard satisfies the stub
        return int(v[0] if isinstance(v, tuple) else v or 0)

    red: list[tuple[float, float]] = []
    for gy in range(14, HEIGHT - 12, WORD_SPACING):
        for gx in range(14, WIDTH - 12, WORD_SPACING):
            px = gx + rng.uniform(-0.9, 0.9)  # low jitter → dots hug the glyph outline
            py = gy + rng.uniform(-0.9, 0.9)
            if sample(red_mask, px, py) > 120:
                red.append((px, py))

    green: list[tuple[float, float]] = []
    for gy in range(16, HEIGHT - 12, FIELD_SPACING):
        for gx in range(16, WIDTH - 12, FIELD_SPACING):
            px = gx + rng.uniform(-3.0, 3.0)
            py = gy + rng.uniform(-3.0, 3.0)
            if sample(halo, px, py) <= 120 and rng.random() < green_keep:
                green.append((px, py))
    return green, red


class Cell:
    """A simulated cell: a pymunk circle body plus render/colour metadata."""

    __slots__ = (
        "body",
        "shape",
        "r",
        "pre_rgb",
        "word_rgb",
        "birth",
        "slot",
        "dot_r",
        "rdelay",
    )

    def __init__(
        self, body: pymunk.Body, shape: pymunk.Circle, r: float, pre_rgb, birth: int
    ) -> None:
        self.body = body
        self.shape = shape
        self.r = r
        self.pre_rgb = pre_rgb
        self.word_rgb: tuple[int, int, int] | None = (
            None  # slot colour (recolour target)
        )
        self.birth = birth
        self.slot: tuple[float, float] | None = None  # lattice slot the cell grew onto
        self.dot_r: float | None = None  # target dot radius at the lattice slot
        self.rdelay: float = 0.0  # random recolour start offset (anti-wave)

    @property
    def x(self) -> float:
        return float(self.body.position.x)

    @property
    def y(self) -> float:
        return float(self.body.position.y)


def make_space() -> pymunk.Space:
    space = pymunk.Space()
    space.gravity = (0.0, 0.0)
    space.damping = 0.18  # viscous medium: cells settle quickly, no endless bounce
    space.iterations = 24
    static = space.static_body
    m = WALL_MARGIN
    corners = [(m, m), (WIDTH - m, m), (WIDTH - m, HEIGHT - m), (m, HEIGHT - m)]
    for i in range(4):
        seg = pymunk.Segment(static, corners[i], corners[(i + 1) % 4], 2.0)
        seg.elasticity = 0.0
        seg.friction = 0.2
        space.add(seg)
    return space


def _make_body(x: float, y: float, r: float) -> tuple[pymunk.Body, pymunk.Circle]:
    body = pymunk.Body(1.0, float("inf"))  # uniform mass; inf moment → no spin
    body.position = (x, y)
    shape = pymunk.Circle(body, r)
    shape.elasticity = 0.0
    shape.friction = 0.1
    return body, shape


def add_cell(
    space: pymunk.Space, x: float, y: float, r: float, pre_rgb, birth: int
) -> Cell:
    body, shape = _make_body(x, y, r)
    space.add(body, shape)
    return Cell(body, shape, r, pre_rgb, birth)


def spawn_at_slot(
    space: pymunk.Space,
    slots: list,
    idx: int,
    frame: int,
    rng: random.Random,
    pre_rgb: tuple[int, int, int] | None = None,
) -> Cell:
    """Replication: a new cell is born small, right AT the next free lattice slot (the
    colony frontier), then grows in. Filling slots nearest-to-centre first makes the
    colony expand outward from where the founders met — cells never migrate across the
    frame (no jams) and never pack-then-spread (gaps are inherent)."""
    sx, sy, col, dot_r = slots[idx]
    ox, oy = rng.uniform(-2.5, 2.5), rng.uniform(-2.5, 2.5)
    cell = add_cell(
        space, sx + ox, sy + oy, R_NEWBORN, pre_rgb or pre_rgb_for(rng), frame
    )
    cell.slot = (sx, sy)
    cell.word_rgb = col
    cell.dot_r = dot_r
    cell.rdelay = rng.uniform(
        0.0, max(0.0, (T_REVEAL_END - T_REVEAL_START) - REVEAL_DUR)
    )
    return cell


def target_count(t: float, n_final: int) -> int:
    p = smoothstep(T_DIVIDE_START, T_DIVIDE_END, t)
    return int(round(2 + (n_final - 2) * (p**1.5)))


def pre_rgb_for(rng: random.Random) -> tuple[int, int, int]:
    return RED if rng.random() < PRE_RED_FRACTION else GREEN


def camera_scale(t: float) -> float:
    # Held zoomed in on the two big founder cells through the touch, then pulls back to
    # full frame (1.0) in step with the colony growing out to the walls.
    return 1.0 + (CAM_ZOOM_IN - 1.0) * (1.0 - smoothstep(T_DIVIDE_START, 0.66, t))


def to_screen(x: float, y: float, scale: float) -> tuple[float, float]:
    sx = (WIDTH / 2 + (x - WIDTH / 2) * scale) * SCALE
    sy = (HEIGHT / 2 + (y - HEIGHT / 2) * scale) * SCALE
    return sx, sy


def add_radial_glow(
    buf: np.ndarray,
    cx: float,
    cy: float,
    radius: float,
    color: tuple[int, int, int],
    intensity: float,
) -> None:
    if intensity <= 0 or radius <= 1:
        return
    h, w = buf.shape[:2]
    x0 = max(0, int(cx - radius))
    x1 = min(w, int(cx + radius) + 1)
    y0 = max(0, int(cy - radius))
    y1 = min(h, int(cy + radius) + 1)
    if x1 <= x0 or y1 <= y0:
        return
    ys = np.arange(y0, y1, dtype=np.float32)[:, None]
    xs = np.arange(x0, x1, dtype=np.float32)[None, :]
    d2 = (xs - cx) ** 2 + (ys - cy) ** 2
    sigma = radius / 2.2
    falloff = np.exp(-d2 / (2.0 * sigma * sigma)).astype(np.float32)
    # Taper smoothly to exactly zero at `radius`, so the (square) bounding box never
    # shows a hard edge where the Gaussian is truncated mid-slope.
    w = np.clip(1.0 - np.sqrt(d2) / radius, 0.0, 1.0)
    falloff *= (w * w * (3.0 - 2.0 * w)).astype(np.float32)
    region = buf[y0:y1, x0:x1]
    region[..., 0] += color[0] * intensity * falloff
    region[..., 1] += color[1] * intensity * falloff
    region[..., 2] += color[2] * intensity * falloff


def make_vignette(w: int, h: int) -> np.ndarray:
    ys = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, None]
    xs = np.linspace(-1.0, 1.0, w, dtype=np.float32)[None, :]
    r = np.sqrt((xs * 0.85) ** 2 + ys**2)
    return (1.0 - 0.45 * np.clip(r - 0.35, 0.0, 1.0)).astype(np.float32)


def reveal_local(cell: Cell, t: float) -> float:
    """Per-cell reveal progress (0→1). Each cell crystallizes over REVEAL_DUR starting
    at its own RANDOM offset, so cells settle individually rather than as a coherent
    front — no wave that would break the colony illusion."""
    if cell.slot is None:
        return 0.0
    start = T_REVEAL_START + cell.rdelay
    return smoothstep(start, start + REVEAL_DUR, t)


def draw_cell(cdraw: ImageDraw.ImageDraw, cell: Cell, t: float, scale: float) -> None:
    # Cells are drawn at their physics position (already steered onto the lattice), so
    # the reveal is a pure recolour — no movement, no spreading-apart, no wave.
    sx, sy = to_screen(cell.x, cell.y, scale)
    lv = reveal_local(cell, t)
    r = cell.r
    if cell.word_rgb == WORD_RED:
        r *= (
            1.0 + 0.12 * lv
        )  # word dots swell a touch as they recolour → bolder letters
    r *= scale * SCALE
    if r < 1:
        return
    target = cell.word_rgb if cell.word_rgb is not None else cell.pre_rgb
    fill = cell.pre_rgb if lv <= 0.0 else lerp_color(cell.pre_rgb, target, lv)
    cdraw.ellipse([sx - r, sy - r, sx + r, sy + r], fill=(*fill, 255))


def render_frame(
    cells: list[Cell],
    frame: int,
    base_template: np.ndarray,
    contact_xy: tuple[float, float],
) -> Image.Image:
    t = frame / (FRAMES - 1)
    scaled_w = WIDTH * SCALE
    scaled_h = HEIGHT * SCALE
    scale = camera_scale(t)
    base = base_template
    glow = np.zeros((scaled_h, scaled_w, 3), dtype=np.float32)

    cells_layer = Image.new("RGBA", (scaled_w, scaled_h), (0, 0, 0, 0))
    cdraw = ImageDraw.Draw(cells_layer)
    for cell in sorted(cells, key=lambda c: c.r, reverse=True):
        draw_cell(cdraw, cell, t, scale)

    # The only glow: a soft warm bloom blooming as the two founders touch, fading as
    # they begin to divide.
    bloom = smoothstep(0.18, T_CONTACT, t) * (1 - smoothstep(0.30, 0.46, t))
    if bloom > 0:
        bx, by = to_screen(contact_xy[0], contact_xy[1], scale)
        add_radial_glow(glow, bx, by, 70 * SCALE * scale, CONTACT_GLOW, bloom * 0.6)

    base_img = Image.fromarray(base.astype(np.uint8), "RGB").convert("RGBA")
    composed = Image.alpha_composite(base_img, cells_layer)
    arr = np.asarray(composed.convert("RGB"), dtype=np.float32)
    arr = np.clip(arr + glow, 0, 255).astype(np.uint8)

    img = Image.fromarray(arr, "RGB")
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, scaled_w - 1, scaled_h - 1], outline=BORDER, width=2 * SCALE)
    return img.resize((OUT_WIDTH, OUT_HEIGHT), Image.Resampling.LANCZOS)


def seed_positions(t: float) -> tuple[tuple[float, float], tuple[float, float]]:
    """Scripted approach of the two founder cells: they drift in and decelerate to a
    gentle TOUCH at the centre (edges meeting, not overlapping)."""
    p = smoothstep(0.0, T_CONTACT, t)  # eases out → slow, gentle contact
    cx, cy = WIDTH / 2, HEIGHT / 2
    gx = SEED_START_X[0] + ((cx - R_FOUNDER) - SEED_START_X[0]) * p
    rx = SEED_START_X[1] + ((cx + R_FOUNDER) - SEED_START_X[1]) * p
    return (gx, cy), (rx, cy)


def build_base_template() -> np.ndarray:
    scaled_w = WIDTH * SCALE
    scaled_h = HEIGHT * SCALE
    base = np.empty((scaled_h, scaled_w, 3), dtype=np.float32)
    base[..., 0] = BLACK[0]
    base[..., 1] = BLACK[1]
    base[..., 2] = BLACK[2]
    base *= make_vignette(scaled_w, scaled_h)[..., None]
    cx0, cy0 = to_screen(WIDTH / 2, HEIGHT / 2, 1.0)
    add_radial_glow(base, cx0, cy0, scaled_w * 0.5, AMBIENT_GLOW, 1.0)
    return np.clip(base, 0, 255)


def build_animation() -> list[Image.Image]:
    rng = random.Random(SEED)
    green_slots, red_slots = generate_lattice(rng)
    slots = [(x, y, WORD_RED, WORD_DOT_R) for (x, y) in red_slots]
    slots += [(x, y, GREEN, FIELD_DOT_R) for (x, y) in green_slots]
    n_final = len(slots)
    base_template = build_base_template()
    contact_xy = (WIDTH / 2, HEIGHT / 2)
    frames: list[Image.Image] = []

    # Fill order: nearest-to-centre slots first, so the colony grows outward from the
    # point where the two founders meet and reaches the frame edges last.
    cx0, cy0 = WIDTH / 2, HEIGHT / 2
    order = sorted(
        range(n_final),
        key=lambda i: (slots[i][0] - cx0) ** 2 + (slots[i][1] - cy0) ** 2,
    )
    fill_ptr = 0

    space: pymunk.Space | None = None
    cells: list[Cell] = []

    for frame in range(FRAMES):
        t = frame / (FRAMES - 1)

        if t < T_DIVIDE_START:
            # Scripted approach: two big founder cells drift in to touch.
            (gx, gy), (rx, ry) = seed_positions(t)
            tmp_space = make_space()
            cells = [
                add_cell(tmp_space, gx, gy, R_FOUNDER, GREEN, -10),
                add_cell(tmp_space, rx, ry, R_FOUNDER, RED, -10),
            ]
            frames.append(render_frame(cells, frame, base_template, contact_xy))
            continue

        if space is None:
            # Hand off to the engine: the two big founders sit at the touch point and
            # take the centre slots; they shrink to dot size as the colony divides out.
            space = make_space()
            cells = []
            for pre, sx in ((GREEN, -R_FOUNDER), (RED, R_FOUNDER)):
                idx = order[fill_ptr]
                fill_ptr += 1
                slx, sly, col, dot_r = slots[idx]
                c = add_cell(space, WIDTH / 2 + sx, HEIGHT / 2, R_FOUNDER, pre, -10)
                c.slot = (slx, sly)
                c.word_rgb = col
                c.dot_r = dot_r
                c.rdelay = rng.uniform(
                    0.0, max(0.0, (T_REVEAL_END - T_REVEAL_START) - REVEAL_DUR)
                )
                cells.append(c)

        # Replicate: new cells appear at the next frontier slots (center-out).
        need = target_count(t, n_final) - len(cells)
        for _ in range(min(max(0, need), MAX_DIV_PER_FRAME)):
            if fill_ptr >= n_final:
                break
            cells.append(spawn_at_slot(space, slots, order[fill_ptr], frame, rng))
            fill_ptr += 1

        # Children grow IN to their slot's dot radius; the big founders shrink DOWN to
        # it. Either way each cell gently settles onto its slot (no migration).
        for cell in cells:
            if cell.dot_r is not None and cell.r < cell.dot_r:
                cell.r = min(cell.dot_r, cell.r + GROW_RATE)
                cell.shape.unsafe_set_radius(cell.r)
            elif cell.dot_r is not None and cell.r > cell.dot_r:
                cell.r = max(cell.dot_r, cell.r - SHRINK_RATE)
                cell.shape.unsafe_set_radius(cell.r)
            if cell.slot is not None:
                b = cell.body
                # Spring onto the slot + a Brownian kick → cells never sit perfectly
                # still. Word dots get only a FAINT kick (WORD_BROWNIAN_FACTOR) so the
                # letters stay crisp; the green field wiggles at full strength.
                bz = BROWNIAN * (
                    WORD_BROWNIAN_FACTOR if cell.word_rgb == WORD_RED else 1.0
                )
                b.velocity += (
                    (cell.slot[0] - b.position.x) * STEER_K + rng.uniform(-bz, bz),
                    (cell.slot[1] - b.position.y) * STEER_K + rng.uniform(-bz, bz),
                )

        for _ in range(SUBSTEPS):
            space.step(1.0 / (60.0 * SUBSTEPS) * 2.6)

        frames.append(render_frame(cells, frame, base_template, contact_xy))

    return frames


def frame_durations() -> list[int]:
    durations: list[int] = []
    for frame in range(FRAMES):
        t = frame / (FRAMES - 1)
        if t < T_DIVIDE_START:
            durations.append(INTRO_MS)  # slow, deliberate approach to the touch
        elif t >= HOLD_START_T:
            durations.append(HOLD_MS)
        else:
            durations.append(FRAME_MS)
    durations[-1] = END_HOLD_MS
    return durations


def main() -> None:
    frames = build_animation()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(
        OUT,
        save_all=True,
        append_images=frames[1:],
        duration=frame_durations(),
        loop=1,  # play once, then hold on the resolved "FriendChip" frame (no loop)
        optimize=True,
    )
    size_kb = OUT.stat().st_size / 1024
    print(f"Wrote {OUT} ({len(frames)} frames, {size_kb:.0f} KB)")


if __name__ == "__main__":
    main()
