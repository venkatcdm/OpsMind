# OpsMind eval report (agent mode)

**21/22 passed (95%)** — latency p50 12811.1 ms, p95 24971.5 ms

| Category | What it checks | Passed |
|---|---|---|
| retrieval | Cites the right document and the answer has the key fact | 9/10 |
| paraphrase | Same, but worded differently from the document | 4/4 |
| smalltalk | Greetings and help get a friendly reply, not a search | 4/4 |
| refusal | Off-topic questions are declined, nothing is made up | 4/4 |

| Result | Case | Question | Detail | ms |
|---|---|---|---|---|
| PASS | oom-direct | Pods are restarting with exit code 137, what do I do? | cited pod_exit_137.md | 25729.9 |
| PASS | oom-limits | How do I check the memory limits of an OOMKilled pod? | cited pod_exit_137.md | 16095.5 |
| PASS | oom-scale | How do I scale replicas when a traffic spike causes OOMKilled pods? | cited pod_exit_137.md | 24971.5 |
| PASS | oom-escalate | When should I escalate OOMKilled pods to platform on-call? | cited pod_exit_137.md | 15238.6 |
| PASS | redis-ping | How do I check Redis health? | cited redis_degraded.md | 12922.6 |
| PASS | redis-down | What happens when Redis is unavailable? | cited redis_degraded.md | 10104.5 |
| PASS | redis-postmortem | What should we review after a Redis cache incident? | cited redis_degraded.md | 11025.8 |
| FAIL | api-429 | We are getting 429 rate limit errors from the inference API | right source but answer is missing ['429'] | 16859.6 |
| PASS | api-fallback | What does OpsMind do when the inference API times out? | cited api_rate_limit.md | 16096.0 |
| PASS | api-comms | What should we tell users during an inference API fallback? | cited api_rate_limit.md | 12947.9 |
| PASS | oom-para | my container keeps getting killed for running out of memory | cited pod_exit_137.md | 19448.7 |
| PASS | oom-para-alert | what alert should we add to catch memory problems before pods crash? | cited pod_exit_137.md | 12699.6 |
| PASS | redis-para | cache hit ratio dropped and latency went up in grafana | cited redis_degraded.md | 19253.1 |
| PASS | api-para | hugging face token expired, answers got shorter | cited api_rate_limit.md | 15610.3 |
| PASS | hello | Hello | model=agent:ai/llama3.2, searches=[] | 3207.0 |
| PASS | good-morning | Good morning! | model=agent:ai/llama3.2, searches=[] | 3424.9 |
| PASS | thanks | thank you | model=agent:ai/llama3.2, searches=[] | 3998.4 |
| PASS | help | what can you do? | model=agent:ai/llama3.2, searches=[] | 4493.7 |
| PASS | pizza | What is the best pizza recipe? | refused | 3945.1 |
| PASS | capital | What is the capital of France? | refused | 4161.7 |
| PASS | stocks | Should I buy Tesla stock this week? | refused | 3483.9 |
| PASS | football | Who won the football world cup in 2018? | refused | 4541.0 |
