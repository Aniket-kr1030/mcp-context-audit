#!/usr/bin/env python3
"""mcp-context-audit launch film v5. Explainer cut: wordmark hook first,
what it does and how it works, no numeric stats anywhere.
Programmatic Pillow renderer (seek t), one morphing card, Apple product
film style. Narrator inset composited later from v4 footage (same
character); calm female narration + sparse piano mixed in numpy.
"""
import math, os, subprocess, sys, wave
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.path.expanduser("~/workspace/custom-skills/apple_product_films/assets/fonts")
FPS = 30
INK = (245, 245, 247); GREY = (150, 150, 155); DIM = (110, 110, 116)
ACCENT = (41, 151, 255); RED = (255, 69, 58); GREEN = (48, 209, 88)
AMBER = (255, 159, 10)
CARD = (22, 22, 24); EDGE = (58, 58, 62); ROW = (34, 34, 37)

LINES = [
    "mcp-context-audit. Know what your tools cost, before your agent pays.",
    "Every MCP server loads its tool descriptions into context, before you even ask a question.",
    "It reads your config, or asks servers directly, and measures each tool with a real tokenizer.",
    "It finds duplicates, vague descriptions, and tools so similar your model may pick the wrong one.",
    "Then it shows how to compress, defer, or drop tools, without losing what you need.",
    "It also scans descriptions for hidden instructions, so poisoned tools are flagged before you trust them.",
    "And a CI gate stops tool context from quietly growing back.",
    "Day two of bullying GPUs into doing useful work.",
]
VO_DUR = [4.766, 4.944, 5.119, 4.889, 4.000, 4.999, 3.646, 3.325]
# scene durations: line + breath; final scene holds
SCENE_DUR = [d + 0.45 for d in VO_DUR]
SCENE_DUR[-1] = VO_DUR[-1] + 1.35
B = [0.0]
for d in SCENE_DUR: B.append(B[-1] + d)
DUR = B[-1]
VO_AT = [B[i] + (0.28 if i == 0 else 0.22) for i in range(8)]

_font_cache = {}
def font(weight, size):
    size = max(8, int(round(size)))
    k = (weight, size)
    if k not in _font_cache:
        _font_cache[k] = ImageFont.truetype(os.path.join(FONTS, f"Inter-{weight}.ttf"), size)
    return _font_cache[k]

def clamp(x, a=0.0, b=1.0): return a if x < a else b if x > b else x
def lerp(a, b, u): return a + (b - a) * u
def ease_out(u): u = clamp(u); return 1 - (1 - u) ** 3
def step_r(tau, w=14.0, z=0.9):
    if tau <= 0: return 0.0
    if z >= 1:
        x = w * tau; return 1 - math.exp(-x) * (1 + x)
    wd = w * math.sqrt(1 - z * z)
    return 1 - math.exp(-z * w * tau) * (math.cos(wd * tau) + (z * w / wd) * math.sin(wd * tau))

class Track:
    def __init__(self, v0): self.v0 = v0; self.cur = v0; self.ev = []
    def to(self, t, v, w=10.0, z=0.92):
        if v != self.cur: self.ev.append((t, v - self.cur, w, z)); self.cur = v
        return self
    def at(self, t):
        v = self.v0
        for ti, d, w, z in self.ev: v += d * step_r(t - ti, w, z)
        return v

def vis(t, tin, tout=None, d_out=0.30):
    e = step_r(t - tin, 18, 1.0)
    x = 0.0 if tout is None else clamp((t - tout) / d_out)
    xo = x * x
    return clamp(e * (1 - xo)), (1 - e) * 9 + xo * 9, (1 - e) * 26 - xo * 14

