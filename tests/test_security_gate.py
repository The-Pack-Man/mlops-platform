import json
import tempfile
import unittest
from pathlib import Path

from scripts.security_gate import evaluate


class GateTests(unittest.TestCase):
    def evaluate_report(self, payload, scanner):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "report.json"
            report.write_text(json.dumps(payload))
            return evaluate(report, scanner)

    def test_python_advisories_include_unfixed_and_fixable(self):
        payload = {"dependencies": [{"name": "example", "vulns": [
            {"fix_versions": []}, {"fix_versions": ["2.0"]},
        ]}]}
        self.assertEqual(self.evaluate_report(payload, "pip-audit"), (2, 2, 1))

    def test_image_gate_targets_only_fixable_high_critical(self):
        payload = {"SchemaVersion": 2, "Results": [{"Vulnerabilities": [
            {"Severity": "HIGH", "FixedVersion": ""},
            {"Severity": "CRITICAL", "FixedVersion": "2"},
            {"Severity": "MEDIUM", "FixedVersion": "1"},
        ]}]}
        self.assertEqual(self.evaluate_report(payload, "trivy"), (3, 2, 1))

    def test_reject_skipped_dependency(self):
        with self.assertRaises(ValueError):
            self.evaluate_report({"dependencies": [
                {"name": "example", "skip_reason": "unavailable"},
            ]}, "pip-audit")

    def test_reject_empty_image_report(self):
        with self.assertRaises(ValueError):
            self.evaluate_report({"SchemaVersion": 2, "Results": []}, "trivy")

    def test_allow_complete_clean_report(self):
        payload = {"SchemaVersion": 2, "Results": [{"Vulnerabilities": None}]}
        self.assertEqual(self.evaluate_report(payload, "trivy"), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
