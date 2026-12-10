import time
import numpy as np
import sounddevice as sd
from config import SAMPLE_RATE, CLAP_THRESHOLD, CLAP_COOLDOWN_SEC


def wait_for_clap(on_status=None):
    """Blocks until a sharp clap sound is detected, then returns."""
    last_trigger = 0.0
    detected = False

    def callback(indata, frames, time_info, status):
        nonlocal last_trigger, detected
        if status:
            return
        # Measure sudden peak impulse (typical of a clap vs steady talking/fan)
        peak = float(np.max(np.abs(indata)))
        rms = float(np.sqrt(np.mean(np.square(indata))))
        now = time.time()

        # Sharp transient: high peak relative to background RMS
        is_clap = peak > CLAP_THRESHOLD and (rms == 0 or peak / rms > 5.0)
        if is_clap and (now - last_trigger) > CLAP_COOLDOWN_SEC:
            last_trigger = now
            detected = True

    if on_status:
        on_status("Sleeping — clap to wake JARVIS...")

    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, callback=callback):
        while not detected:
            time.sleep(0.05)