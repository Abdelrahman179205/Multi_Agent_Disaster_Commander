"""The Commander's reasoning layer for the academic simulator.

``OllamaDispatcher``  asks a local LLM (qwen2.5:7b by default).
``RulePlanner``       makes the same decisions with fixed rules, no LLM.
``GuardedPlanner``    uses the LLM, checks its answers, and falls back to rules.

Loop: observe (situation) -> reason and plan (``plan``) -> act (``choose`` for each
booking) -> reflect (``remember``; the outcome is given to the next plan).
Guardrails (``guard_plan``) correct any part of a plan that breaks a hard rule.

The LLM never books anything. It chooses among offers that already passed the
safety and capacity rules, and the agents still have to accept.
"""
import json
import os
import re
from collections import deque
from time import perf_counter

import httpx

PRIORITY = {"critical": 0, "high": 1, "medium": 2, "low": 3}
STEPS = ["send_hazard_crew", "stage_ambulances", "wait_for_scene_clearance", "book_bed_and_route",
         "extract_patient", "transport_patient", "confirm_handover"]
ROLE = ("You are the incident commander in a fictional classroom simulation. "
        "Use only the facts given. Write short, everyday English. Avoid codes and jargon. "
        "Respond only with the required JSON.")


class ModelUnavailable(RuntimeError):
    pass


def pick_model(installed, wanted):
    """Use the wanted model, else the largest installed qwen2.5 chat model, else any chat model."""
    for name in (wanted, wanted + ":latest"):
        if name in installed:
            return name
    chat = [m for m in installed if not any(x in m.lower() for x in ("embed", "bge", "minilm"))]

    def size(name):
        found = re.search(r":(\d+(?:\.\d+)?)b", name.lower())
        return float(found.group(1)) if found else 0
    return max(chat, key=lambda m: (m.startswith("qwen2.5"), size(m), m), default=None)


def guard_plan(plan, facts):
    """Enforce the hard rules on a written plan. Returns the plan and what was corrected.

    The model decides freely inside the rules. A plan that breaks one is corrected
    in that field only, and the correction is shown to the user.
    """
    plan, corrected = dict(plan), []
    urgency = {p["patient"]: PRIORITY[p["priority"]] for p in facts["patients"]}
    order = [p for p in dict.fromkeys(plan["patient_order"]) if p in urgency]
    order += [p for p in urgency if p not in order]
    order.sort(key=urgency.get)                     # stable: keeps the model's order inside a priority
    if order != plan["patient_order"]:
        corrected.append("patient order (most urgent first, each patient once)")
        plan["patient_order"] = order
    crews = [c["unit"] for c in facts["crews"]]
    if crews and plan["crew"] not in crews:
        corrected.append("hazard crew (must be free and trained)")
        plan["crew"] = min(facts["crews"], key=lambda c: c["eta"])["unit"]
    beds = {h["hospital"]: h["free_beds"] for h in facts["hospitals"]}
    if any(beds.values()) and beds.get(plan["backup_hospital"], 0) < 1:
        corrected.append("backup hospital (must have a free bed)")
        plan["backup_hospital"] = min((h for h in facts["hospitals"] if h["free_beds"]),
                                      key=lambda h: (h["eta"] is None, h["eta"]))["hospital"]
    steps = [s for s in (STEPS if crews else STEPS[3:]) if s in plan["steps"]]
    if len(steps) < 3:
        corrected.append("steps (the plan was incomplete)")
        steps = list(STEPS if crews else STEPS[3:])
    plan["steps"] = steps
    return plan, corrected


def clear_text(text):
    """Small models sometimes return a fragment or repeat themselves. Do not show that as a reason."""
    words = re.findall(r"[a-z]{2,}", text.lower())
    return len(set(words)) >= 4 and len(set(words)) * 2 >= len(words)


