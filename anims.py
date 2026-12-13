# -*- coding: utf-8 -*-
"""Процедурные анимации для низа ролика (рисуются кодом, без чужих видео)."""
import math, random, colorsys, subprocess
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageChops

TAU = math.pi * 2


def col(h, s=1.0, v=1.0):
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, max(0, min(1, s)), max(0, min(1, v)))
    return int(r * 255), int(g * 255), int(b * 255)


def pal(h):
    h = np.asarray(h, dtype=np.float32)[..., None]
    return (255 * (0.5 + 0.5 * np.cos(TAU * (h + np.array([0.0, 0.33, 0.67], dtype=np.float32))))).clip(0, 255).astype(np.uint8)


def vgrad(W, H, top, bot):
    t = np.linspace(0, 1, H, dtype=np.float32)[:, None, None]
    a = np.array(top, np.float32)[None, None, :]
    b = np.array(bot, np.float32)[None, None, :]
    arr = (a + (b - a) * t) * np.ones((1, W, 1), np.float32)
    return Image.fromarray(arr.astype(np.uint8), "RGB")


class Stepper:
    def __init__(self, step, dt=1 / 60):
        self.step, self.dt, self.t = step, dt, 0.0

    def to(self, t):
        while self.t + self.dt <= t + 1e-9:
            self.step(self.dt)
            self.t += self.dt


def _bounce(p, v, r, cx, cy, R):
    dx, dy = p[0] - cx, p[1] - cy
    dist = math.hypot(dx, dy)
    lim = R - r
    if dist > lim and dist > 0:
        nx, ny = dx / dist, dy / dist
        dot = v[0] * nx + v[1] * ny
        if dot > 0:
            v[0] -= 2 * dot * nx
            v[1] -= 2 * dot * ny
        p[0], p[1] = cx + nx * lim, cy + ny * lim
        return True, math.atan2(dy, dx)
    return False, 0


def a_rings(W, H, rng):
    cx, cy, R = W / 2, H / 2, min(W, H) * 0.46
    n, base = 8, rng.random()
    bg = vgrad(W, H, (6, 4, 18), (14, 6, 30))

    def draw(t):
        im = bg.copy()
        d = ImageDraw.Draw(im)
        for i in range(n):
            r = R * (0.22 + 0.78 * (i + 1) / n)
            ang = (t * 38 * (1 if i % 2 else -1) * (0.6 + i * 0.14)) % 360
            d.arc([cx - r, cy - r, cx + r, cy + r], ang + 25, ang + 335, fill=col(base + i * 0.07), width=11)
        k = math.sin(t * 1.7) * 0.5 + 0.5
        rb, a = R * (0.08 + 0.86 * k), t * 2.4
        bx, by = cx + rb * math.cos(a), cy + rb * math.sin(a)
        d.ellipse([bx - 24, by - 24, bx + 24, by + 24], fill=(255, 255, 255))
        return im
    return draw


