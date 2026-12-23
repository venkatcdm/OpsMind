# OpsMind eval report

**22/22 passed (100%)** — latency p50 4074.8 ms, p95 25858.8 ms

| Category | What it checks | Passed |
|---|---|---|
| retrieval | Cites the right document and the answer has the key fact | 10/10 |
| paraphrase | Same, but worded differently from the document | 4/4 |
| smalltalk | Greetings and help get a friendly reply, not a search | 4/4 |
| refusal | Off-topic questions are declined, nothing is made up | 4/4 |

| Result | Case | Question | Detail | ms |
|---|---|---|---|---|
| PASS | oom-direct | Pods are restarting with exit code 137, what do I do? | cited pod_exit_137.md | 25858.8 |
| PASS | oom-limits | How do I check the memory limits of an OOMKilled pod? | cited pod_exit_137.md | 8140.9 |
| PASS | oom-scale | How do I scale replicas when a traffic spike causes OOMKilled pods? | cited pod_exit_137.md | 11500.7 |
| PASS | oom-escalate | When should I escalate OOMKilled pods to platform on-call? | cited pod_exit_137.md | 6110.2 |
| PASS | redis-ping | How do I check Redis health? | cited redis_degraded.md | 5017.9 |
| PASS | redis-down | What happens when Redis is unavailable? | cited redis_degraded.md | 4232.1 |
| PASS | redis-postmortem | What should we review after a Redis cache incident? | cited redis_degraded.md | 3681.6 |
| PASS | api-429 | We are getting 429 rate limit errors from the inference API | cited api_rate_limit.md | 15554.1 |
| PASS | api-fallback | What does OpsMind do when the inference API times out? | cited api_rate_limit.md | 4887.8 |
| PASS | api-comms | What should we tell users during an inference API fallback? | cited api_rate_limit.md | 3872.4 |
| PASS | oom-para | my container keeps getting killed for running out of memory | cited pod_exit_137.md | 26434.6 |
| PASS | oom-para-alert | what alert should we add to catch memory problems before pods crash? | cited pod_exit_137.md | 3917.5 |
| PASS | redis-para | cache hit ratio dropped and latency went up in grafana | cited redis_degraded.md | 22586.7 |
| PASS | api-para | hugging face token expired, answers got shorter | cited api_rate_limit.md | 12819.1 |
| PASS | hello | Hello | model=smalltalk | 19.6 |
| PASS | good-morning | Good morning! | model=smalltalk | 25.8 |
| PASS | thanks | thank you | model=smalltalk | 17.7 |
| PASS | help | what can you do? | model=smalltalk | 15.5 |
| PASS | pizza | What is the best pizza recipe? | refused | 458.2 |
| PASS | capital | What is the capital of France? | refused | 213.6 |
| PASS | stocks | Should I buy Tesla stock this week? | refused | 202.1 |
| PASS | football | Who won the football world cup in 2018? | refused | 194.9 |
