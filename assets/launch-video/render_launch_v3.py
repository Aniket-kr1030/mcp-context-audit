#!/usr/bin/env python3
"""mcp-context-audit v0.5.0 launch film v3. Pure seek(t) Pillow renderer.
One card shape morphs through every scene; content swaps with blur; springs;
cursor clicks drive changes. Vertical + wide reframed. Original piano score
synthesized with numpy. No VO: burned captions.
"""
import math, os, subprocess, sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.path.expanduser("~/workspace/custom-skills/apple_product_films/assets/fonts")
DUR, FPS = 36.0, 30
INK = (245, 245, 247); GREY = (134, 134, 139); DIM = (99, 99, 104)
ACCENT = (41, 151, 255); RED = (255, 69, 58); GREEN = (48, 209, 88)
CARD = (22, 22, 24); EDGE = (58, 58, 62); ROW = (34, 34, 37)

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

# scene boundaries
B = [0.0, 4.5, 9.0, 13.5, 18.0, 22.5, 26.5, 30.5, 36.0]
CLICKS = [8.6, 13.1, 17.6]  # Compress, Defer loading, Run scan

HEADLINES = [
    (["Your tools", "speak first."], "Before your first prompt.", 104),
    (["10,242"], "tokens, before your first prompt", 210),
    (["Say less.", "Mean the same."], None, 104),
    (["Load tools", "when needed."], None, 104),
    (["Trust,", "verified."], None, 118),
    (["Built to", "be checked."], None, 104),
    (["Day 2."], "of bullying GPUs into doing useful work.", 150),
    (["mcp-context-", "audit"], "Know what your tools cost.", 118),
]
CAPTIONS = [
    "45 tools. 5 servers. Loaded before you type.",
    "10,242 tokens upfront. 8.0% of a 128k window.",
    "Compression saves 3,488 tokens. That is 34%.",
    "Deferred loading: 1,081 tokens upfront. 89% saved.",
    "The security scan catches poisoned tools.",
    "203 tests. Every claim checked.",
    "Day 2 of bullying GPUs into doing useful work.",
    None,
]
# card size per scene (design px at vertical scale), morphs between scenes
CARD_WH = [(888, 640), (888, 560), (740, 620), (888, 620),
           (888, 560), (760, 540), (800, 520), (760, 250)]

def layout(fmt):
    if fmt == "vertical":
        return dict(W=1080, H=1920, s=1.0, head_x=540, head_y=295, align="c",
                    card_cx=540, card_cy=1030, cap_y=1590, eye_y=150, dot_y=1735)
    return dict(W=1920, H=1080, s=0.86, head_x=150, head_y=300, align="l",
                card_cx=1365, card_cy=520, cap_y=965, eye_y=110, dot_y=1015)

def card_tracks():
    tw = Track(CARD_WH[0][0]); th = Track(CARD_WH[0][1])
    for i in range(1, 8):
        tw.to(B[i] - 0.35, CARD_WH[i][0], w=7.5, z=0.9)
        th.to(B[i] - 0.35, CARD_WH[i][1], w=7.5, z=0.9)
    return tw, th
TW, TH = card_tracks()

def text_w(d, s, f): return d.textlength(s, font=f)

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

# ---------- card contents (drawn in card-local coords, w x h) ----------
def rows(d, w, y0, names, s, row_h=86, flagged=-1, grey_from=99, scan_y=None, tight=0):
    x0, x1 = 48 * s, w - 48 * s
    for i, name in enumerate(names):
        y = y0 + i * row_h
        if y + row_h > 10000: break
        fill = ROW
        d.rounded_rectangle([x0, y, x1, y + row_h - 16 * s], radius=int(18 * s), fill=fill + (255,))
        col = DIM if i >= grey_from else INK
        if i == flagged: col = RED
        d.ellipse([x0 + 26 * s, y + row_h / 2 - 22 * s, x0 + 38 * s, y + row_h / 2 - 10 * s],
                  fill=(RED if i == flagged else ACCENT if i < grey_from else DIM) + (255,))
        draw_text(d, (x0 + 58 * s, y + row_h / 2 - 8 * s), name, font("Medium", 37 * s),
                  col + (255,), anchor="lm")
        # schema bars
        bw = (150 - i * 18 - tight * 40) * s
        for j in range(2):
            by = y + row_h / 2 - 20 * s + j * 24 * s
            d.rounded_rectangle([x1 - 40 * s - bw, by, x1 - 40 * s, by + 11 * s],
                                radius=int(4 * s), fill=(70, 70, 76, 255))
    if scan_y is not None:
        d.line([x0, scan_y, x1, scan_y], fill=ACCENT + (255,), width=max(2, int(3 * s)))

