"""Simple soundboard: a resizable grid of buttons that play audio files,
plus two rows of buttons that control media sources in OBS Studio.

Left-click a button to play it. Right-click to set it up (file or OBS
source, name, output, volume, color). Settings are saved to
soundboard.json next to this script.
"""

import json
import logging
import os
import sys
import threading
import tkinter as tk
from tkinter import filedialog, simpledialog, messagebox
from tkinter import font as tkfont

import numpy as np
import obsws_python as obsws
import sounddevice as sd
import soundfile as sf
from obsws_python.error import OBSSDKRequestError

__version__ = "1.0.0"

COLS, ROWS = 5, 9
OBS_ROWS = 2
FROZEN = getattr(sys, "frozen", False)  # running as the packaged Soundboard.exe
# Settings live next to the script, or next to Soundboard.exe when packaged;
# bundled files (the icon) are unpacked to sys._MEIPASS.
APP_DIR = os.path.dirname(sys.executable if FROZEN else os.path.abspath(__file__))
RESOURCE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
CONFIG_PATH = os.path.join(APP_DIR, "soundboard.json")
ICON_PATH = os.path.join(RESOURCE_DIR, "soundboard.ico")
# Windows taskbar identity; shortcuts made by make_shortcuts.py carry the same ID
APP_ID = "Soundboard.App"
DEFAULT_DEVICE = "System default"
# DirectSound lists every output with its full name and resamples for us.
PREFERRED_HOSTAPI = "Windows DirectSound"
DEFAULT_OBS = {"host": "localhost", "port": 4455, "password": ""}
# trigger: "press" fires the moment the mouse goes down, "release" when it comes up.
# drag_distance: how far (pixels) the mouse must move before a press becomes a drag.
DEFAULT_SETTINGS = {"trigger": "press", "drag_distance": 30, "lock_layout": False}
MEDIA_KINDS = ("ffmpeg_source", "vlc_source")
# OBS button actions: key -> (menu label, icon shown on the button)
OBS_ACTIONS = {
    "restart": ("Play from start", "▶"),
    "toggle": ("Play / Pause", "⏯"),
    "stop": ("Stop", "■"),
}
# Dark theme
BG = "#16161d"
PANEL_TEXT = "#9aa0b4"
SECTION_TEXT = "#5c6075"
EMPTY_BG, EMPTY_FG, EMPTY_ACTIVE = "#262633", "#5c6075", "#30303f"
# Bright button colors: name -> (background, pressed background)
COLORS = {
    "Cyan": ("#00e5ff", "#80f2ff"),
    "Lime": ("#76ff03", "#b2ff59"),
    "Yellow": ("#ffea00", "#ffff8d"),
    "Orange": ("#ff9100", "#ffbd66"),
    "Red": ("#ff1744", "#ff6e87"),
    "Pink": ("#f50baf", "#ff6fd2"),
    "Purple": ("#b04dff", "#d199ff"),
    "Blue": ("#2979ff", "#82b1ff"),
}
COLOR_NAMES = list(COLORS)
AUDIO_TYPES = [("Audio files", "*.wav *.mp3 *.flac *.ogg *.aiff *.aif"), ("All files", "*.*")]

logging.getLogger("obsws_python").setLevel(logging.CRITICAL)


def output_devices():
    """Return {device name: device index} for output devices on one host API."""
    hostapis = sd.query_hostapis()
    devices = sd.query_devices()
    preferred = [i for i, h in enumerate(hostapis) if h["name"] == PREFERRED_HOSTAPI]
    result = {}
    for idx, dev in enumerate(devices):
        if dev["max_output_channels"] <= 0:
            continue
        if preferred and dev["hostapi"] not in preferred:
            continue
        if dev["name"] == "Primary Sound Driver":
            continue  # same thing as "System default"
        result.setdefault(dev["name"], idx)
    return result


