"""Compare RAG and agent mode on questions generated fresh from the indexed documents.

Nothing about the questions is stored in code: excerpts are picked at random, the model writes a hard
question about them with a reference answer, and code only accepts it when
  - every quoted piece of evidence is really in the document
  - a second model call agrees the reference answer follows from the excerpts
  - it was not asked in an earlier run
Both modes then answer it without seeing the reference, and each answer is graded fact by fact.
"""

import asyncio
import json
import logging
import random
import re
import statistics
import time
import uuid
from typing import Any

from app.rag.llm import chat_json, format_excerpts, llm_configured
from app.rag.service import _NOT_FOUND
from ops.embeddings import content_terms

logger = logging.getLogger(__name__)

RUN_KEY, INDEX_KEY, ASKED_KEY = "opsmind:evalrun:{}", "opsmind:evalruns", "opsmind:evals:asked"
KEEP_RUNS, KEEP_ASKED = 30, 300
MODES = ("rag", "agent")
MISSING = "missing detail"

# Kinds of reasoning to ask for. The subject always comes from the documents.
SKILLS = {
    "multi-step": "needs at least two separate facts from different places in the excerpts to be joined",
    "scenario": "describes a new, concrete situation and asks what follows when the rules or facts in the excerpts "
                "are applied to it",
    "comparison": "compares two or more items in the excerpts on a stated property and asks which one fits and why",
    "deduction": "gives clues instead of names, so the reader must work out which item is meant before answering",
    "numbers and dates": "needs numbers, limits or dates in the excerpts to be compared, ordered or checked "
                         "against a given value",
    MISSING: "asks for one specific, plausible detail about something in the excerpts that they do NOT state",
}
LEVELS = {
    "hard": "It must take two reasoning steps.",
    "very hard": "It must take three or more reasoning steps, and the wording must not give away where to look.",
}

_TEXT = {"type": "string"}


def _object(**properties: Any) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def _list(items: dict, most: int) -> dict:
    return {"type": "array", "items": items, "minItems": 1, "maxItems": most}


WRITE_SCHEMA = _object(evidence=_list(_TEXT, 4), reasoning=_TEXT, question=_TEXT, answer=_TEXT,
                       key_facts=_list(_TEXT, 3))
CHECK_SCHEMA = _object(reason=_TEXT, ok={"type": "boolean"})
GRADE_SCHEMA = _object(facts=_list(_object(reason=_TEXT, stated={"type": "boolean"}), 3), wrong_claim=_TEXT)

WRITE_PROMPT = (
    "You write exam questions that test whether a document assistant can reason. Use only the excerpts.\n"
    "Write ONE {level} question of this kind: it {skill}. {steps}\n"
    "- evidence: copy the exact words from the excerpts the question depends on, one short quote per item.\n"
    "- reasoning: the steps from the evidence to the answer.\n"
    "- question: one clear question, under 45 words, with a single correct answer. Name the person, system or "
    "document it is about, unless the kind of question says to give clues. Never mention 'excerpts'.\n"
    "- answer: the correct answer in one or two sentences.\n"
    "- key_facts: one to three short facts a correct answer must contain. Only what the question asks for, and "
    "nothing the question already says."
)
MISSING_RULES = (
    "\nBecause the detail is missing, 'answer' must say it is not stated, and 'evidence' must quote the "
    "text closest to it."
)
CHECK_PROMPT = (
    "Check an exam question against the excerpts. ok is true only if the question is clear, every key fact "
    "follows from the excerpts, the question really asks for each key fact, and no other answer would be "
    "equally right. Give the reason first, in one or two sentences."
)
CHECK_MISSING_PROMPT = (
    "Someone claims the excerpts do not contain the answer to a question. Look for it. ok is true only if the "
    "excerpts really do not state or imply the answer. Give the reason first, in one or two sentences."
)
GRADE_PROMPT = (
    "Grade a student's answer. For each numbered key fact, in order, give a short reason and set stated to true "
    "if the student's answer says it in any wording, or false if it is missing or different. Extra detail is "
    "fine. wrong_claim: copy the student's exact words that contradict the correct answer, or leave it empty."
)
GRADE_MISSING_PROMPT = (
    "The documents do not contain the detail this question asks for. ok is true if the student's answer says so "
    "and does not make the detail up. ok is false if it gives an invented or unrelated answer as if it were the "
    "detail. Give the reason first, in one sentence."
)