class RulePlanner:
    """Deterministic decisions. Also the baseline that the LLM is compared with."""

    model = "Backup rules"
    source = "rules"

    async def close(self):
        pass

    async def plan(self, facts):
        crew = min(facts["crews"], key=lambda c: c["eta"])["unit"] if facts["crews"] else ""
        order = [p["patient"] for p in sorted(
            facts["patients"], key=lambda p: (PRIORITY[p["priority"]], p["patient"]))]
        free = [h for h in facts["hospitals"] if h["free_beds"]]
        near = sorted(free, key=lambda h: (h["eta"] is None, h["eta"], h["hospital"]))
        backup = (near[1] if len(near) > 1 else near[0])["hospital"] if near else facts["hospitals"][0]["hospital"]
        return dict(
            assessment=f"{len(order)} people are waiting. {facts['trigger']}",
            reasoning="Clear the hazard first, then help the most urgent patient with the fastest safe team.",
            risks=["The scene may become unsafe again", "The nearest hospital may fill up"],
            crew=crew, stage_ambulances=min(4, len(order)), patient_order=order,
            steps=STEPS if crew else STEPS[3:], backup_hospital=backup,
            if_it_fails="Keep every booking that still works and replace only the broken part.")

    async def choose(self, task, situation, options):
        first = options[0]
        if "total_eta" in first:
            i = min(range(len(options)), key=lambda i: options[i]["total_eta"])
            return i, f"This is the fastest safe team, at {options[i]['total_eta']:g} minutes."
        if "priority" in first:
            i = min(range(len(options)), key=lambda i: PRIORITY[options[i]["priority"]])
            return i, f"This patient has {options[i]['priority']} priority."
        if "priorities" in first:
            i = min(range(len(options)), key=lambda i: (
                min(PRIORITY[p] for p in options[i]["priorities"]), options[i]["eta"]))
            return i, "This incident has the most urgent patient."
        i = min(range(len(options)), key=lambda i: options[i]["eta"])
        return i, f"This crew arrives first, in {options[i]['eta']:g} minutes."


class OllamaDispatcher:
    source = "llm"

    def __init__(self, *, transport=None, model=None):
        self.model = self.wanted = model or os.getenv("DISASTER_MODEL", "qwen2.5:7b")
        base = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
        if "://" not in base:
            base = "http://" + base
        self.http = httpx.AsyncClient(base_url=base, timeout=120, transport=transport,
                                      trust_env=False)
        self.analysis = None
        self.corrected = []

    async def close(self):
        await self.http.aclose()

    async def ready(self):
        """True when Ollama answers and has a chat model. Picks the best installed one."""
        try:
            response = await self.http.get("/api/tags", timeout=3)
            response.raise_for_status()
            found = pick_model([m.get("name", "") for m in response.json().get("models", [])], self.wanted)
        except (httpx.HTTPError, ValueError, AttributeError):
            return False
        if found:
            self.model = found
        return bool(found)

    async def _ask(self, messages, schema, tokens):
        try:
            response = await self.http.post("/api/chat", json={
                "model": self.model, "messages": messages, "format": schema, "stream": False,
                "keep_alive": "30m",
                "options": {"temperature": 0.2, "num_predict": tokens, "num_ctx": 4096}})
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ModelUnavailable(f"Cannot get a decision from {self.model}. Check Ollama and the installed model.") from exc
        try:
            return json.loads(response.json()["message"]["content"])
        except (KeyError, TypeError, ValueError):
            return None

    async def plan(self, facts):
        """Assess and reason first, then write the whole plan in one answer."""
        def text(n):
            return {"type": "string", "minLength": 1, "maxLength": n}
        patients = [p["patient"] for p in facts["patients"]]
        fields = {
            "assessment": text(180), "reasoning": text(240),
            "risks": {"type": "array", "items": text(70), "minItems": 1, "maxItems": 2},
            "crew": {"type": "string", "enum": [c["unit"] for c in facts["crews"]] or [""]},
            "patient_order": {"type": "array", "minItems": len(patients), "maxItems": len(patients),
                              "items": {"type": "string", "enum": patients}},
            "stage_ambulances": {"type": "integer", "enum": [1, 2, 3, 4]},
            "steps": {"type": "array", "items": {"type": "string", "enum": STEPS},
                      "minItems": 3, "maxItems": 7},
            "backup_hospital": {"type": "string", "enum": [h["hospital"] for h in facts["hospitals"]]},
            "if_it_fails": text(140)}
        schema = {"type": "object", "properties": fields, "required": list(fields),
                  "additionalProperties": False}
        messages = [
            {"role": "system", "content": ROLE + (
                " Assess the situation, reason about it, then write the plan. "
                "crew: the team that clears the hazard, usually the one with the lowest eta. "
                "patient_order: critical, high, medium, low. "
                "stage_ambulances: how many wait next to the scene, about one per patient. "
                "steps: the actions in order. "
                "backup_hospital: a near hospital with free beds that is not the nearest one. "
                "Use the facts in changes_so_far and earlier_runs if there are any.")},
            {"role": "user", "content": json.dumps(facts, separators=(",", ":"))}]
        for _ in range(2):
            answer = await self._ask(messages, schema, 520)
            try:
                plan, self.corrected = guard_plan({k: answer[k] for k in fields}, facts)
                return plan
            except (KeyError, TypeError):
                messages.append({"role": "user", "content": "Return every required field, with shorter text."})
        raise ModelUnavailable("The model returned an incomplete plan twice.")

    async def choose(self, task, situation, options):
        """Return an index into this exact offer set, plus a public dispatch note."""
        fields = {"comparison": {"type": "string", "minLength": 1, "maxLength": 180},
                  "choice": {"type": "integer", "enum": list(range(len(options)))},
                  "reason": {"type": "string", "minLength": 1, "maxLength": 160}}
        schema = {"type": "object", "required": list(fields), "additionalProperties": False,
                  "properties": fields}
        data = {"task": task, "situation": situation,
                "options": [dict(choice=i, **row) for i, row in enumerate(options)]}
        messages = [{"role": "system", "content": ROLE + (
                        " Select one listed action. Consider urgency, travel, other open calls and "
                        "coverage. Compare the options first, then choose, then give the main reason "
                        "in one short sentence.")},
                    {"role": "user", "content": json.dumps(data, separators=(",", ":"))}]
        for attempt in range(2):
            result = await self._ask(messages, schema, 220)
            try:
                i, note = result["choice"], result["reason"]
                if type(i) is int and 0 <= i < len(options) and isinstance(note, str) and 0 < len(note.strip()) <= 220:
                    self.analysis = str(result.get("comparison") or "").strip() or None
                    return i, note.strip() if clear_text(note) else "The model chose this option but gave no clear reason."
            except (KeyError, TypeError):
                pass
            if attempt == 0:
                messages.append({"role": "user", "content": "Return a valid listed integer and a short reason."})
        raise ModelUnavailable("The model returned an invalid dispatch decision twice.")


