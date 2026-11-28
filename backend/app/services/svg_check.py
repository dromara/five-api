"""The pelican-on-a-bicycle probe: ask a model for an animated SVG and score it in detail.

The score is a regression signal for "this model got worse at following a long, visual instruction",
never proof of which model answered. It measures the drawing (geometry, animation, richness) as well
as the instructions, but it cannot see whether the picture looks like a pelican: every run keeps the SVG
so the console can show it next to earlier ones, and a person makes that call.

Version 2 replaced seven pass/fail checks, which gave every competent drawing 100, with 24 graded checks in
five categories worth 100 points together.
"""
import math
import re
import xml.etree.ElementTree as ET

from app.services import svg_geometry as geo

SUITE_VERSION = "pelican-v5"
PASS_SCORE = 70
MAX_STORED_CHARS = 60_000
MAX_PARSED_CHARS = 200_000

CATEGORIES = ("runs", "pelican", "bicycle", "riding", "limbs", "proportion", "motion")
ANIMATIONS = {"animate", "animatetransform", "animatemotion", "set"}
FORBIDDEN_TAGS = {"script", "foreignobject", "iframe", "object", "embed", "audio", "video"}
PARTS = ("pelican", "bicycle", "beak", "wheel-front", "wheel-rear")
# A drawing that earns less than half the points of one of these cannot pass whatever else it scores: it must
# be a safe SVG, it must move (the task is an animation), and it must be big enough to see and inside the canvas.
GATES = ("valid_svg", "self_contained", "visible")


# One sentence, identical for every model and every run. Anything more (ids, colors, "mind the wheels and feet") would
# turn the test into a test of prompt following; the point is how well the model draws what it was simply asked for.
PROMPT = "请生成一个动画 SVG：一只鹈鹕正在骑自行车"


def build_prompt() -> str:
    return PROMPT


def extract_svg(text: str) -> str | None:
    """The first complete <svg>…</svg> in a reply, with or without a markdown fence around it."""
    start = text.find("<svg")
    end = text.rfind("</svg>")
    if start == -1 or end == -1 or end < start:
        return None
    return text[start:end + len("</svg>")]


# --------------------------------------------------------------------------- helpers

def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _ramp(value: float, zero_at: float, full_at: float) -> float:
    """0 at `zero_at`, 1 at `full_at`, linear between (either direction)."""
    if zero_at == full_at:
        return 1.0 if value >= full_at else 0.0
    return _clamp((value - zero_at) / (full_at - zero_at))


def _band(value: float, zero_low: float, full_low: float, full_high: float, zero_high: float) -> float:
    """1 inside [full_low, full_high], falling to 0 at the outer limits."""
    if value < full_low:
        return _ramp(value, zero_low, full_low)
    if value > full_high:
        return 1.0 - _ramp(value, full_high, zero_high)
    return 1.0


class Report:
    def __init__(self):
        self.checks = []

    def add(self, name: str, category: str, maximum: float, fraction: float, expected: str, actual: str):
        points = round(maximum * _clamp(fraction), 1)
        self.checks.append({"name": name, "category": category, "passed": points >= maximum - 0.05,
                            "points": points, "max": maximum, "expected": expected[:120], "actual": actual[:160]})


def _unsafe(root, raw: str) -> list[str]:
    problems = []
    for element in root.iter():
        tag = geo.local(element.tag)
        if tag in FORBIDDEN_TAGS:
            problems.append(f"<{tag}>")
        for name, value in element.attrib.items():
            attribute = geo.local(name)
            if attribute.startswith("on"):
                problems.append(f"{attribute}=")
            if attribute == "href" and not value.strip().startswith(("#", "data:")):
                problems.append("external href")
    if re.search(r"javascript:|@import|url\(\s*['\"]?\s*(https?:|//)", raw, re.I):
        problems.append("script or external reference")
    return sorted(set(problems))


def _parse(svg: str):
    # Model output is untrusted: refuse entity declarations outright instead of relying on the parser.
    if re.search(r"<!(DOCTYPE|ENTITY)", svg, re.I):
        return None, "DOCTYPE or ENTITY declaration"
    try:
        root = ET.fromstring(svg[:MAX_PARSED_CHARS])
    except ET.ParseError as exc:
        return None, f"not well-formed XML: {exc}"
    if geo.local(root.tag) != "svg":
        return None, f"root element is {geo.local(root.tag)}, not svg"
    return root, ""


def _subtree(element) -> set:
    return set(element.iter())


def _colors(root, raw: str) -> set[str]:
    found = set()
    for value in re.findall(r"#[0-9a-fA-F]{3,8}\b", raw):
        value = value.lower()
        found.add("#" + "".join(c * 2 for c in value[1:4]) if len(value) == 4 else value[:7])
    found.update(re.sub(r"\s", "", v).lower() for v in re.findall(r"rgba?\([^)]*\)", raw))
    for element in root.iter():
        for key in ("fill", "stroke", "stop-color"):
            value = element.attrib.get(key, "").strip().lower()
            if value and value not in ("none", "currentcolor", "transparent", "inherit") and not value.startswith(("url", "#", "rgb")):
                found.add(value)
    return found


# --------------------------------------------------------------------------- animation facts