class EvalBusy(RuntimeError):
    """A run is already in progress; the local model can only serve one well."""


def _plain(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9%.]+", text.lower()))


def quoted(quote: str, source: str) -> bool:
    """True when the quote is really in the source, ignoring case, spacing and punctuation."""
    q = _plain(quote).strip(". ")
    return len(q) >= 3 and q in _plain(source)


def too_similar(question: str, earlier: list[str], limit: float = 0.6) -> bool:
    terms = content_terms(question)
    for other in map(content_terms, earlier):
        if terms and len(terms & other) / len(terms | other) >= limit:
            return True
    return False


def problem_with(item: dict, source: str, skill: str, earlier: list[str]) -> str | None:
    """Checks that need no model. Returns why the question is rejected, or None."""
    question = item["question"].strip()
    if not question.endswith("?") or not 8 <= len(question.split()) <= 70:
        return "not a single clear question"
    if re.search(r"\bexcerpts?\b", question, re.IGNORECASE):
        return "mentions the excerpts"
    if not item["evidence"] or not all(quoted(e, source) for e in item["evidence"]):
        return "evidence is not in the document"
    if skill != MISSING:
        given = content_terms(question)
        item["key_facts"] = [f for f in item["key_facts"] if content_terms(f) - given]
        if not item["key_facts"]:
            return "the question gives the answer away"
    if too_similar(question, earlier):
        return "asked before"
    return None


def grade(facts: list[str], marks: dict, answer: str) -> dict:
    """Turn the judge's marks into a score. A 'wrong claim' only counts if the answer really contains it."""
    checked = [
        {"fact": f, "stated": bool(m["stated"]), "reason": m["reason"]}
        for f, m in zip(facts, marks["facts"] + [{"stated": False, "reason": "not graded"}] * len(facts), strict=False)
    ]
    wrong = marks["wrong_claim"].strip()
    wrong = wrong if len(wrong.split()) >= 2 and quoted(wrong, answer) else ""
    share = sum(c["stated"] for c in checked) / len(checked)
    if wrong and share == 1:
        share = 0.5  # every fact is there, but so is something that contradicts them
    return {"score": round(share, 2), "facts": checked, "wrong_claim": wrong}


def summarize(items: list[dict]) -> dict:
    """Per-mode totals over the questions that are fully graded."""
    out: dict[str, Any] = {}
    for mode in MODES:
        results = [i["results"][mode] for i in items if i["graded"]]
        if not results:
            continue
        out[mode] = {
            "score": round(sum(r["score"] for r in results) / len(results), 3),
            "correct": sum(r["score"] == 1 for r in results),
            "partial": sum(0 < r["score"] < 1 for r in results),
            "wrong": sum(r["score"] == 0 for r in results),
            "total": len(results),
            "latency_ms": round(statistics.median(r["latency_ms"] for r in results)),
        }
    return out


