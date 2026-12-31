# Operations Runbook: Deployment & Monitoring Platform

Linux troubleshooting guide for this service. Work top-down: confirm the
symptom, check the cheapest signals first (health, logs, resources), fix,
then verify with the health check before calling it resolved.

Quick reference:

| Thing | Where |
|---|---|
| App | http://localhost:8000 (`/`, `/health`, `/metrics`, `/version`) |
| Prometheus | http://localhost:9090 (targets, alerts) |
| Grafana | http://localhost:3000 (App Overview dashboard) |
| Containers | `docker compose ps` |
| App logs | `docker compose logs -f app` |
| Health check | `python3 scripts/health_check.py --retries 5` |
| Rollback (dry-run) | `scripts/rollback.sh <previous-tag>` |

Alerts and their first response:

| Alert | Meaning | First move |
|---|---|---|
| `AppDown` | Prometheus cannot scrape `/metrics` for 1m | [Service down](#1-service-down) |
| `HighErrorRate` | >5% error responses for 5m window | Check `/health` checks + recent deploy, consider [rollback](#6-rollback) |
| `HighLatencyP95` | p95 latency > 500ms for 5m | [High CPU or memory](#2-high-cpu-or-memory) |

---

## 1. Service down

Symptoms: `AppDown` firing, connection refused, Grafana "App up" = 0.

```bash
# Is it actually down, or is monitoring lying?
curl -i http://localhost:8000/health
python3 scripts/health_check.py --retries 3 --interval 1

# Container state: running, restarting, exited?
docker compose ps
docker inspect --format '{{.State.Status}} restarts={{.RestartCount}} exit={{.State.ExitCode}}' deployment-monitoring-app

# Why did it stop? Last 100 log lines, with timestamps.
docker compose logs --tail=100 --timestamps app

# Host-level: is anything listening on 8000 at all?
ss -tlnp | grep 8000
```

Common causes and fixes:

- **Crash loop / bad deploy:** logs show a traceback on startup. Roll back
  to the previous tag ([section 6](#6-rollback)), then debug offline.
- **Container exited cleanly:** `docker compose up -d app`, then watch
  `docker compose logs -f app` to confirm it stays up.
- **Health says `degraded` (HTTP 503):** the process is up but a dependency
  check fails. Read the `checks` object in `/health` to see which one,
  then check that dependency. (Locally you can reproduce this with
  `HEALTH_SIMULATE_FAILURE=database`.)
- **Docker daemon down:** `systemctl status docker`, restart with
  `sudo systemctl restart docker`, then `docker compose up -d`.

Verify: health check exits 0, Prometheus target shows UP
(http://localhost:9090/targets), `AppDown` clears.

## 2. High CPU or memory

Symptoms: `HighLatencyP95` firing, slow responses, host sluggish.

```bash
# Who is using what, right now?
top                      # or: htop if installed
docker stats --no-stream
free -h                  # memory + swap
uptime                   # load average vs CPU count (nproc)

# Is the app itself the hog, or a neighbour process?
ps aux --sort=-%cpu | head
ps aux --sort=-%mem | head
```

What to do:

- **App CPU high + traffic spike:** check Grafana request rate. If traffic
  is legitimate, scale out / raise limits; if it is one abusive client,
  rate-limit at the edge.
- **Memory climbing steadily (possible leak):** note RSS over time with
  `docker stats`. Restart the container to restore service
  (`docker compose restart app`), capture logs first, then investigate.
  A restart that "fixes" it without a ticket guarantees a repeat.
- **Swap thrashing:** `free -h` shows swap in use and load is high while
  CPU is idle. Reduce memory pressure; do not just add swap.
- **OOM-killed container:** `docker inspect` shows `OOMKilled=true`, or
  `dmesg | grep -i oom`. Raise the memory limit or fix the leak, then
  redeploy.

Verify: p95 latency back under threshold on the dashboard, load average
settling, memory flat.

## 3. Disk full

Symptoms: writes failing, containers failing to start, log errors about
"no space left on device".

```bash
df -h                    # which filesystem is full?
du -sh /* 2>/dev/null | sort -h | tail   # where is the space going?
docker system df         # images, containers, volumes, build cache

# Largest log files (a classic culprit):
sudo du -ah /var/log 2>/dev/null | sort -h | tail -20
journalctl --disk-usage
```

Safe cleanup, in order:

```bash
# Rotate/compress old journal entries:
sudo journalctl --vacuum-time=7d

# Remove dangling Docker images and build cache (not volumes!):
docker image prune -f
docker builder prune -f

# Truncate a runaway log file in place (keeps the open file handle valid):
sudo truncate -s 0 /var/log/<runaway>.log
```

Rules: never delete files you cannot identify, never `docker volume prune`
without checking what the volumes hold (Prometheus/Grafana data lives
there), and find *why* the disk filled (log rotation missing? debug logging
left on?) or it will fill again.

Verify: `df -h` shows headroom, app health check passes, error rate drops.

## 4. Port conflict

Symptoms: `docker compose up` fails with "port is already allocated" or
"address already in use"; app logs `OSError: [Errno 98]`.

```bash
# Who owns the port?
ss -tlnp | grep -E ':(8000|9090|3000)'
sudo lsof -i :8000       # alternative view

# Is it our own old container?
docker ps -a | grep 8000
```

Fixes:

- **Stale container from a previous run:** `docker compose down`, then
  `docker compose up -d`.
- **Another service legitimately owns it:** change the published host port
  in `docker-compose.yml` (e.g. `"8001:8000"`) or run the app directly with
  `PORT=8001 python3 -m app.server`. Update `HEALTH_URL` and any scrape
  config to match.
- **Process you do not recognise:** identify it (`ps -fp <pid>`) before
  killing anything. `kill <pid>` (SIGTERM) first; `kill -9` only as a last
  resort, it skips cleanup.

Verify: `ss -tlnp` shows the expected owner, health check passes on the
agreed port.

## 5. Log investigation

```bash
# App logs, follow live / last 15 minutes / errors only:
docker compose logs -f app
docker compose logs --since 15m app
docker compose logs app 2>&1 | grep -iE 'error|exception|traceback| 5[0-9][0-9] '

# Prometheus / Grafana logs when monitoring itself looks wrong:
docker compose logs --tail=50 prometheus grafana

# Host and Docker daemon logs:
journalctl -u docker --since "1 hour ago" --no-pager | tail -50
journalctl -p err --since today --no-pager | tail -50
```

How to investigate, not just grep:

1. **Anchor on time.** When did the alert fire? Read logs around that
   minute first, not the whole file.
2. **Find the first error**, not the loudest. Cascading failures bury the
   root cause under follow-on errors.
3. **Correlate with change.** `git log --oneline -5`, image tag in
   `/version`, deploy time. "What changed?" answers most incidents.
4. **Check the boring stuff:** disk, memory, clock skew, expired certs,
   DNS. They cause weirder symptoms than code bugs.
5. **Write down what you find** as you go: times, commands, output. That
   note becomes the incident summary and the next runbook improvement.

## 6. Rollback

Use when a deploy is the problem: error rate or latency spiked right after
a release, health check failing on the new version, crash loop on startup.
Rolling back is not failure; it restores service while you debug.

```bash
# 1. Confirm what is running now:
curl -s http://localhost:8000/version
docker compose images

# 2. Dry-run the rollback to the previous known-good tag (safe, default):
scripts/rollback.sh v0.9.0

# 3. Execute it (pulls the old image, redeploys, polls /health):
scripts/rollback.sh v0.9.0 --execute

# No tag argument = read .previous-image-tag, if your deploy step wrote it:
scripts/rollback.sh --execute
```

Manual equivalent, if the script cannot run:

```bash
IMAGE_TAG=v0.9.0 docker compose pull app
IMAGE_TAG=v0.9.0 docker compose up -d app
python3 scripts/health_check.py --retries 15 --interval 2
curl -s http://localhost:8000/version   # confirm the old version is live
```

After rolling back:

- Confirm alerts clear and error rate/latency return to baseline on the
  Grafana dashboard. Watch for at least 10-15 minutes.
- Tell whoever needs to know: what was rolled back, from which version to
  which, and why.
- Keep the bad image tag and logs for debugging. Do not redeploy the same
  tag hoping it works this time; fix forward with a new version.
- If rollback also fails health checks, the problem is probably not the
  release: go back to [section 1](#1-service-down) and check host,
  network, and dependencies.

---

## Escalation checklist

Before escalating, have ready: symptom and start time, alert name,
`/health` and `/version` output, last deploy (tag + time), relevant log
lines, `docker compose ps` and `docker stats --no-stream` output, what
you already tried, and current user impact. That turns "it's broken" into
a problem someone can act on immediately.
