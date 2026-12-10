import json
import requests
from config import OPENROUTER_API_KEY, OPENROUTER_CHAT_URL, CHAT_MODEL
from tools.pc_actions import (
    open_app,
    web_search,
    get_time_now,
    get_wiki_summary,
    tell_joke,
    list_desktop_files,
)
from vision.screen_reader import read_screen


class JarvisAgent:
    def __init__(self):
        self.history = [
            {
                "role": "system",
                "content": (
                    "You are JARVIS, a helpful personal desktop voice assistant. "
                    "Always reply in plain, natural conversational text with NO markdown, "
                    "bullet points, or asterisks so it sounds natural when read aloud. "
                    "When a user asks to open an app, search web/YouTube, check time, "
                    "read the screen, check desktop files, tell a joke, or look up Wikipedia, "
                    "respond ONLY with a JSON tool call in this exact format:\n"
                    '{"tool": "tool_name", "arg": "argument_or_empty"}\n'
                    "Available tools: open_app, search_google, search_youtube, "
                    "get_time, read_screen, wikipedia, joke, list_desktop."
                ),
            }
        ]

    def _execute_tool(self, tool_name: str, arg: str) -> str:
        if tool_name == "open_app":
            return open_app(arg)
        if tool_name == "search_google":
            return web_search(arg, "google")
        if tool_name == "search_youtube":
            return web_search(arg, "youtube")
        if tool_name == "get_time":
            return f"The time is {get_time_now()}."
        if tool_name == "read_screen":
            return read_screen(arg or "Read and summarize what is on my screen.")
        if tool_name == "wikipedia":
            return get_wiki_summary(arg)
        if tool_name == "joke":
            return tell_joke()
        if tool_name == "list_desktop":
            return list_desktop_files()
        return "I didn't recognize that tool."

    def ask(self, user_text: str) -> str:
        if not OPENROUTER_API_KEY:
            return "There is an issue with your API key, boss."

        self.history.append({"role": "user", "content": user_text})
        # Keep system prompt + last 10 turns to stay fast and cheap
        trimmed_messages = [self.history[0]] + self.history[-10:]

        try:
            resp = requests.post(
                url=OPENROUTER_CHAT_URL,
                headers={
                    "Authorization": f"Bearer {OPENROUTER_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={"model": "meta/muse-ember-1.1:free", "messages": trimmed_messages},
                timeout=20,
            )
            resp.raise_for_status()
            reply = resp.json()["choices"][0]["message"]["content"].strip()

            # Check if the model requested a tool call
            if reply.startswith("{") and reply.endswith("}"):
                data = json.loads(reply)
                tool_result = self._execute_tool(data.get("tool", ""), data.get("arg", ""))
                self.history.append({"role": "assistant", "content": tool_result})
                return tool_result

            self.history.append({"role": "assistant", "content": reply})
            return reply
        except Exception as e:
            return f"Sorry boss, I ran into an error: {e}"