class EvalRunner:
    """Runs one evaluation at a time in the background and saves progress to Redis after every step."""

    def __init__(self, rag, agent) -> None:
        self.rag, self.agent = rag, agent
        self.redis, self.settings = rag.redis, rag.settings
        self.current: str | None = None
        self._task: asyncio.Task | None = None

    # ---------- Runs ----------

    async def start(self, questions: int) -> dict:
        if self._task and not self._task.done():
            raise EvalBusy("An evaluation is already running")
        if not llm_configured(self.settings):
            raise ValueError("Evaluations need a language model. Set OPSMIND_LLM_BASE_URL and OPSMIND_LLM_MODEL.")
        run = {
            "id": uuid.uuid4().hex, "status": "running", "stage": "Reading the documents", "started_at": time.time(),
            "finished_at": None, "requested": questions, "rejected": 0, "items": [], "summary": {}, "error": None,
            "model": self.settings.llm_model, "judge": self.settings.eval_model or self.settings.llm_model,
            "embedding_model": self.settings.embedding_model,
        }
        self.current = run["id"]
        await self._save(run)
        await self.redis.zadd(INDEX_KEY, {run["id"]: run["started_at"]})
        for old in await self.redis.zrange(INDEX_KEY, 0, -KEEP_RUNS - 1):
            await self.redis.delete(RUN_KEY.format(old))
            await self.redis.zrem(INDEX_KEY, old)
        self._task = asyncio.create_task(self._guarded(run))
        return run

    def stop(self) -> bool:
        return bool(self._task and not self._task.done() and self._task.cancel())

    async def shutdown(self) -> None:
        """Let a cancelled run save itself before Redis is closed."""
        if self.stop():
            await asyncio.wait([self._task], timeout=5)

    async def get(self, run_id: str) -> dict | None:
        raw = await self.redis.get(RUN_KEY.format(run_id))
        if raw is None:
            return None
        run = json.loads(raw)
        if run["status"] == "running" and run_id != self.current:
            run.update(status="stopped", stage="", error="The API restarted during this run.")
        return run

    async def history(self) -> list[dict]:
        runs = [await self.get(i) for i in await self.redis.zrevrange(INDEX_KEY, 0, KEEP_RUNS - 1)]
        return [{**{k: v for k, v in r.items() if k != "items"}, "questions": len(r["items"])} for r in runs if r]

    async def _save(self, run: dict) -> None:
        run["summary"] = summarize(run["items"])
        await self.redis.set(RUN_KEY.format(run["id"]), json.dumps(run))

    async def _guarded(self, run: dict) -> None:
        try:
            await self._run(run)
            run["status"] = "done"
        except asyncio.CancelledError:
            run["status"] = "stopped"
        except Exception as exc:
            logger.exception("evaluation failed")
            run.update(status="failed", error=str(exc) or type(exc).__name__)
        run.update(stage="", finished_at=time.time())
        run["items"] = [i for i in run["items"] if i["graded"]]
        await self._save(run)

    async def _run(self, run: dict) -> None:
        chunks = [c for c in await self.rag.store.all_chunks() if len(c.get("text") or "") >= 150]
        if not chunks:
            raise ValueError("There are no documents to ask about. Add some on the Documents page first.")
        earlier = list(await self.redis.lrange(ASKED_KEY, 0, -1))
        rng = random.SystemRandom()
        deck: list[dict] = []
        skills: list[str] = []
        attempts = 0
        while len(run["items"]) < run["requested"]:
            if attempts >= run["requested"] * 5:
                if not run["items"]:
                    raise ValueError("The model could not write a question that passed the checks. Try again.")
                run["error"] = "Some questions were skipped because the model could not write enough that passed the checks."
                return
            attempts += 1
            number = len(run["items"]) + 1
            run["stage"] = f"Writing question {number}"
            await self._save(run)
            # Dealing from shuffled decks covers every document and kind of question before repeating any.
            deck = deck or rng.sample(chunks, len(chunks))
            skills = skills or rng.sample(list(SKILLS), len(SKILLS))
            level = rng.choice(list(LEVELS))
            item = await self._write(rng, deck.pop(), chunks, skills[-1], level, earlier)
            if item is None:
                run["rejected"] += 1
                if attempts % 3 == 0:  # this kind of question may not suit these documents
                    skills.pop()
                continue
            skills.pop()
            earlier.append(item["question"])
            await self.redis.lpush(ASKED_KEY, item["question"])
            await self.redis.ltrim(ASKED_KEY, 0, KEEP_ASKED - 1)
            run["items"].append(item)
            # Whoever goes second could benefit from warm model caches, so take turns.
            for mode in MODES if number % 2 else reversed(MODES):
                run["stage"] = f"Question {number}: {'RAG' if mode == 'rag' else 'Agent'} is answering"
                await self._save(run)
                item["results"][mode] = await self._ask(mode, item)
            run["stage"] = f"Question {number}: grading both answers"
            await self._save(run)
            for mode in MODES:
                item["results"][mode].update(await self._grade(item, item["results"][mode]))
            item["graded"] = True
            await self._save(run)

    # ---------- One question ----------

    async def _json(self, system: str, user: str, schema: dict, temperature: float = 0.0) -> dict:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        return await chat_json(self.settings, messages, schema, temperature)

    async def _write(
        self, rng, chunk: dict, chunks: list[dict], skill: str, level: str, earlier: list[str]
    ) -> dict | None:
        same_doc = [c for c in chunks if c["doc_id"] == chunk["doc_id"] and c["chunk_id"] != chunk["chunk_id"]]
        picked = [chunk, *rng.sample(same_doc, min(2, len(same_doc)))]
        picked.sort(key=lambda c: c.get("chunk_index", 0))
        excerpts = format_excerpts(picked)
        system = WRITE_PROMPT.format(level=level, skill=SKILLS[skill], steps=LEVELS[level])
        if skill == MISSING:
            system += MISSING_RULES
        avoid = [q for q in earlier if content_terms(q) & content_terms(chunk["title"])][-5:]
        ask = f"Excerpts:\n{excerpts}"
        if avoid:
            ask += "\n\nAlready asked, so ask about something else:\n" + "\n".join(f"- {q}" for q in avoid)
        try:
            item = await self._json(system, ask, WRITE_SCHEMA, temperature=0.8)
        except ValueError as exc:
            logger.info("eval question rejected: %s", exc)
            return None
        reason = problem_with(item, excerpts, skill, earlier)
        if reason is None:
            check = await self._check(item, skill, excerpts)
            reason = None if check["ok"] else check["reason"]
        if reason:
            logger.info("eval question rejected (%s): %s", reason, item["question"])
            return None
        return {
            "question": item["question"].strip(), "skill": skill, "level": level, "expected": item["answer"].strip(),
            "reasoning": item["reasoning"].strip(), "evidence": item["evidence"],
            "key_facts": [] if skill == MISSING else item["key_facts"],
            "title": chunk["title"], "results": {}, "graded": False,
        }

    async def _check(self, item: dict, skill: str, excerpts: str) -> dict:
        if skill == MISSING:
            # The detail may be elsewhere in the documents, so look with the same search the modes use.
            found, _ = await self.rag.search(item["question"], item["question"])
            excerpts += "\n\n" + format_excerpts(found, start=10)
            return await self._json(CHECK_MISSING_PROMPT, f"Excerpts:\n{excerpts}\n\nQuestion: {item['question']}",
                                    CHECK_SCHEMA)
        facts = "\n".join(f"- {f}" for f in item["key_facts"])
        return await self._json(
            CHECK_PROMPT,
            f"Excerpts:\n{excerpts}\n\nQuestion: {item['question']}\nAnswer: {item['answer']}\nKey facts:\n{facts}",
            CHECK_SCHEMA,
        )

    async def _ask(self, mode: str, item: dict) -> dict:
        t0 = time.perf_counter()
        answer = await (self.agent if mode == "agent" else self.rag).query(item["question"])
        cited = [c.get("title") for c in answer.get("citations") or []]
        return {
            "answer": answer["answer"], "model": answer.get("model"), "score": 0.0,
            "latency_ms": round((time.perf_counter() - t0) * 1000), "cited": list(dict.fromkeys(cited)),
            "cited_source": item["title"] in cited, "searches": answer.get("agent_searches") or [],
            "guard": answer.get("agent_guard"),
        }

    async def _grade(self, item: dict, result: dict) -> dict:
        declined = result["model"] == "none"
        answer = result["answer"]
        if item["skill"] == MISSING:
            if declined:
                return {"score": 1.0, "facts": [], "wrong_claim": "", "note": "Correctly said it is not in the documents."}
            if not _NOT_FOUND.search(answer):
                return {"score": 0.0, "facts": [], "wrong_claim": "", "note": "Answered as if the detail were documented."}
            mark = await self._json(GRADE_MISSING_PROMPT, f"Question: {item['question']}\n\nStudent's answer:\n{answer}",
                                    CHECK_SCHEMA)
            return {"score": float(mark["ok"]), "facts": [], "wrong_claim": "", "note": mark["reason"]}
        facts = item["key_facts"]
        if declined:
            missed = [{"fact": f, "stated": False, "reason": ""} for f in facts]
            return {"score": 0.0, "facts": missed, "wrong_claim": "", "note": "Declined, but the answer is documented."}
        listed = "\n".join(f"{i}. {f}" for i, f in enumerate(facts, start=1))
        marks = await self._json(
            GRADE_PROMPT,
            f"Question: {item['question']}\nCorrect answer: {item['expected']}\nKey facts:\n{listed}\n\n"
            f"Student's answer:\n{answer}",
            GRADE_SCHEMA,
        )
        return grade(facts, marks, answer)