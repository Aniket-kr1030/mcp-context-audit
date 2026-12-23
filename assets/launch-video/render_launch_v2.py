#!/usr/bin/env python3
"""mcp-context-audit launch v2: Apple-product-show style.
40s, 1080x1920, 30fps. Minimal black/white, huge typography, slow reveals,
terminal/report hero cards with exact numbers drawn as motion graphics.
One calm voice (TTS mp3 at /tmp/mcp-v2/vo.mp3, re-timed with premium pauses)
over a sparse synthesized piano/ambient score.
"""
import math, subprocess, wave
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
TMP = Path("/tmp/mcp-v2"); TMP.mkdir(exist_ok=True)
W, H, FPS, DUR = 1080, 1920, 30, 40.0
BLACK = (0, 0, 0); WHITE_BG = (245, 245, 247)
INK = (245, 245, 247); GREY = (134, 134, 139); FAINT = (94, 94, 99)
CARD = (22, 22, 24); CARD_LINE = (48, 48, 52); ROW_LINE = (38, 38, 42)
DARK = (29, 29, 31); DGREY = (110, 110, 115)
FD = "/usr/share/fonts/truetype/noto/"
def F(name, s): return ImageFont.truetype(FD + name, s)
def SB(s): return F("NotoSans-SemiBold.ttf", s)
def MD(s): return F("NotoSans-Medium.ttf", s)
def RG(s): return F("NotoSans-Regular.ttf", s)
def LT(s): return F("NotoSans-Light.ttf", s)
def MO(s): return F("NotoSansMono-Regular.ttf", s)
def MOB(s): return F("NotoSansMono-Bold.ttf", s)

def clamp(x, a=0.0, b=1.0): return max(a, min(b, x))
def ease(x): x = clamp(x); return 1 - (1 - x) ** 3
def ease_io(x): x = clamp(x); return x * x * (3 - 2 * x)

# ---------- layers ----------
class Layer:
    """Cropped RGBA element revealed over [t0,t1] with fade + rise."""
    def __init__(self, img, x, y, t0, t1, rise=26):
        self.img, self.x, self.y, self.t0, self.t1, self.rise = img, x, y, t0, t1, rise
    def draw(self, frame, lt):
        p = ease((lt - self.t0) / max(0.01, self.t1 - self.t0))
        if p <= 0: return
        dy = int((1 - p) * self.rise)
        if p >= 1:
            frame.alpha_composite(self.img, (self.x, self.y))
        else:
            a = self.img.getchannel("A").point(lambda v: int(v * p))
            tmp = self.img.copy(); tmp.putalpha(a)
            frame.alpha_composite(tmp, (self.x, self.y + dy))

def layer(w, h, x, y, t0, t1, fn, rise=26):
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    fn(ImageDraw.Draw(img))
    return Layer(img, x, y, t0, t1, rise)

def txt_layer(s, font, fill, x, y, t0, t1, rise=26, tracking=0):
    d = ImageDraw.Draw(Image.new("RGBA", (4, 4)))
    if tracking:
        w = int(sum(d.textlength(c, font=font) + tracking for c in s)) + 8
    else:
        w = int(d.textlength(s, font=font)) + 8
    asc, desc = font.getmetrics(); h = asc + desc + 16
    def fn(dr):
        if tracking:
            cx = 0
            for c in s:
                dr.text((cx, 4), c, font=font, fill=fill + (255,))
                cx += dr.textlength(c, font=font) + tracking
        else:
            dr.text((0, 4), s, font=font, fill=fill + (255,))
    return layer(w, h, x, y, t0, t1, fn, rise)

def card_layer(x, y, w, h, t0, t1, fill=CARD, outline=CARD_LINE, r=36):
    def fn(d):
        d.rounded_rectangle([1, 1, w - 2, h - 2], radius=r,
                            fill=fill + (255,), outline=outline + (255,), width=2)
    return layer(w, h, x, y, t0, t1, fn, rise=40)

def dots_layer(x, y, t0, t1):
    def fn(d):
        for i, c in enumerate([(72, 72, 76), (72, 72, 76), (72, 72, 76)]):
            d.ellipse([i * 44, 0, i * 44 + 22, 22], fill=c + (255,))
    return layer(140, 24, x, y, t0, t1, fn, rise=0)

