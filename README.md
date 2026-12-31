# Automated Application Deployment & Monitoring Platform

A small, complete deployment-and-observability project: a Python web app
with health and Prometheus metrics endpoints, containerised with Docker,
monitored by Prometheus and Grafana, tested and scanned in GitHub Actions
CI, described as infrastructure with Terraform, and operated with a
health-check script, a safe rollback script, and a Linux runbook.

Built by **Jas Johal** as a hands-on DevOps / cloud support portfolio
project. Everything runs locally and free: no cloud account, no charges,
synthetic data only, no secrets in the repo.

## Architecture

```
                        ┌────────────────────────────────────────────┐
  Browser / curl ─────► │  app (Python 3.12, stdlib only)   :8000    │
                        │    GET /         status page               │
                        │    GET /health   JSON + dependency checks  │
                        │    GET /metrics  Prometheus text format    │
                        │    GET /version  build info                │
                        └───────────────▲────────────────────────────┘
                                        │ scrape /metrics every 15s
                        ┌───────────────┴────────────┐   alerts.yml
                        │  Prometheus          :9090 │◄── AppDown
                        │  (TSDB, 7d retention)      │    HighErrorRate
                        └───────────────▲────────────┘    HighLatencyP95
                                        │ PromQL queries
                        ┌───────────────┴────────────┐
                        │  Grafana             :3000 │
                        │  provisioned datasource +  │
                        │  "App Overview" dashboard  │
                        └────────────────────────────┘

  Delivery:  GitHub Actions CI ──► tests ──► bandit/pip-audit ──►
             docker build ──► container smoke test ──► Trivy image scan
  Infra:     Terraform (local Docker provider) OR Docker Compose
  Ops:       scripts/health_check.py, scripts/rollback.sh, docs/RUNBOOK.md
```

Design choices worth noting:

- **Standard library only.** The app uses `http.server`; metrics are
  collected by hand in `app/metrics.py`. That keeps the image tiny, removes
  dependency risk, and shows the mechanics a metrics client library would
  normally hide: counters, cumulative histogram buckets, label escaping,
  thread-safe updates.
- **Bounded metric cardinality.** Unknown paths are recorded as
  `/not-found` instead of the raw URL, so random 404 traffic cannot blow
  up the number of time series.
- **Simulated dependencies.** `/health` reports database/cache/disk checks
  without needing real services. Set `HEALTH_SIMULATE_FAILURE=database`
  to watch it return `503 degraded` and practise the alert/rollback flow.

## Project layout

```
app/                  Web app (server.py) and metrics registry (metrics.py)
tests/                unittest suite (endpoints, metrics, scripts)
scripts/              health_check.py, rollback.sh (dry-run by default)
monitoring/           prometheus.yml, alerts.yml, Grafana provisioning + dashboard
infra/                Terraform for a local Docker target (main/variables/outputs)
docs/RUNBOOK.md       Linux troubleshooting runbook
.github/workflows/    CI pipeline (test, security scan, image build + scan)
Dockerfile            python:3.12-slim, non-root user, HEALTHCHECK
docker-compose.yml    app + Prometheus + Grafana
```

## Run it

### Option A: Python only (no Docker)

Requires Python 3.12+. No packages to install.

```bash
python3 -m app.server                 # http://localhost:8000
PORT=9000 python3 -m app.server       # custom port

curl http://localhost:8000/health
curl http://localhost:8000/metrics
curl http://localhost:8000/version
python3 scripts/health_check.py --retries 5
```

### Option B: Docker Compose (app + Prometheus + Grafana)

Requires Docker with the Compose plugin.

```bash
docker compose up --build
```

| Service | URL | Notes |
|---|---|---|
| App | http://localhost:8000 | `/health`, `/metrics`, `/version` |
| Prometheus | http://localhost:9090 | Targets, graph, alerts |
| Grafana | http://localhost:3000 | Login `admin` / `admin` locally; set `GRAFANA_ADMIN_PASSWORD` to change it. Dashboard "Deployment Monitoring - App Overview" is provisioned automatically. |