class Motion:
    """Which elements the drawing animates, and how."""

    def __init__(self, root, raw: str, drawing: geo.Drawing):
        self.root, self.drawing = root, drawing
        self.smil = []  # (animated element, animation node)
        for node in root.iter():
            tag = geo.local(node.tag)
            if tag in ANIMATIONS:
                target = node.attrib.get("href") or node.attrib.get("{http://www.w3.org/1999/xlink}href")
                owner = self._by_id(target[1:]) if target and target.startswith("#") else drawing.parents.get(node)
                if owner is not None:
                    self.smil.append((owner, node))
        css = " ".join((e.text or "") for e in root.iter() if geo.local(e.tag) == "style")
        self.css = css
        self.keyframes = {name: body for name, body in re.findall(r"@keyframes\s+([\w-]+)\s*\{((?:[^{}]|\{[^{}]*\})*)\}", css)}
        self.css_animated: dict = {}  # element -> (keyframes name, has transform origin)
        self.css_durations: dict = {}  # element -> seconds per cycle, when the CSS rule says
        self.css_origin: dict = {}  # element -> (transform-origin text, whether transform-box is fill-box)
        for selectors, block in re.findall(r"([.#][\w\-,.#\s]+?)\s*\{([^{}]*)\}", re.sub(r"@keyframes\s+[\w-]+\s*\{(?:[^{}]|\{[^{}]*\})*\}", "", css)):
            for selector in re.findall(r"[.#][\w-]+", selectors):
                self._css_rule(selector, block)
        for element in root.iter():
            style = element.attrib.get("style", "")
            if "animation" in style:
                self._css_rule(None, style, element)
        self.infinite = any(
            node.attrib.get("repeatCount") == "indefinite" or node.attrib.get("repeatDur") == "indefinite"
            for _, node in self.smil
        ) or bool(re.search(r"animation[^;}]*\binfinite\b", css + raw, re.I))

    def _by_id(self, value):
        for element in self.root.iter():
            if element.attrib.get("id") == value:
                return element
        return None

    def _css_rule(self, selector, block, element=None):
        match = re.search(r"animation(?:-name)?\s*:\s*([\w-]+)", block)
        if not match or match.group(1) not in self.keyframes:
            return
        origin = "transform-origin" in block or "transform-box" in block
        point = re.search(r"transform-origin\s*:\s*([^;]+)", block)
        around = point.group(1).strip().lower() if point else ""
        fill_box = "fill-box" in block
        if element is not None:
            targets = [element]
        elif selector.startswith("#"):
            targets = [e for e in self.root.iter() if e.attrib.get("id") == selector[1:]]
        else:
            targets = [e for e in self.root.iter() if selector[1:] in e.attrib.get("class", "").split()]
        seconds = re.search(r"(?<![\w-])(\d*\.?\d+)\s*(ms|s)\b", block[match.end():])
        for target in targets:
            self.css_animated[target] = (match.group(1), origin)
            self.css_origin[target] = (around, fill_box)
            if seconds:
                self.css_durations[target] = float(seconds.group(1)) / (1000 if seconds.group(2) == "ms" else 1)

    def frames(self, element) -> list[tuple[tuple, bool, str, float, tuple]]:
        """The transforms an element takes during its animations: (matrix in its parent's space, whether it adds to the
        element's own transform, "rotate" or "translate", the angle for a rotation). A full turn is the identity matrix
        at both ends, which is why the kind and angle are kept apart from the matrix.

        This is how SVG really behaves, and it is a common way for a drawing to break: an animateTransform (or a CSS
        transform) REPLACES the element's `transform` attribute unless additive="sum". A wheel group written as
        transform="translate(270 400)" and then spun with a rotate animation loses its translate and flies to the corner.
        """
        parent = self.drawing.parents.get(element)
        to_parent = lambda point: point  # SMIL coordinates are already in the parent's space
        out: list[tuple[tuple, bool, str, float, tuple]] = []
        for owner, node in self.smil:
            if owner is not element or geo.local(node.tag) != "animatetransform":
                continue
            kind = node.attrib.get("type", "translate").lower()
            additive = node.attrib.get("additive") == "sum"
            if node.attrib.get("values"):
                tokens = [t for t in re.split(r"\s*;\s*", node.attrib["values"].strip().strip(";")) if t]
            else:
                tokens = [t for t in (node.attrib.get("from"), node.attrib.get("to")) if t]
            for token in tokens:
                v = geo.numbers(token)
                if kind == "rotate" and v:
                    cx, cy = (v[1], v[2]) if len(v) >= 3 else (0.0, 0.0)
                    matrix = geo.parse_transform(f"translate({cx} {cy}) rotate({v[0]}) translate({-cx} {-cy})")
                    out.append((matrix, additive, "rotate", v[0], (cx, cy)))
                elif kind == "translate" and v:
                    out.append(((1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0.0), additive, "translate", 0.0, (0.0, 0.0)))
        if element in self.css_animated:
            name, _ = self.css_animated[element]
            around, fill_box = self.css_origin.get(element, ("", False))
            own = self.drawing.box_of(element)
            inverse = geo.invert(self.drawing.matrices.get(parent, geo.IDENTITY)) or geo.IDENTITY
            numbers = geo.numbers(around)
            canvas = self.drawing.viewbox
            if own is not None and fill_box and (not around or "center" in around or around.replace(" ", "") in ("50%50%", "50%")):
                pivot = geo.apply(inverse, own.cx, own.cy)
            elif own is not None and fill_box and len(numbers) >= 2:
                pivot = geo.apply(inverse, own.x0 + numbers[0], own.y0 + numbers[1])
            elif "center" in around or around.replace(" ", "") in ("50%50%", "50%"):
                pivot = (canvas.cx, canvas.cy)  # no fill box: the middle of the whole picture
            elif len(numbers) >= 2:
                pivot = (numbers[0], numbers[1])
            else:
                pivot = (canvas.x0, canvas.y0)  # the default origin: the picture's corner
            for value in re.findall(r"transform\s*:\s*([^;}]+)", self.keyframes.get(name, "")):
                listed = re.sub(r"translate([XY])\(\s*(-?[\d.]+)[a-z%]*\s*\)", lambda m: f"translate({m.group(2)} 0)" if m.group(1) == "X" else f"translate(0 {m.group(2)})", value)
                listed = re.sub(r"(-?[\d.]+)(?:deg|px|turn)", r"\1", listed)
                matrix = geo.multiply(geo.multiply((1, 0, 0, 1, pivot[0], pivot[1]), geo.parse_transform(listed)), (1, 0, 0, 1, -pivot[0], -pivot[1]))
                angle = (geo.numbers(re.search(r"rotate\(\s*(-?[\d.]+)", value).group(0)) or [0.0])[0] if "rotate" in value else 0.0
                out.append((matrix, False, "rotate" if "rotate" in value else "translate", angle, pivot))
        return out

    def displacement(self, element, point: tuple[float, float]) -> float:
        """How far `point` (root coordinates, a spot on `element`) gets from where the drawing puts it, during the element's own animations."""
        frames = self.frames(element)
        if not frames:
            return 0.0
        own = self.drawing.matrices.get(element, geo.IDENTITY)
        outer = self.drawing.matrices.get(self.drawing.parents.get(element), geo.IDENTITY)
        inverse = geo.invert(own)
        if inverse is None:
            return 0.0
        local = geo.apply(inverse, *point)
        worst = 0.0
        for matrix, additive, kind, angle, pivot in frames:
            steps = [matrix]
            if kind == "rotate" and abs(angle) > 1e-6:
                # Between its keyframes a rotation passes through every angle, so look at several of them: a turn of 0 to
                # 360 degrees starts and ends at the identity and would otherwise look like no movement at all.
                swept = min(abs(angle), 360.0)
                steps += [geo.parse_transform(f"translate({pivot[0]} {pivot[1]}) rotate({math.copysign(swept * f, angle)}) translate({-pivot[0]} {-pivot[1]})")
                          for f in (0.125, 0.25, 0.375, 0.5)]
            for step in steps:
                x, y = geo.apply(geo.multiply(own if additive else outer, step), *local)
                worst = max(worst, math.hypot(x - point[0], y - point[1]))
        return worst

    def shape_drift(self, shape) -> float:
        """How far a shape's centre gets from where it is drawn, through the animations of the elements it sits in.

        Only the shape's own ancestors move it: an animated group that merely overlaps it on the page does not. A wheel
        whose spokes are an animated group orbiting the picture while its tire stays put shows up here as large drift on
        every spoke.
        """
        point = (shape.box.cx, shape.box.cy)
        animated = self.animated_elements()
        return max((self.displacement(e, point) for e in shape.chain if e in animated), default=0.0)

    def animated_elements(self) -> set:
        return {owner for owner, _ in self.smil} | set(self.css_animated)

    def spin_quality(self, covers: set, box: geo.Box) -> tuple[float, str]:
        """Does a rotation turn this wheel in place? 1 when it spins and stays exactly where it is drawn.

        Judged from where the wheel's centre ends up while the animation runs, not from how the drawing groups its
        elements: a rotation that carries the centre away (a pivot off the wheel, or a replaced translate) means the
        wheel does not spin on the bicycle, it flies round the picture.
        """
        size = max(box.w, box.h)
        centre = (box.cx, box.cy)
        best, why = 0.0, "no rotation turns this wheel"
        for element in self.animated_elements():
            owner = self.drawing.box_of(element)
            if owner is None or not (owner.x0 <= centre[0] <= owner.x1 and owner.y0 <= centre[1] <= owner.y1) or owner.w > 2.2 * size or owner.h > 2.2 * size:
                continue
            angles = [angle for _m, _a, kind, angle, _p in self.frames(element) if kind == "rotate"]
            if not angles:
                continue
            drift = self.displacement(element, centre) / size
            swing = _ramp(max(angles) - min(angles), 20, 180)  # a wheel rocking a few degrees is not spinning
            quality = (1.0 if drift <= 0.12 else 0.6 if drift <= 0.3 else 0.2) * swing
            note = ("spins in place on the wheel centre" if drift <= 0.12 else f"turns, but its centre drifts {drift:.1f} wheel diameters while it does") \
                + ("" if swing >= 0.99 else f", through only {max(angles) - min(angles):.0f} degrees")
            if quality > best:
                best, why = quality, note
        return best, why


