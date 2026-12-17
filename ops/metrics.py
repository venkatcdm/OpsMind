from prometheus_client import Counter, Histogram

REQUEST_LATENCY = Histogram(
    "opsmind_request_latency_seconds",
    "Latency per RAG stage",
    ["stage"],
    buckets=(0.005, 0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10),
)

REQUESTS_TOTAL = Counter("opsmind_requests_total", "HTTP requests", ["endpoint", "status"])

CACHE_HITS = Counter("opsmind_cache_hits_total", "Query cache hits")
CACHE_MISSES = Counter("opsmind_cache_misses_total", "Query cache misses")

RETRIEVAL_SCORE = Histogram("opsmind_retrieval_top_score", "Top retrieval score")
NO_ANSWER = Counter("opsmind_no_answer_total", "Low-confidence refusals")
LLM_FALLBACK = Counter("opsmind_llm_fallback_total", "Non-HF answers", ["reason"])

FEEDBACK = Counter("opsmind_feedback_total", "User feedback", ["vote"])
INGEST_DOCS = Counter("opsmind_ingest_docs_total", "Ingest outcomes", ["source", "status"])