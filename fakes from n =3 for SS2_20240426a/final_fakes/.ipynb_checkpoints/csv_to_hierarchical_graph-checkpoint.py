#!/usr/bin/env python3
"""
Plot a Neo4j "n, r, m" table export (CSV) as a left-to-right hierarchical graph.

  * Nodes with NO incoming edges (e.g. merging units) are placed in the left-most column.
  * Every other node goes one column to the right of its furthest predecessor
    (longest-path layering), so all edges point left -> right.
  * Edges that skip columns are routed through invisible waypoints so they bend
    around nodes instead of cutting straight through them.
  * Node order inside each column is optimised to reduce edge crossings.
  * Node details (name, IP, MAC address, ...) are drawn inside the circles.

SVG output needs only the Python standard library; the PNG needs cairosvg (or Inkscape).

Usage:
    python csv_to_hierarchical_graph.py input.csv
    python csv_to_hierarchical_graph.py input.csv -o graph.svg --xgap 240 --ygap 120
    python csv_to_hierarchical_graph.py input.csv --scale 4      # high-resolution PNG

A PNG is saved next to the SVG automatically (needs:  pip install cairosvg).
"""
import argparse
import csv
import math
import re
from collections import defaultdict, deque
from html import escape

# --------------------------------------------------------------------------- #
# Styling (edit freely)
# --------------------------------------------------------------------------- #
NODE_COLOURS = {                     # label -> (fill, text colour)
    "IED":         ("#76da92", "#1a1b1d"),
    "AccessPoint": ("#ffc721", "#1a1b1d"),
    "Gateway":     ("#a243b6", "#ffffff"),
    "MAC":         ("#b1bc71", "#1a1b1d"),
}
FALLBACK_COLOURS = [("#57c7e3", "#1a1b1d"), ("#f16667", "#ffffff"), ("#d9c8ae", "#1a1b1d"),
                    ("#8dcc93", "#1a1b1d"), ("#ecb5c9", "#1a1b1d"), ("#4c8eda", "#ffffff")]


def edge_colour(rel_type):
    """Colour per relationship type (same scheme as the Neo4j Browser export)."""
    if rel_type.endswith("_SMV"):
        return "#DA7194"
    if "SMV" in rel_type and "GOOSE" in rel_type:
        return "#1f1ff8"
    return "#7A808C"


R = 34            # node radius
EDGE_W = 3        # edge stroke width
ARROW = 13        # arrowhead length
LABEL_FS = 9.5    # edge label font size (shrinks if the edge is short)

# --------------------------------------------------------------------------- #
# CSV parsing
# --------------------------------------------------------------------------- #
NODE_RE = re.compile(r"^\(\s*((?::\w+)+)\s*(?:\{(.*)\})?\s*\)$", re.S)
REL_RE = re.compile(r"^\[\s*:(\w+)\s*(?:\{.*\})?\s*\]$", re.S)
PROP_RE = re.compile(r"(\w+)\s*:\s*((?:[^,(]|\([^)]*\))+)")


def parse_node(text):
    m = NODE_RE.match(text.strip())
    if not m:
        raise ValueError(f"Cannot parse node: {text!r}")
    labels = [l for l in m.group(1).split(":") if l]
    props = {k: v.strip().strip('"\'') for k, v in PROP_RE.findall(m.group(2) or "")}
    return labels[0], props


def parse_rel(text):
    m = REL_RE.match(text.strip())
    return m.group(1) if m else text.strip("[]: ")


def node_key(label, props):
    # Same label + same properties = same node (matches how Neo4j exported them)
    return label + "|" + "|".join(f"{k}={v}" for k, v in sorted(props.items()))


def read_graph(path):
    nodes, edges = {}, []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        cols = [c.strip() for c in reader.fieldnames]
        n_col, r_col, m_col = cols[0], cols[1], cols[2]
        for row in reader:
            row = {k.strip(): v for k, v in row.items()}
            if not row.get(n_col) or not row.get(m_col):
                continue
            a = parse_node(row[n_col]); b = parse_node(row[m_col])
            ka, kb = node_key(*a), node_key(*b)
            nodes[ka], nodes[kb] = a, b
            e = (ka, kb, parse_rel(row[r_col]))
            if e not in edges:
                edges.append(e)
    return nodes, edges

