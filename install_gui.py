"""Tkinter front end for the Venice.ai Tools per-user Linux installer."""

from pathlib import Path
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, ttk


class InstallerWindow:
    """Choose a destination and monitor the install.py subprocess in a Tk window."""

    def __init__(self, root, destination):
        """Create the installer window with the supplied initial destination."""
        self.root = root
        self.destination = tk.StringVar(value=destination)
        self.status = tk.StringVar(value="Ready to install")
        self.messages = queue.Queue()
        self.running = False
        self.result = 0

        root.title("Venice.ai Tools Installer")
        root.minsize(600, 440)
        root.geometry("760x520")
        root.protocol("WM_DELETE_WINDOW", self._close)
        style = ttk.Style(root)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        frame = ttk.Frame(root, padding=20)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(5, weight=1)

        header = ttk.Frame(frame)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        logos = Path(__file__).resolve().parent / "images/logos"
        self.icons = []
        for filename in ("venice/venice-tile-32.png", "suno/suno-tile-32.png"):
            if (logos / filename).is_file():
                icon = tk.PhotoImage(file=logos / filename)
                self.icons.append(icon)
                ttk.Label(header, image=icon).pack(side="left", padx=(0, 8))
        if self.icons:
            root.iconphoto(True, self.icons[0])
        ttk.Label(header, text="Venice.ai Tools & Suno", font=("TkDefaultFont", 18, "bold")).pack(side="left")

        ttk.Label(frame, text="Install or update the complete suite for your Linux account.",
                  wraplength=510).grid(row=1, column=0, sticky="w", pady=(0, 14))
        ttk.Label(frame, text="Installation directory").grid(row=2, column=0, sticky="w", pady=(0, 5))
        location = ttk.Frame(frame)
        location.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        location.columnconfigure(0, weight=1)
        self.entry = ttk.Entry(location, textvariable=self.destination)
        self.entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.browse = ttk.Button(location, text="Browse…", command=self._browse)
        self.browse.grid(row=0, column=1)

        ttk.Label(frame, text="Python dependencies may require several gigabytes and an internet connection.",
                  wraplength=510).grid(row=4, column=0, sticky="w", pady=(0, 12))
        log_frame = ttk.LabelFrame(frame, text="Installation log", padding=6)
        log_frame.grid(row=5, column=0, sticky="nsew")
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)
        self.log = tk.Text(log_frame, font="TkFixedFont", wrap="word", height=10,
                           state="disabled", relief="flat", padx=6, pady=6)
        self.log.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=self.log.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=scrollbar.set)

        self.progress = ttk.Progressbar(frame, mode="determinate")
        self.progress.grid(row=6, column=0, sticky="ew", pady=(12, 6))
        footer = ttk.Frame(frame)
        footer.grid(row=7, column=0, sticky="ew")
        ttk.Label(footer, textvariable=self.status, wraplength=320).pack(side="left")
        self.close = ttk.Button(footer, text="Close", command=self._close)
        self.close.pack(side="right")
        self.install = ttk.Button(footer, text="Install / Update", command=self._start)
        self.install.pack(side="right", padx=(0, 8))
        self.entry.focus_set()

    def _browse(self):
        path = Path(self.destination.get()).expanduser()
        initial = path if path.is_dir() else path.parent
        selected = filedialog.askdirectory(parent=self.root, title="Select installation directory",
                                           initialdir=initial if initial.is_dir() else Path.home(),
                                           mustexist=False)
        if selected:
            self.destination.set(selected)

    def _append(self, message):
        self.log.configure(state="normal")
        self.log.insert("end", message)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _start(self):
        destination = self.destination.get()
        if not destination:
            self.status.set("Enter an installation directory.")
            self.entry.focus_set()
            return
        self.running = True
        for widget in (self.entry, self.browse, self.install, self.close):
            widget.configure(state="disabled")
        self.status.set("Installing…")
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.progress.configure(mode="indeterminate", value=0)
        self.progress.start(12)
        threading.Thread(target=self._run_installer, args=(destination,), daemon=True).start()
        self.root.after(80, self._poll_messages)

    def _run_installer(self, destination):
        # Keep all Tk calls on the main thread and combine stdout and stderr in the log.
        script = Path(__file__).resolve().with_name("install.py")
        command = [sys.executable, "-E", "-s", "-u", str(script), "--destination", destination]
        try:
            with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                  errors="replace") as process:
                for line in process.stdout:
                    self.messages.put(line)
                result = process.wait()
        except OSError as exc:
            self.messages.put(f"Could not start installer: {exc}\n")
            result = 1
        self.messages.put(result)

    def _poll_messages(self):
        lines = []
        # Limit each batch so large dependency logs cannot starve the Tk event loop.
        for _ in range(200):
            try:
                message = self.messages.get_nowait()
            except queue.Empty:
                break
            if isinstance(message, int):
                self._append("".join(lines))
                self._finish(message)
                return
            lines.append(message)
        if lines:
            self._append("".join(lines))
        self.root.after(80, self._poll_messages)

    def _finish(self, result):
        self.progress.stop()
        self.progress.configure(mode="determinate", value=100 if result == 0 else 0)
        self.running = False
        self.result = result
        for widget in (self.entry, self.browse, self.install, self.close):
            widget.configure(state="normal")
        if result == 0:
            self.status.set("Installation complete. Open the applications menu.")
        else:
            self.status.set("Installation failed. Review the log and retry.")

    def _close(self):
        if not self.running:
            self.root.destroy()


def run_gui(destination):
    """Open the graphical installer and return a status when its window closes."""
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(f"Could not open the graphical installer: {exc}", file=sys.stderr)
        return 1
    window = InstallerWindow(root, destination)
    root.mainloop()
    return 0 if window.result == 0 else 1
