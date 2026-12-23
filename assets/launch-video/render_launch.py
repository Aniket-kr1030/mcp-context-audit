#!/usr/bin/env python3
"""Render mcp-context-audit v0.5 launch video (35s, 720x1280) + cover.
PIL frames piped to ffmpeg; original electronic score synthesized with numpy.
No local TTS was available, so narration is burned captions + music.
All numbers are the verified modelled-stack outputs from script.md / CHANGELOG.
"""
import math, subprocess, sys, wave
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
W, H, FPS, DUR = 720, 1280, 30, 35.0
BG = (7, 9, 15); PANEL = (14, 19, 30); PANEL2 = (20, 27, 42)
AMBER = (245, 166, 35); AMBER2 = (255, 196, 64); WHITE = (242, 245, 250)
MUTED = (138, 147, 166); FAINT = (86, 96, 116); GREEN = (61, 214, 140)
RED = (255, 90, 90); LINE = (38, 48, 68)

FD = "/usr/share/fonts/truetype/noto/"
def font(name, size):
    return ImageFont.truetype(FD + name, size)
def SB(s): return font("NotoSans-Bold.ttf", s)
def SR(s): return font("NotoSans-Regular.ttf", s)
def MB(s): return font("NotoSansMono-Bold.ttf", s)
def MR(s): return font("NotoSansMono-Regular.ttf", s)
def SYM(s): return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", s)

def clamp(x, a=0.0, b=1.0): return max(a, min(b, x))
def ease(x): x = clamp(x); return 1 - (1 - x) ** 3
def ease_io(x): x = clamp(x); return x * x * (3 - 2 * x)
def seg(t, a, b): return ease((t - a) / (b - a)) if b > a else 1.0
def blend(c, a, base=BG): return tuple(int(base[i] + (c[i] - base[i]) * clamp(a)) for i in range(3))

