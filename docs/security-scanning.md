# Dependency and container security checks

The GitHub workflow **Dependency and container security** runs on pushes, pull
requests and manual dispatches. It builds the real Compose images, pulls the
external service images and scans those local images without starting services
or deploying resources.

- **pip-audit 2.9.0** checks the fully resolved installed Python package inventory
  for each locally built service independently. It reports all known advisories, including transitive dependencies, and blocks
  advisories with a published fix (pip-audit is not severity-based).
- **Trivy 0.74.0**, pinned to an immutable registry digest, checks OS and
  language libraries in each Compose image archive. It reports all published severities, and the separate policy gate blocks
  HIGH and CRITICAL findings with a published patched version.
- Scanner errors, missing images and failed inventory extraction fail the job;
  advisory reports and errors are retained for review. No ignored CVEs,
  severity downgrades, ignore-unfixed option or blanket success overrides are
  configured. Unfixed findings remain visible and must be reviewed for
  exposure and compensating controls; they are not counted as a clean scan.
  A future exception needs a narrow CVE/package/version scope,
  documented evidence, owner and expiration before changing this workflow.
- The reports identify the exact locally scanned image IDs and report package
  versions. The job requires read-only repository permissions, uses no
  deployment secrets, and does not expose Docker's socket to the scanner.
- The artifact `dependency-and-image-security` contains a status table
  (`summary.tsv`), per-service Python inventories, JSON advisories and logs.
  A nonzero policy exit means fixable targeted findings or a scanner/report error; inspect the logs and reports,
  rather than assuming the image is secure.

Run the same workflow entry point locally with Docker Engine, Docker Compose v2
(supporting additional build contexts), Python 3.10+, a network connection to
the package/registry and vulnerability databases, and an isolated auditor:

```sh
python3 -m venv /tmp/mlops-security-audit
/tmp/mlops-security-audit/bin/python -m pip install pip-audit==2.9.0
PATH="/tmp/mlops-security-audit/bin:$PATH" bash scripts/security_scan.sh
```

The scanner database refreshes against upstream feeds. Results vary over time
and with mutable upstream image/dependency versions. A pass provides a dated
known-vulnerability check, not a guarantee against undisclosed vulnerabilities.
No cloud resources are required.
