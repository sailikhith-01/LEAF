import base64
import io
import requests
from PIL import Image
import mss
from config import OPENROUTER_API_KEY, OPENROUTER_CHAT_URL, VISION_MODEL


def capture_screen_base64(max_width: int = 1280) -> str:
    """Takes a screenshot, resizes for speed, and returns a base64 PNG string."""
    with mss.mss() as sct:
        monitor = sct.monitors[1]  # Primary monitor
        raw = sct.grab(monitor)
        img = Image.frombytes("RGB", raw.size, raw.rgb)

    if img.width > max_width:
        ratio = max_width / img.width
        img = img.resize((max_width, int(img.height * ratio)), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("utf-8")


def read_screen(prompt: str = "Read and summarize what is currently shown on my screen.") -> str:
    if not OPENROUTER_API_KEY:
        return "API key is missing."

    b64_img = capture_screen_base64()
    data_url = f"data:image/png;base64,{b64_img}"

    payload = {
        "model": VISION_MODEL,
        "messages": [
            {
                "role": "system",
                "content": "Respond in plain conversational text without markdown, since your reply will be spoken aloud.",
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            },
        ],
    }

    resp = requests.post(
        url=OPENROUTER_CHAT_URL,
        headers={
            "Authorization": f"Bearer {OPENROUTER_API_KEY}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=25,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"]