M = 96  # margin
CW = W - 2 * M  # card width 888

# ---------- scenes ----------
def scene1():
    L = []
    L.append(txt_layer("Your agent is", SB(122), INK, M, 600, 0.5, 1.6))
    L.append(txt_layer("carrying", SB(122), INK, M, 748, 1.1, 2.2))
    L.append(txt_layer("too much.", SB(122), GREY, M, 896, 1.7, 2.8))
    def line(d): d.rectangle([0, 0, 120, 5], fill=INK + (255,))
    L.append(layer(122, 7, M + 4, 1108, 2.6, 3.6, line, rise=0))
    return BLACK, L, None

def scene2():
    L = []
    L.append(txt_layer("THE MEASURE", MD(30), GREY, M, 210, 0.2, 1.0, tracking=10))
    # dynamic counter drawn in callback; reserve space y 270..520
    L.append(txt_layer("tokens before", SB(66), INK, M, 540, 0.9, 1.8))
    L.append(txt_layer("your first prompt.", SB(66), GREY, M, 622, 1.2, 2.1))
    cy, ch = 800, 760
    L.append(card_layer(M, cy, CW, ch, 1.4, 2.4))
    L.append(dots_layer(M + 48, cy + 44, 1.7, 2.5))
    L.append(txt_layer("audit", MO(30), FAINT, M + CW - 130, cy + 38, 1.7, 2.5))
    L.append(txt_layer("$ mcp-context-audit audit", MO(37), INK, M + 48, cy + 104, 1.9, 2.7))
    L.append(txt_layer("  realistic-stack.json", MO(37), GREY, M + 48, cy + 158, 2.1, 2.9))
    rows = [("github", "20 tools"), ("filesystem", "13 tools"),
            ("postgres", "3 tools"), ("brave-search", "2 tools"),
            ("memory", "7 tools")]
    for i, (n, c) in enumerate(rows):
        ry = cy + 252 + i * 76
        t0 = 2.7 + i * 0.55
        L.append(txt_layer(n, MO(38), INK, M + 48, ry, t0, t0 + 0.8, rise=14))
        L.append(txt_layer(c, MO(36), GREY, M + CW - 48 - int(ImageDraw.Draw(Image.new("RGBA",(4,4))).textlength(c, font=MO(36))),
                           ry + 2, t0, t0 + 0.8, rise=14))
        if i < 4:
            def rl(d): d.rectangle([0, 0, CW - 96, 2], fill=ROW_LINE + (255,))
            L.append(layer(CW - 96, 3, M + 48, ry + 62, t0, t0 + 0.8, rl, rise=0))
    L.append(txt_layer("10,242 tokens  ·  8.0% of 128k", MOB(37), INK,
                       M + 48, cy + 648, 5.6, 6.4))
    L.append(txt_layer("modelled stack, measured exactly", MO(28), FAINT,
                       M + 48, cy + 706, 5.9, 6.7))
    def dyn(d, lt):
        p = ease_io((lt - 0.5) / 2.0)
        val = int(round(10242 * p))
        a = int(255 * ease((lt - 0.3) / 0.8))
        if a > 0:
            d.text((M - 6, 268), f"{val:,}", font=SB(232), fill=INK + (a,))
    return BLACK, L, dyn

def big_stat(pct, word, sub_lines, cmd, card_fn, dyn_fn=None):
    L = []
    L.append(txt_layer(pct, SB(300), INK, M - 8, 250, 0.3, 1.3))
    L.append(txt_layer(word, SB(84), INK, M, 612, 0.9, 1.8))
    for i, s in enumerate(sub_lines):
        L.append(txt_layer(s, RG(46), GREY, M, 724 + i * 64, 1.3 + i * 0.3, 2.2 + i * 0.3))
    cy, ch = 940, 620
    L.append(card_layer(M, cy, CW, ch, 1.6, 2.6))
    L.append(dots_layer(M + 48, cy + 44, 1.9, 2.7))
    L.append(txt_layer(cmd, MO(36), INK, M + 48, cy + 104, 2.0, 2.8))
    card_fn(L, cy)
    return BLACK, L, dyn_fn