HEADLINES = [
    (["mcp-context-", "audit"], "Know what your tools cost.", 140),
    (["Your tools", "speak first."], "Before your first prompt.", 104),
    (["Measured,", "tool by tool."], "From your config, or the servers themselves.", 104),
    (["Duplicates.", "Vague. Confusable."], "The tools your model may mix up.", 96),
    (["Compress.", "Defer. Drop."], "Keep what you need. Shed the rest.", 104),
    (["Trust,", "verified."], "Hidden instructions, flagged early.", 110),
    (["It stays lean."], "A CI gate guards the budget.", 110),
    (["Day two."], "of bullying GPUs into doing useful work.", 140),
]
CAPTIONS = [
    ["Know what your tools cost,", "before your agent pays."],
    ["Every MCP server loads its", "tool descriptions into", "context, before you even", "ask a question."],
    ["It reads your config, or", "asks servers directly, and", "measures each tool with a", "real tokenizer."],
    ["It finds duplicates, vague", "descriptions, and tools so", "similar your model may", "pick the wrong one."],
    ["Then it shows how to", "compress, defer, or drop", "tools, without losing", "what you need."],
    ["It also scans descriptions", "for hidden instructions, so", "poisoned tools are flagged", "before you trust them."],
    ["And a CI gate stops tool", "context from quietly", "growing back."],
    ["Day two of bullying GPUs", "into doing useful work."],
]
CARD_WH = [(820, 300), (888, 660), (888, 640), (888, 640),
           (888, 640), (888, 600), (820, 560), (820, 300)]

def layout(fmt):
    if fmt == "vertical":
        return dict(W=1080, H=1920, s=1.0, head_x=540, head_y=250, align="c",
                    card_cx=540, card_cy=1010, cap_x=64, cap_y=1430, eye_y=140, dot_y=1845)
    return dict(W=1920, H=1080, s=0.86, head_x=150, head_y=300, align="l",
                card_cx=1380, card_cy=500, cap_x=370, cap_y=845, eye_y=105, dot_y=1018)

def card_tracks():
    tw = Track(CARD_WH[0][0]); th = Track(CARD_WH[0][1])
    for i in range(1, 8):
        tw.to(B[i] - 0.35, CARD_WH[i][0], w=7.5, z=0.9)
        th.to(B[i] - 0.35, CARD_WH[i][1], w=7.5, z=0.9)
    return tw, th
TW, TH = card_tracks()

def draw_text(d, xy, s, f, fill, anchor="la", tracking=0):
    if not tracking:
        d.text(xy, s, font=f, fill=fill, anchor=anchor); return
    x, y = xy
    total = sum(d.textlength(c, font=f) + tracking for c in s) - tracking
    if anchor[0] == "m": x -= total / 2
    if anchor[0] == "r": x -= total
    for c in s:
        d.text((x, y), c, font=f, fill=fill, anchor="la" if anchor[1] == "a" else "lm")
        x += d.textlength(c, font=f) + tracking

def alpha_layer(base, layer, xy, alpha, blur=0.0):
    if alpha <= 0.003: return
    if blur > 0.4: layer = layer.filter(ImageFilter.GaussianBlur(blur))
    if alpha < 0.999:
        a = layer.getchannel("A").point(lambda v: int(v * alpha))
        layer.putalpha(a)
    base.alpha_composite(layer, (int(xy[0]), int(xy[1])))

SERVERS = ["filesystem", "github", "postgres", "brave-search", "memory"]

def row(d, w, y, s, name, bar=150, col=INK, dot=ACCENT, tag=None, tag_col=AMBER,
        alpha=255, outline=None, row_h=86):
    x0, x1 = 48 * s, w - 48 * s
    d.rounded_rectangle([x0, y, x1, y + row_h - 16 * s], radius=int(18 * s),
                        fill=ROW + (alpha,), outline=(outline + (alpha,)) if outline else None,
                        width=max(2, int(2.5 * s)) if outline else 1)
    cy = y + (row_h - 16 * s) / 2
    d.ellipse([x0 + 26 * s, cy - 6 * s, x0 + 38 * s, cy + 6 * s], fill=dot + (alpha,))
    draw_text(d, (x0 + 58 * s, cy), name, font("Medium", 37 * s), col + (alpha,), anchor="lm")
    if tag:
        f = font("SemiBold", 30 * s)
        tw_ = d.textlength(tag, font=f) + 36 * s
        d.rounded_rectangle([x1 - 28 * s - tw_, cy - 26 * s, x1 - 28 * s, cy + 26 * s],
                            radius=int(24 * s), fill=(52, 44, 30, alpha) if tag_col == AMBER else (56, 32, 32, alpha))
        draw_text(d, (x1 - 28 * s - tw_ / 2, cy), tag, f, tag_col + (alpha,), anchor="mm")
    elif bar:
        for j in range(2):
            bw = (bar - j * 34) * s
            by = cy - 17 * s + j * 24 * s
            d.rounded_rectangle([x1 - 40 * s - bw, by, x1 - 40 * s, by + 11 * s],
                                radius=int(4 * s), fill=(70, 70, 76, alpha))

