"""The agent's visible cursor: a small click-through, always-on-top window showing a dot and what the agent is
doing ("clicking Send"), so the user can always see when it acts. tkinter on its own thread; Windows only at run
time. Never takes focus or clicks.
"""
from __future__ import annotations

import queue
import threading

LABEL_CHARS = 40


def short(label: str) -> str:
    label = " ".join(str(label or "").split())
    return label if len(label) <= LABEL_CHARS else label[:LABEL_CHARS - 1] + "…"


class Overlay:
    def __init__(self):
        self.q: "queue.Queue" = queue.Queue()
        self.thread = threading.Thread(target=self._run, daemon=True, name="pa-overlay")
        self.thread.start()

    def show(self, x: int, y: int, label: str = "") -> None:
        self.q.put((int(x), int(y), short(label)))

    def _run(self):
        import ctypes
        import tkinter as tk
        root = tk.Tk()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.attributes("-transparentcolor", "magenta")
        root.configure(bg="magenta")
        canvas = tk.Canvas(root, width=260, height=34, bg="magenta", highlightthickness=0)
        canvas.pack()
        canvas.create_oval(2, 2, 18, 18, fill="#14B8A6", outline="white", width=2)    # the accent, accent-strong
        text = canvas.create_text(26, 10, anchor="w", fill="#14B8A6", font=("Segoe UI", 10, "bold"))
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
        ctypes.windll.user32.SetWindowLongW(hwnd, -20, style | 0x80000 | 0x20 | 0x08000000)  # layered, transparent, no-activate
        root.withdraw()

        def poll():
            try:
                while True:
                    x, y, label = self.q.get_nowait()
                    canvas.itemconfigure(text, text=label)
                    root.geometry(f"+{x - 10}+{y - 10}")
                    root.deiconify()
            except queue.Empty:
                pass
            root.after(30, poll)
        poll()
        root.mainloop()
