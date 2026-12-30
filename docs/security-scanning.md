# Dependency and container security checks

The GitHub workflow **Dependency and container security** runs on pushes, pull
requests and manual dispatches. It builds the real Compose images, pulls the
external service images and scans those local images without starting services
or deploying resources.

- **pip-audit 2.9.0** checks the fully resolved installed Python inventory for each locally built service, including transitive dependencies. All advisories are targeted, including those without a published fix.
- **Trivy 0.74.0**, pinned to an immutable registry digest, checks OS and language libraries in every Compose image archive. All severities are reported; HIGH and CRITICAL vulnerabilities are targeted, including those without a published fix.
- The policy gate rejects all new or changed targeted findings relative to the temporary, explicitly approved local-demo baseline described below. It rejects invalid/missing/expired baselines and missing/malformed reports. Raw JSON reports are not altered; no ignored CVEs, severity downgrades, ignore-unfixed option or blanket success overrides are configured.
- The reports identify the exact locally scanned image IDs and report package
  versions. The job requires read-only repository permissions, uses no
  deployment secrets, and does not expose Docker's socket to the scanner.
- The artifact `dependency-and-image-security` contains a status table
  (`summary.tsv`), per-service Python inventories, JSON advisories and logs.
  A nonzero policy exit means unapproved targeted findings, baseline expiration or a scanner/report error; inspect the logs and reports,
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

## Initial audit (2026-12-30 UTC)

