# Runbook: Hugging Face Inference API rate limit or timeout

## Symptoms
- Logs contain HTTP 429 or timeouts from `api-inference.huggingface.co`
- `opsmind_llm_fallback_total` metric increases

## Steps
1. Confirm `OPSMIND_HF_API_TOKEN` is valid and not expired.
2. Reduce concurrent requests or enable caching (Redis query TTL).
3. OpsMind automatically falls back to **extractive** answers from retrieved chunks (grounded, no cloud LLM).
4. Optional: set `OPSMIND_ENABLE_LOCAL_LLM=true` for on-box generation (requires GPU/CPU resources).

## Communication
Tell users answers may be shorter during fallback but citations remain available.