"""The agent's questions to the person: Hermes' `clarify` requests, shown as question cards.

When the model needs something only the person knows ("Which folder?", "Send it now or tonight?"), stock Hermes
sends the client a `clarify` server request: one question, or a batch, each with optional choices. The core turns
every question into a card in the app document (`strip.needs_you`, kind `question`) on the desktop and the phone,
waits for an answer, and replies to Hermes. A question nobody answers in QUESTION_TIMEOUT_S is withdrawn (Hermes
gets no answer and carries on without one); it is never answered for the person.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from typing import Awaitable, Callable, Optional

QUESTION_TIMEOUT_S = 600.0
MAX_OPEN = 10

Notify = Callable[[dict], Awaitable[None]]


class Questions:
    def __init__(self, notify: Optional[Notify] = None, clock=time.time):
        self._notify = notify
        self._clock = clock
        self._open: dict[str, dict] = {}            # id -> {"id", "text", "options", "multi", "at", "future"}

    def rows(self) -> list:
        """For the app document (app_state's `questions` hook): [{id, text, options}]."""
        return [{"id": q["id"], "text": q["text"], "options": list(q["options"]), "multi": q["multi"]}
                for q in self._open.values()]

    async def ask(self, text: str, options=None, multi: bool = False, timeout_s: float = QUESTION_TIMEOUT_S):
        """Wait for the person's answer. -> the answer text, or None when nobody answered in time."""
        if len(self._open) >= MAX_OPEN:
            return None
        qid = uuid.uuid4().hex[:10]
        future = asyncio.get_running_loop().create_future()
        self._open[qid] = {"id": qid, "text": " ".join(str(text or "").split())[:600] or "A question",
                           "options": [str(o)[:120] for o in (options or [])][:8], "multi": bool(multi),
                           "at": self._clock(), "future": future}
        await self._tell({"role": "question", "event": "open", "id": qid})
        try:
            return await asyncio.wait_for(asyncio.shield(future), timeout_s)
        except asyncio.TimeoutError:
            return None
        finally:
            self._open.pop(qid, None)
            await self._tell({"role": "question", "event": "closed", "id": qid})

    def answer(self, qid: str, text: str) -> bool:
        key = qid[2:] if qid.startswith("q:") else qid
        entry = self._open.get(key)
        text = " ".join(str(text or "").split())
        if entry is None or not text:
            return False
        if not entry["future"].done():
            entry["future"].set_result(text[:2000])
        return True

    def withdraw_all(self) -> int:
        n = 0
        for entry in list(self._open.values()):
            if not entry["future"].done():
                entry["future"].set_result(None)
                n += 1
        return n

    async def _tell(self, frame: dict) -> None:
        if self._notify is not None:
            try:
                await self._notify(frame)
            except Exception:  # noqa: BLE001
                pass


async def answer_clarify(questions: Questions, params: dict) -> Optional[dict]:
    """Hermes' `clarify` request -> its result: {"answer"} for one question, {"answers": {qid: text}} for a batch.
    None when nobody answered (the core then tells Hermes it could not ask)."""
    batch = params.get("questions")
    if isinstance(batch, list) and batch:
        answers = {}
        for item in batch:
            if not isinstance(item, dict) or not item.get("qid"):
                continue
            got = await questions.ask(item.get("question") or "", item.get("choices"), bool(item.get("multi_select")))
            if got is None:
                return None
            answers[str(item["qid"])] = got
        return {"answers": answers}
    got = await questions.ask(params.get("question") or "", params.get("choices"), bool(params.get("multi_select")))
    return None if got is None else {"answer": got}