def scene3():
    def card(L, cy):
        L.append(txt_layer("before", MO(32), GREY, M + 48, cy + 210, 2.4, 3.2))
        L.append(txt_layer("10,242", MOB(36), INK, M + CW - 200, cy + 206, 2.4, 3.2))
        L.append(txt_layer("after compression", MO(32), GREY, M + 48, cy + 380, 3.0, 3.8))
        L.append(txt_layer("6,754", MOB(36), INK, M + CW - 170, cy + 376, 3.6, 4.4))
        L.append(txt_layer("3,488 tokens of savings, recounted.", MO(30), FAINT,
                           M + 48, cy + 530, 4.0, 4.8))
    def dyn(d, lt):
        bx, bw = M + 48, CW - 96
        a1 = ease((lt - 2.4) / 0.8)
        if a1 > 0:
            d.rounded_rectangle([bx, 940 + 272, bx + bw * a1, 940 + 272 + 34],
                                radius=17, fill=INK + (255,))
        a2 = ease((lt - 3.0) / 1.2)
        if a2 > 0:
            frac = 1 - 0.34 * ease_io((lt - 3.2) / 1.6)
            d.rounded_rectangle([bx, 940 + 442, bx + bw, 940 + 442 + 34],
                                radius=17, fill=(44, 44, 48, 255))
            d.rounded_rectangle([bx, 940 + 442, bx + bw * frac, 940 + 442 + 34],
                                radius=17, fill=GREY + (255,))
    return big_stat("34%", "compression.",
                    ["Schemas trimmed.", "Descriptions tightened."],
                    "$ mcp-context-audit compress", card, dyn)

def scene4():
    def card(L, cy):
        rows = [("search_files", "on demand"), ("create_issue", "on demand"),
                ("query", "on demand"), ("web_search", "on demand")]
        for i, (n, c) in enumerate(rows):
            ry = cy + 210 + i * 82
            t0 = 2.4 + i * 0.45
            L.append(txt_layer(n, MO(38), (170, 170, 176), M + 48, ry, t0, t0 + 0.8, rise=14))
            L.append(txt_layer(c, MO(32), FAINT, M + CW - 260, ry + 4, t0, t0 + 0.8, rise=14))
            if i < 3:
                def rl(d): d.rectangle([0, 0, CW - 96, 2], fill=ROW_LINE + (255,))
                L.append(layer(CW - 96, 3, M + 48, ry + 66, t0, t0 + 0.8, rl, rise=0))
        L.append(txt_layer("1,081 tokens upfront, of 10,242.", MOB(34), INK,
                           M + 48, cy + 538, 4.3, 5.1))
    return big_stat("89%", "deferred.",
                    ["One line upfront.", "Full schemas, when needed."],
                    "$ mcp-context-audit audit --deferred", card)

def scene5():
    L = []
    L.append(txt_layer("SECURITY SCAN", MD(30), GREY, M, 210, 0.2, 1.0, tracking=10))
    L.append(txt_layer("Scan for", SB(124), INK, M, 300, 0.4, 1.4))
    L.append(txt_layer("poisoned", SB(124), INK, M, 450, 0.8, 1.8))
    L.append(txt_layer("tools.", SB(124), GREY, M, 600, 1.2, 2.2))
    cy, ch = 860, 700
    L.append(card_layer(M, cy, CW, ch, 1.6, 2.6))
    L.append(dots_layer(M + 48, cy + 44, 1.9, 2.7))
    L.append(txt_layer("$ mcp-context-audit security", MO(36), INK, M + 48, cy + 104, 2.0, 2.8))
    rows = ["Hidden instructions", "Exfiltration directions",
            "Lookalike tool names", "Invisible characters"]
    for i, n in enumerate(rows):
        ry = cy + 206 + i * 88
        t0 = 2.5 + i * 0.5
        def check(d, ry=ry):
            d.ellipse([0, 0, 44, 44], outline=INK + (255,), width=3)
            d.line([12, 23, 20, 31], fill=INK + (255,), width=4)
            d.line([20, 31, 33, 14], fill=INK + (255,), width=4)
        L.append(layer(46, 46, M + 48, ry + 4, t0, t0 + 0.7, check, rise=0))
        L.append(txt_layer(n, RG(42), INK, M + 126, ry, t0, t0 + 0.8, rise=14))
    L.append(txt_layer("0 critical or high on the modelled stack.", MO(30), GREY,
                       M + 48, cy + 612, 4.8, 5.6))
    return BLACK, L, None

