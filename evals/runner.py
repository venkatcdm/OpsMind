"""Golden-set evaluation: right source cited, small talk handled, off-topic refused."""

import argparse
import asyncio
import json
from pathlib import Path

import httpx

GOLDEN = Path(__file__).parent / "golden.json"


def _check(case: dict, body: dict) -> tuple[bool, str]:
    model = body.get("model")
    urls = [c.get("url", "") for c in body.get("citations") or []]
    if case["expect"] == "cite":
        ok = any(u.endswith(case["source"]) for u in urls)
        return ok, f"cited {urls or 'nothing'}"
    if case["expect"] == "smalltalk":
        return model == "smalltalk", f"model={model}"
    if case["expect"] == "refuse":
        return model == "none" and not urls, f"model={model}, cited {urls or 'nothing'}"
    return False, f"unknown expectation {case['expect']}"


async def run(base_url: str) -> int:
    cases = json.loads(GOLDEN.read_text(encoding="utf-8"))
    passed = 0
    async with httpx.AsyncClient(base_url=base_url, timeout=120.0) as client:
        await client.post("/ingest/seed")
        for case in cases:
            response = await client.post("/query", json={"question": case["question"]})
            response.raise_for_status()
            ok, detail = _check(case, response.json())
            passed += ok
            print(f"{'PASS' if ok else 'FAIL'} [{case['expect']}] {case['question']} — {detail}")
    print(f"\n{passed}/{len(cases)} passed ({passed / len(cases):.0%} hit rate)")
    return len(cases) - passed


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    raise SystemExit(1 if asyncio.run(run(args.base_url)) else 0)


if __name__ == "__main__":
    main()