def a_grow(W, H, rng):
    cx, cy, R = W / 2, H / 2, min(W, H) * 0.44
    s = {"p": [cx - R * 0.3, cy - R * 0.3], "v": [420.0, -150.0], "r": 16.0, "h": rng.random(), "rip": [], "trail": [], "t": 0.0}
    bg = vgrad(W, H, (10, 8, 24), (26, 10, 42))

    def step(dt):
        s["t"] += dt
        s["v"][1] += 520 * dt
        s["p"][0] += s["v"][0] * dt
        s["p"][1] += s["v"][1] * dt
        hit, _ = _bounce(s["p"], s["v"], s["r"], cx, cy, R)
        sp = math.hypot(*s["v"])
        if hit:
            s["r"] += 5
            s["h"] += 0.06
            s["rip"].append((s["t"], s["h"]))
            if s["r"] > R * 0.34:
                s["r"] = 16.0
        if sp > 1e-6:
            f = min(950 / sp, max(1.0, 520 / sp)) if (sp < 520 or sp > 950) else 1.0
            s["v"][0] *= f
            s["v"][1] *= f
        s["trail"].append((s["p"][0], s["p"][1], s["r"], s["h"]))
        s["trail"] = s["trail"][-22:]
    st = Stepper(step)

    def draw(t):
        st.to(t)
        im = bg.copy()
        d = ImageDraw.Draw(im)
        d.ellipse([cx - R, cy - R, cx + R, cy + R], outline=col(s["h"]), width=9)
        for t0, h in s["rip"][-6:]:
            age = s["t"] - t0
            if 0 < age < 0.8:
                rr = R + age * 140
                d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=col(h, 1, 1 - age / 0.8), width=5)
        tr = s["trail"]
        for i, (x, y, r, h) in enumerate(tr):
            a = (i + 1) / len(tr)
            rr = r * (0.4 + 0.6 * a)
            d.ellipse([x - rr, y - rr, x + rr, y + rr], fill=col(h, 0.9, 0.25 + 0.75 * a))
        x, y, r, _ = tr[-1]
        d.ellipse([x - r * 0.45, y - r * 0.45, x + r * 0.45, y + r * 0.45], fill=(255, 255, 255))
        return im
    return draw


def a_balls(W, H, rng):
    cx, cy, R, n = W / 2, H / 2, min(W, H) * 0.44, 9
    balls = []
    for i in range(n):
        a, sp, ang = rng.random() * TAU, 260 + rng.random() * 160, rng.random() * TAU
        balls.append({"p": [cx + math.cos(a) * R * 0.5, cy + math.sin(a) * R * 0.5], "v": [sp * math.cos(ang), sp * math.sin(ang)], "h": i / n, "r": 20 + rng.random() * 10})
    rips, s = [], {"t": 0.0}
    bg = vgrad(W, H, (8, 8, 22), (20, 8, 36))

    def step(dt):
        s["t"] += dt
        for b in balls:
            b["p"][0] += b["v"][0] * dt
            b["p"][1] += b["v"][1] * dt
            hit, ang = _bounce(b["p"], b["v"], b["r"], cx, cy, R)
            if hit:
                rips.append((s["t"], ang, b["h"]))
    st = Stepper(step)

    def draw(t):
        st.to(t)
        im = bg.copy()
        d = ImageDraw.Draw(im)
        d.ellipse([cx - R, cy - R, cx + R, cy + R], outline=(90, 90, 130), width=6)
        for t0, ang, h in rips[-30:]:
            age = s["t"] - t0
            if 0 < age < 0.7:
                x, y, rr = cx + R * math.cos(ang), cy + R * math.sin(ang), age * 170
                d.ellipse([x - rr, y - rr, x + rr, y + rr], outline=col(h, 1, 1 - age / 0.7), width=5)
        for b in balls:
            x, y, r = b["p"][0], b["p"][1], b["r"]
            d.ellipse([x - r, y - r, x + r, y + r], fill=col(b["h"] + s["t"] * 0.05))
        return im
    return draw


