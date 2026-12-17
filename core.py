# -*- coding: utf-8 -*-
"""Нарезки со стримов: стрим сверху, ASMR снизу, вебка где нужно (9:16)."""
import os, sys, io, re, glob, queue, random, subprocess, threading
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter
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


def russian_layout_to_latin(text):
    """Преобразует набранный в русской раскладке текст по клавишам QWERTY."""
    source = "ёйцукенгшщзхъфывапролджэячсмитьбю."
    target = "`qwertyuiop[]asdfghjkl;'zxcvbnm,./"
    mapping = dict(zip(source, target))
    mapping.update({k.upper(): v.upper() for k, v in zip(source, target)})
    return "".join(mapping.get(ch, ch) for ch in text)


def normalize_scores(values):
    """Нормализует относительные оценки выбранных моментов в шкалу 0–100."""
    vals = [float(v) for v in values]
    if not vals:
        return []
    lo, hi = min(vals), max(vals)
    if hi - lo < 1e-9:
        return [50.0] * len(vals)
    return [round(100.0 * (v - lo) / (hi - lo), 1) for v in vals]


def load_font(name, size):
    fn, w = FONTS.get(name, FONTS["Montserrat"])
    # В исходном проекте шрифты могут лежать в корне или в fonts/.
    # В собранном приложении PyInstaller они находятся в _MEIPASS/fonts.
    candidates = (os.path.join(BASE, "fonts", fn), os.path.join(BASE, fn))
    font_path = next((p for p in candidates if os.path.isfile(p)), None)
    if font_path is None:
        raise FileNotFoundError(f"Не найден шрифт {fn}. Проверь папку fonts.")
    ft = ImageFont.truetype(font_path, int(size))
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
    full_screen = bool(o.get("full_screen"))
    top_h = CH if full_screen else int(CH * o["top_ratio"]) // 2 * 2
    out = Image.new("RGB", (CW, CH), (21, 23, 28))
    if full_screen or o["mode"] == "fill":
        out.paste(_cover(stream, CW, top_h), (0, 0))
    else:
        out.paste(_cover(stream, CW, top_h).filter(ImageFilter.GaussianBlur(25)), (0, 0))
        fg = stream.resize((CW, int(stream.height * CW / stream.width)))
        out.paste(fg, (0, (top_h - fg.height) // 2))
    if asmr is not None and not full_screen:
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
    """Преобразовать секунды, MM:SS или HH:MM:SS в секунды."""
    s = (s or "").strip()
    if not s:
        return None
    parts = s.split(":")
    if len(parts) > 3 or any(not part.strip() for part in parts):
        raise ValueError("Неверный формат времени")
    try:
        values = [float(part) for part in parts]
    except ValueError as ex:
        raise ValueError("Время должно содержать только числа и двоеточия") from ex
    if any(v < 0 for v in values) or any(v >= 60 for v in values[1:]):
        raise ValueError("Минуты и секунды должны быть от 0 до 59")
    return sum(v * 60 ** i for i, v in enumerate(reversed(values)))


def duration(path):
    r = run([FFMPEG, "-hide_banner", "-i", path], capture_output=True, text=True, errors="replace")
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", r.stderr)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0


import threading
CANCEL = threading.Event()


def kill_ffmpeg():
    """Остановить ffmpeg, запущенные этой программой (скачивание, сборка)."""
    import psutil
    try:
        for p in psutil.Process().children(recursive=True):
            try:
                if "ffmpeg" in p.name().lower():
                    p.kill()
            except Exception:
                pass
    except Exception:
        pass


def kill_orphans():
    """Убрать зависшие ffmpeg этой программы, не затрагивая другие приложения."""
    import psutil
    work_marker = os.path.normcase(os.path.abspath(WORK))
    for p in psutil.process_iter(["name", "cmdline"]):
        try:
            name = (p.info["name"] or "").lower()
            cmdline = os.path.normcase(" ".join(p.info.get("cmdline") or []))
            if "ffmpeg" in name and p.pid != os.getpid() and work_marker in cmdline:
                p.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
            pass


def probe(url):
    """Узнать длительность и название по ссылке, ничего не скачивая."""
    from yt_dlp import YoutubeDL
    try:
        with YoutubeDL(ydl_opts(skip_download=True)) as y:
            info = y.extract_info(url, download=False)
    except Exception as ex:
        raise RuntimeError(explain(ex))
    info = info or {}
    return float(info.get("duration") or 0), info.get("title") or "", bool(info.get("is_live"))


def deno_path():
    """Deno нужен yt-dlp для YouTube. Берём встроенный в программу или установленный в системе."""
    import shutil
    for n in ("deno.exe", "deno"):
        p = os.path.join(BASE, "bin", n)
        if os.path.exists(p):
            try:
                os.chmod(p, 0o755)
            except Exception:
                pass
            return p
    return shutil.which("deno")


PROXY = ""
SOURCE_HEADERS = {}


def ffmpeg_input_args(source, seek=None):
    args = ["-ss", str(seek)] if seek is not None else []
    if isinstance(source, str) and source.startswith(("http://", "https://")):
        headers = SOURCE_HEADERS.get(source) or {}
        if headers:
            packed = "".join(str(k) + ": " + str(v) + "\r\n" for k, v in headers.items())
            args += ["-headers", packed]
    return args + ["-i", source]


def get_stream_source(url, max_h="720"):
    """Получить прямой медиапоток Twitch VOD; полный файл на диск не загружается."""
    from yt_dlp import YoutubeDL
    try:
        with YoutubeDL(ydl_opts(skip_download=True, format="best")) as ydl:
            info = ydl.extract_info(url, download=False)
        if info.get("is_live"):
            raise RuntimeError("Поддерживаются записи Twitch (VOD), а не прямые эфиры.")
        formats = [f for f in (info.get("formats") or []) if f.get("url") and f.get("vcodec") != "none" and f.get("acodec") != "none"]
        limit = int(max_h)
        limited = [f for f in formats if int(f.get("height") or 0) <= limit]
        chosen = max(limited or formats, key=lambda f: (int(f.get("height") or 0), float(f.get("tbr") or 0))) if formats else info
        stream_url = chosen.get("url") or info.get("url")
        if not stream_url:
            raise RuntimeError("Twitch не предоставил прямой медиапоток для этой записи.")
        SOURCE_HEADERS[stream_url] = chosen.get("http_headers") or info.get("http_headers") or {}
        return stream_url, float(info.get("duration") or 0), info.get("title") or ""
    except Exception as ex:
        if isinstance(ex, RuntimeError):
            raise
        raise RuntimeError(explain(ex))


def ydl_opts(**extra):
    o = {"noplaylist": True, "ffmpeg_location": FFMPEG, "quiet": True, "no_warnings": True, "noprogress": True, "merge_output_format": "mp4"}
    if PROXY.strip():
        o["proxy"] = PROXY.strip()
    p = deno_path()
    if p:
        o["js_runtimes"] = {"deno": {"path": p}}
    o.update(extra)
    return o


def explain(e):
    s = str(e)
    low = s.lower()
    if "sign in to confirm" in low or "not a bot" in low:
        return "YouTube просит подтвердить, что ты не бот. Попробуй другое видео или позже, либо скачай ролик другим способом."
    if "403" in low:
        return "YouTube отказал в скачивании (ошибка 403). Обычно помогает обновить программу до свежей версии: YouTube часто меняется."
    if "private video" in low or "video unavailable" in low or "not available" in low:
        return "Видео недоступно: оно приватное, удалено или закрыто для твоей страны."
    if "getaddrinfo failed" in low or "failed to resolve" in low or "name or service not known" in low or "timed out" in low:
        return ("Нет связи с сайтом (компьютер не может открыть его адрес). Проверь интернет и открой этот сайт в браузере. "
                "Если в браузере он тоже не открывается, значит его блокирует сеть: включи VPN на весь компьютер или впиши прокси на вкладке «Общее».")
    if "javascript runtime" in low or "deno" in low:
        return "Для YouTube не хватает встроенного модуля (Deno). Скачай свежую версию программы."
    return s[-400:]


def download(url, start, end, max_h, log, progress=None):
    """Скачать видео или стрим (YouTube, Twitch, Kick…). Возвращает (файл, карта пересмотров YouTube или None)."""
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import download_range_func
    import time, shutil
    run_dir = os.path.join(WORK, f"dl_{int(time.time() * 1000)}")
    os.makedirs(run_dir, exist_ok=True)
    for d in glob.glob(os.path.join(WORK, "dl_*")):
        if d != run_dir:
            shutil.rmtree(d, ignore_errors=True)
    last_report = [0.0]

    def hook(d):
        if CANCEL.is_set():
            raise RuntimeError("Скачивание остановлено.")
        status = d.get("status")
        if status == "downloading":
            downloaded = int(d.get("downloaded_bytes") or 0)
            total = int(d.get("total_bytes") or d.get("total_bytes_estimate") or 0)
            speed = float(d.get("speed") or 0)
            eta = d.get("eta")
            percent = min(100.0, downloaded * 100.0 / total) if total else None
            now = time.monotonic()
            if progress and (now - last_report[0] >= 0.25 or (percent is not None and percent >= 100)):
                last_report[0] = now
                progress({"status": "downloading", "percent": percent,
                          "downloaded": downloaded, "total": total,
                          "speed": speed, "eta": eta,
                          "filename": os.path.basename(d.get("filename") or "")})
        elif status == "finished" and progress:
            progress({"status": "processing", "percent": 100.0,
                      "downloaded": int(d.get("downloaded_bytes") or 0),
                      "total": int(d.get("total_bytes") or 0), "speed": 0, "eta": None})
    opts = ydl_opts(format=f"bv*[height<={max_h}]+ba/b[height<={max_h}]/b", outtmpl=os.path.join(run_dir, "stream.%(ext)s"), progress_hooks=[hook], nopart=True, retries=10, file_access_retries=20)
    s, e = parse_t(start), parse_t(end)
    if s is not None and e is not None and e <= s:
        raise ValueError("Время «До» должно быть больше времени «С».")
    if s is not None or e is not None:
        opts["download_ranges"] = download_range_func(None, [(s or 0, e or 10 ** 7)])
        opts["force_keyframes_at_cuts"] = True
    try:
        with YoutubeDL(opts) as y:
            info = y.extract_info(url, download=True)
    except Exception as ex:
        if CANCEL.is_set():
            raise RuntimeError("Скачивание остановлено.")
        raise RuntimeError(explain(ex))
    files = [f for f in glob.glob(os.path.join(run_dir, "stream.*")) if not f.endswith((".part", ".ytdl"))]
    if not files:
        raise RuntimeError("Не удалось скачать. Проверь ссылку: видео должно открываться без входа в аккаунт.")
    return files[0], shift_heat((info or {}).get("heatmap"), s or 0)


def shift_heat(heat, offset):
    """Карта «самых пересматриваемых моментов» YouTube со сдвигом под скачанный кусок."""
    if not heat:
        return None
    out = [(max(0.0, h["start_time"] - offset), h["end_time"] - offset, float(h["value"])) for h in heat if h["end_time"] - offset > 0]
    return out or None


def get_frame(video, t, max_width=640):
    """Уменьшенный кадр для интерфейса; исходник для финального рендера не меняется."""
    r = run([FFMPEG, "-v", "error", *ffmpeg_input_args(video, seek=t),
             "-frames:v", "1", "-vf", f"scale='min({int(max_width)},iw)':-2",
             "-f", "image2pipe", "-vcodec", "mjpeg", "-"], capture_output=True)
    if not r.stdout:
        raise RuntimeError("Не удалось получить кадр видео.")
    with Image.open(io.BytesIO(r.stdout)) as frame:
        frame.load()
        return frame.convert("RGB")


def _z(x):
    return (x - x.mean()) / (x.std() + 1e-9)


def _smooth(x, k):
    """Сгладить сигнал, не меняя длину даже на коротких видео."""
    x = np.asarray(x)
    if x.size == 0:
        return x
    k = max(1, min(int(k), len(x)))
    return np.convolve(x, np.ones(k, dtype=np.float32) / k, mode="same")


def _ffmpeg_raw_with_progress(cmd, progress, stage, start_percent, span_percent, duration):
    """Читает raw-данные FFmpeg и параллельно отслеживает его out_time_ms."""
    proc = subprocess.Popen(cmd + ["-progress", "pipe:2", "-nostats"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=NOWIN)
    latest = [0.0]
    def read_progress():
        try:
            for raw_line in iter(proc.stderr.readline, b""):
                line = raw_line.decode("utf-8", "replace").strip()
                if line.startswith("out_time_ms=") and progress and duration > 0:
                    try:
                        seconds = int(line.split("=", 1)[1]) / 1_000_000
                        ratio = min(1.0, max(0.0, seconds / duration))
                        latest[0] = ratio
                        progress({"stage": stage, "percent": start_percent + span_percent * ratio,
                                  "clips_done": 0, "clips_total": 0})
                    except (ValueError, TypeError):
                        pass
        except Exception:
            pass
    reader = threading.Thread(target=read_progress, daemon=True)
    reader.start()
    chunks = []
    try:
        while True:
            if CANCEL.is_set():
                proc.kill()
                raise RuntimeError("Анализ остановлен.")
            chunk = proc.stdout.read(1024 * 1024)
            if not chunk:
                break
            chunks.append(chunk)
        code = proc.wait()
        reader.join(timeout=2)
        if code:
            raise RuntimeError("FFmpeg не смог проанализировать поток.")
        if progress:
            progress({"stage": stage, "percent": start_percent + span_percent,
                      "clips_done": 0, "clips_total": 0})
        return b"".join(chunks)
    finally:
        if proc.poll() is None:
            proc.kill()


def audio_rms(path, sr=4000, progress=None, duration=0):
    raw = _ffmpeg_raw_with_progress(
        [FFMPEG, "-v", "error", *ffmpeg_input_args(path), "-vn", "-ac", "1",
         "-ar", str(sr), "-f", "s16le", "-"],
        progress, "Анализ звука", 8, 24, duration)
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768
    n = len(a) // sr
    return np.sqrt((a[:n * sr].reshape(n, sr) ** 2).mean(1))


def motion(path, progress=None, duration=0):
    raw = _ffmpeg_raw_with_progress(
        [FFMPEG, "-v", "error", *ffmpeg_input_args(path), "-an",
         "-vf", "fps=1,scale=64:36,format=gray", "-f", "rawvideo", "-"],
        progress, "Анализ движения", 32, 26, duration)
    f = np.frombuffer(raw, dtype=np.uint8)
    if f.size == 0:
        return np.zeros(0, dtype=np.float32)
    f = f.reshape(-1, 36 * 64).astype(np.float32)
    return np.concatenate([[0], np.abs(np.diff(f, axis=0)).mean(1)])


_WHISPER_HIGHLIGHT_LOCK = threading.Lock()


def _get_whisper_model(model_name="tiny"):
    """Кеш одной модели на имя; int8 и два CPU-потока ограничивают расход ресурсов."""
    from faster_whisper import WhisperModel
    global _WHISPER_MODEL_CACHE
    if "_WHISPER_MODEL_CACHE" not in globals():
        _WHISPER_MODEL_CACHE = {}
    if model_name not in _WHISPER_MODEL_CACHE:
        _WHISPER_MODEL_CACHE[model_name] = WhisperModel(
            model_name, device="cpu", compute_type="int8",
            cpu_threads=max(1, min(2, os.cpu_count() or 1)), num_workers=1
        )
    return _WHISPER_MODEL_CACHE[model_name]


def _whisper_highlight_signal(video, log):
    """Лёгкий речевой сигнал Whisper tiny для ранжирования моментов."""
    try:
        import faster_whisper
    except Exception as ex:
        raise RuntimeError("Для AI-анализа речи установи faster-whisper: " + str(ex))
    log("AI: распознаю речь Whisper tiny (экономный режим)...")
    with _WHISPER_HIGHLIGHT_LOCK:
        model = _get_whisper_model("tiny")
        segments, _ = model.transcribe(
            video, vad_filter=True, beam_size=1, best_of=1,
            temperature=0, condition_on_previous_text=False
        )
        bins = []
        markers = ("ах", "вау", "нет", "да", "что", "как", "почему", "серьёзно", "жесть",
                   "ого", "лол", "хаха", "ха-ха", "не может", "капец", "вот это", "побед", "проиг",
                   "невероятно", "офигеть", "обалдеть", "чего", "погодите", "смотрите", "ура",
                   "wow", "omg", "no way", "what", "really", "let's go", "insane", "crazy",
                   "unbelievable", "holy", "haha", "lol", "gg", "clutch")
        for seg in segments:
            text = (seg.text or "").lower().strip()
            if not text:
                continue
            words = len(text.split())
            marker_hits = sum(1 for word in markers if word in text)
            punctuation = text.count("!") + 0.6 * text.count("?")
            density = words / max(0.5, float(seg.end) - float(seg.start))
            value = min(5.0, density / 4.0) + marker_hits * 1.4 + punctuation * 0.8
            bins.append((max(0, int(seg.start)), max(1, int(seg.end) + 1), value))
            if CANCEL.is_set():
                raise RuntimeError("AI-анализ остановлен.")
    if not bins:
        log("AI: речь не распознана; продолжаю по звуку и движению.")
        return np.zeros(0, dtype=np.float32)
    signal = np.zeros(max(b for _, b, _ in bins), dtype=np.float32)
    for a, b, value in bins:
        signal[a:b] = np.maximum(signal[a:b], value)
    log("AI: речевые фрагменты добавлены в оценку моментов.")
    return signal


def find_moments(video, clips, L, gap, use_motion, log, heat=None, use_ai=False, progress=None, duration=0):
    if progress: progress({"stage": "Анализ звука", "percent": 8, "clips_done": 0, "clips_total": clips})
    log("Анализирую звук...")
    rms = audio_rms(video, progress=progress, duration=duration)
    if progress: progress({"stage": "Оценка звуковых пиков", "percent": 32, "clips_done": 0, "clips_total": clips})
    if len(rms) == 0:
        raise RuntimeError("В видео не найдена аудиодорожка. Для автоматического поиска моментов нужен звук.")
    a = _smooth(rms, 3)
    score = _z(a) + 0.7 * _z(a - _smooth(a, 31))
    # Virality heuristic: favor energetic, dynamic audio without claiming guaranteed virality.
    score = score + 0.25 * _z(np.maximum(0, a - np.percentile(a, 60)))
    if use_motion:
        log("Анализирую движение (долго на длинных записях)...")
        m = motion(video, progress=progress, duration=duration)
        if progress: progress({"stage": "Анализ движения", "percent": 58, "clips_done": 0, "clips_total": clips})
        if len(m):
            n = min(len(score), len(m))
            score = score[:n] + 0.5 * _z(_smooth(m[:n], 3))
    if use_ai:
        if progress: progress({"stage": "Распознавание речи", "percent": 66, "clips_done": 0, "clips_total": clips})
        speech = _whisper_highlight_signal(video, log)
        if len(speech):
            n = min(len(score), len(speech))
            score[:n] += 0.65 * _z(_smooth(speech[:n], 3))
    if heat:
        log("Учитываю «самые пересматриваемые моменты» YouTube.")
        hv = np.zeros(len(score), dtype=np.float32)
        for hs, he, val in heat:
            hv[int(hs):int(np.ceil(he))] = val
        score = score + 1.3 * _z(_smooth(hv, 5))
    if len(score) < 2:
        raise RuntimeError("Видео слишком короткое для автоматического поиска моментов.")
    if len(score) <= L:
        L = max(1, len(score) - 1)
    ws = np.convolve(score, np.ones(L), mode="valid")
    picked = []
    for i in np.argsort(-ws):
        if all(abs(i - j) >= L + gap for j in picked):
            picked.append(int(i))
        if len(picked) >= clips:
            break
    raw = []
    for i in picked:
        p = i + int(np.argmax(score[i:i + L]))
        raw.append((max(0, p - int(0.4 * L)), L, float(ws[i] / L)))
    raw.sort(key=lambda t: -t[2])
    # Это относительный рейтинг внутри текущего видео, а не прогноз просмотров.
    normalized = normalize_scores([item[2] for item in raw])
    result = [(st, ln, normalized[i]) for i, (st, ln, _) in enumerate(raw)]
    if progress: progress({"stage": "Клипы найдены", "percent": 72, "clips_done": 0, "clips_total": len(result)})
    return result


def build_cmd(video, st, ln, out, bottom, o, cap=None, bottom_ss=0, subtitles=None, mute_intervals=None, ad_blur=None):
    full_screen = bool(o.get("full_screen"))
    top_h = CH if full_screen else int(CH * o["top_ratio"]) // 2 * 2
    bot_h = 0 if full_screen else CH - top_h
    cam_on = o["cam_pos"] != "off"
    pos = {"top-left": (f"{M}", f"{M}"), "top-right": (f"W-w-{M}", f"{M}"),
           "bottom-left": (f"{M}", f"{top_h}-h-{M}"), "bottom-right": (f"W-w-{M}", f"{top_h}-h-{M}"),
           "seam-left": (f"{M}", f"{top_h}-h/2"), "seam-center": ("(W-w)/2", f"{top_h}-h/2"),
           "seam-right": (f"W-w-{M}", f"{top_h}-h/2")}
    fit = o["mode"] == "fit" and not full_screen
    names = ["a"] + (["b"] if fit else []) + (["c"] if cam_on else [])
    source_label = "0:v"
    g = ""
    if ad_blur and len(ad_blur) == 4:
        ax, ay, aw, ah = [max(0.0, min(1.0, float(v))) for v in ad_blur]
        if aw > 0.005 and ah > 0.005 and ax + aw <= 1.001 and ay + ah <= 1.001:
            g += (f"[0:v]split=2[adsharp][adsrc];"
                  f"[adsrc]crop=iw*{aw:.5f}:ih*{ah:.5f}:iw*{ax:.5f}:ih*{ay:.5f},boxblur=24:12[adblur];"
                  f"[adsharp][adblur]overlay=x=main_w*{ax:.5f}:y=main_h*{ay:.5f}[adclean];")
            source_label = "adclean"
    g += (f"[{source_label}]split={len(names)}" + "".join(f"[{n}]" for n in names) + ";") if len(names) > 1 else f"[{source_label}]null[a];"
    if fit:
        g += (f"[a]scale={CW}:{top_h}:force_original_aspect_ratio=increase,crop={CW}:{top_h},boxblur=25:3[bg];"
              f"[b]scale={CW}:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2[top];")
    else:
        g += f"[a]scale={CW}:{top_h}:force_original_aspect_ratio=increase,crop={CW}:{top_h}[top];"
    if full_screen:
        g += "[top]null[base];"
    else:
        g += f"[1:v]scale={CW}:{bot_h}:force_original_aspect_ratio=increase,crop={CW}:{bot_h},setsar=1[bot];[top][bot]vstack[base];"
    if cam_on:
        x, y = pos[o["cam_pos"]]
        cx, cy, cw, chh = o["cam_src"]
        g += (f"[c]crop=iw*{cw:.4f}:ih*{chh:.4f}:iw*{cx:.4f}:ih*{cy:.4f},scale={int(o['cam_width'])}:-2[cam];"
              f"[base][cam]overlay={x}:{y}[v0];")
    else:
        g += "[base]null[v0];"
    if cap:
        cap_input = 1 if full_screen else 2
        g += f"[v0][{cap_input}:v]overlay=(W-w)/2:{cap[1]}[v]"
    else:
        g += "[v0]null[v]"
    if subtitles:
        style = (r"FontName=Montserrat\,FontSize=20\,PrimaryColour=&H00FFFFFF"
                 r"\,OutlineColour=&H80000000\,BorderStyle=1\,Outline=3"
                 r"\,Shadow=1\,Alignment=2\,MarginV=100")
        g += (";[v]subtitles=filename='" + subtitle_filter_path(subtitles)
              + "':force_style='" + style + "'[vsub]")
        video_map = "[vsub]"
    else:
        video_map = "[v]"
    cmd = [FFMPEG, "-y", "-v", "error", "-t", str(ln), *ffmpeg_input_args(video, seek=st)]
    if not full_screen:
        cmd += (["-stream_loop", "-1", "-ss", f"{bottom_ss:.2f}", "-i", bottom] if bottom else
                ["-f", "lavfi", "-i", f"color=c=0x15171c:s={CW}x{bot_h}:r=30"])
    if cap:
        cmd += ["-loop", "1", "-i", cap[0]]
    # Цензуру аудио применяем отдельным output-фильтром -af, не смешивая
    # аудиограф с видеографом. Так сохраняется необязательная аудиодорожка 0:a?
    audio_filter = None
    if mute_intervals:
        expr = "+".join(f"between(t,{max(0.0,float(a)-0.10):.3f},{min(float(ln),float(b)+0.12):.3f})"
                        for a, b in mute_intervals if float(b) > float(a))
        if expr:
            audio_filter = f"volume=0:enable='{expr}'"
    cmd += ["-filter_complex_threads", "2", "-filter_complex", g, "-map", video_map,
            "-map", "0:a?", "-t", str(ln), "-r", "30", "-c:v", "libx264",
            "-preset", "veryfast", "-crf", "23", "-threads", "2",
            "-pix_fmt", "yuv420p"]
    if audio_filter:
        cmd += ["-af", audio_filter]
    cmd += ["-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", out]
    return cmd


def library(folder):
    fs = []
    for ext in ("mp4", "mov", "mkv", "webm"):
        fs += glob.glob(os.path.join(folder, "*." + ext))
    return sorted(fs)


def download_library(url, folder, log, progress=None):
    """Скачать ролик по ссылке (YouTube и др.) в папку с видео для низа."""
    from yt_dlp import YoutubeDL
    os.makedirs(folder, exist_ok=True)
    def hook(d):
        if CANCEL.is_set():
            raise RuntimeError("Скачивание остановлено.")
        if progress and d.get("status") == "downloading":
            downloaded = int(d.get("downloaded_bytes") or 0)
            total = int(d.get("total_bytes") or d.get("total_bytes_estimate") or 0)
            progress({"status": "downloading",
                      "percent": min(100.0, downloaded * 100.0 / total) if total else None,
                      "downloaded": downloaded, "total": total,
                      "speed": float(d.get("speed") or 0), "eta": d.get("eta"),
                      "filename": os.path.basename(d.get("filename") or "")})
    opts = ydl_opts(format="bv*[height<=720]+ba/b[height<=720]/b", outtmpl=os.path.join(folder, "%(title).70s [%(id)s].%(ext)s"), nopart=True, retries=10, file_access_retries=20, progress_hooks=[hook])
    try:
        with YoutubeDL(opts) as y:
            info = y.extract_info(url, download=True)
    except Exception as ex:
        raise RuntimeError(explain(ex))
    p = ((info or {}).get("requested_downloads") or [{}])[0].get("filepath")
    if not p or not os.path.exists(p):
        fs = library(folder)
        p = max(fs, key=os.path.getmtime) if fs else None
    if not p:
        raise RuntimeError("Не удалось скачать ролик. Проверь ссылку.")
    log("Добавлено в мои ролики: " + os.path.basename(p))
    return p


def pick_bottom(choice, o, ln, tag, log):
    """Вернёт (файл, смещение) для низа ролика: видео из библиотеки или нарисованная анимация."""
    top_h = int(CH * o["top_ratio"]) // 2 * 2
    if choice == MY:
        files = library(o["asmr_dir"])
        choice = "file:" + random.choice(files) if files else None
    if choice is None:
        return None, 0
    if choice.startswith("file:"):
        p = choice[5:]
        if not os.path.exists(p):
            return None, 0
        d = duration(p)
        return p, (random.uniform(0, d - ln - 1) if d > ln + 2 else 0)
    log(f"Рисую анимацию «{choice}»...")
    return anims.gen_video(choice, ln, CH - top_h, os.path.join(WORK, f"anim_{tag}.mp4"), FFMPEG, random.random(), NOWIN), 0


def clip_text(o, k):
    if o["cap_mode"] == "none":
        return ""
    return o["cap_all"] if o["cap_mode"] == "all" else o["captions"].get(k, "")


def make_cap(text, o, tag):
    if not text.strip():
        return None
    im = caption_image(text, o["font"], o["cap_size"], o["outline"])
    png = os.path.join(WORK, f"cap_{tag}.png")
    im.save(png)
    return png, cap_y(im.height, o["cap_pos"])


def transcribe_clip(video, start, length, log, language="auto"):
    """Распознаёт речь для субтитров. Модель faster-whisper загружается при первом запуске."""
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise RuntimeError("Для умных субтитров не установлен faster-whisper. Обнови приложение до MAXIMUM.") from e
    model_name = os.environ.get("NAREZKI_WHISPER_MODEL", "tiny")
    log(f"Распознаю речь (Whisper {model_name}, экономный режим)...")
    model = _get_whisper_model(model_name)
    lang = None if language == "auto" else language
    audio_part = os.path.join(WORK, f"whisper_{int(start*1000)}_{int(length*1000)}.wav")
    run([FFMPEG, "-y", "-v", "error", "-t", str(length), *ffmpeg_input_args(video, seek=start), "-vn", "-ac", "1", "-ar", "16000", audio_part], check=True)
    segments, _ = model.transcribe(audio_part, language=lang, vad_filter=True, beam_size=3, word_timestamps=True)
    result = []
    for seg in segments:
        a, b = max(0.0, seg.start), min(length, seg.end)
        text = (seg.text or "").strip()
        if b <= a or not text:
            continue
        # Используем временные метки каждого слова Whisper.
        words = getattr(seg, "words", None) or []
        added = False
        for word in words:
            word_text = (getattr(word, "word", "") or "").strip()
            word_start = getattr(word, "start", None)
            word_end = getattr(word, "end", None)
            wa = max(0.0, float(a if word_start is None else word_start))
            wb = min(length, float(b if word_end is None else word_end))
            if word_text and wb > wa:
                result.append((wa, wb, word_text))
                added = True
        # Запасной вариант для версий Whisper без word timestamps.
        if not added:
            result.append((a, b, text))
        if CANCEL.is_set():
            raise RuntimeError("Создание роликов остановлено.")
    try:
        os.remove(audio_part)
    except OSError:
        pass
    return result


def write_srt(segments, path):
    def stamp(t):
        ms = int(max(0, t) * 1000)
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        sec, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{sec:02d},{ms:03d}"
    with open(path, "w", encoding="utf-8") as f:
        for i, (a, b, txt) in enumerate(segments, 1):
            f.write(f"{i}\n{stamp(a)} --> {stamp(b)}\n{txt}\n\n")


def subtitle_filter_path(path):
    # Escape a filename for FFmpeg's filter-option parser (not the shell).
    # Use one backslash for special characters; quote the filename explicitly
    # as filename=... in the subtitles filter below.
    value = os.path.abspath(path).replace("\\", "/")
    value = value.replace("\\", r"\\\\")
    for char in (":", "'", ",", "[", "]", ";"):
        value = value.replace(char, "\\" + char)
    return value


PROFANITY_WORDS = {
    "бля", "блять", "блядь", "сука", "сучка", "нахуй", "нахуя", "похуй",
    "хуй", "хуя", "пизда", "пиздец", "ебать", "ебал", "ебан", "ебл",
    "заеб", "уеб", "мудак", "гандон", "fuck", "fucking", "fucked",
    "shit", "bullshit", "bitch", "asshole", "cunt"
}


def profanity_intervals(segments):
    """Находит таймкоды нецензурных слов в результатах Whisper."""
    found = []
    roots = ("пизд", "еб", "ху", "бляд", "нах", "заеб", "уеб")
    for a, b, text in segments:
        words = re.findall(r"[a-zа-яё]+", str(text).lower())
        if any(word in PROFANITY_WORDS or word.startswith(roots) for word in words):
            found.append((max(0.0, float(a)), max(float(a), float(b))))
    merged = []
    for a, b in sorted(found):
        if merged and a <= merged[-1][1] + 0.08:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def render(video, moments, idxs, o, log, progress=None):
    os.makedirs(o["out_dir"], exist_ok=True)
    sel = list(o.get("bg_sel") or [None])
    done = []
    total = len(idxs)
    for pos, k in enumerate(idxs):
        if progress: progress({"stage": f"Монтаж клипа {pos + 1} из {total}", "percent": 72 + (pos / max(1, total)) * 27, "clips_done": len(done), "clips_total": total})
        if CANCEL.is_set():
            raise RuntimeError("Создание роликов остановлено.")
        st, ln, _ = moments[k]
        out = os.path.join(o["out_dir"], f"clip_{k+1}_{hms(st).replace(':', '-')}.mp4")
        cap = make_cap(clip_text(o, k), o, k)
        srt = None
        mute_intervals = []
        if o.get("auto_subtitles") or o.get("censor_profanity"):
            parts = transcribe_clip(video, st, ln, log, o.get("subtitle_language", "auto"))
            if o.get("auto_subtitles") and parts:
                srt = os.path.join(WORK, f"subs_{k}.srt")
                write_srt(parts, srt)
            elif o.get("auto_subtitles"):
                log("Речь не распознана — ролик будет без субтитров.")
            if o.get("censor_profanity") and parts:
                mute_intervals = profanity_intervals(parts)
                log(f"Цензура речи: найдено слов для заглушения — {len(mute_intervals)}.")
            elif o.get("censor_profanity"):
                log("Не удалось распознать речь для цензуры.")
        if o.get("full_screen"):
            bottom, ss = None, 0
        else:
            try:
                bottom, ss = pick_bottom(random.choice(sel), o, ln, k, log)
            except Exception as e:
                log(f"Низ не получился ({e}), будет тёмный фон.")
                bottom, ss = None, 0
        if CANCEL.is_set():
            raise RuntimeError("Создание роликов остановлено.")
        log(f"Собираю ролик {k+1}: с {hms(st)} ...")
        ad_rect = o.get("ad_blur_rect") if o.get("blur_ads") else None
        cmd = build_cmd(video, st, ln, out, bottom, o, cap, ss, srt, mute_intervals=mute_intervals, ad_blur=ad_rect)
        # FFmpeg отдаёт время обработки, чтобы полоса двигалась внутри каждого клипа.
        cmd[-1:-1] = ["-progress", "pipe:1", "-nostats"]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, bufsize=1, creationflags=NOWIN)
        clip_pct = 0.0
        while True:
            if CANCEL.is_set():
                proc.kill()
                proc.wait()
                raise RuntimeError("Создание роликов остановлено.")
            line = proc.stdout.readline()
            if not line:
                break
            if line.startswith("out_time_ms="):
                try:
                    clip_pct = max(clip_pct, min(100.0, float(line.split("=", 1)[1]) / max(1.0, ln * 1000000.0) * 100.0))
                    if progress:
                        overall = 72 + ((pos + clip_pct / 100.0) / max(1, total)) * 28
                        progress({"stage": f"Монтаж клипа {pos + 1} из {total}", "percent": overall,
                                  "clips_done": len(done), "clips_total": total})
                except (ValueError, ZeroDivisionError):
                    pass
        code = proc.wait()
        if CANCEL.is_set():
            raise RuntimeError("Создание роликов остановлено.")
        if code:
            log(f"Ошибка сборки клипа {k+1}: FFmpeg завершился с кодом {code}.")
        else:
            done.append(out)
            log("  готово: " + out)
            if progress: progress({"stage": f"Готово клипов: {len(done)} из {total}", "percent": 72 + ((pos + 1) / max(1, total)) * 28, "clips_done": len(done), "clips_total": total})
    return done


def make_preview(video, st, o, text, choice, log, secs=5):
    """Короткий пробный ролик в маленьком размере: список кадров для показа в окне."""
    if CANCEL.is_set():
        raise RuntimeError("Предпросмотр остановлен.")
    if o.get("full_screen"):
        bottom, ss = None, 0
    else:
        bottom, ss = pick_bottom(choice, o, secs, "pv", log)
    out = os.path.join(WORK, "preview.mp4")
    r = run(build_cmd(video, st, secs, out, bottom, o, make_cap(text, o, "pv"), ss), capture_output=True, text=True, errors="replace")
    if r.returncode:
        raise RuntimeError(r.stderr[-300:])
    for f in glob.glob(os.path.join(WORK, "pv_*.png")) + glob.glob(os.path.join(WORK, "pv_*.jpg")):
        try:
            os.remove(f)
        except OSError:
            pass
    run([FFMPEG, "-y", "-v", "error", "-i", out,
         "-vf", "fps=8,scale=216:384", "-threads", "1",
         os.path.join(WORK, "pv_%03d.jpg")])
    frames = []
    for p in sorted(glob.glob(os.path.join(WORK, "pv_*.jpg"))):
        with Image.open(p) as frame:
            frame.load()
            frames.append(frame.convert("RGB"))
        try:
            os.remove(p)
        except OSError:
            pass
    return frames


def selftest(video, out, asmr):
    mom = find_moments(video, 2, 20, 30, False, print)
    o = {"top_ratio": 0.5, "mode": "fit", "cam_pos": "seam-center", "cam_width": 380, "cam_src": (0.75, 0.72, 0.25, 0.28),
         "asmr_dir": asmr, "out_dir": out, "font": "Russo One", "outline": "#e53030", "cap_size": 88, "cap_pos": 10,
         "cap_mode": "per", "cap_all": "", "captions": {0: "Вот это поворот!", 1: "Ну и катка вышла в этот раз"},
         "bg_sel": ["Паркур по блокам", MY]}
    print("rendered", render(video, mom, [0, 1], o, print))
    fr = make_preview(video, 90, o, "Привет", "Бегущий шарик", print, 3)
    print("preview frames", len(fr), fr[0].size)
