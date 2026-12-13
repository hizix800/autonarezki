# -*- coding: utf-8 -*-
"""Нарезки со стримов: стрим сверху, ASMR снизу, вебка где нужно (9:16)."""
import os, sys, io, re, glob, queue, random, subprocess, threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import numpy as np
from PIL import Image, ImageTk, ImageDraw, ImageFont, ImageFilter
import imageio_ffmpeg
import anims

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
HOME = os.path.join(os.path.expanduser("~"), "NarezkiStreamov")
WORK = os.path.join(HOME, "work")
for _d in (WORK, os.path.join(HOME, "asmr"), os.path.join(HOME, "clips")):
    os.makedirs(_d, exist_ok=True)
CW, CH = 1080, 1920
POSITIONS = {"Без вебки": "off", "Сверху слева": "top-left", "Сверху справа": "top-right",
             "Снизу слева (стрима)": "bottom-left", "Снизу справа (стрима)": "bottom-right",
             "На стыке слева": "seam-left", "На стыке по центру": "seam-center", "На стыке справа": "seam-right"}


BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
FONTS = {"Montserrat": ("Montserrat.ttf", 800), "Rubik": ("Rubik.ttf", 800), "Russo One": ("RussoOne-Regular.ttf", None),
         "Press Start 2P": ("PressStart2P-Regular.ttf", None), "Lobster": ("Lobster-Regular.ttf", None), "Raleway": ("Raleway.ttf", 800)}
OUTLINES = {"Красный": "#e53030", "Розовый": "#ff4f8b", "Чёрный": "#000000", "Синий": "#2f6bff", "Фиолетовый": "#8a3ffc", "Жёлтый": "#ffc21a"}
M = 30
MY = "__my__"


def load_font(name, size):
    fn, w = FONTS.get(name, FONTS["Montserrat"])
    ft = ImageFont.truetype(os.path.join(BASE, "fonts", fn), int(size))
    if w:
        try:
            ft.set_variation_by_axes([w])
        except Exception:
            pass
    return ft


def caption_image(text, font_name, size_pct, outline):
    """Картинка с надписью (RGBA) для наложения на ролик."""
    size = 80 * size_pct / 100
    ft = load_font(font_name, size)
    stroke = max(2, int(size * 0.12))
    maxw = CW - 100
    lines, cur = [], ""
    for word in text.split():
        t = (cur + " " + word).strip()
        if ft.getlength(t) <= maxw or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    lh = int(size * 1.15)
    w = int(max(ft.getlength(l) for l in lines)) + stroke * 2 + 20
    h = lh * len(lines) + stroke * 2 + 20
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    for i, l in enumerate(lines):
        d.text((w / 2, 10 + stroke + i * lh), l, font=ft, fill="white", anchor="ma", stroke_width=stroke, stroke_fill=outline)
    return im


def cap_y(h, pos_pct):
    return int(max(0, min(CH - h, pos_pct / 100 * CH - h / 2)))


