"""Windows and pages for scheduled downloads, watched lists, batch convert and the speed menu.

ExtrasMixin is mixed into the app; `m` is the main module (colours, job classes, helpers).
"""
import os
import threading
import time
import tkinter as tk
from datetime import datetime, timedelta
from tkinter import filedialog, messagebox

import customtkinter as ctk

import editor_engine
import extras

SPEEDS = {"No limit": "0", "500 KB/s": "500", "1 MB/s": "1024", "2 MB/s": "2048", "5 MB/s": "5120",
          "10 MB/s": "10240"}
WATCH_HOURS = ["1", "3", "6", "12", "24"]
m = None  # the main module, set by it


def when_text(stamp):
    t = datetime.fromtimestamp(stamp)
    days = (t.date() - datetime.now().date()).days
    day = {0: "today", 1: "tomorrow", -1: "yesterday"}.get(days, t.strftime("%d %b"))
    return f"{day} at {t:%H:%M}"


class ExtrasMixin:
    # ------------------------------------------------------------ speed limit
    def speed_menu(self, master):
        self.speed_choice = tk.StringVar()
        menu = ctk.CTkOptionMenu(master, variable=self.speed_choice, values=list(SPEEDS), width=118, height=36,
                                 font=self.F["body"], dropdown_font=self.F["body"], command=self._speed_picked)
        self._speed_show()
        return menu

    def _speed_show(self):
        if hasattr(self, "speed_choice"):
            kb = self.settings.get("speed_limit_kb", "0")
            self.speed_choice.set(next((k for k, v in SPEEDS.items() if v == kb), f"{kb} KB/s"))

    def _speed_picked(self, label):
        self.speed_var.set(SPEEDS[label])
        self.save_settings()

    # ------------------------------------------------------------ scheduled downloads
    def schedule_current(self):
        jobs = self.current_jobs()
        if not jobs:
            return
        top, foot = self._dialog("Schedule download",
                                 "It starts at the time you pick. Keep Clipcub open and the PC awake; if it is "
                                 "closed then, the download starts the next time you open it.", "640x320")
        body = ctk.CTkFrame(top, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", padx=26)
        soon = datetime.now() + timedelta(hours=1)
        day = tk.StringVar(value="Today" if soon.date() == datetime.now().date() else "Tomorrow")
        clock = tk.StringVar(value=f"{soon:%H:%M}")
        ctk.CTkSegmentedButton(body, values=["Today", "Tomorrow"], variable=day, height=36,
                               font=self.F["body_semi"]).pack(side="left")
        ctk.CTkLabel(body, text="at", font=self.F["body"], text_color=MUTED_()).pack(side="left", padx=12)
        entry = ctk.CTkEntry(body, textvariable=clock, width=90, height=36, font=self.F["input"], justify="center")
        entry.pack(side="left")
        ctk.CTkLabel(body, text="24-hour, e.g. 23:30", font=self.F["small"], text_color=MUTED_()).pack(
            side="left", padx=12)

        def ok():
            try:
                t = datetime.strptime(clock.get().strip(), "%H:%M")
            except ValueError:
                messagebox.showinfo("Check the time", "Type the time like 02:00 or 23:30.", parent=top)
                return
            at = datetime.now().replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
            if day.get() == "Tomorrow":
                at += timedelta(days=1)
            if at <= datetime.now():
                messagebox.showinfo("That time has passed", "Pick a later time, or choose Tomorrow.", parent=top)
                return
            for j in jobs:
                j.schedule(at.timestamp())
            top.destroy()
            self._enqueue(jobs)
            self.save_unfinished()
            self.trim_start.delete(0, "end")
            self.trim_end.delete(0, "end")

        entry.bind("<Return>", lambda e: ok())
        self.primary(foot, "Schedule", ok, "history", height=40, width=140).pack(side="right")
        self.ghost(foot, "Cancel", top.destroy, height=40, width=90).pack(side="right", padx=8)

    def start_now(self, job):
        if job.status == "scheduled":
            job.start_at = None
            job.status, job.phase, job.detail = "queued", "Queued", "Waiting in queue"
            job.dirty = True
            self.save_unfinished()

    # ------------------------------------------------------------ watched lists
    def watch_init(self):
        self.watches = [w for w in m.load_json(m.WATCH_FILE, []) if isinstance(w, dict) and w.get("url")]
        self.watch_checking = set()  # urls being checked right now
        self.watch_next_look = time.time() + 8  # leave the app alone while it starts

    def watch_save(self):
        try:
            m.save_json(m.WATCH_FILE, self.watches)
        except OSError:
            pass

    def _build_watch_page(self, page):
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        self.watch_sub, actions = self._header(page, "Watching", "")
        self.primary(actions, "Add a list", self.watch_add_dialog, "plus", height=36, width=130).pack(side="right")
        self.ghost(actions, "Check now", self.watch_check_all, "retry", height=36).pack(side="right", padx=8)
        self.watch_all_btn = self.ghost(actions, "Pause all", self.watch_pause_all, "pause", height=36)
        self.watch_all_btn.pack(side="right")
        self.watch_list = ctk.CTkScrollableFrame(page, fg_color="transparent")
        self.watch_list.grid(row=1, column=0, sticky="nsew")
        self.watch_render()

    def watch_render(self):
        if not hasattr(self, "watch_list"):
            return
        for w in self.watch_list.winfo_children():
            w.destroy()
        n, paused = len(self.watches), sum(w.get("paused", False) for w in self.watches)
        hours = self.settings.get("watch_hours", "6")
        self.watch_sub.configure(text=(f"{n} list{'s' if n != 1 else ''} watched · {paused} paused · checked every "
                                       f"{hours} h while Clipcub is open") if n else
                                 "New videos in a playlist or channel download by themselves.")
        self.watch_all_btn.configure(text="Resume all" if n and paused == n else "Pause all")
        if not n:
            self.empty_state(self.watch_list, "retry", "Nothing watched yet",
                             "Add a playlist or channel you own or may download from.").pack(pady=(100, 0))
            return
        for w in self.watches:
            card = self.card(self.watch_list, corner_radius=18)
            card.pack(fill="x", pady=(0, 12), padx=(0, 10))
            card.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(card, text=m.shorten(w.get("title") or w["url"], 70), font=self.F["job_title"],
                         anchor="w").grid(row=0, column=0, sticky="we", padx=20, pady=(16, 0))
            busy = w["url"] in self.watch_checking
            state = ("Checking…" if busy else "Paused" if w.get("paused") else
                     w.get("error") or (f"Checked {when_text(w['checked'])}" if w.get("checked") else "Not checked yet"))
            c = w.get("choices", {})
            kind = c.get("audio_format") if c.get("kind") == "Audio" else f"{c.get('quality')} {c.get('container')}"
            ctk.CTkLabel(card, text=f"{kind}   ·   {state}", font=self.F["small"], anchor="w",
                         text_color=m.RED if w.get("error") and not busy else m.MUTED).grid(
                row=1, column=0, sticky="we", padx=20, pady=(2, 16))
            btns = ctk.CTkFrame(card, fg_color="transparent")
            btns.grid(row=0, column=1, rowspan=2, sticky="e", padx=16)
            if w.get("paused"):
                self.soft(btns, "Resume", lambda x=w: self.watch_toggle(x), "play", height=34,
                          corner_radius=17).pack(side="left", padx=4)
            else:
                self.soft(btns, "Pause", lambda x=w: self.watch_toggle(x), "pause", height=34,
                          corner_radius=17).pack(side="left", padx=4)
            for tip, ic, cmd in (("Check now", "retry", lambda x=w: self.watch_check(x)),
                                 ("Stop watching", "close", lambda x=w: self.watch_remove(x))):
                self.ghost(btns, "", cmd, ic, height=34, width=34, border=False, tip=tip,
                           corner_radius=17).pack(side="left", padx=2)

    def watch_add_dialog(self):
        top, foot = self._dialog("Watch a playlist or channel",
                                 "Uses the format options chosen on the Download page. Only watch videos you own "
                                 "or have permission to download.", "600x320")
        body = ctk.CTkFrame(top, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", padx=26)
        body.grid_columnconfigure(0, weight=1)
        url = ctk.CTkEntry(body, placeholder_text="Playlist or channel link", height=40, font=self.F["input"])
        url.grid(row=0, column=0, sticky="we")
        url.focus_set()
        mode = tk.StringVar(value="new")
        for r, (value, text) in enumerate((("new", "Only videos added from now on"),
                                           ("all", "Also download everything that is in it now")), 1):
            ctk.CTkRadioButton(body, text=text, variable=mode, value=value, font=self.F["body"],
                               fg_color=m.ACCENT, hover_color=m.ACCENT_HOVER).grid(
                row=r, column=0, sticky="w", pady=(12, 0))

        def ok():
            link = url.get().strip()
            if not link.startswith("http"):
                messagebox.showinfo("No link", "Paste the full link, starting with http.", parent=top)
                return
            if any(w["url"] == link for w in self.watches):
                messagebox.showinfo("Already watched", "That link is already on the list.", parent=top)
                return
            try:
                choices = self.gather_choices(allow_trim=False)
            except ValueError as e:
                messagebox.showwarning("Check the options", str(e), parent=top)
                return
            w = {"url": link, "title": link, "choices": choices, "paused": False, "checked": 0, "seen": None,
                 "take_all": mode.get() == "all"}
            self.watches.append(w)
            self.watch_save()
            top.destroy()
            self.watch_check(w)

        url.bind("<Return>", lambda e: ok())
        self.primary(foot, "Start watching", ok, "check", height=40, width=160).pack(side="right")
        self.ghost(foot, "Cancel", top.destroy, height=40, width=90).pack(side="right", padx=8)

    def watch_toggle(self, w):
        w["paused"] = not w.get("paused")
        self.watch_save()
        self.watch_render()

    def watch_pause_all(self):
        pause = not all(w.get("paused") for w in self.watches)
        for w in self.watches:
            w["paused"] = pause
        self.watch_save()
        self.watch_render()

    def watch_remove(self, w):
        if messagebox.askyesno("Stop watching", f"Stop watching “{m.shorten(w.get('title') or w['url'], 60)}”?\n\n"
                                                "Files already downloaded stay on your PC."):
            self.watches.remove(w)
            self.watch_save()
            self.watch_render()

    def watch_check_all(self):
        for w in self.watches:
            if not w.get("paused"):
                self.watch_check(w)

    def watch_check(self, w):
        if w["url"] in self.watch_checking:
            return
        self.watch_checking.add(w["url"])
        self.watch_render()
        url, cookies = w["url"], self.settings.get("cookies_browser", "None")

        def work():
            try:
                title, entries = extras.list_entries(m._ytdlp(), url, cookies)
                self.events.put(("watch_done", w, title, entries, None))
            except Exception as e:  # noqa: BLE001
                self.events.put(("watch_done", w, None, [], m.clean_err(e)))

        threading.Thread(target=work, daemon=True).start()

    def watch_done(self, w, title, entries, error):
        self.watch_checking.discard(w["url"])
        if w not in self.watches:
            return
        w["checked"], w["error"] = time.time(), error
        new = []
        if not error:
            w["title"] = title
            first = w.get("seen") is None
            seen = set(w.get("seen") or [])
            if not first or w.get("take_all"):
                if w.get("paused") and not first:
                    entries = []  # paused while checking: leave them for later
                new = [e for e in entries if e["id"] not in seen]
            w["seen"] = sorted(seen | {e["id"] for e in entries})
        self.watch_save()
        self.watch_render()
        if new:
            sub = m.sanitize_filename(title, restricted=False).replace("%", "_")
            folder = os.path.join(w["choices"]["folder"], sub)
            jobs = [m.Job(e["url"], e["title"], dict(w["choices"], folder=folder), thumb_url=e["thumb"])
                    for e in new]
            self._enqueue(jobs, show=False)
            self.save_unfinished()

    def watch_tick(self):
        """Called from the main loop: check the lists that are due."""
        now = time.time()
        if now < self.watch_next_look:
            return
        self.watch_next_look = now + 60
        every = float(self.settings.get("watch_hours", "6")) * 3600
        for w in self.watches:
            if not w.get("paused") and now - w.get("checked", 0) >= every:
                self.watch_check(w)

    # ------------------------------------------------------------ batch convert
    def open_convert(self):
        if not editor_engine.available():
            messagebox.showinfo("ffmpeg needed", "Converting needs ffmpeg. Run Install.bat again to add it.")
            return
        top, foot = self._dialog("Batch convert", "Turn videos on this PC into another format or a smaller file. "
                                                  "The originals are not changed.", "640x520")
        body = ctk.CTkFrame(top, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", padx=26)
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(0, weight=1)
        files = []
        box = ctk.CTkTextbox(body, wrap="none", border_width=1, border_color=m.INPUT_BORDER, font=self.F["body"],
                             text_color=m.TEXT)
        box.grid(row=0, column=0, columnspan=4, sticky="nsew")
        fmt, size = tk.StringVar(value="MP4"), tk.StringVar(value="Keep quality")

        def show():
            box.configure(state="normal")
            box.delete("1.0", "end")
            box.insert("1.0", "\n".join(os.path.basename(f) for f in files) or "No files yet. Press Add files.")
            box.configure(state="disabled")

        def add():
            exts = " ".join("*" + e for e in sorted(m.VIDEO_EXTS | m.SOUND_EXTS))
            picked = filedialog.askopenfilenames(parent=top, title="Choose files to convert",
                                                 filetypes=[("Video and audio", exts), ("All files", "*.*")])
            files.extend(p for p in picked if p not in files)
            show()

        def clear():
            files.clear()
            show()

        row = ctk.CTkFrame(body, fg_color="transparent")
        row.grid(row=1, column=0, columnspan=4, sticky="we", pady=(12, 0))
        self.soft(row, "Add files", add, "plus", height=36).pack(side="left")
        self.ghost(row, "Clear", clear, height=36).pack(side="left", padx=8)
        for var, values, width in ((size, extras.CONVERT_SIZES, 140), (fmt, extras.CONVERT_FORMATS, 90)):
            ctk.CTkOptionMenu(row, variable=var, values=values, width=width, height=36, font=self.F["body"],
                              dropdown_font=self.F["body"]).pack(side="right", padx=(8, 0))

        def ok():
            if not files:
                messagebox.showinfo("No files", "Add at least one file.", parent=top)
                return
            taken = {j.out for j in self.jobs if isinstance(j, m.ExportJob)}
            jobs = []
            for path in files:
                out = extras.convert_output(path, fmt.get(), taken=taken)
                taken.add(out)
                jobs.append(m.ConvertJob(path, fmt.get(), size.get(), out))
            top.destroy()
            self._enqueue(jobs)

        self.primary(foot, "Convert", ok, "retry", height=40, width=140).pack(side="right")
        self.ghost(foot, "Cancel", top.destroy, height=40, width=90).pack(side="right", padx=8)
        show()

    def _run_convert(self, job):
        def progress(f):
            job.progress = f
            job.detail = f"Converting   ·   {f * 100:.0f}%"
            job.dirty = True

        try:
            cmd, duration = extras.convert_command(job.source, job.fmt, job.size, job.out)
            editor_engine.run_export(cmd, duration, progress, job.cancel)
            job.filepath = job.out
            job.status, job.progress = "done", 1.0
            job.detail = f"{m.fmt_bytes(os.path.getsize(job.out))}   ·   {os.path.basename(job.out)}"
        except editor_engine.ExportStopped:
            job.status, job.detail = "cancelled", ""
        except Exception as e:  # noqa: BLE001
            job.status, job.detail = "error", m.clean_err(e)
        job.dirty = True
        self.events.put(("job_done", job))


def MUTED_():
    return m.MUTED