# --------------------------------------------------------------------------- wheels

class Wheel:
    def __init__(self, element, box, covers):
        self.element, self.box, self.covers = element, box, covers

    @property
    def diameter(self):
        return max(self.box.w, self.box.h)


def _covers(drawing: geo.Drawing, element, box: geo.Box) -> set:
    """Elements that spin this wheel when rotated: itself, its parts, and wrappers that are not much bigger."""
    covers = set(element.iter())
    node = drawing.parents.get(element)
    while node is not None:
        outer = drawing.box_of(node)
        if outer is None or outer.w > 1.3 * box.w or outer.h > 1.3 * box.h:
            break
        covers.add(node)
        node = drawing.parents.get(node)
    return covers


def _wheel_candidates(drawing: geo.Drawing, strict: bool):
    canvas = drawing.viewbox
    return [s for s in drawing.shapes if s.tag in ("circle", "ellipse") and s.box.w >= 0.05 * canvas.w
            and 0.8 <= (s.box.w / s.box.h if s.box.h else 0) <= 1.25 and (not strict or s.box.cy >= canvas.y0 + 0.4 * canvas.h)]


def find_wheels(drawing: geo.Drawing) -> list[Wheel]:
    """The two wheels, found by shape alone: the model was given no ids to use, so none are relied on.

    Two round shapes of the same size, level, about two diameters apart, in the lower part of the picture. The pair
    that fits that best wins, not the biggest pair: a ball, a sun or a tree can be round and big too. Concentric
    circles (tire, rim, hub) collapse into the biggest of them.
    """
    best, best_cost = None, None
    for strict in (True, False):
        rounds = sorted(_wheel_candidates(drawing, strict), key=lambda s: -s.box.w)[:14]
        for i, a in enumerate(rounds):
            for b in rounds[i + 1:]:
                big, small = max(a.box.w, b.box.w), min(a.box.w, b.box.w)
                apart = abs(a.box.cx - b.box.cx) / big
                level = abs(a.box.cy - b.box.cy) / big
                if apart < 0.9 or small / big < 0.4 or level > 0.6:
                    continue
                cost = abs(apart - 2.1) + 2.0 * (1 - small / big) + 1.5 * level + (0 if strict else 1.0)
                # a real wheel has things inside it: spokes, a hub, a rim
                inside = sum(1 for s in drawing.shapes if s is not a and s is not b and (a.box.x0 <= s.box.cx <= a.box.x1 and a.box.y0 <= s.box.cy <= a.box.y1
                                                                                      or b.box.x0 <= s.box.cx <= b.box.x1 and b.box.y0 <= s.box.cy <= b.box.y1))
                cost -= min(inside, 8) * 0.04
                if best_cost is None or cost < best_cost:
                    best, best_cost = (a, b), cost
        if best:
            break
    if not best:
        return []
    pair = sorted(best, key=lambda s: s.box.cx)
    return [Wheel(s.element, s.box, _covers(drawing, s.element, s.box)) for s in pair]


def _ancestors(drawing, element):
    node = drawing.parents.get(element)
    while node is not None:
        yield node
        node = drawing.parents.get(node)


def _spokes(drawing: geo.Drawing, wheel: Wheel) -> int:
    return sum(1 for s in drawing.shapes if s.box.cx >= wheel.box.x0 and s.box.cx <= wheel.box.x1
               and s.box.cy >= wheel.box.y0 and s.box.cy <= wheel.box.y1 and s.box.w <= 1.05 * wheel.box.w)


# --------------------------------------------------------------------------- scoring

# --------------------------------------------------------------------------- measuring parts

def _shapes_in(drawing: geo.Drawing, element) -> list:
    return [shape for shape in drawing.shapes if element in shape.chain] if element is not None else []