[GitHub Actions run 52665774265](https://github.com/The-Pack-Man/mlops-platform/actions/runs/52665774265)
built all seven application images, pulled all four upstream runtime images,
and completed both scanners. Its gate **failed on findings**, not on a tool or
build error. The [44-file report artifact](https://github.com/The-Pack-Man/mlops-platform/actions/runs/52665774265/artifacts/18205088325)
records exact installed package versions, image IDs, advisory IDs and fixes
(artifact expires 2027-01-06).

| Image | pip-audit total / fixable | Trivy total / HIGH or CRITICAL / fixable HIGH or CRITICAL |
|---|---:|---:|
| base, data simulator, monitoring, training (each) | 56 / 42 | 471 / 107 / 27 |
| MLflow | 54 / 40 | 469 / 107 / 27 |
| retraining and serving (each) | 67 / 49 | 482 / 113 / 30 |
| Grafana | n/a | 448 / 164 / 163 |
| Prometheus | n/a | 321 / 139 / 133 |
| PostgreSQL | n/a | 79 / 33 / 33 |
| Redis | n/a | 43 / 13 / 13 |

Counts are per-image findings, not unique vulnerabilities across the stack;
inherited libraries are repeated. In each base-derived Python image,
`requests==2.32.3` was affected by PYSEC-2026-1872 and PYSEC-2026-2275.
The initial base image used pip 24.0, with six published fixes
(PYSEC-2026-196, -1795, -1796, -2875, -2876, -3721).
Candidate narrow remediation pins requests 2.33.0 and pip 26.3.1. Individual
package audits found no known advisories at these updated versions; integration
CI must rebuild and verify the resulting images.

Remaining blocker examples from the original reports:

- MLflow 2.13.2 has 42 Python advisories (29 with published fixes) and its
  current version also constrains protobuf and PyArrow below fixed versions.
  Moving to a modern MLflow release requires testing model registration and
  deployment lifecycle changes, including deprecated registry-stage APIs.
- FastAPI 0.111.0 pins Starlette 0.37.2 (seven fixable advisories in serving and
  retraining). Upgrading to a compatible modern framework requires lifecycle
  and API validation; setuptools is currently capped for MLflow's deprecated
  pkg_resources dependency.
- Grafana 10.4 and Prometheus 2.51 are old release lines; replacing them with
  supported major releases needs a dashboard, provisioning and scrape
  compatibility test. Freshly pulled PostgreSQL 15 and Redis 7 images also
  contained findings, so a simple refresh does not demonstrate remediation.
- Some advisories have no published fix (for example Pillow and orjson in the
  audited images); those remain reported even when not part of the fixable gate.

The existing demo binds exposed web ports to loopback, but this limits access
rather than eliminating vulnerabilities in software and its inputs. The stack
is for local educational use and is **not production-security-ready**. Do not
deploy publicly or merge on the assumption that scanning equals remediation.

The newer framework/image migration is documented in [registry migration](registry-migration.md) and [upstream image upgrades](upstream-upgrades.md). The initial audit above remains historical evidence, not the latest scan.

### Framework/platform migration interim audit

[Run 52678480248](https://github.com/The-Pack-Man/mlops-platform/actions/runs/52678480248)
scanned all eleven updated images and retained an [artifact with 44 reports](https://github.com/The-Pack-Man/mlops-platform/actions/runs/52678480248/artifacts/18210173602).

- Each of seven Python image inventories now contained **zero published-fix
  advisories** and one advisory without a fix (Pillow 13.0.0,
  GHSA-rr9w-vmjp-9cg9). This is not a claim of zero known vulnerabilities.
- Base-derived and MLflow image fixable HIGH/CRITICAL Trivy findings dropped
  to one each (setuptools 70.3.0, CVE-2025-47273), even though installed
  setuptools was already patched. Python 3.11's bundled setuptools wheel
  can coexist with its newer installed package. The follow-up switches to
  the official Python 3.12.16 slim image; [Python 3.12 removed that bundled
  wheel](https://docs.python.org/3.12/whatsnew/3.12.html) upstream. No scanner
  rule is changed and final CI must verify remediation.
- Grafana 13.4.1: 98 fixable HIGH/CRITICAL findings (from 163);
  Prometheus 3.13.7 LTS: 12 (from 133); Redis 8.12.2: 9 (from 13);
  PostgreSQL 15.20: 33 (unchanged, including 30 in the image's Go-built
  gosu helper). Counts are per-image entries, not deduplicated CVEs.
- Grafana and Prometheus include vendor-compiled Go binaries still using
  affected runtime/toolchain versions. The available patched Go versions
  in the scanner do not make a compatible rebuilt vendor image available
  automatically. The current Redis and PostgreSQL Alpine layers also
  include package-level findings. We retain official images rather than
  removing bundled binaries or disabling findings. Do not deploy these
  builds as production; use the full reports to assess applicability and
  monitor upstream fixed images.

## Temporary local-demo baseline

The owner explicitly approved a temporary risk baseline on **2026-12-30 UTC** to publish this educational portfolio, not to assert that it is remediated. The exception expires at **00:00 UTC on 2027-01-29** (30 days); expiration fails the security job. Maintainer **The-Pack-Man** owns review and removal. The [source audit run](https://github.com/The-Pack-Man/mlops-platform/actions/runs/52679354865) at commit `1cde7cb20cfab6424df7c2b56aa335a893454c25` retained the [original 44-file artifact](https://github.com/The-Pack-Man/mlops-platform/actions/runs/52679354865/artifacts/18210563171) (seven-day retention). The tracked machine-readable `security-baseline.json` preserves the exact targeted fingerprints of that scan permanently in repository history.

| Service(s) | Python total / fixable | Trivy HIGH/CRITICAL total / fixable |
|---|---:|---:|
| base, data_simulator, mlflow, monitoring, retraining, serving, training (each) | 1 / 0 | 70 / 1 |
| Grafana | n/a | 98 / 98 |
| Prometheus | n/a | 12 / 12 |
| PostgreSQL | n/a | 33 / 33 |
| Redis | n/a | 9 / 9 |

Counts are per-image entries, not distinct CVEs. Python's installed setuptools is 84.1.0 but Trivy still detects 70.3.0 (CVE-2025-47273) after the Python 3.12 migration; the older package's origin remains unverified. Pillow 13.0.0 (GHSA-rr9w-vmjp-9cg9) remains without a fix. PostgreSQL's helper `usr/local/bin/gosu` includes **CRITICAL CVE-2025-68121**, Go stdlib v1.24.6, with published Go fixes 1.24.13, 1.25.7 and 1.26.0-rc.3; no compatible rebuilt helper/vendor image has been verified. This is a known unresolved vulnerability, not a finding dismissed as unreachable. The additional vendor image findings are recorded in full; patched source dependencies do not necessarily imply a vetted patched vendor build.

Each exact baseline row is scoped by Compose service and image reference; it includes scanner-specific target/location, class/type, advisory ID, affected package and version, package path and PURL if provided, severity, fixed version(s), and status. Matching is count-aware, with no wildcards or automatic baseline generation. A new advisory (including an unfixed Python or HIGH/CRITICAL container advisory), any fingerprint change including severity/version/fix, or extra copy blocks. Lower-severity container findings remain visible but are not gate targets. Existing matches and absent rows are recorded in logs; the raw scanner reports are preserved. A passing policy means no unapproved targeted regression on the date of scanning, **not that vulnerabilities have been fixed**.

Only local synthetic data and loopback-bound services are in scope. Do not publicly expose or run in a cloud environment under this acceptance. The maintainer must review at least weekly, and before expiration: inspect the full fresh artifact, check vendor release/security updates and patched package availability, validate candidate fixes with the full Compose lifecycle and migration tests, and remove absent fingerprints. No automatic renewal or new findings are accepted by CI; a changed or expired baseline requires explicit maintainer review and a separately documented decision. Treat the critical helper finding as a priority. Do not use this baseline as approval for production or handling sensitive input.