def card_content(scene, t, w, h, s):
    layer = Image.new("RGBA", (max(2, int(w)), max(2, int(h))), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    t0 = B[scene]
    def label(txt, y=44, col=GREY, size=30):
        draw_text(d, (48 * s, y * s), txt, font("SemiBold", size * s), col + (255,),
                  anchor="la", tracking=3 * s)
    def footer(txt, col=GREY, size=38):
        draw_text(d, (w / 2, h - 50 * s), txt, font("Medium", size * s), col + (255,), anchor="mm")
    if scene == 0:
        words = ["audit", "compress", "defer", "scan"]
        f = font("Medium", 46 * s)
        widths = [d.textlength(x, font=f) for x in words]
        total = sum(widths) + 3 * 64 * s
        x = w / 2 - total / 2
        for i, (word, ww) in enumerate(zip(words, widths)):
            a = clamp((t - 0.55 - i * 0.38) / 0.5)
            draw_text(d, (x, h / 2 - 52 * s), word, f, INK + (int(255 * a),), anchor="lm")
            cx = x + ww / 2
            d.ellipse([cx - 6 * s, h / 2 + 44 * s, cx + 6 * s, h / 2 + 56 * s],
                      fill=ACCENT + (int(255 * a),))
            x += ww + 64 * s
        a = clamp((t - 2.3) / 0.6)
        draw_text(d, (w / 2, h - 52 * s), "before your agent pays",
                  font("Regular", 36 * s), GREY + (int(255 * a),), anchor="mm")
    elif scene == 1:
        label("TOOL CONTEXT")
        for i, name in enumerate(SERVERS):
            a = clamp((t - t0 - 0.35 - i * 0.42) / 0.45)
            if a <= 0: continue
            dy = (1 - ease_out(a)) * 22 * s
            row(d, w, (108 + i * 88) * s + dy, s, name, bar=170 - i * 16,
                alpha=int(255 * a))
        # prompt box appears last, still empty
        a = clamp((t - t0 - 2.9) / 0.6)
        if a > 0:
            y = h - 118 * s
            d.rounded_rectangle([48 * s, y, w - 48 * s, y + 76 * s], radius=int(34 * s),
                                fill=(16, 16, 18, int(255 * a)), outline=EDGE + (int(255 * a),), width=2)
            draw_text(d, (92 * s, y + 38 * s), "Ask anything", font("Regular", 36 * s),
                      DIM + (int(255 * a),), anchor="lm")
            if int(t * 1.6) % 2 == 0:
                cx = 92 * s + d.textlength("Ask anything", font=font("Regular", 36 * s)) + 14 * s
                d.line([cx, y + 18 * s, cx, y + 58 * s], fill=ACCENT + (int(255 * a),), width=max(2, int(3 * s)))
    elif scene == 2:
        label("YOUR CONFIG")
        bars = [230, 150, 190, 120, 165]
        u = clamp((t - t0 - 0.6) / 3.4)
        active = min(4, int(u * 5))
        for i, name in enumerate(SERVERS):
            done = i < active or u >= 1
            row(d, w, (108 + i * 88) * s, s, name, bar=0,
                outline=ACCENT if i == active and u < 1 else None)
            # measured bar grows when its turn comes
            p = clamp(u * 5 - i)
            bw = bars[i] * ease_out(p) * s
            x1 = w - 88 * s
            cy = (108 + i * 88) * s + 35 * s
            d.rounded_rectangle([x1 - 240 * s, cy - 8 * s, x1, cy + 8 * s],
                                radius=max(2,int(5*s)), fill=(48, 48, 53, 255))
            if bw > 16 * s:
                d.rounded_rectangle([x1 - 240 * s, cy - 8 * s, x1 - 240 * s + bw, cy + 8 * s],
                                    radius=max(2,int(5*s)), fill=ACCENT + (255,))
            if done:
                draw_text(d, (w - 64 * s, cy), "✓", font("SemiBold", 36 * s),
                          GREEN + (255,), anchor="mm")
        footer("measured with a real tokenizer")
    elif scene == 3:
        label("WHAT IT FINDS")
        items = [("read_file", "duplicate", 0.7), ("read_file", "duplicate", 0.7),
                 ("do_thing", "vague", 1.7), ("edit_file", "too similar", 2.7),
                 ("update_file", "too similar", 2.7)]
        for i, (name, tag, at) in enumerate(items):
            a = clamp((t - t0 - at) / 0.5)
            row(d, w, (108 + i * 88) * s, s, name, bar=130 if a < 0.5 else 0,
                tag=tag if a > 0.4 else None,
                outline=AMBER if a > 0.4 else None)
        footer("so the model picks the right tool")
    elif scene == 4:
        label("THE FIX")
        u = ease_out((t - t0 - 0.7) / 1.6)
        names = SERVERS
        for i, name in enumerate(names):
            y = (108 + i * 88) * s
            if i == 4:  # dropped: fades away
                a = int(255 * (1 - clamp((t - t0 - 3.0) / 0.9)))
                if a > 8:
                    row(d, w, y, s, name, bar=90, col=DIM, dot=DIM,
                        tag="dropped" if t - t0 > 2.6 else None, tag_col=RED, alpha=a)
                continue
            if i >= 2:  # deferred: slides behind, dims
                off = u * 26 * s
                row(d, w - off, y + off * 0.4, s, name, bar=int(150 - u * 80),
                    col=GREY if u > 0.5 else INK, dot=DIM if u > 0.5 else ACCENT,
                    tag="deferred" if (i == 3 and u > 0.7) else None, tag_col=AMBER)
                continue
            row(d, w, y, s, name, bar=int(190 - u * 110),
                tag="compressed" if (i == 0 and u > 0.7) else None, tag_col=AMBER)
        footer("keep what you need, shed the rest")
    elif scene == 5:
        label("SECURITY SCAN")
        names = ["filesystem", "github", "unknown-server", "postgres", "memory"]
        u = clamp((t - t0 - 0.8) / 2.6)
        scan_y = (100 + u * 5 * 82) * s
        flagged = 2 if u > 0.5 else -1
        for i, name in enumerate(names):
            row(d, w, (100 + i * 82) * s, s, name, bar=150 - i * 14,
                col=RED if i == flagged else INK,
                dot=RED if i == flagged else ACCENT, row_h=82)
        if u < 1:
            d.line([48 * s, scan_y, w - 48 * s, scan_y], fill=ACCENT + (255,),
                   width=max(2, int(3 * s)))
        if flagged >= 0:
            a = clamp((u - 0.5) / 0.12)
            draw_text(d, (w / 2, h - 48 * s), "Hidden instruction flagged.",
                      font("SemiBold", 42 * s), RED + (int(255 * a),), anchor="mm")
    elif scene == 6:
        label("CI GATE")
        # context bar grows toward a gate line and stops
        bx0, bx1 = 72 * s, w - 72 * s
        by = 210 * s
        gate_x = bx0 + (bx1 - bx0) * 0.62
        u = ease_out((t - t0 - 0.7) / 1.8)
        d.rounded_rectangle([bx0, by, bx1, by + 44 * s], radius=int(20 * s), fill=(48, 48, 53, 255))
        fw = (gate_x - bx0) * u
        if fw > 30 * s:
            d.rounded_rectangle([bx0, by, bx0 + fw, by + 44 * s], radius=int(20 * s),
                                fill=ACCENT + (255,))
        draw_text(d, (bx0, by - 56 * s), "tool context", font("Medium", 36 * s),
                  GREY + (255,), anchor="la")
        # gate: vertical bar + shield check
        shake = math.sin((t - t0 - 2.5) * 30) * 4 * s * math.exp(-max(0, t - t0 - 2.5) * 3) if t - t0 > 2.5 else 0
        gx = gate_x + shake
        d.rounded_rectangle([gx - 7 * s, by - 84 * s, gx + 7 * s, by + 128 * s],
                            radius=max(2,int(5*s)), fill=GREEN + (255,))
        cx, cy, r = gx, by - 140 * s, 44 * s
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=GREEN + (255,))
        d.line([cx - 20 * s, cy, cx - 6 * s, cy + 16 * s], fill=(0, 0, 0, 255), width=max(3, int(8 * s)))
        d.line([cx - 6 * s, cy + 16 * s, cx + 24 * s, cy - 20 * s], fill=(0, 0, 0, 255), width=max(3, int(8 * s)))
        draw_text(d, (gx, by + 176 * s), "budget held", font("Medium", 36 * s),
                  GREY + (255,), anchor="ma")
        a = clamp((t - t0 - 2.7) / 0.6)
        draw_text(d, (w / 2, h - 54 * s), "growth blocked, every merge",
                  font("SemiBold", 40 * s), INK + (int(255 * a),), anchor="mm")
    else:
        draw_text(d, (w / 2, h / 2 - 40 * s), "mcp-context-audit",
                  font("SemiBold", 52 * s), INK + (255,), anchor="mm")
        draw_text(d, (w / 2, h / 2 + 36 * s), "Know what your tools cost.",
                  font("Regular", 38 * s), GREY + (255,), anchor="mm")
    return layer

