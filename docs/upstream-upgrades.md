# Upstream infrastructure image updates and existing data

These are candidate updates for the educational local Compose stack, reviewed
against the published versions and the [actual security report from review
commit fd1d745](https://github.com/The-Pack-Man/mlops-platform/actions/runs/52671017473/artifacts/18206579754).
No cloud service, external endpoint, user volume, or credential is changed
by the source update. Fresh-stack CI and a disposable old-to-new volume
migration test are separate from the security scan. Do not infer that any
image is vulnerability-free from its version or a health check.

| Service | Prior image | Candidate official image | Compatibility and security rationale |
|---|---|---|---|
| PostgreSQL | `postgres:15-alpine` | `postgres:15.20-alpine3.25` | Same supported 15 major (end of support 2027-11); patch-level and OS-line pin preserves the database format. |
| Redis | `redis:7-alpine` | `redis:8.12.2-alpine3.23` | Supported standalone 7.x-to-8 upgrade; 8.12.2 is a security release. Existing RDB backup is mandatory for rollback. |
| Prometheus | `prom/prometheus:v2.51.2` | `prom/prometheus:v3.13.7` | Supported LTS through 2027-07; includes 3.13.6 security fixes and revised toolchain/dependencies. |
| Grafana | `grafana/grafana:10.4.2` | `grafana/grafana:13.4.1` | Current stable patch, replaces end-of-life base image and older application/dependencies. SQLite/dashboard schema will migrate; backup mandatory. |

The Docker Hub tag API verified these exact tags and both Linux AMD64 and ARM64
manifests on 2026-12-30. The PostgreSQL candidate is an alias of the already
scanned PostgreSQL image, so **pinning it alone fixes no observed advisories**.
That scan's 33 fixable HIGH/CRITICAL findings were three Alpine BusyBox-package
entries and 30 Go standard-library entries in the auxiliary `gosu` executable;
none was a PostgreSQL server finding. Redis's 13 were Alpine package findings.
The previous Grafana and Prometheus images had 163 and 133 fixable HIGH/CRITICAL
entries, respectively, mostly outdated embedded dependencies and toolchains.
Security scans must measure the actual new images; remaining findings are
reported, not ignored. The Redis project investigated its December 2026
build-system incident and reported no attacker activity in reviewed Docker Hub
records; use only official registry images.

## Protect existing data before an upgrade

A **new** demo project can use the normal quickstart. An **existing project with
data** must be backed up and tested on a disposable copy before updating.
The new Compose file keeps the service and volume names, mounts and loopback
ports unchanged, but this is not a promise that an older binary can read a
newer disk format. Keep the old Compose file, old image versions, database
backup and cold copies of volumes until rollback is no longer needed.

1. Identify the exact existing project using `docker compose ls` and
   `docker compose ps -a`. Use an explicit `--project-name YOUR_EXISTING_PROJECT`
   on commands. Do not confuse the regular project with `mlops-demo` or CI.
   Do not run `down -v`, `docker volume prune`, or the demo cleanup command on
   a project whose data you want to keep.
2. Stop the write-producing app services before the backups; keep PostgreSQL
   and Redis available for the logical flush. Use your actual local database
   user (the default demo user is `mlops`) and an existing backup directory
   outside this repository:

   ```bash
   export STACK_PROJECT=YOUR_EXISTING_PROJECT # replace and verify
   export BACKUP_DIR=/absolute/path/outside/repository # replace and verify
   mkdir -p "$BACKUP_DIR"
   docker compose --project-name "$STACK_PROJECT" ps -a
   docker compose --project-name "$STACK_PROJECT" stop data_simulator training serving retraining monitoring
   docker compose --project-name "$STACK_PROJECT" exec -T postgres pg_dumpall -U mlops > "$BACKUP_DIR/postgres.sql"
   docker compose --project-name "$STACK_PROJECT" exec -T redis redis-cli SAVE
   docker compose --project-name "$STACK_PROJECT" stop
   ```

   Verify the logical backup completed and is nonempty. Shut down services
   gracefully; do not remove their containers or volumes. Back up the named
   volumes (PostgreSQL, Redis, MLflow artifacts, drift reports, Prometheus
   TSDB, Grafana data), with ownership and permissions preserved, to a secure
   location outside the repo. Grafana uses SQLite and must be stopped for a
   consistent database copy. Keep existing configuration/provisioning and
   plugin data with the volume snapshots. If using Docker's `cp -a` from
   stopped containers, inspect each container's mount and use its exact ID
   and mounted directory, rather than guessing volume names. A verified restore
   to a new test project is safer than an in-place rollback.
3. Test the upgrades on **restored copies** in a separate project before
   upgrading the original. The included CI migration test uses its own
   explicitly named disposable project and synthetic markers only. For the
   original project, proceed only after the backup and copied-data rehearsal.
   First follow the [MLflow registry/schema upgrade guide](registry-migration.md)
   before starting any upgraded MLflow writer. Use the explicit project name
   in that guide, keep the old volumes intact, and do not use the demo wrapper
   to overwrite an existing project.
4. Verify database rows and model registry/artifacts, Redis keys, API health
   and predictions, Grafana dashboards and queries, and historical Prometheus
   samples. If any fails, stop and restore the pre-upgrade backups into new
   volumes with the original images/configuration; do not blindly restart old
   binaries against upgraded data.

### Product-specific cautions

- PostgreSQL 15.20 is a minor update within the same major. PostgreSQL does
  not require a logical dump/reload or `pg_upgrade` for minor updates; a
  major update needs one. Keep backups even for a minor update, and review
  the full [PostgreSQL versioning policy](https://www.postgresql.org/support/versioning/)
  and [15.20 release notes](https://www.postgresql.org/docs/15/release-15-20.html).
- Redis recommends a pre-upgrade RDB snapshot and backup before replacing a
  7.x standalone server with Redis 8. The app uses basic hash, list and key
  commands, not modules or replication. Follow the
  [standalone upgrade procedure](https://redis.io/docs/latest/operate/oss_and_stack/install/upgrade/standalone/),
  [8.12.2 release](https://github.com/redis/redis/releases/tag/8.12.2), and
  [incident notice](https://redis.io/blog/security-incident-redis-development-systems-122026/).
  Restore the old snapshot if rolling back; do not assume a newer RDB will
  load on Redis 7.
- Prometheus 3 changes TSDB format relative to 2.51. The official migration
  guide says only 2.55 or newer can read a v3 TSDB, and suggests a 2.55
  intermediate rehearsal as extra safety. The simple scrape config already
  uses explicit host ports, and dashboard histogram selectors use decimal
  labels (`le="0.5"`, `le="1.0"`) consistent with v3 normalization. Save
  a cold TSDB copy before starting v3; restore that copy for rollback.
  See [migration guide](https://prometheus.io/docs/prometheus/latest/migration/),
  [LTS policy](https://prometheus.io/docs/introduction/release-cycle/), and
  [3.13.6 security fixes](https://github.com/prometheus/prometheus/releases/tag/v3.13.6).
- Grafana 13 automatically migrates dashboards and folders into unified
  storage. Older versions read stale legacy tables after this migration;
  a rollback requires the original database backup. Grafana's upgrade guide
  recommends updating the previous release line and any plugins before major
  transitions, and rehearsing on copied data. The demo uses only built-in
  Grafana panels, provisioned file dashboards and a Prometheus datasource,
  not external plugins or Git Sync. Read
  [upgrade to v13](https://grafana.com/docs/grafana/latest/upgrade-guide/upgrade-v13/upgrade-v13.0/)
  and [v13.4 upgrade notes](https://grafana.com/docs/grafana/latest/upgrade-guide/upgrade-v13/upgrade-v13.4/).
  The old Grafana image was 10.4.2, so direct migration of arbitrary customized
  user data is not guaranteed by a simple test marker. Stage intermediate
  patches/releases if your copied-data rehearsal requires them.

## Compatibility checks

The [Upstream volume compatibility workflow](../.github/workflows/upstream-volume-upgrade.yml)
initializes a **new private test project** using the four previous images,
persists a PostgreSQL marker row, a Redis RDB key, a Grafana dashboard, and a
Prometheus self-scrape. It stops (without deleting volumes), switches to the
candidate images, verifies exact versions, and reads back all four markers,
including a query at the **old** Prometheus sample timestamp. It archives
the logs and reports and deletes only its own test-project volumes on exit.
Check the actual workflow result, not merely the presence of the script.

The regular Docker Compose smoke also tests a fresh complete model lifecycle,
monitor-triggered challengers, serving/registry consistency, real Redis and
PostgreSQL state, genuine Prometheus metrics, and real authenticated Grafana
dashboard rendering. The dependency/container workflow reports fixable and
unfixed vulnerabilities independently.