def button(d, w, y, label, s, press=0.0):
    f = font("SemiBold", 38 * s)
    tw_ = text_w(d, label, f) + 84 * s
    x0, x1 = w / 2 - tw_ / 2, w / 2 + tw_ / 2
    hgt = 84 * s * (1 - 0.05 * press)
    d.rounded_rectangle([x0, y, x1, y + hgt], radius=int(hgt / 2) - 3, fill=ACCENT + (255,))
    draw_text(d, (w / 2, y + hgt / 2), label, f, (255, 255, 255, 255), anchor="mm")
    return (w / 2, y + hgt / 2)

SERVERS = ["filesystem", "github", "postgres", "brave-search", "memory"]

def card_content(scene, t, w, h, s):
    """Returns (layer, button_center_local or None)."""
    layer = Image.new("RGBA", (max(2, int(w)), max(2, int(h))), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    t0 = B[scene]
    btn = None
    def label(txt, y, col=GREY, size=30):
        draw_text(d, (48 * s, y), txt, font("SemiBold", size * s), col + (255,), anchor="la", tracking=3 * s)
    if scene == 0:
        label("TOOL CONTEXT", 44 * s)
        rows(d, w, 108 * s, SERVERS, s, row_h=88 * s)
        draw_text(d, (w / 2, h - 52 * s), "45 tools  ·  5 servers", font("Medium", 38 * s),
                  GREY + (255,), anchor="mm")
    elif scene == 1:
        u = ease_out((t - t0 - 0.5) / 1.4)
        label("UPFRONT, EVERY CALL", 44 * s)
        draw_text(d, (w / 2, 118 * s), f"{8.0 * u:.1f}%", font("SemiBold", 150 * s), INK + (255,), anchor="ma")
        draw_text(d, (w / 2, 292 * s), "of a 128k window, gone before you type", font("Regular", 38 * s),
                  GREY + (255,), anchor="ma")
        bx0, bx1, by = 64 * s, w - 64 * s, 372 * s
        d.rounded_rectangle([bx0, by, bx1, by + 16 * s], radius=int(6 * s), fill=(48, 48, 53, 255))
        fw = (bx1 - bx0) * 0.08 * u
        if fw > 14 * s:
            d.rounded_rectangle([bx0, by, bx0 + fw, by + 16 * s], radius=int(6 * s), fill=ACCENT + (255,))
        draw_text(d, (bx0, by + 30 * s), "tool definitions", font("Medium", 34 * s),
                  GREY + (255,), anchor="la")
        draw_text(d, (bx1, by + 30 * s), "128k", font("Medium", 34 * s),
                  GREY + (255,), anchor="ra")
        press = math.exp(-((t - CLICKS[0]) / 0.09) ** 2)
        btn = button(d, w, h - 104 * s, "Compress", s, press)
    elif scene == 2:
        label("COMPRESSED", 44 * s)
        rows(d, w, 100 * s, SERVERS[:3], s, row_h=68 * s, tight=1)
        draw_text(d, (w / 2, 322 * s), "3,488", font("SemiBold", 118 * s), INK + (255,), anchor="ma")
        draw_text(d, (w / 2, 458 * s), "tokens saved  ·  34% smaller", font("Regular", 37 * s),
                  GREY + (255,), anchor="ma")
        press = math.exp(-((t - CLICKS[1]) / 0.09) ** 2)
        btn = button(d, w, h - 104 * s, "Defer loading", s, press)
    elif scene == 3:
        label("DEFERRED LOADING", 44 * s)
        # stack: front card + greyed behind
        for k in (2, 1):
            off = k * 20 * s
            d.rounded_rectangle([64 * s + off, 118 * s - off, w - 64 * s + off, 292 * s - off],
                                radius=int(24 * s), fill=(30, 30, 34, 255), outline=EDGE + (255,), width=2)
        d.rounded_rectangle([64 * s, 118 * s, w - 64 * s, 292 * s], radius=int(24 * s),
                            fill=(38, 38, 42, 255), outline=EDGE + (255,), width=2)
        draw_text(d, (w / 2, 136 * s), "1,081", font("SemiBold", 96 * s), INK + (255,), anchor="ma")
        draw_text(d, (w / 2, 238 * s), "tokens upfront", font("Regular", 34 * s), GREY + (255,), anchor="ma")
        draw_text(d, (w / 2, 330 * s), "the rest load when called", font("Regular", 37 * s),
                  GREY + (255,), anchor="ma")
        draw_text(d, (w / 2, 392 * s), "89% saved upfront", font("SemiBold", 52 * s),
                  ACCENT + (255,), anchor="ma")
        press = math.exp(-((t - CLICKS[2]) / 0.09) ** 2)
        btn = button(d, w, h - 104 * s, "Run scan", s, press)
    elif scene == 4:
        label("SECURITY SCAN", 44 * s)
        names = ["filesystem", "github", "unknown-server", "postgres", "memory"]
        u = clamp((t - t0 - 0.7) / 2.2)
        scan_y = 100 * s + u * 5 * 74 * s
        flagged = 2 if u > 0.52 else -1
        rows(d, w, 100 * s, names, s, row_h=74 * s, flagged=flagged,
             scan_y=scan_y if u < 1 else None)
        if flagged >= 0:
            a = clamp((u - 0.52) / 0.1)
            draw_text(d, (w / 2, h - 46 * s), "Poisoned tool caught.", font("SemiBold", 42 * s),
                      RED + (int(255 * a),), anchor="mm")
    elif scene == 5:
        u = ease_out((t - t0 - 0.5) / 1.2)
        label("TEST SUITE", 44 * s)
        draw_text(d, (w / 2, 118 * s), f"{int(round(203 * u))}", font("SemiBold", 150 * s),
                  INK + (255,), anchor="ma")
        draw_text(d, (w / 2, 292 * s), "tests passing", font("Regular", 38 * s), GREY + (255,), anchor="ma")
        for i, txt in enumerate(["token cost", "security scan", "budget gate"]):
            a = clamp((t - t0 - 1.2 - i * 0.35) / 0.4)
            if a <= 0: continue
            y = 372 * s + i * 56 * s
            cx = w / 2 - 190 * s
            d.ellipse([cx - 17 * s, y - 17 * s, cx + 17 * s, y + 17 * s],
                      fill=GREEN + (int(255 * a),))
            d.line([cx - 8 * s, y, cx - 2 * s, y + 7 * s], fill=(0, 0, 0, int(255 * a)), width=max(2, int(4 * s)))
            d.line([cx - 2 * s, y + 7 * s, cx + 9 * s, y - 8 * s], fill=(0, 0, 0, int(255 * a)), width=max(2, int(4 * s)))
            draw_text(d, (cx + 36 * s, y), txt, font("Medium", 38 * s), INK + (int(255 * a),), anchor="lm")
    elif scene == 6:
        label("VERSION 0.5.0", 44 * s)
        for i, txt in enumerate(["audit", "compress", "defer", "scan"]):
            a = clamp((t - t0 - 0.6 - i * 0.4) / 0.45)
            if a <= 0: continue
            y = 150 * s + i * 82 * s
            draw_text(d, (90 * s, y), txt, font("Medium", 52 * s), INK + (int(255 * a),), anchor="lm")
            draw_text(d, (w - 90 * s, y), "✓", font("SemiBold", 48 * s), ACCENT + (int(255 * a),), anchor="rm")
    else:
        draw_text(d, (w / 2, h / 2 - 34 * s), "Aniket-kr1030", font("Medium", 44 * s),
                  INK + (255,), anchor="mm")
        draw_text(d, (w / 2, h / 2 + 34 * s), "v0.5.0", font("Regular", 38 * s), GREY + (255,), anchor="mm")
    return layer, btn

def cursor_pos(t, L, card_box):
    """Cursor in frame coords, or None. Visits each button, clicks, leaves."""
    cx0, cy0, cw, ch = card_box
    s = L["s"]
    # button centres (card-local fractions, from card_content geometry)
    targets = []
    for scene, click in zip((1, 2, 3), CLICKS):
        w, h = CARD_WH[scene][0] * s, CARD_WH[scene][1] * s
        targets.append((click, L["card_cx"], L["card_cy"] + h / 2 - 104 * s + 42 * s))
    for click, tx, ty in targets:
        t_in, t_out = click - 1.15, click + 0.75
        if t_in <= t <= t_out:
            sx, sy = tx + 330 * s, ty + 300 * s
            if t < click:
                u = step_r(t - t_in, 5.2, 0.95)
                x = lerp(sx, tx, u); y = lerp(sy, ty, u) - math.sin(u * math.pi) * 40 * s
            elif t < click + 0.35:
                x, y = tx, ty
            else:
                u = step_r(t - click - 0.35, 5.2, 0.95)
                x = lerp(tx, sx + 120 * s, u); y = lerp(ty, sy + 160 * s, u)
            press = math.exp(-((t - click) / 0.09) ** 2)
            fade = clamp((t - t_in) / 0.25) * clamp((t_out - t) / 0.3)
            return x, y, press, fade, click
    return None

def draw_cursor(img, x, y, s, press, fade, t, click):
    d = ImageDraw.Draw(img, "RGBA")
    if t >= click:
        r = (t - click) / 0.45
        if r < 1:
            rad = (14 + 52 * ease_out(r)) * s
            d.ellipse([x - rad, y - rad, x + rad, y + rad],
                      outline=(255, 255, 255, int(150 * (1 - r) * fade)), width=max(2, int(3 * s)))
    sc = s * (1 - 0.14 * press)
    pts = [(0, 0), (0, 52), (15, 40), (24, 62), (33, 58), (24, 37), (42, 37)]
    pts = [(x + px * sc, y + py * sc) for px, py in pts]
    d.polygon(pts, fill=(255, 255, 255, int(255 * fade)), outline=(0, 0, 0, int(255 * fade)))

def render_frame(fmt, t):
    L = layout(fmt); W, H, s = L["W"], L["H"], L["s"]
    img = Image.new("RGBA", (W, H), (0, 0, 0, 255))
    d = ImageDraw.Draw(img, "RGBA")
    # subtle radial light behind card (precomputed-ish: concentric ellipses, very dim)
    cx, cy = L["card_cx"], L["card_cy"]
    for i in range(24, 0, -1):
        r = i * 46 * s
        v = int(13 * (1 - i / 25))
        d.ellipse([cx - r, cy - r * 0.78, cx + r, cy + r * 0.78], fill=(v, v, v + 2, 255))
    scene = max(i for i in range(8) if t >= B[i] - 0.001)
    # eyebrow
    if scene < 7:
        a, _, _ = vis(t, 0.15, B[7] - 0.2)
        ex = L["head_x"] if L["align"] == "c" else L["head_x"]
        draw_text(d, (ex, L["eye_y"]), "MCP-CONTEXT-AUDIT  ·  v0.5.0", font("SemiBold", 30 * s),
                  DIM + (int(255 * a),), anchor="ma" if L["align"] == "c" else "la", tracking=4 * s)
    # headline + sub, blur swap
    for i in range(8):
        tin = B[i] + (-0.6 if i == 0 else -0.05)
        tout = B[i + 1] - 0.28 if i < 7 else None
        a, blur, dy = vis(t, tin, tout)
        if a <= 0.003: continue
        lines, sub, size = HEADLINES[i]
        if fmt == "wide":
            lines = {"mcp-context-": ["mcp-context-audit"]}.get(lines[0], lines) if i == 7 else lines
            if i == 7: lines, size = ["mcp-context-audit"], 84
            if i == 1: size = 190
            if i == 6: size = 140
        size_s = size * s * (1.0 if fmt == "vertical" else 1.18)
        lh = size_s * 1.08
        layer_h = int(lh * len(lines) + (86 * s if sub else 10))
        layer_w = W if L["align"] == "c" else int(W * 0.52)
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
            # wrap sub for wide left column if needed
            draw_text(ld, (x, 14 + len(lines) * lh + 18 * s), sub, f, GREY + (255,),
                      anchor="ma" if L["align"] == "c" else "la")
        hx = 0 if L["align"] == "c" else L["head_x"]
        hy = L["head_y"] + dy + (230 if fmt == "vertical" and i == 7 else 0)
        if fmt == "wide":
            hy = 470 - layer_h / 2 + dy
        alpha_layer(img, layer, (hx, hy), a, blur * s)
    # card (one shape, morphing)
    push = 1 + 0.02 * clamp((t - B[scene]) / (B[scene + 1] - B[scene]))
    cw, ch = TW.at(t) * s * push, TH.at(t) * s * push
    if t < 0.6:  # gentle settle in, frame 0 still composed
        u = step_r(t, 9, 0.95); cw *= 0.97 + 0.03 * u; ch *= 0.97 + 0.03 * u
    x0, y0 = cx - cw / 2, cy - ch / 2
    d = ImageDraw.Draw(img, "RGBA")
    d.rounded_rectangle([x0, y0 + 26 * s, x0 + cw, y0 + ch + 26 * s], radius=int(44 * s),
                        fill=(0, 0, 0, 110))
    d.rounded_rectangle([x0, y0, x0 + cw, y0 + ch], radius=int(44 * s),
                        fill=CARD + (255,), outline=EDGE + (255,), width=2)
    # contents crossfade with blur during morph
    for i in range(8):
        tin = B[i] + (-0.6 if i == 0 else -0.02)
        tout = B[i + 1] - 0.30 if i < 7 else None
        a, blur, dy = vis(t, tin, tout, d_out=0.32)
        if a <= 0.003: continue
        layer, _ = card_content(i, t, cw, ch, s * push)
        alpha_layer(img, layer, (x0, y0 + dy * 0.5), a, blur * s)
    # caption pill
    for i in range(7):
        a, blur, dy = vis(t, B[i] + (-0.4 if i == 0 else 0.45), B[i + 1] - 0.32)
        if a <= 0.003: continue
        cap = CAPTIONS[i]
        f = font("Medium", 37 * s)
        tw_ = text_w(d, cap, f)
        if fmt == "wide" and tw_ > 1500:
            f = font("Medium", 33 * s); tw_ = text_w(d, cap, f)
        px = W / 2 if fmt == "vertical" else L["head_x"] + tw_ / 2 + 34 * s
        py = L["cap_y"] + dy * 0.4
        d = ImageDraw.Draw(img, "RGBA")
        d.rounded_rectangle([px - tw_ / 2 - 34 * s, py - 36 * s, px + tw_ / 2 + 34 * s, py + 36 * s],
                            radius=int(min(36 * s, (72 * s - 6) / 2)), fill=(28, 28, 31, int(215 * a)))
        draw_text(d, (px, py), cap, f, (235, 235, 238, int(255 * a)), anchor="mm")
    # scene dots
    d = ImageDraw.Draw(img, "RGBA")
    for i in range(8):
        x = (W / 2 if fmt == "vertical" else L["card_cx"]) + (i - 3.5) * 34 * s
        col = INK if i == scene else (70, 70, 76)
        r = (6 if i == scene else 4.5) * s
        d.ellipse([x - r, L["dot_y"] - r, x + r, L["dot_y"] + r], fill=col + (255,))
    # cursor
    cur = cursor_pos(t, L, (x0, y0, cw, ch))
    if cur:
        x, y, press, fade, click = cur
        draw_cursor(img, x, y, s * 1.15, press, fade, t, click)
    return img.convert("RGB")

# ---------- audio: sparse original piano + soft UI sounds ----------
def synth_audio(path):
    sr = 48000; n = int(DUR * sr)
    mix = np.zeros((n, 2))
    def piano(freq, t0, amp=0.20, decay=2.6, pan=0.0):
        i0 = int(t0 * sr); m = int(decay * 1.6 * sr)
        tt = np.arange(m) / sr
        env = np.exp(-tt / (decay / 3)) * (1 - np.exp(-tt / 0.004))
        sig = (np.sin(2 * np.pi * freq * tt) + 0.42 * np.sin(4 * np.pi * freq * tt) * np.exp(-tt * 2.2)
               + 0.16 * np.sin(6 * np.pi * freq * tt) * np.exp(-tt * 4.5)) * env * amp
        end = min(n, i0 + m)
        mix[i0:end, 0] += sig[:end - i0] * math.sqrt(0.5 * (1 - pan))
        mix[i0:end, 1] += sig[:end - i0] * math.sqrt(0.5 * (1 + pan))
    def pad(freqs, t0, dur, amp=0.035):
        i0 = int(t0 * sr); m = int(dur * sr); tt = np.arange(m) / sr
        env = np.sin(np.pi * clamp(tt / dur, 0, 1) ** 1) ** 2 if False else \
            (1 - np.exp(-tt / 0.8)) * np.exp(-np.maximum(0, tt - dur + 1.2) / 0.7)
        sig = sum(np.sin(2 * np.pi * f * tt) for f in freqs) / len(freqs) * env * amp
        end = min(n, i0 + m)
        mix[i0:end, 0] += sig[:end - i0]; mix[i0:end, 1] += sig[:end - i0]
    def click(t0, amp=0.16, freq=2100):
        i0 = int(t0 * sr); m = int(0.05 * sr); tt = np.arange(m) / sr
        sig = np.sin(2 * np.pi * freq * tt) * np.exp(-tt / 0.008) * amp
        mix[i0:i0 + m, 0] += sig; mix[i0:i0 + m, 1] += sig
    def whoosh(t0, amp=0.05):
        rng = np.random.default_rng(7)
        i0 = int(t0 * sr); m = int(0.55 * sr)
        noise = rng.standard_normal(m)
        # crude lowpass
        k = np.exp(-np.arange(240) / 60); k /= k.sum()
        sig = np.convolve(noise, k, mode="same")
        env = np.sin(np.pi * np.arange(m) / m) ** 2
        sig = sig * env * amp
        mix[i0:i0 + m, 0] += sig; mix[i0:i0 + m, 1] += sig
    C4, D4, E4, G4, A4, C5, E5, G3, C3, F3, A3 = 261.63, 293.66, 329.63, 392.0, 440.0, 523.25, 659.25, 196.0, 130.81, 174.61, 220.0
    # motif: calm, one phrase per scene, silence before wordmark
    piano(C4, 0.4, 0.20); piano(G4, 1.6, 0.15, pan=0.2); pad([C3, G3], 0.3, 4.4)
    piano(E4, 4.7, 0.18); piano(C5, 6.2, 0.13, pan=-0.2); pad([C3, E4 / 2], 4.6, 4.4)
    click(6.4, 0.07, 3200)  # counter land tick
    piano(D4, 9.2, 0.17); piano(A4, 10.8, 0.12, pan=0.25); pad([F3, C4 / 2], 9.1, 4.4)
    piano(E4, 13.7, 0.17); piano(G4, 15.3, 0.13, pan=-0.2); pad([C3, G3], 13.6, 4.4)
    piano(A3, 18.4, 0.19); piano(E4, 20.6, 0.12); pad([A3 / 2, E4 / 2], 18.2, 4.2, amp=0.03)
    click(19.9, 0.06, 2600)
    piano(G4, 22.7, 0.16); piano(E5, 24.2, 0.10, pan=0.2); pad([C3, G3], 22.6, 3.8)
    click(24.2, 0.07, 3200)
    piano(C4, 26.7, 0.18); piano(E4, 27.9, 0.14); piano(G4, 29.1, 0.14, pan=0.15)
    pad([C3, G3, E4 / 2], 26.6, 3.9)
    piano(C5, 31.3, 0.17, decay=4.2); piano(C4, 31.3, 0.10, decay=4.2)
    pad([C3, G3], 31.2, 4.6, amp=0.028)
    for c in CLICKS:
        click(c, 0.15); click(c + 0.07, 0.08, 1500)
    for b in B[1:8]:
        whoosh(b - 0.25, 0.035)
    # gentle fade out
    fade = np.ones(n); m = int(0.8 * sr)
    fade[-m:] = np.linspace(1, 0, m)
    mix *= fade[:, None]
    peak = np.abs(mix).max()
    mix *= 0.85 / peak
    import wave
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2); wf.setsampwidth(2); wf.setframerate(sr)
        wf.writeframes((mix * 32767).astype(np.int16).tobytes())