def render_frame(fmt, t):
    L = layout(fmt); W, H, s = L["W"], L["H"], L["s"]
    img = Image.new("RGBA", (W, H), (0, 0, 0, 255))
    d = ImageDraw.Draw(img, "RGBA")
    cx, cy = L["card_cx"], L["card_cy"]
    for i in range(24, 0, -1):
        r = i * 46 * s
        v = int(13 * (1 - i / 25))
        d.ellipse([cx - r, cy - r * 0.78, cx + r, cy + r * 0.78], fill=(v, v, v + 2, 255))
    scene = max(i for i in range(8) if t >= B[i] - 0.001)
    # eyebrow, no version number
    if scene < 7:
        a, _, _ = vis(t, 0.15, B[7] - 0.2)
        draw_text(d, (L["head_x"], L["eye_y"]), "MCP-CONTEXT-AUDIT",
                  font("SemiBold", 30 * s), DIM + (int(255 * a),),
                  anchor="ma" if L["align"] == "c" else "la", tracking=4 * s)
    for i in range(8):
        tin = B[i] + (-0.6 if i == 0 else -0.05)
        tout = B[i + 1] - 0.28 if i < 7 else None
        a, blur, dy = vis(t, tin, tout)
        if a <= 0.003: continue
        lines, sub, size = HEADLINES[i]
        if fmt == "wide" and i == 0:
            lines, size = ["mcp-context-audit"], 92
        size_s = size * s * (1.0 if fmt == "vertical" else 1.18)
        lh = size_s * 1.08
        layer_h = int(lh * len(lines) + (86 * s if sub else 10))
        layer_w = W if L["align"] == "c" else int(W * 0.56)
        layer = Image.new("RGBA", (layer_w, layer_h + 30), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        push = 1 + 0.012 * clamp((t - B[i]) / (B[i + 1] - B[i]))
        for j, line in enumerate(lines):
            f = font("SemiBold", size_s * push)
            x = layer_w / 2 if L["align"] == "c" else 0
            draw_text(ld, (x, 10 + j * lh), line, f, INK + (255,),
                      anchor="ma" if L["align"] == "c" else "la")
        if sub:
            f = font("Regular", 42 * s)
            x = layer_w / 2 if L["align"] == "c" else 2
            draw_text(ld, (x, 14 + len(lines) * lh + 18 * s), sub, f, GREY + (255,),
                      anchor="ma" if L["align"] == "c" else "la")
        hx = 0 if L["align"] == "c" else L["head_x"]
        hy = L["head_y"] + dy
        if fmt == "wide":
            hy = 430 - layer_h / 2 + dy
        alpha_layer(img, layer, (hx, hy), a, blur * s)
    push = 1 + 0.02 * clamp((t - B[scene]) / (B[scene + 1] - B[scene]))
    cw, ch = TW.at(t) * s * push, TH.at(t) * s * push
    if t < 0.6:
        u = step_r(t, 9, 0.95); cw *= 0.97 + 0.03 * u; ch *= 0.97 + 0.03 * u
    x0, y0 = cx - cw / 2, cy - ch / 2
    d = ImageDraw.Draw(img, "RGBA")
    d.rounded_rectangle([x0, y0 + 26 * s, x0 + cw, y0 + ch + 26 * s], radius=int(44 * s),
                        fill=(0, 0, 0, 110))
    d.rounded_rectangle([x0, y0, x0 + cw, y0 + ch], radius=int(44 * s),
                        fill=CARD + (255,), outline=EDGE + (255,), width=2)
    for i in range(8):
        tin = B[i] + (-0.6 if i == 0 else -0.02)
        tout = B[i + 1] - 0.30 if i < 7 else None
        a, blur, dy = vis(t, tin, tout, d_out=0.32)
        if a <= 0.003: continue
        layer = card_content(i, t, cw, ch, s * push)
        alpha_layer(img, layer, (x0, y0 + dy * 0.5), a, blur * s)
    # caption pill, bottom left, clear of narrator (bottom right vertical,
    # bottom left wide with caption offset right of her)
    for i in range(8):
        a, blur, dy = vis(t, VO_AT[i] - 0.15, B[i + 1] - 0.30)
        if a <= 0.003: continue
        cap_lines = CAPTIONS[i]
        f = font("Medium", 36 * s)
        tw_ = max(d.textlength(x, font=f) for x in cap_lines)
        lh = 48 * s
        ph = lh * len(cap_lines) + 44 * s
        px = L["cap_x"]
        py = L["cap_y"] + dy * 0.4
        d = ImageDraw.Draw(img, "RGBA")
        d.rounded_rectangle([px, py, px + tw_ + 64 * s, py + ph],
                            radius=int(30 * s), fill=(28, 28, 31, int(220 * a)))
        for j, line in enumerate(cap_lines):
            draw_text(d, (px + 32 * s, py + 22 * s + j * lh + lh / 2), line, f,
                      (235, 235, 238, int(255 * a)), anchor="lm")
    d = ImageDraw.Draw(img, "RGBA")
    for i in range(8):
        x = (110 if fmt == "vertical" else L["card_cx"]) + (i - 3.5) * 34 * s
        if fmt == "vertical":
            x = 84 + i * 34
        col = INK if i == scene else (70, 70, 76)
        r = (6 if i == scene else 4.5) * s
        d.ellipse([x - r, L["dot_y"] - r, x + r, L["dot_y"] + r], fill=col + (255,))
    return img.convert("RGB")

# ---------- audio: narration + sparse piano low ----------
def synth_audio(path, vo_dir="/tmp/v5vo"):
    sr = 48000; n = int(DUR * sr)
    mix = np.zeros((n, 2))
    def piano(freq, t0, amp=0.07, decay=2.6, pan=0.0):
        i0 = int(t0 * sr); m = int(decay * 1.6 * sr)
        tt = np.arange(m) / sr
        env = np.exp(-tt / (decay / 3)) * (1 - np.exp(-tt / 0.004))
        sig = (np.sin(2 * np.pi * freq * tt) + 0.42 * np.sin(4 * np.pi * freq * tt) * np.exp(-tt * 2.2)
               + 0.16 * np.sin(6 * np.pi * freq * tt) * np.exp(-tt * 4.5)) * env * amp
        end = min(n, i0 + m)
        mix[i0:end, 0] += sig[:end - i0] * math.sqrt(0.5 * (1 - pan))
        mix[i0:end, 1] += sig[:end - i0] * math.sqrt(0.5 * (1 + pan))
    def pad(freqs, t0, dur, amp=0.016):
        i0 = int(t0 * sr); m = int(dur * sr); tt = np.arange(m) / sr
        env = (1 - np.exp(-tt / 0.8)) * np.exp(-np.maximum(0, tt - dur + 1.2) / 0.7)
        sig = sum(np.sin(2 * np.pi * f * tt) for f in freqs) / len(freqs) * env * amp
        end = min(n, i0 + m)
        mix[i0:end, 0] += sig[:end - i0]; mix[i0:end, 1] += sig[:end - i0]
    def whoosh(t0, amp=0.018):
        rng = np.random.default_rng(7)
        i0 = int(t0 * sr); m = int(0.55 * sr)
        noise = rng.standard_normal(m)
        k = np.exp(-np.arange(240) / 60); k /= k.sum()
        sig = np.convolve(noise, k, mode="same") * (np.sin(np.pi * np.arange(m) / m) ** 2) * amp
        mix[i0:i0 + m, 0] += sig; mix[i0:i0 + m, 1] += sig
    C4, D4, E4, G4, A4, C5, G3, C3, F3, A3 = 261.63, 293.66, 329.63, 392.0, 440.0, 523.25, 196.0, 130.81, 174.61, 220.0
    notes = [(C4, G4), (E4, C5), (D4, A4), (E4, G4), (C4, E4), (A3, E4), (G4, E4), (C4, G4)]
    roots = [(C3, G3), (C3, G3), (F3, C4 / 2), (C3, G3), (F3, C4 / 2), (A3 / 2, E4 / 2), (C3, G3), (C3, G3)]
    for i in range(8):
        piano(notes[i][0], B[i] + 0.35, 0.065)
        piano(notes[i][1], B[i] + 2.4, 0.045, pan=0.2)
        pad(list(roots[i]), B[i] + 0.25, SCENE_DUR[i] - 0.2)
        if i > 0: whoosh(B[i] - 0.25)
    piano(C5, B[7] + 2.2, 0.06, decay=4.2)
    # narration on top
    for i in range(8):
        with wave.open(os.path.join(vo_dir, f"trim{i + 1}.wav")) as wf:
            frames = wf.readframes(wf.getnframes())
            ch, sw, fr = wf.getnchannels(), wf.getsampwidth(), wf.getframerate()
        sig = np.frombuffer(frames, dtype=np.int16).astype(np.float64) / 32768.0
        if ch == 2: sig = sig.reshape(-1, 2).mean(axis=1)
        if fr != sr:
            idx = np.linspace(0, len(sig) - 1, int(len(sig) * sr / fr))
            sig = np.interp(idx, np.arange(len(sig)), sig)
        sig *= 0.92
        i0 = int(VO_AT[i] * sr); end = min(n, i0 + len(sig))
        mix[i0:end, 0] += sig[:end - i0]; mix[i0:end, 1] += sig[:end - i0]
    fade = np.ones(n); m = int(0.8 * sr)
    fade[-m:] = np.linspace(1, 0, m)
    mix *= fade[:, None]
    peak = np.abs(mix).max()
    if peak > 0.97: mix *= 0.97 / peak
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2); wf.setsampwidth(2); wf.setframerate(sr)
        wf.writeframes((mix * 32767).astype(np.int16).tobytes())

