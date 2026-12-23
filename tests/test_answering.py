from app.rag.llm import cited_indices
from app.rag.service import _citations, _search_text

HISTORY = [
    {"role": "user", "content": "Who is Venkat Chidambaram?"},
    {"role": "assistant", "content": "An AIOps Engineer [1]."},
]
CHUNKS = [
    {"title": "Resume", "text": "AIOps Engineer at ManpowerGroup", "vector_score": 0.7},
    {"title": "Runbook", "text": "Redis steps", "vector_score": 0.5},
]


def test_follow_up_with_pronoun_uses_previous_question():
    assert _search_text("where is he working?", HISTORY).startswith("Who is Venkat Chidambaram?")


def test_standalone_question_is_searched_alone():
    assert _search_text("What is the capital of France?", HISTORY) == "What is the capital of France?"


def test_pronoun_with_a_named_subject_is_standalone():
    question = "What projects has Venkat built and how accurate were they?"
    assert _search_text(question, HISTORY) == question


def test_questions_about_the_assistant_get_a_built_in_explanation():
    from app.rag.smalltalk import classify

    assert classify('at starting how you recognized "he" as "venkat"?') == "explain"
    assert classify("why did you say he works at ManpowerGroup?") == "explain"
    assert classify("How do you decide which document to use?") == "explain"
    assert classify("How does Venkat use GitHub Actions?") is None
    assert classify("where did he work before?") is None


def test_unresolved_pronoun_states_the_assumption():
    from app.rag.service import _assumption_note

    assert "Resume" in _assumption_note("where is he working?", None, CHUNKS)
    assert _assumption_note("where is Venkat working?", None, CHUNKS) == ""
    assert _assumption_note("where is he working?", HISTORY, CHUNKS) == ""


def test_first_question_has_no_history():
    assert _search_text("where is he working?", []) == "where is he working?"


def test_cited_indices_in_order_and_in_range():
    assert cited_indices("A [2] then [1] and [2] again, not [9]", 3) == [2, 1]


def test_citations_follow_the_answer():
    assert [c["title"] for c in _citations(CHUNKS, "He works at ManpowerGroup [1].")] == ["Resume"]


def test_uncited_answer_falls_back_to_best_chunk():
    assert [c["title"] for c in _citations(CHUNKS, "He works at ManpowerGroup.")] == ["Resume"]


def test_not_found_answer_cites_nothing():
    assert _citations(CHUNKS, "There is no information provided about the capital of France.") == []