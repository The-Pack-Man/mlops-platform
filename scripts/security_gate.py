"""Evaluate reports separately from scanner success, without suppressing findings."""
import argparse
import json
import sys
from pathlib import Path


def evaluate(path: Path, scanner: str) -> tuple[int, int, int]:
    report = json.loads(path.read_text())
    if scanner == "pip-audit":
        dependencies = report["dependencies"]
        if not isinstance(dependencies, list) or not dependencies:
            raise ValueError("missing dependency inventory")
        findings = []
        for dependency in dependencies:
            if dependency.get("skip_reason"):
                raise ValueError(f"unaudited dependency: {dependency['name']}")
            for v in dependency["vulns"]:
                findings.append((True, bool(v["fix_versions"])))
    else:
        if report["SchemaVersion"] != 2 or not isinstance(report["Results"], list):
            raise ValueError("missing or invalid Trivy scan results")
        if not report["Results"]:
            raise ValueError("empty Trivy scan results")
        findings = [
            (v["Severity"] in {"HIGH", "CRITICAL"}, bool(v.get("FixedVersion")))
            for result in report["Results"]
            for v in (result.get("Vulnerabilities") or [])
        ]
    targeted = sum(target for target, _ in findings)
    actionable = sum(target and fixable for target, fixable in findings)
    return len(findings), targeted, actionable


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("scanner", choices=("pip-audit", "trivy"))
    parser.add_argument("report", type=Path)
    parser.add_argument("--scanner-exit", type=int, default=0)
    args = parser.parse_args()
    try:
        total, targeted, actionable = evaluate(args.report, args.scanner)
        if args.scanner == "pip-audit" and args.scanner_exit != int(total > 0):
            raise ValueError("pip-audit exit status does not match vulnerability report")
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Scan report error: {error}", file=sys.stderr)
        return 2
    print(f"total findings={total}, targeted findings={targeted}, "
          f"fixable targeted findings={actionable}, "
          f"targeted without fix={targeted - actionable}")
    return int(actionable > 0)


if __name__ == "__main__":
    raise SystemExit(main())