# --------------------------------------------------------------------------- #
# Node captions
# --------------------------------------------------------------------------- #
def split_token(tok, width):
    """Break a long token at CamelCase / '-' / '.' / '_' boundaries, else hard-cut."""
    if len(tok) <= width:
        return [tok]
    parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+\d*(?![a-z])|\d+|[^A-Za-z\d]", tok)
    if "".join(parts) != tok:
        parts = list(tok)
    lines, cur = [], ""
    for p in parts:
        if cur and len(cur) + len(p) > width:
            lines.append(cur); cur = p
        else:
            cur += p
    if cur:
        lines.append(cur)
    out = []
    for l in lines:
        out += [l[i:i + width] for i in range(0, len(l), width)]
    return out


def caption(label, props, width=11):
    """Return list of (text, bold) lines to draw inside the node."""
    ip = props.get("ip")
    primary = (props.get("apName") or props.get("name") or props.get("address")
               or ip or next(iter(props.values()), label))
    if primary == ip:                          # e.g. Gateway: show the label, then the IP
        primary = label
    lines = [(l, False) for w in primary.split() for l in split_token(w, width)]
    if ip and ip not in primary:
        lines.append((ip, True))
    elif ip:
        lines.append((ip, True)) if primary == label else None
    # anything else that is useful and not yet shown
    shown = " ".join(t for t, _ in lines)
    for k, v in props.items():
        if k not in ("name", "apName", "ip", "address") and v not in shown and v not in primary:
            lines += [(l, False) for l in split_token(v, width)]
    return lines

# --------------------------------------------------------------------------- #
# Hierarchical (Sugiyama-style) layout
# --------------------------------------------------------------------------- #
def remove_cycles(nodes, edges):
    """Reverse back-edges found by DFS so the graph becomes acyclic."""
    succ = defaultdict(list)
    for a, b, _ in edges:
        succ[a].append(b)
    indeg = defaultdict(int)
    for a, b, _ in edges:
        indeg[b] += 1
    # start from nodes with no incoming edges (e.g. merging units), so a cycle is cut
    # where it closes, not at whichever node happens to come first in the CSV
    starts = [n for n in nodes if indeg[n] == 0] + [n for n in nodes if indeg[n] > 0]
    state, back = {}, set()
    for start in starts:
        if start in state:
            continue
        stack = [(start, iter(succ[start]))]
        state[start] = 1
        while stack:
            v, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                state[v] = 2; stack.pop()
            elif state.get(nxt) == 1:
                back.add((v, nxt))
            elif nxt not in state:
                state[nxt] = 1; stack.append((nxt, iter(succ[nxt])))
    return [(b, a, t, True) if (a, b) in back else (a, b, t, False) for a, b, t in edges]


def assign_layers(nodes, dag_edges):
    indeg = {n: 0 for n in nodes}
    succ = defaultdict(list)
    for a, b, *_ in dag_edges:
        if a != b:
            succ[a].append(b); indeg[b] += 1
    layer = {n: 0 for n in nodes}
    q = deque(n for n in nodes if indeg[n] == 0)    # sources -> left-most column
    while q:
        v = q.popleft()
        for w in succ[v]:
            layer[w] = max(layer[w], layer[v] + 1)
            indeg[w] -= 1
            if indeg[w] == 0:
                q.append(w)
    return layer


def build_chains(dag_edges, layer):
    """Split edges spanning >1 layer into chains through dummy nodes."""
    chains, dummies = [], {}
    for i, (a, b, t, rev) in enumerate(dag_edges):
        path = [a]
        for L in range(layer[a] + 1, layer[b]):
            d = f"__dummy_{i}_{L}"
            dummies[d] = L; path.append(d)
        path.append(b)
        chains.append((path, t, rev))
    return chains, dummies