def a_parkour(W, H, rng):
    N, gap, T = 400, 330, 0.75
    hs = [H * (0.5 + 0.22 * rng.random()) for _ in range(N)]
    hues = [rng.random() + i * 0.07 for i in range(N)]
    bg = vgrad(W, H, (40, 20, 90), (210, 90, 170))

    def draw(t):
        i = int(t / T)
        f = t / T - i
        y0, y1 = hs[i % N], hs[(i + 1) % N]
        bx = i * gap + gap * f
        by = y0 + (y1 - y0) * f - 4 * 190 * f * (1 - f)
        cam = bx - W * 0.32
        im = bg.copy()
        d = ImageDraw.Draw(im)
        first = int(cam // gap) - 1
        for j in range(first, first + W // gap + 4):
            jj = j % N
            px, top = j * gap - cam, hs[jj]
            d.rounded_rectangle([px - 110, top, px + 110, H + 50], radius=18, fill=col(hues[jj], 0.55, 0.95))
            d.rectangle([px - 110, top, px + 110, top + 16], fill=col(hues[jj], 0.3, 1))
        sx, r = bx - cam, 34
        by -= r
        d.ellipse([sx - r, by - r, sx + r, by + r], fill=(255, 255, 255))
        d.ellipse([sx - r * 0.5, by - r * 0.55, sx - r * 0.1, by - r * 0.15], fill=(255, 190, 230))
        return im
    return draw


def a_road(W, H, rng):
    hz, cx = int(H * 0.42), W / 2
    base = vgrad(W, H, (20, 5, 60), (255, 80, 160))
    ground = vgrad(W, H - hz, (30, 4, 50), (8, 2, 20))
    base.paste(ground, (0, hz))
    sun = vgrad(380, 380, (255, 240, 90), (255, 60, 150))
    m = Image.new("L", (380, 380), 0)
    md = ImageDraw.Draw(m)
    md.ellipse([0, 0, 379, 379], fill=255)
    for k in range(7):
        y = 190 + k * 28
        md.rectangle([0, y, 380, y + 2 + k * 2], fill=0)
    base.paste(sun, (int(cx - 190), hz - 300), m)
    ImageDraw.Draw(base).rectangle([0, hz, W, hz + 3], fill=(255, 120, 220))
    hue = rng.random() * 0.1

    def draw(t):
        im = base.copy()
        d = ImageDraw.Draw(im)
        for k in range(14):
            z = (k + (t * 0.9) % 1) / 14
            y = hz + (H - hz) * z ** 2.2
            d.line([(0, y), (W, y)], fill=(255, 60, 200), width=int(2 + 9 * z))
        for k in range(-8, 9):
            d.line([(cx, hz), (cx + k * W * 0.22, H)], fill=(80, 200, 255), width=3)
        b = abs(math.sin(t * 3.2))
        x, y, r = cx + math.sin(t * 1.1) * W * 0.18, H * 0.78 - b * H * 0.2, 46
        sh = 1 - 0.5 * b
        d.ellipse([x - r * sh, H * 0.84 - 10, x + r * sh, H * 0.84 + 10], fill=(10, 0, 30))
        d.ellipse([x - r, y - r, x + r, y + r], fill=col(0.55 + hue, 0.25, 1))
        d.ellipse([x - r * 0.5, y - r * 0.6, x - r * 0.05, y - r * 0.15], fill=(255, 255, 255))
        return im
    return draw


def a_tiles(W, H, rng):
    gx = 10
    size = W // gx
    gy = H // size + 1
    xx, yy = np.meshgrid(np.arange(gx), np.arange(gy))
    off = rng.random()

    def draw(t):
        h = (xx * 0.06 + yy * 0.05 + t * 0.12 + off) % 1
        v = 0.65 + 0.35 * np.sin(xx * 0.9 + yy * 0.7 + t * 2.2)
        rgb = (pal(h) * v[..., None]).astype(np.uint8)
        im = Image.fromarray(rgb, "RGB").resize((gx * size, gy * size), Image.NEAREST).crop((0, 0, W, H))
        d = ImageDraw.Draw(im)
        for x in range(gx + 1):
            d.line([(x * size, 0), (x * size, H)], fill=(16, 16, 28), width=8)
        for y in range(gy + 1):
            d.line([(0, y * size), (W, y * size)], fill=(16, 16, 28), width=8)
        return im
    return draw


def a_aurora(W, H, rng):
    lw = 108
    lh = max(2, int(lw * H / W))
    X, Y = np.meshgrid(np.linspace(0, 1, lw, dtype=np.float32), np.linspace(0, 1, lh, dtype=np.float32))
    off = rng.random()

    def draw(t):
        h = 0.5 + off * 0.2 + 0.18 * np.sin(X * 4 + t * 0.5) + 0.12 * np.sin(Y * 5 - t * 0.4 + np.sin(X * 3 + t * 0.3) * 2)
        v = 0.45 + 0.35 * np.sin(Y * 3 + X * 2 + t * 0.35) + 0.2 * np.sin(X * 7 - t * 0.5)
        rgb = (pal(h) * np.clip(v + 0.2, 0.3, 1)[..., None]).astype(np.uint8)
        return Image.fromarray(rgb, "RGB").resize((W, H), Image.BICUBIC)
    return draw


def a_lava(W, H, rng):
    lw = 108
    lh = max(2, int(lw * H / W))
    X, Y = np.meshgrid(np.linspace(0, 1, lw, dtype=np.float32), np.linspace(0, H / W, lh, dtype=np.float32))
    bl = [(rng.random() * 6, 0.4 + rng.random() * 0.5, 0.35 + rng.random() * 0.5, 0.009 + rng.random() * 0.008) for _ in range(7)]
    bgc = np.array(vgrad(lw, lh, (30, 8, 60), (70, 10, 70)), np.float32)

    def draw(t):
        f = np.zeros_like(X)
        for ph, sp, sy, rad in bl:
            bx = 0.5 + 0.36 * math.sin(t * 0.35 * sp + ph)
            by = (H / W) * (0.5 + 0.42 * math.sin(t * 0.3 * sy + ph * 1.7))
            f += rad / ((X - bx) ** 2 + (Y - by) ** 2 + 1e-4)
        m = np.clip((f - 0.9) * 2.5, 0, 1)[..., None]
        blob = pal(0.92 + np.clip(f, 0, 3) * 0.03 + t * 0.02).astype(np.float32)
        rgb = (bgc * (1 - m) + blob * m).clip(0, 255).astype(np.uint8)
        return Image.fromarray(rgb, "RGB").resize((W, H), Image.BICUBIC)
    return draw


def a_bubbles(W, H, rng):
    bs = [(rng.random() * W, 18 + rng.random() * 55, 40 + rng.random() * 90, rng.random() * TAU, rng.random() * 2000) for _ in range(42)]
    bg = vgrad(W, H, (10, 30, 70), (30, 130, 170))

    def draw(t):
        im = bg.copy()
        d = ImageDraw.Draw(im)
        for x0, r, sp, ph, off in bs:
            y = H + r - ((t * sp + off) % (H + 2 * r))
            x = x0 + math.sin(t * 0.8 + ph) * 28
            d.ellipse([x - r, y - r, x + r, y + r], outline=(200, 238, 255), width=3)
            d.arc([x - r * 0.65, y - r * 0.65, x + r * 0.65, y + r * 0.65], 200, 260, fill=(255, 255, 255), width=4)
        return im
    return draw


def a_waves(W, H, rng):
    bg = vgrad(W, H, (255, 150, 100), (90, 40, 130))
    xs = np.arange(0, W + 24, 24)
    off = rng.random()
    layers = [(0.42 + i * 0.1, 30 + i * 8, 0.004 + i * 0.0015, 0.5 + i * 0.25, i) for i in range(5)]

    def draw(t):
        im = bg.copy()
        d = ImageDraw.Draw(im)
        for y0, amp, fr, sp, i in layers:
            ys = H * y0 + amp * np.sin(xs * fr * TAU / 3 + t * sp + i * 1.3) + amp * 0.4 * np.sin(xs * fr * 2.3 + t * sp * 1.4)
            pts = list(zip(xs.tolist(), ys.tolist())) + [(W, H), (0, H)]
            d.polygon(pts, fill=col(0.72 + off * 0.05 + i * 0.03, 0.55, 0.95 - i * 0.14))
        return im
    return draw


def a_tunnel(W, H, rng):
    cx, cy, base = W / 2, H / 2, rng.random()
    bg = Image.new("RGB", (W, H), (6, 6, 14))

    def draw(t):
        im = bg.copy()
        d = ImageDraw.Draw(im)
        ph = (t * 0.9) % 1
        for i in range(18, -1, -1):
            sc = 40 * 1.3 ** (i - ph)
            if sc > W * 1.3:
                continue
            a = math.radians(t * 18 + i * 7)
            pts = [(cx + sc * (sx * math.cos(a) - sy * math.sin(a)), cy + sc * (sx * math.sin(a) + sy * math.cos(a)))
                   for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1), (-1, -1))]
            d.line(pts, fill=col(base + i * 0.06 + t * 0.1), width=max(3, int(sc * 0.05)), joint="curve")
        return im
    return draw


