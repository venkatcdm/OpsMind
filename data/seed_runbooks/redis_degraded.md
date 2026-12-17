# Runbook: Redis unavailable or cache degraded

## Symptoms
- Application logs show Redis connection errors or timeouts
- Latency increases; cache hit ratio drops in Grafana

## Steps
1. Check Redis health: `redis-cli -h <host> ping` expect `PONG`.
2. Verify Docker/K8s service endpoints for the Redis service name.
3. If single instance failed, restart the pod/container and confirm persistent volume is mounted.
4. **Application behavior:** OpsMind bypasses cache and serves answers from Qdrant directly (slower but correct).
5. Page if error rate exceeds SLO for more than 10 minutes.

## Post-incident
- Review memory usage and `maxmemory` policy.
- Confirm backups/snapshots if Redis holds non-cache data.