def scene6():
    L = []
    L.append(txt_layer("mcp-context-audit", SB(96), DARK, M, 620, 0.4, 1.6))
    L.append(txt_layer("Open source.", RG(52), DGREY, M, 762, 1.4, 2.4))
    def line(d): d.rectangle([0, 0, 120, 5], fill=DARK + (255,))
    L.append(layer(122, 7, M + 4, 900, 2.2, 3.2, line, rise=0))
    # day line syncs with VO at local ~5.0 (scene starts 28.2, VO 33.2)
    L.append(txt_layer("Day 2 of bullying GPUs", MD(56), DARK, M, 990, 4.9, 6.0))
    L.append(txt_layer("into doing useful work.", MD(56), DARK, M, 1068, 5.3, 6.4))
    return WHITE_BG, L, None

SCENES = [  # start, end, builder
    (0.0, 5.2, scene1), (5.2, 12.2, scene2), (12.2, 17.4, scene3),
    (17.4, 22.6, scene4), (22.6, 28.2, scene5), (28.2, 40.0, scene6),
]
BUILT = [(a, b, fn()) for a, b, fn in SCENES]
FADE = 0.7

def render_scene(idx, lt):
    bg, layers, dyn = BUILT[idx][2]
    frame = Image.new("RGBA", (W, H), bg + (255,))
    for lay in layers:
        lay.draw(frame, lt)
    if dyn:
        dyn(ImageDraw.Draw(frame), lt)
    # slow push-in 1.000 -> 1.035 over scene
    a, b = BUILT[idx][0], BUILT[idx][1]
    z = 1.0 + 0.035 * ease_io(lt / max(0.1, b - a))
    if z > 1.001:
        nw, nh = int(W * z), int(H * z)
        big = frame.resize((nw, nh), Image.BILINEAR)
        x0, y0 = (nw - W) // 2, (nh - H) // 2
        frame = big.crop((x0, y0, x0 + W, y0 + H))
    return frame.convert("RGB")

def frame_at(t):
    # fade to/from black at very start/end handled by scene reveals; crossfades between
    for i, (a, b, _) in enumerate(BUILT):
        if a <= t < b or i == len(BUILT) - 1:
            if i > 0 and t - a < FADE:
                prev = render_scene(i - 1, (BUILT[i - 1][1] - BUILT[i - 1][0]) + (t - a))
                cur = render_scene(i, t - a)
                return Image.blend(prev, cur, ease_io((t - a) / FADE))
            return render_scene(i, t - a)
    return render_scene(0, 0)