def count_crossings(order, seg_by_layer):
    total = 0
    for L, segs in seg_by_layer.items():
        pos_a, pos_b = order[L], order[L + 1]
        s = sorted((pos_a[u], pos_b[v]) for u, v in segs)
        for i in range(len(s)):
            for j in range(i + 1, len(s)):
                if s[i][0] < s[j][0] and s[i][1] > s[j][1]:
                    total += 1
    return total


def order_layers(all_layer, chains, sweeps=30):
    n_layers = max(all_layer.values()) + 1
    up, down = defaultdict(list), defaultdict(list)
    seg_by_layer = defaultdict(list)
    for path, *_ in chains:
        for u, v in zip(path, path[1:]):
            down[u].append(v); up[v].append(u)
            seg_by_layer[all_layer[u]].append((u, v))
    layers = [[] for _ in range(n_layers)]
    # initial order: DFS from sources keeps connected things together
    seen = set()
    def dfs(v):
        stack = [v]
        while stack:
            x = stack.pop()
            if x in seen:
                continue
            seen.add(x); layers[all_layer[x]].append(x)
            stack.extend(reversed(down[x]))
    for v in sorted(all_layer, key=lambda n: (all_layer[n], n)):
        if all_layer[v] == 0:
            dfs(v)
    for v in all_layer:
        if v not in seen:
            dfs(v)

    def as_pos(ls):
        return [{v: i for i, v in enumerate(l)} for l in ls]

    best = [l[:] for l in layers]
    best_c = count_crossings(as_pos(best), seg_by_layer)
    for it in range(sweeps):
        rng = range(1, n_layers) if it % 2 == 0 else range(n_layers - 2, -1, -1)
        nbrs = up if it % 2 == 0 else down
        for L in rng:
            ref = {v: i for i, v in enumerate(layers[L - 1 if it % 2 == 0 else L + 1])}
            cur = {v: i for i, v in enumerate(layers[L])}
            def bary(v):
                ps = [ref[u] for u in nbrs[v] if u in ref]
                return sum(ps) / len(ps) if ps else cur[v]
            layers[L].sort(key=lambda v: (bary(v), cur[v]))
        transpose(layers, seg_by_layer, as_pos)
        c = count_crossings(as_pos(layers), seg_by_layer)
        if c < best_c:
            best, best_c = [l[:] for l in layers], c
    return best, up, down, best_c


def transpose(layers, seg_by_layer, as_pos):
    """Swap neighbouring nodes in a column whenever that removes crossings."""
    def local(L):
        sub = {k: v for k, v in seg_by_layer.items() if k in (L - 1, L)}
        return count_crossings(as_pos(layers), sub)
    improved = True
    while improved:
        improved = False
        for L, l in enumerate(layers):
            for i in range(len(l) - 1):
                before = local(L)
                l[i], l[i + 1] = l[i + 1], l[i]
                if local(L) < before:
                    improved = True
                else:
                    l[i], l[i + 1] = l[i + 1], l[i]


def assign_y(layers, up, down, is_dummy, ygap, iters=40, max_gap=None):
    """Place nodes near the average height of their neighbours, keeping order and spacing."""
    y = {}
    for l in layers:
        for i, v in enumerate(l):
            y[v] = i * ygap
    def sep(a, b):
        return ygap if not (is_dummy(a) or is_dummy(b)) else (ygap * 0.55 if is_dummy(a) != is_dummy(b) else ygap * 0.3)
    for it in range(iters):
        for l in layers:
            want = {}
            for v in l:
                nb = up[v] + down[v]
                want[v] = sum(y[u] for u in nb) / len(nb) if nb else y[v]
                if is_dummy(v):          # keep long edges straight
                    want[v] = sum(y[u] for u in nb) / len(nb)
            # push apart while keeping order (forward then backward pass, then centre)
            pos = [want[v] for v in l]
            for i in range(1, len(l)):
                pos[i] = max(pos[i], pos[i - 1] + sep(l[i - 1], l[i]))
            for i in range(len(l) - 2, -1, -1):
                pos[i] = min(pos[i], pos[i + 1] - sep(l[i], l[i + 1]))
            for i in range(1, len(l)):
                pos[i] = max(pos[i], pos[i - 1] + sep(l[i - 1], l[i]))
            if max_gap:                  # close big empty gaps inside the column
                for i in range(1, len(l)):
                    pos[i] = min(pos[i], pos[i - 1] + max(max_gap * ygap, sep(l[i - 1], l[i])))
            for v, p in zip(l, pos):
                y[v] = p
    return y