Generate some traffic, then watch request rate, error rate, and p95
latency move on the dashboard:

```bash
for i in $(seq 1 50); do curl -s http://localhost:8000/ > /dev/null; done
curl -s http://localhost:8000/nope    # a few 404s to feed the error panel
docker compose down                   # stop (add -v to drop stored data)
```

Pin a release tag the way a deploy would:

```bash
IMAGE_TAG=v1.0.0 docker compose up -d --build app
curl -s http://localhost:8000/version
```

### Option C: Terraform (local Docker provider)

`infra/` describes the same app container, network, health check, and
outputs as code, targeting your **local Docker daemon**. It is a free,
safe way to practise the Terraform workflow; it deploys nothing to any
cloud and creates no billable resources.

```bash
cd infra
terraform init
terraform validate
terraform plan
terraform apply      # app on http://localhost:8000
terraform destroy    # clean up
```

Honest note: Terraform was not installed in the environment where this
project was authored, so the configuration was validated by careful
inspection only, not by running `terraform validate`. Run it yourself
before first use, as shown above.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

27 tests covering: all endpoints against an in-process server on an
ephemeral port, `/health` degraded behaviour, Prometheus exposition format
(counters, histogram buckets, monotonicity, label escaping), health-check
retry/exit-code logic (0 healthy, 1 unhealthy, 2 usage error), and the
rollback script's dry-run and tag validation.

## CI/CD flow

`.github/workflows/ci.yml` runs on pushes and pull requests to `main`:

1. **test** - Python 3.12, `python3 -m unittest discover -s tests -v`
2. **security** - `bandit` static analysis on `app/` and `scripts/`,
   `pip-audit` for dependency vulnerabilities (CI-only tooling; the app
   itself has no third-party dependencies to audit today, and the step
   guards future ones)
3. **docker** - builds the image tagged with the commit SHA, starts it,
   smoke-tests `/health` with `scripts/health_check.py`, checks `/metrics`,
   then scans the image with Trivy, failing on HIGH/CRITICAL findings

These steps run on GitHub Actions runners when the repo is pushed; they
are defined here and were not executed locally while authoring. There is
deliberately no CD deploy step: no cloud target exists for this project,
so pretending to deploy would be dishonest. The deploy side is covered
locally by Compose/Terraform plus the rollback script.

## Monitoring and alerting

Prometheus scrapes `app:8000/metrics` every 15s (`monitoring/prometheus.yml`).
Exported series:

| Metric | Type | Meaning |
|---|---|---|
| `http_requests_total{method,path,status}` | counter | Requests by route and status |
| `http_request_errors_total` | counter | Responses with status >= 400 |
| `http_request_duration_seconds` | histogram | Latency buckets, sum, count |
| `app_uptime_seconds` | gauge | Seconds since process start |
| `app_up` | gauge | 1 while serving |

Alert rules (`monitoring/alerts.yml`):

| Alert | Fires when | Severity |
|---|---|---|
| `AppDown` | `up == 0` for 1m (scrape failing) | critical |
| `HighErrorRate` | Error share > 5% over 5m, sustained 2m | warning |
| `HighLatencyP95` | p95 latency > 500ms over 5m, sustained 5m | warning |

