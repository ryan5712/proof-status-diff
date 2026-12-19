"""Compare two Left to Solve public snapshots locally, in capture order."""

import argparse
import hashlib
import json
import math
import re
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

SCHEMA = "lts.public-snapshot.v1"
OUTCOMES = {"pending", "open", "known", "misstated", "warmup", "step"}
REPOSITORY = "https://raw.githubusercontent.com/lefttosolve2/open-math-agents"
REVIEWS = {
    "open_review.json": ("maintainer", ("confirmed", "flagged")),
    "community_review.json": ("community", ("flagged", "known")),
}
MAX_BYTES = 256 * 1024 * 1024


def check(condition, message):
    if not condition:
        raise ValueError(message)


def label(value):
    return isinstance(value, str) and value.strip() == value and value and value.isprintable()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        check(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def finite(value):
    number = float(value)
    check(math.isfinite(number), "non-finite number")
    return number


def document(raw, name):
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                          parse_constant=finite, parse_float=finite)
    except (ValueError, RecursionError) as error:
        raise ValueError(f"{name}: invalid JSON ({error})") from error
    check(isinstance(data, dict), f"{name}: expected an object")
    return data


def read_file(path, limit):
    check(not path.is_symlink() and path.is_file(),
          f"{path.name}: expected a regular file, no symlinks")
    size = path.stat().st_size
    check(size <= limit, f"{path.name}: file too large")
    with path.open("rb") as stream:
        raw = stream.read(size + 1)
    check(len(raw) == size, f"{path.name}: size changed during read")
    return raw


def instant(value, field):
    check(isinstance(value, str) and re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)", value),
        f"{field}: expected UTC date and time")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"{field}: invalid date or time") from error


def sources(manifest):
    check(manifest.get("schema") == SCHEMA, f"expected {SCHEMA}")
    check(type(manifest.get("synthetic", False)) is bool, "invalid synthetic flag")
    check(type(manifest.get("includes_returns")) is bool, "invalid includes_returns")
    check("review_commit" in manifest, "missing review_commit")
    urls = {"solved.json": "https://lefttosolve.com/api/solved"}
    if manifest["includes_returns"]:
        urls["returns.json"] = "https://lefttosolve.com/api/research/returns"
    revision = manifest["review_commit"]
    if revision is not None:
        check(isinstance(revision, str) and re.fullmatch("[0-9a-f]{40}", revision),
              "invalid review_commit")
        for name in REVIEWS:
            urls[name] = f"{REPOSITORY}/{revision}/content/{name}"
    check(isinstance(manifest.get("files"), dict) and manifest["files"].keys() == urls.keys(),
          "manifest file list does not match selected sources")
    return urls


def results(data):
    rows = data.get("solved")
    check(isinstance(rows, list) and rows and type(data.get("count")) is int
          and data["count"] == len(rows), "solved.json: expected nonempty solved[] matching count")
    linked, unlinked, counts = {}, {}, Counter()
    for i, row in enumerate(rows):
        where = f"solved.json: solved[{i}]"
        check(isinstance(row, dict) and label(row.get("problem_id")) and label(row.get("outcome")),
              f"{where}: invalid problem_id or outcome")
        problem, outcome, url = row["problem_id"], row["outcome"], row.get("pr_url")
        counts[outcome] += 1
        if url is None or url == "":
            unlinked.setdefault(problem, Counter())[outcome] += 1
            continue
        check(label(url) and re.fullmatch(r"https://[A-Za-z0-9.-]+/[^\s]+", url),
              f"{where}: invalid pr_url")
        key = (problem, url)
        check(key not in linked, f"{where}: duplicate (problem_id, pr_url)")
        polarity = row.get("polarity")
        linked[key] = (outcome, polarity if polarity in ("proof", "disproof") else None)
    return linked, unlinked, counts


def validate_returns(data):
    rows = data.get("rows")
    check(data.get("schema") == "lts.returns.v1" and isinstance(rows, list)
          and 1 <= len(rows) <= 100 and all(
              isinstance(r, dict) and label(r.get("problem_id"))
              and type(r.get("total")) is int and r["total"] >= 0 for r in rows),
          "returns.json: expected lts.returns.v1 rows with integer totals")


def index_reviews(index, name, data):
    source, required = REVIEWS[name]
    check(all(isinstance(data.get(k), dict) for k in required),
          f"{name}: missing or invalid review maps")
    for bucket, entries in data.items():
        if bucket in ("about", "reviewed"):
            continue
        check(label(bucket) and isinstance(entries, dict), f"{name}: invalid review map")
        for problem, record in entries.items():
            check(label(problem) and isinstance(record, dict), f"{name}: invalid review entry")
            # Track edits even when the verdict stays the same. Keep free text out.
            canonical = json.dumps(record, sort_keys=True, separators=(",", ":"))
            item = {"sha256": digest(canonical.encode())}
            for field in ("pr", "issue"):
                if type(record.get(field)) is int and record[field] > 0:
                    item[field] = record[field]
            index.setdefault(problem, {}).setdefault(source, {})[bucket] = item


