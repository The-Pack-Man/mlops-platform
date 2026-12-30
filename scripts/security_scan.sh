#!/usr/bin/env bash
# Audit the exact locally built/pulled Compose images, without starting the stack.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

# Official Trivy 0.74.0 multiarch manifest, immutable registry digest.
readonly scanner='ghcr.io/aquasecurity/trivy:0.74.0@sha256:62b1e65e8869bc4b4c6aa4fa2b21595256c7c2f6018a9d9ad61caf87187c1969'
readonly project='mlops-security'
report_dir="$PWD/security-reports"
mkdir -p "$report_dir"
# Use a private temporary directory for the image archive and scanner database.
work_dir="$(mktemp -d)"
trap 'rm -rf "$work_dir"' EXIT
mkdir -p "$work_dir/cache"
command -v pip-audit >/dev/null
pip-audit --version
docker pull "$scanner"

compose=(docker compose --project-name "$project" -f docker-compose.yml)
"${compose[@]}" config --quiet
"${compose[@]}" build --pull
"${compose[@]}" pull --ignore-buildable
# The resolved Compose config is the source of truth; no hardcoded image list.
"${compose[@]}" config --format json > "$work_dir/compose.json"
python3 - "$work_dir/compose.json" <<'PY' > "$work_dir/images.tsv"
import json, sys
config = json.load(open(sys.argv[1], encoding="utf-8"))
for name, service in sorted(config["services"].items()):
    # Compose names unnamed build images <project>-<service>.
    image = service.get("image") or f"{config['name']}-{name}"
    print(name, image, "python" if "build" in service else "image", sep="\t")
PY
test -s "$work_dir/images.tsv"

# All built services in this project are Python images. Audit their exact
# resolved package versions, including transitive dependencies and pip/setuptools.
# Leave all reports and collect all service findings before returning failure.
status=0
printf 'service\timage_id\tpython_policy_exit\tcontainer_policy_exit\n' > "$report_dir/summary.tsv"
while IFS=$'\t' read -r service image kind; do
    echo "::group::Security scan: $service ($image)"
    image_id="$(docker image inspect --format '{{.Id}}' "$image")"
    python_status='n/a'
    container_status=0
    if [[ "$kind" == "python" ]]; then
        python_status=0
        rm -f "$report_dir/$service-pip-audit.json"
        if docker run --rm --network none --entrypoint python "$image_id" \
            -m pip list --format=freeze > "$report_dir/$service-requirements.txt" &&
            test -s "$report_dir/$service-requirements.txt"; then
            # No resolver needed: this inventory came from that actual image.
            pip-audit --cache-dir "$work_dir/pip-audit-cache" --strict --disable-pip --no-deps \
                -r "$report_dir/$service-requirements.txt" --format json \
                --output "$report_dir/$service-pip-audit.json" \
                > "$report_dir/$service-pip-audit.log" 2>&1 || python_status=$?
            # pip-audit returns 1 for vulnerability findings. A valid strict
            # JSON report is needed to distinguish findings from scanner errors.
            if [[ "$python_status" == 0 || "$python_status" == 1 ]]; then
                audit_exit=$python_status
                python_status=0
                python3 scripts/security_gate.py pip-audit "$report_dir/$service-pip-audit.json" --scanner-exit "$audit_exit" --baseline security-baseline.json --service "$service" --image "$image" \
                    | tee -a "$report_dir/$service-pip-audit.log" || python_status=$?
            fi
        else
            python_status=1
            echo 'Failed to extract installed Python dependencies' >&2
        fi
        if [[ "$python_status" != 0 ]]; then status=1; fi
    fi

    # Scan an immutable local image ID from an image archive; never give the
    # scanner access to the Docker socket, host credentials or repository.
    rm -f "$report_dir/$service-trivy.json"
    if docker image save -o "$work_dir/image.tar" "$image_id"; then
        docker run --rm --user "$(id -u):$(id -g)" \
            --volume "$work_dir/cache:/cache" \
            --volume "$work_dir/image.tar:/image.tar:ro" \
            --volume "$report_dir:/reports" \
            "$scanner" image --cache-dir /cache --input /image.tar \
            --scanners vuln --pkg-types os,library \
            --exit-code 0 --format json \
            --output "/reports/$service-trivy.json" \
            > "$report_dir/$service-trivy.log" 2>&1 || container_status=$?
        if [[ "$container_status" == 0 ]]; then
            python3 scripts/security_gate.py trivy "$report_dir/$service-trivy.json" --baseline security-baseline.json --service "$service" --image "$image" \
                | tee -a "$report_dir/$service-trivy.log" || container_status=$?
        fi
    else
        container_status=1
        echo 'Failed to archive local image' >&2
    fi
    rm -f "$work_dir/image.tar"
    if [[ "$container_status" != 0 ]]; then status=1; fi
    printf '%s\t%s\t%s\t%s\n' "$service" "$image_id" "$python_status" "$container_status" \
        >> "$report_dir/summary.tsv"
    echo "::endgroup::"
done < "$work_dir/images.tsv"
cat "$report_dir/summary.tsv"
if (( status != 0 )); then
    echo 'Security checks failed: review per-service JSON reports and logs.' >&2
fi
exit "$status"