def cam_xy(pos, w, h, top_h):
    return {"top-left": (M, M), "top-right": (CW - w - M, M), "bottom-left": (M, top_h - h - M),
            "bottom-right": (CW - w - M, top_h - h - M), "seam-left": (M, top_h - h // 2),
            "seam-center": ((CW - w) // 2, top_h - h // 2), "seam-right": (CW - w - M, top_h - h // 2)}[pos]


def _cover(im, w, h):
    s = max(w / im.width, h / im.height)
    im = im.resize((max(w, int(im.width * s)), max(h, int(im.height * s))))
    x, y = (im.width - w) // 2, (im.height - h) // 2
    return im.crop((x, y, x + w, y + h))


def compose_preview(stream, asmr, o, text):
    """Макет ролика 1080x1920 для предпросмотра (повторяет раскладку ffmpeg)."""
    top_h = int(CH * o["top_ratio"]) // 2 * 2
    out = Image.new("RGB", (CW, CH), (21, 23, 28))
    if o["mode"] == "fill":
        out.paste(_cover(stream, CW, top_h), (0, 0))
    else:
        out.paste(_cover(stream, CW, top_h).filter(ImageFilter.GaussianBlur(25)), (0, 0))
        fg = stream.resize((CW, int(stream.height * CW / stream.width)))
        out.paste(fg, (0, (top_h - fg.height) // 2))
    if asmr is not None:
        out.paste(_cover(asmr, CW, CH - top_h), (0, top_h))
    if o["cam_pos"] != "off":
        cx, cy, cw, chh = o["cam_src"]
        cam = stream.crop((int(cx * stream.width), int(cy * stream.height), int((cx + cw) * stream.width), int((cy + chh) * stream.height)))
        w = int(o["cam_width"])
        cam = cam.resize((w, max(2, int(cam.height * w / max(1, cam.width)))))
        out.paste(cam, cam_xy(o["cam_pos"], w, cam.height, top_h))
    if text.strip():
        c = caption_image(text, o["font"], o["cap_size"], o["outline"])
        out.paste(c, ((CW - c.width) // 2, cap_y(c.height, o["cap_pos"])), c)
    return out


def run(cmd, **kw):
    return subprocess.run(cmd, creationflags=NOWIN, **kw)


def hms(s):
    s = int(s)
    return f"{s//3600}:{s%3600//60:02d}:{s%60:02d}"


def parse_t(s):
    s = (s or "").strip()
    if not s:
        return None
    p = [float(x) for x in s.split(":")]
    return sum(v * 60 ** i for i, v in enumerate(reversed(p)))


def duration(path):
    r = run([FFMPEG, "-hide_banner", "-i", path], capture_output=True, text=True, errors="replace")
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", r.stderr)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0


def download(url, start, end, max_h, log):
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import download_range_func
    for f in glob.glob(os.path.join(WORK, "stream.*")):
        os.remove(f)
    last = [-10]

    def hook(d):
        if d.get("status") == "downloading":
            tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if tot:
                p = int(d.get("downloaded_bytes", 0) * 100 / tot)
                if p >= last[0] + 10:
                    last[0] = p
                    log(f"Скачивание: {p}%")
    opts = {"format": f"bv*[height<={max_h}]+ba/b[height<={max_h}]/b", "noplaylist": True,
            "merge_output_format": "mp4", "outtmpl": os.path.join(WORK, "stream.%(ext)s"),
            "ffmpeg_location": FFMPEG, "quiet": True, "no_warnings": True, "progress_hooks": [hook]}
    s, e = parse_t(start), parse_t(end)
    if s is not None or e is not None:
        opts["download_ranges"] = download_range_func(None, [(s or 0, e or 10 ** 7)])
        opts["force_keyframes_at_cuts"] = True
    with YoutubeDL(opts) as y:
        y.download([url])
    files = [f for f in glob.glob(os.path.join(WORK, "stream.*")) if not f.endswith((".part", ".ytdl"))]
    if not files:
        raise RuntimeError("Не удалось скачать. Проверь ссылку: стрим должен быть закончен и открываться без входа.")
    return files[0]


def get_frame(video, t):
    r = run([FFMPEG, "-v", "error", "-ss", str(t), "-i", video, "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
            capture_output=True)
    return Image.open(io.BytesIO(r.stdout)).convert("RGB")


def _z(x):
    return (x - x.mean()) / (x.std() + 1e-9)


def _smooth(x, k):
    return np.convolve(x, np.ones(k) / k, mode="same")


def audio_rms(path, sr=4000):
    raw = run([FFMPEG, "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
              capture_output=True).stdout
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768
    n = len(a) // sr
    return np.sqrt((a[:n * sr].reshape(n, sr) ** 2).mean(1))


def motion(path):
    raw = run([FFMPEG, "-v", "error", "-i", path, "-an", "-vf", "fps=1,scale=64:36,format=gray", "-f", "rawvideo", "-"],
              capture_output=True).stdout
    f = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 36 * 64).astype(np.float32)
    return np.concatenate([[0], np.abs(np.diff(f, axis=0)).mean(1)])


def find_moments(video, clips, L, gap, use_motion, log):
    log("Анализирую звук...")
    a = _smooth(audio_rms(video), 3)
    score = _z(a) + 0.7 * _z(a - _smooth(a, 31))
    if use_motion:
        log("Анализирую движение (долго на длинных записях)...")
        m = motion(video)
        n = min(len(score), len(m))
        score = score[:n] + 0.5 * _z(_smooth(m[:n], 3))
    if len(score) <= L:
        L = max(5, len(score) - 1)
    ws = np.convolve(score, np.ones(L), mode="valid")
    picked = []
    for i in np.argsort(-ws):
        if all(abs(i - j) >= L + gap for j in picked):
            picked.append(int(i))
        if len(picked) >= clips:
            break
    res = []
    for i in picked:
        p = i + int(np.argmax(score[i:i + L]))
        res.append((max(0, p - int(0.4 * L)), L, float(ws[i] / L)))
    res.sort(key=lambda t: -t[2])
    return res


def build_cmd(video, st, ln, out, bottom, o, cap=None):
    top_h = int(CH * o["top_ratio"]) // 2 * 2
    bot_h = CH - top_h
    cam_on = o["cam_pos"] != "off"
    pos = {"top-left": (f"{M}", f"{M}"), "top-right": (f"W-w-{M}", f"{M}"),
           "bottom-left": (f"{M}", f"{top_h}-h-{M}"), "bottom-right": (f"W-w-{M}", f"{top_h}-h-{M}"),
           "seam-left": (f"{M}", f"{top_h}-h/2"), "seam-center": ("(W-w)/2", f"{top_h}-h/2"),
           "seam-right": (f"W-w-{M}", f"{top_h}-h/2")}
    fit = o["mode"] == "fit"
    names = ["a"] + (["b"] if fit else []) + (["c"] if cam_on else [])
    g = (f"[0:v]split={len(names)}" + "".join(f"[{n}]" for n in names) + ";") if len(names) > 1 else "[0:v]null[a];"
    if fit:
        g += (f"[a]scale={CW}:{top_h}:force_original_aspect_ratio=increase,crop={CW}:{top_h},boxblur=25:3[bg];"
              f"[b]scale={CW}:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2[top];")
    else:
        g += f"[a]scale={CW}:{top_h}:force_original_aspect_ratio=increase,crop={CW}:{top_h}[top];"
    g += f"[1:v]scale={CW}:{bot_h}:force_original_aspect_ratio=increase,crop={CW}:{bot_h},setsar=1[bot];[top][bot]vstack[base];"
    if cam_on:
        x, y = pos[o["cam_pos"]]
        cx, cy, cw, chh = o["cam_src"]
        g += (f"[c]crop=iw*{cw:.4f}:ih*{chh:.4f}:iw*{cx:.4f}:ih*{cy:.4f},scale={int(o['cam_width'])}:-2[cam];"
              f"[base][cam]overlay={x}:{y}[v0];")
    else:
        g += "[base]null[v0];"
    if cap:
        g += f"[v0][2:v]overlay=(W-w)/2:{cap[1]}[v]"
    else:
        g += "[v0]null[v]"
    cmd = [FFMPEG, "-y", "-v", "error", "-ss", str(st), "-t", str(ln), "-i", video]
    cmd += (["-stream_loop", "-1", "-i", bottom] if bottom else
            ["-f", "lavfi", "-i", f"color=c=0x15171c:s={CW}x{bot_h}:r=30"])
    if cap:
        cmd += ["-loop", "1", "-i", cap[0]]
    cmd += ["-filter_complex", g, "-map", "[v]", "-map", "0:a?", "-t", str(ln), "-r", "30", "-c:v", "libx264",
            "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
            "-movflags", "+faststart", out]
    return cmd


def render(video, moments, idxs, o, log):
    os.makedirs(o["out_dir"], exist_ok=True)
    asmr = []
    for ext in ("mp4", "mov", "mkv", "webm"):
        asmr += glob.glob(os.path.join(o["asmr_dir"], "*." + ext))
    sel = list(o.get("bg_sel") or [MY])
    if sel == [MY] and not asmr:
        log("В папке ASMR нет видео, снизу будет тёмный фон.")
    top_h = int(CH * o["top_ratio"]) // 2 * 2
    done = []
    for k in idxs:
        st, ln, _ = moments[k]
        out = os.path.join(o["out_dir"], f"clip_{k+1}_{hms(st).replace(':', '-')}.mp4")
        text = "" if o["cap_mode"] == "none" else (o["cap_all"] if o["cap_mode"] == "all" else o["captions"].get(k, ""))
        cap = None
        if text.strip():
            im = caption_image(text, o["font"], o["cap_size"], o["outline"])
            png = os.path.join(WORK, f"cap_{k}.png")
            im.save(png)
            cap = (png, cap_y(im.height, o["cap_pos"]))
        choice = random.choice(sel)
        bottom = None
        try:
            if choice == MY:
                bottom = random.choice(asmr) if asmr else None
            else:
                log(f"Рисую анимацию «{choice}» для ролика {k+1}...")
                bottom = anims.gen_video(choice, ln, CH - top_h, os.path.join(WORK, f"anim_{k}.mp4"), FFMPEG, random.random(), NOWIN)
        except Exception as e:
            log(f"Анимация не получилась ({e}), снизу будет тёмный фон.")
        log(f"Собираю ролик {k+1}: с {hms(st)} ...")
        r = run(build_cmd(video, st, ln, out, bottom, o, cap), capture_output=True, text=True, errors="replace")
        if r.returncode:
            log("Ошибка сборки: " + r.stderr[-400:])
        else:
            done.append(out)
            log("  готово: " + out)
    return done


class App(tk.Tk):
    BG, FG, ACC, PANEL = "#15171c", "#eceef3", "#ff4f8b", "#1f232b"

    def __init__(self):
        super().__init__()
        self.title("Нарезки со стримов")
        self.geometry("1180x800")
        self.configure(bg=self.BG)
        self.q = queue.Queue()
        self.video = None
        self.moments = []
        self.captions = {}
        self.cur_idx = None
        self.img = None
        self.stream_img = None
        self.asmr_img = None
        self._asmr_dir = None
        self._pv_job = None
        self._lock = False
        self.rect = (0.75, 0.72, 0.25, 0.28)
        self._style()
        self._ui()
        self.after(100, self._pump)
        self.after(300, self.update_preview)

    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=self.BG, foreground=self.FG, fieldbackground=self.PANEL, bordercolor=self.PANEL)
        s.configure("TButton", background=self.PANEL, padding=6)
        s.map("TButton", background=[("active", "#2a2f3a")])
        s.configure("Accent.TButton", background=self.ACC, foreground="white", padding=8)
        s.map("Accent.TButton", background=[("active", "#ff7aa8"), ("disabled", "#3a2a33")])
        s.configure("Treeview", background=self.PANEL, fieldbackground=self.PANEL, foreground=self.FG, rowheight=24)
        s.configure("Treeview.Heading", background="#2a2f3a", foreground=self.FG)
        s.configure("TCombobox", fieldbackground=self.PANEL, background=self.PANEL, foreground=self.FG, arrowcolor=self.FG)
        s.map("TCombobox", fieldbackground=[("readonly", self.PANEL)], foreground=[("readonly", self.FG)],
              selectbackground=[("readonly", self.PANEL)], selectforeground=[("readonly", self.FG)])
        s.configure("TLabelframe", background=self.BG)
        s.configure("TLabelframe.Label", background=self.BG, foreground="#9aa3b8")
        s.configure("TNotebook", background=self.BG, borderwidth=0)
        s.configure("TNotebook.Tab", background=self.PANEL, foreground=self.FG, padding=(18, 8))
        s.map("TNotebook.Tab", background=[("selected", self.ACC)], foreground=[("selected", "white")])
        s.configure("Toolbutton", background=self.PANEL, foreground=self.FG, padding=8, anchor="center")
        s.map("Toolbutton", background=[("selected", "#3a2330"), ("active", "#2a2f3a")], foreground=[("selected", "#ff9ec0")])
        s.configure("TRadiobutton", background=self.BG)
        s.configure("TCheckbutton", background=self.BG)
        self.option_add("*TCombobox*Listbox.background", self.PANEL)
        self.option_add("*TCombobox*Listbox.foreground", self.FG)

    def _row(self, parent, label, widget_fn, lw=18):
        f = ttk.Frame(parent)
        f.pack(fill="x", pady=2)
        ttk.Label(f, text=label, width=lw).pack(side="left")
        w = widget_fn(f)
        w.pack(side="left", fill="x", expand=True)
        return w

    def _ui(self):
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        t1, t2, tb, t3 = (ttk.Frame(nb, padding=10) for _ in range(4))
        nb.add(t1, text="Поиск и нарезка")
        nb.add(t2, text="Оформление")
        nb.add(tb, text="Фон снизу")
        nb.add(t3, text="Общее")
        self._tab_search(t1)
        self._tab_design(t2)
        self._tab_bg(tb)
        self._tab_general(t3)

    def _tab_search(self, t):
        left = ttk.Frame(t)
        left.pack(side="left", fill="y")
        right = ttk.Frame(t)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        g1 = ttk.LabelFrame(left, text=" 1. Стрим ", padding=8)
        g1.pack(fill="x")
        self.url = self._row(g1, "Ссылка", lambda p: ttk.Entry(p, width=34))
        self.start = self._row(g1, "С (чч:мм:сс)", lambda p: ttk.Entry(p))
        self.end = self._row(g1, "До (пусто = всё)", lambda p: ttk.Entry(p))
        self.height = self._row(g1, "Качество", lambda p: ttk.Combobox(p, values=["480", "720", "1080"], state="readonly"))
        self.height.set("720")
        self.b_dl = ttk.Button(g1, text="Скачать стрим", style="Accent.TButton", command=self.on_download)
        self.b_dl.pack(fill="x", pady=(6, 0))
        g3 = ttk.LabelFrame(left, text=" 2. Моменты ", padding=8)
        g3.pack(fill="x", pady=8)
        self.n_clips = self._row(g3, "Сколько искать", lambda p: ttk.Spinbox(p, from_=1, to=30, width=5))
        self.n_clips.set(5)
        self.sec = self._row(g3, "Длина ролика, с", lambda p: ttk.Spinbox(p, from_=10, to=90, width=5))
        self.sec.set(45)
        self.use_motion = tk.BooleanVar(value=False)
        ttk.Checkbutton(g3, text="Учитывать движение (медленнее)", variable=self.use_motion).pack(anchor="w")
        self.b_find = ttk.Button(g3, text="Найти лучшие моменты", style="Accent.TButton", command=self.on_find, state="disabled")
        self.b_find.pack(fill="x", pady=(6, 0))
        self.b_render = ttk.Button(left, text="Собрать выбранные ролики", style="Accent.TButton", command=self.on_render, state="disabled")
        self.b_render.pack(fill="x", pady=4)
        ttk.Button(left, text="Открыть папку с роликами", command=self.open_out).pack(fill="x")
        ttk.Label(right, text="Потяни мышкой рамку вокруг вебки на кадре стрима").pack(anchor="w")
        self.canvas = tk.Canvas(right, width=640, height=360, bg="#0b0c0f", highlightthickness=0)
        self.canvas.pack(pady=4, anchor="w")
        self.canvas.bind("<ButtonPress-1>", self._cs)
        self.canvas.bind("<B1-Motion>", self._cm)
        fr = ttk.Frame(right)
        fr.pack(fill="x")
        ttk.Label(fr, text="Кадр на секунде:").pack(side="left")
        self.t_frame = ttk.Entry(fr, width=7)
        self.t_frame.insert(0, "60")
        self.t_frame.pack(side="left", padx=4)
        ttk.Button(fr, text="Обновить кадр", command=self.show_frame).pack(side="left")
        self.tree = ttk.Treeview(right, columns=("n", "t", "s", "c"), show="headings", height=6, selectmode="extended")
        for c, tt, w in (("n", "№", 40), ("t", "Начало", 90), ("s", "Оценка", 70), ("c", "Надпись", 280)):
            self.tree.heading(c, text=tt)
            self.tree.column(c, width=w)
        self.tree.pack(fill="x", pady=6)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.logbox = tk.Text(right, height=7, bg=self.PANEL, fg=self.FG, relief="flat")
        self.logbox.pack(fill="both", expand=True)
        self.bar = ttk.Progressbar(right, mode="indeterminate")
        self.bar.pack(fill="x", pady=(4, 0))
        self.log("Вставь ссылку на закончившийся стрим и нажми «Скачать стрим».")

    def _tab_design(self, t):
        left = ttk.Frame(t)
        left.pack(side="left", fill="both", expand=True)
        right = ttk.LabelFrame(t, text=" Предпросмотр ", padding=8)
        right.pack(side="left", fill="y", padx=(12, 0))
        self.pv_w, self.pv_h = 281, 500
        self.pv = tk.Canvas(right, width=self.pv_w, height=self.pv_h, bg="#0b0c0f", highlightthickness=0)
        self.pv.pack()
        self.pv.bind("<ButtonPress-1>", self._pv_drag)
        self.pv.bind("<B1-Motion>", self._pv_drag)
        ttk.Label(right, text="Надпись можно двигать мышкой", foreground="#9aa3b8").pack(pady=(6, 0))

        g = ttk.LabelFrame(left, text=" Надпись сверху ", padding=8)
        g.pack(fill="x")
        self.cap_mode = tk.StringVar(value="per")
        mf = ttk.Frame(g)
        mf.pack(fill="x", pady=(0, 6))
        for v, txt in (("per", "Своя для каждого клипа"), ("all", "Одна для всех"), ("none", "Нет")):
            ttk.Radiobutton(mf, text=txt, value=v, variable=self.cap_mode, style="Toolbutton",
                            command=self._mode_changed).pack(side="left", padx=(0, 6))
        self.cap_text = tk.StringVar()
        self.cap_all = ""
        self.cap_entry = self._row(g, "Текст надписи", lambda p: ttk.Entry(p, textvariable=self.cap_text))
        self.cap_hint = ttk.Label(g, text="Выдели момент в списке на первой вкладке и введи его надпись.", foreground="#9aa3b8")
        self.cap_hint.pack(anchor="w")
        self.cap_size = tk.DoubleVar(value=88)
        self.cap_pos = tk.DoubleVar(value=10)
        self._row(g, "Размер", lambda p: ttk.Scale(p, from_=40, to=140, variable=self.cap_size))
        self._row(g, "Выше / ниже", lambda p: ttk.Scale(p, from_=0, to=100, variable=self.cap_pos))

        co = ttk.LabelFrame(left, text=" Цвет обводки ", padding=8)
        co.pack(fill="x", pady=6)
        self.outline = tk.StringVar(value="Красный")
        for name in OUTLINES:
            ttk.Radiobutton(co, text=name, value=name, variable=self.outline, style="Toolbutton").pack(side="left", padx=2)

        ff = ttk.LabelFrame(left, text=" Шрифт надписи ", padding=8)
        ff.pack(fill="x")
        self.font = tk.StringVar(value="Montserrat")
        for i, name in enumerate(FONTS):
            ttk.Radiobutton(ff, text=name, value=name, variable=self.font, style="Toolbutton").grid(row=i // 3, column=i % 3, sticky="ew", padx=3, pady=3)
            ff.columnconfigure(i % 3, weight=1)

        g2 = ttk.LabelFrame(left, text=" Раскладка 9:16 ", padding=8)
        g2.pack(fill="x", pady=6)
        self.cam_pos = self._row(g2, "Вебка", lambda p: ttk.Combobox(p, values=list(POSITIONS), state="readonly"))
        self.cam_pos.set("Снизу справа (стрима)")
        self.cam_pos.bind("<<ComboboxSelected>>", lambda e: self.update_preview())
        self.cam_w = tk.IntVar(value=380)
        self._row(g2, "Размер вебки", lambda p: ttk.Scale(p, from_=200, to=600, variable=self.cam_w))
        self.top_ratio = tk.DoubleVar(value=0.5)
        self._row(g2, "Стрим сверху (доля)", lambda p: ttk.Scale(p, from_=0.35, to=0.7, variable=self.top_ratio))
        self.mode = self._row(g2, "Стрим", lambda p: ttk.Combobox(p, values=["fit (целиком)", "fill (на всю часть)"], state="readonly"))
        self.mode.set("fit (целиком)")
        self.mode.bind("<<ComboboxSelected>>", lambda e: self.update_preview())
        for v in (self.cap_text, self.cap_size, self.cap_pos, self.outline, self.font, self.cam_w, self.top_ratio):
            v.trace_add("write", lambda *a: self._vars_changed())

    def _tab_bg(self, t):
        self.bg_sel = {"Шарик и кольца"}
        self.tiles = {}
        self.anim_frames = {}
        ttk.Label(t, text="Что показывать снизу. Можно выбрать несколько: для каждого ролика возьмётся случайный вариант.",
                  foreground="#9aa3b8").pack(anchor="w")
        cv = tk.Canvas(t, bg=self.BG, highlightthickness=0)
        sb = ttk.Scrollbar(t, orient="vertical", command=cv.yview)
        self.gal = ttk.Frame(cv)
        self.gal.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.create_window((0, 0), window=self.gal, anchor="nw")
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        cv.pack(side="left", fill="both", expand=True)
        cv.bind_all("<MouseWheel>", lambda e: cv.yview_scroll(int(-e.delta / 120), "units") if str(cv.winfo_toplevel().focus_get()).find("canvas") >= 0 else None)
        self.after(250, self._build_gallery)

    def _build_gallery(self):
        TW, TH = 150, 134
        row = 0
        sections = [("Свои видео", [(MY, "Мои ролики (папка ASMR)")])] + [(c, [(n, n) for n, _, _ in items]) for c, items in anims.CATS.items()]
        for cat, items in sections:
            ttk.Label(self.gal, text=cat, font=("TkDefaultFont", 11, "bold")).grid(row=row, column=0, columnspan=4, sticky="w", pady=(10, 4))
            row += 1
            for i, (key, label) in enumerate(items):
                f = tk.Frame(self.gal, bg=self.PANEL, highlightthickness=3, highlightbackground=self.BG, cursor="hand2")
                f.grid(row=row + i // 4, column=i % 4, padx=6, pady=6)
                if key == MY:
                    blank = tk.PhotoImage(width=TW, height=TH - 34)
                    lab = tk.Label(f, text="📁", image=blank, compound="center", font=("TkDefaultFont", 34), bg=self.PANEL, fg=self.FG)
                    lab.image = blank
                else:
                    draw, glow = anims.make(key, 1080, 960, 7)
                    fr = anims.frame(draw, glow, 2.2)
                    self.anim_frames[key] = fr
                    ph = ImageTk.PhotoImage(fr.resize((TW, TH)))
                    lab = tk.Label(f, image=ph, bg=self.PANEL)
                    lab.image = ph
                lab.pack()
                cap = tk.Label(f, text=label, bg=self.PANEL, fg=self.FG, wraplength=TW)
                cap.pack(pady=(2, 4))
                for w in (f, lab, cap):
                    w.bind("<Button-1>", lambda e, k=key: self._toggle_bg(k))
                self.tiles[key] = f
            row += (len(items) + 3) // 4
            self.update_idletasks()
        self._refresh_tiles()

    def _toggle_bg(self, key):
        if key in self.bg_sel:
            if len(self.bg_sel) > 1:
                self.bg_sel.discard(key)
        else:
            self.bg_sel.add(key)
        self._refresh_tiles()
        self.update_preview()

    def _refresh_tiles(self):
        for k, f in self.tiles.items():
            f.config(highlightbackground=self.ACC if k in self.bg_sel else self.BG)

    def _tab_general(self, t):
        g = ttk.LabelFrame(t, text=" Папки ", padding=10)
        g.pack(fill="x")
        self.asmr = tk.StringVar(value=os.path.join(HOME, "asmr"))
        self.outd = tk.StringVar(value=os.path.join(HOME, "clips"))
        for label, var in (("Папка с ASMR-роликами", self.asmr), ("Папка для готовых роликов", self.outd)):
            f = ttk.Frame(g)
            f.pack(fill="x", pady=3)
            ttk.Label(f, text=label, width=28).pack(side="left")
            ttk.Entry(f, textvariable=var).pack(side="left", fill="x", expand=True)
            ttk.Button(f, text="Выбрать…", command=lambda v=var: self._pick(v)).pack(side="left", padx=(6, 0))
        ttk.Button(g, text="Открыть папку с роликами", command=self.open_out).pack(anchor="w", pady=(8, 0))
        ttk.Label(t, text="Подсказка: положи несколько коротких видео в папку ASMR, программа выберет одно случайно для каждого ролика.",
                  foreground="#9aa3b8", wraplength=700).pack(anchor="w", pady=12)
        self.asmr.trace_add("write", lambda *a: self._vars_changed())

    # --- надпись и предпросмотр
    def _mode_changed(self):
        m = self.cap_mode.get()
        self._lock = True
        if m == "all":
            self.cap_text.set(self.cap_all)
        elif m == "per":
            self.cap_text.set(self.captions.get(self.cur_idx, "") if self.cur_idx is not None else "")
        self._lock = False
        self.cap_entry.config(state="disabled" if m == "none" else "normal")
        self.update_preview()

    def _on_select(self, e=None):
        sel = self.tree.selection()
        self.cur_idx = int(sel[0]) if sel else None
        if self.cap_mode.get() == "per":
            self._lock = True
            self.cap_text.set(self.captions.get(self.cur_idx, "") if self.cur_idx is not None else "")
            self._lock = False
            self.update_preview()

    def _vars_changed(self):
        if not self._lock:
            m = self.cap_mode.get()
            if m == "all":
                self.cap_all = self.cap_text.get()
            elif m == "per" and self.cur_idx is not None:
                self.captions[self.cur_idx] = self.cap_text.get()
                if self.tree.exists(str(self.cur_idx)):
                    self.tree.set(str(self.cur_idx), "c", self.cap_text.get())
        if self._pv_job:
            self.after_cancel(self._pv_job)
        self._pv_job = self.after(80, self.update_preview)

    def _pv_drag(self, e):
        self.cap_pos.set(max(0, min(100, e.y / self.pv_h * 100)))

    def _asmr_frame(self):
        anim = sorted(k for k in self.bg_sel if k != MY)
        if MY not in self.bg_sel and anim:
            return self.anim_frames.get(anim[0])
        d = self.asmr.get()
        if d != self._asmr_dir:
            self._asmr_dir = d
            self.asmr_img = None
            files = []
            for ext in ("mp4", "mov", "mkv", "webm"):
                files += glob.glob(os.path.join(d, "*." + ext))
            if files:
                try:
                    self.asmr_img = get_frame(files[0], 1)
                except Exception:
                    pass
        if self.asmr_img is None and anim:
            return self.anim_frames.get(anim[0])
        return self.asmr_img

    def design_opts(self):
        return {"top_ratio": float(self.top_ratio.get()), "mode": "fit" if self.mode.get().startswith("fit") else "fill",
                "cam_pos": POSITIONS[self.cam_pos.get()], "cam_width": int(self.cam_w.get()), "cam_src": self.rect,
                "font": self.font.get(), "outline": OUTLINES[self.outline.get()], "cap_size": float(self.cap_size.get()),
                "cap_pos": float(self.cap_pos.get())}

    def update_preview(self):
        self._pv_job = None
        o = self.design_opts()
        src = self.stream_img
        if src is None:
            src = Image.new("RGB", (1280, 720), (38, 44, 66))
            ImageDraw.Draw(src).text((420, 340), "Здесь будет кадр стрима", fill=(150, 160, 190))
        text = "" if self.cap_mode.get() == "none" else self.cap_text.get()
        if text.strip() == "" and self.cap_mode.get() != "none":
            text = "ТВОЯ НАДПИСЬ"
        im = compose_preview(src, self._asmr_frame(), o, text)
        im.thumbnail((self.pv_w, self.pv_h))
        self.pv_img = ImageTk.PhotoImage(im)
        self.pv.delete("all")
        self.pv.create_image(0, 0, anchor="nw", image=self.pv_img)

    # --- общие
    def log(self, s):
        self.logbox.insert("end", s + "\n")
        self.logbox.see("end")

    def _pick(self, var):
        d = filedialog.askdirectory(initialdir=var.get())
        if d:
            var.set(d)

    def open_out(self):
        p = self.outd.get()
        os.makedirs(p, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(p)
        elif sys.platform == "darwin":
            subprocess.run(["open", p])
        else:
            subprocess.run(["xdg-open", p])

    def _cs(self, e):
        self.p0 = (e.x, e.y)

    def _cm(self, e):
        if not self.img:
            return
        w, h = self.disp
        x0, y0 = self.p0
        x1, y1 = max(0, min(e.x, w)), max(0, min(e.y, h))
        x0, y0 = max(0, min(x0, w)), max(0, min(y0, h))
        l, t, r, b = min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
        if r - l > 5 and b - t > 5:
            self.rect = (l / w, t / h, (r - l) / w, (b - t) / h)
            self._draw_rect()
            self.update_preview()

    def _draw_rect(self):
        self.canvas.delete("cam")
        w, h = self.disp
        x, y, cw, ch = self.rect
        self.canvas.create_rectangle(x * w, y * h, (x + cw) * w, (y + ch) * h, outline="#ff3b3b", width=3, tags="cam")

    def show_frame(self):
        if not self.video:
            return
        try:
            t = float(self.t_frame.get())
        except ValueError:
            t = 60
        d = duration(self.video)
        t = min(t, max(0, d - 2))
        im = get_frame(self.video, t)
        self.stream_img = im
        s = min(640 / im.width, 400 / im.height)
        self.disp = (int(im.width * s), int(im.height * s))
        self.img = ImageTk.PhotoImage(im.resize(self.disp))
        self.canvas.config(width=self.disp[0], height=self.disp[1])
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self.img)
        self._draw_rect()
        self.update_preview()

    def bg(self, fn, done):
        for b in (self.b_dl, self.b_find, self.b_render):
            b.config(state="disabled")
        self.bar.start(12)

        def work():
            try:
                res = fn()
                self.q.put(("done", (done, res)))
            except Exception as e:
                self.q.put(("err", str(e)))
        threading.Thread(target=work, daemon=True).start()

    def _pump(self):
        try:
            while True:
                k, v = self.q.get_nowait()
                if k == "log":
                    self.log(v)
                else:
                    self.bar.stop()
                    self.b_dl.config(state="normal")
                    if k == "err":
                        self.log("Ошибка: " + v)
                        messagebox.showerror("Ошибка", v[:500])
                    else:
                        v[0](v[1])
                    self.b_find.config(state="normal" if self.video else "disabled")
                    self.b_render.config(state="normal" if self.moments else "disabled")
        except queue.Empty:
            pass
        self.after(100, self._pump)

    def _lg(self, s):
        self.q.put(("log", s))

    def on_download(self):
        url = self.url.get().strip()
        if not url:
            messagebox.showinfo("Ссылка", "Вставь ссылку на стрим")
            return
        self.log("Скачиваю...")
        self.bg(lambda: download(url, self.start.get(), self.end.get(), self.height.get(), self._lg), self._downloaded)

    def _downloaded(self, path):
        self.video = path
        self.log(f"Готово: длительность {hms(duration(path))}")
        self.show_frame()

    def on_find(self):
        n, L, m = int(self.n_clips.get()), int(self.sec.get()), self.use_motion.get()
        self.bg(lambda: find_moments(self.video, n, L, 60, m, self._lg), self._found)

    def _found(self, res):
        self.moments = res
        self.captions = {}
        self.cur_idx = None
        self.tree.delete(*self.tree.get_children())
        for i, (st, ln, sc) in enumerate(res):
            self.tree.insert("", "end", iid=str(i), values=(i + 1, hms(st), f"{sc:.2f}", ""))
        self.tree.selection_set(self.tree.get_children())
        self.log(f"Найдено моментов: {len(res)}. Выдели нужные (Ctrl/Shift). Надписи для клипов вводятся на вкладке «Оформление».")

    def opts(self):
        o = self.design_opts()
        o.update({"asmr_dir": self.asmr.get(), "out_dir": self.outd.get(), "cap_mode": self.cap_mode.get(),
                  "cap_all": self.cap_all, "captions": dict(self.captions), "bg_sel": sorted(self.bg_sel)})
        return o

    def on_render(self):
        idxs = sorted(int(i) for i in self.tree.selection())
        if not idxs:
            messagebox.showinfo("Моменты", "Выдели хотя бы один момент в списке")
            return
        o = self.opts()
        self.bg(lambda: render(self.video, self.moments, idxs, o, self._lg), lambda r: self.log(f"Готово! Собрано роликов: {len(r)}"))


def selftest(video, out, asmr):
    mom = find_moments(video, 2, 20, 30, False, print)
    o = {"top_ratio": 0.5, "mode": "fit", "cam_pos": "seam-center", "cam_width": 380, "cam_src": (0.75, 0.72, 0.25, 0.28),
         "asmr_dir": asmr, "out_dir": out, "font": "Russo One", "outline": "#e53030", "cap_size": 88, "cap_pos": 10,
         "cap_mode": "per", "cap_all": "", "captions": {0: "Вот это поворот!", 1: "Ну и катка вышла в этот раз"}, "bg_sel": ["Паркур по блокам", MY]}
    print("rendered", render(video, mom, [0, 1], o, print))
    compose_preview(get_frame(video, 5), None, o, "Привет").save(os.path.join(out, "preview.png"))
    print("frame", get_frame(video, 5).size)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        selftest(*sys.argv[2:5])
    else:
        App().mainloop()
