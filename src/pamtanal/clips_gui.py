"""A window for pamtanal-clips: choose the package and the output folder, press Generate.

The work runs in a background thread; the window shows its log and progress, and Cancel stops
it between clips (clips already written are kept, and a new run resumes from them).
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from . import __version__
from .clips import ClipSpec
from .package import GROUPS, IDENTIFIED_KINDS, RELEASE_KINDS, PackageError
from .runner import Cancelled, RunOptions, generate

TITLE = f"PAMtanal clips {__version__}"
GROUP_LABELS = {"birds": "Birds", "anurans": "Anurans", "mammals": "Mammals", "reptiles": "Reptiles",
                "domestic": "Domestic animals"}
PAPER = ClipSpec()


def describe_package(folder: str) -> tuple[bool, str]:
    """(usable, one-line description) of a folder, without loading the tables."""
    p = Path(folder)
    if not folder:
        return False, "Choose the PAMtanal package folder (the one with datapackage.json)."
    dp = p / "datapackage.json"
    if not dp.is_file():
        return False, "No datapackage.json here: choose the root folder of the package."
    try:
        d = json.loads(dp.read_text(encoding="utf-8"))
        with open(p / "tables" / "recordings.csv", encoding="utf-8") as f:
            n = sum(1 for _ in f) - 1
    except (OSError, ValueError) as e:
        return False, f"Cannot read the package: {e}"
    name = d.get("title") or d.get("name") or p.name
    return True, f"{name} {d.get('version', '')}".strip() + f" — {n:,} recordings"


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.events: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self.cancel = threading.Event()
        self.result: dict | None = None
        root.title(TITLE)
        root.minsize(640, 560)
        self._vars()
        self._layout()
        self._update_package()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self._poll)

    # ------------------------------------------------------------------------------ state
    def _vars(self):
        self.package = tk.StringVar()
        self.out = tk.StringVar()
        self.length = tk.StringVar(value=f"{PAPER.length:g}")
        self.hop = tk.StringVar(value="")
        self.min_overlap = tk.StringVar(value=f"{PAPER.min_overlap:g}")
        self.groups = {g: tk.BooleanVar(value=True) for g in GROUPS}
        # domestic animals are both a group and a kind: the group checkbox decides them, so the only
        # kind left to choose is whether unidentified birds and anurans get their own columns
        self.unidentified = tk.BooleanVar(value=True)
        self.positive_only = tk.BooleanVar(value=False)
        self.audio = tk.BooleanVar(value=True)
        self.fmt = tk.StringVar(value="flac")
        self.overwrite = tk.BooleanVar(value=False)
        self.status = tk.StringVar(value="")
        self.package_info = tk.StringVar()
        self.package.trace_add("write", lambda *_: self._update_package())

    def _layout(self):
        pad = {"padx": 8, "pady": 4}
        main = ttk.Frame(self.root, padding=10)
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1)

        data = ttk.LabelFrame(main, text="Folders", padding=8)
        data.grid(row=0, column=0, sticky="ew", **pad)
        data.columnconfigure(1, weight=1)
        ttk.Label(data, text="PAMtanal package").grid(row=0, column=0, sticky="w")
        ttk.Entry(data, textvariable=self.package).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(data, text="Browse…", command=self._pick_package).grid(row=0, column=2)
        self.info_label = ttk.Label(data, textvariable=self.package_info, foreground="#555")
        self.info_label.grid(row=1, column=1, columnspan=2, sticky="w", padx=6, pady=(0, 6))
        ttk.Label(data, text="Output folder").grid(row=2, column=0, sticky="w")
        ttk.Entry(data, textvariable=self.out).grid(row=2, column=1, sticky="ew", padx=6)
        ttk.Button(data, text="Browse…", command=self._pick_out).grid(row=2, column=2)

        rule = ttk.LabelFrame(main, text="Clip rule", padding=8)
        rule.grid(row=1, column=0, sticky="ew", **pad)
        for i, (label, var, hint) in enumerate((
                ("Clip length (s)", self.length, ""),
                ("Hop between clip starts (s)", self.hop, "empty = clip length (no overlap)"),
                ("Minimum overlap for presence (s)", self.min_overlap, "0 = any overlap counts"))):
            ttk.Label(rule, text=label).grid(row=i, column=0, sticky="w")
            ttk.Entry(rule, textvariable=var, width=8).grid(row=i, column=1, sticky="w", padx=6, pady=2)
            ttk.Label(rule, text=hint, foreground="#555").grid(row=i, column=2, sticky="w")
        ttk.Button(rule, text="Paper defaults", command=self._defaults).grid(row=0, column=3, rowspan=3,
                                                                             padx=(16, 0))
        rule.columnconfigure(2, weight=1)

        sel = ttk.LabelFrame(main, text="Labels", padding=8)
        sel.grid(row=2, column=0, sticky="ew", **pad)
        ttk.Label(sel, text="Groups").grid(row=0, column=0, sticky="w", padx=(0, 4))
        for i, g in enumerate(GROUPS):
            ttk.Checkbutton(sel, text=GROUP_LABELS[g], variable=self.groups[g]).grid(
                row=0, column=1 + i, sticky="w", padx=4)
        ttk.Checkbutton(sel, text="Include unidentified birds and anurans (aves_unid, anura_unid)",
                        variable=self.unidentified).grid(row=1, column=1, columnspan=5, sticky="w",
                                                         padx=4, pady=(6, 0))
        ttk.Checkbutton(sel, text="Only clips with at least one label (no negatives)",
                        variable=self.positive_only).grid(row=2, column=1, columnspan=5, sticky="w",
                                                          padx=4, pady=(2, 0))

        aud = ttk.LabelFrame(main, text="Audio", padding=8)
        aud.grid(row=3, column=0, sticky="ew", **pad)
        ttk.Checkbutton(aud, text="Write the audio clips", variable=self.audio).grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(aud, text="FLAC", value="flac", variable=self.fmt).grid(row=0, column=1, padx=(16, 4))
        ttk.Radiobutton(aud, text="WAV", value="wav", variable=self.fmt).grid(row=0, column=2, padx=4)
        ttk.Checkbutton(aud, text="Overwrite clips already in the output folder",
                        variable=self.overwrite).grid(row=0, column=3, sticky="w", padx=(16, 0))

        run = ttk.Frame(main)
        run.grid(row=4, column=0, sticky="ew", **pad)
        run.columnconfigure(3, weight=1)
        self.go = ttk.Button(run, text="Generate clips", command=self.start)
        self.go.grid(row=0, column=0)
        self.stop = ttk.Button(run, text="Cancel", command=self.request_cancel, state="disabled")
        self.stop.grid(row=0, column=1, padx=6)
        self.open = ttk.Button(run, text="Open output folder", command=self.open_out, state="disabled")
        self.open.grid(row=0, column=2)
        ttk.Label(run, textvariable=self.status).grid(row=0, column=3, sticky="e")
        self.bar = ttk.Progressbar(main, mode="determinate")
        self.bar.grid(row=5, column=0, sticky="ew", **pad)

        self.log_box = ScrolledText(main, height=10, state="disabled", font=("Consolas", 9))
        self.log_box.grid(row=6, column=0, sticky="nsew", **pad)
        main.rowconfigure(6, weight=1)
        note = ttk.Label(main, foreground="#555", wraplength=600, text=(  # wrapped from the start, or it
            # asks for one long line and the window opens very wide
            "Paper defaults: consecutive 3-s clips from 0 s, durations rounded to 0.1 s, a species present when "
            "any of its annotations overlaps the clip. Output: clips.csv (one row per clip, one column per species "
            "code), classes.csv, unplaced.csv, settings.json and audio/<station>/."))
        note.grid(row=7, column=0, sticky="w", **pad)
        main.bind("<Configure>", lambda e: note.configure(wraplength=max(200, e.width - 40)))

    # ------------------------------------------------------------------------------ actions
    def _pick_package(self):
        d = filedialog.askdirectory(title="PAMtanal package folder (with datapackage.json)")
        if d:
            self.package.set(os.path.normpath(d))

    def _pick_out(self):
        d = filedialog.askdirectory(title="Output folder")
        if d:
            self.out.set(os.path.normpath(d))

    def _update_package(self):
        ok, text = describe_package(self.package.get().strip())
        self.package_info.set(text)
        if hasattr(self, "info_label"):  # the trace can fire before the layout exists
            self.info_label.configure(foreground="#555" if ok else "#b00020")
        if ok and not self.out.get().strip():
            p = Path(self.package.get().strip())
            self.out.set(str(p.parent / f"{p.name}-clips"))

    def _defaults(self):
        self.length.set(f"{PAPER.length:g}")
        self.hop.set("")
        self.min_overlap.set(f"{PAPER.min_overlap:g}")

    def options(self) -> RunOptions:
        """The run options from the form; ValueError with a readable message when a field is wrong."""
        def num(var, name, empty_ok=False):
            v = var.get().strip().replace(",", ".")  # accept a decimal comma
            if not v:
                if empty_ok:
                    return None
                raise ValueError(f"{name} is empty.")
            try:
                return float(v)
            except ValueError:
                raise ValueError(f"{name}: {var.get()!r} is not a number.") from None
        spec = ClipSpec(length=num(self.length, "Clip length"), hop=num(self.hop, "Hop", empty_ok=True),
                        min_overlap=num(self.min_overlap, "Minimum overlap", empty_ok=True) or 0.0)
        groups = tuple(g for g, v in self.groups.items() if v.get())
        kinds = RELEASE_KINDS if self.unidentified.get() else IDENTIFIED_KINDS
        if not groups:
            raise ValueError("Choose at least one group.")
        return RunOptions(spec=spec, groups=groups, kinds=kinds, positive_only=self.positive_only.get(),
                          audio=self.audio.get(), fmt=self.fmt.get(), overwrite=self.overwrite.get())

    def start(self):
        if self.worker and self.worker.is_alive():
            return
        pkg, out = self.package.get().strip(), self.out.get().strip()
        ok, text = describe_package(pkg)
        try:
            if not ok:
                raise ValueError(text)
            if not out:
                raise ValueError("Choose an output folder.")
            if Path(out).resolve() == Path(pkg).resolve() or Path(pkg).resolve() in Path(out).resolve().parents:
                raise ValueError("Choose an output folder outside the package: the package is never written to.")
            opt = self.options()
        except ValueError as e:
            messagebox.showerror(TITLE, str(e), parent=self.root)
            return
        self.cancel.clear()
        self.result = None
        self._log_clear()
        self.bar.configure(value=0, maximum=1)
        self._busy(True)
        self.status.set("Working…")
        self.worker = threading.Thread(target=self._work, args=(pkg, out, opt), daemon=True)
        self.worker.start()

    def _work(self, pkg, out, opt):
        put = self.events.put
        try:
            res = generate(pkg, out, opt, log=lambda m: put(("log", m)),
                           progress=lambda n, t: put(("progress", (n, t))), cancel=self.cancel)
            put(("done", res))
        except Cancelled:
            put(("cancelled", None))
        except (PackageError, ValueError) as e:
            put(("error", str(e)))
        except Exception as e:  # noqa: BLE001 - shown to the user, not swallowed
            put(("error", f"{type(e).__name__}: {e}"))

    def request_cancel(self):
        self.cancel.set()
        self.status.set("Stopping…")

    def open_out(self):
        out = self.out.get().strip()
        if out and Path(out).is_dir():
            if sys.platform == "win32":
                os.startfile(out)  # noqa: S606
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", out])

    def close(self):
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno(TITLE, "Clips are still being written. Stop and close?", parent=self.root):
                return
            self.cancel.set()
            self.worker.join(timeout=10)
        self.root.destroy()

    # ------------------------------------------------------------------------------ events
    def _poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                self.handle(kind, value)
        except queue.Empty:
            pass
        if self.root.winfo_exists():
            self.root.after(100, self._poll)

    def handle(self, kind, value):
        if kind == "log":
            self._log(value)
        elif kind == "progress":
            n, t = value
            self.bar.configure(maximum=max(t, 1), value=n)
            self.status.set(f"Audio: {n:,} of {t:,} recordings")
        elif kind == "done":
            self.result = value
            c = value["counts"]
            self.bar.configure(maximum=1, value=1)
            self.status.set(f"Done: {c['clips']:,} clips")
            self._busy(False)
            self.open.configure(state="normal")
        elif kind == "cancelled":
            self._log("Cancelled. The clips already written are kept; generate again to resume.")
            self.status.set("Cancelled")
            self._busy(False)
        elif kind == "error":
            self._log(f"Error: {value}")
            self.status.set("Failed")
            self._busy(False)
            messagebox.showerror(TITLE, value, parent=self.root)

    def _busy(self, busy: bool):
        self.go.configure(state="disabled" if busy else "normal")
        self.stop.configure(state="normal" if busy else "disabled")
        if busy:
            self.open.configure(state="disabled")

    def _log(self, text):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _log_clear(self):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")


def _dpi_aware():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass


def run():
    _dpi_aware()
    root = tk.Tk()
    try:
        ttk.Style(root).theme_use("vista" if sys.platform == "win32" else "clam")
    except tk.TclError:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    run()
