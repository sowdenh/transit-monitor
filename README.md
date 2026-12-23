# Transit service monitor

Watches a train line's live data and says whether service is good, has a
problem, or **can't be judged right now**. Written in Python, with Docker,
Kubernetes, PostgreSQL, Azure-style blob backups and Prometheus alerts.

It comes with a made-up train line you can break on purpose. It can also read
the MTA's public L train feed. This is a personal project. It is not made,
licensed or endorsed by the MTA.

![The status page during a service gap](docs/images/problem.png)

## Run it on Windows, without Docker

Needs Python 3.11 or newer. In PowerShell:

```
py -3.15 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python demo.py
.venv\Scripts\python run_local.py
```

`demo.py` causes six problems and prints how the monitor reacts. `run_local.py`
opens the status page at http://127.0.0.1:8080 and the page for breaking the
line at http://127.0.0.1:9000. If either port is blocked, it picks another and
prints the address to open. Press Ctrl+C to stop.

Run the tests with `.venv\Scripts\python -m pytest`.

On Linux or macOS, use `python3` and `.venv/bin/python` instead.

## Run it in Docker

Start Docker Desktop, then:

```
docker compose up --build
```

This adds PostgreSQL, blob storage and Prometheus (http://127.0.0.1:9090).
Stop it with Ctrl+C. `docker compose down -v` also deletes its data.

If Docker says a port is not available, change the middle number of that
`ports` line in `compose.yaml`, such as `127.0.0.1:8765:8080`. For Kubernetes,
change `hostPort` in `k8s/kind.yaml` before creating the cluster, then add
`-Url http://127.0.0.1:8765` when you run `Test-Recovery.ps1`.

## Run it in Kubernetes

Needs Docker running, plus two tools: `winget install Kubernetes.kind` and
`winget install Kubernetes.kubectl`. Stop the Docker version first, because both
use the same ports.

```
powershell -ExecutionPolicy Bypass -File ops\Deploy-Local.ps1
powershell -ExecutionPolicy Bypass -File ops\Test-Recovery.ps1
kind delete cluster --name transit
```

The second line is a drill. It deletes a web pod, stops the collector, then
destroys the database and restores it from a backup.

## Where things are

| Path | Holds |
| --- | --- |
| `transit_monitor/` | The program |
| `tests/` | The tests |
| `compose.yaml`, `Dockerfile` | The Docker version |
| `k8s/` | The Kubernetes version |
| `monitoring/` | Prometheus alerts, and a test for them |
| `ops/` | PowerShell scripts to deploy, check and run the drill |
| `docs/runbook.md` | What to do when something breaks |
| `docs/cloud.md` | How each part would map to Azure, AWS and Google Cloud |

## Known limits

- Never deployed to a real cloud account. `docs/cloud.md` is a plan, not a record.
- One database and one collector, so there is a short gap if either is replaced.
- Up to a day of history can be lost, because backups run nightly.
- The wait limit is the same all day. Real service is less frequent at night.