class Player:
    """Plays audio files, several at once, each on its own output stream."""

    def __init__(self):
        self.cache = {}
        self.streams = set()
        self.lock = threading.Lock()

    def load(self, path):
        mtime = os.path.getmtime(path)
        cached = self.cache.get(path)
        if cached and cached[0] == mtime:
            return cached[1], cached[2]
        data, rate = sf.read(path, dtype="float32", always_2d=True)
        self.cache[path] = (mtime, data, rate)
        return data, rate

    def play(self, path, device_name, volume=100):
        data, rate = self.load(path)
        if volume != 100:
            data = np.clip(data * (volume / 100.0), -1.0, 1.0)
        device = None
        if device_name and device_name != DEFAULT_DEVICE:
            device = output_devices().get(device_name)
            if device is None:
                raise RuntimeError(f'Output device "{device_name}" was not found.')
        max_ch = sd.query_devices(device if device is not None else sd.default.device[1])["max_output_channels"]
        if data.shape[1] > max_ch:
            data = data[:, :max_ch]
        pos = [0]

        def callback(outdata, frames, _time, _status):
            chunk = data[pos[0]:pos[0] + frames]
            outdata[:len(chunk)] = chunk
            if len(chunk) < frames:
                outdata[len(chunk):] = 0
                raise sd.CallbackStop
            pos[0] += frames

        def finished():
            with self.lock:
                self.streams.discard(stream)

        stream = sd.OutputStream(samplerate=rate, channels=data.shape[1], dtype="float32",
                                 device=device, callback=callback, finished_callback=finished)
        with self.lock:
            self.streams.add(stream)
        stream.start()

    def stop_all(self):
        with self.lock:
            streams = list(self.streams)
            self.streams.clear()
        for s in streams:
            try:
                s.abort()
                s.close()
            except Exception:
                pass


class OBS:
    """Connection to OBS Studio's WebSocket server, opened on first use."""

    def __init__(self, settings):
        self.settings = settings
        self.client = None
        self.lock = threading.Lock()

    def disconnect(self):
        with self.lock:
            self._drop()

    def _drop(self):
        if self.client is not None:
            try:
                self.client.disconnect()
            except Exception:
                pass
        self.client = None

    def _call(self, fn):
        """Run fn(client), reconnecting once if the connection went stale."""
        with self.lock:
            for attempt in (1, 2):
                try:
                    if self.client is None:
                        s = self.settings
                        self.client = obsws.ReqClient(host=s["host"], port=int(s["port"]),
                                                      password=s["password"], timeout=3)
                    return fn(self.client)
                except OBSSDKRequestError:
                    raise  # OBS answered; the request itself was refused
                except Exception:
                    self._drop()
                    if attempt == 2:
                        raise

    def media_sources(self):
        inputs = self._call(lambda c: c.get_input_list().inputs)
        media = [i["inputName"] for i in inputs if i["inputKind"] in MEDIA_KINDS]
        return sorted(media or [i["inputName"] for i in inputs], key=str.lower)

    def trigger(self, name, action):
        prefix = "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_"

        def run(c):
            if action == "toggle":
                state = c.get_media_input_status(name).media_state
                if state == "OBS_MEDIA_STATE_PLAYING":
                    act = "PAUSE"
                elif state == "OBS_MEDIA_STATE_PAUSED":
                    act = "PLAY"
                else:
                    act = "RESTART"
            else:
                act = {"restart": "RESTART", "stop": "STOP"}[action]
            c.trigger_media_input_action(name, prefix + act)

        self._call(run)


