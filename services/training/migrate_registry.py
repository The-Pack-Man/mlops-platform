"""Explicitly adopt one verified legacy Production model as the champion alias.

Run only after backing up the old database and artifact volume. Never changes
existing champion aliases, candidate tags, historical stages or model payloads.
"""
import argparse
import os

from mlflow import MlflowClient

PROTOCOL = "id_mod5_train234_select1_confirm0_v2"
REQUIRED_TAGS = ("clean_guardrail_max_id", "evaluated_drift_max_id")


def migrate(client, model_name: str, version: str, *, apply: bool = False):
    candidate = client.get_model_version(model_name, version)
    if candidate.current_stage != "Production":
        raise ValueError("Select the verified legacy Production version, not a challenger")
    if candidate.tags.get("holdout_protocol") != PROTOCOL:
        raise ValueError("Legacy version lacks compatible holdout lineage")
    for key in REQUIRED_TAGS:
        if int(candidate.tags[key]) <= 0:
            raise ValueError(f"Invalid lineage tag: {key}")
    existing = client.get_registered_model(model_name).aliases.get("champion")
    if existing is not None:
        if str(existing) != str(version):
            raise ValueError("Refusing to replace an existing different champion alias")
        return "already_migrated"
    if apply:
        client.set_registered_model_alias(model_name, "champion", version)
        return "migrated"
    return "ready_to_migrate"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True, help="Version explicitly verified in legacy registry")
    parser.add_argument("--model-name", default=os.getenv("MODEL_NAME", "loan_default_model"))
    parser.add_argument("--apply", action="store_true", help="Create the alias after previewing")
    args = parser.parse_args()
    client = MlflowClient(os.environ["MLFLOW_TRACKING_URI"])
    print(migrate(client, args.model_name, args.version, apply=args.apply))


if __name__ == "__main__":
    main()
