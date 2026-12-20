"""Structured decisions from a local Ollama server, for the academic simulator."""
import json
import os

import httpx


class ModelUnavailable(RuntimeError):
    pass


class OllamaDispatcher:
    def __init__(self, *, transport=None):
        self.model = os.getenv("DISASTER_MODEL", "qwen2.5:7b")
        base = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
        if "://" not in base:
            base = "http://" + base
        self.http = httpx.AsyncClient(base_url=base, timeout=120, transport=transport,
                                      trust_env=False)

    async def close(self):
        await self.http.aclose()

    async def choose(self, task, situation, options):
        """Return an index into this exact offer set, plus a public dispatch note."""
        schema = {"type": "object", "required": ["choice", "reason"],
                  "additionalProperties": False, "properties": {
                      "choice": {"type": "integer", "enum": list(range(len(options)))},
                      "reason": {"type": "string", "minLength": 1, "maxLength": 220}}}
        data = {"task": task, "situation": situation,
                "options": [dict(choice=i, **row) for i, row in enumerate(options)]}
        prompt = ("You are the incident commander in a fictional classroom simulation. "
                  "Select one listed action. Consider urgency, travel, other open calls and "
                  "coverage. Explain the main reason in one short sentence using everyday English. "
                  "Avoid codes and jargon. Respond only with the required JSON.")
        messages = [{"role": "system", "content": prompt},
                    {"role": "user", "content": json.dumps(data, separators=(",", ":"))}]
        for attempt in range(2):
            try:
                response = await self.http.post("/api/chat", json={"model": self.model,
                    "messages": messages, "format": schema, "stream": False,
                    "options": {"temperature": 0.2, "num_predict": 160}})
                response.raise_for_status()
            except httpx.HTTPError as exc:
                raise ModelUnavailable(f"Cannot get a decision from {self.model}. Check Ollama and the installed model.") from exc
            try:
                result = json.loads(response.json()["message"]["content"])
                i, note = result["choice"], result["reason"]
                if type(i) is int and 0 <= i < len(options) and isinstance(note, str) and 0 < len(note.strip()) <= 220:
                    return i, note.strip()
            except (KeyError, TypeError, ValueError):
                pass
            if attempt == 0:
                messages.append({"role": "user", "content": "Return a valid listed integer and a short reason."})
        raise ModelUnavailable("The model returned an invalid dispatch decision twice.")
