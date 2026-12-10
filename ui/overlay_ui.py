import customtkinter as ctk


class JarvisUI(ctk.CTk):
    def __init__(self, on_stop_callback=None):
        super().__init__()
        self.on_stop_callback = on_stop_callback

        ctk.set_appearance_mode("dark")
        self.title("JARVIS Voice Agent")
        self.geometry("460x560")
        self.attributes("-topmost", True)

        self.header = ctk.CTkLabel(
            self, text="J.A.R.V.I.S.", font=ctk.CTkFont(size=24, weight="bold")
        )
        self.header.pack(pady=(16, 4))

        self.status_badge = ctk.CTkLabel(
            self,
            text="● Initializing",
            font=ctk.CTkFont(size=13),
            text_color="#38bdf8",
        )
        self.status_badge.pack(pady=(0, 10))

        self.chat_box = ctk.CTkTextbox(self, width=420, height=380, wrap="word")
        self.chat_box.pack(padx=20, pady=6)
        self.chat_box.configure(state="disabled")

        self.quit_btn = ctk.CTkButton(
            self, text="Exit Agent", fg_color="#dc2626", hover_color="#991b1b", command=self._on_close
        )
        self.quit_btn.pack(pady=12)

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def set_status(self, text: str, color: str = "#38bdf8"):
        self.after(0, lambda: self.status_badge.configure(text=f"● {text}", text_color=color))

    def append_message(self, sender: str, message: str):
        def _write():
            self.chat_box.configure(state="normal")
            self.chat_box.insert("end", f"{sender}: {message}\n\n")
            self.chat_box.see("end")
            self.chat_box.configure(state="disabled")
        self.after(0, _write)

    def _on_close(self):
        if self.on_stop_callback:
            self.on_stop_callback()
        self.destroy()