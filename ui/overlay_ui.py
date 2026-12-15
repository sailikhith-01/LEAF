import math
import queue
import threading
import time
import tkinter as tk
import customtkinter as ctk

from security import sanitize_text

_RING_PALETTE = [
    (0, 210, 255),   # Right: electric cyan (#00d2ff)
    (139, 92, 246),  # Top-right/top: violet (#8b5cf6)
    (255, 78, 205),  # Left/top: magenta (#ff4ecd)
    (255, 123, 84),  # Bottom-left: warm amber/coral (#ff7b54)
    (0, 210, 255),   # Wrap back to electric cyan
]

_STATE_DEFAULTS = {
    "idle": ("STANDBY — Click to Start", "#64748b"),
    "listening": ("LISTENING", "#00d2ff"),
    "thinking": ("THINKING", "#c084fc"),
    "speaking": ("SPEAKING", "#ff4ecd"),
}


def _lerp_rgb(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def _sample_palette(u: float) -> tuple[int, int, int]:
    u = u % 1.0
    segs = len(_RING_PALETTE) - 1
    scaled = u * segs
    idx = int(scaled)
    frac = scaled - idx
    return _lerp_rgb(_RING_PALETTE[idx], _RING_PALETTE[idx + 1], frac)


def _rgb_hex(rgb: tuple[int, int, int], brightness: float = 1.0) -> str:
    b = max(0.0, min(1.5, brightness))
    r = max(0, min(255, int(rgb[0] * b)))
    g = max(0, min(255, int(rgb[1] * b)))
    bl = max(0, min(255, int(rgb[2] * b)))
    return f"#{r:02x}{g:02x}{bl:02x}"


class LeafUI(ctk.CTk):
    def __init__(self, on_start_callback=None, on_stop_callback=None, on_close_callback=None):
        super().__init__()
        self.on_start_callback = on_start_callback
        self.on_stop_callback = on_stop_callback
        self.on_close_callback = on_close_callback

        self._closed = False
        self._confirm_visible = False
        # Taps on the Yes / No buttons (or the Y / N keys) land here; the voice loop reads them.
        self.confirm_queue: queue.Queue[str] = queue.Queue()
        self._running = False
        self._state = "idle"
        self._start_time = time.monotonic()

        ctk.set_appearance_mode("dark")
        self.title("L.E.A.F.")
        self.geometry("420x520")
        self.resizable(True, True)
        self.minsize(360, 440)
        self.configure(fg_color="#000000")
        self.attributes("-topmost", True)

        self.header = ctk.CTkLabel(
            self,
            text="L.E.A.F.",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color="#94a3b8",
            fg_color="#000000",
        )
        self.header.pack(pady=(18, 4))

        # Centered pure-black Canvas for the animated neon orb
        self.canvas_size = 330
        self.cx = self.canvas_size / 2.0
        self.cy = self.canvas_size / 2.0
        self._scale = 1.0
        self.base_radius = 112.0
        self.worker_thread: threading.Thread | None = None

        self.canvas = tk.Canvas(
            self,
            width=self.canvas_size,
            height=self.canvas_size,
            bg="#000000",
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.canvas.pack(pady=(4, 6), fill="both", expand=True)
        self.canvas.bind("<Button-1>", lambda _e: self._on_toggle())
        self.canvas.bind("<Configure>", self._on_canvas_configure)

        self._halo_ids: list[int] = []
        self._ring_outer_ids: list[tuple[int, float]] = []
        self._ring_core_ids: list[tuple[int, float]] = []
        self._dot_specs: list[tuple[int, float, float, float, float, float, float]] = []
        self._build_orb_primitives()

        self.status_label = ctk.CTkLabel(
            self,
            text=_STATE_DEFAULTS["idle"][0],
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=_STATE_DEFAULTS["idle"][1],
            fg_color="#000000",
        )
        self.status_label.pack(pady=(2, 14))

        self.toggle_btn = ctk.CTkButton(
            self,
            text="Start",
            width=168,
            height=42,
            corner_radius=21,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color="#0ea5e9",
            hover_color="#0284c7",
            text_color="#ffffff",
            command=self._on_toggle,
        )
        self.toggle_btn.pack(pady=(0, 18))

        # Yes / No buttons: hidden until LEAF asks a question, so a mis-heard answer can always be fixed by a tap.
        self.confirm_frame = ctk.CTkFrame(self, fg_color="#000000")
        self.yes_btn = ctk.CTkButton(
            self.confirm_frame, text="Yes", width=96, height=36, corner_radius=18,
            font=ctk.CTkFont(size=13, weight="bold"), fg_color="#16a34a", hover_color="#15803d",
            text_color="#ffffff", command=lambda: self._answer_confirmation("yes"),
        )
        self.no_btn = ctk.CTkButton(
            self.confirm_frame, text="No", width=96, height=36, corner_radius=18,
            font=ctk.CTkFont(size=13, weight="bold"), fg_color="#dc2626", hover_color="#991b1b",
            text_color="#ffffff", command=lambda: self._answer_confirmation("no"),
        )
        self.yes_btn.pack(side="left", padx=8)
        self.no_btn.pack(side="left", padx=8)
        self.bind("<KeyPress-y>", lambda _e: self._answer_confirmation("yes", from_key=True))
        self.bind("<KeyPress-n>", lambda _e: self._answer_confirmation("no", from_key=True))

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(30, self._animate)

    def _build_orb_primitives(self) -> None:
        # 1. Soft ambient outer halo rings
        halo_offsets = [(24, "#060a14", 10), (16, "#0c0a20", 8), (9, "#140d2e", 6), (4, "#091e2c", 4)]
        for offset, color, width in halo_offsets:
            r = self.base_radius + offset
            oid = self.canvas.create_oval(
                self.cx - r,
                self.cy - r,
                self.cx + r,
                self.cy + r,
                outline=color,
                width=width,
            )
            self._halo_ids.append(oid)

        # 2. Multi-segment luminous gradient ring (outer bloom + bright inner core)
        num_segments = 72
        for i in range(num_segments):
            u = i / num_segments
            col = _rgb_hex(_sample_palette(u), 0.5)
            outer_id = self.canvas.create_line(0, 0, 0, 0, fill=col, width=7, capstyle=tk.ROUND)
            core_id = self.canvas.create_line(0, 0, 0, 0, fill=col, width=3, capstyle=tk.ROUND)
            self._ring_outer_ids.append((outer_id, u))
            self._ring_core_ids.append((core_id, u))

        # 3. 3D-perspective dot-matrix equalizer grid inside the lower curve of the ring
        rows = 8
        cols = 15
        max_r = self.base_radius - 16.0
        for row_idx in range(rows):
            depth = row_idx / max(1, rows - 1)  # 0 (horizon) -> 1 (front/bottom)
            y_base = self.cy - 6.0 + depth * (max_r - 8.0)
            persp_scale = 0.68 + 0.42 * depth
            dot_r = 1.6 + 1.4 * depth
            for col_idx in range(cols):
                nx = (col_idx - (cols - 1) / 2.0) / ((cols - 1) / 2.0)  # -1 .. +1
                x_base = self.cx + nx * (max_r - 10.0) * persp_scale
                dx = x_base - self.cx
                dy = y_base - self.cy
                if math.hypot(dx, dy) <= max_r:
                    u_color = 0.72 + nx * 0.25  # Magenta/amber left -> cyan right
                    did = self.canvas.create_oval(
                        x_base - dot_r,
                        y_base - dot_r,
                        x_base + dot_r,
                        y_base + dot_r,
                        fill="#1e293b",
                        outline="",
                    )
                    self._dot_specs.append((did, x_base, y_base, dot_r, nx, depth, u_color))
    def _on_canvas_configure(self, event) -> None:
        width = max(1, event.width)
        height = max(1, event.height)
        self._scale = min(width, height) / self.canvas_size
        self.cx = width / 2.0
        self.cy = height / 2.0
        self.base_radius = 112.0 * self._scale
    def _animate(self) -> None:
        if self._closed:
            return
        try:
            t = time.monotonic() - self._start_time
            state = self._state

            if state == "idle":
                breath = 2.0 * self._scale * math.sin(t * 1.4)
                ring_r = self.base_radius + breath
                ring_bright = 0.42 + 0.08 * math.sin(t * 1.4)
                orbit_shift = t * 0.02
                wave_amp = 1.5
                wave_speed = 1.8
                dot_bright_base = 0.28
            elif state == "listening":
                breath = 3.5 * self._scale * math.sin(t * 3.2)
                ring_r = self.base_radius + 2.0 * self._scale + breath
                ring_bright = 0.92 + 0.14 * math.sin(t * 3.2)
                orbit_shift = t * 0.08
                wave_amp = 4.5
                wave_speed = 4.2
                dot_bright_base = 0.62
            elif state == "thinking":
                ring_r = self.base_radius + 1.5 * self._scale * math.sin(t * 4.0)
                ring_bright = 0.75
                orbit_shift = t * 0.65
                wave_amp = 5.5
                wave_speed = 6.0
                dot_bright_base = 0.55
            else:  # speaking
                pulse = self._scale * (
                    4.5 * abs(math.sin(t * 7.5)) + 2.0 * math.sin(t * 13.0)
                )
                ring_r = self.base_radius + 2.5 * self._scale + pulse
                ring_bright = 1.05 + 0.20 * math.sin(t * 8.0)
                orbit_shift = t * 0.16
                wave_amp = 14.0
                wave_speed = 9.5
                dot_bright_base = 0.80

            # Update ambient outer halos subtly with ring_r
            halo_offsets = [24.0, 16.0, 9.0, 4.0]
            halo_widths = [10, 8, 6, 4]
            for oid, offset, width in zip(self._halo_ids, halo_offsets, halo_widths):
                hr = ring_r + offset * self._scale
                self.canvas.coords(oid, self.cx - hr, self.cy - hr, self.cx + hr, self.cy + hr)
                self.canvas.itemconfig(oid, width=max(1, round(width * self._scale)))

            # Update multi-segment gradient ring
            n_seg = len(self._ring_outer_ids)
            step_rad = (2.0 * math.pi) / n_seg
            for i, ((outer_id, u), (core_id, _)) in enumerate(
                zip(self._ring_outer_ids, self._ring_core_ids)
            ):
                a0 = i * step_rad
                a1 = (i + 1.08) * step_rad
                x0 = self.cx + ring_r * math.cos(a0)
                y0 = self.cy - ring_r * math.sin(a0)
                x1 = self.cx + ring_r * math.cos(a1)
                y1 = self.cy - ring_r * math.sin(a1)
                self.canvas.coords(outer_id, x0, y0, x1, y1)
                self.canvas.coords(core_id, x0, y0, x1, y1)
                self.canvas.itemconfig(outer_id, width=max(1, round(7 * self._scale)))
                self.canvas.itemconfig(core_id, width=max(1, round(3 * self._scale)))

                rgb = _sample_palette(u + orbit_shift)
                if state == "thinking":
                    # Travelling orbital shimmer highlight
                    arc_dist = abs(((u - (t * 0.65)) % 1.0) - 0.5)
                    shimmer = 0.55 + 0.75 * max(0.0, 1.0 - arc_dist * 4.5)
                    outer_col = _rgb_hex(rgb, shimmer * 0.55)
                    core_col = _rgb_hex(rgb, min(1.35, shimmer))
                else:
                    outer_col = _rgb_hex(rgb, ring_bright * 0.45)
                    core_col = _rgb_hex(rgb, ring_bright)

                self.canvas.itemconfig(outer_id, fill=outer_col)
                self.canvas.itemconfig(core_id, fill=core_col)

            # Update 3D perspective dot-matrix equalizer
            max_dot_r = ring_r - 14.0 * self._scale
            design_center = self.canvas_size / 2.0
            for did, design_x, design_y, design_dot_r, nx, depth, u_color in self._dot_specs:
                x_base = self.cx + (design_x - design_center) * self._scale
                y_base = self.cy + (design_y - design_center) * self._scale
                dot_r = design_dot_r * self._scale
                harmonic = (
                    math.sin(nx * 4.2 + t * wave_speed + depth * 2.4)
                    + 0.55 * math.cos(nx * 7.5 - t * wave_speed * 1.3)
                ) / 1.55
                lift = max(-0.3, harmonic) * wave_amp * self._scale * (0.45 + 0.55 * depth)
                y_pos = y_base - lift
                # Clamp softly inside the circle curve
                dx = x_base - self.cx
                dy = y_pos - self.cy
                dist = math.hypot(dx, dy)
                if dist > max_dot_r and dist > 0:
                    scale = max_dot_r / dist
                    x_pos = self.cx + dx * scale
                    y_pos = self.cy + dy * scale
                else:
                    x_pos = x_base

                r_now = dot_r * (0.85 + 0.35 * max(0.0, harmonic) if state == "speaking" else 1.0)
                self.canvas.coords(
                    did, x_pos - r_now, y_pos - r_now, x_pos + r_now, y_pos + r_now
                )

                dot_rgb = _sample_palette(u_color + orbit_shift * 0.3)
                brightness = dot_bright_base + 0.40 * max(0.0, harmonic)
                self.canvas.itemconfig(did, fill=_rgb_hex(dot_rgb, brightness))

            self.after(30, self._animate)
        except (tk.TclError, RuntimeError):
            pass

    def _answer_confirmation(self, answer: str, from_key: bool = False) -> None:
        """Yes/No tap. Keys only count while the buttons are showing, so typing elsewhere can't confirm anything."""
        if self._closed or not self._confirm_visible:
            return  # taps and keys only count while a question is actually showing
        self._drain_confirm_queue()  # only the latest tap matters
        self.confirm_queue.put(answer)

    def _drain_confirm_queue(self) -> None:
        while True:
            try:
                self.confirm_queue.get_nowait()
            except queue.Empty:
                return

    def show_confirm_buttons(self) -> None:
        """Thread-safe: show the Yes / No buttons (call from any thread)."""
        if self._closed:
            return

        def _apply():
            if self._closed or self._confirm_visible:
                return
            self._drain_confirm_queue()  # a new question never inherits an old tap
            try:
                self.confirm_frame.pack(pady=(0, 8), before=self.toggle_btn)
                self._confirm_visible = True
            except (tk.TclError, RuntimeError):
                pass

        try:
            self.after(0, _apply)
        except (tk.TclError, RuntimeError):
            pass

    def hide_confirm_buttons(self) -> None:
        """Thread-safe: hide the buttons and drop any unread taps."""
        if self._closed:
            return

        def _apply():
            self._drain_confirm_queue()
            if self._closed or not self._confirm_visible:
                return
            try:
                self.confirm_frame.pack_forget()
                self._confirm_visible = False
            except (tk.TclError, RuntimeError):
                pass

        try:
            self.after(0, _apply)
        except (tk.TclError, RuntimeError):
            pass

    def _sync_toggle_button(self) -> None:
        if self._running:
            self.toggle_btn.configure(
                text="Stop",
                fg_color="#dc2626",
                hover_color="#991b1b",
            )
        else:
            self.toggle_btn.configure(
                text="Start",
                fg_color="#0ea5e9",
                hover_color="#0284c7",
            )

    def _on_toggle(self) -> None:
        if self._closed:
            return
        if not self._running:
            self._running = True
            self._sync_toggle_button()
            self.set_state("listening", "STARTING...")
            if self.on_start_callback:
                self.on_start_callback()
        else:
            self._running = False
            self._sync_toggle_button()
            self.set_state("idle", _STATE_DEFAULTS["idle"][0])
            if self.on_stop_callback:
                try:
                    self.on_stop_callback()
                finally:
                    self._join_worker()
    def _join_worker(self) -> None:
        worker = self.worker_thread
        if worker is not None and worker is not threading.current_thread() and worker.ident is not None:
            worker.join(timeout=0.5)

    def set_running(self, running: bool) -> None:
        if self._closed:
            return

        def _apply():
            if self._closed:
                return
            self._running = bool(running)
            self._sync_toggle_button()
            if not self._running:
                self._state = "idle"
                text, color = _STATE_DEFAULTS["idle"]
                self.status_label.configure(text=text, text_color=color)

        try:
            self.after(0, _apply)
        except (tk.TclError, RuntimeError):
            pass

    def set_state(self, state: str, status_text: str | None = None) -> None:
        if self._closed:
            return
        safe_state = state if state in _STATE_DEFAULTS else "idle"
        default_text, default_color = _STATE_DEFAULTS[safe_state]
        safe_text = sanitize_text(
            status_text if status_text is not None else default_text,
            max_length=64,
        )

        def _apply():
            if self._closed:
                return
            try:
                self._state = safe_state
                self.status_label.configure(text=safe_text, text_color=default_color)
            except (tk.TclError, RuntimeError):
                pass

        try:
            self.after(0, _apply)
        except (tk.TclError, RuntimeError):
            pass

    def set_status(self, text: str, color: str = "#00d2ff") -> None:
        if self._closed:
            return
        safe_text = sanitize_text(str(text), max_length=64)

        def _apply():
            if self._closed:
                return
            try:
                self.status_label.configure(text=safe_text, text_color=color)
            except (tk.TclError, RuntimeError):
                pass

        try:
            self.after(0, _apply)
        except (tk.TclError, RuntimeError):
            pass

    def _on_close(self) -> None:
        self._closed = True
        self._running = False
        try:
            callback = self.on_close_callback or self.on_stop_callback
            if callback:
                callback()
        finally:
            try:
                self._join_worker()
            finally:
                try:
                    self.destroy()
                except (tk.TclError, RuntimeError):
                    pass
