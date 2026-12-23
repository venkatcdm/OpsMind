# OpsMind eval report

**20/22 passed (91%)** — latency p50 6521.4 ms, p95 24118.1 ms

| Category | What it checks | Passed |
|---|---|---|
| retrieval | Cites the right document and the answer has the key fact | 8/10 |
| paraphrase | Same, but worded differently from the document | 4/4 |
| smalltalk | Greetings and help get a friendly reply, not a search | 4/4 |
| refusal | Off-topic questions are declined, nothing is made up | 4/4 |

| Result | Case | Question | Detail | ms |
|---|---|---|---|---|
| FAIL | oom-direct | Pods are restarting with exit code 137, what do I do? | right source but answer is missing ['137'] | 24118.1 |
| PASS | oom-limits | How do I check the memory limits of an OOMKilled pod? | cited pod_exit_137.md | 8902.1 |
| PASS | oom-scale | How do I scale replicas when a traffic spike causes OOMKilled pods? | cited pod_exit_137.md | 7565.6 |
| PASS | oom-escalate | When should I escalate OOMKilled pods to platform on-call? | cited pod_exit_137.md | 10017.6 |
| PASS | redis-ping | How do I check Redis health? | cited redis_degraded.md | 8950.3 |
| PASS | redis-down | What happens when Redis is unavailable? | cited redis_degraded.md | 5688.4 |
| PASS | redis-postmortem | What should we review after a Redis cache incident? | cited redis_degraded.md | 4896.5 |
| PASS | api-429 | We are getting 429 rate limit errors from the inference API | cited api_rate_limit.md | 10105.4 |
| PASS | api-fallback | What does OpsMind do when the inference API times out? | cited api_rate_limit.md | 9276.9 |
| FAIL | api-comms | What should we tell users during an inference API fallback? | right source but answer is missing ['citations'] | 6962.2 |
| PASS | oom-para | my container keeps getting killed for running out of memory | cited pod_exit_137.md | 19950.9 |
| PASS | oom-para-alert | what alert should we add to catch memory problems before pods crash? | cited pod_exit_137.md | 6080.6 |
| PASS | redis-para | cache hit ratio dropped and latency went up in grafana | cited redis_degraded.md | 30883.0 |
| PASS | api-para | hugging face token expired, answers got shorter | cited api_rate_limit.md | 18046.3 |
| PASS | hello | Hello | model=smalltalk | 27.7 |
| PASS | good-morning | Good morning! | model=smalltalk | 26.8 |
| PASS | thanks | thank you | model=smalltalk | 26.4 |
| PASS | help | what can you do? | model=smalltalk | 43.4 |
| PASS | pizza | What is the best pizza recipe? | refused | 405.4 |
| PASS | capital | What is the capital of France? | refused | 158.5 |
| PASS | stocks | Should I buy Tesla stock this week? | refused | 146.5 |
| PASS | football | Who won the football world cup in 2018? | refused | 139.3 |