# --------------------------------------------------------------------------- #
# SVG drawing
# --------------------------------------------------------------------------- #
def smooth_path(pts):
    """Catmull-Rom spline through pts as an SVG path."""
    if len(pts) == 2:
        (x1, y1), (x2, y2) = pts
        return f"M{x1:.1f},{y1:.1f} L{x2:.1f},{y2:.1f}"
    d = f"M{pts[0][0]:.1f},{pts[0][1]:.1f}"
    for i in range(len(pts) - 1):
        p0 = pts[i - 1] if i > 0 else pts[i]
        p1, p2 = pts[i], pts[i + 1]
        p3 = pts[i + 2] if i + 2 < len(pts) else p2
        c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
        d += f" C{c1[0]:.1f},{c1[1]:.1f} {c2[0]:.1f},{c2[1]:.1f} {p2[0]:.1f},{p2[1]:.1f}"
    return d


def frange(a, b, step):
    v = a
    while v <= b:
        yield v
        v += step


def sample_path(pts, step=8):
    """Points along the same Catmull-Rom curve smooth_path() draws."""
    out = []
    for i in range(len(pts) - 1):
        p0 = pts[i - 1] if i > 0 else pts[i]
        p1, p2 = pts[i], pts[i + 1]
        p3 = pts[i + 2] if i + 2 < len(pts) else p2
        c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
        n = max(2, int(math.dist(p1, p2) / step))
        for k in range(n + 1):
            t = k / n; u = 1 - t
            out.append((u**3 * p1[0] + 3*u*u*t * c1[0] + 3*u*t*t * c2[0] + t**3 * p2[0],
                        u**3 * p1[1] + 3*u*u*t * c1[1] + 3*u*t*t * c2[1] + t**3 * p2[1]))
    return out


LEGEND_FS = 14   # legend table font size
ROW_H = round(LEGEND_FS * 2)


def legend_size(label_col):
    rows = len(label_col) + 3                    # header + one row per label + nodes total + relationships
    longest = max([len(l) for l in label_col] + [13])
    return 40 + 0.62 * LEGEND_FS * (longest + 6), rows * ROW_H + 8, rows


