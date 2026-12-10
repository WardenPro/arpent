"""Arpent logo concepts generator: writes SVGs (black) into OUT."""
import math


def f(v):
    return ("%.2f" % v).rstrip("0").rstrip(".")


B, X, D = 184, 72, 232     # baseline, x-height top, descender
R, W = 56, 24              # bowl outer radius, stem width
CY = 128

def rrect(x0, y0, x1, y1, r):
    return (f"M{f(x0+r)} {f(y0)}H{f(x1-r)}A{r} {r} 0 0 1 {f(x1)} {f(y0+r)}V{f(y1-r)}"
            f"A{r} {r} 0 0 1 {f(x1-r)} {f(y1)}H{f(x0+r)}A{r} {r} 0 0 1 {f(x0)} {f(y1-r)}"
            f"V{f(y0+r)}A{r} {r} 0 0 1 {f(x0+r)} {f(y0)}Z")

def edge(dy):  # half-width of bowl at vertical offset dy
    return math.sqrt(R*R - dy*dy)

# --- letters (x0 = left edge); counters are small "parcels" (square, r=6) ---
CR = 6
def a(x0):
    cx = x0 + R; sx = cx + 32; yi = edge(32)
    out = (f"M{f(cx+R)} {X}V{B}H{f(sx)}V{f(CY+yi)}A{R} {R} 0 1 1 {f(sx)} {f(CY-yi)}V{X}Z")
    return out + rrect(cx-32, 96, cx+32, 160, CR), 2*R
def p(x0):
    cx = x0 + R; sx = cx - 32; yi = edge(32)
    out = (f"M{f(x0)} {X}H{f(sx)}V{f(CY-yi)}A{R} {R} 0 1 1 {f(sx)} {f(CY+yi)}V{D}H{f(x0)}Z")
    return out + rrect(cx-32, 96, cx+32, 160, CR), 2*R
def e(x0):
    cx = x0 + R
    p1 = (cx+edge(12), 140); p2 = (cx+edge(32), 160)
    out = (f"M{f(p1[0])} {f(p1[1])}A{R} {R} 0 1 0 {f(p2[0])} {f(p2[1])}"
           f"H{f(cx-32+CR)}A{CR} {CR} 0 0 1 {f(cx-32)} {f(160-CR)}V140Z")
    return out + rrect(cx-32, 96, cx+32, 120, CR), 2*R
def n(x0):
    cx = x0 + R
    d = (f"M{x0} {B}V{X}H{f(cx)}A{R} {R} 0 0 1 {f(cx+R)} {CY}V{B}H{f(cx+32)}"
         f"V{96+CR}A{CR} {CR} 0 0 0 {f(cx+32-CR)} 96H{f(x0+W)}V{B}Z")
    return d, 2*R
def r(x0):
    d = f"M{x0} {B}V{X}H{x0+40}A24 24 0 0 1 {x0+64} 96H{x0+W}V{B}Z"
    return d, 64
def t(x0):
    d = (f"M{x0+16} 40H{x0+40}V{X}H{x0+64}V92H{x0+40}V{B}H{x0+16}V92H{x0}V{X}H{x0+16}Z")
    return d, 64

LETTERS = [(a, 0), (r, 22), (p, 8), (e, 16), (n, 16), (t, 12)]
def wordmark(dx=0, dy=0, scale=1.0):
    x = 0; parts = []
    for fn, gap in LETTERS:
        x += gap; d, w = fn(x); parts.append(d); x += w
    return parts, x

def svg(vb_w, vb_h, body, title):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vb_w} {vb_h}" width="{vb_w}" height="{vb_h}" role="img">'
            f'<title>{title}</title>{body}</svg>\n')

def path(d, fill="#111111", t=""):
    return f'<path fill="{fill}" fill-rule="evenodd"{t} d="{d}"/>'