def a_stars(W, H, rng):
    cx, cy = W / 2, H / 2
    st = [(rng.uniform(-1, 1), rng.uniform(-1, 1), rng.random(), rng.random()) for _ in range(240)]
    bg = vgrad(W, H, (4, 4, 14), (14, 6, 32))

    def draw(t):
        im = bg.copy()
        d = ImageDraw.Draw(im)
        for x, y, z0, h in st:
            z = (z0 - t * 0.35) % 1
            k = 0.12 / (z + 0.04)
            k2 = 0.12 / (z + 0.04 + 0.035)
            x1, y1 = cx + x * W * 0.5 * k, cy + y * H * 0.5 * k
            x2, y2 = cx + x * W * 0.5 * k2, cy + y * H * 0.5 * k2
            b = max(0.15, 1 - z)
            d.line([(x2, y2), (x1, y1)], fill=col(0.55 + h * 0.2, 0.35, b), width=max(1, int(1 + 5 * (1 - z))))
        return im
    return draw


def a_spiro(W, H, rng):
    cx, cy, R = W / 2, H / 2, min(W, H) * 0.45
    bg = vgrad(W, H, (8, 6, 18), (16, 6, 30))
    off = rng.random()

    def draw(t):
        im = bg.copy()
        d = ImageDraw.Draw(im)
        k = 3 + 2 * math.sin(t * 0.2)
        for layer in range(3):
            pts = []
            for i in range(361):
                th = i / 360 * TAU * 2
                r = R * (0.55 + 0.45 * math.cos(k * th + t * 0.6 + layer * 0.7)) * (1 - 0.12 * layer)
                a = th + t * 0.15 * (1 if layer % 2 else -1)
                pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
            for seg in range(0, 360, 6):
                d.line(pts[seg:seg + 7], fill=col(off + seg / 360 + t * 0.1 + layer * 0.1), width=6)
        return im
    return draw