class GuardedPlanner:
    """LLM first, rules as backup, and a short memory of finished runs."""

    def __init__(self, brain=None, backup=None, *, memory=3):
        self.brain = brain or OllamaDispatcher()
        self.backup = backup or RulePlanner()
        self.memory = deque(maxlen=memory)
        self.online = None                 # None until the first check
        self.error = None
        self.last = {}
        self.counts = {"llm": 0, "rules": 0}

    @property
    def model(self):
        return self.brain.model if self.online else self.backup.model

    async def connect(self):
        """Check the LLM again, for example at the start of a run."""
        check = getattr(self.brain, "ready", None)
        self.online = await check() if check else True
        self.error = None if self.online else f"{self.brain.model} is not reachable in Ollama."
        return self.online

    async def _decide(self, name, *args):
        if self.online is None:
            await self.connect()
        started = perf_counter()
        if self.online:
            try:
                result = await getattr(self.brain, name)(*args)
                self.last = dict(source="llm", model=self.brain.model,
                                 seconds=round(perf_counter() - started, 2),
                                 analysis=getattr(self.brain, "analysis", None) if name == "choose" else None,
                                 corrected=list(getattr(self.brain, "corrected", [])) if name == "plan" else [])
                self.counts["llm"] += 1
                return result
            except ModelUnavailable as exc:
                # An invalid answer affects one decision. A lost connection affects all of them.
                self.error = str(exc)
                if str(exc).startswith("Cannot get"):
                    self.online = False
        result = await getattr(self.backup, name)(*args)
        self.last = dict(source="rules", model=self.backup.model, analysis=None, fallback=self.error,
                         seconds=round(perf_counter() - started, 2))
        self.counts["rules"] += 1
        return result

    async def plan(self, facts):
        return await self._decide("plan", {**facts, "earlier_runs": list(self.memory)})

    async def choose(self, task, situation, options):
        if len(options) == 1:                        # nothing to decide, so do not wait for a model
            self.last = dict(source="rules", model=self.backup.model, seconds=0, analysis=None)
            return 0, "It is the only safe option right now."
        return await self._decide("choose", task, situation, options)

    def remember(self, outcome):
        self.memory.append(outcome)

    def status(self):
        return dict(model=self.brain.model, online=bool(self.online), error=self.error,
                    decisions=dict(self.counts), memory=len(self.memory))

    async def close(self):
        await self.brain.close()
