"""Arpent — final logo kit (Parcelle). Usage: build.py OUT_DIR"""
import os, sys
sys.path.insert(0, os.path.dirname(__file__))
from letters import f, rrect, a, r, p, e, n, t, LETTERS
OUT = sys.argv[1]; os.makedirs(OUT, exist_ok=True)
ORANGE, INK, WHITE = "#F0612D", "#1F1F1F", "#FFFFFF"

def tile(x0=24, y0=24, x1=232, y1=232, rc=28, r_in=100, r_out=128):
    """Parcel tile; a quarter-annulus groove swung from the bottom-left corner (the borne)."""
    sq = (f"M{x0} {y1-r_out}V{y0+rc}A{rc} {rc} 0 0 1 {x0+rc} {y0}H{x1-rc}A{rc} {rc} 0 0 1 {x1} {y0+rc}"
          f"V{y1-rc}A{rc} {rc} 0 0 1 {x1-rc} {y1}H{x0+r_out}A{r_out} {r_out} 0 0 0 {x0} {y1-r_out}Z")
    q = f"M{x0} {y1}V{y1-r_in}A{r_in} {r_in} 0 0 1 {x0+r_in} {y1}Z"
    return sq + q

SYMBOL = tile()                                 # master
SMALL = tile(16, 16, 240, 240, 40, 92, 136)    # 16–32 px cut: bigger, wider groove, softer corners
REVERSED = tile(24, 24, 232, 232, 28, 98, 130)  # white-on-dark: groove opened 4 units (irradiation)

def word():
    x = 0; parts = []
    for fn, gap in LETTERS:
        x += gap; d, w = fn(x); parts.append(d); x += w
    return "".join(parts), x
WORD, WW = word()   # letters span y 40..232 (t ascender to p descender), baseline 184

def svg(w, h, body, title="Arpent"):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {f(w)} {f(h)}" width="{f(w)}" height="{f(h)}" '
            f'role="img" aria-labelledby="title"><title id="title">{title}</title>{body}</svg>\n')
def P(d, fill, gid): return f'<g id="{gid}"><path fill="{fill}" fill-rule="evenodd" d="{d}"/></g>'
def place(inner, tx, ty, k): return f'<g transform="translate({f(tx)} {f(ty)}) scale({f(k)})">{inner}</g>'

def write(name, s): open(os.path.join(OUT, name), "w").write(s)

# symbol masters (256 canvas)
for tag, fill in (("color", ORANGE), ("black", "#000000"), ("white", WHITE)):
    write(f"arpent-symbol-{tag}.svg", svg(256, 256, P(REVERSED if tag == "white" else SYMBOL, fill, "symbol"), "Arpent"))
write("arpent-symbol-small.svg", svg(256, 256, P(SMALL, ORANGE, "symbol"), "Arpent"))

# horizontal lockup: tile 208 units -> height H, vertically centred on the x-height (y=128)
H = 160; K = H / 208; GAP = 44
sym_x = -24 * K; sym_y = 128 - H / 2 - 24 * K
word_x = H + GAP
def horizontal(sym_fill, word_fill, sym_d=SYMBOL):
    body = place(P(sym_d, sym_fill, "symbol"), sym_x, sym_y, K) + place(P(WORD, word_fill, "wordmark"), word_x, 0, 1)
    # crop: top = min(symbol top 48, t top 40) ; bottom = p descender 232
    return svg(word_x + WW, 256, body)
for tag, sf, wf, sd in (("color", ORANGE, INK, SYMBOL), ("color-dark", ORANGE, WHITE, SYMBOL),
                        ("black", "#000000", "#000000", SYMBOL), ("white", WHITE, WHITE, REVERSED)):
    write(f"arpent-horizontal-{tag}.svg", horizontal(sf, wf, sd))

# stacked lockup: symbol 208 tall centred above the wordmark
SH = 208; SK = SH / 208; sgap = 40
canvas_w = WW
st_sym_x = (canvas_w - SH) / 2 - 24 * SK
def stacked(sym_fill, word_fill, sym_d=SYMBOL):
    word_y = SH + sgap - 40         # wordmark t-top (y=40) sits sgap below the symbol
    body = place(P(sym_d, sym_fill, "symbol"), st_sym_x, -24 * SK, SK) + place(P(WORD, word_fill, "wordmark"), 0, word_y, 1)
    return svg(canvas_w, word_y + 232, body)
for tag, sf, wf, sd in (("color", ORANGE, INK, SYMBOL), ("color-dark", ORANGE, WHITE, SYMBOL),
                        ("black", "#000000", "#000000", SYMBOL), ("white", WHITE, WHITE, REVERSED)):
    write(f"arpent-stacked-{tag}.svg", stacked(sf, wf, sd))

# wordmark alone (cropped to letters 40..232)
for tag, fill in (("color", INK), ("black", "#000000"), ("white", WHITE)):
    write(f"arpent-wordmark-{tag}.svg", svg(WW, 192, place(P(WORD, fill, "wordmark"), 0, -40, 1)))
print("ok", WW)
