# -*- coding: utf-8 -*-
"""Нарезки со стримов: стрим сверху, ASMR снизу, вебка где нужно (9:16)."""
import os, sys, io, re, glob, queue, random, subprocess, threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import numpy as np
from PIL import Image, ImageTk, ImageDraw
import imageio_ffmpeg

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


def build_cmd(video, st, ln, out, bottom, o):
    top_h = int(CH * o["top_ratio"]) // 2 * 2
    bot_h = CH - top_h
    cam_on = o["cam_pos"] != "off"
    M = 30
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
              f"[base][cam]overlay={x}:{y}[v]")
    else:
        g += "[base]null[v]"
    cmd = [FFMPEG, "-y", "-v", "error", "-ss", str(st), "-t", str(ln), "-i", video]
    cmd += (["-stream_loop", "-1", "-i", bottom] if bottom else
            ["-f", "lavfi", "-i", f"color=c=0x15171c:s={CW}x{bot_h}:r=30"])
    cmd += ["-filter_complex", g, "-map", "[v]", "-map", "0:a?", "-t", str(ln), "-r", "30", "-c:v", "libx264",
            "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
            "-movflags", "+faststart", out]
    return cmd


def render(video, moments, idxs, o, log):
    os.makedirs(o["out_dir"], exist_ok=True)
    asmr = []
    for ext in ("mp4", "mov", "mkv", "webm"):
        asmr += glob.glob(os.path.join(o["asmr_dir"], "*." + ext))
    if not asmr:
        log("В папке ASMR нет видео, снизу будет тёмный фон.")
    done = []
    for k in idxs:
        st, ln, _ = moments[k]
        out = os.path.join(o["out_dir"], f"clip_{k+1}_{hms(st).replace(':', '-')}.mp4")
        log(f"Собираю ролик {k+1}: с {hms(st)} ...")
        r = run(build_cmd(video, st, ln, out, random.choice(asmr) if asmr else None, o), capture_output=True, text=True, errors="replace")
        if r.returncode:
            log("Ошибка сборки: " + r.stderr[-400:])
        else:
            done.append(out)
            log("  готово: " + out)
    return done