class Soundboard(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"Soundboard {__version__}")
        # One size up for everything without an explicit font (labels, fields, dialogs)
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkCaptionFont",
                     "TkSmallCaptionFont", "TkHeadingFont"):
            f = tkfont.nametofont(name)
            size = f.cget("size")
            f.configure(size=size + 1 if size > 0 else size - 1)  # negative = pixels
        if os.path.exists(ICON_PATH):
            self.iconbitmap(default=ICON_PATH)  # default= also covers the dialogs
        self.geometry("700x900")
        self.minsize(300, 450)
        self.configure(bg=BG)
        self.player = Player()
        self.load_config()
        self.obs = OBS(self.obs_settings)
        self.buttons = []
        self.obs_buttons = []
        self.press = None

        bar = tk.Frame(self, bg=BG)
        bar.pack(side="top", fill="x", padx=6, pady=(6, 0))
        tk.Button(bar, text="■ Stop sounds", command=self.player.stop_all, relief="flat",
                  font=("Segoe UI", 11, "bold"), padx=10,
                  bg="#ff1744", fg="white", activebackground="#ff6e87",
                  activeforeground="white").pack(side="left")
        for text, command in (("⚙ Settings…", self.settings_dialog),
                              ("OBS settings…", self.obs_settings_dialog)):
            tk.Button(bar, text=text, command=command, relief="flat",
                      font=("Segoe UI", 10), padx=8, bg=EMPTY_ACTIVE, fg="white",
                      activebackground=EMPTY_BG,
                      activeforeground="white").pack(side="right", padx=(6, 0))
        self.obs_status = tk.Label(bar, text="● OBS: not connected yet", bg=BG, fg=PANEL_TEXT)
        self.obs_status.pack(side="right", padx=8)
        self.hint = tk.Label(self, bg=BG, fg=PANEL_TEXT, anchor="w")
        self.hint.pack(side="top", fill="x", padx=8, pady=(4, 0))
        self.update_hint()

        grid = tk.Frame(self, bg=BG)
        grid.pack(side="top", fill="both", expand=True, padx=6, pady=6)
        for c in range(COLS):
            grid.columnconfigure(c, weight=1, uniform="col")

        def section(row, text, top_pad):
            tk.Label(grid, text=text, bg=BG, fg=SECTION_TEXT, anchor="w",
                     font=("Segoe UI", 9, "bold")).grid(row=row, column=0, columnspan=COLS,
                                                        sticky="w", padx=2, pady=(top_pad, 2))

        def make_button(row, col):
            # width/height=1 keeps the label from dictating the grid size
            btn = tk.Button(grid, width=1, height=1, relief="flat", bd=0,
                            font=("Segoe UI", 11, "bold"), cursor="hand2")
            btn.grid(row=row, column=col, sticky="nsew", padx=2, pady=2)
            # wrap text to the button's actual width so words aren't split
            btn.bind("<Configure>", lambda e: e.widget.config(wraplength=max(40, e.width - 12)))
            grid.rowconfigure(row, weight=1, uniform="row")
            return btn

        section(0, "OBS MEDIA", 0)
        for i in range(COLS * OBS_ROWS):
            btn = make_button(1 + i // COLS, i % COLS)
            btn.bind("<Button-3>", lambda e, i=i: self.show_obs_menu(e, i))
            self.obs_buttons.append(btn)
            self.enable_press(btn, i, self.obs_slots, self.obs_buttons, self.refresh_obs,
                              self.trigger_obs)
            self.refresh_obs(i)

        first_sound_row = 2 + OBS_ROWS
        section(first_sound_row - 1, "SOUNDS", 14)
        for i in range(COLS * ROWS):
            btn = make_button(first_sound_row + i // COLS, i % COLS)
            btn.bind("<Button-3>", lambda e, i=i: self.show_menu(e, i))
            self.buttons.append(btn)
            self.enable_press(btn, i, self.slots, self.buttons, self.refresh, self.play)
            self.refresh(i)

        self.bind("<Escape>", lambda e: self.player.stop_all())

    # ---- clicking and drag and drop ----
    def update_hint(self):
        if self.settings["lock_layout"]:
            move = "Layout locked"
        elif self.settings["trigger"] == "press":
            move = "Ctrl+drag to move"
        else:
            move = "Drag to move"
        self.hint.config(text=f"Click to play  ·  Right-click to set up  ·  {move}")

    def enable_press(self, btn, i, slots, buttons, refresh, action):
        """Handle left-clicks and drags on a grid button.

        A click fires the button (on press or release, per Settings) even if
        the mouse wobbles a little. Dragging a button onto another in the
        same section swaps their content; each grid position keeps its color.
        """
        btn.bind("<ButtonPress-1>",
                 lambda e: self.on_press(e, i, slots, buttons, refresh, action))
        btn.bind("<B1-Motion>", self.on_motion)
        btn.bind("<ButtonRelease-1>", self.on_release)

    def on_press(self, event, i, slots, buttons, refresh, action):
        filled = bool(slots[i].get("path") or slots[i].get("source"))
        ctrl = bool(event.state & 0x0004)
        on_press = self.settings["trigger"] == "press"
        # In press mode a plain press fires right away, so moving needs Ctrl.
        can_drag = filled and not self.settings["lock_layout"] and (ctrl or not on_press)
        fire_now = filled and on_press and not ctrl
        self.press = {"i": i, "slots": slots, "buttons": buttons, "refresh": refresh,
                      "action": action, "x": event.x_root, "y": event.y_root,
                      "can_drag": can_drag, "click_on_release": not fire_now and not ctrl,
                      "ghost": None, "target": None}
        buttons[i].config(relief="sunken")
        if fire_now:
            self.after_idle(action, i)  # outside the event handler, so dialogs behave
        return "break"  # skip Tk's own button handling; we do it here

    def on_motion(self, event):
        d = self.press
        if not d:
            return "break"
        if d["ghost"] is None:
            moved = ((event.x_root - d["x"]) ** 2 + (event.y_root - d["y"]) ** 2) ** 0.5
            if not d["can_drag"] or moved < self.settings["drag_distance"]:
                return "break"  # still a click
            d["click_on_release"] = False
            src = d["buttons"][d["i"]]
            ghost = tk.Toplevel(self)
            ghost.overrideredirect(True)
            ghost.attributes("-topmost", True)
            ghost.attributes("-alpha", 0.85)
            tk.Label(ghost, text=src.cget("text"), bg=src.cget("bg"), fg=src.cget("fg"),
                     font=src.cget("font"), wraplength=src.winfo_width() - 10,
                     width=0, padx=10, pady=8).pack()
            d["ghost"] = ghost
            src.config(bg=EMPTY_BG, fg=EMPTY_FG, relief="flat")
        d["ghost"].geometry(f"+{event.x_root + 12}+{event.y_root + 8}")

        # Hit-test by position: the ghost window can sit under the pointer.
        target = next((n for n, b in enumerate(d["buttons"])
                       if 0 <= event.x_root - b.winfo_rootx() < b.winfo_width()
                       and 0 <= event.y_root - b.winfo_rooty() < b.winfo_height()), None)
        if target == d["i"]:
            target = None
        if target != d["target"]:
            if d["target"] is not None:
                d["refresh"](d["target"])
            if target is not None:
                d["buttons"][target].config(bg="#ffffff", fg="#111111")
            d["target"] = target
        return "break"

    def on_release(self, _event):
        d, self.press = self.press, None
        if not d:
            return "break"
        d["buttons"][d["i"]].config(relief="flat")
        if d["ghost"] is None:
            if d["click_on_release"]:
                self.after_idle(d["action"], d["i"])
            return "break"
        d["ghost"].destroy()
        a, b = d["i"], d["target"]
        if b is not None:
            self.swap(d["slots"], a, b)
            d["refresh"](b)
        d["refresh"](a)
        return "break"

    def swap(self, slots, a, b):
        colors = (slots[a].get("color"), slots[b].get("color"))
        slots[a], slots[b] = slots[b], slots[a]
        for pos, color in zip((a, b), colors):
            slots[pos].pop("color", None)
            if color:
                slots[pos]["color"] = color
        self.save_config()

    # ---- config ----
    def load_config(self):
        self.slots = [{} for _ in range(COLS * ROWS)]
        self.obs_slots = [{} for _ in range(COLS * OBS_ROWS)]
        self.obs_settings = dict(DEFAULT_OBS)
        self.settings = dict(DEFAULT_SETTINGS)
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            return
        for target, key in ((self.slots, "slots"), (self.obs_slots, "obs_slots")):
            for i, s in enumerate(saved.get(key, [])[:len(target)]):
                target[i] = s or {}
        self.obs_settings.update(saved.get("obs", {}))
        self.settings.update(saved.get("settings", {}))

    def save_config(self):
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump({"settings": self.settings, "obs": self.obs_settings,
                       "obs_slots": self.obs_slots, "slots": self.slots}, f, indent=2)

    # ---- UI helpers ----
    def paint(self, btn, i, slot, label):
        if label is None:
            btn.config(text="(empty)", bg=EMPTY_BG, fg=EMPTY_FG, activebackground=EMPTY_ACTIVE,
                       activeforeground=PANEL_TEXT)
            return
        color = slot.get("color")
        if color not in COLORS:
            color = COLOR_NAMES[i % len(COLOR_NAMES)]  # default rainbow by position
        bg, active = COLORS[color]
        btn.config(text=label, bg=bg, fg="#111111", activebackground=active,
                   activeforeground="#000000")

    def refresh(self, i):
        slot = self.slots[i]
        label = None
        if slot.get("path"):
            label = slot.get("name") or os.path.splitext(os.path.basename(slot["path"]))[0]
            device = slot.get("device") or DEFAULT_DEVICE
            if device != DEFAULT_DEVICE:
                label += f"\n→ {device}"
        self.paint(self.buttons[i], i, slot, label)

    def refresh_obs(self, i):
        slot = self.obs_slots[i]
        label = None
        if slot.get("source"):
            icon = OBS_ACTIONS[slot.get("action", "restart")][1]
            label = f"{icon} {slot.get('name') or slot['source']}"
        self.paint(self.obs_buttons[i], i, slot, label)

    def set_obs_status(self, ok, text):
        self.obs_status.config(text=f"● OBS: {text}", fg="#76ff03" if ok else "#ff6e87")

    def place_dialog(self, win):
        """Show a dialog centered over the soundboard (same monitor) and in front of it."""
        win.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - win.winfo_reqwidth()) // 2
        y = self.winfo_rooty() + (self.winfo_height() - win.winfo_reqheight()) // 3
        win.geometry(f"+{x}+{y}")
        win.deiconify()
        win.attributes("-topmost", True)
        win.lift()
        win.focus_force()
        win.grab_set()

    def new_dialog(self, title):
        win = tk.Toplevel(self, bg=BG, padx=14, pady=12)
        win.withdraw()  # stay hidden until it's positioned over the soundboard
        win.title(title)
        win.resizable(False, False)
        win.transient(self)
        return win

    def dialog_button(self, parent, text, command, color=None):
        style = dict(relief="flat", padx=10, font=("Segoe UI", 10, "bold"))
        if color:
            return tk.Button(parent, text=text, command=command, bg=COLORS[color][0], fg="#111111",
                             activebackground=COLORS[color][1], **style)
        return tk.Button(parent, text=text, command=command, bg=EMPTY_ACTIVE, fg="white",
                         activebackground=EMPTY_BG, activeforeground="white", **style)

    def add_color_menu(self, menu, slot, on_pick):
        color_menu = tk.Menu(menu, tearoff=0)
        color_choice = tk.StringVar(value=slot.get("color", ""))
        for name in COLOR_NAMES:
            color_menu.add_radiobutton(label=name, variable=color_choice, value=name,
                                       background=COLORS[name][0], foreground="#111111",
                                       command=lambda n=name: on_pick(n))
        menu.add_cascade(label="Color", menu=color_menu)

    # ---- sound buttons ----
    def show_menu(self, event, i):
        slot = self.slots[i]
        state = "normal" if slot.get("path") else "disabled"
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="Choose audio file…", command=lambda: self.assign_file(i))
        menu.add_command(label="Rename…", command=lambda: self.rename(i), state=state)

        dev_menu = tk.Menu(menu, tearoff=0)
        current = slot.get("device") or DEFAULT_DEVICE
        choice = tk.StringVar(value=current)
        for name in [DEFAULT_DEVICE] + sorted(output_devices()):
            dev_menu.add_radiobutton(label=name, variable=choice, value=name,
                                     command=lambda n=name: self.set_device(i, n))
        menu.add_cascade(label="Audio output", menu=dev_menu)
        menu.add_command(label=f"Volume… ({slot.get('volume', 100)}%)",
                         command=lambda: self.volume_dialog(i), state=state)
        self.add_color_menu(menu, slot, lambda n: self.set_color(i, n))
        menu.entryconfig("Color", state=state)

        menu.add_separator()
        menu.add_command(label="Clear button", command=lambda: self.clear(i), state=state)
        menu.tk_popup(event.x_root, event.y_root)

    def play(self, i):
        slot = self.slots[i]
        if not slot.get("path"):
            self.assign_file(i)
            return
        if not os.path.exists(slot["path"]):
            messagebox.showerror("Soundboard", f"File not found:\n{slot['path']}", parent=self)
            return
        try:
            self.player.play(slot["path"], slot.get("device"), slot.get("volume", 100))
        except Exception as e:
            messagebox.showerror("Soundboard", f"Could not play this sound:\n{e}", parent=self)

    def volume_dialog(self, i):
        slot = self.slots[i]
        win = self.new_dialog("Volume")
        name = self.buttons[i].cget("text").split("\n")[0]
        tk.Label(win, text=name, bg=BG, fg="white",
                 font=("Segoe UI", 11, "bold")).pack(anchor="w")
        tk.Label(win, text="100% = original level. Above 100% boosts quiet files.",
                 bg=BG, fg=PANEL_TEXT).pack(anchor="w", pady=(0, 6))

        level = tk.IntVar(value=slot.get("volume", 100))
        tk.Scale(win, from_=0, to=200, resolution=5, orient="horizontal", length=300,
                 variable=level, label="Volume %", bg=BG, fg="white", troughcolor=EMPTY_BG,
                 highlightthickness=0, activebackground=COLORS["Cyan"][0]).pack(fill="x")

        def test():
            self.player.stop_all()
            try:
                self.player.play(slot["path"], slot.get("device"), level.get())
            except Exception as e:
                messagebox.showerror("Soundboard", f"Could not play this sound:\n{e}", parent=win)

        def done(save):
            self.player.stop_all()
            if save:
                if level.get() == 100:
                    slot.pop("volume", None)
                else:
                    slot["volume"] = level.get()
                self.save_config()
                self.refresh(i)
            win.destroy()

        row = tk.Frame(win, bg=BG)
        row.pack(fill="x", pady=(10, 0))
        self.dialog_button(row, "▶ Test", test, "Cyan").pack(side="left")
        self.dialog_button(row, "Reset", lambda: level.set(100)).pack(side="left", padx=6)
        self.dialog_button(row, "Cancel", lambda: done(False)).pack(side="right")
        self.dialog_button(row, "OK", lambda: done(True), "Lime").pack(side="right", padx=6)
        win.protocol("WM_DELETE_WINDOW", lambda: done(False))
        win.bind("<Return>", lambda e: done(True))
        win.bind("<Escape>", lambda e: done(False))
        self.place_dialog(win)

    def assign_file(self, i):
        start = os.path.dirname(self.slots[i].get("path", "")) or None
        path = filedialog.askopenfilename(parent=self, title="Choose audio file", filetypes=AUDIO_TYPES,
                                          initialdir=start)
        if path:
            self.slots[i]["path"] = os.path.normpath(path)
            self.slots[i].pop("name", None)
            self.save_config()
            self.refresh(i)

    def rename(self, i):
        name = simpledialog.askstring("Rename", "Button label:",
                                      initialvalue=self.buttons[i].cget("text").split("\n")[0],
                                      parent=self)
        if name is not None:
            self.slots[i]["name"] = name.strip()
            self.save_config()
            self.refresh(i)

    def set_device(self, i, name):
        if name == DEFAULT_DEVICE:
            self.slots[i].pop("device", None)
        else:
            self.slots[i]["device"] = name
        self.save_config()
        self.refresh(i)

    def set_color(self, i, name):
        self.slots[i]["color"] = name
        self.save_config()
        self.refresh(i)

    def clear(self, i):
        self.slots[i] = {}
        self.save_config()
        self.refresh(i)

    # ---- OBS buttons ----
    def show_obs_menu(self, event, i):
        slot = self.obs_slots[i]
        state = "normal" if slot.get("source") else "disabled"
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="Choose OBS media source…", command=lambda: self.choose_source(i))

        action_menu = tk.Menu(menu, tearoff=0)
        choice = tk.StringVar(value=slot.get("action", "restart"))
        for key, (label, icon) in OBS_ACTIONS.items():
            action_menu.add_radiobutton(label=f"{icon}  {label}", variable=choice, value=key,
                                        command=lambda k=key: self.update_obs_slot(i, action=k))
        menu.add_cascade(label="Action", menu=action_menu, state=state)
        menu.add_command(label="Rename…", command=lambda: self.rename_obs(i), state=state)
        self.add_color_menu(menu, slot, lambda n: self.update_obs_slot(i, color=n))
        menu.entryconfig("Color", state=state)

        menu.add_separator()
        menu.add_command(label="Clear button", command=lambda: self.clear_obs(i), state=state)
        menu.tk_popup(event.x_root, event.y_root)

    def trigger_obs(self, i):
        slot = self.obs_slots[i]
        if not slot.get("source"):
            self.choose_source(i)
            return
        source, action = slot["source"], slot.get("action", "restart")

        def work():
            try:
                self.obs.trigger(source, action)
                self.after(0, lambda: self.set_obs_status(True, "connected"))
            except Exception as e:
                self.after(0, lambda e=e: self.obs_error(e, f'Could not control "{source}"'))

        threading.Thread(target=work, daemon=True).start()

    def obs_error(self, e, what):
        if isinstance(e, OBSSDKRequestError):
            self.set_obs_status(True, "connected")
        else:
            self.set_obs_status(False, "not connected")
        messagebox.showerror("Soundboard", f"{what}:\n{e}\n\nIs OBS running with its WebSocket "
                             "server on? Check OBS settings… in the top bar.", parent=self)

    def choose_source(self, i):
        self.config(cursor="watch")
        self.update_idletasks()
        try:
            sources = self.obs.media_sources()
            self.set_obs_status(True, "connected")
        except Exception as e:
            self.obs_error(e, "Could not get the source list from OBS")
            return
        finally:
            self.config(cursor="")
        if not sources:
            messagebox.showinfo("Soundboard", "OBS has no media sources yet.", parent=self)
            return

        win = self.new_dialog("OBS media source")
        tk.Label(win, text="Pick the OBS source this button controls:", bg=BG, fg="white",
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(0, 6))
        box = tk.Listbox(win, height=min(12, len(sources)), width=40, bg=EMPTY_BG, fg="white",
                         selectbackground=COLORS["Cyan"][0], selectforeground="#111111",
                         highlightthickness=0, relief="flat", font=("Segoe UI", 11))
        for s in sources:
            box.insert("end", s)
        current = self.obs_slots[i].get("source")
        if current in sources:
            box.selection_set(sources.index(current))
            box.see(sources.index(current))
        box.pack(fill="both")

        def done(save):
            sel = box.curselection()
            if save and sel:
                slot = self.obs_slots[i]
                if slot.get("source") != sources[sel[0]]:
                    slot.pop("name", None)
                slot["source"] = sources[sel[0]]
                self.save_config()
                self.refresh_obs(i)
            win.destroy()

        row = tk.Frame(win, bg=BG)
        row.pack(fill="x", pady=(10, 0))
        self.dialog_button(row, "Cancel", lambda: done(False)).pack(side="right")
        self.dialog_button(row, "OK", lambda: done(True), "Lime").pack(side="right", padx=6)
        box.bind("<Double-Button-1>", lambda e: done(True))
        win.protocol("WM_DELETE_WINDOW", lambda: done(False))
        win.bind("<Return>", lambda e: done(True))
        win.bind("<Escape>", lambda e: done(False))
        self.place_dialog(win)

    def update_obs_slot(self, i, **changes):
        self.obs_slots[i].update(changes)
        self.save_config()
        self.refresh_obs(i)

    def rename_obs(self, i):
        slot = self.obs_slots[i]
        name = simpledialog.askstring("Rename", "Button label:",
                                      initialvalue=slot.get("name") or slot["source"], parent=self)
        if name is not None:
            self.update_obs_slot(i, name=name.strip())

    def clear_obs(self, i):
        self.obs_slots[i] = {}
        self.save_config()
        self.refresh_obs(i)

    def obs_settings_dialog(self):
        win = self.new_dialog("OBS settings")
        tk.Label(win, text="OBS WebSocket server (OBS → Tools → WebSocket Server Settings)",
                 bg=BG, fg=PANEL_TEXT).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        fields = {}
        for r, (key, label, show) in enumerate((("host", "Host", ""), ("port", "Port", ""),
                                                ("password", "Password", "•")), start=1):
            tk.Label(win, text=label, bg=BG, fg="white").grid(row=r, column=0, sticky="w", pady=3)
            var = tk.StringVar(value=str(self.obs_settings.get(key, "")))
            tk.Entry(win, textvariable=var, show=show, width=30, bg=EMPTY_BG, fg="white",
                     insertbackground="white", relief="flat").grid(row=r, column=1, sticky="ew",
                                                                   padx=(8, 0), pady=3)
            fields[key] = var

        def done(save):
            if save:
                try:
                    port = int(fields["port"].get())
                except ValueError:
                    messagebox.showerror("Soundboard", "Port must be a number.", parent=win)
                    return
                self.obs_settings.update(host=fields["host"].get().strip() or "localhost",
                                         port=port, password=fields["password"].get())
                self.obs.disconnect()
                self.set_obs_status(False, "not connected yet")
                self.save_config()
            win.destroy()

        row = tk.Frame(win, bg=BG)
        row.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        self.dialog_button(row, "Cancel", lambda: done(False)).pack(side="right")
        self.dialog_button(row, "Save", lambda: done(True), "Lime").pack(side="right", padx=6)
        win.protocol("WM_DELETE_WINDOW", lambda: done(False))
        win.bind("<Return>", lambda e: done(True))
        win.bind("<Escape>", lambda e: done(False))
        self.place_dialog(win)

    def settings_dialog(self):
        win = self.new_dialog("Settings")
        radio = dict(bg=BG, fg="white", selectcolor=EMPTY_BG, activebackground=BG,
                     activeforeground="white", anchor="w")

        tk.Label(win, text="Buttons fire when the mouse button is…", bg=BG, fg="white",
                 font=("Segoe UI", 11, "bold")).pack(anchor="w")
        trigger = tk.StringVar(value=self.settings["trigger"])
        tk.Radiobutton(win, text="Pressed down: instant (Ctrl+drag to move buttons)",
                       variable=trigger, value="press", **radio).pack(fill="x")
        tk.Radiobutton(win, text="Released: plain drag moves buttons",
                       variable=trigger, value="release", **radio).pack(fill="x")

        tk.Label(win, text="Drag distance", bg=BG, fg="white",
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(12, 0))
        tk.Label(win, text="How far the mouse must move before a click becomes a drag.\n"
                           "Higher = clicks are less likely to be mistaken for drags.",
                 bg=BG, fg=PANEL_TEXT, justify="left").pack(anchor="w")
        distance = tk.IntVar(value=self.settings["drag_distance"])
        tk.Scale(win, from_=5, to=100, resolution=5, orient="horizontal", length=340,
                 variable=distance, label="Pixels", bg=BG, fg="white", troughcolor=EMPTY_BG,
                 highlightthickness=0, activebackground=COLORS["Cyan"][0]).pack(fill="x")

        lock = tk.BooleanVar(value=self.settings["lock_layout"])
        tk.Checkbutton(win, text="Lock layout (turn off dragging completely)", variable=lock,
                       **radio).pack(fill="x", pady=(10, 0))

        def done(save):
            if save:
                self.settings.update(trigger=trigger.get(), drag_distance=distance.get(),
                                     lock_layout=lock.get())
                self.save_config()
                self.update_hint()
            win.destroy()

        row = tk.Frame(win, bg=BG)
        row.pack(fill="x", pady=(12, 0))
        self.dialog_button(row, "Cancel", lambda: done(False)).pack(side="right")
        self.dialog_button(row, "Save", lambda: done(True), "Lime").pack(side="right", padx=6)
        win.protocol("WM_DELETE_WINDOW", lambda: done(False))
        win.bind("<Return>", lambda e: done(True))
        win.bind("<Escape>", lambda e: done(False))
        self.place_dialog(win)


if __name__ == "__main__":
    try:
        # Show our own icon on the taskbar instead of Python's. Soundboard.exe
        # already has its own icon and taskbar identity, so it skips this.
        if not FROZEN:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass
    app = Soundboard()

    def on_close():
        app.player.stop_all()
        app.obs.disconnect()
        app.destroy()

    app.protocol("WM_DELETE_WINDOW", on_close)
    app.mainloop()
