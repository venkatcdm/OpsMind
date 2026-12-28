"""Golden-set evaluation against a running OpsMind API.

Checks per case:
  cite       the expected document is among the citations (and must_contain terms appear)
  smalltalk  the bot replied conversationally instead of searching
  refuse     the bot declined and cited nothing (no hallucinated answer)

Writes evals/report*.md and .json (one pair per case set and mode), and exits non-zero when the
pass rate is below --min-pass so CI can gate on answer quality.
"""

import argparse
import asyncio
import json
import statistics
import time
from collections import defaultdict
from pathlib import Path

import httpx

from app.config import get_settings
from app.rag.service import _NOT_FOUND

EVALS_DIR = Path(__file__).parent
GOLDEN = EVALS_DIR / "golden.json"


def check(case: dict, body: dict) -> tuple[bool, str]:
    model = body.get("model")
    urls = [c.get("url", "") for c in body.get("citations") or []]
    answer = (body.get("answer") or "").lower()
    expect = case["expect"]
    if expect == "cite":
        if not any(u.endswith(case["source"]) for u in urls):
            return False, f"expected {case['source']}, cited {urls or 'nothing'} (model={model})"
        missing = [t for t in case.get("must_contain", []) if t.lower() not in answer]
        missing += [
            " | ".join(group) for group in case.get("must_contain_any", [])
            if not any(t.lower() in answer for t in group)
        ]
        if missing:
            return False, f"right source but answer is missing {missing}"
        invented = [t for t in case.get("must_not_contain", []) if t.lower() in answer]
        if invented:
            return False, f"answer states things the document does not say: {invented}"
        return True, f"cited {case['source']}"
    agent = str(model).startswith("agent:")
    if expect == "smalltalk":
        ok = model == "smalltalk" or (agent and not body.get("agent_searches"))
        return ok, f"model={model}, searches={body.get('agent_searches')}"
    if expect == "refuse":
        # An agent reply with no sources only counts if it actually declines; it may have answered from memory.
        ok = not urls and (model == "none" or (agent and bool(_NOT_FOUND.search(answer))))
        return ok, "refused" if ok else f"answered anyway (model={model}, cited {urls})"
    return False, f"unknown expectation {expect!r}"


def _headers() -> dict:
    api_key = get_settings().api_key
    return {"X-API-Key": api_key} if api_key else {}


async def unindexed_sources(base_url: str, cases: list[dict]) -> set[str]:
    """Uploaded documents a case set depends on that are not in the index (seed docs always are)."""
    needed = {c["source"] for c in cases if c.get("requires_upload")}
    if not needed:
        return set()
    async with httpx.AsyncClient(base_url=base_url, timeout=30.0, headers=_headers()) as client:
        response = await client.get("/documents")
        response.raise_for_status()
        urls = [d.get("url", "") for d in response.json().get("documents", [])]
    return {s for s in needed if not any(u.endswith(s) for u in urls)}


async def run_cases(base_url: str, cases: list[dict], mode: str) -> list[dict]:
    results = []
    async with httpx.AsyncClient(base_url=base_url, timeout=300.0, headers=_headers()) as client:
        (await client.post("/ingest/seed")).raise_for_status()
        for case in cases:
            t0 = time.perf_counter()
            response = await client.post("/query", json={"question": case["question"], "mode": mode})
            latency_ms = (time.perf_counter() - t0) * 1000
            response.raise_for_status()
            body = response.json()
            ok, detail = check(case, body)
            results.append({
                "id": case["id"],
                "category": case["category"],
                "question": case["question"],
                "passed": ok,
                "detail": detail,
                "answer": body.get("answer"),
                "model": body.get("model"),
                "cache_hit": body.get("cache_hit"),
                "agent_searches": body.get("agent_searches"),
                "agent_guard": body.get("agent_guard"),
                "latency_ms": round(latency_ms, 1),
            })
    return results