def find_empty_spot(obstacles, bounds, w, h, pad=14, step=10):
    """Top-left corner of a free w x h box inside bounds, as far from the drawing as possible."""
    minx, miny, maxx, maxy = bounds
    cell = 20
    grid = defaultdict(list)
    for x, y, r in obstacles:
        grid[(int(x // cell), int(y // cell))].append((x, y, r))

    def clearance(x0, y0, limit):
        # distance from the box to the closest obstacle (capped at limit)
        best = limit
        cx0, cy0 = int((x0 - limit) // cell) - 1, int((y0 - limit) // cell) - 1
        cx1, cy1 = int((x0 + w + limit) // cell) + 1, int((y0 + h + limit) // cell) + 1
        for gx in range(cx0, cx1 + 1):
            for gy in range(cy0, cy1 + 1):
                for x, y, r in grid.get((gx, gy), ()):
                    dx = max(x0 - x, 0, x - (x0 + w)); dy = max(y0 - y, 0, y - (y0 + h))
                    d = math.hypot(dx, dy) - r
                    if d < best:
                        best = d
                        if best < pad:
                            return best
        return best

    best, best_score = None, None
    y0 = miny + 10
    while y0 + h <= maxy - 5:
        x0 = minx + 10
        while x0 + w <= maxx - 10:
            # the picture border counts as an obstacle too, so the table is centred in its gap
            border = min(x0 - minx, maxx - (x0 + w), y0 - miny, maxy - (y0 + h)) + 25
            c = min(clearance(x0, y0, 200), border)
            if c >= pad:
                # prefer the most open area (the centre of the biggest gap), then the right-hand side
                score = (round(c / 5), x0)
                if best_score is None or score > best_score:
                    best, best_score = (x0, y0), score
            x0 += step
        y0 += step
    return best


def legend_table(spot, w, label_col, counts, n_rels):
    x0, y0 = spot
    rows = [("Node type", "Count", None, "head")]
    rows += [(lab, str(counts[lab]), fill, "row") for lab, (fill, _) in label_col.items()]
    rows += [("Total nodes", str(sum(counts.values())), None, "total"),
             ("Relationships", str(n_rels), None, "total")]
    h = len(rows) * ROW_H + 8
    g = [f'<g font-size="{LEGEND_FS}" fill="#1a1b1d">',
         f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{w:.1f}" height="{h:.1f}" rx="6" '
         f'fill="#ffffff" stroke="#c9ccd3" stroke-width="1.2"/>']
    y = y0 + 4
    for i, (name, cnt, fill, kind) in enumerate(rows):
        cy = y + ROW_H / 2
        if kind == "head":
            g.append(f'<rect x="{x0 + 1:.1f}" y="{y0 + 1:.1f}" width="{w - 2:.1f}" height="{ROW_H + 3:.1f}" rx="5" fill="#f1f2f5"/>')
        if kind == "total" and rows[i - 1][3] != "total":
            g.append(f'<line x1="{x0 + 8:.1f}" y1="{y:.1f}" x2="{x0 + w - 8:.1f}" y2="{y:.1f}" stroke="#c9ccd3"/>')
        bold = ' font-weight="700"' if kind in ("head", "total") else ""
        tx = x0 + 38 if fill else x0 + 12
        if fill:
            g.append(f'<circle cx="{x0 + 21:.1f}" cy="{cy:.1f}" r="8" fill="{fill}"/>')
        g.append(f'<text x="{tx:.1f}" y="{cy:.1f}" dy="0.35em"{bold}>{escape(name)}</text>')
        g.append(f'<text x="{x0 + w - 12:.1f}" y="{cy:.1f}" dy="0.35em" text-anchor="end"{bold}>{cnt}</text>')
        y += ROW_H
    g.append("</g>")
    return "".join(g)


def render(nodes, chains, pos, xgap, title=None):
    out, labels, placed = [], [], []
    obstacles = []                               # (x, y, radius) blobs the legend must avoid
    label_col = {}
    fallback = iter(FALLBACK_COLOURS * 10)
    for lab, _ in nodes.values():
        if lab not in label_col:
            label_col[lab] = NODE_COLOURS.get(lab) or next(fallback)

    for path, rtype, rev in chains:
        if rev:                                  # draw reversed back-edges in original direction
            path = path[::-1]
        pts = [pos[v] for v in path]
        # trim at the circles
        (x1, y1), (x2, y2) = pts[0], pts[1]
        L = math.dist(pts[0], pts[1]); ux, uy = (x2 - x1) / L, (y2 - y1) / L
        start = (x1 + ux * R, y1 + uy * R)
        (x1, y1), (x2, y2) = pts[-2], pts[-1]
        L = math.dist(pts[-2], pts[-1]); ux, uy = (x2 - x1) / L, (y2 - y1) / L
        tip = (x2 - ux * (R + 1), y2 - uy * (R + 1))
        base = (tip[0] - ux * ARROW, tip[1] - uy * ARROW)
        line_end = (base[0] + ux * 2, base[1] + uy * 2)
        route = [start] + pts[1:-1] + [line_end]
        c = edge_colour(rtype)
        out.append(f'<path d="{smooth_path(route)}" fill="none" stroke="{c}" stroke-width="{EDGE_W}"/>')
        obstacles += [(x, y, 6) for x, y in sample_path(route + [tip])]
        px, py = -uy * 6, ux * 6
        out.append(f'<polygon points="{tip[0]:.1f},{tip[1]:.1f} {base[0]+px:.1f},{base[1]+py:.1f} '
                   f'{base[0]-px:.1f},{base[1]-py:.1f}" fill="{c}"/>')
        # label on the first segment (always between a real node and its neighbour column)
        a, b = route[0], route[1] if len(route) > 2 else route[-1]
        seg = math.dist(a, b)
        # slide the label along its edge until it doesn't sit on top of another label
        best_t, best_d = 0.5, -1
        for t in (0.5, 0.38, 0.62, 0.3, 0.7, 0.24, 0.76):
            cx, cy = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
            d = min((math.dist((cx, cy), q) for q in placed), default=1e9)
            if d > best_d:
                best_t, best_d = t, d
            if d > 55:
                best_t = t
                break
        mx, my = a[0] + (b[0] - a[0]) * best_t, a[1] + (b[1] - a[1]) * best_t
        placed.append((mx, my))
        ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        if ang > 90: ang -= 180
        if ang < -90: ang += 180
        fs = LABEL_FS
        w = 0.6 * fs * len(rtype)
        if w > seg - 8:
            fs = max(6.5, fs * (seg - 8) / w)
        half = 0.3 * fs * len(rtype); ra = math.radians(ang)
        lx, ly = mx + 5 * math.sin(ra), my - 5 * math.cos(ra)        # label sits just above its edge
        obstacles += [(lx + d * math.cos(ra), ly + d * math.sin(ra), 7) for d in frange(-half, half, 6)]
        common = (f'x="{mx:.1f}" y="{my:.1f}" dy="-5" transform="rotate({ang:.1f},{mx:.1f},{my:.1f})" '
                  f'text-anchor="middle" font-size="{fs:.1f}" font-weight="600"')
        # white halo drawn as a separate copy underneath (works in browsers AND PNG converters)
        labels.append(f'<text {common} fill="#ffffff" stroke="#ffffff" stroke-width="3" '
                      f'stroke-linejoin="round">{escape(rtype)}</text>'
                      f'<text {common} fill="#4B5060">{escape(rtype)}</text>')

    out += labels                                # edge labels above all edges (white halo)
    for key, (lab, props) in nodes.items():
        x, y = pos[key]
        fill, tc = label_col[lab]
        lines = caption(lab, props)
        longest = max(len(t) for t, _ in lines)
        fs = min(10.0, (2 * R - 12) / (0.6 * longest), (2 * R - 14) / (1.2 * len(lines)))
        fs = max(fs, 6.5); lh = fs * 1.2
        tip = escape(", ".join(f"{k}: {v}" for k, v in props.items()))
        obstacles.append((x, y, R + 4))
        out.append(f'<g><title>{escape(lab)} {{{tip}}}</title>'
                   f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{R}" fill="{fill}" stroke="#ffffff" stroke-width="2"/>')
        y0 = y - (len(lines) - 1) * lh / 2
        for i, (t, bold) in enumerate(lines):
            fw = ' font-weight="700"' if bold else ""
            out.append(f'<text x="{x:.1f}" y="{y0 + i * lh:.1f}" dy="0.35em" text-anchor="middle" '
                       f'font-size="{fs:.1f}"{fw} fill="{tc}">{escape(t)}</text>')
        out.append("</g>")

    xs = [p[0] for p in pos.values()]; ys = [p[1] for p in pos.values()]
    minx, maxx, miny, maxy = min(xs) - R - 30, max(xs) + R + 30, min(ys) - R - 30, max(ys) + R + 30
    if title:
        out.append(f'<text x="{minx + 10:.1f}" y="{miny + 5:.1f}" font-size="16" font-weight="700" fill="#1a1b1d">{escape(title)}</text>')
        miny -= 30
    # legend table with counts, placed in the biggest empty area of the drawing
    counts = defaultdict(int)
    for lab, _ in nodes.values():
        counts[lab] += 1
    n_rels = len(chains)
    tw, th, rows = legend_size(label_col)
    spot = find_empty_spot(obstacles, (minx, miny, maxx, maxy), tw, th)
    if spot is None:                             # no room anywhere: add a strip below the graph
        spot = (minx + 10, maxy)
        maxy += th + 20
    out.append(legend_table(spot, tw, label_col, counts, n_rels))
    W, H = maxx - minx, maxy - miny
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{minx:.0f} {miny:.0f} {W:.0f} {H:.0f}" '
            f'width="{W:.0f}" height="{H:.0f}" font-family="\'Open Sans\', Arial, sans-serif">'
            f'<rect x="{minx:.0f}" y="{miny:.0f}" width="{W:.0f}" height="{H:.0f}" fill="#ffffff"/>'
            + "".join(out) + "</svg>")

# --------------------------------------------------------------------------- #
def save_png(svg_path, png_path, scale):
    """Convert the SVG to PNG with whichever converter is available."""
    import shutil, subprocess
    try:
        import cairosvg
        cairosvg.svg2png(url=svg_path, write_to=png_path, scale=scale, background_color="white")
        return "cairosvg"
    except ImportError:
        pass
    if shutil.which("inkscape"):
        subprocess.run(["inkscape", svg_path, "--export-type=png", f"--export-filename={png_path}",
                        f"--export-dpi={96 * scale:.0f}", "--export-background=white"], check=True,
                       capture_output=True)
        return "Inkscape"
    if shutil.which("rsvg-convert"):
        subprocess.run(["rsvg-convert", "-z", str(scale), "-b", "white", "-o", png_path, svg_path], check=True)
        return "rsvg-convert"
    return None


def main():
    ap = argparse.ArgumentParser(description="Left-to-right hierarchical graph from a Neo4j n,r,m CSV export.")
    ap.add_argument("csv", help="input CSV (columns: n, r, m)")
    ap.add_argument("-o", "--output", help="output SVG (default: <csv name>.svg)")
    ap.add_argument("--xgap", type=float, default=210, help="horizontal distance between columns (px)")
    ap.add_argument("--ygap", type=float, default=80, help="vertical distance between nodes in a column (px)")
    ap.add_argument("--title", help="optional title drawn at the top-left")
    ap.add_argument("--max-gap", type=float, default=2.0,
                    help="largest gap between two nodes of a column, in units of --ygap (smaller = shorter figure)")
    ap.add_argument("--no-compact", action="store_true", help="keep the old, taller layout")
    ap.add_argument("--no-png", action="store_true", help="only write the SVG, skip the PNG")
    ap.add_argument("--scale", type=float, default=2.0,
                    help="PNG resolution multiplier (2 = sharp on screen, 3-4 for print/papers)")
    args = ap.parse_args()

    nodes, edges = read_graph(args.csv)
    dag = remove_cycles(nodes, edges)
    layer = assign_layers(nodes, dag)
    chains, dummies = build_chains(dag, layer)
    all_layer = {**layer, **dummies}
    layers, up, down, crossings = order_layers(all_layer, chains)
    y = assign_y(layers, up, down, lambda v: v in dummies, args.ygap,
                 max_gap=None if args.no_compact else args.max_gap)
    y0 = min(y.values())
    pos = {v: (all_layer[v] * args.xgap, y[v] - y0) for v in all_layer}

    svg = render(nodes, chains, pos, args.xgap, args.title)
    out = args.output or re.sub(r"\.csv$", "", args.csv, flags=re.I) + ".svg"
    with open(out, "w", encoding="utf-8") as f:
        f.write(svg)

    sources = [nodes[n][1].get("name", n) for n in nodes if layer[n] == 0]
    print(f"{len(nodes)} nodes, {len(edges)} edges, {max(layer.values()) + 1} columns, "
          f"{crossings} crossings, {sum(r for *_, r in dag)} cycle edges reversed")
    print("Left-most column (no incoming edges):", ", ".join(sources))
    print("Saved:", out)

    if not args.no_png:
        png = re.sub(r"\.svg$", "", out, flags=re.I) + ".png"
        tool = save_png(out, png, args.scale)
        if tool:
            print(f"Saved: {png}  (via {tool}, scale {args.scale:g}x)")
        else:
            print("PNG not created: install a converter with  pip install cairosvg  "
                  "(or install Inkscape) and run again.")


if __name__ == "__main__":
    main()
