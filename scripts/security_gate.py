"""Report all findings and gate regressions against an explicitly approved baseline."""
import argparse
from collections import Counter
from datetime import date, datetime, timezone
import json
import sys
from pathlib import Path

SEVERITIES = {"UNKNOWN", "LOW", "MEDIUM", "HIGH", "CRITICAL"}
TARGETED = {"HIGH", "CRITICAL"}
FIELDS = ("target", "class", "type", "id", "package", "installed", "path",
          "purl", "severity", "fix", "status")


def string(value, *, empty=False):
    if not isinstance(value, str) or (not empty and not value.strip()):
        raise ValueError("invalid finding field")
    return value


def findings(path: Path, scanner: str):
    """Return every finding, with stable location-aware fingerprints."""
    report = json.loads(path.read_text())
    rows = []
    if scanner == "pip-audit":
        dependencies = report["dependencies"]
        if not isinstance(dependencies, list) or not dependencies:
            raise ValueError("missing dependency inventory")
        for dep in dependencies:
            if dep.get("skip_reason"):
                raise ValueError(f"unaudited dependency: {dep['name']}")
            name, version = string(dep["name"]), string(dep["version"])
            if not isinstance(dep["vulns"], list):
                raise ValueError("invalid Python advisories")
            for v in dep["vulns"]:
                fixes = v["fix_versions"]
                if not isinstance(fixes, list):
                    raise ValueError("invalid Python fix versions")
                fix = ", ".join(sorted(string(x) for x in fixes))
                rows.append(("installed-distribution", "python", "pip-audit",
                             string(v["id"]), name, version, "", "",
                             "UNRATED", fix, ""))
    elif scanner == "trivy":
        if report["SchemaVersion"] != 2 or not isinstance(report["Results"], list) or not report["Results"]:
            raise ValueError("missing, empty or invalid Trivy scan results")
        for result in report["Results"]:
            target, cls, kind = (string(result[k]) for k in ("Target", "Class", "Type"))
            vulns = result.get("Vulnerabilities")
            if vulns is not None and not isinstance(vulns, list):
                raise ValueError("invalid container vulnerabilities")
            for v in vulns or []:
                severity = string(v["Severity"])
                if severity not in SEVERITIES:
                    raise ValueError(f"unknown severity: {severity}")
                rows.append((target, cls, kind, string(v["VulnerabilityID"]),
                             string(v["PkgName"]), string(v["InstalledVersion"]),
                             string(v.get("PkgPath", ""), empty=True),
                             string(v.get("PkgIdentifier", {}).get("PURL", ""), empty=True),
                             severity, string(v.get("FixedVersion", ""), empty=True),
                             string(v.get("Status", ""), empty=True)))
    else:
        raise ValueError("unknown scanner")
    return rows


def targeted(row):
    return row[8] in TARGETED or row[8] == "UNRATED"


def evaluate(path: Path, scanner: str) -> tuple[int, int, int]:
    rows = findings(path, scanner)
    return len(rows), sum(map(targeted, rows)), sum(targeted(r) and bool(r[9]) for r in rows)


def baseline_for(path, service, image, scanner, *, today=None):
    baseline = json.loads(path.read_text())
    if baseline["schema"] != 1 or baseline["fields"] != list(FIELDS):
        raise ValueError("invalid baseline schema")
    for key in ("owner", "rationale", "source_commit", "source_run", "source_artifact"):
        string(baseline[key])
    approved = date.fromisoformat(baseline["approved_utc"])
    expires = date.fromisoformat(baseline["expires_utc"])
    now = today or datetime.now(timezone.utc).date()
    if not approved <= now < expires or not 0 < (expires - approved).days <= 30:
        raise ValueError("security baseline expired, not yet active, or longer than 30 days")
    # Validate the whole document, not just the requested entry.
    services = baseline["services"]
    if not isinstance(services, dict) or not services:
        raise ValueError("invalid baseline services")
    for name, scope in services.items():
        string(name)
        string(scope["image"])
        if set(scope) - {"image", "pip-audit", "trivy"} or "trivy" not in scope:
            raise ValueError("invalid baseline scanner scope")
        for kind in set(scope) - {"image"}:
            if not isinstance(scope[kind], list):
                raise ValueError("invalid baseline finding list")
            for row in scope[kind]:
                if not isinstance(row, list) or len(row) != len(FIELDS):
                    raise ValueError("invalid baseline fingerprint")
                for i, value in enumerate(row):
                    string(value, empty=i in {6, 7, 9, 10})
                if not targeted(row) or ((kind == "pip-audit") != (row[8] == "UNRATED")):
                    raise ValueError("invalid baseline severity")
    scope = services[service]
    if scope["image"] != image:
        raise ValueError("baseline scoped to a different image reference")
    return Counter(map(tuple, scope[scanner]))


def compare(rows, allowed):
    actual = Counter(r for r in rows if targeted(r))
    return actual & allowed, actual - allowed, allowed - actual


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("scanner", choices=("pip-audit", "trivy"))
    parser.add_argument("report", type=Path)
    parser.add_argument("--scanner-exit", type=int, default=0)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--service", required=True)
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    try:
        rows = findings(args.report, args.scanner)
        if args.scanner_exit != (int(bool(rows)) if args.scanner == "pip-audit" else 0):
            raise ValueError("scanner exit status does not match report")
        allowed = baseline_for(args.baseline, args.service, args.image, args.scanner)
        accepted, new, absent = compare(rows, allowed)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"Scan report/baseline error: {error}", file=sys.stderr)
        return 2
    n = sum(map(targeted, rows))
    fixable = sum(targeted(r) and bool(r[9]) for r in rows)
    print(f"total findings={len(rows)}, targeted findings={n}, fixable targeted findings={fixable}, "
          f"targeted without fix={n - fixable}; accepted known={accepted.total()}, "
          f"unapproved new/changed={new.total()}, absent baseline={absent.total()}")
    for label, entries in (("ACCEPTED KNOWN RISK", accepted), ("BLOCKING NEW/CHANGED", new),
                           ("ABSENT - review for removal", absent)):
        for row, count in sorted(entries.items()):
            print(label, count, json.dumps(dict(zip(FIELDS, row)), sort_keys=True))
    if accepted:
        print("Known vulnerabilities remain; this is a local-demo-only risk acceptance, not a clean scan.")
    return int(bool(new))


if __name__ == "__main__":
    raise SystemExit(main())
