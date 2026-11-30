"""Small server-side SVG charts (no JS library, CSP friendly).

Each function returns plain numbers for the `charts.html` macros."""

from dataclasses import dataclass


@dataclass
class Point:
    label: str        # short axis label, e.g. "10/26"
    value: float      # what is plotted
    text: str = ""    # value shown above the bar / in the tooltip
    title: str = ""   # tooltip


def bars(points: list[Point], width: int = 640, height: int = 210, pad: int = 28) -> dict:
    data = points[-12:]
    if not data:
        return {"items": [], "width": width, "height": height}
    peak = max(p.value for p in data) or 1
    slot = (width - pad) / len(data)
    bw = min(42.0, slot * 0.62)
    items = []
    for i, p in enumerate(data):
        h = (height - pad - 20) * max(p.value, 0) / peak
        x = pad / 2 + i * slot + (slot - bw) / 2
        items.append({"x": round(x, 1), "y": round(height - pad - h, 1), "w": round(bw, 1), "h": round(max(h, 1.5), 1),
                      "cx": round(x + bw / 2, 1), "p": p, "last": i == len(data) - 1})
    return {"items": items, "width": width, "height": height, "base": height - pad}


def line(points: list[Point], width: int = 640, height: int = 210, pad: int = 28, zero: bool = False) -> dict:
    data = points[-12:]
    if not data:
        return {"items": [], "width": width, "height": height}
    vals = [p.value for p in data]
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or (hi or 1)
    lo = 0.0 if zero else max(0.0, lo - span * 0.25)
    hi = hi + span * 0.15
    step = (width - pad * 2) / max(1, len(data) - 1)
    items = []
    for i, p in enumerate(data):
        x = pad + (i * step if len(data) > 1 else (width - pad * 2) / 2)
        y = 16 + (height - pad - 16) * (1 - (p.value - lo) / ((hi - lo) or 1))
        items.append({"x": round(x, 1), "y": round(y, 1), "p": p, "last": i == len(data) - 1})
    path = " ".join(f"{'M' if i == 0 else 'L'}{it['x']},{it['y']}" for i, it in enumerate(items))
    area = f"{path} L{items[-1]['x']},{height - pad} L{items[0]['x']},{height - pad} Z"
    return {"items": items, "path": path, "area": area, "width": width, "height": height, "base": height - pad}


def donut(parts: list[tuple[str, float]], r: float = 54, stroke: float = 18) -> dict:
    """Ring segments: [(label, value)] -> dash arrays for SVG circles."""
    total = sum(v for _, v in parts) or 1
    c = 2 * 3.14159265 * r
    out, acc = [], 0.0
    for i, (label, v) in enumerate(parts):
        length = c * v / total
        out.append({"label": label, "value": v, "pct": v * 100 / total, "dash": f"{length:.2f} {c - length:.2f}",
                    "offset": f"{-acc:.2f}", "i": i})
        acc += length
    return {"parts": out, "r": r, "stroke": stroke, "size": (r + stroke) * 2, "c": r + stroke}
