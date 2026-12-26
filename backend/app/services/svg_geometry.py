"""Geometry for model-drawn SVGs, in pure Python: where things end up, without a browser.

The gateway has no renderer, so this approximates what a browser would draw: the bounding box of every
shape after the transforms of its ancestors, taken at the first frame (animations are not played).
Paths use their control points, which overestimates curves slightly and is good enough to tell a drawing
that fits its canvas from one that is cut off.
"""
import math
import re
from dataclasses import dataclass, field

NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
PATH_TOKEN = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
# Elements that define things or describe the document instead of painting at their position.
NOT_PAINTED = {"defs", "clippath", "mask", "symbol", "pattern", "marker", "lineargradient", "radialgradient",
               "style", "title", "desc", "metadata", "filter", "use", "text"}
SHAPES = {"path", "circle", "ellipse", "rect", "line", "polygon", "polyline"}


def local(name: str) -> str:
    return name.rsplit("}", 1)[-1].lower()


def numbers(text: str) -> list[float]:
    return [float(value) for value in NUMBER.findall(text or "")]


def multiply(m, n):
    """m then n applied to a point (n first): the matrix of an element inside a parent."""
    a, b, c, d, e, f = m
    p, q, r, s, t, u = n
    return (a * p + c * q, b * p + d * q, a * r + c * s, b * r + d * s, a * t + c * u + e, b * t + d * u + f)


def invert(m):
    a, b, c, d, e, f = m
    det = a * d - b * c
    if abs(det) < 1e-12:
        return None
    return (d / det, -b / det, -c / det, a / det, (c * f - d * e) / det, (b * e - a * f) / det)


def apply(m, x, y):
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def parse_transform(text: str):
    """A transform attribute as one matrix; unknown functions are ignored."""
    result = IDENTITY
    for name, args in re.findall(r"([a-zA-Z]+)\s*\(([^)]*)\)", text or ""):
        v, name = numbers(args), name.lower()
        if name == "translate" and v:
            m = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)
        elif name == "scale" and v:
            m = (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)
        elif name == "rotate" and v:
            t = math.radians(v[0])
            m = (math.cos(t), math.sin(t), -math.sin(t), math.cos(t), 0, 0)
            if len(v) >= 3:
                m = multiply(multiply((1, 0, 0, 1, v[1], v[2]), m), (1, 0, 0, 1, -v[1], -v[2]))
        elif name == "matrix" and len(v) == 6:
            m = tuple(v)
        elif name == "skewx" and v:
            m = (1, 0, math.tan(math.radians(v[0])), 1, 0, 0)
        elif name == "skewy" and v:
            m = (1, math.tan(math.radians(v[0])), 0, 1, 0, 0)
        else:
            continue
        result = multiply(result, m)
    return result


def path_points(d: str) -> list[tuple[float, float]]:
    """End points and control points of a path, in the path's own coordinates."""
    tokens, points, i = PATH_TOKEN.findall(d or ""), [], 0
    x = y = start_x = start_y = 0.0
    command = ""
    arity = {"m": 2, "l": 2, "h": 1, "v": 1, "c": 6, "s": 4, "q": 4, "t": 2, "a": 7, "z": 0}
    while i < len(tokens):
        if tokens[i].isalpha():
            command, i = tokens[i], i + 1
            if command in "Zz":
                x, y = start_x, start_y
                continue
        if not command:
            break
        low, need = command.lower(), arity[command.lower()]
        if i + need > len(tokens) or any(t.isalpha() for t in tokens[i:i + need]):
            break
        v = [float(t) for t in tokens[i:i + need]]
        i += need
        rel = command.islower()
        ox, oy = (x, y) if rel else (0.0, 0.0)
        if low == "h":
            x = v[0] + (x if rel else 0)
        elif low == "v":
            y = v[0] + (y if rel else 0)
        elif low == "a":
            x, y = v[5] + ox, v[6] + oy
        else:
            for k in range(0, need - 2, 2):  # control points
                points.append((v[k] + ox, v[k + 1] + oy))
            x, y = v[need - 2] + ox, v[need - 1] + oy
        points.append((x, y))
        if low == "m":
            start_x, start_y = x, y
            command = "l" if rel else "L"  # extra pairs after a move are line-tos
    return points