def render(fmt, out_mp4, audio_wav):
    L = layout(fmt)
    frames = int(DUR * FPS)
    cmd = ["ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{L['W']}x{L['H']}", "-r", str(FPS), "-i", "-",
           "-i", audio_wav, "-c:v", "libx264", "-preset", "medium", "-crf", "17",
           "-pix_fmt", "yuv420p", "-profile:v", "high",
           "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
           "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
           "-movflags", "+faststart", "-shortest", out_mp4]
    from multiprocessing import Pool
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    with Pool(4) as pool:
        for img_bytes in pool.imap(_frame_bytes, [(fmt, i / FPS) for i in range(frames)], chunksize=6):
            proc.stdin.write(img_bytes)
    proc.stdin.close(); proc.wait()
    if proc.returncode != 0: raise SystemExit(f"ffmpeg failed for {out_mp4}")

def _frame_bytes(args):
    fmt, t = args
    return render_frame(fmt, t).tobytes()

def contact_sheet(fmt, out, cols=4):
    times = [2.6, 7.4, 11.6, 15.9, 20.9, 24.9, 28.9, 33.5]
    L = layout(fmt)
    tw = 360 if fmt == "vertical" else 640
    th = int(tw * L["H"] / L["W"])
    rows_n = math.ceil(len(times) / cols)
    sheet = Image.new("RGB", (cols * tw + (cols + 1) * 12, rows_n * th + (rows_n + 1) * 12), (40, 40, 44))
    for i, t in enumerate(times):
        im = render_frame(fmt, t).resize((tw, th), Image.LANCZOS)
        sheet.paste(im, (12 + (i % cols) * (tw + 12), 12 + (i // cols) * (th + 12)))
    sheet.save(out, quality=90)

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    if mode in ("sheet", "all"):
        contact_sheet("vertical", os.path.join(HERE, "contact-sheet.jpg"))
        contact_sheet("wide", "/tmp/contact-wide.jpg", cols=2)
        print("contact sheets done")
    if mode in ("render", "all"):
        wav = "/tmp/launch-v3-audio.wav"
        synth_audio(wav)
        render("vertical", os.path.join(HERE, "launch-v3-vertical.mp4"), wav)
        print("vertical done")
        render("wide", os.path.join(HERE, "launch-v3-wide.mp4"), wav)
        print("wide done")
    if mode == "wide":
        render("wide", os.path.join(HERE, "launch-v3-wide.mp4"), "/tmp/launch-v3-audio.wav")
        print("wide done")
    if mode == "covers":
        render_frame("vertical", 7.4).save(os.path.join(HERE, "cover-v3-vertical.jpg"), quality=92)
        render_frame("wide", 7.4).save(os.path.join(HERE, "cover-v3-wide.jpg"), quality=92)
        print("covers done")