@dataclass
class Snapshot:
    metadata: dict
    linked: dict
    unlinked: dict
    counts: Counter
    reviews: dict | None


def load(directory):
    check(directory.is_dir() and not directory.is_symlink(), "expected a snapshot directory")
    raw = read_file(directory / "manifest.json", 64 * 1024)
    manifest = document(raw, "manifest.json")
    created = instant(manifest.get("created_at"), "created_at")
    urls = sources(manifest)
    reviews = {} if manifest["review_commit"] else None
    files = {}
    metadata = {"manifest_sha256": digest(raw), "created_at": manifest["created_at"],
                "marked_synthetic": manifest.get("synthetic", False),
                "review_commit": manifest["review_commit"], "files": files}
    for name, url in urls.items():
        entry = manifest["files"][name]
        check(isinstance(entry, dict) and entry.get("url") == url, f"{name}: wrong source URL")
        fetched = instant(entry.get("fetched_at"), f"{name} fetched_at")
        check(fetched <= created, f"{name}: fetched after snapshot creation")
        raw = read_file(directory / name, MAX_BYTES)
        check(type(entry.get("bytes")) is int and entry["bytes"] == len(raw)
              and digest(raw) == entry.get("sha256"), f"{name}: size or SHA-256 mismatch")
        files[name] = {k: entry[k] for k in ("url", "bytes", "sha256", "fetched_at")}
        data = document(raw, name)
        if name == "solved.json":
            linked, unlinked, counts = results(data)
        elif name == "returns.json":
            validate_returns(data)
        else:
            index_reviews(reviews, name, data)
        del raw, data
    return Snapshot(metadata, linked, unlinked, counts, reviews)


def check_order(old, new):
    check(instant(old["created_at"], "created_at") <= instant(new["created_at"], "created_at"),
          "snapshots out of order: pass the older capture first")
    for name in sorted(old["files"].keys() & new["files"].keys()):
        a, b = old["files"][name], new["files"][name]
        t1, t2 = (instant(x["fetched_at"], name) for x in (a, b))
        check(t1 <= t2, f"{name}: retrieval times out of order")
        check(t1 != t2 or a["sha256"] == b["sha256"],
              f"{name}: different data at the same retrieval time")
        if name in REVIEWS and old["review_commit"] == new["review_commit"]:
            check(a["sha256"] == b["sha256"], f"{name}: different data at the same commit")


def compare(before, after):
    check_order(before.metadata, after.metadata)
    changes, unlinked, reviews = [], [], []
    polarity_changes = []
    polarity_uncompared = 0
    counts = dict(added=0, missing=0, reclassified=0, unchanged=0)
    changed_problems = set()
    for key in sorted(before.linked.keys() | after.linked.keys()):
        a, first = before.linked.get(key, (None, None))
        b, last = after.linked.get(key, (None, None))
        if a is not None and b is not None:
            if first is None or last is None:
                polarity_uncompared += 1
            elif first != last:
                changed_problems.add(key[0])
                polarity_changes.append(dict(problem_id=key[0], pr_url=key[1],
                                             before=first, after=last))
        if a == b:
            counts["unchanged"] += 1
            continue
        kind = "added" if a is None else "missing" if b is None else "reclassified"
        counts[kind] += 1
        changed_problems.add(key[0])
        changes.append(dict(problem_id=key[0], pr_url=key[1], change=kind, before=a, after=b))

    for problem in sorted(before.unlinked.keys() | after.unlinked.keys()):
        a, b = before.unlinked.get(problem, {}), after.unlinked.get(problem, {})
        if a != b:
            changed_problems.add(problem)
            unlinked.append(dict(problem_id=problem, before=a, after=b))

    comparable = before.reviews is not None and after.reviews is not None
    affected = changed_problems.copy()
    if comparable:
        affected.update(before.reviews)
        affected.update(after.reviews)
    for problem in sorted(affected):
        a, b = (s.reviews.get(problem, {}) if s.reviews is not None else None
                for s in (before, after))
        changed = a != b if comparable else None
        if changed or problem in changed_problems:
            reviews.append(dict(problem_id=problem, changed=changed, before=a, after=b))

    labels = before.counts.keys() | after.counts.keys()
    totals = {k: dict(before=before.counts[k], after=after.counts[k],
                      delta=after.counts[k] - before.counts[k]) for k in sorted(labels)}
    return {
        "schema": "proof-status-diff.v1",
        "before": before.metadata, "after": after.metadata,
        "outcomes": totals, "unrecognized_outcomes": sorted(labels - OUTCOMES),
        "linked_counts": counts, "changes": changes,
        "polarity_changes": polarity_changes, "polarity_uncompared": polarity_uncompared,
        "unlinked_rows": {side: sum(s.counts.values()) - len(s.linked)
                          for side, s in (("before", before), ("after", after))},
        "unlinked_changes": unlinked,
        "review_changes": sum(r["changed"] for r in reviews) if comparable else None,
        "reviews": reviews,
        "limits": [
            "Counts measure credited rows. Only the site's outcome supplies the classification.",
            "Linked counts track outcomes. Polarity is compared separately on matched links.",
            "Missing means absent from this capture. It does not establish a withdrawal.",
            "Reviews describe problems. A community check alone cannot confirm a result.",
            "Retrieval order does not establish event order or Git ancestry. Sources can be cached.",
        ],
    }


