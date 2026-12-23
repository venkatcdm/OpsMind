"""Ask the running API a few questions from the terminal (handy for manual checks).

Usage: python scripts/ask.py "question one" "question two" ...
Questions after the first are sent as follow-ups with the earlier turns as history.
"""

import json
import sys
import time

import httpx

from app.config import get_settings


def main() -> None:
    settings = get_settings()
    headers = {"X-API-Key": settings.api_key} if settings.api_key else {}
    history: list[dict] = []
    with httpx.Client(base_url=settings.api_base_url, timeout=180, headers=headers) as client:
        for question in sys.argv[1:]:
            t0 = time.perf_counter()
            first_token = None
            answer, result = "", {}
            body = {"question": question, "history": history}
            with client.stream("POST", "/query/stream", json=body) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    event = json.loads(line)
                    if event["type"] == "token":
                        first_token = first_token or time.perf_counter() - t0
                        answer += event["text"]
                    else:
                        result = event["result"]
            total = time.perf_counter() - t0
            sources = sorted({c["title"] for c in result.get("citations", [])})
            print(f"\nQ: {question}")
            print(f"A: {result.get('answer', answer)}")
            print(f"   [{result.get('model')} | sources: {sources} | score {result.get('top_score')} | "
                  f"first words {first_token or 0:.1f}s, total {total:.1f}s]")
            history += [{"role": "user", "content": question},
                        {"role": "assistant", "content": result.get("answer", answer)}]


if __name__ == "__main__":
    main()