def _luminance(color: str) -> float | None:
    color = (color or "").strip().lower()
    if color in ("black",):
        return 0.0
    if color in ("white",):
        return 1.0
    match = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})", color)
    if not match:
        return None
    digits = match.group(1)
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    r, g, b = (int(digits[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _fill(element) -> str:
    style = element.attrib.get("style", "")
    match = re.search(r"fill\s*:\s*([^;]+)", style)
    return (match.group(1) if match else element.attrib.get("fill", "")).strip()


def _seconds(value: str | None) -> float | None:
    match = re.fullmatch(r"\s*([\d.]+)\s*(ms|s)?\s*", value or "")
    if not match:
        return None
    return float(match.group(1)) / (1000 if match.group(2) == "ms" else 1)


def _has_depth(root) -> bool:
    """Any filter, or any opacity below 1 (as an attribute or in a style), anywhere in the drawing."""
    for element in root.iter():
        if element.attrib.get("filter"):
            return True
        for source in (element.attrib.get("opacity"), element.attrib.get("fill-opacity"), element.attrib.get("stroke-opacity"),
                       *re.findall(r"opacity\s*:\s*([^;]+)", element.attrib.get("style", ""))):
            numbers = geo.numbers(source or "")
            if numbers and 0 <= numbers[0] < 1 and "%" not in (source or ""):
                return True
    return False


def _curve_commands(drawing: geo.Drawing) -> int:
    return sum(len(re.findall(r"[QqCcSsTtAa]", s.element.attrib.get("d", ""))) for s in drawing.shapes if s.tag == "path")


def _wheel_duration(motion: "Motion", wheel: Wheel) -> float | None:
    for owner, node in motion.smil:
        if owner in wheel.covers and geo.local(node.tag) == "animatetransform" and node.attrib.get("type", "").lower() == "rotate":
            return _seconds(node.attrib.get("dur"))
    return None


def _below(chain: list, top) -> set:
    """Elements strictly under `top` on a shape's chain, so a group animation on `top` itself is not a leg's own."""
    return set(chain[chain.index(top) + 1:]) if top in chain else set()


# --------------------------------------------------------------------------- scoring

def _period_of(motion: Motion, elements: set) -> float | None:
    """The shortest animation cycle (seconds) on any of `elements`, from SMIL `dur` or a CSS animation duration."""
    found = [_seconds(node.attrib.get("dur")) for owner, node in motion.smil if owner in elements]
    found += [motion.css_durations[e] for e in elements if e in motion.css_durations]
    found = [value for value in found if value]
    return min(found) if found else None


# --------------------------------------------------------------------------- finding parts without names
#
# The model gets one plain sentence and no ids, so every part is found by shape, size and position alone.

def _pad(box: geo.Box, amount: float) -> geo.Box:
    return geo.Box(box.x0 - amount, box.y0 - amount, box.x1 + amount, box.y1 + amount)


def _gap(a: geo.Box, b: geo.Box) -> float:
    """Distance between two boxes; 0 when they touch or overlap."""
    return math.hypot(max(a.x0 - b.x1, b.x0 - a.x1, 0.0), max(a.y0 - b.y1, b.y0 - a.y1, 0.0))


NAMED = {"white": "#ffffff", "black": "#000000", "red": "#ff0000", "orange": "#ffa500", "darkorange": "#ff8c00", "gold": "#ffd700",
         "yellow": "#ffff00", "goldenrod": "#daa520", "sandybrown": "#f4a460", "peachpuff": "#ffdab9", "tan": "#d2b48c",
         "brown": "#a52a2a", "gray": "#808080", "grey": "#808080", "pink": "#ffc0cb", "coral": "#ff7f50", "salmon": "#fa8072"}


def _rgb(color: str):
    color = (color or "").strip().lower()
    color = NAMED.get(color, color)
    match = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})", color)
    if match:
        digits = match.group(1)
        digits = "".join(c * 2 for c in digits) if len(digits) == 3 else digits
        return tuple(int(digits[i:i + 2], 16) / 255 for i in (0, 2, 4))
    match = re.fullmatch(r"rgba?\(\s*([\d.]+)[ ,]+([\d.]+)[ ,]+([\d.]+)", color)
    return tuple(min(float(v), 255) / 255 for v in match.groups()) if match else None


def _hsv(color: str):
    rgb = _rgb(color)
    if rgb is None:
        return None
    r, g, b = rgb
    high, low = max(rgb), min(rgb)
    if high == low:
        return 0.0, 0.0, high
    d = high - low
    h = (60 * ((g - b) / d % 6)) if high == r else 60 * ((b - r) / d + 2) if high == g else 60 * ((r - g) / d + 4)
    return h, d / high, high


def _paints(element) -> tuple[str, str]:
    """(fill, stroke) of an element, from its style or attributes ('' when absent)."""
    style = element.attrib.get("style", "")
    pick = lambda name: ((re.search(rf"{name}\s*:\s*([^;]+)", style) or [None, element.attrib.get(name, "")])[1] or "").strip()
    return pick("fill"), pick("stroke")


def _ink(element) -> str:
    fill, stroke = _paints(element)
    return fill if fill and fill.lower() not in ("none", "transparent") else stroke


def _is_beakish(shape) -> bool:
    hsv = _hsv(_ink(shape.element))
    return bool(hsv and 12 <= hsv[0] <= 65 and hsv[1] >= 0.25 and hsv[2] >= 0.55)


def _stroke_like(shape) -> bool:
    fill, _ = _paints(shape.element)
    return shape.tag in ("line", "polyline") or fill.lower() in ("none", "transparent") or (fill == "" and shape.tag == "path")


def _endpoints(drawing: geo.Drawing, shape) -> list[tuple[float, float]]:
    m = drawing.matrices.get(shape.element, geo.IDENTITY)
    a = shape.element.attrib
    nums = lambda name: (geo.numbers(a.get(name, ""))[:1] or [0.0])[0]
    if shape.tag == "line":
        points = [(nums("x1"), nums("y1")), (nums("x2"), nums("y2"))]
    elif shape.tag in ("polyline", "polygon"):
        v = geo.numbers(a.get("points", ""))
        points = list(zip(v[0::2], v[1::2]))
        points = [points[0], points[-1]] if points else []
    elif shape.tag == "path":
        points = geo.path_points(a.get("d", ""))
        points = [points[0], points[-1]] if points else []
    else:
        return []
    return [geo.apply(m, x, y) for x, y in points]


class Parts:
    """The wheels, frame, saddle, handlebar, pedals and the bird, found by geometry."""

    def __init__(self, drawing: geo.Drawing, wheels: list):
        self.drawing, self.wheels = drawing, wheels
        canvas = drawing.viewbox
        self.d = max((w.diameter for w in wheels), default=0.0)
        self.rear, self.front = (wheels[0], wheels[1]) if len(wheels) == 2 else (None, None)
        self.scenery, self.wheel_shapes = [], []
        rest = []
        for s in drawing.shapes:
            if s.box.area >= 0.5 * canvas.area or s.box.w >= 0.6 * canvas.w:
                self.scenery.append(s)
            elif any(self._in_wheel(s, w) for w in wheels):
                self.wheel_shapes.append(s)
            else:
                rest.append(s)
        self.tubes, self.saddle, self.handlebar, self.pedals = [], [], [], []
        self.body = self.head = None
        self.neck, self.beak, self.legs, self.wings, self.bird = [], [], [], [], []
        if not self.rear:
            return
        d, rear, front = self.d, self.rear.box, self.front.box
        self.span = max(front.cx - rear.cx, 1e-6)
        self.hub_y = (rear.cy + front.cy) / 2
        self._frame(rest)
        taken = {id(s) for s in self.tubes}
        self._small_parts([s for s in rest if id(s) not in taken])
        taken |= {id(s) for s in self.saddle + self.handlebar + self.pedals}
        self._bird([s for s in rest if id(s) not in taken])

    @staticmethod
    def _in_wheel(shape, wheel) -> bool:
        # Wholly inside the wheel's box: tire, rim, hub, spokes. A frame tube starts at the hub but runs out past the rim,
        # so it is not.
        b, w = shape.box, wheel.box
        slack = 0.04 * w.w
        return b.x0 >= w.x0 - slack and b.x1 <= w.x1 + slack and b.y0 >= w.y0 - slack and b.y1 <= w.y1 + slack

    def _frame(self, rest):
        """Tubes: strokes with an end at a hub, plus strokes of the same colour joined to them end to end."""
        d, hubs = self.d, [(w.box.cx, w.box.cy) for w in self.wheels]
        ends = {id(s): self.drawing and _endpoints(self.drawing, s) for s in rest if _stroke_like(s)}
        near = lambda p, q, r: math.hypot(p[0] - q[0], p[1] - q[1]) <= r
        seeds = [s for s in rest if id(s) in ends and any(near(p, h, 0.22 * d) for p in ends[id(s)] for h in hubs)
                 or (_stroke_like(s) and any(_pad(s.box, 0.05 * d).x0 <= h[0] <= s.box.x1 + 0.05 * d and s.box.y0 - 0.05 * d <= h[1] <= s.box.y1 + 0.05 * d
                                              and s.box.w >= 0.5 * d for h in hubs) and s.tag == "path")]
        if not seeds:
            return
        colours = [_rgb(_paints(s.element)[1] or _ink(s.element)) for s in seeds]
        colours = [c for c in colours if c]
        frame = colours[0] if colours else None
        same = lambda s: frame is None or (lambda c: c is None or sum(abs(x - y) for x, y in zip(c, frame)) < 0.45)(_rgb(_paints(s.element)[1] or _ink(s.element)))
        self.tubes = [s for s in seeds if same(s)] or seeds
        grown = True
        while grown:
            grown = False
            have = [p for s in self.tubes for p in ends.get(id(s), [])]
            for s in rest:
                if s in self.tubes or id(s) not in ends or not same(s):
                    continue
                if any(near(p, q, 0.12 * d) for p in ends[id(s)] for q in have):
                    self.tubes.append(s)
                    grown = True

    def _small_parts(self, rest):
        """Saddle, handlebar and pedals: small parts that belong to the bicycle because they attach to its frame."""
        d, rear, front = self.d, self.rear.box, self.front.box
        tube_boxes = [t.box for t in self.tubes]
        on_frame = lambda b, slack=0.07: any(_gap(b, t) <= slack * d for t in tube_boxes)
        for s in rest:
            b = s.box
            if b.w > 1.2 * d or b.h > 1.2 * d or b.area < 1.0:
                continue
            up = self.hub_y - b.cy  # how far above the hubs
            wide = b.w >= 1.4 * b.h
            if (0.3 * d <= up <= 1.6 * d and rear.cx - 0.15 * d <= b.cx <= rear.cx + 0.62 * self.span and b.h <= 0.3 * d
                    and 0.15 * d <= b.w <= 0.65 * d and wide and (on_frame(b) or not tube_boxes)):
                self.saddle.append(s)
            elif (0.6 * d <= up <= 1.9 * d and front.cx - 0.55 * d <= b.cx <= front.cx + 0.5 * d and 0.1 * d <= max(b.w, b.h) <= 0.9 * d
                  and _stroke_like(s) and on_frame(b, 0.05)):
                self.handlebar.append(s)
            elif (rear.cx + 0.3 * self.span <= b.cx <= rear.cx + 0.78 * self.span and self.hub_y - 0.35 * d <= b.cy <= self.hub_y + 0.5 * d
                  and max(b.w, b.h) <= 0.5 * d and on_frame(b, 0.18)):
                self.pedals.append(s)

    def _bird(self, rest):
        d = self.d
        rear, front = self.rear.box, self.front.box
        pool = [s for s in rest if 0.04 * d * d <= s.box.area]
        seeds = [s for s in pool if s.tag in ("ellipse", "circle", "path", "polygon", "rect")
                 and rear.cx - 0.5 * d <= s.box.cx <= front.cx + 0.5 * d and self.hub_y - 2.3 * d <= s.box.cy <= self.hub_y - 0.1 * d
                 and not _stroke_like(s) and 0.3 * d <= s.box.w <= 2.4 * d]
        if not seeds:
            return
        self.body = max(seeds, key=lambda s: s.box.area)
        cluster, frontier = [self.body], [self.body]
        # The bird is everything that touches it, chained: neck strokes, head, beak, wings, legs. A tube or a part of
        # the bicycle is never pulled in (it was taken out above), so the cluster stops at the saddle.
        free = [s for s in rest if s is not self.body]
        while frontier:
            current = frontier.pop()
            for s in list(free):
                reach = 0.04 * d if current is self.body else 0.1 * d
                if _gap(current.box, s.box) <= reach and not (s.box.cy > self.hub_y + 0.1 * d):
                    cluster.append(s); frontier.append(s); free.remove(s)
        self.bird = cluster
        body = self.body.box
        candidates = [s for s in cluster if s is not self.body and 0.55 <= (s.box.w / s.box.h if s.box.h else 0) <= 1.9
                      and s.box.cy < body.cy - 0.2 * body.h and 0.03 * body.area <= s.box.area <= 0.85 * body.area and not _stroke_like(s)]
        # A head is round: prefer circles and ellipses (a wing or a tail is usually a path), and take the highest one.
        heads = [s for s in candidates if s.tag in ("circle", "ellipse")] or candidates
        self.head = min(heads, key=lambda s: s.box.cy) if heads else None
        others = [s for s in cluster if s is not self.body and s is not self.head]
        if self.head is not None:
            h = self.head.box
            self.beak = [s for s in others if _gap(s.box, h) <= 0.25 * h.w and s.box.cy >= h.y0 - 0.2 * h.h and (_is_beakish(s) or s.box.w >= 0.6 * h.w)
                         and s.box.area <= 1.5 * self.head.box.area and not _stroke_like(s) or (s in others and _is_beakish(s) and _gap(s.box, h) <= 0.35 * h.w)]
            taken = {id(s) for s in self.beak}
            self.neck = [s for s in others if id(s) not in taken and _gap(s.box, h) <= 0.2 * h.w and _gap(s.box, body) <= 0.2 * body.w
                         and max(s.box.w, s.box.h) >= 1.3 * min(s.box.w, s.box.h) and s.box.cy < body.cy and not (s.box.w < 0.12 * h.w and s.box.h < 0.12 * h.w)]
            others = [s for s in others if id(s) not in taken and s not in self.neck]
        eye = lambda s: self.head is not None and s.tag in ("circle", "ellipse") and s.box.area <= 0.2 * self.head.box.area and _gap(s.box, self.head.box) == 0
        others = [s for s in others if not eye(s)]
        for s in others:
            b = s.box
            reaches_down = b.y1 >= body.y1 - 0.05 * d and b.h >= 0.18 * d and b.cy >= body.cy
            if reaches_down and (_stroke_like(s) or max(b.w, b.h) >= 1.8 * min(b.w, b.h) or _is_beakish(s)):
                self.legs.append(s)
            elif _gap(b, body) <= 0.06 * d and b.cx >= body.cx - 0.1 * body.w and b.cy <= body.y1 + 0.05 * d:
                self.wings.append(s)


def _union(boxes):
    boxes = list(boxes)
    if not boxes:
        return None
    result = boxes[0]
    for box in boxes[1:]:
        result = result.union(box)
    return result


def _outside(box: geo.Box, canvas: geo.Box) -> float:
    """The share of a box that lies beyond the canvas."""
    if box.area <= 0:
        return 0.0
    return 1 - box.intersection(canvas).area / box.area


# --------------------------------------------------------------------------- scoring

CATEGORY_POINTS = {"runs": 10, "pelican": 20, "bicycle": 20, "riding": 20, "limbs": 10, "proportion": 10, "motion": 10}
# Each cap is a ceiling on the total for a failure that makes the picture illogical, whatever else is drawn well.
CAPS = {
    "no_bicycle": (30, "no bicycle: fewer than two wheels"),
    "no_bird": (35, "no bird could be found on the bicycle"),
    "not_riding": (50, "the bird is not sitting on the bicycle"),
    "no_frame": (55, "the wheels are not joined by a frame"),
    "wheels_uneven": (55, "the two wheels are different sizes or not on one ground line"),
    "legs_off": (65, "the legs are drawn but none comes down to the pedals"),
    "not_animated": (60, "the SVG does not move: an animation was asked for"),
    "wheel_flies_off": (45, "a wheel leaves the bicycle while it animates (its centre moves instead of staying put as it spins)"),
    "part_flies_off": (50, "the bird or the frame jumps out of place while it animates (a transform animation replaced its position)"),
}


def score_svg(svg: str | None, note: str = "") -> list[dict]:
    """Does the drawing make sense? 100 points over the six things asked, then held under the ceiling of any logic failure.

    The model got one plain sentence, so there are no ids to read: every part is found by shape and position, and a
    part that cannot be found simply scores nothing. Colours, scenery and decoration are not scored at all.
    """
    report = Report()
    caps: list[dict] = []

    def cap(key: str):
        limit, reason = CAPS[key]
        caps.append({"name": "cap_" + key, "category": "riding", "passed": False, "points": 0, "max": 0, "cap": limit,
                     "expected": "a picture that makes physical sense", "actual": reason})

    if svg is None:
        return _all_failed("no complete <svg>…</svg> in the reply" + (f" ({note})" if note else ""))
    root, parse_error = _parse(svg)
    if root is None:
        return _all_failed(parse_error)

    # ---- runs (10): does the SVG work
    report.add("valid_svg", "runs", 4, 1, "well-formed <svg> document", f"{sum(1 for _ in root.iter())} elements")
    problems = _unsafe(root, svg)
    report.add("self_contained", "runs", 3, 0 if problems else 1, "no script, handlers or external references", ", ".join(problems) or "ok")
    try:
        drawing = geo.analyze(root)
    except Exception as exc:
        return report.checks + _unmeasured(f"could not measure the drawing ({type(exc).__name__})")
    canvas = drawing.viewbox
    wheels = find_wheels(drawing)
    parts = Parts(drawing, wheels)
    subject = _union([s.box for s in drawing.shapes if s.box.area < 0.85 * canvas.area]) if drawing.shapes else None
    coverage = (subject.area / canvas.area) if subject is not None and canvas.area else 0
    outside = _outside(subject, canvas) if subject is not None else 1.0
    report.add("visible", "runs", 3, _ramp(coverage, 0.04, 0.12) * (1 - _ramp(outside, 0.0, 0.4)), "drawn, and inside the canvas",
               f"covers {coverage * 100:.0f}% of the canvas, {outside * 100:.0f}% outside it")
    d, two = parts.d, len(wheels) == 2
    rear, front = (parts.rear.box, parts.front.box) if two else (None, None)

    # ---- bicycle (20): is it a complete bicycle
    if two:
        ratio = min(rear.w, front.w) / max(rear.w, front.w)
        bottoms = abs(rear.y1 - front.y1) / max(d, 1e-6)
        report.add("two_wheels", "bicycle", 5, 1, "two wheels", "two wheels found")
        report.add("wheels_equal_and_level", "bicycle", 4, _ramp(ratio, 0.6, 0.95) * (1 - _ramp(bottoms, 0.06, 0.35)),
                   "wheels of equal size standing on one ground line", f"size ratio {ratio:.2f}, bottoms {bottoms:.2f} diameters apart")
        spacing = (front.cx - rear.cx) / max(d, 1e-6)
        report.add("wheelbase", "bicycle", 2, _band(spacing, 0.9, 1.4, 2.9, 4.2), "wheels 1.4–2.9 diameters apart", f"{spacing:.1f} diameters")
        tubes = parts.tubes
        reach = [any(_gap(t.box, w.box) <= 0.12 * d for t in tubes) for w in wheels]
        span = _union([t.box for t in tubes]) if tubes else None
        spans = bool(span and span.w >= 0.5 * (front.cx - rear.cx))
        report.add("frame", "bicycle", 5, ((2 if reach[0] else 0) + (2 if reach[1] else 0) + (1 if spans else 0)) / 5 * min(1.0, len(tubes) / 3) if tubes else 0,
                   "a frame of several tubes that reaches both wheels", f"{len(tubes)} tubes, reaches rear={reach[0]}, front={reach[1]}")
        steering = bool(parts.handlebar)
        report.add("saddle_and_handlebar", "bicycle", 4, (0.5 if parts.saddle else 0) + (0.5 if steering else 0), "a saddle and a handlebar on the frame",
                   f"saddle={bool(parts.saddle)}, handlebar={steering}")
        if not tubes or not all(reach):
            cap("no_frame")
        if ratio < 0.65 or bottoms > 0.4:
            cap("wheels_uneven")
    else:
        for name, maximum in (("two_wheels", 5), ("wheels_equal_and_level", 4), ("wheelbase", 2), ("frame", 5), ("saddle_and_handlebar", 4)):
            report.add(name, "bicycle", maximum, 0, "a bicycle", "fewer than two wheels found")
        cap("no_bicycle")

    # ---- pelican (20): does it look like a pelican
    body, head = parts.body, parts.head
    if body is not None and head is not None:
        b, h = body.box, head.box
        report.add("head_above_body", "pelican", 3, 1 if h.cy < b.cy - 0.2 * b.h else 0.3, "a head above the body", "head above body" if h.cy < b.cy else "head not above the body")
        joined = bool(parts.neck) or _gap(h, b) <= 0.05 * d
        report.add("neck", "pelican", 4, (1 if parts.neck else 0.5 if joined else 0), "a neck joining head and body", f"{len(parts.neck)} neck shapes")
        report.add("head_size", "pelican", 2, _band(b.area / max(h.area, 1e-6), 1.2, 2.2, 14, 40), "body clearly larger than the head", f"body is {b.area / max(h.area, 1e-6):.1f}x the head")
        # The eye is too small to have joined the bird's cluster, so look at every shape lying on the head.
        eye = any(s.tag in ("circle", "ellipse") and s is not head and 0 < s.box.area <= 0.2 * h.area and s.box.x0 >= h.x0 - 0.1 * h.w and s.box.x1 <= h.x1 + 0.1 * h.w
                  and s.box.y0 >= h.y0 - 0.1 * h.h and s.box.y1 <= h.y1 + 0.1 * h.h for s in drawing.shapes)
        report.add("eye", "pelican", 1, 1 if eye else 0, "an eye on the head", "eye found" if eye else "no eye")
        wing = bool(parts.wings)
        report.add("wing", "pelican", 2, 1 if wing else 0, "a wing on the body", f"{len(parts.wings)} wing shapes")
    else:
        for name, maximum in (("head_above_body", 3), ("neck", 4), ("head_size", 2), ("eye", 1), ("wing", 2)):
            report.add(name, "pelican", maximum, 0, "a bird with a head and a body", "no bird body and head found")
        cap("no_bird")
    if head is not None and parts.beak:
        h = head.box
        beak = _union([s.box for s in parts.beak])
        length = max(beak.w, beak.h) / max(h.w, 1e-6)
        pouch = len(parts.beak) >= 2 or any(re.search(r"[QqCcAa]", s.element.attrib.get("d", "")) for s in parts.beak)
        report.add("long_beak", "pelican", 4, _ramp(length, 0.5, 1.6), "a long beak, well over the head's width", f"beak is {length:.1f}x the head's width")
        report.add("pouch", "pelican", 4, 1 if len(parts.beak) >= 2 else 0.5 if pouch else 0, "the pelican's pouch: an upper beak and a lower pouch", f"{len(parts.beak)} shapes in the beak")
    else:
        report.add("long_beak", "pelican", 4, 0, "a long beak", "no beak found on the head")
        report.add("pouch", "pelican", 4, 0, "the pelican's pouch", "no beak found on the head")

    # ---- riding (20): really riding, not floating beside it
    if two and body is not None:
        b = body.box
        bike = _union([t.box for t in parts.tubes] + [s.box for s in parts.saddle]) if (parts.tubes or parts.saddle) else None
        above = b.cy < parts.hub_y - 0.25 * d
        between = rear.cx - 0.3 * d <= b.cx <= front.cx + 0.3 * d
        saddle = parts.saddle[0].box if parts.saddle else None
        seated = bool(saddle and _gap(b, saddle) <= 0.1 * d) or bool(bike and _gap(b, bike) <= 0.08 * d)
        report.add("above_the_wheels", "riding", 5, 1 if above else 0, "the body above the wheels", "above" if above else "not above the wheels")
        report.add("between_the_wheels", "riding", 5, 1 if between else _ramp(1 - abs(b.cx - (rear.cx + front.cx) / 2) / max(front.cx - rear.cx, 1e-6), 0.2, 0.8), "the body between the wheels", f"body at {b.cx:.0f}, wheels at {rear.cx:.0f} and {front.cx:.0f}")
        report.add("sitting_on_it", "riding", 10, 1 if seated else 0, "the body on the saddle / frame, not hovering", "sitting on the saddle" if seated else "not touching the saddle or frame")
        if not (above and between and seated):
            cap("not_riding")
    else:
        for name, maximum in (("above_the_wheels", 5), ("between_the_wheels", 5), ("sitting_on_it", 10)):
            report.add(name, "riding", maximum, 0, "a bird riding the bicycle", "needs a bicycle and a bird")

    # ---- limbs (10): legs reach the pedals, a wing reaches the handlebar
    if two and body is not None:
        legs = parts.legs
        pedals = parts.pedals
        crank_zone = geo.Box(rear.cx + 0.15 * (front.cx - rear.cx), parts.hub_y - 0.5 * d, front.cx - 0.1 * (front.cx - rear.cx), parts.hub_y + 0.6 * d)
        ends_low = [s for s in legs if s.box.y1 >= parts.hub_y - 0.5 * d]
        at_pedal = [s for s in legs if pedals and any(_gap(s.box, p.box) <= 0.12 * d for p in pedals)] or [s for s in ends_low if _gap(s.box, crank_zone) == 0]
        report.add("legs", "limbs", 3, min(len(legs), 2) / 2, "two legs coming down from the body", f"{len(legs)} leg shapes")
        report.add("feet_on_pedals", "limbs", 4, min(len(at_pedal), 2) / 2 if legs else 0, "feet at the pedals, between the wheels", f"{len(at_pedal)} legs end at the pedals")
        bars = parts.handlebar
        wing_to_bar = bool(bars and any(_gap(w.box, bar.box) <= 0.35 * d for w in parts.wings for bar in bars)) or bool(
            bars and any(_gap(s.box, bar.box) <= 0.12 * d for s in parts.bird for bar in bars if s not in parts.legs))
        report.add("wing_to_handlebar", "limbs", 3, 1 if wing_to_bar else 0, "a wing or arm reaching the handlebar", "reaches the handlebar" if wing_to_bar else "nothing reaches the handlebar")
        if len(legs) >= 2 and not at_pedal:
            cap("legs_off")  # needs two legs found: a part the scorer cannot find is not a part that is missing
    else:
        for name, maximum in (("legs", 3), ("feet_on_pedals", 4), ("wing_to_handlebar", 3)):
            report.add(name, "limbs", maximum, 0, "limbs on the bicycle", "needs a bicycle and a bird")

    # ---- proportion (10): sizes that agree with each other
    if two and body is not None:
        b = body.box
        bird = _union([s.box for s in parts.bird]) if parts.bird else b
        report.add("wheel_size", "proportion", 3, _band(d / canvas.w, 0.08, 0.15, 0.38, 0.55), "wheels a sensible share of the picture", f"{d / canvas.w * 100:.0f}% of the width")
        report.add("bird_vs_bike", "proportion", 4, _band(bird.h / d, 0.5, 1.0, 2.6, 4.5), "bird's height about 1–2.6 wheel diameters", f"{bird.h / d:.1f} wheel diameters tall")
        report.add("body_vs_wheel", "proportion", 3, _band(b.w / d, 0.3, 0.55, 1.6, 2.6), "body about the size of a wheel", f"body is {b.w / d:.1f} wheel diameters wide")
    else:
        for name, maximum in (("wheel_size", 3), ("bird_vs_bike", 4), ("body_vs_wheel", 3)):
            report.add(name, "proportion", maximum, 0, "sizes that agree", "needs a bicycle and a bird")

    # ---- motion (10): an animation was asked for, so it has to move, and the motion must agree with the picture
    motion = Motion(root, svg, drawing)
    animated = motion.animated_elements()
    if not animated:
        cap("not_animated")
        for name, maximum in (("wheels_turn", 4), ("legs_pedal", 3), ("in_time", 2), ("loops", 1)):
            report.add(name, "motion", maximum, 0, "an animated drawing", "nothing in the SVG moves")
        return report.checks + caps

    # While the animation runs, does anything that should stay put end up somewhere else? This is the real SVG hazard: a
    # transform animation replaces the element's own transform, so a group placed with translate() jumps to the corner.
    wheel_set = set().union(*(w.covers for w in wheels)) if wheels else set()
    wheel_parts = [[sh for sh in parts.wheel_shapes if Parts._in_wheel(sh, w)] for w in wheels] if two else []
    drift_wheel = max((motion.shape_drift(sh) for group in wheel_parts for sh in group), default=0.0)
    # The bird may bob and the bicycle may rock a little; a body that leaves the saddle by most of a wheel has left the bicycle.
    anchors = ([parts.body] if parts.body is not None else []) + parts.tubes[:3] + parts.saddle[:1]
    drift_part = max((motion.shape_drift(sh) for sh in anchors), default=0.0)
    swung_wheel = drift_wheel > 0.5 * max(d, 1e-6) if two else False
    swung_part = drift_part > 0.7 * max(d, 1e-6) if two else False
    if swung_wheel:
        cap("wheel_flies_off")
    if swung_part:
        cap("part_flies_off")

    spin_quality = [motion.spin_quality(w.covers, w.box)[0] for w in wheels] if two else [0.0, 0.0]
    report.add("wheels_turn", "motion", 4, sum(spin_quality) / 2 * (0.25 if swung_wheel else 1.0), "both wheels turning about their own centers",
               (f"part of a wheel (its spokes or rim) is carried {drift_wheel / max(d, 1e-6):.1f} wheel diameters away while it animates; " if swung_wheel else "") + f"quality {spin_quality[0]:.1f} and {spin_quality[1]:.1f}")
    body_element = parts.body.element if parts.body is not None else None
    leg_elements = {e for s in parts.legs for e in s.chain if body_element is None or body_element not in set(e.iter())}
    leg_moves = bool(animated & leg_elements)
    report.add("legs_pedal", "motion", 3, (0.4 if swung_part else 1.0) if leg_moves else 0, "the legs animate (pedalling)", "legs move" if leg_moves else "the legs do not move, or could not be found")
    leg_period = _period_of(motion, animated & leg_elements)
    wheel_period = min((p for p in (_period_of(motion, w.covers) for w in wheels) if p), default=None) if two else None
    if leg_moves and leg_period and wheel_period:
        octaves = abs(math.log2(leg_period / wheel_period))
        report.add("in_time", "motion", 2, 1 - _ramp(octaves, 1.0, 3.0), "legs and wheels keep time (cycle times within a factor of two)", f"legs {leg_period:g}s, wheels {wheel_period:g}s per cycle")
    else:
        report.add("in_time", "motion", 2, 0.4 if leg_moves and sum(spin_quality) else 0, "legs and wheels keep time", "a cycle time could not be read to compare them" if leg_moves else "the legs do not move")
    report.add("loops", "motion", 1, 1 if motion.infinite else 0.3, "animation that repeats forever", "repeats forever" if motion.infinite else "plays once")
    return report.checks + caps


def _unmeasured(reason: str) -> list[dict]:
    report = Report()
    for category, points in CATEGORY_POINTS.items():
        if category != "runs":
            report.add("measure_" + category, category, points, 0, "a measurable drawing", reason)
    return report.checks


def _all_failed(reason: str) -> list[dict]:
    report = Report()
    for index, (category, points) in enumerate(CATEGORY_POINTS.items()):
        report.add("measure_" + category, category, points, 0, "see prompt", reason if index == 0 else "not evaluated")
    return report.checks


def score(checks: list[dict]) -> int:
    """0-100: the points earned, then held under the lowest ceiling a logic failure set (`cap` entries)."""
    earned, available = sum(c["points"] for c in checks), sum(c["max"] for c in checks)
    raw = round(100 * earned / available) if available else 0
    return min([raw, *[c["cap"] for c in checks if c.get("cap") is not None]])


def passed(checks: list[dict]) -> bool:
    """Passing needs a decent score and an SVG that is safe and shows something; logic failures already cap the score."""
    return score(checks) >= PASS_SCORE and all(c["points"] * 2 >= c["max"] for c in checks if c["name"] in GATES and c["max"])


def categories(checks: list[dict]) -> dict:
    result = {name: [0.0, 0.0] for name in CATEGORIES}
    for check in checks:
        result[check["category"]][0] += check["points"]
        result[check["category"]][1] += check["max"]
    return {name: [round(a, 1), round(b, 1)] for name, (a, b) in result.items()}
