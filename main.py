# -*- coding: utf-8 -*-
"""Нарезки со стримов: интерфейс."""
import os, sys, json, queue, threading, subprocess, shutil, urllib.request, hashlib, tempfile, re
import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk
from PIL import Image, ImageTk, ImageDraw
import core
from core import (probe, get_stream_source, parse_t, HOME, MY, POSITIONS, OUTLINES, FONTS, hms, duration, download, get_frame, find_moments, render,
                  make_preview, compose_preview, download_library, library)
import anims
try:
    from build_info import BUILD_ID
except Exception:
    BUILD_ID = "development"

GITHUB_RELEASE_API = "https://api.github.com/repos/hizix800/autonarezki/releases/tags/latest"

# Палитра Klipak: графитовая основа и розовые акценты по референсу.
BG, SIDE, CARD, CARD2 = "#130F16", "#1B141E", "#251B29", "#332437"
ACC, ACC_H, TXT, MUTE = "#F078B4", "#DE5599", "#FFF7FC", "#C6B4C2"
ACC2, BORDER, SUCCESS = "#F078B4", "#503448", "#73DDB5"
HOT_H = "#C94386"
CAP_MODES = {"Своя для каждого клипа": "per", "Одна для всех": "all", "Нет": "none"}
STREAM_MODES = {"Целиком": "fit", "На всю часть": "fill"}


