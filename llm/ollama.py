
import json
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError

from llm.base import LLMClient


class OllamaClient(LLMClient):
    def __init__(self, model="qwen2.5:3b"):
        self.model = model
        self.api_url = "http://localhost:11434/api/chat"

    def generate(self, messages: list) -> str:
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {
                "num_ctx": 8192,
                "temperature": 0.5
            }
        }

        request = Request(
            self.api_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST"
        )

        try:
            with urlopen(request, timeout=120) as response:
                result = json.loads(response.read().decode("utf-8"))
                return result.get("message", {}).get("content", "").strip()

        except (URLError, HTTPError, TimeoutError) as error:
            raise RuntimeError(
                f"Could not connect to Ollama: {error}"
            ) from error