def _shape_points(element, tag):
    a = element.attrib
    def f(name, default=0.0):
        return (numbers(a.get(name, ""))[:1] or [default])[0]
    if tag == "circle":
        cx, cy, r = f("cx"), f("cy"), f("r")
        return [(cx + r * math.cos(t), cy + r * math.sin(t)) for t in (k * math.pi / 12 for k in range(24))]
    if tag == "ellipse":
        cx, cy, rx, ry = f("cx"), f("cy"), f("rx"), f("ry")
        return [(cx + rx * math.cos(t), cy + ry * math.sin(t)) for t in (k * math.pi / 12 for k in range(24))]
    if tag == "rect":
        x, y, w, h = f("x"), f("y"), f("width"), f("height")
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    if tag == "line":
        return [(f("x1"), f("y1")), (f("x2"), f("y2"))]
    if tag in ("polygon", "polyline"):
        v = numbers(a.get("points", ""))
        return list(zip(v[0::2], v[1::2]))
    return path_points(a.get("d", ""))


@dataclass
class Box:
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def w(self): return self.x1 - self.x0
    @property
    def h(self): return self.y1 - self.y0
    @property
    def cx(self): return (self.x0 + self.x1) / 2
    @property
    def cy(self): return (self.y0 + self.y1) / 2
    @property
    def area(self): return max(0.0, self.w) * max(0.0, self.h)

    def union(self, other):
        return Box(min(self.x0, other.x0), min(self.y0, other.y0), max(self.x1, other.x1), max(self.y1, other.y1))

    def intersection(self, other):
        return Box(max(self.x0, other.x0), max(self.y0, other.y0), min(self.x1, other.x1), min(self.y1, other.y1))

    def grow(self, fraction):
        dx, dy = self.w * fraction, self.h * fraction
        return Box(self.x0 - dx, self.y0 - dy, self.x1 + dx, self.y1 + dy)

    def touches(self, other):
        i = self.intersection(other)
        return i.w >= 0 and i.h >= 0


@dataclass(eq=False)  # compared and hashed by identity: shapes are collected in sets
class Shape:
    element: object
    tag: str
    box: Box
    chain: list = field(default_factory=list)  # ancestors from the root down to the shape itself


@dataclass
class Drawing:
    root: object
    viewbox: Box
    shapes: list
    parents: dict
    matrices: dict  # element -> matrix from its own coordinates to the root's, own transform included

    def ids(self):
        found = {}
        for element in self.root.iter():
            value = element.attrib.get("id")
            if value:
                found.setdefault(value.strip().lower().replace("_", "-"), element)
        return found

    def box_of(self, element):
        """The union of every shape at or below an element, in root coordinates."""
        box = None
        for shape in self.shapes:
            if element in shape.chain:
                box = shape.box if box is None else box.union(shape.box)
        return box


def analyze(root) -> Drawing:
    numbers_in_view = numbers(root.attrib.get("viewBox", ""))
    if len(numbers_in_view) == 4 and numbers_in_view[2] > 0 and numbers_in_view[3] > 0:
        vx, vy, vw, vh = numbers_in_view
    else:
        vx, vy = 0.0, 0.0
        vw = (numbers(root.attrib.get("width", ""))[:1] or [400.0])[0]
        vh = (numbers(root.attrib.get("height", ""))[:1] or [300.0])[0]
    parents, matrices, shapes = {}, {root: IDENTITY}, []

    def walk(element, matrix, chain):
        for child in element:
            tag = local(child.tag)
            parents[child] = element
            if tag in NOT_PAINTED:
                continue
            m = multiply(matrix, parse_transform(child.attrib.get("transform", "")))
            matrices[child] = m
            if tag in SHAPES:
                pts = [apply(m, x, y) for x, y in _shape_points(child, tag)]
                if pts:
                    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
                    shapes.append(Shape(child, tag, Box(min(xs), min(ys), max(xs), max(ys)), chain + [child]))
            walk(child, m, chain + [child])

    walk(root, IDENTITY, [root])
    return Drawing(root, Box(vx, vy, vx + vw, vy + vh), shapes, parents, matrices)
