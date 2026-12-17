from pathlib import Path

import pytest

from app.rag import smalltalk
from app.rag.llm import build_extractive_answer
from ingest.parse import parse_file


@pytest.mark.parametrize("text", ["Hello", "hi there!", "Good morning", "hey opsmind"])
def test_greetings_are_smalltalk(text):
    assert smalltalk.classify(text) == "greeting"


@pytest.mark.parametrize("text", ["what can you do?", "help", "who are you"])
def test_help_is_smalltalk(text):
    assert smalltalk.classify(text) == "help"


@pytest.mark.parametrize(
    "text", ["hello, why is the pod crashing?", "redis is down", "thanks for the steps on scaling kafka brokers"]
)
def test_real_questions_are_not_smalltalk(text):
    assert smalltalk.classify(text) is None


def test_greeting_lists_documents():
    assert "Pod Exit 137" in smalltalk.reply("greeting", ["Pod Exit 137"])


def test_extractive_answer_picks_relevant_sentences():
    chunks = [{
        "title": "Pod Exit 137",
        "text": "Unrelated intro sentence about the team.\n"
                "Pods restarting with exit code 137 are usually OOMKilled.\n"
                "Raise the memory limit for the pod by 25 percent.",
    }]
    answer = build_extractive_answer("why do pods exit with 137", chunks)
    assert "OOMKilled" in answer
    assert "Unrelated intro" not in answer
    assert answer.startswith("Here's what I found in **Pod Exit 137**")


def test_parse_csv_makes_rows_searchable(tmp_path: Path):
    f = tmp_path / "people.csv"
    f.write_text("name,team\nAsha,Platform\nRavi,Data\n", encoding="utf-8")
    text = parse_file(f)
    assert "name: Asha; team: Platform" in text


def test_unsupported_type_raises(tmp_path: Path):
    f = tmp_path / "archive.zip"
    f.write_bytes(b"PK")
    with pytest.raises(ValueError, match="Unsupported"):
        parse_file(f)