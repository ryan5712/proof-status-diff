"""End-to-end tests using synthetic snapshots only."""

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOLVED = "solved.json"
OPEN = "open_review.json"
COMMUNITY = "community_review.json"


def read(folder, name="manifest.json"):
    return json.loads((folder / name).read_bytes())


def encode(obj):
    return (json.dumps(obj, indent=2) + "\n").encode()


def write_manifest(folder, manifest):
    (folder / "manifest.json").write_bytes(encode(manifest))


def replace(folder, name, obj):
    body = obj if isinstance(obj, bytes) else encode(obj)
    (folder / name).write_bytes(body)
    manifest = read(folder)
    manifest["files"][name].update(bytes=len(body), sha256=hashlib.sha256(body).hexdigest())
    write_manifest(folder, manifest)


class DiffTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.before, self.after = (shutil.copytree(ROOT / "examples" / side, Path(temp.name) / side)
                                   for side in ("before", "after"))

    def run_cli(self, *paths, fmt="json"):
        return subprocess.run(
            [sys.executable, "-I", "-B", ROOT / "proof_status_diff.py",
             *(paths or (self.before, self.after)), "--format", fmt],
            capture_output=True, text=True, encoding="utf-8", env={}, timeout=15,
        )

    def output(self, *paths, fmt="json"):
        proc = self.run_cli(*paths, fmt=fmt)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, "")
        return json.loads(proc.stdout) if fmt == "json" else proc.stdout

    def invalid(self, message, *paths):
        proc = self.run_cli(*paths)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertIn(message, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_unchanged_totals_hide_two_corrections(self):
        report = self.output()
        self.assertEqual(report["schema"], "proof-status-diff.v1")
        self.assertTrue(all(r["delta"] == 0 for r in report["outcomes"].values()))
        self.assertEqual(report["linked_counts"],
                         dict(added=2, missing=2, reclassified=2, unchanged=1))
        self.assertEqual(report["polarity_changes"], [
            dict(problem_id="demo-alpha", pr_url="https://example.invalid/pull/102",
                 before="proof", after="disproof")
        ])
        self.assertEqual(report["polarity_uncompared"], 2)
        self.assertEqual([(r["pr_url"].split("/")[-1], r["before"], r["after"])
                          for r in report["changes"] if r["change"] == "reclassified"],
                         [("101", "pending", "known"), ("103", "pending", "misstated")])
        self.assertEqual([(r["change"], r["before"], r["after"]) for r in report["changes"]
                          if r["problem_id"] == "demo-gamma"],
                         [("missing", "known", None), ("added", None, "pending")])
        self.assertEqual(report["review_changes"], 2)
        alpha = report["reviews"][0]
        self.assertEqual(alpha["before"]["community"]["checked"]["issue"], 201)
        self.assertEqual(alpha["after"]["maintainer"]["known"]["pr"], 101)
        self.assertEqual(report["before"]["manifest_sha256"],
                         hashlib.sha256((self.before / "manifest.json").read_bytes()).hexdigest())
        self.assertTrue(report["after"]["marked_synthetic"])

    def test_only_polarity_changes(self):
        for folder, direction in ((self.before, "proof"), (self.after, "disproof")):
            row = dict(problem_id="demo", pr_url="https://example.invalid/pull/42",
                       outcome="pending", polarity=direction)
            replace(folder, SOLVED, {"count": 1, "solved": [row]})
        for name in (OPEN, COMMUNITY):
            replace(self.after, name, read(self.before, name))
        report = self.output()
        self.assertEqual(report["changes"], [])
        self.assertEqual(report["linked_counts"],
                         dict(added=0, missing=0, reclassified=0, unchanged=1))
        self.assertEqual(report["review_changes"], 0)
        self.assertEqual(report["polarity_changes"], [
            dict(problem_id="demo", pr_url=row["pr_url"], before="proof", after="disproof")
        ])
        self.assertIn("| `demo` | `https://example.invalid/pull/42` | `proof` | `disproof` |",
                      self.output(fmt="markdown"))

    def test_polarity_and_outcome_can_both_change(self):
        for folder, direction in ((self.before, "disproof"), (self.after, "proof")):
            data = read(folder, SOLVED)
            data["solved"][0]["polarity"] = direction
            replace(folder, SOLVED, data)
        report = self.output()
        self.assertEqual(report["linked_counts"]["reclassified"], 2)
        self.assertEqual([(r["pr_url"].split("/")[-1], r["before"], r["after"])
                          for r in report["polarity_changes"]],
                         [("101", "disproof", "proof"), ("102", "proof", "disproof")])
        self.assertEqual(report["polarity_uncompared"], 1)

    def test_unknown_directions_are_never_inferred(self):
        known = {"polarity": "disproof"}
        pairs = [({}, known), (known, {"polarity": None}),
                 ({"polarity": "unspecified"}, known), (known, {"polarity": False})]
        for side, folder in enumerate((self.before, self.after)):
            rows = []
            for i, pair in enumerate(pairs, 1):
                rows.append(dict(problem_id="demo", pr_url=f"https://example.invalid/pull/{i}",
                                 outcome="known", **pair[side]))
            replace(folder, SOLVED, {"count": len(rows), "solved": rows})
        report = self.output()
        self.assertEqual(report["polarity_changes"], [])
        self.assertEqual(report["polarity_uncompared"], 4)
        self.assertIn("missing or unknown polarity on either side: 4", self.output(fmt="markdown"))

    def test_same_snapshot_zero(self):
        report = self.output(self.after, self.after)
        self.assertEqual(report["linked_counts"],
                         dict(added=0, missing=0, reclassified=0, unchanged=5))
        self.assertEqual(report["review_changes"], 0)
        for field in ("changes", "polarity_changes", "unlinked_changes", "reviews"):
            self.assertEqual(report[field], [])

    def test_repeatable_output_independent_of_location(self):
        for fmt in ("markdown", "json"):
            first = self.run_cli(fmt=fmt)
            second = self.run_cli(ROOT / "examples/before", ROOT / "examples/after", fmt=fmt)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(first.stdout, second.stdout)
            self.assertNotIn(str(ROOT), first.stdout)
            if fmt == "markdown":
                self.assertIn("Synthetic example", first.stdout)
                self.assertIn("`pending` | `misstated`", first.stdout)
                self.assertIn("community/flagged", first.stdout)
                self.assertIn("absent", first.stdout)

    def test_review_only_changes_and_no_private_fields(self):
        for name in (SOLVED, OPEN, COMMUNITY):
            replace(self.after, name, read(self.before, name))
        review = read(self.after, COMMUNITY)
        review["checked"]["demo-alpha"]["note"] = "SENSITIVE_TEST_MARKER"
        review["known"]["demo-no-result"] = {"issue": 300}
        replace(self.after, COMMUNITY, review)
        report = self.output()
        self.assertEqual(report["changes"], [])
        self.assertEqual(report["review_changes"], 2)
        self.assertEqual([r["problem_id"] for r in report["reviews"]],
                         ["demo-alpha", "demo-no-result"])
        self.assertNotIn("SENSITIVE_TEST_MARKER", json.dumps(report))

    def test_order_of_rows_and_review_keys_is_irrelevant(self):
        data = read(self.before, SOLVED)
        data["solved"].reverse()
        data["solved"][0]["handle"] = "SENSITIVE_TEST_MARKER"
        replace(self.after, SOLVED, data)
        replace(self.after, OPEN, read(self.before, OPEN))
        for folder, keys in ((self.before, ["a", "b"]), (self.after, ["b", "a"])):
            replace(folder, COMMUNITY, {"flagged": {}, "known": {},
                                        "checked": {"demo-alpha": dict.fromkeys(keys, 1)}})
        report = self.output()
        self.assertEqual(report["changes"], [])
        self.assertEqual(report["review_changes"], 0)
        self.assertNotIn("SENSITIVE_TEST_MARKER", json.dumps(report))

    def test_missing_review_coverage_is_unknown(self):
        manifest = read(self.after)
        manifest["review_commit"] = None
        for name in (OPEN, COMMUNITY):
            del manifest["files"][name]
            (self.after / name).unlink()
        write_manifest(self.after, manifest)
        report = self.output()
        self.assertIsNone(report["review_changes"])
        self.assertIsNone(report["reviews"][0]["after"])
        self.assertIsNone(report["reviews"][0]["changed"])
        self.assertEqual(report["linked_counts"]["reclassified"], 2)
        self.assertIn("not captured", self.output(fmt="markdown"))

    def test_unlinked_rows_are_counted_but_never_paired(self):
        for folder, status in ((self.before, "pending"), (self.after, "open")):
            row = {"problem_id": "demo", "outcome": status}
            replace(folder, SOLVED, {"count": 2, "solved": [row, dict(row, pr_url=None)]})
        report = self.output()
        self.assertEqual(report["changes"], [])
        self.assertEqual(report["unlinked_rows"], dict(before=2, after=2))
        self.assertEqual(report["unlinked_changes"],
                         [dict(problem_id="demo", before={"pending": 2}, after={"open": 2})])
        self.assertEqual(report["outcomes"]["open"]["delta"], 2)

    def test_batch_receipts_and_unknown_values(self):
        url = "https://example.invalid/receipt/800"
        for folder, label in ((self.before, "pending"), (self.after, "future|`label")):
            rows = [dict(problem_id=p, outcome=label, pr_url=url) for p in ("one", "two")]
            replace(folder, SOLVED, {"count": 2, "solved": rows})
        report = self.output()
        self.assertEqual(report["linked_counts"]["reclassified"], 2)
        self.assertEqual(report["unrecognized_outcomes"], ["future|`label"])
        self.assertIn(r"future\u007c\u0060label", self.output(fmt="markdown"))

    def test_duplicate_identity_is_ambiguous(self):
        data = read(self.after, SOLVED)
        for outcome in ("pending", "known"):
            data["solved"][1] = dict(data["solved"][0], outcome=outcome)
            replace(self.after, SOLVED, data)
            self.invalid("duplicate (problem_id, pr_url)")

    def test_bad_rows(self):
        data = read(self.after, SOLVED)
        original = data["solved"][0]
        for field, bad in (("pr_url", 4), ("pr_url", "not a link"), ("problem_id", " "),
                           ("outcome", None), ("outcome", "x\ninjected")):
            with self.subTest(field=field, bad=bad):
                data["solved"][0] = dict(original, **{field: bad})
                replace(self.after, SOLVED, data)
                self.invalid("solved[0]")
        for wrong in (True, 0, 2):
            replace(self.after, SOLVED, {"solved": [original], "count": wrong})
            self.invalid("matching count")

    def test_returns_verified_and_excluded(self):
        manifest = read(self.after)
        manifest["includes_returns"] = True
        manifest["files"]["returns.json"] = {"url": "https://lefttosolve.com/api/research/returns",
                                             "fetched_at": manifest["created_at"]}
        write_manifest(self.after, manifest)
        doc = {"schema": "lts.returns.v1", "rows": [{"problem_id": "demo", "total": 77}]}
        replace(self.after, "returns.json", doc)
        self.assertEqual(sum(r["after"] for r in self.output()["outcomes"].values()), 5)
        for field, value in (("schema", "unknown"), ("rows", []),
                             ("rows", [{"problem_id": "demo", "total": True}])):
            replace(self.after, "returns.json", dict(doc, **{field: value}))
            self.invalid("lts.returns.v1")

    def test_corrupt_or_missing_files(self):
        target = self.after / OPEN
        target.write_bytes(target.read_bytes().replace(b"101", b"111"))
        self.invalid("SHA-256 mismatch")
        target.unlink()
        self.invalid("regular file")
        target.symlink_to(self.before / OPEN)
        self.invalid("no symlinks")
        self.invalid("snapshot directory", self.before, self.after / "absent")
        self.invalid("snapshot directory", self.before, self.after / SOLVED)

    def test_invalid_manifest(self):
        original = read(self.after)
        for key, value in (("schema", "lts.public-snapshot.v2"), ("review_commit", "../invalid"),
                           ("includes_returns", 1), ("files", {"../solved.json": {}}),
                           ("files", {SOLVED: original["files"][SOLVED]})):
            write_manifest(self.after, dict(original, **{key: value}))
            self.invalid("after:")
        for key, value, reason in (("url", "file:///example.invalid", "source URL"),
                                   ("bytes", True, "size"), ("sha256", "0"*64, "SHA-256")):
            manifest = json.loads(json.dumps(original))
            manifest["files"][OPEN][key] = value
            write_manifest(self.after, manifest)
            self.invalid(reason)
        (self.after / "manifest.json").unlink()
        self.invalid("manifest.json")

    def test_reject_rehashed_bad_json_and_unsupported_reviews(self):
        for bad in (b"{", b"\xff", b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":1e999}'):
            replace(self.after, SOLVED, bad)
            self.invalid("invalid JSON")
        replace(self.after, SOLVED, read(self.before, SOLVED))
        for obj in ({"confirmed": {}}, {"flagged": [], "confirmed": {}},
                    {"confirmed": {"demo": "bad"}, "flagged": {}}):
            replace(self.after, OPEN, obj)
            self.invalid("open_review.json")

    def test_order_and_timestamp_ambiguity(self):
        self.invalid("older capture first", self.after, self.before)
        for stamp, reason in (("2026-01-02", "UTC"), ("2026-02-31T00:00:00Z", "invalid date"),
                              ("2026-01-03T00:00:00Z", "after snapshot creation"),
                              ("2025-12-31T00:00:00Z", "out of order"),
                              ("2026-01-01T12:00:00Z", "same retrieval time")):
            manifest = read(self.after)
            manifest["files"][SOLVED]["fetched_at"] = stamp
            write_manifest(self.after, manifest)
            self.invalid(reason)

    def test_same_pinned_review_cannot_have_two_hashes(self):
        earlier, later = read(self.before), read(self.after)
        later["review_commit"] = earlier["review_commit"]
        for name in (OPEN, COMMUNITY):
            later["files"][name]["url"] = earlier["files"][name]["url"]
        write_manifest(self.after, later)
        self.invalid("different data at the same commit")
