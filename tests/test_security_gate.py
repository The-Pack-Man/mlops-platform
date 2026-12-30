from collections import Counter
from datetime import date
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.security_gate import FIELDS, baseline_for, compare, evaluate, findings, main


class GateTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.report = Path(self.directory.name) / "report.json"
        self.baseline = Path(self.directory.name) / "baseline.json"
        self.vuln = {"VulnerabilityID": "CVE-2026-1", "PkgName": "example", "InstalledVersion": "1",
                     "Severity": "CRITICAL", "FixedVersion": "2", "PkgPath": "bin/tool"}
        self.payload = {"SchemaVersion": 2, "Results": [
            {"Target": "bin/tool", "Type": "gobinary", "Class": "lang-pkgs", "Vulnerabilities": [self.vuln]}]}
        self.write(self.payload)
        self.original = findings(self.report, "trivy")
        self.policy = {
            "schema": 1, "fields": list(FIELDS), "approved_utc": "2026-12-30",
            "expires_utc": "2027-01-29", "owner": "maintainer", "rationale": "test",
            "source_commit": "abc", "source_run": "1", "source_artifact": "2",
            "services": {"example": {"image": "example:1", "trivy": self.original}},
        }
        self.baseline.write_text(json.dumps(self.policy))

    def write(self, payload):
        self.report.write_text(json.dumps(payload))

    def allowed(self, today=date(2026, 12, 31), image="example:1"):
        return baseline_for(self.baseline, "example", image, "trivy", today=today)

    def test_known_unexpired_and_reports_unchanged(self):
        before = self.report.read_bytes()
        accepted, new, absent = compare(findings(self.report, "trivy"), self.allowed())
        self.assertEqual(accepted.total(), 1)
        self.assertFalse(new or absent)
        self.assertEqual(self.report.read_bytes(), before)
        self.assertEqual(evaluate(self.report, "trivy"), (1, 1, 1))

    def test_changed_fields_fail(self):
        for field, value in (("Severity", "HIGH"), ("InstalledVersion", "1.1"), ("FixedVersion", ""),
                             ("PkgPath", "bin/another"), ("VulnerabilityID", "CVE-2026-2")):
            with self.subTest(field=field):
                changed = dict(self.vuln, **{field: value})
                self.payload["Results"][0]["Vulnerabilities"] = [changed]
                self.write(self.payload)
                self.assertEqual(compare(findings(self.report, "trivy"), self.allowed())[1].total(), 1)

    def test_new_unfixed_and_duplicate_fail(self):
        for additional in (dict(self.vuln, VulnerabilityID="CVE-NEW", FixedVersion=""), self.vuln):
            self.payload["Results"][0]["Vulnerabilities"] = [self.vuln, additional]
            self.write(self.payload)
            self.assertEqual(compare(findings(self.report, "trivy"), self.allowed())[1].total(), 1)

    def test_new_fix_for_previously_unfixed_fails(self):
        self.payload["Results"][0]["Vulnerabilities"] = [dict(self.vuln, FixedVersion="")]
        self.write(self.payload)
        self.policy["services"]["example"]["trivy"] = findings(self.report, "trivy")
        self.baseline.write_text(json.dumps(self.policy))
        self.write({"SchemaVersion": 2, "Results": [{**self.payload["Results"][0], "Vulnerabilities": [self.vuln]}]})
        self.assertEqual(compare(findings(self.report, "trivy"), self.allowed())[1].total(), 1)

    def test_expired_missing_wrong_image_and_malformed_rejected(self):
        with self.assertRaises(ValueError):
            self.allowed(today=date(2027, 1, 29))
        with self.assertRaises(ValueError):
            self.allowed(image="wrong:1")
        self.baseline.unlink()
        with self.assertRaises(OSError):
            self.allowed()
        self.baseline.write_text("{}")
        with self.assertRaises(KeyError):
            self.allowed()

    def test_python_new_unfixed_and_fixable(self):
        payload = {"dependencies": [{"name": "example", "version": "1",
                                      "vulns": [{"id": "GHSA-1", "fix_versions": []},
                                                {"id": "GHSA-2", "fix_versions": ["2"]}]}]}
        self.write(payload)
        self.assertEqual(evaluate(self.report, "pip-audit"), (2, 2, 1))
        self.assertEqual(compare(findings(self.report, "pip-audit"), Counter())[1].total(), 2)

    def test_skipped_or_malformed_report(self):
        for payload, scanner in (({"dependencies": [{"name": "example", "skip_reason": "unavailable"}]}, "pip-audit"),
                                 ({"SchemaVersion": 2, "Results": []}, "trivy"),
                                 ({"SchemaVersion": 2, "Results": [{"Target": "x"}]}, "trivy")):
            self.write(payload)
            with self.assertRaises((ValueError, KeyError)):
                findings(self.report, scanner)

    def test_complete_clean_report(self):
        self.payload["Results"][0]["Vulnerabilities"] = None
        self.write(self.payload)
        self.assertEqual(evaluate(self.report, "trivy"), (0, 0, 0))
        self.assertEqual(compare(findings(self.report, "trivy"), self.allowed())[2].total(), 1)

    def test_scanner_error_fails_even_with_matching_report(self):
        argv = ["security_gate.py", "trivy", str(self.report), "--baseline", str(self.baseline),
                "--service", "example", "--image", "example:1", "--scanner-exit", "3"]
        with patch("sys.argv", argv):
            self.assertEqual(main(), 2)


if __name__ == "__main__":
    unittest.main()