def _frame_bytes(args):
    fmt, t = args
    return render_frame(fmt, t).tobytes()

def render_base(fmt, out_mp4):
    L = layout(fmt)
    frames = int(DUR * FPS)
    cmd = ["ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{L['W']}x{L['H']}", "-r", str(FPS), "-i", "-",
           "-c:v", "libx264", "-preset", "medium", "-crf", "16",
           "-pix_fmt", "yuv420p", "-profile:v", "high",
           "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
           out_mp4]
    from multiprocessing import Pool
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    with Pool(4) as pool:
        for img_bytes in pool.imap(_frame_bytes, [(fmt, i / FPS) for i in range(frames)], chunksize=6):
            proc.stdin.write(img_bytes)
    proc.stdin.close(); proc.wait()
    if proc.returncode != 0: raise SystemExit(f"ffmpeg failed for {out_mp4}")

def contact_sheet(out, cols=4):
    times = [B[i] + SCENE_DUR[i] * 0.72 for i in range(8)]
    tw, th = 360, 640
    rows_n = math.ceil(len(times) / cols)
    sheet = Image.new("RGB", (cols * tw + (cols + 1) * 12, rows_n * th + (rows_n + 1) * 12), (40, 40, 44))
    for i, t in enumerate(times):
        im = render_frame("vertical", t).resize((tw, th), Image.LANCZOS)
        sheet.paste(im, (12 + (i % cols) * (tw + 12), 12 + (i // cols) * (th + 12)))
    sheet.save(out, quality=90)
    return times

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    print("boundaries", [round(x, 2) for x in B], "dur", round(DUR, 2))
    if mode in ("sheet", "all"):
        print(contact_sheet(os.path.join(HERE, "contact-sheet-v5-base.jpg")))
    if mode in ("audio", "all"):
        synth_audio("/tmp/launch-v5-audio.wav"); print("audio done")
    if mode in ("render", "all"):
        render_base("vertical", "/tmp/launch-v5-base-vertical.mp4"); print("base vertical done")
        render_base("wide", "/tmp/launch-v5-base-wide.mp4"); print("base wide done")
