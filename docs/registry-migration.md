# Upgrade the existing local registry without deleting volumes

A clean checkout starts normally with the supported MLflow 3 line. The
production pointer is the **champion alias**; the former
`/reload?stage=Production` remains compatible and refers only to the champion.
Challengers are recorded as model versions with the `candidate_status` tag;
only independently confirmed winners change the alias. Existing champion
lineage remains mandatory. New artifacts use SKOPS, with the two XGBoost
classes used by the checked-in pipeline explicitly allow-listed.

If you have an existing Compose project from the MLflow 2 release, do not run
`docker compose down -v` or start the upgraded stack automatically.
The [official MLflow schema upgrade guide](https://mlflow.org/docs/latest/self-hosting/migration/)
requires coordinated writer shutdown and backups before running 3.19 schema
migrations. These are manual local operations on **your verified Compose project**:

1. Stop writers (training, serving, retraining, monitoring, simulator) and
   MLflow; retain the database, artifact volume and exact old checkout. Check
   the old registry in advance and record the actual Production model version,
   its run ID, expected prediction outputs, and holdout lineage tags. Do not
   guess the newest version.
2. Back up PostgreSQL with `pg_dump` / `pg_dumpall` and the artifact volume
   with your established filesystem backup tooling. Verify restoration on an
   **independent test project** before migrating the real database. Never run
   the backup or restore shell commands against a different project by accident.
3. With PostgreSQL running and writers stopped, build the new images. Run
   `mlflow db upgrade <existing-backend-store-uri>` using the new MLflow
   image, the existing database URI with explicit `postgresql+psycopg2://`
   driver scheme, and the correct Compose network. Do not
   put database credentials into shell history or commit them. Consult the
   official 3.19 guide for databases containing trace analytics data.
4. Start only MLflow. Use the included explicit alias migration preview:
   `docker compose --project-name "$STACK_PROJECT" run --rm --no-deps training python migrate_registry.py --version VERIFIED_VERSION`.
   If the preview says `ready_to_migrate`, and the version matches the
   previous Production model you verified, repeat with `--apply`. The tool
   refuses to adopt challengers or overwrite a different champion alias.
   It requires compatible holdout lineage and does not delete or rewrite any
   existing version or artifact. Run this only with writers stopped.
5. Start the remaining services and verify the same champion version, input
   payload probabilities and fresh holdout cutoff before allowing automated
   retraining. A legacy cloudpickle artifact may still be read by MLflow only
   if it is from the original, independently trusted local registry. Never
   ingest external models or metadata into this unauthenticated demo; file
   formats alone are not a trust boundary. New models use SKOPS, but MLflow
   consumes the artifact's own trusted-type metadata, so do not treat
   SKOPS as a substitute for artifact provenance or access controls.
6. If the migration fails, stop upgraded services and preserve old backups.
   Restore them to an independent old-version project to validate recovery;
   do not try to downgrade the upgraded database in place.

The upgrade code and local lifecycle tests exercise fresh SQLite registration,
alias lookup/hot reload, challenger gating, and refusal to overwrite an
existing model history whose alias is absent. A disposable SQLite database initialized with MLflow 2.13.2 was upgraded
to 3.19.0; the explicit alias operation was idempotent and preserved
model version 1, lineage tags, and a six-row probability vector exactly
within numpy allclose tolerances. This is synthetic local evidence; it does
not establish that a real user’s persisted PostgreSQL database/volumes have
been migrated.