def summarize(results: list[dict]) -> dict:
    by_cat: dict[str, list[dict]] = defaultdict(list)
    for r in results:
        by_cat[r["category"]].append(r)
    latencies = sorted(r["latency_ms"] for r in results)
    return {
        "total": len(results),
        "passed": sum(r["passed"] for r in results),
        "pass_rate": sum(r["passed"] for r in results) / len(results),
        "categories": {
            cat: {"passed": sum(r["passed"] for r in rs), "total": len(rs)}
            for cat, rs in by_cat.items()
        },
        "latency_ms": {
            "p50": round(statistics.median(latencies), 1),
            "p95": round(latencies[max(0, round(0.95 * len(latencies)) - 1)], 1),
        },
    }


def write_report(summary: dict, results: list[dict], name: str, mode: str) -> None:
    headline = (
        f"**{summary['passed']}/{summary['total']} passed ({summary['pass_rate']:.0%})** — "
        f"latency p50 {summary['latency_ms']['p50']} ms, p95 {summary['latency_ms']['p95']} ms"
    )
    lines = [
        f"# OpsMind eval report ({mode} mode)",
        "",
        headline,
        "",
        "| Category | What it checks | Passed |",
        "|---|---|---|",
    ]
    meaning = {
        "retrieval": "Cites the right document and the answer has the key fact",
        "paraphrase": "Same, but worded differently from the document",
        "smalltalk": "Greetings and help get a friendly reply, not a search",
        "refusal": "Off-topic questions are declined, nothing is made up",
        "cross-section": "Joins facts from different sections of one document",
        "multi-hop": "Compares several items without filling in missing results",
        "temporal": "Orders dates and stages correctly",
        "integration": "Connects responsibilities and separates stated from inferred",
        "hallucination": "Says plainly what the document does not contain",
    }
    for cat, s in summary["categories"].items():
        lines.append(f"| {cat} | {meaning.get(cat, '')} | {s['passed']}/{s['total']} |")
    lines += ["", "| Result | Case | Question | Detail | ms |", "|---|---|---|---|---|"]
    for r in results:
        mark = "PASS" if r["passed"] else "FAIL"
        lines.append(
            f"| {mark} | {r['id']} | {r['question']} | {r['detail']} | {r['latency_ms']} |"
        )
    report = "\n".join(lines) + "\n"
    (EVALS_DIR / f"{name}.md").write_text(report, encoding="utf-8")
    (EVALS_DIR / f"{name}.json").write_text(
        json.dumps({"summary": summary, "results": results}, indent=2), encoding="utf-8"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--min-pass", type=float, default=0.9, help="fail below this pass rate")
    parser.add_argument("--mode", choices=["rag", "agent"], default="rag", help="answer mode to evaluate")
    parser.add_argument("--golden", type=Path, default=GOLDEN, help="case file to run")
    args = parser.parse_args()

    cases = json.loads(args.golden.read_text(encoding="utf-8"))
    missing_docs = asyncio.run(unindexed_sources(args.base_url, cases))
    if missing_docs:
        print(f"Skipped: upload {sorted(missing_docs)} first; these cases need it indexed.")
        raise SystemExit(0)
    results = asyncio.run(run_cases(args.base_url, cases, args.mode))
    for r in results:
        print(f"{'PASS' if r['passed'] else 'FAIL'} [{r['category']}] {r['question']} — {r['detail']}")
    summary = summarize(results)
    name = args.golden.stem.replace("golden", "report") + ("_agent" if args.mode == "agent" else "")
    write_report(summary, results, name, args.mode)
    print(f"\n{summary['passed']}/{summary['total']} passed ({summary['pass_rate']:.0%})")
    for cat, s in summary["categories"].items():
        print(f"  {cat}: {s['passed']}/{s['total']}")
    print(f"  latency p50 {summary['latency_ms']['p50']} ms, p95 {summary['latency_ms']['p95']} ms")
    print(f"Report written to {EVALS_DIR / name}.md")
    raise SystemExit(0 if summary["pass_rate"] >= args.min_pass else 1)


if __name__ == "__main__":
    main()