Grafana is fully provisioned from files (datasource + dashboard JSON), so
the stack comes up identical every time with no click-ops. No
Alertmanager is wired in locally, so alerts are visible in Prometheus
(http://localhost:9090/alerts) but page nobody; the runbook says what to
do for each one.

## Operations

- **Health check:** `python3 scripts/health_check.py [--url URL]
  [--retries N] [--interval S] [--timeout S]` - exit 0/1/2, used by the
  Dockerfile `HEALTHCHECK`, Compose, CI smoke test, and rollback.
- **Rollback:** `scripts/rollback.sh <previous-tag>` prints exactly what
  it would do (dry-run is the default). Add `--execute` to pull and
  redeploy the previous image tag via Compose, poll `/health`, and record
  the result. Invalid tags are rejected, so a crafted value cannot inject
  shell commands.
- **Runbook:** [docs/RUNBOOK.md](docs/RUNBOOK.md) covers service down,
  high CPU/memory, disk full, port conflicts, log investigation, and
  rollback, with the actual Linux/Docker commands for each.

## Skills demonstrated

- Python service development with the standard library; HTTP semantics,
  JSON APIs, graceful configuration via environment variables
- Observability: Prometheus exposition format, counters/gauges/histograms,
  PromQL (rate, histogram_quantile), alert rule design, Grafana
  provisioning and dashboard-as-code
- Docker: slim image, non-root user, healthcheck, Compose multi-service
  stack with volumes, networks, and environment-based configuration
- CI: GitHub Actions jobs with dependencies, unit tests, SAST (bandit),
  dependency audit (pip-audit), image build, smoke test, image scanning
  (Trivy)
- Infrastructure as code: Terraform providers, resources, variables with
  validation, outputs, state hygiene (state files gitignored)
- Operations: health checks with retries and exit codes, safe-by-default
  rollback automation, incident troubleshooting runbook
- Testing: `unittest` against a real in-process HTTP server, subprocess
  CLI tests, fake-transport unit tests for retry logic

## Troubleshooting summary

| Symptom | Likely cause | First check |
|---|---|---|
| Connection refused on :8000 | App/container down or wrong port | `docker compose ps`, `ss -tlnp \| grep 8000` |
| `/health` returns 503 | A dependency check is failing | Read `checks` in the JSON; unset `HEALTH_SIMULATE_FAILURE` if set |
| Grafana panels empty | No traffic yet, or Prometheus target down | Generate requests; check http://localhost:9090/targets |
| "port is already allocated" | Another process/container owns the port | `ss -tlnp`, `docker ps -a`; see runbook section 4 |
| Alerts firing after a deploy | Bad release | Roll back first, debug second: `scripts/rollback.sh <tag> --execute` |

Full procedures: [docs/RUNBOOK.md](docs/RUNBOOK.md).

## Interview talking points

- **Why hand-roll metrics instead of using prometheus_client?** To prove I
  understand what the library does: cumulative buckets, `le` labels,
  exposition format, and why label cardinality must stay bounded. In
  production I would use the official client.
- **How do you know a deploy is good?** The same health check gates every
  stage: container `HEALTHCHECK`, CI smoke test, post-rollback poll. Exit
  codes make it scriptable; retries absorb startup time without hiding a
  real failure.
- **Alert design:** symptom-based (down, error rate, p95 latency), each
  with a `for:` duration to avoid flapping, severity labels, and a runbook
  section per alert. An alert nobody knows how to action is noise.
- **Rollback safety:** dry-run by default, explicit `--execute`, tag
  validation, health verification after, and a recorded baseline. The
  dangerous operation should be the deliberate one.
- **Terraform honesty:** the local Docker provider teaches the real
  workflow (plan/apply/state/variables/outputs) with zero cost or risk.
  Moving to a cloud container service changes providers and resource
  types, not the discipline: pin image tags, health-check, output the URL.
- **What I would add next:** Alertmanager with a real notification route,
  structured JSON logging with request IDs, a reverse proxy with TLS,
  image publishing to a registry from CI on tags, and a cloud deployment
  (e.g. a container service) once there is a real target and budget.

## Honest limits

- **No cloud deployment was performed.** Everything runs locally; the
  Terraform target is your own Docker daemon. No resources were created
  anywhere and nothing was charged.
- Dependency checks in `/health` are simulated; there is no real database
  or cache behind this app, and all data is synthetic.
- Metrics are in-process and reset on restart (normal for Prometheus
  counters, which `rate()` handles), and there is a single app instance:
  no load balancing, autoscaling, or HA.
- CI, Trivy, bandit, and pip-audit are defined to run in GitHub Actions;
  they were not executed locally during authoring. Terraform was likewise
  validated by inspection only (not installed in the authoring
  environment).
- Grafana's default local password is `admin`; override it with
  `GRAFANA_ADMIN_PASSWORD` anywhere beyond your own machine.