CATS = {
    "Залипательные": [("Шарик и кольца", a_rings, True), ("Растущий шарик", a_grow, True), ("Шарики в круге", a_balls, True),
                      ("Паркур по блокам", a_parkour, False), ("Бегущий шарик", a_road, True), ("Цветные плитки", a_tiles, False)],
    "Спокойные фоны": [("Северное сияние", a_aurora, False), ("Лавалампа", a_lava, False), ("Пузыри", a_bubbles, False), ("Волны", a_waves, False)],
    "От меня": [("Туннель", a_tunnel, True), ("Звёздный полёт", a_stars, True), ("Спирограф", a_spiro, True)],
}
REG = {n: (f, g) for items in CATS.values() for n, f, g in items}


def make(name, W, H, seed=None):
    f, g = REG[name]
    return f(W, H, random.Random(seed)), g


def frame(draw, glow, t):
    sm = draw(t).reduce(2)
    if glow:
        sm = ImageChops.screen(sm, sm.filter(ImageFilter.GaussianBlur(5)))
    return sm


def gen_video(name, seconds, bot_h, out, ffmpeg, seed=None, flags=0):
    H = max(4, bot_h // 4 * 4)
    draw, glow = make(name, 1080, H, seed)
    w, h = 540, H // 2
    cmd = [ffmpeg, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", "30", "-i", "-",
           "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", out]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=flags)
    try:
        for i in range(int(seconds * 30)):
            p.stdin.write(frame(draw, glow, i / 30).tobytes())
    except BrokenPipeError:
        pass
    finally:
        try:
            p.stdin.close()
        except Exception:
            pass
        p.wait()
    if p.returncode:
        raise RuntimeError("Не удалось нарисовать анимацию")
    return out