class App(tk.Tk):
    BG, FG, ACC, PANEL = "#15171c", "#eceef3", "#4f6df5", "#1f232b"

    def __init__(self):
        super().__init__()
        self.title("Нарезки со стримов")
        self.geometry("1180x760")
        self.configure(bg=self.BG)
        self.q = queue.Queue()
        self.video = None
        self.moments = []
        self.img = None
        self.rect = (0.75, 0.72, 0.25, 0.28)
        self._style()
        self._ui()
        self.after(100, self._pump)

    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=self.BG, foreground=self.FG, fieldbackground=self.PANEL, bordercolor=self.PANEL)
        s.configure("TButton", background=self.PANEL, padding=6)
        s.map("TButton", background=[("active", "#2a2f3a")])
        s.configure("Accent.TButton", background=self.ACC, foreground="white", padding=8)
        s.map("Accent.TButton", background=[("active", "#6a85ff")])
        s.configure("Treeview", background=self.PANEL, fieldbackground=self.PANEL, foreground=self.FG, rowheight=24)
        s.configure("TCombobox", fieldbackground=self.PANEL, background=self.PANEL, foreground=self.FG, arrowcolor=self.FG)
        s.map("TCombobox", fieldbackground=[("readonly", self.PANEL)], foreground=[("readonly", self.FG)], selectbackground=[("readonly", self.PANEL)], selectforeground=[("readonly", self.FG)])
        s.configure("Treeview.Heading", background="#2a2f3a", foreground=self.FG)
        s.configure("TCheckbutton", background=self.BG)
        self.option_add("*TCombobox*Listbox.background", self.PANEL)
        self.option_add("*TCombobox*Listbox.foreground", self.FG)
        s.configure("TLabelframe", background=self.BG)
        s.configure("TLabelframe.Label", background=self.BG, foreground="#9aa3b8")

    def _ui(self):
        left = ttk.Frame(self, padding=10)
        left.pack(side="left", fill="y")
        right = ttk.Frame(self, padding=10)
        right.pack(side="left", fill="both", expand=True)

        def row(parent, label, widget_fn):
            f = ttk.Frame(parent)
            f.pack(fill="x", pady=2)
            ttk.Label(f, text=label, width=18).pack(side="left")
            w = widget_fn(f)
            w.pack(side="left", fill="x", expand=True)
            return w

        g1 = ttk.LabelFrame(left, text=" 1. Стрим ", padding=8)
        g1.pack(fill="x")
        self.url = row(g1, "Ссылка", lambda p: ttk.Entry(p, width=34))
        self.start = row(g1, "С (чч:мм:сс)", lambda p: ttk.Entry(p))
        self.end = row(g1, "До (пусто = всё)", lambda p: ttk.Entry(p))
        self.height = row(g1, "Качество", lambda p: ttk.Combobox(p, values=["480", "720", "1080"], state="readonly"))
        self.height.set("720")
        self.b_dl = ttk.Button(g1, text="Скачать стрим", style="Accent.TButton", command=self.on_download)
        self.b_dl.pack(fill="x", pady=(6, 0))

        g2 = ttk.LabelFrame(left, text=" 2. Раскладка 9:16 ", padding=8)
        g2.pack(fill="x", pady=8)
        self.cam_pos = row(g2, "Вебка", lambda p: ttk.Combobox(p, values=list(POSITIONS), state="readonly"))
        self.cam_pos.set("Снизу справа (стрима)")
        self.cam_w = tk.IntVar(value=380)
        row(g2, "Размер вебки", lambda p: ttk.Scale(p, from_=200, to=600, variable=self.cam_w))
        self.top_ratio = tk.DoubleVar(value=0.5)
        row(g2, "Стрим сверху (доля)", lambda p: ttk.Scale(p, from_=0.35, to=0.7, variable=self.top_ratio))
        self.mode = row(g2, "Стрим", lambda p: ttk.Combobox(p, values=["fit (целиком)", "fill (на всю часть)"], state="readonly"))
        self.mode.set("fit (целиком)")
        self.asmr = tk.StringVar(value=os.path.join(HOME, "asmr"))
        self.outd = tk.StringVar(value=os.path.join(HOME, "clips"))
        for label, var in (("Папка ASMR", self.asmr), ("Папка роликов", self.outd)):
            f = ttk.Frame(g2)
            f.pack(fill="x", pady=2)
            ttk.Label(f, text=label, width=18).pack(side="left")
            ttk.Entry(f, textvariable=var).pack(side="left", fill="x", expand=True)
            ttk.Button(f, text="…", width=3, command=lambda v=var: self._pick(v)).pack(side="left", padx=(4, 0))

        g3 = ttk.LabelFrame(left, text=" 3. Моменты ", padding=8)
        g3.pack(fill="x")
        self.n_clips = row(g3, "Сколько искать", lambda p: ttk.Spinbox(p, from_=1, to=30, width=5))
        self.n_clips.set(5)
        self.sec = row(g3, "Длина ролика, с", lambda p: ttk.Spinbox(p, from_=10, to=90, width=5))
        self.sec.set(45)
        self.use_motion = tk.BooleanVar(value=False)
        ttk.Checkbutton(g3, text="Учитывать движение (медленнее)", variable=self.use_motion).pack(anchor="w")
        self.b_find = ttk.Button(g3, text="Найти лучшие моменты", style="Accent.TButton", command=self.on_find, state="disabled")
        self.b_find.pack(fill="x", pady=(6, 0))
        self.b_render = ttk.Button(left, text="Собрать выбранные ролики", style="Accent.TButton", command=self.on_render, state="disabled")
        self.b_render.pack(fill="x", pady=8)
        ttk.Button(left, text="Открыть папку с роликами", command=self.open_out).pack(fill="x")

        ttk.Label(right, text="Покажи, где вебка на стриме: потяни мышкой рамку на кадре").pack(anchor="w")
        top = ttk.Frame(right)
        top.pack(fill="x")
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
        self.tree = ttk.Treeview(right, columns=("n", "t", "s"), show="headings", height=6, selectmode="extended")
        for c, t, w in (("n", "№", 40), ("t", "Начало", 100), ("s", "Оценка", 80)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w)
        self.tree.pack(fill="x", pady=6)
        self.logbox = tk.Text(right, height=8, bg=self.PANEL, fg=self.FG, relief="flat")
        self.logbox.pack(fill="both", expand=True)
        self.bar = ttk.Progressbar(right, mode="indeterminate")
        self.bar.pack(fill="x", pady=(4, 0))
        self.log("Вставь ссылку на закончившийся стрим и нажми «Скачать стрим».")

    # --- helpers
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
        s = min(640 / im.width, 400 / im.height)
        self.disp = (int(im.width * s), int(im.height * s))
        self.img = ImageTk.PhotoImage(im.resize(self.disp))
        self.canvas.config(width=self.disp[0], height=self.disp[1])
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self.img)
        self._draw_rect()

    # --- background tasks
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
        self.tree.delete(*self.tree.get_children())
        for i, (st, ln, sc) in enumerate(res):
            self.tree.insert("", "end", iid=str(i), values=(i + 1, hms(st), f"{sc:.2f}"))
        self.tree.selection_set(self.tree.get_children())
        self.log(f"Найдено моментов: {len(res)}. Выдели нужные (Ctrl/Shift) и нажми «Собрать».")

    def opts(self):
        return {"top_ratio": float(self.top_ratio.get()), "mode": "fit" if self.mode.get().startswith("fit") else "fill",
                "cam_pos": POSITIONS[self.cam_pos.get()], "cam_width": self.cam_w.get(), "cam_src": self.rect,
                "asmr_dir": self.asmr.get(), "out_dir": self.outd.get()}

    def on_render(self):
        idxs = sorted(int(i) for i in self.tree.selection())
        if not idxs:
            messagebox.showinfo("Моменты", "Выдели хотя бы один момент в списке")
            return
        o = self.opts()
        self.bg(lambda: render(self.video, self.moments, idxs, o, self._lg), lambda r: self.log(f"Готово! Собрано роликов: {len(r)}"))


def selftest(video, out, asmr):
    log = print
    mom = find_moments(video, 2, 20, 30, False, log)
    print("moments", mom)
    o = {"top_ratio": 0.5, "mode": "fit", "cam_pos": "seam-center", "cam_width": 380, "cam_src": (0.75, 0.72, 0.25, 0.28),
         "asmr_dir": asmr, "out_dir": out}
    print("rendered", render(video, mom, [0, 1], o, log))
    print("frame", get_frame(video, 5).size)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        selftest(*sys.argv[2:5])
    else:
        App().mainloop()