# ---------- base background ----------
def make_bg():
    img = Image.new("RGB", (W, H), BG)
    px = np.zeros((H, W, 3), dtype=np.float32)
    for y in range(H):
        f = y / H
        px[y, :, 0] = 7 + 6 * (1 - f); px[y, :, 1] = 9 + 7 * (1 - f); px[y, :, 2] = 15 + 13 * (1 - f)
    # amber glow top-right, cool glow bottom-left
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    g1 = np.exp(-(((xx - 640) / 420) ** 2 + ((yy - 120) / 420) ** 2))
    g2 = np.exp(-(((xx - 40) / 460) ** 2 + ((yy - 1180) / 460) ** 2))
    px[:, :, 0] += g1 * 34; px[:, :, 1] += g1 * 20; px[:, :, 2] += g1 * 2
    px[:, :, 0] += g2 * 4; px[:, :, 1] += g2 * 10; px[:, :, 2] += g2 * 22
    img = Image.fromarray(np.clip(px, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(img)
    for x in range(48, W, 48):
        for y in range(48, H, 48):
            d.ellipse([x - 1, y - 1, x + 1, y + 1], fill=(24, 31, 46))
    return img
BGIMG = make_bg()


def rrect(d, box, radius=10, **kw):
    r = max(0, min(radius, (box[2]-box[0]-2)/2, (box[3]-box[1]-2)/2))
    d.rounded_rectangle(box, radius=r, **kw)

def wrap(d, text, f, maxw):
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if d.textlength(trial, font=f) <= maxw or not cur: cur = trial
        else: lines.append(cur); cur = w
    if cur: lines.append(cur)
    return lines

def text(d, xy, s, f, fill, anchor="la", a=1.0):
    d.text(xy, s, font=f, fill=blend(fill, a), anchor=anchor)

def panel(d, box, a=1.0, fill=PANEL, outline=LINE, r=20, width=2):
    rrect(d, box, radius=r, fill=blend(fill, a), outline=blend(outline, a), width=width)

def chip(d, x, y, s, f, fg, a=1.0, outline=None):
    w = d.textlength(s, font=f) + 30
    rrect(d, [x, y, x + w, y + 42], radius=21, fill=blend(PANEL2, a),
                        outline=blend(outline or fg, a), width=2)
    text(d, (x + w / 2, y + 21), s, f, fg, anchor="mm", a=a)
    return w

SCENES = [  # start, end, kicker, caption
    (0.0, 3.5, "BEFORE YOUR FIRST PROMPT",
     "Your MCP tools eat context before your first prompt."),
    (3.5, 11.0, "THE MEASURE",
     "Five common servers. Forty-five tools. 10,242 tokens, gone before you type."),
    (11.0, 18.0, "WRONG-TOOL SIMULATION",
     "Near-duplicate tools are how models pick the wrong tool. So it simulates that too."),
    (18.0, 24.0, "SECURITY SCAN",
     "And it scans tool descriptions for poisoning before you trust a server."),
    (24.0, 30.5, "THE FIX",
     "Give it a budget. It compresses, defers, and gates the total in CI."),
    (30.5, 35.0, "OPEN SOURCE",
     "mcp-context-audit. Open source. Day 2 of bullying GPUs into doing useful work."),
]

def chrome(d, t, idx, caption):
    text(d, (48, 46), "● mcp-context-audit", MB(23), AMBER)
    text(d, (672, 46), "v0.5", MB(23), MUTED, anchor="ra")
    # scene dots
    for i in range(6):
        cx = 672 - (5 - i) * 22
        d.ellipse([cx - 4, 88, cx + 4, 96], fill=AMBER if i == idx else LINE)
    # caption pill
    panel(d, [40, 1082, 680, 1218], fill=(10, 13, 21), outline=LINE, r=22)
    rrect(d, [40, 1082, 52, 1218], radius=6, fill=AMBER)
    lines = wrap(d, caption, SR(29), 580)
    lh = 38; y0 = 1150 - (len(lines) * lh) / 2 + lh / 2
    for i, ln in enumerate(lines):
        text(d, (368, y0 + i * lh), ln, SR(29), WHITE, anchor="mm")
    # progress
    rrect(d, [48, 1246, 672, 1252], radius=3, fill=LINE)
    pw = 48 + 624 * clamp(t / DUR)
    if pw > 60: rrect(d, [48, 1246, pw, 1252], radius=3, fill=AMBER)

def kicker(d, s, a, dy):
    text(d, (48, 128 + dy), " ".join(s), MB(21), AMBER, a=a)

def headline(d, lines, a, dy, size=56, y=168, colors=None):
    for i, ln in enumerate(lines):
        text(d, (48, y + dy + i * (size + 12)), ln, SB(size),
             (colors[i] if colors else WHITE), a=a)

# ---------- scenes (lt = local time, a = fade, dy = slide) ----------
def s_hook(d, lt, a, dy):
    kicker(d, SCENES[0][2], a, dy)
    text(d, (48, 176 + dy), "YOUR TOOLS ATE", SB(57), WHITE, a=a)
    pct = round(8 * seg(lt, 0.35, 1.7))
    text(d, (44, 248 + dy), f"{pct}%", SB(168), AMBER, a=a)
    text(d, (408, 292 + dy), "of the", SB(52), WHITE, a=a)
    text(d, (408, 356 + dy), "window.", SB(52), WHITE, a=a)
    text(d, (48, 452 + dy), "You typed nothing.", SR(40), MUTED, a=seg(lt, 0.9, 1.5) * a)
    # context bar panel
    py = 556 + dy
    panel(d, [48, py, 672, py + 252], a=a)
    text(d, (76, py + 30), "CONTEXT WINDOW", MB(22), MUTED, a=a)
    text(d, (644, py + 30), "128k", MB(22), MUTED, anchor="ra", a=a)
    bx, bw, by, bh = 76, 568, py + 78, 60
    rrect(d, [bx, by, bx + bw, by + bh], radius=12, fill=blend(PANEL2, a),
                        outline=blend(LINE, a), width=2)
    fillw = bw * 0.08 * seg(lt, 0.35, 1.7)
    if fillw > 6:
        rrect(d, [bx, by, bx + fillw, by + bh], radius=12, fill=blend(AMBER, a))
    blink = (lt % 1.0) < 0.55
    text(d, (bx + bw * 0.08 + 26, by + bh / 2), "your first prompt", MR(25), FAINT, anchor="lm", a=a)
    if blink and lt > 1.2:
        cx = bx + bw * 0.08 + 26 + d.textlength("your first prompt ", font=MR(25))
        d.rectangle([cx, by + 16, cx + 13, by + bh - 16], fill=blend(WHITE, a))
    aa = seg(lt, 1.5, 2.1) * a
    text(d, (76, py + 172), "10,242 tool tokens already loaded", MB(26), AMBER2, a=aa)
    text(d, (76, py + 212), "modelled stack, measured exactly", MR(22), MUTED, a=aa)
    # annotation tick from amber segment
    if aa > 0:
        tx = bx + bw * 0.04
        d.line([tx, by + bh + 6, tx, py + 164], fill=blend(AMBER, aa), width=3)

def s_measure(d, lt, a, dy):
    kicker(d, SCENES[1][2], a, dy)
    headline(d, ["5 servers. 45 tools."], a, dy, size=54)
    py = 268 + dy
    panel(d, [48, py, 672, py + 512], a=a)
    for i, c in enumerate([RED, AMBER, GREEN]):
        d.ellipse([76 + i * 30, py + 26, 92 + i * 30, py + 42], fill=blend(c, a))
    text(d, (644, py + 34), "audit", MR(22), FAINT, anchor="rm", a=a)
    d.line([48, py + 62, 672, py + 62], fill=blend(LINE, a), width=2)
    cmd = "$ mcp-context-audit audit\n  realistic-stack.json"
    n = int(len(cmd) * seg(lt, 0.15, 1.25))
    for i, ln in enumerate(cmd[:n].split("\n")):
        text(d, (76, py + 84 + i * 38), ln, MR(26), WHITE if i == 0 else AMBER2, a=a)
    rows = [("github", 20), ("filesystem", 13), ("postgres", 3),
            ("brave-search", 2), ("memory", 7)]
    for i, (name, cnt) in enumerate(rows):
        ra = seg(lt, 1.55 + i * 0.62, 1.95 + i * 0.62) * a
        if ra <= 0: continue
        ry = py + 196 + i * 62 + (1 - ra) * 14
        text(d, (76, ry), "✓", SYM(26), GREEN, a=ra)
        text(d, (118, ry), name, MR(29), WHITE, a=ra)
        text(d, (644, ry), f"{cnt} tools", MB(27), AMBER2, anchor="ra", a=ra)
        if i < 4: d.line([76, ry + 44, 644, ry + 44], fill=blend(LINE, ra * 0.7), width=1)
    # counter
    cy = 824 + dy
    val = int(round(10242 * ease_io(clamp((lt - 1.55) / 3.4))))
    text(d, (48, cy), f"{val:,}", SB(104), AMBER, a=a)
    text(d, (52, cy + 128), "TOKENS BEFORE YOU TYPE", MB(24), MUTED, a=a)
    ca = seg(lt, 4.9, 5.5) * a
    if ca > 0:
        chip(d, 452, cy + 18, "8% of 128k", MB(24), AMBER2, a=ca)
        text(d, (644, cy + 128), "modelled stack", MR(21), FAINT, anchor="ra", a=ca)

def s_confuse(d, lt, a, dy):
    kicker(d, SCENES[2][2], a, dy)
    headline(d, ["Near-duplicates", "cause wrong picks."], a, dy, size=54)
    iy = 330 + dy
    ia = seg(lt, 0.3, 0.8) * a
    panel(d, [48, iy, 672, iy + 64], a=ia, fill=PANEL2)
    text(d, (76, iy + 32), "intent:", MB(25), AMBER2, anchor="lm", a=ia)
    text(d, (196, iy + 32), "change one line in a file", SR(27), WHITE, anchor="lm", a=ia)
    cards = [("edit_file", "Edit an existing file in place", GREEN, "✓ correct"),
             ("create_or_update_file", "Create or update a file", RED, "✕ wrong pick")]
    for i, (name, desc, col, tag) in enumerate(cards):
        ca = seg(lt, 0.7 + i * 0.55, 1.25 + i * 0.55) * a
        if ca <= 0: continue
        cy = 430 + dy + i * 196 + (1 - ca) * 26
        panel(d, [48, cy, 672, cy + 168], a=ca,
              outline=col if lt > 3.6 else LINE, width=3 if lt > 3.6 else 2)
        text(d, (76, cy + 30), name, MB(29), WHITE, a=ca)
        text(d, (76, cy + 80), desc, SR(27), MUTED, a=ca)
        x = 76
        for w in ["file", "edit", "update"]:
            x += chip(d, x, cy + 118, w, MR(21), AMBER2, a=ca) + 12
        if lt > 3.6:
            ta = seg(lt, 3.6, 4.1) * a
            text(d, (644, cy + 32), tag, SYM(22), col, anchor="ra", a=ta)
    # wobbling routing dot between cards
    if 1.9 < lt < 3.7:
        p = (lt - 1.9) / 1.8
        x = 360 + math.sin(p * math.pi * 5) * 150 * (1 - p * 0.4)
        y = 614 + dy + ease_io(p) * 196
        d.ellipse([x - 13, y - 13, x + 13, y + 13], fill=blend(AMBER2, a))
        d.ellipse([x - 24, y - 24, x + 24, y + 24], outline=blend(AMBER, a * 0.6), width=3)
    # stat
    sa = seg(lt, 4.2, 4.9) * a
    if sa > 0:
        sy = 858 + dy
        text(d, (48, sy), "84 / 86", SB(96), WHITE, a=sa)
        text(d, (52, sy + 118), "routed right in simulation", SR(28), MUTED, a=sa)
        chip(d, 452, sy + 22, "1 pair confused", MB(23), RED, a=sa)
        text(d, (644, sy + 118), "lexical proxy", MR(21), FAINT, anchor="ra", a=sa)

def s_security(d, lt, a, dy):
    kicker(d, SCENES[3][2], a, dy)
    headline(d, ["Trust, but", "scan the tools."], a, dy, size=56)
    py = 330 + dy
    panel(d, [48, py, 672, py + 300], a=a)
    text(d, (76, py + 34), "$ mcp-context-audit security", MR(25), WHITE, a=a)
    detectors = ["hidden instructions", "exfiltration directions",
                 "lookalike tool names", "invisible characters"]
    for i, det in enumerate(detectors):
        da = seg(lt, 0.7 + i * 0.55, 1.15 + i * 0.55) * a
        if da <= 0: continue
        ry = py + 96 + i * 50
        text(d, (76, ry), "▸", MB(26), AMBER, a=da)
        text(d, (112, ry), det, SR(28), WHITE, a=da)
        text(d, (644, ry), "scan", MR(21), FAINT, anchor="ra", a=da)
    # sweep line
    if lt < 3.2:
        sx = 64 + 592 * ease_io(clamp(lt / 3.0))
        d.line([sx, py + 70, sx, py + 284], fill=blend(AMBER, a * 0.55), width=3)
    # two result cards
    cards = [("REALISTIC STACK", "0", "critical / high findings", GREEN),
             ("POISONED FIXTURE", "29", "findings, 10 critical", RED)]
    for i, (label, big, sub, col) in enumerate(cards):
        ca = seg(lt, 3.0 + i * 0.6, 3.6 + i * 0.6) * a
        if ca <= 0: continue
        x = 48 + i * 324; cy = 676 + dy + (1 - ca) * 24
        panel(d, [x, cy, x + 300, cy + 268], a=ca, outline=col, width=3)
        text(d, (x + 28, cy + 30), label, MB(20), MUTED, a=ca)
        text(d, (x + 26, cy + 66), big, SB(104), col, a=ca)
        for j, ln in enumerate(wrap(d, sub, SR(27), 244)):
            text(d, (x + 28, cy + 196 + j * 34), ln, SR(27), WHITE, a=ca)
    na = seg(lt, 4.6, 5.2) * a
    text(d, (360, 972 + dy), "heuristic static scan, not proof of malice",
         MR(22), MUTED, anchor="ma", a=na)

def s_fix(d, lt, a, dy):
    kicker(d, SCENES[4][2], a, dy)
    headline(d, ["Set a budget.", "Keep the utility."], a, dy, size=56)
    p = ease_io(clamp((lt - 0.8) / 2.6))
    val = int(round(10242 + (4000 - 10242) * p))
    py = 336 + dy
    panel(d, [48, py, 672, py + 196], a=a)
    text(d, (76, py + 30), "TOKEN BUDGET", MB(22), MUTED, a=a)
    text(d, (644, py + 22), f"{val:,}", SB(52), AMBER, anchor="ra", a=a)
    bx, bw, by = 76, 568, py + 122
    rrect(d, [bx, by, bx + bw, by + 18], radius=9, fill=blend(PANEL2, a))
    fw = bw * (val / 10242)
    rrect(d, [bx, by, bx + fw, by + 18], radius=9, fill=blend(AMBER, a))
    kx = bx + fw
    d.ellipse([kx - 20, by - 11, kx + 20, by + 29], fill=blend(WHITE, a),
              outline=blend(AMBER, a), width=5)
    text(d, (76, py + 160), "10,242", MR(21), FAINT, a=a)
    text(d, (644, py + 160), "4,000 target", MR(21), AMBER2, anchor="ra", a=a)
    # compressing schema bars
    rows = [("full schemas", "KEEP", 1.0, 0.86, GREEN),
            ("verbose descriptions", "COMPRESS", 0.92, 0.52, AMBER2),
            ("rarely used tools", "DEFER", 0.8, 0.2, MUTED)]
    for i, (label, tag, w0, w1, col) in enumerate(rows):
        ry = 584 + dy + i * 104
        ra = seg(lt, 0.5 + i * 0.35, 1.0 + i * 0.35) * a
        if ra <= 0: continue
        text(d, (48, ry), label, SR(27), WHITE, a=ra)
        text(d, (672, ry), tag, MB(23), col, anchor="ra", a=ra)
        bw2 = 624 * (w0 + (w1 - w0) * p)
        rrect(d, [48, ry + 44, 672, ry + 72], radius=10, fill=blend(PANEL2, ra))
        rrect(d, [48, ry + 44, 48 + bw2, ry + 72], radius=10, fill=blend(col, ra * 0.9))
    # stats + CI stamp
    sa = seg(lt, 3.4, 4.0) * a
    if sa > 0:
        sy = 918 + dy
        text(d, (48, sy), "93%", SB(88), GREEN, a=sa)
        text(d, (52, sy + 104), "utility kept at 4,000", SR(27), MUTED, a=sa)
    if lt > 4.3:
        st = seg(lt, 4.3, 4.65)
        stamp = Image.new("RGBA", (330, 92), (0, 0, 0, 0))
        sd = ImageDraw.Draw(stamp)
        sd.rounded_rectangle([4, 4, 326, 88], radius=14, outline=GREEN + (255,), width=5)
        sd.text((165, 46), "CI GATE: PASS", font=MB(34), fill=GREEN + (255,), anchor="mm")
        scale = 1.25 - 0.25 * st
        stamp = stamp.resize((int(330 * scale), int(92 * scale)), Image.LANCZOS)
        stamp = stamp.rotate(4, expand=True, resample=Image.BICUBIC)
        alpha = stamp.split()[3].point(lambda v: int(v * st * a))
        stamp.putalpha(alpha)
        # paste via a global hook: stash on draw object image
        d._image.paste(stamp, (672 - stamp.width - 6, 906 + int(dy)), stamp)

def s_close(d, lt, a, dy):
    kicker(d, SCENES[5][2], a, dy)
    # type-on repo name
    name = "mcp-context-audit"
    n = int(len(name) * seg(lt, 0.2, 1.4))
    text(d, (48, 206 + dy), name[:n], MB(47), WHITE, a=a)
    if lt < 2.2 and (lt % 0.8) < 0.45:
        cx = 48 + d.textlength(name[:n], font=MB(47)) + 8
        d.rectangle([cx, 214 + dy, cx + 15, 262 + dy], fill=blend(AMBER, a))
    ca = seg(lt, 1.3, 1.9) * a
    if ca > 0:
        x = 48
        x += chip(d, x, 300 + dy, "OPEN SOURCE", MB(24), GREEN, a=ca) + 14
        chip(d, x, 300 + dy, "v0.5", MB(24), AMBER2, a=ca)
    da = seg(lt, 1.7, 2.4) * a
    text(d, (48, 420 + dy), "Day 2 of", SB(64), WHITE, a=da)
    text(d, (48, 500 + dy), "bullying GPUs", SB(64), AMBER, a=da)
    text(d, (48, 580 + dy), "into doing", SB(64), WHITE, a=da)
    text(d, (48, 660 + dy), "useful work.", SB(64), WHITE, a=da)
    # mostly-empty context bar
    ba = seg(lt, 2.4, 3.0) * a
    if ba > 0:
        py = 812 + dy
        panel(d, [48, py, 672, py + 190], a=ba)
        text(d, (76, py + 28), "CONTEXT WINDOW", MB(22), MUTED, a=ba)
        bx, bw, by, bh = 76, 568, py + 70, 46
        rrect(d, [bx, by, bx + bw, by + bh], radius=10, fill=blend(PANEL2, ba),
                            outline=blend(LINE, ba), width=2)
        fw = bw * (4000 / 128000)
        rrect(d, [bx, by, bx + fw, by + bh], radius=10, fill=blend(GREEN, ba))
        text(d, (bx + fw + 24, by + bh / 2), "room to think", MR(25), MUTED, anchor="lm", a=ba)
        text(d, (76, py + 140), "4,000 upfront. Nothing wasted.", MB(24), GREEN, a=ba)

SCENE_FNS = [s_hook, s_measure, s_confuse, s_security, s_fix, s_close]

def frame(t):
    img = BGIMG.copy()
    d = ImageDraw.Draw(img)
    d._image = img
    idx = max(i for i, s in enumerate(SCENES) if t >= s[0])
    start, end, _, caption = SCENES[idx]
    lt = t - start
    a = seg(lt, 0, 0.35)
    if idx < 5: a *= 1 - seg(t, end - 0.28, end)
    dy = (1 - seg(lt, 0, 0.45)) * 26
    SCENE_FNS[idx](d, lt, a, dy)
    chrome(d, t, idx, caption)
    return img

# ---------- cover ----------
def cover():
    img = BGIMG.copy(); d = ImageDraw.Draw(img)
    text(d, (48, 90), "● mcp-context-audit", MB(26), AMBER)
    text(d, (672, 90), "v0.5", MB(26), MUTED, anchor="ra")
    text(d, (48, 210), "before your", SR(52), MUTED)
    text(d, (48, 272), "first prompt", SR(52), MUTED)
    bx, bw, by, bh = 48, 624, 400, 84
    rrect(d, [bx, by, bx + bw, by + bh], radius=16, fill=PANEL2, outline=LINE, width=2)
    rrect(d, [bx, by, bx + bw * 0.08, by + bh], radius=16, fill=AMBER)
    text(d, (bx + bw * 0.08 + 30, by + bh / 2), "your first prompt", MR(28), FAINT, anchor="lm")
    text(d, (44, 548), "10,242", SB(132), WHITE)
    text(d, (48, 706), "tokens of tool context.", SB(48), AMBER2)
    text(d, (48, 786), "8% of the window. You typed nothing.", SR(32), MUTED)
    text(d, (48, 880), "modelled stack: 5 servers, 45 tools", MR(25), FAINT)
    chip(d, 48, 960, "mcp-context-audit", MB(27), AMBER2)
    text(d, (48, 1064), "Day 2 of bullying GPUs", SB(42), WHITE)
    text(d, (48, 1124), "into doing useful work.", SB(42), WHITE)
    img.save(HERE / "cover.jpg", quality=92)

# ---------- music ----------
def music(path):
    sr = 48000; n = int(sr * DUR); t = np.arange(n) / sr
    L = np.zeros(n); R = np.zeros(n)
    rng = np.random.default_rng(7)
    def add(sig, start, pan=0.0, gain=1.0):
        i0 = int(start * sr); i1 = min(n, i0 + len(sig))
        if i0 >= n or i1 <= i0: return
        s = sig[:i1 - i0] * gain
        L[i0:i1] += s * math.cos((pan + 1) * math.pi / 4)
        R[i0:i1] += s * math.sin((pan + 1) * math.pi / 4)
    def tone(freq, dur, decay=3.0, harm=0.35):
        tt = np.arange(int(sr * dur)) / sr
        env = np.exp(-tt * decay) * np.minimum(1, tt / 0.008)
        return (np.sin(2 * np.pi * freq * tt) + harm * np.sin(4 * np.pi * freq * tt)
                + 0.12 * np.sin(6 * np.pi * freq * tt)) * env
    def kick(dur=0.32, f0=130, f1=44):
        tt = np.arange(int(sr * dur)) / sr
        f = f1 + (f0 - f1) * np.exp(-tt * 22)
        ph = 2 * np.pi * np.cumsum(f) / sr
        return np.sin(ph) * np.exp(-tt * 9)
    def noise(dur, decay=30):
        tt = np.arange(int(sr * dur)) / sr
        x = rng.standard_normal(len(tt)); x = np.diff(np.concatenate([[0], x]))
        return x * np.exp(-tt * decay)
    # chords: Am F C G (roots A2 F2 C3 G2), 2s bars
    chords = [(110.0, [220.0, 261.63, 329.63]), (87.31, [174.61, 220.0, 261.63]),
              (130.81, [261.63, 329.63, 392.0]), (98.0, [196.0, 246.94, 293.66])]
    for bar in range(18):
        bs = bar * 2.0
        if bs >= DUR: break
        root, notes = chords[bar % 4] if bs < 30 else chords[0]
        sparse = bs < 3.5 or bs >= 30.5
        # pad
        for j, f in enumerate(notes):
            tt = np.arange(int(sr * 2.05)) / sr
            env = np.minimum(1, tt / 0.5) * np.exp(-tt * 0.55)
            pad = (np.sin(2 * np.pi * f * tt) + 0.4 * np.sin(2 * np.pi * f * 2.001 * tt)) * env
            add(pad, bs, pan=-0.35 + j * 0.35, gain=0.055 if not sparse else 0.07)
        # bass eighths
        if not sparse:
            for e in range(8):
                f = root * (2 if e in (3, 6) else 1)
                add(tone(f, 0.24, decay=11, harm=0.5), bs + e * 0.25, gain=0.16)
        else:
            add(tone(root, 1.6, decay=1.6, harm=0.4), bs, gain=0.14)
        # kick + hats
        if not sparse:
            for b in range(4): add(kick(), bs + b * 0.5, gain=0.5)
            for b in range(4): add(noise(0.06, 60), bs + b * 0.5 + 0.25, pan=0.25, gain=0.10)
            add(noise(0.16, 22), bs + 1.0, pan=-0.2, gain=0.10)
            add(noise(0.16, 22), bs + 3.0 if bs + 3.0 < DUR else bs + 1.0, pan=-0.2, gain=0.10)
        # arp plucks (A minor pentatonic-ish over chord tones)
        scale = [440.0, 523.25, 587.33, 659.25, 783.99, 880.0]
        pat = [0, 2, 4, 3, 5, 4, 2, 1] if bar % 2 == 0 else [4, 3, 2, 4, 1, 2, 3, 0]
        if bs >= 3.5 and bs < 30.5:
            for e, idx in enumerate(pat):
                add(tone(scale[idx], 0.42, decay=7, harm=0.25), bs + e * 0.25,
                    pan=-0.45 if e % 2 == 0 else 0.45, gain=0.085)
    # scene impacts + risers
    for st in [0.05, 3.5, 11.0, 18.0, 24.0, 30.5]:
        add(kick(0.7, 150, 36), st, gain=0.65)
        add(noise(0.5, 7), st, gain=0.07)
    for st, dur in [(2.9, 0.6), (23.3, 0.7), (29.8, 0.7)]:
        tt = np.arange(int(sr * dur)) / sr
        sweep = np.sin(2 * np.pi * (220 + 660 * (tt / dur) ** 2) * tt) * (tt / dur) ** 2
        add(sweep, st, gain=0.05)
    # final bell resolve
    for f, g in [(440.0, 0.16), (659.25, 0.11), (880.0, 0.08)]:
        add(tone(f, 3.2, decay=1.15, harm=0.18), 31.0, gain=g)
    # gentle stereo echo on whole mix
    dl = int(sr * 0.375)
    L[dl:] += R[:-dl] * 0.12; R[dl:] += L[:-dl] * 0.10
    # fades
    fade_in = np.minimum(1, t / 0.25); fade_out = np.minimum(1, (DUR - t) / 1.4)
    env = fade_in * np.clip(fade_out, 0, 1)
    L *= env; R *= env
    peak = max(np.abs(L).max(), np.abs(R).max())
    g = 1.0 / peak
    data = np.stack([L * g, R * g], axis=1)
    # soft-clip mastering: raise RMS for social playback without hard clipping
    data = np.tanh(data * 2.4) / np.tanh(2.4) * 0.82
    pcm = (np.clip(data, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2); wf.setsampwidth(2); wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    print(f"music peak-gain {g:.3f}")

def main():
    cover()
    wav = HERE / "_score.wav"
    music(wav)
    out = HERE / "launch.mp4"
    cmd = ["ffmpeg", "-y", "-v", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", str(wav),
           "-c:v", "libx264", "-profile:v", "high", "-level", "4.1",
           "-pix_fmt", "yuv420p", "-crf", "18", "-preset", "medium",
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
           "-t", str(DUR), "-movflags", "+faststart",
           "-metadata", "title=mcp-context-audit v0.5 launch (Day 2)",
           str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    total = int(FPS * DUR)
    for i in range(total):
        proc.stdin.write(frame(i / FPS).tobytes())
        if i % 150 == 0: print(f"frame {i}/{total}", flush=True)
    proc.stdin.close(); proc.wait()
    if proc.returncode != 0: sys.exit(f"ffmpeg failed {proc.returncode}")
    wav.unlink(missing_ok=True)
    print("done", out)

if __name__ == "__main__":
    main()
