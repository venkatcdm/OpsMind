"""Recognise greetings and meta questions so they get a friendly reply instead of a search."""

import re

_GREETING = re.compile(
    r"^(hi+|hello+|hey+|hiya|yo|howdy|namaste|good\s+(morning|afternoon|evening|day)|greetings)"
    r"(\s+(there|all|team|opsmind|bot))?[\s!.,:)]*$",
    re.IGNORECASE,
)
_THANKS = re.compile(
    r"^(thanks?|thank\s+you|thx|ty|cheers|great|awesome|nice|cool|perfect|ok(ay)?|got\s+it)"
    r"[\w\s!.,]{0,20}$",
    re.IGNORECASE,
)
_BYE = re.compile(r"^(bye|goodbye|see\s+you|cya|good\s+night)[\s!.]*$", re.IGNORECASE)
_HELP = re.compile(
    r"^(help|\?|what\s+can\s+you\s+do|who\s+are\s+you|what\s+are\s+you|"
    r"how\s+do\s+(i|you)\s+use\s+(this|you)|what\s+do\s+you\s+know|"
    r"what\s+documents?\s+(do\s+you\s+have|are\s+(there|indexed|loaded)))\??[\s!.]*$",
    re.IGNORECASE,
)


# Questions about the assistant's own reasoning: the documents can't answer these, and a small LLM
# asked to will invent an explanation.
_EXPLAIN = re.compile(
    r"\b(how|why)\s+(did|do|does|were|are)\s+you\s+(recogni[sz]e|know|knew|figure|decide|choose|get|assume|"
    r"think|say|pick|find|identify|link|map|connect|understand)"
    r"|\bhow\s+(you|u)\s+(recogni[sz]ed|knew|know|figured|decided|chose|got|assumed|identified|understood)"
    r"|\bwhy\s+(did\s+)?you\s+(say|think|assume|answer|pick|choose)",
    re.IGNORECASE,
)


def classify(message: str) -> str | None:
    text = message.strip()
    if _EXPLAIN.search(text):
        return "explain"
    if _GREETING.match(text):
        return "greeting"
    if _THANKS.match(text):
        return "thanks"
    if _BYE.match(text):
        return "bye"
    if _HELP.match(text):
        return "help"
    return None


def _doc_list(titles: list[str]) -> str:
    if not titles:
        return (
            "No documents are indexed yet — upload some in the **Knowledge base** tab "
            "and I'll answer from them."
        )
    shown = titles[:8]
    more = f"\n- …and {len(titles) - len(shown)} more" if len(titles) > len(shown) else ""
    return "I can answer from these documents:\n" + "\n".join(f"- {t}" for t in shown) + more


def reply(kind: str, titles: list[str]) -> str:
    if kind == "greeting":
        return (
            "Hi! I'm **OpsMind**, an assistant that answers questions from your uploaded documents "
            "and always shows where each answer came from.\n\n"
            f"{_doc_list(titles)}\n\nWhat would you like to know?"
        )
    if kind == "thanks":
        return "You're welcome! Ask me anything else about your documents."
    if kind == "bye":
        return "Goodbye! Come back any time you need something from your documents."
    if kind == "explain":
        return (
            "Here's exactly how I work out who or what a question is about:\n\n"
            "1. **I only know your documents.** Every question becomes a search over the indexed files; "
            "I have no other knowledge of people or topics.\n"
            "2. **Pronouns after an earlier question:** if you say *he*, *she*, *it* or *they* right after "
            "another question, I add that earlier question to the search, so the pronoun points at the same subject.\n"
            "3. **Pronouns with nothing before them** (for example a first message like *where is he working?*): "
            "there's nothing to resolve the pronoun against, so the search simply returns the closest passages. "
            "If they describe one person, such as a resume, I answer about that person and say who I assumed. "
            "If your documents describe several people, ask with a name to be certain.\n"
            "4. **Answers come only from the passages found,** cited as [1], [2]… Open **Sources** under any answer "
            "to see the exact text. If nothing matches well enough, I say so instead of guessing.\n\n"
            f"{_doc_list(titles)}"
        )
    return (
        "Ask me a question in plain English and I'll search your uploaded documents, "
        "pick the most relevant passages, and answer only from them — with sources. "
        "If the documents don't cover it, I'll say so instead of guessing.\n\n"
        f"{_doc_list(titles)}"
    )