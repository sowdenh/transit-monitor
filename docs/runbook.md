# Runbook

What to do when something breaks. `kubectl` commands assume
`kubectl config set-context --current --namespace=transit`.

Start here: `powershell -ExecutionPolicy Bypass -File ops\Check-Service.ps1`

## Long wait

The monitor works, and the trains have a gap. Nothing here needs fixing.

1. Open the status page and note the line, direction and station.
2. Check it against another source before telling anyone.
3. The alert closes by itself when trains return.

## Status is unknown

The monitor can't judge service. The reason on the page says which case it is.

| Reason | Likely cause | Do this |
| --- | --- | --- |
| Can't read the feed | The agency's server, or our network | Open the feed address yourself. If it fails too, wait; the collector keeps trying |
| Its data has stopped updating | A fault at the agency | Report it. Restarting anything here won't help |
| The collector has stopped | Our fault | `kubectl logs deploy/collector`, then `kubectl rollout restart deploy/collector` |

Don't tell passengers service is good while the status is unknown.

## Status page is down

1. `kubectl get pods`. If the web pods say `0/1`, they are running but can't reach the database.
2. `kubectl logs postgres-0` and `kubectl describe pod postgres-0`.
3. If the database's disk is lost, restore it as below.

## Restore the database

This replaces everything in the database with the backup.

```
kubectl scale deploy/collector --replicas=0
kubectl exec deploy/api -- python -m transit_monitor.backup list
kubectl exec deploy/api -- python -m transit_monitor.backup restore latest --replace
kubectl scale deploy/collector --replicas=1
```

If the web pods aren't ready, `kubectl exec` still works. Stop the collector
first so it can't write during the restore. Afterwards, check that the status
page shows new data and that old alerts are listed.

## Undo a bad release

```
kubectl rollout undo deploy/api
kubectl rollout undo deploy/collector
```

This works for real releases only when each has its own image tag. The local
version always uses the tag `local`, so rebuild the old code instead.

## Recovery targets

| | Target | Measured locally, 23 December 2026 |
| --- | --- | --- |
| Time to notice the collector stopped | 90 seconds | 58 and 61 seconds |
| Requests lost when a web pod is deleted | 0 | 0 of 60, twice |
| Time to restore a lost database | 15 minutes | 10 seconds, with 176 rows and a script doing the steps |
| Most history lost | 24 hours | Depends on the time of the last nightly backup |

A real restore would take longer, because someone has to notice and decide.

## Test the PostgreSQL and blob storage code

The ordinary tests use SQLite. To run them against the real things:

```
docker run -d --rm --name test-db -e POSTGRES_PASSWORD=test -p 127.0.0.1:55432:5432 postgres:18-alpine
.venv\Scripts\python -m pip install -r requirements-cloud.txt
$env:TEST_DATABASE_URL = "postgresql+psycopg://postgres:test@127.0.0.1:55432/postgres"
.venv\Scripts\python -m pytest
docker stop test-db
```

For blob storage, also start Azurite and set `TEST_BLOB_CONNECTION_STRING`, as
`.github/workflows/tests.yml` does.
