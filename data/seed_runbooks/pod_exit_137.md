# Runbook: Pod restarting with exit code 137 (OOMKilled)

## Symptoms
- Kubernetes events show `OOMKilled` or exit code **137**
- Pod restart count increases; application logs stop abruptly

## Immediate steps
1. Confirm memory limits: `kubectl describe pod <pod> -n <ns>` and check `Last State` and `Limits`.
2. Capture current usage: `kubectl top pod -n <ns>` if metrics-server is available.
3. If traffic spike caused the issue, scale replicas temporarily: `kubectl scale deploy/<name> --replicas=<n+2>`.
4. Raise memory limit cautiously (e.g. +25%) after validating against historical `container_memory_usage_bytes`.
5. Enable or tighten JVM/Go heap flags if the workload is JVM/Go based.

## Prevention
- Add Prometheus alert on memory > 85% of limit for 10 minutes.
- Load-test after limit changes.

## Escalation
Contact platform on-call if node pressure or eviction messages appear on multiple pods.