class App(ctk.CTk):
    def __init__(self):
        ctk.set_appearance_mode("dark")
        super().__init__(fg_color=BG)
        self.title("Klipak — Video Editor")
        self.geometry("1440x900")
        self.minsize(1100, 700)
        self.q = queue.Queue()
        self._progress_lock = threading.Lock()
        self._latest_progress = None
        self._progress_started = None
        self._progress_last_percent = 0.0
        self._preview_request = 0
        self._preview_busy = False
        self._preview_pending = None
        self.video = None
        self.moments, self.m_frames, self.m_vars, self.m_cards, self.m_entries = [], [], [], [], []
        self.captions, self.cap_all, self.cur_idx = {}, "", None
        self.stream_img = None
        self._placeholder_img = None
        self.heat = None
        self.rect = (0.75, 0.72, 0.25, 0.28)
        self.ad_rect = (0.0, 0.0, 0.0, 0.0)
        self._ad_selecting = False
        self.img = None
        self.pv_w, self.pv_h = 282, 500
        self.play = None
        self._pv_job = None
        self.keep = []
        self.tiles, self.lib_cache, self.anim_frames = {}, {}, {}
        self.bg_sel = set()
        self.busy_btns = []
        self.gallery_items = []
        self.gallery_vars = []
        self.gallery_images = []
        self.gallery_sort = tk.StringVar(value="Лучшие сверху")
        self._task_running = False
        self._update_info = None
        self._update_checking = False
        self._update_window = None
        self._frame_request = 0
        self._library_request = 0
        self._gallery_building = False
        self._gallery_started = False
        self._library_started = False
        self.F = ctk.CTkFont(family="Segoe UI", size=14)
        self.FB = ctk.CTkFont(family="Segoe UI", size=15, weight="bold")
        self.FT = ctk.CTkFont(family="Segoe UI", size=25, weight="bold")
        self.FS = ctk.CTkFont(family="Segoe UI", size=12)
        self._vars()
        self._settings_job = None
        self.v_ai = tk.BooleanVar(value=True)
        self._ui()
        self._attach_settings_autosave()
        # Колесо мыши работает над всей областью прокрутки, а не только над полосой.
        self.bind_all("<MouseWheel>", self._on_mousewheel, add="+")
        self.bind_all("<Button-4>", self._on_mousewheel, add="+")
        self.bind_all("<Button-5>", self._on_mousewheel, add="+")
        self.log("Вставь ссылку на запись Twitch — Klipak найдёт и смонтирует клипы без загрузки полного VOD.")
        self.show("search")
        self.after(150, self.update_preview)
        self.after(2200, self.check_for_updates)
        self.after(100, self._pump)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        threading.Thread(target=core.kill_orphans, daemon=True).start()

    def on_close(self):
        self._save_settings()
        core.CANCEL.set()
        core.kill_ffmpeg()
        self.destroy()

    # ---------- переменные
    def _vars(self):
        self.v_cap_mode = tk.StringVar(value="Своя для каждого клипа")
        self.v_cap_all = tk.StringVar()
        self.v_size = tk.DoubleVar(value=88)
        self.v_pos = tk.DoubleVar(value=10)
        self.v_outline = tk.StringVar(value="Красный")
        self.v_font = tk.StringVar(value="Montserrat")
        self.v_cam = tk.StringVar(value="Снизу справа (стрима)")
        self.v_camw = tk.DoubleVar(value=380)
        self.v_top = tk.DoubleVar(value=0.5)
        self.v_stream = tk.StringVar(value="Целиком")
        self.v_layout = tk.StringVar(value="Один клип на весь экран")
        self.v_asmr = tk.StringVar(value=os.path.join(HOME, "asmr"))
        self.v_out = tk.StringVar(value=os.path.join(HOME, "clips"))
        self.v_motion = tk.BooleanVar(value=False)
        self.v_auto_subs = tk.BooleanVar(value=False)
        self.v_censor_profanity = tk.BooleanVar(value=False)
        self.v_blur_ads = tk.BooleanVar(value=False)
        self.v_sub_lang = tk.StringVar(value="Авто")
        for v in (self.v_cap_all, self.v_size, self.v_pos, self.v_outline, self.v_font, self.v_camw, self.v_top):
            v.trace_add("write", lambda *a: self._changed())
        self._settings_path = os.path.join(HOME, "klipak_settings.json")
        self._load_settings()

    def _setting_vars(self):
        return {
            "v_cap_mode": self.v_cap_mode, "v_cap_all": self.v_cap_all,
            "v_size": self.v_size, "v_pos": self.v_pos, "v_outline": self.v_outline,
            "v_font": self.v_font, "v_cam": self.v_cam, "v_camw": self.v_camw,
            "v_top": self.v_top, "v_stream": self.v_stream, "v_layout": self.v_layout, "v_asmr": self.v_asmr,
            "v_out": self.v_out, "v_motion": self.v_motion,
            "v_auto_subs": self.v_auto_subs, "v_sub_lang": self.v_sub_lang,
            "v_censor_profanity": self.v_censor_profanity, "v_blur_ads": self.v_blur_ads,
        }

    def _load_settings(self):
        try:
            with open(self._settings_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for name, var in self._setting_vars().items():
                if name in data.get("variables", {}):
                    try:
                        var.set(data["variables"][name])
                    except (tk.TclError, TypeError, ValueError):
                        pass
            self.rect = tuple(data.get("rect", self.rect))
            self.ad_rect = tuple(data.get("ad_rect", self.ad_rect))
            self.captions = {int(k): str(v) for k, v in data.get("captions", {}).items()}
            self.cap_all = str(data.get("cap_all", self.cap_all))
            self.bg_sel = set(data.get("bg_sel", self.bg_sel))
            # Старый дефолтный выбор был автоматическим, а не действием пользователя.
            if self.bg_sel == {"Шарик и кольца"}:
                self.bg_sel.clear()
            geometry = data.get("geometry")
            if isinstance(geometry, str) and "x" in geometry:
                self.geometry(geometry)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError) as e:
            print("Не удалось загрузить настройки Klipak:", e)

    def _attach_settings_autosave(self):
        for var in self._setting_vars().values():
            var.trace_add("write", lambda *args: self._schedule_settings_save())
        self._schedule_settings_save()

    def _schedule_settings_save(self):
        if self._settings_job is not None:
            try:
                self.after_cancel(self._settings_job)
            except Exception:
                pass
        self._settings_job = self.after(500, self._save_settings)

    def _save_settings(self):
        self._settings_job = None
        try:
            os.makedirs(HOME, exist_ok=True)
            data = {
                "version": 1,
                "variables": {name: var.get() for name, var in self._setting_vars().items()},
                "rect": list(self.rect),
                "ad_rect": list(self.ad_rect),
                "captions": {str(k): v for k, v in self.captions.items()},
                "cap_all": self.cap_all,
                "bg_sel": sorted(self.bg_sel),
                "geometry": self.geometry(),
            }
            temp_path = self._settings_path + ".tmp"
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(temp_path, self._settings_path)
        except (OSError, tk.TclError, TypeError, ValueError) as e:
            print("Не удалось сохранить настройки Klipak:", e)

    # ---------- каркас
    def card(self, parent, title=None, pad=(0, 14)):
        f = ctk.CTkFrame(parent, fg_color=CARD, corner_radius=20,
                         border_width=1, border_color=BORDER)
        f.pack(fill="x", pady=pad)
        if title:
            ctk.CTkLabel(f, text=title, font=self.FB,
                         text_color=TXT).pack(anchor="w", padx=20, pady=(17, 9))
        return f

    def btn(self, parent, text, cmd, accent=False, **kw):
        # Apple-inspired: спокойные capsule-кнопки, ясная иерархия,
        # без резких обводок и случайных синих оттенков.
        height = kw.pop("height", 40)
        radius = kw.pop("corner_radius", 14)
        normal = ACC if accent else "#302633"
        hover = "#F58BC0" if accent else "#403342"
        pressed = "#D95798" if accent else "#514253"
        border = "#F58BC0" if accent else "#493A4B"
        def invoke():
            try:
                b.configure(fg_color=pressed)
                self.after(100, lambda: b.configure(fg_color=normal) if b.winfo_exists() else None)
            except Exception:
                pass
            if cmd:
                cmd()
        b = ctk.CTkButton(parent, text=text, command=invoke, corner_radius=radius,
                          height=height, font=self.FB if accent else self.F,
                          fg_color=normal, hover_color=hover, text_color="#FFFFFF" if accent else TXT,
                          border_width=0 if accent else 1, border_color=border,
                          **kw)
        return b

    def row(self, parent, label, w=150):
        f = ctk.CTkFrame(parent, fg_color="transparent")
        f.pack(fill="x", padx=18, pady=4)
        ctk.CTkLabel(f, text=label, width=w, anchor="w", font=self.F, text_color=MUTE).pack(side="left")
        return f

    def slider(self, parent, label, var, lo, hi):
        f = self.row(parent, label)
        ctk.CTkSlider(f, from_=lo, to=hi, variable=var, progress_color=ACC, button_color=ACC, button_hover_color=ACC_H,
                      fg_color=CARD2).pack(side="left", fill="x", expand=True)

    def switch_row(self, parent, label, variable, command=None):
        """Компактный тумблер в стиле референса: розовый ON, серый OFF."""
        f = ctk.CTkFrame(parent, fg_color="transparent")
        f.pack(fill="x", padx=18, pady=5)
        ctk.CTkLabel(f, text=label, font=self.F, text_color=TXT,
                     anchor="w").pack(side="left", fill="x", expand=True)
        ctk.CTkSwitch(f, text="", variable=variable, command=command,
                      width=46, height=26, switch_width=42, switch_height=22,
                      progress_color=ACC, button_color="#FFFFFF",
                      button_hover_color="#E8E8EC", fg_color="#484852",
                      hover=False).pack(side="right", padx=(8, 2))
        return f

    def _ui(self):
        # Единая рабочая поверхность: настройки слева, процесс и ролики в центре,
        # предпросмотр справа. Никаких переключаемых страниц и скрытых галерей.
        self.grid_columnconfigure(0, weight=0, minsize=278)
        self.grid_columnconfigure(1, weight=1)
        self.grid_columnconfigure(2, weight=0, minsize=292)
        self.grid_rowconfigure(0, weight=0)
        self.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(self, fg_color="#17121A", corner_radius=0, height=62)
        header.grid(row=0, column=0, columnspan=3, sticky="ew")
        header.grid_propagate(False)
        brand = ctk.CTkFrame(header, fg_color="transparent")
        brand.pack(side="left", padx=20)
        ctk.CTkLabel(brand, text="✦", width=34, height=34, corner_radius=11,
                     fg_color=ACC, text_color="white",
                     font=ctk.CTkFont(size=20, weight="bold")).pack(side="left")
        ctk.CTkLabel(brand, text="KLIPAK", font=ctk.CTkFont(size=18, weight="bold"),
                     text_color=TXT).pack(side="left", padx=10)
        ctk.CTkLabel(header, text="АВТОНАРЕЗКА СТРИМОВ  ·  9:16",
                     font=self.FS, text_color=MUTE).pack(side="left", padx=18)
        ctk.CTkLabel(header, text="●  ГОТОВ К РАБОТЕ", font=self.FS,
                     text_color=SUCCESS).pack(side="right", padx=18)
        self.update_btn = self.btn(header, "Проверить обновления", self.on_update_button,
                                   width=166, height=34, corner_radius=17)
        self.update_btn.pack(side="right", padx=8)

        # Левая панель настроек — постоянно видна и прокручивается независимо.
        side = ctk.CTkFrame(self, fg_color="#17121A", corner_radius=0)
        side.grid(row=1, column=0, sticky="nsew")
        side.grid_rowconfigure(0, weight=1)
        side.grid_columnconfigure(0, weight=1)
        settings = ctk.CTkScrollableFrame(side, fg_color="transparent",
            scrollbar_button_color="#76516A", scrollbar_button_hover_color=ACC,
            corner_radius=0)
        settings.grid(row=0, column=0, sticky="nsew", padx=7, pady=8)
        settings._parent_canvas.configure(yscrollincrement=22, highlightthickness=0, bd=0)
        ctk.CTkLabel(settings, text="НАСТРОЙКИ КЛИПА", font=self.FB,
                     text_color=TXT).pack(anchor="w", padx=9, pady=(8, 12))

        c = self.card(settings, "Количество и длина")
        f = self.row(c, "Клипов", w=86)
        self.n_clips = ctk.CTkOptionMenu(f, values=[str(i) for i in (1,2,3,4,5,6,8,10,15,20)],
            width=86, height=32, fg_color=CARD2, button_color=ACC, button_hover_color=ACC_H)
        self.n_clips.set("10")
        self.n_clips.pack(side="right")
        f = self.row(c, "Длина, сек", w=86)
        self.sec = tk.StringVar(value="32")
        ctk.CTkEntry(f, textvariable=self.sec, width=86, height=32,
                     fg_color=CARD2, border_width=0).pack(side="right")
        self.switch_row(c, "Не повторять моменты", tk.BooleanVar(value=True))
        self.switch_row(c, "AI-анализ речи", self.v_ai)
        self.switch_row(c, "Учитывать движение", self.v_motion)

        c = self.card(settings, "Что искать")
        ctk.CTkLabel(c, text="Приоритеты анализа", font=self.FS,
                     text_color=MUTE).pack(anchor="w", padx=14, pady=(0, 7))
        self.search_weights = {}
        for label, value in (("Выстрелы",8),("Смех",7),("Чат",6),("Крики",0),
                             ("Удары",0),("Громкость",3),("Восклицания",0)):
            f = ctk.CTkFrame(c, fg_color="transparent")
            f.pack(fill="x", padx=12, pady=2)
            ctk.CTkLabel(f, text=label, width=92, anchor="w",
                         font=self.FS, text_color=TXT).pack(side="left")
            val = ctk.CTkLabel(f, text=str(value), width=20, font=self.FS,
                               text_color=ACC)
            val.pack(side="right")
            scale = ctk.CTkSlider(f, from_=0, to=10, number_of_steps=10,
                height=14, progress_color=ACC, button_color=ACC,
                button_hover_color=ACC_H, fg_color=CARD2,
                command=lambda v, label=label, out=val: out.configure(text=str(int(float(v)))))
            scale.set(value); scale.pack(side="left", fill="x", expand=True, padx=7)
            self.search_weights[label] = scale

        c = self.card(settings, "Кадр и веб-камера")
        ctk.CTkSegmentedButton(c, values=["С вебкой", "Без вебки", "Весь кадр"],
            selected_color=ACC, selected_hover_color=ACC_H,
            unselected_color=CARD2, fg_color=CARD2,
            command=lambda v: self.v_cam.set("Без вебки" if v == "Без вебки" else "Снизу справа (стрима)")).pack(fill="x", padx=12, pady=(0, 8))
        f = self.row(c, "Разрешение", w=86)
        self.height = ctk.CTkOptionMenu(f, values=["480","720","1080"], width=86,
            height=32, fg_color=CARD2, button_color=ACC)
        self.height.set("720"); self.height.pack(side="right")

        c = self.card(settings, "Оформление")
        self.switch_row(c, "Субтитры", self.v_auto_subs, self._changed)
        self.switch_row(c, "Закрывать мат", self.v_censor_profanity, self._changed)
        self.switch_row(c, "Размывать рекламу", self.v_blur_ads, self._changed)
        f = self.row(c, "Шрифт", w=86)
        ctk.CTkOptionMenu(f, values=list(FONTS), variable=self.v_font,
            width=132, height=30, fg_color=CARD2, button_color=ACC).pack(side="right")
        f = self.row(c, "Обводка", w=86)
        ctk.CTkOptionMenu(f, values=list(OUTLINES), variable=self.v_outline,
            width=132, height=30, fg_color=CARD2, button_color=ACC).pack(side="right")
        self.btn(settings, "Открыть папку клипов", self.open_out,
                 height=36).pack(fill="x", padx=7, pady=(2, 10))

        # Центральная область: компактная панель процесса сверху и рабочая зона.
        center = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        center.grid(row=1, column=1, sticky="nsew")
        center.grid_columnconfigure(0, weight=1)
        center.grid_rowconfigure(1, weight=1)

        process = ctk.CTkFrame(center, fg_color="#211923", corner_radius=16,
                                border_width=1, border_color=BORDER)
        process.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 7))
        top = ctk.CTkFrame(process, fg_color="transparent")
        top.pack(fill="x", padx=12, pady=(10, 3))
        ctk.CTkLabel(top, text="ПРОЦЕСС", font=self.FS,
                     text_color=MUTE).pack(side="left", padx=(0, 9))
        self.bar = ctk.CTkProgressBar(top, progress_color=ACC,
            fg_color="#493344", height=8)
        self.bar.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.bar.set(0)
        self.b_stop = ctk.CTkButton(top, text="Стоп", width=68, height=30,
            corner_radius=10, fg_color="#40313E", hover_color="#5A4055",
            text_color=TXT, state="disabled", command=self.on_cancel)
        self.b_stop.pack(side="right")
        self.progress_info = ctk.CTkLabel(process, text="Вставь ссылку на запись Twitch или Kick",
            font=self.FS, text_color=MUTE, anchor="w")
        self.progress_info.pack(fill="x", padx=13, pady=(2, 9))
        self.logbox = ctk.CTkTextbox(process, height=34, fg_color="transparent",
            text_color="#B9AAB6", font=self.FS, border_width=0)
        self.logbox.pack(fill="x", padx=8, pady=(0, 5))

        host = ctk.CTkFrame(center, fg_color=BG, corner_radius=0)
        host.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 8))
        host.grid_columnconfigure(0, weight=1); host.grid_rowconfigure(0, weight=1)
        inner = ctk.CTkScrollableFrame(host, fg_color="transparent",
            scrollbar_button_color="#76516A", scrollbar_button_hover_color=ACC,
            corner_radius=0)
        inner.grid(row=0, column=0, sticky="nsew")
        inner._parent_canvas.configure(yscrollincrement=24, highlightthickness=0, bd=0)
        self.pages = {"search": (host, inner)}
        self._page_search(inner)

        # Правая колонка — отдельный предпросмотр, не участвует в прокрутке центра.
        prev = ctk.CTkFrame(self, fg_color="#17121A", corner_radius=0)
        prev.grid(row=1, column=2, sticky="nsew")
        ctk.CTkLabel(prev, text="ПРЕВЬЮ КЛИПА", font=self.FB,
                     text_color=TXT).pack(anchor="w", padx=16, pady=(18, 10))
        fr = ctk.CTkFrame(prev, fg_color="#09080D", corner_radius=15,
                          border_width=1, border_color=BORDER)
        fr.pack(padx=10, pady=(0, 10))
        self.pv_w, self.pv_h = 250, 444
        self.pv = tk.Label(fr, bg="#09080D", bd=0, width=self.pv_w, height=self.pv_h)
        self.pv.pack(padx=4, pady=4)
        self.pv.bind("<Button-1>", self._pv_drag)
        self.pv.bind("<B1-Motion>", self._pv_drag)
        self.pv_hint = ctk.CTkLabel(prev,
            text="Предпросмотр обновляется при изменении настроек.",
            font=self.FS, text_color=MUTE, wraplength=250, justify="left")
        self.pv_hint.pack(anchor="w", padx=14, pady=(2, 8))
        self.b_play = self.btn(prev, "▶  Тестовый рендер", self.on_play,
                               height=38, corner_radius=12)
        self.b_play.pack(fill="x", padx=12, pady=(4, 12))
        self.busy_btns.append(self.b_play)

    def _on_mousewheel(self, event):
        """Прокручивает активную страницу колесом мыши на Windows и Linux."""
        pages = getattr(self, "pages", {})
        for host, inner in pages.values():
            try:
                if not host.winfo_ismapped():
                    continue
                x, y = event.x_root, event.y_root
                left, top = host.winfo_rootx(), host.winfo_rooty()
                if not (left <= x < left + host.winfo_width() and
                        top <= y < top + host.winfo_height()):
                    continue
                canvas = getattr(inner, "_parent_canvas", None)
                if canvas is None:
                    return None
                if getattr(event, "num", None) == 4:
                    steps = -3
                elif getattr(event, "num", None) == 5:
                    steps = 3
                else:
                    delta = getattr(event, "delta", 0)
                    if not delta:
                        return None
                    steps = -int(delta / 120) if abs(delta) >= 120 else (-1 if delta > 0 else 1)
                canvas.yview_scroll(steps, "units")
                return "break"
            except (tk.TclError, AttributeError):
                return None
        return None

    def _url_keyboard_layout(self, event):
        """Позволяет печатать URL, даже если активна русская раскладка."""
        if not event.char or event.state & 0x4:  # Ctrl/комбинации оставляем Tk
            return None
        mapped = core.russian_layout_to_latin(event.char)
        if mapped == event.char:
            return None
        try:
            self.url.delete("sel.first", "sel.last")
        except tk.TclError:
            pass
        self.url.insert("insert", mapped)
        return "break"

    def on_update_button(self):
        if self._update_info:
            self.download_and_install_update()
        else:
            self.check_for_updates(force=True)

    def check_for_updates(self, force=False):
        if self._update_checking:
            return
        self._update_checking = True
        if hasattr(self, "update_btn"):
            self.update_btn.configure(text="Проверяю…", state="disabled")

        def worker():
            try:
                request = urllib.request.Request(
                    GITHUB_RELEASE_API,
                    headers={"Accept": "application/vnd.github+json",
                             "User-Agent": "Klipak-Updater"})
                with urllib.request.urlopen(request, timeout=15) as response:
                    release = json.loads(response.read().decode("utf-8"))
                body = release.get("body") or ""
                match = re.search(r"Build:\s*([0-9a-f]{40})", body, re.I)
                latest_build = match.group(1).lower() if match else None
                assets = release.get("assets") or []
                installer = next((a for a in assets if a.get("name") == "Klipak-Setup.exe"), None)
                if not installer:
                    raise RuntimeError("В последнем релизе не найден установщик.")
                if not latest_build:
                    raise RuntimeError("В релизе отсутствует номер сборки.")
                available = latest_build != str(BUILD_ID).lower()
                info = {"build": latest_build, "asset": installer,
                        "version": release.get("name") or "Новая версия"}
                self.q.put(("callback", lambda a=available, i=info: self._update_check_finished(a, i)))
            except Exception as exc:
                self.q.put(("callback", lambda e=str(exc): self._update_check_failed(e)))
        threading.Thread(target=worker, daemon=True).start()

    def _update_check_finished(self, available, info):
        self._update_checking = False
        self._update_info = info if available else None
        if not hasattr(self, "update_btn") or not self.update_btn.winfo_exists():
            return
        if available:
            self.update_btn.configure(text="↓  Обновить Klipak", state="normal",
                                      fg_color=ACC, hover_color=ACC_H)
            self.log("Доступна новая версия Klipak. Нажми «Обновить Klipak» вверху.")
        else:
            self.update_btn.configure(text="✓  Последняя версия", state="normal",
                                      fg_color="#302633", hover_color="#403342")
            self.log("Klipak обновлён до последней доступной версии.")

    def _update_check_failed(self, error):
        self._update_checking = False
        if hasattr(self, "update_btn") and self.update_btn.winfo_exists():
            self.update_btn.configure(text="Повторить проверку", state="normal")
        self.log("Не удалось проверить обновления: " + error)

    def download_and_install_update(self):
        info = self._update_info
        if not info or self._task_running:
            if self._task_running:
                messagebox.showinfo("Обновление", "Сначала дождись завершения текущей обработки видео.")
            return
        asset = info["asset"]
        digest = (asset.get("digest") or "").lower()
        if not digest.startswith("sha256:"):
            messagebox.showerror("Обновление", "GitHub не предоставил контрольную сумму установщика. Обновление отменено.")
            return

        win = ctk.CTkToplevel(self)
        self._update_window = win
        win.title("Обновление Klipak")
        win.geometry("430x170")
        win.resizable(False, False)
        win.configure(fg_color=BG)
        win.transient(self)
        ctk.CTkLabel(win, text="Установка обновления", font=self.FT,
                     text_color=TXT).pack(anchor="w", padx=22, pady=(20, 6))
        status = ctk.CTkLabel(win, text="Скачиваю новую версию…", font=self.F,
                              text_color=MUTE)
        status.pack(anchor="w", padx=22, pady=(0, 12))
        bar = ctk.CTkProgressBar(win, progress_color=ACC, fg_color=CARD2, height=9)
        bar.pack(fill="x", padx=22)
        bar.set(0)
        self.update_btn.configure(text="Скачивание…", state="disabled")

        def worker():
            temp_dir = tempfile.mkdtemp(prefix="klipak-update-")
            installer_path = os.path.join(temp_dir, "Klipak-Setup.exe")
            try:
                url = asset.get("browser_download_url")
                if not url:
                    raise RuntimeError("Нет ссылки на установщик.")
                req = urllib.request.Request(url, headers={"User-Agent": "Klipak-Updater"})
                hasher = hashlib.sha256()
                downloaded = 0
                total = int(asset.get("size") or 0)
                with urllib.request.urlopen(req, timeout=60) as response, open(installer_path, "wb") as out:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                        hasher.update(chunk)
                        downloaded += len(chunk)
                        percent = downloaded / total if total else 0
                        self.q.put(("callback", lambda p=percent, n=downloaded, t=total:
                                    self._update_download_progress(bar, status, p, n, t)))
                if hasher.hexdigest().lower() != digest.split(":", 1)[1]:
                    raise RuntimeError("Контрольная сумма установщика не совпала. Файл удалён.")
                self.q.put(("callback", lambda p=installer_path: self._launch_update_installer(p)))
            except Exception as exc:
                try:
                    shutil.rmtree(temp_dir, ignore_errors=True)
                except Exception:
                    pass
                self.q.put(("callback", lambda e=str(exc): self._update_download_failed(e)))
        threading.Thread(target=worker, daemon=True).start()

    def _update_download_progress(self, bar, status, percent, downloaded, total):
        if not status.winfo_exists():
            return
        bar.set(max(0.0, min(1.0, percent)))
        if total:
            status.configure(text=f"Скачано {downloaded // (1024*1024)} из {total // (1024*1024)} МБ · {percent*100:.0f}%")
        else:
            status.configure(text=f"Скачано {downloaded // (1024*1024)} МБ")

    def _update_download_failed(self, error):
        if self._update_window and self._update_window.winfo_exists():
            self._update_window.destroy()
        if hasattr(self, "update_btn") and self.update_btn.winfo_exists():
            self.update_btn.configure(text="Повторить обновление", state="normal")
        messagebox.showerror("Не удалось обновить Klipak", error)

    def _launch_update_installer(self, installer_path):
        if not os.path.isfile(installer_path):
            self._update_download_failed("Установщик не найден после скачивания.")
            return
        if not sys.platform.startswith("win") or not getattr(sys, "frozen", False):
            messagebox.showinfo("Обновление скачано",
                                "Установщик скачан и проверен. Запусти его вручную для обновления.")
            if self._update_window and self._update_window.winfo_exists():
                self._update_window.destroy()
            return
        app_exe = os.path.abspath(sys.executable)
        batch_path = os.path.join(os.path.dirname(installer_path), "update-and-restart.cmd")
        script = (
            "@echo off\r\n"
            "setlocal\r\n"
            "set \"INSTALLER=" + installer_path + "\"\r\n"
            "set \"APP=" + app_exe + "\"\r\n"
            "timeout /t 2 /nobreak >nul\r\n"
            "\"%INSTALLER%\" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS\r\n"
            "if exist \"%APP%\" start \"\" \"%APP%\"\r\n"
            "exit /b\r\n"
        )
        try:
            with open(batch_path, "w", encoding="utf-8") as file:
                file.write(script)
            flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010) | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            subprocess.Popen(["cmd.exe", "/c", batch_path], creationflags=flags,
                             close_fds=True)
            self._save_settings()
            self.destroy()
            os._exit(0)
        except Exception as exc:
            self._update_download_failed(str(exc))

    def show(self, key="search"):
        # В Klipak используется единый экран без вкладок.
        return

    # ---------- страница: поиск
    def _page_search(self, p):
        c = self.card(p, "1. Видео или стрим по ссылке")
        self.url = ctk.CTkEntry(c, placeholder_text="Ссылка на запись Twitch (VOD)", height=42, corner_radius=12, fg_color=CARD2, border_width=0)
        self.url.pack(fill="x", padx=18, pady=(0, 8))
        self.url.bind("<KeyPress>", self._url_keyboard_layout)
        ctk.CTkCheckBox(c, text="AI-анализ речи (Whisper tiny) — точнее ищет яркие реплики",
                        variable=self.v_ai, fg_color=ACC2, hover_color=HOT_H,
                        text_color=MUTE, font=self.FS).pack(anchor="w", padx=18, pady=(0, 10))
        ctk.CTkCheckBox(c, text="Учитывать движение в кадре (медленнее)",
                        variable=self.v_motion, fg_color=ACC, hover_color=ACC_H,
                        text_color=MUTE, font=self.FS).pack(anchor="w", padx=18, pady=(0, 8))
        f = ctk.CTkFrame(c, fg_color="transparent")
        f.pack(fill="x", padx=18, pady=(0, 14))
        self.start = ctk.CTkEntry(f, placeholder_text="С (чч:мм:сс)", width=130, height=38, corner_radius=10, fg_color=CARD2, border_width=0)
        self.end = ctk.CTkEntry(f, placeholder_text="До", width=110, height=38, corner_radius=10, fg_color=CARD2, border_width=0)
        self.start.pack(side="left")
        self.end.pack(side="left", padx=8)
        self.height = ctk.CTkOptionMenu(f, values=["480", "720", "1080"], width=82, height=38, fg_color=CARD2, button_color=ACC, button_hover_color=ACC_H)
        self.height.set("720")
        self.height.pack(side="left", padx=(0, 10))
        ctk.CTkLabel(f, text="Клипов:", font=self.FS, text_color=MUTE).pack(side="left", padx=(0, 5))
        self.n_clips = ctk.CTkOptionMenu(f, values=[str(i) for i in (1, 2, 3, 4, 5, 6, 8, 10, 15, 20)], width=66, height=38, fg_color=CARD2, button_color=ACC, button_hover_color=ACC_H)
        self.n_clips.set("5")
        self.n_clips.pack(side="left")
        self.sec = tk.StringVar(value="45")
        self.b_dl = self.btn(f, "Найти и смонтировать", self.on_download, accent=True)
        self.b_dl.pack(side="right")
        self.busy_btns.append(self.b_dl)
        self.btn(f, "📁 Свой файл", self.on_open_file, width=112).pack(side="right", padx=8)

        c2 = self.card(p, "2. Где на стриме вебка")
        ctk.CTkLabel(c2, text="Потяни мышкой рамку вокруг вебки на кадре.", font=self.FS, text_color=MUTE).pack(anchor="w", padx=18)
        self.canvas = tk.Canvas(c2, width=660, height=320, bg="#080B13", highlightthickness=0)
        self.canvas.pack(padx=18, pady=8, anchor="w")
        self.canvas.bind("<ButtonPress-1>", self._cs)
        self.canvas.bind("<B1-Motion>", self._cm)
        f = ctk.CTkFrame(c2, fg_color="transparent")
        f.pack(fill="x", padx=18, pady=(0, 14))
        ctk.CTkLabel(f, text="Кадр на секунде", font=self.F, text_color=MUTE).pack(side="left")
        self.t_frame = ctk.CTkEntry(f, width=70, height=34, fg_color=CARD2, border_width=0)
        self.t_frame.insert(0, "60")
        self.t_frame.pack(side="left", padx=8)
        self.btn(f, "Обновить кадр", self.show_frame, height=34).pack(side="left")
        self.b_ad_select = self.btn(f, "Выделить рекламу на кадре", self.start_ad_selection, height=34)
        self.b_ad_select.pack(side="left", padx=8)
        ctk.CTkLabel(c2, text="Выдели рекламный блок прямоугольником на кадре. Он будет размыт в готовых клипах.", font=self.FS, text_color=MUTE, wraplength=680).pack(anchor="w", padx=18, pady=(0, 8))
        self.switch_row(c2, "Размывать выбранную область рекламы", self.v_blur_ads, self._changed)
        self.switch_row(c2, "Заглушать мат в речи", self.v_censor_profanity, self._changed)



    # ---------- страница: оформление
    def _page_design(self, p):
        c = self.card(p, "Надпись сверху")
        f = ctk.CTkFrame(c, fg_color="transparent")
        f.pack(fill="x", padx=18, pady=(0, 8))
        ctk.CTkSegmentedButton(f, values=list(CAP_MODES), variable=self.v_cap_mode, command=lambda v: self._mode_changed(), selected_color=ACC,
                               selected_hover_color=ACC_H, unselected_color=CARD2, fg_color=CARD2, height=36).pack(anchor="w")
        self.cap_all_entry = ctk.CTkEntry(c, textvariable=self.v_cap_all, placeholder_text="Текст надписи для всех роликов", height=40, corner_radius=12, fg_color=CARD2, border_width=0)
        self.cap_hint = ctk.CTkLabel(c, text="Надписи вводятся в карточках моментов на вкладке «Поиск и нарезка».", font=self.FS, text_color=MUTE)
        self.cap_hint.pack(anchor="w", padx=18, pady=(0, 6))
        self.slider(c, "Размер", self.v_size, 40, 140)
        self.slider(c, "Выше / ниже", self.v_pos, 0, 100)
        ctk.CTkFrame(c, height=8, fg_color="transparent").pack()

        c = self.card(p, "Цвет обводки")
        f = ctk.CTkFrame(c, fg_color="transparent")
        f.pack(fill="x", padx=18, pady=(0, 14))
        self.sw = {}
        for name, color in OUTLINES.items():
            b = ctk.CTkButton(f, text="", width=40, height=40, corner_radius=20, fg_color=color, hover_color=color, border_width=3,
                              border_color=CARD, command=lambda n=name: self.v_outline.set(n))
            b.pack(side="left", padx=5)
            self.sw[name] = b
        self.v_outline.trace_add("write", lambda *a: self._refresh_swatches())
        self._refresh_swatches()

        c = self.card(p, "Шрифт")
        g = ctk.CTkFrame(c, fg_color="transparent")
        g.pack(fill="x", padx=18, pady=(0, 14))
        self.fb = {}
        for i, name in enumerate(FONTS):
            b = ctk.CTkButton(g, text=name, height=42, corner_radius=12, font=self.F, command=lambda n=name: self.v_font.set(n))
            b.grid(row=i // 3, column=i % 3, sticky="ew", padx=4, pady=4)
            g.grid_columnconfigure(i % 3, weight=1)
            self.fb[name] = b
        self.v_font.trace_add("write", lambda *a: self._refresh_fonts())
        self._refresh_fonts()

        c = self.card(p, "Вебка и раскладка")
        f = self.row(c, "Где вебка")
        ctk.CTkOptionMenu(f, values=list(POSITIONS), variable=self.v_cam, command=lambda v: self._changed(), fg_color=CARD2, button_color=CARD2,
                          button_hover_color="#2e3348", height=36).pack(side="left", fill="x", expand=True)
        self.slider(c, "Размер вебки", self.v_camw, 200, 600)
        self.slider(c, "Стрим сверху", self.v_top, 0.35, 0.7)
        f = self.row(c, "Показ стрима")
        ctk.CTkSegmentedButton(f, values=list(STREAM_MODES), variable=self.v_stream, command=lambda v: self._changed(), selected_color=ACC,
                               selected_hover_color=ACC_H, unselected_color=CARD2, fg_color=CARD2).pack(side="left")
        ctk.CTkFrame(c, height=10, fg_color="transparent").pack()

    def _refresh_swatches(self):
        for n, b in self.sw.items():
            b.configure(border_color="white" if n == self.v_outline.get() else CARD)

    def _refresh_fonts(self):
        for n, b in self.fb.items():
            on = n == self.v_font.get()
            b.configure(fg_color=ACC if on else CARD2, hover_color=ACC_H if on else "#2e3348", text_color="white" if on else TXT)

    def _mode_changed(self):
        m = CAP_MODES[self.v_cap_mode.get()]
        if m == "all":
            self.cap_hint.pack_forget()
            self.cap_all_entry.pack(fill="x", padx=18, pady=(0, 8), before=self.cap_hint)
        else:
            self.cap_all_entry.pack_forget()
            self.cap_hint.configure(text="Надписи вводятся в карточках моментов на вкладке «Поиск и нарезка»." if m == "per" else "Надпись не будет добавлена.")
            self.cap_hint.pack(anchor="w", padx=18, pady=(0, 6))
        self._changed()

    # ---------- страница: фон снизу
    def _page_bg(self, p):
        # Здесь только встроенные анимации. Пользовательские видео вынесены в отдельную вкладку.
        ctk.CTkLabel(p, text="Анимации для нижнего слоя",
                     font=self.FT, text_color=TXT).pack(anchor="w", pady=(4, 2))
        ctk.CTkLabel(p, text="Анимации изначально выключены. Нажми на карточку, чтобы добавить эффект в клип; нажми ещё раз, чтобы убрать. Если ничего не выбрано, нижняя часть будет чистой и тёмной.",
                     font=self.FS, text_color=MUTE, anchor="w", wraplength=760).pack(fill="x", pady=(0, 10))
        self.sec_anim = ctk.CTkFrame(p, fg_color="transparent")
        self.sec_anim.pack(fill="x")

    def _page_library(self, p):
        ctk.CTkLabel(p, text="Мои видео",
                     font=self.FT, text_color=TXT).pack(anchor="w", pady=(4, 2))
        ctk.CTkLabel(p, text="Добавляй собственные ролики по ссылке или из папки. Отмеченные видео будут доступны как нижний слой при сборке клипов.",
                     font=self.FS, text_color=MUTE, anchor="w", wraplength=760).pack(fill="x", pady=(0, 10))
        c = self.card(p, "Добавить видео по ссылке")
        f = ctk.CTkFrame(c, fg_color="transparent")
        f.pack(fill="x", padx=18, pady=(0, 8))
        self.lib_url = ctk.CTkEntry(f, placeholder_text="Ссылка на видео (YouTube и другие поддерживаемые сайты)",
                                   height=40, corner_radius=10, fg_color=CARD2, border_width=0)
        self.lib_url.pack(side="left", fill="x", expand=True)
        self.b_lib = self.btn(f, "＋ Добавить видео", self.on_lib, accent=True, width=150)
        self.b_lib.pack(side="left", padx=(8, 0))
        self.busy_btns.append(self.b_lib)
        ctk.CTkLabel(c, text="Добавляй только видео, которые разрешено использовать. Они сохраняются локально на твоём компьютере.",
                     font=self.FS, text_color=MUTE, wraplength=720, justify="left").pack(anchor="w", padx=18, pady=(0, 12))
        f = ctk.CTkFrame(p, fg_color="transparent")
        f.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(f, text="Папка библиотеки", font=self.FB, text_color=TXT).pack(side="left")
        self.btn(f, "＋ Добавить файл", self.on_add_library_file, accent=True, height=32).pack(side="right", padx=(8, 0))
        self.btn(f, "📂 Открыть папку", lambda: self._open_library_folder(), height=32).pack(side="right")
        self.sec_my = ctk.CTkFrame(p, fg_color="transparent")
        self.sec_my.pack(fill="x")
        self.btn(p, "↻ Обновить список", self._build_library, height=34).pack(anchor="e", pady=(8, 12))

        # Готовые клипы из папки результата показываются прямо во вкладке «Мои видео».
        gc = self.card(p, "Готовые клипы — автоматически сохраняются сюда")
        top = ctk.CTkFrame(gc, fg_color="transparent")
        top.pack(fill="x", padx=14, pady=(0, 8))
        self.gallery_status = ctk.CTkLabel(top, text="Пока нет готовых клипов", font=self.FS, text_color=MUTE)
        self.gallery_status.pack(side="left")
        self.gallery_sort_menu = ctk.CTkOptionMenu(top, values=["Лучшие сверху", "По порядку"],
            variable=self.gallery_sort, width=145, height=32, fg_color=CARD2,
            button_color=CARD2, command=lambda _v: self._render_gallery_cards())
        self.gallery_sort_menu.pack(side="right", padx=(6, 0))
        self.btn(top, "↻ Обновить", self.refresh_gallery, height=32).pack(side="right", padx=4)
        self.btn(top, "☑ Выбрать все", self.gallery_select_all, height=32).pack(side="right", padx=4)
        self.btn(top, "📂 Открыть папку", self.open_out, height=32).pack(side="right", padx=4)
        self.btn(top, "🗑 Удалить выбранные", self.delete_selected_clips, height=32).pack(side="right", padx=4)
        self.gallery_grid = ctk.CTkFrame(gc, fg_color="transparent")
        self.gallery_grid.pack(fill="x", padx=8, pady=(0, 12))
        self.gallery_empty = ctk.CTkLabel(self.gallery_grid,
            text="Готовые видео появятся здесь после сборки роликов.",
            font=self.FS, text_color=MUTE)
        self.gallery_empty.pack(pady=18)
        self.after(500, self.refresh_gallery)

    def on_add_library_file(self):
        source = filedialog.askopenfilename(
            title="Добавить видео в библиотеку",
            filetypes=[("Видео", "*.mp4 *.mkv *.mov *.webm *.avi *.ts"), ("Все файлы", "*.*")]
        )
        if not source:
            return
        folder = self.v_asmr.get()
        try:
            os.makedirs(folder, exist_ok=True)
            target = os.path.join(folder, os.path.basename(source))
            if os.path.abspath(source) != os.path.abspath(target):
                base, ext = os.path.splitext(target)
                number = 2
                while os.path.exists(target):
                    target = f"{base} ({number}){ext}"
                    number += 1
                shutil.copy2(source, target)
            self.log(f"Добавлено в библиотеку: {os.path.basename(target)}")
            self._build_library()
            self._refresh_tiles()
        except OSError as e:
            messagebox.showerror("Не удалось добавить видео", str(e))

    def _open_library_folder(self):
        path = self.v_asmr.get()
        os.makedirs(path, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])

    def _tile(self, parent, key, label, pil, r, c):
        f = ctk.CTkFrame(parent, fg_color=CARD, corner_radius=14, border_width=3, border_color=BG, width=158, height=150)
        f.grid(row=r, column=c, padx=6, pady=6)
        if pil is not None:
            img = ctk.CTkImage(light_image=pil, dark_image=pil, size=(148, 100))
            lab = ctk.CTkLabel(f, image=img, text="")
            self.keep.append(img)
        else:
            lab = ctk.CTkLabel(f, text="🎞", font=ctk.CTkFont(size=40), width=148, height=100)
        lab.pack(padx=4, pady=(5, 0))
        cap = ctk.CTkLabel(f, text=label, font=self.FS, text_color=TXT, wraplength=140, height=34)
        cap.pack()
        for w in (f, lab, cap):
            w.bind("<Button-1>", lambda e, k=key: self._toggle_bg(k))
        self.tiles[key] = f

    def _section(self, parent, title):
        ctk.CTkLabel(parent, text=title, font=self.FB, text_color=TXT, anchor="w").pack(fill="x", pady=(14, 2))
        g = ctk.CTkFrame(parent, fg_color="transparent")
        g.pack(fill="x")
        return g

    def _build_gallery(self):
        # Подготовка тяжёлых кадров анимаций не должна блокировать запуск окна.
        if self._gallery_building:
            return
        self._gallery_building = True
        def make_frames():
            result = []
            for cat, items in anims.CATS.items():
                for i, (name, _, _) in enumerate(items):
                    draw, glow = anims.make(name, 1080, 960, 7)
                    result.append((cat, i, name, anims.frame(draw, glow, 2.2).resize((148, 100))))
            self.q.put(("callback", lambda: self._gallery_frames_loaded(result)))
        threading.Thread(target=make_frames, daemon=True).start()

    def _gallery_frames_loaded(self, result):
        self._gallery_building = False
        groups = {}
        for cat, i, name, frame in result:
            groups.setdefault(cat, []).append((i, name, frame))
        for cat, entries in groups.items():
            grid = self._section(self.sec_anim, cat)
            for i, name, frame in entries:
                self.anim_frames[name] = frame.copy()
                self._tile(grid, name, name, frame, i // 4, i % 4)
        self._refresh_tiles()
        self.update_preview()

    def _build_library(self):
        self._library_request += 1
        request_id = self._library_request
        for w in self.sec_my.winfo_children():
            w.destroy()
        for k in [k for k in self.tiles if k == MY or k.startswith("file:")]:
            self.tiles.pop(k, None)
        grid = self._section(self.sec_my, "Мои видео")
        self._tile(grid, MY, "Любое из моих", None, 0, 0)
        try:
            files = library(self.v_asmr.get())
        except Exception as e:
            self.log("Не удалось прочитать библиотеку: " + str(e))
            files = []
        status = ctk.CTkLabel(self.sec_my, text="Загружаю миниатюры…" if files else "Папка пока пустая",
                              font=self.FS, text_color=MUTE)
        status.pack(anchor="w", padx=8, pady=8)
        def load_thumbnails():
            result = []
            for path in files:
                frame = self.lib_cache.get(path)
                if frame is None:
                    try:
                        frame = get_frame(path, 1)
                    except Exception:
                        frame = None
                result.append((path, frame))
            self.q.put(("callback", lambda: self._library_loaded(request_id, result, status)))
        if files:
            threading.Thread(target=load_thumbnails, daemon=True).start()
        else:
            self.bg_sel = {k for k in self.bg_sel if k in self.tiles}

    def _library_loaded(self, request_id, result, status):
        if request_id != self._library_request or not self.winfo_exists():
            return
        try:
            status.destroy()
        except Exception:
            pass
        grid = next((w for w in self.sec_my.winfo_children() if isinstance(w, ctk.CTkFrame)), None)
        if grid is None:
            return
        for i, (path, frame) in enumerate(result, 1):
            self.lib_cache[path] = frame
            thumb = frame.resize((148, 100)) if frame else None
            self._tile(grid, "file:" + path, os.path.splitext(os.path.basename(path))[0][:40],
                       thumb, i // 4, i % 4)
        self.bg_sel = {k for k in self.bg_sel if k in self.tiles}
        self._refresh_tiles()
        self._changed()

    def _toggle_bg(self, key):
        if key in self.bg_sel:
            self.bg_sel.discard(key)
        else:
            self.bg_sel.add(key)
        self._refresh_tiles()
        self._changed()

    def _refresh_tiles(self):
        for k, f in self.tiles.items():
            f.configure(border_color=ACC if k in self.bg_sel else BG)

    def on_lib(self):
        url = self.lib_url.get().strip()
        if not url:
            return
        self.log("Добавляю видео в библиотеку...")
        self.progress_info.configure(text="Подготовка загрузки…")
        self.bg(lambda: download_library(url, self.v_asmr.get(), self._lg, self._lp), lambda path: (self.progress_info.configure(text="Видео добавлено в библиотеку"), self.lib_url.delete(0, "end"), self._build_library(), self._refresh_tiles()))

    # ---------- страница: общее
    def _page_general(self, p):
        # Все разделы настроек раскрыты на одной прокручиваемой странице.
        ctk.CTkLabel(p, text="Все настройки", font=self.FT, text_color=TXT).pack(anchor="w", padx=4, pady=(4, 2))
        ctk.CTkLabel(p, text="Настраивай всё здесь: разделы идут друг за другом, ничего дополнительно не открывается.",
                     font=self.FS, text_color=MUTE).pack(anchor="w", padx=4, pady=(0, 12))

        c = self.card(p, "Пресеты")
        ctk.CTkLabel(c, text="Быстрые наборы параметров. После выбора настройки можно изменить вручную.",
                     font=self.FS, text_color=MUTE).pack(anchor="w", padx=18, pady=(0, 8))
        f = ctk.CTkFrame(c, fg_color="transparent")
        f.pack(fill="x", padx=14, pady=(0, 12))
        def preset(name):
            presets = {
                "Стример": ("Снизу справа (стрима)", 380, 0.5, "Целиком", 88, 10, "Красный"),
                "Крупная вебка": ("Снизу справа (стрима)", 520, 0.5, "Целиком", 96, 12, "Белый"),
                "Чистый клип": ("Без вебки", 300, 0.5, "На всю часть", 76, 8, "Чёрный"),
            }
            cam, width, top, mode, size, pos, outline = presets[name]
            if cam in POSITIONS: self.v_cam.set(cam)
            self.v_camw.set(width); self.v_top.set(top); self.v_stream.set(mode)
            self.v_size.set(size); self.v_pos.set(pos); self.v_outline.set(outline)
            self.log("Применён пресет: " + name)
            self._changed()
        for name in ("Стример", "Крупная вебка", "Чистый клип"):
            self.btn(f, name, lambda n=name: preset(n), height=36).pack(side="left", padx=4)

        c = self.card(p, "Кадр и формат")
        ctk.CTkLabel(c, text="Разрешение исходного скачивания и компоновка вертикального клипа.",
                     font=self.FS, text_color=MUTE).pack(anchor="w", padx=18, pady=(0, 6))
        f = self.row(c, "Разрешение")
        # Отдельный контрол связан с основным меню разрешения.
        self.general_height = ctk.CTkOptionMenu(f, values=["480", "720", "1080"], width=120, height=36,
            fg_color=CARD2, button_color=CARD2, command=lambda v: self.height.set(v))
        self.general_height.set(self.height.get()); self.general_height.pack(side="left")
        f = self.row(c, "Компоновка видео")
        ctk.CTkSegmentedButton(f, values=["Один клип на весь экран", "Два видео сверху и снизу"],
            variable=self.v_layout, selected_color=ACC, selected_hover_color=ACC_H,
            unselected_color=CARD2, fg_color=CARD2,
            command=lambda _v: self._changed()).pack(side="left")
        f = self.row(c, "Показ стрима")
        ctk.CTkSegmentedButton(f, values=list(STREAM_MODES), variable=self.v_stream,
            selected_color=ACC, selected_hover_color=ACC_H, unselected_color=CARD2,
            fg_color=CARD2, command=lambda _v: self._changed()).pack(side="left")
        self.slider(c, "Положение стрима", self.v_top, 0.35, 0.7)

        c = self.card(p, "Вебка")
        f = self.row(c, "Расположение")
        ctk.CTkOptionMenu(f, values=list(POSITIONS), variable=self.v_cam, width=260,
            fg_color=CARD2, button_color=CARD2, command=lambda _v: self._changed()).pack(side="left")
        self.slider(c, "Ширина вебки", self.v_camw, 200, 600)

        c = self.card(p, "Текст и оформление")
        f = ctk.CTkFrame(c, fg_color="transparent"); f.pack(fill="x", padx=18, pady=(0, 8))
        ctk.CTkLabel(f, text="Режим надписи", font=self.F, text_color=MUTE).pack(side="left", padx=(0, 12))
        ctk.CTkSegmentedButton(f, values=list(CAP_MODES), variable=self.v_cap_mode,
            selected_color=ACC, selected_hover_color=ACC_H, unselected_color=CARD2,
            fg_color=CARD2, command=lambda _v: self._mode_changed()).pack(side="left")
        ctk.CTkEntry(c, textvariable=self.v_cap_all, placeholder_text="Общая надпись для всех клипов",
            height=38, fg_color=CARD2, border_width=0).pack(fill="x", padx=18, pady=(0, 8))
        self.slider(c, "Размер текста", self.v_size, 40, 140)
        self.slider(c, "Положение текста", self.v_pos, 0, 100)
        f = self.row(c, "Обводка")
        ctk.CTkOptionMenu(f, values=list(OUTLINES), variable=self.v_outline, width=160,
            fg_color=CARD2, button_color=CARD2).pack(side="left")
        f = self.row(c, "Шрифт")
        ctk.CTkOptionMenu(f, values=list(FONTS), variable=self.v_font, width=180,
            fg_color=CARD2, button_color=CARD2).pack(side="left")

        c = self.card(p, "Субтитры")
        self.switch_row(c, "Субтитры", self.v_auto_subs, self._changed)
        ctk.CTkLabel(c, text="Включи, чтобы автоматически распознать речь и добавить субтитры в клипы.",
            font=self.FS, text_color=MUTE).pack(anchor="w", padx=18, pady=(2, 8))
        f = self.row(c, "Язык распознавания")
        ctk.CTkOptionMenu(f, values=["Авто", "Русский", "English"], variable=self.v_sub_lang,
            width=150, fg_color=CARD2, button_color=CARD2).pack(side="left")
        ctk.CTkLabel(c, text="Для распознавания речи используется выбранный язык или автоматическое определение.",
            font=self.FS, text_color=MUTE).pack(anchor="w", padx=18, pady=(0, 12))
        self.switch_row(c, "Автоматически заглушать нецензурные слова", self.v_censor_profanity, self._changed)
        self.switch_row(c, "Размывать выбранную область рекламы", self.v_blur_ads, self._changed)
        ctk.CTkLabel(c, text="Мат определяется распознаванием речи Whisper. Для рекламы сначала выдели её область на кадре во вкладке «Поиск и нарезка».", font=self.FS, text_color=MUTE, wraplength=700).pack(anchor="w", padx=18, pady=(4, 12))

        c = self.card(p, "Мои видео для нижнего слоя")
        ctk.CTkLabel(c, text="Добавляй собственные видео с компьютера или по ссылке. Выбранные ролики появятся в библиотеке ниже.",
            font=self.FS, text_color=MUTE, wraplength=720).pack(anchor="w", padx=18, pady=(0, 8))
        f = ctk.CTkFrame(c, fg_color="transparent"); f.pack(fill="x", padx=18, pady=(0, 8))
        self.general_lib_url = ctk.CTkEntry(f, placeholder_text="Ссылка на видео", height=38,
            fg_color=CARD2, border_width=0)
        self.general_lib_url.pack(side="left", fill="x", expand=True)
        def add_general_url():
            self.lib_url.delete(0, "end"); self.lib_url.insert(0, self.general_lib_url.get().strip())
            self.on_lib()
        self.btn(f, "＋ Скачать в библиотеку", add_general_url, accent=True, height=38).pack(side="left", padx=(8, 0))
        f = ctk.CTkFrame(c, fg_color="transparent"); f.pack(fill="x", padx=18, pady=(0, 8))
        self.btn(f, "＋ Добавить файл с компьютера", self.on_add_library_file, height=34).pack(side="left")
        self.btn(f, "📂 Открыть папку библиотеки", self._open_library_folder, height=34).pack(side="left", padx=8)
        self.settings_media_list = ctk.CTkLabel(c, text="Список обновится после добавления видео.",
            font=self.FS, text_color=MUTE, anchor="w", justify="left")
        self.settings_media_list.pack(fill="x", padx=18, pady=(0, 10))
        self.btn(c, "↻ Обновить список видео", self._refresh_settings_media, height=32).pack(anchor="e", padx=18, pady=(0, 12))

        c = self.card(p, "Эффекты и обработка")
        ctk.CTkCheckBox(c, text="Учитывать движение в кадре при поиске моментов (медленнее)",
            variable=self.v_motion, fg_color=ACC, hover_color=ACC_H,
            font=self.F).pack(anchor="w", padx=18, pady=(0, 8))
        ctk.CTkCheckBox(c, text="AI-анализ речи для поиска ярких моментов",
            variable=self.v_ai, fg_color=ACC, hover_color=ACC_H,
            font=self.F).pack(anchor="w", padx=18, pady=(0, 8))
        ctk.CTkLabel(c, text="Эти параметры влияют на поиск моментов. Они не меняют исходный файл.",
            font=self.FS, text_color=MUTE).pack(anchor="w", padx=18, pady=(0, 12))

        c = self.card(p, "Папки и сеть")
        for label, var in (("Папка с видео для нижнего слоя", self.v_asmr), ("Папка готовых роликов", self.v_out)):
            f = ctk.CTkFrame(c, fg_color="transparent"); f.pack(fill="x", padx=18, pady=4)
            ctk.CTkLabel(f, text=label, width=210, anchor="w", font=self.F, text_color=MUTE).pack(side="left")
            ctk.CTkEntry(f, textvariable=var, height=38, corner_radius=10, fg_color=CARD2,
                border_width=0).pack(side="left", fill="x", expand=True)
            self.btn(f, "Выбрать…", lambda v=var: self._pick(v), height=38).pack(side="left", padx=(8, 0))
        ctk.CTkLabel(c, text="Прокси нужен только если сайт не открывается напрямую. Пример: socks5://127.0.0.1:1080.",
            font=self.FS, text_color=MUTE, wraplength=700).pack(anchor="w", padx=18, pady=(8, 4))
        self.v_proxy = tk.StringVar()
        self.v_proxy.trace_add("write", lambda *a: setattr(core, "PROXY", self.v_proxy.get()))
        ctk.CTkEntry(c, textvariable=self.v_proxy, placeholder_text="Прокси (необязательно)",
            height=38, fg_color=CARD2, border_width=0).pack(fill="x", padx=18, pady=(0, 12))

        c = self.card(p, "О программе")
        ctk.CTkLabel(c, text="Klipak — программа для нарезки видео и стримов. Настройки применяются к текущей сборке клипа.",
            font=self.F, text_color=MUTE, justify="left", wraplength=700).pack(anchor="w", padx=18, pady=(0, 14))

        self._refresh_settings_media()

    def _refresh_settings_media(self):
        try:
            files = library(self.v_asmr.get())
            names = [os.path.basename(x) for x in files]
            self.settings_media_list.configure(text="\n".join(names) if names else "В библиотеке пока нет видео.")
        except Exception as e:
            self.settings_media_list.configure(text=f"Не удалось прочитать библиотеку: {e}")

    # ---------- предпросмотр
    def design_opts(self):
        return {"top_ratio": float(self.v_top.get()), "mode": STREAM_MODES[self.v_stream.get()],
                "full_screen": self.v_layout.get() == "Один клип на весь экран",
                "cam_pos": POSITIONS[self.v_cam.get()],
                "cam_width": int(self.v_camw.get()), "cam_src": self.rect, "font": self.v_font.get(), "outline": OUTLINES[self.v_outline.get()],
                "cap_size": float(self.v_size.get()), "cap_pos": float(self.v_pos.get())}

    def _cur_text(self):
        m = CAP_MODES[self.v_cap_mode.get()]
        if m == "none":
            return ""
        t = self.v_cap_all.get() if m == "all" else self.captions.get(self.cur_idx, "")
        return t.strip() and t or "ТВОЯ НАДПИСЬ"

    def _bottom_img(self):
        for k in sorted(self.bg_sel):
            if k.startswith("file:") and self.lib_cache.get(k[5:]):
                return self.lib_cache[k[5:]]
            if k in self.anim_frames:
                return self.anim_frames[k]
        return None

    def _stop_play(self):
        self.play = None

    def _changed(self):
        self._schedule_settings_save()
        self._stop_play()
        if self._pv_job:
            try:
                self.after_cancel(self._pv_job)
            except tk.TclError:
                pass
        # При перетаскивании ползунков не запускаем тяжёлый рендер на каждый пиксель.
        self._pv_job = self.after(320, self.update_preview)

    def update_preview(self):
        self._pv_job = None
        if not self.winfo_exists():
            return
        if self._preview_busy:
            self._preview_pending = True
            return
        src = self.stream_img
        if src is None:
            if self._placeholder_img is None:
                self._placeholder_img = Image.new("RGB", (640, 360), (25, 31, 43))
                ImageDraw.Draw(self._placeholder_img).text((235, 175), "Здесь будет кадр стрима", fill=(150, 160, 190))
            src = self._placeholder_img
        try:
            # Все обращения к Tk-переменным делаем здесь, в UI-потоке.
            source = src.copy()
            bottom = self._bottom_img()
            bottom = bottom.copy() if bottom is not None else None
            opts = self.design_opts()
            text = self._cur_text()
            self._preview_request += 1
            request_id = self._preview_request
            self._preview_busy = True
            def compose():
                try:
                    im = compose_preview(source, bottom, opts, text)
                    im.thumbnail((self.pv_w, self.pv_h), Image.Resampling.BILINEAR)
                    self.q.put(("preview", (request_id, im)))
                except Exception as e:
                    self.q.put(("preview_error", str(e)))
            threading.Thread(target=compose, daemon=True).start()
        except Exception as e:
            self.log("Не удалось подготовить предпросмотр: " + str(e))

    def _pv_drag(self, e):
        self.v_pos.set(max(0, min(100, e.y / self.pv_h * 100)))

    def on_play(self):
        if not self.video:
            messagebox.showinfo("Просмотр", "Сначала скачай видео на вкладке «Поиск и нарезка».")
            return
        o = self._opts()
        video = self.video
        selected_start = self.moments[self.cur_idx][0] if self.cur_idx is not None and self.moments else None
        text = core.clip_text(o, self.cur_idx if self.cur_idx is not None else -1)
        choice = __import__("random").choice(sorted(self.bg_sel)) if self.bg_sel else None
        self.log("Собираю пробный ролик (5 секунд)...")
        def job():
            st = selected_start if selected_start is not None else min(60, max(0, duration(video) / 2))
            return make_preview(video, st, o, text, choice, self._lg)
        self.bg(job, self._start_play)

    def _start_play(self, frames):
        self.play = [ImageTk.PhotoImage(f) for f in frames]
        self._tick(0, self.play)

    def _tick(self, i, seq):
        if self.play is not seq or not seq:
            return
        self.pv.configure(image=seq[i % len(seq)])
        self.after(125, lambda: self._tick(i + 1, seq))

    # ---------- кадр стрима и рамка вебки
    def start_ad_selection(self):
        if not self.img:
            messagebox.showinfo("Область рекламы", "Сначала загрузи видео и обнови кадр.")
            return
        self._ad_selecting = True
        self.b_ad_select.configure(text="Теперь выдели рекламу мышью")
        self.log("Протяни мышью прямоугольник вокруг рекламного блока на кадре.")

    def _cs(self, e):
        self.p0 = (e.x, e.y)

    def _cm(self, e):
        if not self.img:
            return
        w, h = self.disp
        x0, y0 = [max(0, min(v, m)) for v, m in zip(self.p0, (w, h))]
        x1, y1 = max(0, min(e.x, w)), max(0, min(e.y, h))
        l, t, r, b = min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
        if r - l > 5 and b - t > 5:
            if self._ad_selecting:
                self.ad_rect = (l / w, t / h, (r - l) / w, (b - t) / h)
                self._ad_selecting = False
                self.b_ad_select.configure(text="Выделить рекламу на кадре")
                self.log("Область рекламы сохранена.")
            else:
                self.rect = (l / w, t / h, (r - l) / w, (b - t) / h)
            self._draw_rect()
            self._changed()

    def _draw_rect(self):
        self.canvas.delete("cam")
        w, h = self.disp
        x, y, cw, ch = self.rect
        self.canvas.create_rectangle(x * w, y * h, (x + cw) * w, (y + ch) * h, outline=ACC, width=3, tags="cam")
        ax, ay, aw, ah = self.ad_rect
        if aw > 0 and ah > 0:
            self.canvas.create_rectangle(ax * w, ay * h, (ax + aw) * w, (ay + ah) * h, outline="#FFB020", width=3, dash=(5, 3), tags="ad")

    def _set_frame(self, im):
        self.stream_img = im
        s = min(640 / im.width, 300 / im.height)
        self.disp = (int(im.width * s), int(im.height * s))
        self.img = ImageTk.PhotoImage(im.resize(self.disp))
        self.canvas.config(width=self.disp[0], height=self.disp[1])
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self.img)
        self._draw_rect()

    def show_frame(self):
        if not self.video:
            return
        try:
            t = max(0.0, float(self.t_frame.get()))
        except ValueError:
            messagebox.showinfo("Кадр", "Укажи время в секундах, например 90.")
            return
        video = self.video
        self._frame_request += 1
        request_id = self._frame_request
        def load():
            length = duration(video)
            at = min(t, max(0, length - 2))
            return get_frame(video, at)
        self.log("Загружаю кадр для предпросмотра...")
        self.bg(load, lambda frame: self._frame_loaded(request_id, frame))

    def _frame_loaded(self, request_id, frame):
        if request_id != self._frame_request:
            return
        self._set_frame(frame)
        self._changed()

    # ---------- задачи
    def log(self, s):
        try:
            # Не перетаскиваем пользователя вниз, если он читает старые сообщения.
            view = self.logbox.yview()
            follow_tail = not view or view[1] >= 0.985
            self.logbox.insert("end", str(s) + "\n")
            # Жёстко ограничиваем журнал, чтобы Textbox не разрастался во время долгой загрузки.
            lines = int(self.logbox.index("end-1c").split(".")[0])
            if lines > 220:
                self.logbox.delete("1.0", f"{lines - 180}.0")
            if follow_tail:
                self.logbox.see("end")
        except tk.TclError:
            pass

    def _lg(self, s):
        # Защита от лавины диагностических сообщений от downloader/ffmpeg.
        try:
            if self.q.qsize() < 250:
                self.q.put(("log", s))
        except Exception:
            pass

    def _lp(self, data):
        # Прогресс скачивания заменяем последним значением, а не копим очередь.
        with self._progress_lock:
            self._latest_progress = data

    @staticmethod
    def _human_bytes(value):
        value = float(value or 0)
        for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
            if value < 1024 or unit == "ТБ":
                return f"{value:.1f} {unit}"
            value /= 1024

    @staticmethod
    def _human_time(seconds):
        if seconds is None:
            return "—"
        seconds = max(0, int(seconds))
        hours, rem = divmod(seconds, 3600)
        minutes, seconds = divmod(rem, 60)
        return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"

    def _show_progress(self, data):
        status = data.get("status")
        if status == "processing":
            self.bar.configure(mode="determinate")
            self.bar.set(1)
            self.progress_info.configure(text="Загрузка завершена · Обработка и объединение видео…")
            return
        percent = data.get("percent")
        if percent is None:
            return
        percent = max(0.0, min(100.0, float(percent)))
        self.bar.configure(mode="determinate")
        self.bar.set(percent / 100.0)
        self._progress_last_percent = percent
        elapsed = max(0, __import__("time").monotonic() - (self._progress_started or __import__("time").monotonic()))
        eta = self._human_time(elapsed * (100.0 - percent) / percent) if percent >= 1 else "считаю…"
        done, total = int(data.get("clips_done") or 0), int(data.get("clips_total") or 0)
        stage = data.get("stage") or "Обработка"
        self.progress_info.configure(text=f"{stage}  ·  {percent:.0f}%  ·  Готово клипов: {done}/{total}  ·  Осталось ~{eta}")

    def on_cancel(self):
        core.CANCEL.set()
        core.kill_ffmpeg()
        self.log("Останавливаю...")

    def bg(self, fn, done):
        if self._task_running:
            self.log("Подожди: предыдущая операция ещё выполняется. Её можно остановить кнопкой «Стоп».")
            return False
        self._task_running = True
        core.CANCEL.clear()
        self.b_stop.configure(state="normal")
        for b in self.busy_btns:
            b.configure(state="disabled")
        self._progress_started = __import__("time").monotonic()
        self._progress_last_percent = 0.0
        self.bar.configure(mode="determinate")
        self.bar.set(0)
        self.progress_info.configure(text="Подготовка…  ·  0%  ·  Готово клипов: 0")

        def work():
            try:
                self.q.put(("done", (done, fn())))
            except Exception as e:
                self.q.put(("err", str(e)))
        threading.Thread(target=work, daemon=True).start()

    def _pump(self):
        # Реже обращаемся к Tk во время фоновой загрузки; лог объединяем пакетами.
        processed = 0
        deadline = __import__("time").monotonic() + 0.004
        logs = []
        try:
            while processed < 16 and __import__("time").monotonic() < deadline:
                k, v = self.q.get_nowait()
                processed += 1
                if k == "log":
                    logs.append(str(v))
                    continue
                if logs:
                    self.log("\n".join(logs))
                    logs.clear()
                if k == "callback":
                    try:
                        v()
                    except Exception as e:
                        self.log("Ошибка обновления интерфейса: " + str(e))
                    continue
                if k == "preview":
                    request_id, im = v
                    self._preview_busy = False
                    if request_id == self._preview_request and self.winfo_exists():
                        self.pv_img = ImageTk.PhotoImage(im)
                        self.pv.configure(image=self.pv_img)
                    if self._preview_pending:
                        self._preview_pending = False
                        if self._pv_job:
                            self.after_cancel(self._pv_job)
                        self._pv_job = self.after(120, self.update_preview)
                    continue
                if k == "preview_error":
                    self._preview_busy = False
                    self.log("Не удалось обновить предпросмотр: " + v)
                    continue
                if k == "err" or k == "done":
                    self.bar.stop()
                    self.bar.set(0)
                    self.progress_info.configure(text="Операция завершена" if k == "done" else "Операция остановлена или завершилась с ошибкой")
                    self._task_running = False
                    self.b_stop.configure(state="disabled")
                    for b in self.busy_btns:
                        b.configure(state="normal")
                    if k == "err":
                        self.log("Ошибка: " + v)
                        messagebox.showerror("Ошибка", v[:500])
                    else:
                        v[0](v[1])
            if logs:
                self.log("\n".join(logs))
        except queue.Empty:
            if logs:
                self.log("\n".join(logs))
        # Прогресс — только самое свежее значение, очередь им не засоряется.
        with self._progress_lock:
            latest = self._latest_progress
            self._latest_progress = None
        if latest is not None:
            self._show_progress(latest)
        self.after(85, self._pump)

    def on_download(self):
        url = self.url.get().strip()
        if not url:
            messagebox.showinfo("Ссылка", "Вставь ссылку на запись Twitch (VOD).")
            return
        height = self.height.get()
        self.log("Проверяю запись Twitch...")
        self._lp({"stage": "Получаю запись Twitch", "percent": 2, "clips_done": 0, "clips_total": int(self.n_clips.get())})
        self.bg(lambda: get_stream_source(url, height), self._stream_ready)

    def _stream_ready(self, result):
        source, video_duration, title = result
        self.video, self.heat = source, None
        self.video_duration = video_duration
        self.log(f"Запись найдена: «{title[:70]}», {hms(video_duration)}.")
        self.log("Полный VOD не скачивается. Анализирую поток и ищу лучшие моменты...")
        self._lp({"stage": "Подготовка потока", "percent": 5, "clips_done": 0, "clips_total": int(self.n_clips.get())})
        self.bg(lambda: (get_frame(source, min(1, max(0, video_duration - 1))), video_duration), self._stream_preview_ready)

    def _stream_preview_ready(self, result):
        frame, video_duration = result
        self._set_frame(frame)
        self._changed()
        self._auto_find_and_render()

    def _auto_find_and_render(self):
        n, L, m, use_ai = int(self.n_clips.get()), int(self.sec.get()), self.v_motion.get(), self.v_ai.get()
        video = self.video
        def job():
            moments = find_moments(video, n, L, 60, m, self._lg, None, use_ai=use_ai, progress=self._lp, duration=getattr(self, "video_duration", 0))
            self._lp({"stage": "Подготавливаю превью клипов", "percent": 70, "clips_done": 0, "clips_total": len(moments)})
            frames = [get_frame(video, st + 0.4 * ln) for st, ln, _ in moments]
            return moments, frames
        self.bg(job, self._auto_found)

    def _auto_found(self, result):
        self._found(result)
        if not self.moments:
            self.log("Не удалось найти подходящие фрагменты.")
            return
        idxs = list(range(len(self.moments)))
        options = self._opts()
        source, moments = self.video, list(self.moments)
        self.log(f"Найдено {len(idxs)} моментов. Автоматически монтирую клипы...")
        self.bg(lambda: render(source, moments, idxs, options, self._lg, progress=self._lp), self._render_finished)
    def on_open_file(self):
        p = filedialog.askopenfilename(title="Выбери видео", filetypes=[("Видео", "*.mp4 *.mkv *.mov *.webm *.avi *.ts"), ("Все файлы", "*.*")])
        if p:
            self._downloaded((p, None))

    def _downloaded(self, r):
        path, heat = r
        self.video, self.heat = path, heat
        if self.heat:
            self.log("YouTube подсказал самые пересматриваемые места, они учтутся при поиске моментов.")
        self.log("Подготавливаю кадр для предпросмотра в фоне...")
        # duration() и get_frame() запускают FFmpeg; не выполняем их в UI-потоке.
        self.bg(lambda: (duration(path), get_frame(path, 1)), self._video_ready)

    def _video_ready(self, result):
        video_duration, frame = result
        self.log(f"Готово: длительность {hms(video_duration)}")
        self._set_frame(frame)
        self._changed()

    def on_find(self):
        if not self.video:
            messagebox.showinfo("Моменты", "Сначала вставь ссылку на запись Twitch.")
            return
        n, L, m = int(self.n_clips.get()), int(self.sec.get()), self.v_motion.get()
        video, heat, use_ai = self.video, self.heat, self.v_ai.get()

        def job():
            res = find_moments(video, n, L, 60, m, self._lg, heat, use_ai=use_ai)
            return res, [get_frame(video, st + 0.4 * ln) for st, ln, _ in res]
        self.bg(job, self._found)

    def _found(self, r):
        self.keep.clear()
        self.moments, self.m_frames = r
        self.captions, self.cur_idx = {}, None
        for w in self.mlist.winfo_children():
            w.destroy()
        self.m_vars, self.m_cards, self.m_entries = [], [], []
        for i, (st, ln, sc) in enumerate(self.moments):
            c = ctk.CTkFrame(self.mlist, fg_color=CARD2, corner_radius=14, border_width=2, border_color=CARD2)
            c.pack(fill="x", pady=4)
            v = tk.BooleanVar(value=True)
            self.m_vars.append(v)
            ctk.CTkCheckBox(c, text="", variable=v, width=26, fg_color=ACC, hover_color=ACC_H).grid(row=0, column=0, padx=(12, 4), pady=10, rowspan=2)
            im = ctk.CTkImage(light_image=self.m_frames[i], dark_image=self.m_frames[i], size=(124, 70))
            self.keep.append(im)
            th = ctk.CTkLabel(c, image=im, text="")
            th.grid(row=0, column=1, padx=6, pady=8, rowspan=2)
            info = ctk.CTkLabel(c, text=f"№{i+1}   с {hms(st)}   ({ln} с)", font=self.FB, text_color=TXT, anchor="w")
            info.grid(row=0, column=2, sticky="w", padx=8, pady=(10, 0))
            ctk.CTkLabel(c, text=f"Оценка момента: {sc:.0f}/100 · относительный рейтинг", font=self.FS, text_color=MUTE, anchor="w").grid(row=1, column=2, sticky="w", padx=8)
            e = ctk.CTkEntry(c, placeholder_text="Надпись для этого ролика", width=260, height=36, corner_radius=10, fg_color=CARD, border_width=0)
            e.grid(row=0, column=3, rowspan=2, padx=12)
            e.bind("<KeyRelease>", lambda ev, k=i, en=e: self._cap_typed(k, en))
            self.m_entries.append(e)
            self.m_cards.append(c)
            for w in (c, th, info):
                w.bind("<Button-1>", lambda ev, k=i: self._select(k))
        self._select(0) if self.moments else None
        self.log(f"Найдено моментов: {len(self.moments)}. Оценка 0–100 показывает относительную силу моментов только в этом видео; это не прогноз просмотров. Учитываются звук, движение и, если включено, речевые сигналы Whisper. Отметь нужные карточки для пакетной нарезки.")

    def _select(self, i):
        self.cur_idx = i
        for k, c in enumerate(self.m_cards):
            c.configure(border_color=ACC2 if k == i else CARD2)
        self.stream_img = self.m_frames[i]
        self._changed()

    def _cap_typed(self, k, en):
        self.captions[k] = en.get()
        if k == self.cur_idx:
            self._changed()

    def _pick(self, var):
        d = filedialog.askdirectory(initialdir=var.get())
        if d:
            var.set(d)
            if var is self.v_asmr:
                self._build_library()
                self._refresh_tiles()

    def open_out(self):
        p = self.v_out.get()
        os.makedirs(p, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(p)
        elif sys.platform == "darwin":
            subprocess.run(["open", p])
        else:
            subprocess.run(["xdg-open", p])

    def _opts(self):
        o = self.design_opts()
        o.update({"asmr_dir": self.v_asmr.get(), "out_dir": self.v_out.get(), "cap_mode": CAP_MODES[self.v_cap_mode.get()],
                  "cap_all": self.v_cap_all.get(), "captions": dict(self.captions), "bg_sel": sorted(self.bg_sel),
                  "auto_subtitles": self.v_auto_subs.get(),
                  "subtitle_language": {"Авто": "auto", "Русский": "ru", "English": "en"}.get(self.v_sub_lang.get(), "auto"),
                  "censor_profanity": self.v_censor_profanity.get(),
                  "blur_ads": self.v_blur_ads.get(), "ad_blur_rect": tuple(self.ad_rect)})
        return o

    def on_render(self):
        idxs = [i for i, v in enumerate(self.m_vars) if v.get()]
        if not self.video or not idxs:
            messagebox.showinfo("Ролики", "Сначала запусти автоматический поиск клипов по записи Twitch.")
            return
        o = self._opts()
        video, moments = self.video, list(self.moments)
        self.bg(lambda: render(video, moments, idxs, o, self._lg, progress=self._lp), self._render_finished)

    def _render_finished(self, paths):
        # Копируем готовые клипы в папку библиотеки, чтобы они сразу появились
        # в верхнем списке вкладки «Мои видео», а не только в галерее результатов.
        library_dir = os.path.abspath(os.path.expanduser(self.v_asmr.get()))
        copied = 0
        try:
            os.makedirs(library_dir, exist_ok=True)
            for source in paths:
                if not source or not os.path.isfile(source):
                    continue
                if os.path.dirname(os.path.abspath(source)) == library_dir:
                    continue
                name = os.path.basename(source)
                target = os.path.join(library_dir, name)
                stem, ext = os.path.splitext(name)
                number = 2
                while os.path.exists(target):
                    target = os.path.join(library_dir, f"{stem} ({number}){ext}")
                    number += 1
                shutil.copy2(source, target)
                copied += 1
        except (OSError, ValueError) as e:
            self.log(f"Не удалось добавить клипы в «Мои видео»: {e}")
        self.log(f"Готово! Собрано роликов: {len(paths)}. В «Мои видео» добавлено: {copied}.")
        self.bar.stop()
        self.bar.configure(mode="determinate")
        self.bar.set(1)
        self.progress_info.configure(text=f"Готово · 100% · Клипов сделано: {len(paths)} · Осталось: 0:00")
        if hasattr(self, "sec_my"):
            self._build_library()
        if hasattr(self, "gallery_grid"):
            self.refresh_gallery()

    def refresh_gallery(self):
        """Сканирует папку результата и строит миниатюры в фоновом потоке."""
        out_dir = self.v_out.get()
        try:
            os.makedirs(out_dir, exist_ok=True)
            paths = [os.path.join(out_dir, name) for name in os.listdir(out_dir)
                     if name.lower().endswith((".mp4", ".mkv", ".mov", ".webm", ".avi"))]
            paths.sort(key=lambda x: os.path.getmtime(x), reverse=True)
        except OSError as e:
            self.log(f"Не удалось прочитать папку клипов: {e}")
            return
        if not paths:
            self.gallery_items = []
            self._render_gallery_cards()
            return
        self.gallery_status.configure(text=f"Найдено клипов: {len(paths)} · загружаю превью…")
        def load():
            result = []
            for path in paths:
                try:
                    frame = get_frame(path, 1)
                except Exception:
                    frame = None
                try:
                    seconds = duration(path)
                except Exception:
                    seconds = 0
                result.append({"path": path, "frame": frame, "duration": seconds,
                               "mtime": os.path.getmtime(path) if os.path.exists(path) else 0})
            return result
        self.bg(load, self._gallery_loaded)

    def _gallery_loaded(self, items):
        self.gallery_items = items
        self._render_gallery_cards()

    def _render_gallery_cards(self):
        if not hasattr(self, "gallery_grid"):
            return
        for w in self.gallery_grid.winfo_children():
            w.destroy()
        self.gallery_vars = []
        self.gallery_images = []
        items = list(self.gallery_items)
        if self.gallery_sort.get() == "Лучшие сверху":
            # Сначала самые новые; исходный порядок рендера сохраняется при равном времени.
            items.sort(key=lambda x: x.get("mtime", 0), reverse=True)
        else:
            items.sort(key=lambda x: os.path.basename(x["path"]).lower())
        self.gallery_status.configure(text=f"Готово · {len(items)} клипов" if items else "Пока нет готовых клипов")
        if not items:
            ctk.CTkLabel(self.gallery_grid, text="Готовые видео появятся здесь после сборки роликов.",
                         font=self.FS, text_color=MUTE).pack(pady=18)
            return
        for col in range(4):
            self.gallery_grid.grid_columnconfigure(col, weight=1)
        for i, item in enumerate(items):
            path = item["path"]
            card = ctk.CTkFrame(self.gallery_grid, fg_color=CARD2, corner_radius=12,
                                border_width=1, border_color=BORDER)
            card.grid(row=i // 4, column=i % 4, sticky="nsew", padx=5, pady=6)
            card.grid_columnconfigure(0, weight=1)
            if item.get("frame") is not None:
                thumb = item["frame"].copy()
                thumb.thumbnail((170, 230), Image.Resampling.LANCZOS)
                image = ctk.CTkImage(light_image=thumb, dark_image=thumb, size=(150, 190))
                self.gallery_images.append(image)
                preview = ctk.CTkLabel(card, image=image, text="", cursor="hand2")
            else:
                preview = ctk.CTkLabel(card, text="🎬\nНет превью", height=190,
                                       font=self.FB, text_color=MUTE)
            preview.grid(row=0, column=0, sticky="ew", padx=5, pady=(5, 2))
            preview.bind("<Double-Button-1>", lambda _e, p=path: self.open_clip(p))
            name = os.path.basename(path)
            if len(name) > 24:
                name = name[:21] + "…"
            ctk.CTkLabel(card, text=name, font=self.FS, text_color=TXT,
                         wraplength=145).grid(row=1, column=0, sticky="w", padx=8, pady=(3, 0))
            seconds = int(item.get("duration") or 0)
            mm, ss = divmod(seconds, 60)
            ctk.CTkLabel(card, text=f"{mm}:{ss:02d} · {os.path.getsize(path)//(1024*1024)} МБ",
                         font=self.FS, text_color=MUTE).grid(row=2, column=0, sticky="w", padx=8, pady=(0, 4))
            v = tk.BooleanVar(value=False)
            self.gallery_vars.append((path, v))
            ctk.CTkCheckBox(card, text="Выбрать", variable=v, font=self.FS,
                            fg_color=ACC, hover_color=ACC_H).grid(row=3, column=0, sticky="w", padx=7, pady=3)
            actions = ctk.CTkFrame(card, fg_color="transparent")
            actions.grid(row=4, column=0, sticky="ew", padx=5, pady=(2, 6))
            self.btn(actions, "▶ Открыть", lambda p=path: self.open_clip(p), height=30).pack(side="left", expand=True, fill="x", padx=(0, 3))
            self.btn(actions, "🗑", lambda p=path: self.delete_clip(p), height=30, width=38).pack(side="left")

    def open_clip(self, path):
        if not os.path.isfile(path):
            messagebox.showwarning("Клип", "Файл уже не найден.")
            self.refresh_gallery()
            return
        try:
            if sys.platform.startswith("win"):
                os.startfile(path)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
        except Exception as e:
            messagebox.showerror("Не удалось открыть клип", str(e))

    def delete_clip(self, path):
        if not messagebox.askyesno("Удалить клип", f"Удалить файл {os.path.basename(path)}?"):
            return
        try:
            os.remove(path)
            self.log(f"Удалён клип: {os.path.basename(path)}")
            self.refresh_gallery()
        except OSError as e:
            messagebox.showerror("Удаление", str(e))

    def gallery_select_all(self):
        if not self.gallery_vars:
            return
        new_value = not all(v.get() for _, v in self.gallery_vars)
        for _, v in self.gallery_vars:
            v.set(new_value)

    def delete_selected_clips(self):
        selected = [p for p, v in self.gallery_vars if v.get()]
        if not selected:
            messagebox.showinfo("Готовые клипы", "Сначала отметь клипы галочками.")
            return
        if not messagebox.askyesno("Удалить клипы", f"Удалить выбранные файлы ({len(selected)})?"):
            return
        errors = []
        for path in selected:
            try:
                os.remove(path)
            except OSError as e:
                errors.append(f"{os.path.basename(path)}: {e}")
        if errors:
            messagebox.showwarning("Не всё удалено", "\n".join(errors[:8]))
        self.refresh_gallery()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        core.selftest(*sys.argv[2:5])
    else:
        App().mainloop()