# ---------- audio ----------
SR = 48000
def build_audio():
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(TMP / "vo.mp3"),
                    "-ar", str(SR), "-ac", "1", str(TMP / "vo.wav")], check=True)
    with wave.open(str(TMP / "vo.wav")) as w:
        vo = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    # segments from silencedetect on the TTS render (same voice throughout)
    segs = [(0.00, 2.55), (3.10, 8.05), (8.93, 11.26), (11.95, 14.34),
            (14.81, 17.39), (18.00, 20.42), (21.08, 26.05)]
    starts = [1.2, 6.0, 13.0, 18.2, 23.4, 29.0, 33.2]
    mix = np.zeros((int(DUR * SR), 2), dtype=np.float32)
    for (s, e), at in zip(segs, starts):
        clip = vo[int(s * SR):int(e * SR)].copy()
        fade = int(0.03 * SR)
        clip[:fade] *= np.linspace(0, 1, fade); clip[-fade:] *= np.linspace(1, 0, fade)
        i0 = int(at * SR)
        mix[i0:i0 + len(clip), 0] += clip; mix[i0:i0 + len(clip), 1] += clip
    # sparse piano: slow arpeggios, Cmaj7 - Am7 - Fmaj7 - G6, one note / 1.6s
    chords = [[261.63, 329.63, 392.00, 493.88], [220.00, 261.63, 329.63, 392.00],
              [174.61, 220.00, 261.63, 329.63], [196.00, 246.94, 329.63, 392.00]]
    music = np.zeros(int(DUR * SR), dtype=np.float32)
    t_note, ci = 0.4, 0
    while t_note < DUR - 1.5:
        chord = chords[(ci // 4) % 4]
        freq = chord[ci % 4] * (2 if ci % 8 == 7 else 1)
        n = int(3.2 * SR); tt = np.arange(n) / SR
        tone = (np.sin(2 * np.pi * freq * tt) + 0.45 * np.sin(2 * np.pi * freq * 2 * tt)
                + 0.18 * np.sin(2 * np.pi * freq * 3 * tt)
                + 0.06 * np.sin(2 * np.pi * freq * 4.01 * tt))
        tone *= np.exp(-tt * 1.15) * np.minimum(1, tt / 0.008)
        i0 = int(t_note * SR)
        m = min(n, len(music) - i0)
        music[i0:i0 + m] += (tone[:m] * 0.16).astype(np.float32)
        t_note += 1.6; ci += 1
    # gentle ambient pad + simple reverb (two decaying delays)
    pad = np.zeros_like(music)
    for ci2, chord in enumerate(chords * 3):
        s0 = int(ci2 * 6.4 * SR); n = int(6.8 * SR)
        if s0 >= len(pad): break
        n = min(n, len(pad) - s0); tt = np.arange(n) / SR
        env = np.minimum(1, tt / 1.8) * np.minimum(1, (n / SR - tt) / 1.8)
        for f in chord[:3]:
            pad[s0:s0 + n] += (np.sin(2 * np.pi * f / 2 * tt) * 0.028 * env).astype(np.float32)
    music = music + pad
    for delay, g in [(0.23, 0.22), (0.41, 0.13)]:
        d = int(delay * SR); music[d:] += music[:-d] * g
    # fade music in/out, keep well under voice
    fi, fo = int(1.2 * SR), int(2.5 * SR)
    music[:fi] *= np.linspace(0, 1, fi); music[-fo:] *= np.linspace(1, 0, fo)
    mix[:, 0] += music; mix[:, 1] += music * 0.96
    peak = np.max(np.abs(mix))
    if peak > 0.89: mix *= 0.89 / peak
    with wave.open(str(TMP / "mix.wav"), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((mix * 32767).astype(np.int16).tobytes())

def main():
    build_audio()
    out = HERE / "launch-v2.mp4"
    cmd = ["ffmpeg", "-y", "-v", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", str(TMP / "mix.wav"),
           "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p",
           "-profile:v", "high", "-level", "4.1",
           "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
           "-t", str(DUR), "-movflags", "+faststart", str(out)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    n = int(DUR * FPS)
    for i in range(n):
        p.stdin.write(frame_at(i / FPS).tobytes())
        if i % 150 == 0: print(f"frame {i}/{n}", flush=True)
    p.stdin.close(); p.wait()
    assert p.returncode == 0, p.returncode
    # cover: black, huge number (frame from scene 2 end state, composed clean)
    cover = Image.new("RGB", (W, H), BLACK)
    d = ImageDraw.Draw(cover)
    d.text((M, 210), "M C P   C O N T E X T   A U D I T", font=MD(30), fill=GREY)
    d.text((M - 6, 420), "10,242", font=SB(252), fill=INK)
    d.text((M, 730), "tokens before", font=SB(72), fill=INK)
    d.text((M, 820), "your first prompt.", font=SB(72), fill=GREY)
    d.rectangle([M + 4, 990, M + 124, 995], fill=INK)
    d.text((M, 1060), "34% compression.  89% deferred.", font=RG(46), fill=GREY)
    d.text((M, 1130), "Scanned for poisoned tools.", font=RG(46), fill=GREY)
    d.text((M, 1620), "Day 2 of bullying GPUs", font=MD(48), fill=INK)
    d.text((M, 1688), "into doing useful work.", font=MD(48), fill=GREY)
    cover.save(HERE / "cover-v2.jpg", quality=92)
    print("done", out)

if __name__ == "__main__":
    main()
