# OpsMind eval report

**20/22 passed (91%)** — latency p50 26.8 ms, p95 32.5 ms

| Category | What it checks | Passed |
|---|---|---|
| retrieval | Cites the right document and the answer has the key fact | 9/10 |
| paraphrase | Same, but worded differently from the document | 3/4 |
| smalltalk | Greetings and help get a friendly reply, not a search | 4/4 |
| refusal | Off-topic questions are declined, nothing is made up | 4/4 |

| Result | Case | Question | Detail | ms |
|---|---|---|---|---|
| PASS | oom-direct | Pods are restarting with exit code 137, what do I do? | cited pod_exit_137.md | 37.0 |
| PASS | oom-limits | How do I check the memory limits of an OOMKilled pod? | cited pod_exit_137.md | 27.8 |
| PASS | oom-scale | How do I scale replicas when a traffic spike causes OOMKilled pods? | cited pod_exit_137.md | 26.7 |
| PASS | oom-escalate | When should I escalate OOMKilled pods to platform on-call? | cited pod_exit_137.md | 26.8 |
| PASS | redis-ping | How do I check Redis health? | cited redis_degraded.md | 32.5 |
| PASS | redis-down | What happens when Redis is unavailable? | cited redis_degraded.md | 25.9 |
| FAIL | redis-postmortem | What should we review after a Redis cache incident? | right source but answer is missing ['maxmemory'] | 25.7 |
| PASS | api-429 | We are getting 429 rate limit errors from the inference API | cited api_rate_limit.md | 27.0 |
| PASS | api-fallback | What does OpsMind do when the inference API times out? | cited api_rate_limit.md | 28.1 |
| PASS | api-comms | What should we tell users during an inference API fallback? | cited api_rate_limit.md | 30.4 |
| FAIL | oom-para | my container keeps getting killed for running out of memory | expected pod_exit_137.md, cited nothing (model=none) | 27.3 |
| PASS | oom-para-alert | what alert should we add to catch memory problems before pods crash? | cited pod_exit_137.md | 30.1 |
| PASS | redis-para | cache hit ratio dropped and latency went up in grafana | cited redis_degraded.md | 28.5 |
| PASS | api-para | hugging face token expired, answers got shorter | cited api_rate_limit.md | 28.4 |
| PASS | hello | Hello | model=smalltalk | 24.6 |
| PASS | good-morning | Good morning! | model=smalltalk | 19.0 |
| PASS | thanks | thank you | model=smalltalk | 19.2 |
| PASS | help | what can you do? | model=smalltalk | 18.7 |
| PASS | pizza | What is the best pizza recipe? | refused | 24.3 |
| PASS | capital | What is the capital of France? | refused | 24.4 |
| PASS | stocks | Should I buy Tesla stock this week? | refused | 23.6 |
| PASS | football | Who won the football world cup in 2018? | refused | 24.0 |