def code(text):
    escaped = text.replace("\\", "\\\\").replace("|", "\\u007c").replace("`", "\\u0060")
    return f"`{escaped}`"


def review_cell(records):
    if records is None:
        return "not captured"
    values = []
    for source, groups in sorted(records.items()):
        for bucket, item in sorted(groups.items()):
            refs = "".join(f" {k}={item[k]}" for k in ("pr", "issue") if k in item)
            values.append(code(f"{source}/{bucket}{refs} {item['sha256'][:12]}"))
    return "<br>".join(values) or "no entry"


def markdown(report):
    counts = report["linked_counts"]
    review_count = report["review_changes"]
    lines = ["# Proof status diff", ""]
    if any(report[side]["marked_synthetic"] for side in ("before", "after")):
        lines += ["> Synthetic example data included. Do not cite as real findings.", ""]
    lines += [
        f"Linked outcomes: {counts['added']} added, {counts['missing']} missing, "
        f"{counts['reclassified']} reclassified, {counts['unchanged']} unchanged.",
        "", "## Recorded outcomes", "",
        "| Outcome | Before | After | Delta |", "| --- | ---: | ---: | ---: |",
    ]
    for label, row in report["outcomes"].items():
        lines.append(f"| {code(label)} | {row['before']} | {row['after']} | {row['delta']:+d} |")
    if report["unrecognized_outcomes"]:
        lines += ["", "Unrecognized labels preserved verbatim: " +
                  ", ".join(map(code, report["unrecognized_outcomes"]))]

    lines += ["", "## Linked outcome changes", ""]
    if report["changes"]:
        lines += ["| Problem | PR or receipt | Change | Before | After |", "|---|---|---|---|---|"]
        for row in report["changes"]:
            a, b = (code(row[k]) if row[k] is not None else "absent" for k in ("before", "after"))
            lines.append(f"| {code(row['problem_id'])} | {code(row['pr_url'])} | "
                         f"{row['change']} | {a} | {b} |")
    else:
        lines.append("No linked outcome changes.")

    directions = report["polarity_changes"]
    lines += ["", "## Recorded polarity", "",
              f"Direction changes: {len(directions)}. Matched links with missing or unknown "
              f"polarity on either side: {report['polarity_uncompared']}."]
    if directions:
        lines += ["", "| Problem | PR or receipt | Before | After |", "|---|---|---|---|"]
        for row in directions:
            lines.append(f"| {code(row['problem_id'])} | {code(row['pr_url'])} | "
                         f"{code(row['before'])} | {code(row['after'])} |")

    rows = report["unlinked_rows"]
    lines += ["", "## Rows without links", "",
              f"{rows['before']} before, {rows['after']} after. Included in totals. "
              "Only changes in counts are comparable."]
    for row in report["unlinked_changes"]:
        a, b = (code(json.dumps(row[k], sort_keys=True)) for k in ("before", "after"))
        lines.append(f"- {code(row['problem_id'])} {a} → {b}")

    lines += ["", "## Problem reviews", "",
              "Changes unknown because a capture lacks review files." if review_count is None
              else f"{review_count} problems with changed review records.",
              "", "Also shown for changed results. Hashes identify record content (first 12 hex digits)."]
    if report["reviews"]:
        lines += ["", "| Problem | Changed | Before | After |", "|---|---|---|---|"]
        for row in report["reviews"]:
            status = {None: "unknown", True: "yes", False: "no"}[row["changed"]]
            lines.append(f"| {code(row['problem_id'])} | {status} | "
                         f"{review_cell(row['before'])} | {review_cell(row['after'])} |")

    lines += ["", "## Captures", ""]
    for side in ("before", "after"):
        meta = report[side]
        lines += [f"### {side.title()} · {meta['created_at']}", "",
                  f"- Manifest SHA-256 {code(meta['manifest_sha256'])}",
                  "- Review commit " + (code(meta["review_commit"]) if meta["review_commit"]
                                        else "not captured")]
        for name, entry in sorted(meta["files"].items()):
            lines.append(f"- {code(name)} fetched {entry['fetched_at']} · {code(entry['sha256'])}")
        lines.append("")
    lines += ["## Interpretation", ""] + ["- " + item for item in report["limits"]]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path, help="older snapshot directory")
    parser.add_argument("after", type=Path, help="newer snapshot directory")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = parser.parse_args()
    try:
        stage = "before"
        before = load(args.before)
        stage = "after"
        after = load(args.after)
        stage = "comparison"
        report = compare(before, after)
        output = (json.dumps(report, indent=2, sort_keys=True) + "\n"
                  if args.format == "json" else markdown(report))
        sys.stdout.buffer.write(output.encode("utf-8"))
    except (ValueError, OSError, RecursionError) as error:
        parser.exit(1, f"{stage}: {error}\n")


if __name__ == "__main__":
    main()
