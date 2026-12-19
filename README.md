# proof-status-diff

Reconcile two [Left to Solve research snapshots](https://lefttosolve.com/research)
offline. See which credited results changed classification or proof direction,
which links appeared or disappeared, and which problem reviews changed.

A pending count of two can stay at two even if **both original results were
reclassified**. The synthetic example below shows how a dashboard update can
hide a correction. Use the Markdown report for a research note or the JSON
report to audit a chart before publication.

## Try it

Python 3.11 or newer. No dependencies, account or network access needed.
From the repository root, run either command.

```sh
python3 -I proof_status_diff.py examples/before examples/after
python3 -I proof_status_diff.py examples/before examples/after --format json
```

The bundled fixtures use invented IDs, placeholder revisions and reserved
`.invalid` links. Their manifests have an extra `synthetic: true` marker.
Source URLs match the v1 format for validation only. The example contains
five rows per capture. Every outcome total stays the same.

| Fictional problem | Link number | Before | After |
| --- | ---: | --- | --- |
| demo-alpha | 101 | pending | known |
| demo-alpha | 102 | step | step |
| demo-beta | 103 | pending | misstated |
| demo-delta | 105 | misstated | absent |
| demo-epsilon | 107 | absent | pending |
| demo-gamma | 104 | known | absent |
| demo-gamma | 106 | absent | pending |

The report lists six outcome changes and counts one unchanged outcome. The two
demo-gamma links stay separate. Two problems have changed review records.

### Check a simulated direction correction

In this fictional example, link 102 stays a `step`. Its recorded `polarity`
changes from `proof` to `disproof`. The Markdown **Recorded polarity** table
shows the change even though the linked outcome is unchanged. This example
makes no claim about a correction on the live site.

To audit the result, run the JSON command above and find the pair
`demo-alpha` and `https://example.invalid/pull/102` in `polarity_changes`.
Look up that exact pair in each example's `solved.json`. Check the two
`polarity` values and verify that both `outcome` values match. The pair
should be absent from `changes`. Links 101 and 103 lack direction data, so
`polarity_uncompared` is 2. The reclassification count remains 2.

## Compare your captures

Follow the [official capture instructions](https://lefttosolve.com/research-data/README.md)
to obtain two local directories. Keep the files together and archive each
manifest separately. This tool only reads files. It never downloads or
executes the upstream collector.

```sh
python3 -I proof_status_diff.py snapshots/earlier snapshots/later > changes.md
python3 -I proof_status_diff.py snapshots/earlier snapshots/later --format json > changes.json
```

Put the older capture first. Success returns 0, even when differences exist.
Invalid data or input paths return 1 with a diagnostic on stderr. Argument
errors return 2. Use a fresh output path outside the snapshots since shell
redirection truncates an existing file.

## Reading a report

- **Results.** Match the exact pair `(problem_id, pr_url)`. This allows multiple
  links per problem, several problems per batch and site receipts. A new link
  is an addition. A missing link says only that this capture lacks that row.
  A changed URL creates two observations. Only a shared pair can be reclassified.
- **Polarity.** Compare only matched links with explicit `proof` or `disproof`
  on both sides. Missing, null and unrecognized values leave the direction
  unknown. An outcome change and a direction change can affect the same
  pair, so count distinct pairs before combining the two lists. The tool
  reads recorded labels and does not check the underlying mathematics.
- **Outcome counts.** Count all credited rows by the site's `outcome`, including
  steps and rows without links. Unknown labels are preserved and flagged.
  A missing, null or empty link contributes to a separate per-problem histogram.
  No transition is inferred between unlinked rows.
- **Reviews.** Compare maintainer and community maps by problem, including
  problems with no linked changes. A record edit counts even if its category
  is unchanged. A changed problem counts once across all sources. Numeric
  `pr` and `issue` references are retained when present. A community check
  alone cannot establish novelty or change the recorded outcome.
- **Timing.** Retrieval timestamps can differ across sources. Caching and
  pinned revisions limit what the ordering means. Two snapshots cannot show
  intervening events, establish Git ancestry or date a reclassification.
  Absence does not prove withdrawal. The report estimates no success rate.

### Reconcile the numbers

For each outcome, start with its earlier total. Add newly observed links and
reclassifications into that outcome. Subtract missing links and
reclassifications out. Add the change in unlinked counts for that outcome.
The result should equal the later total. For example, the demo's two new
pending links balance the two reclassifications out of pending.

JSON schema `proof-status-diff.v1` uses the following fields.

| Field | What to check |
| --- | --- |
| `before`, `after` | Manifest SHA-256, capture time, review commit, synthetic marker and per-file provenance |
| `outcomes`, `unrecognized_outcomes` | Earlier and later counts, signed deltas and any labels outside the documented six |
| `linked_counts`, `changes` | Outcome counts and individual added, missing or reclassified pairs. A null outcome means the pair was absent |
| `polarity_changes`, `polarity_uncompared` | Pairs with a known direction change and the number of matched pairs lacking a known direction on either side. Added in v0.2.0 |
| `unlinked_rows`, `unlinked_changes` | Totals and changed per-problem histograms for rows without links |
| `review_changes`, `reviews` | Number of changed problems, their records and context for changed results. A null count means a source was unavailable |

Join `reviews` to `changes` by problem ID **after** computing row totals.
An empty review map means no entry was observed. Null means reviews were
not captured. For each source and category, inspect the problem key in the
corresponding local review file. Record hashes use SHA-256 of the ASCII bytes
from Python's `json.dumps(record, sort_keys=True, separators=(",", ":"))`.
Markdown abbreviates these hashes. File and manifest hashes cover raw bytes.

## Supported inputs and limits

The [v1 snapshot format](https://lefttosolve.com/research-data/snapshot.py)
requires `solved.json`. Both review files can be omitted together
(`--site-only` during capture). The optional `returns.json` is checked for
integrity, schema, row IDs and totals. Returns measure a different unit
and are excluded from the comparison.

The CLI checks the declared file set, exact source URLs, byte lengths,
SHA-256, UTC timestamps and supported JSON shapes. It rejects duplicate
object keys, repeated linked identities, invalid HTTPS references,
out-of-order captures or common file retrievals, and conflicting bytes at
one retrieval time or pinned review revision. It reads regular files only
and rejects symlinks at the snapshot root and file entries. The manifest
limit is 64 KiB and each payload is capped at 256 MiB. JSON parsing uses
memory proportional to the decoded data. Use trusted local directories.

Hashes check consistency with a manifest. They cannot authenticate its author.
Keep inputs for reproduction. Check the [upstream notice](https://github.com/lefttosolve2/open-math-agents/blob/main/NOTICE)
before sharing any data. Reports retain identifiers and links, so review
them before publishing. They omit contributor fields, titles and review prose.

## Verification and origin

```sh
python3 -I -B -m unittest discover -s tests -v
```

Tests and CI use synthetic data only. A separate local check compared the
public community review maps at
[`3a912e9`](https://github.com/lefttosolve2/open-math-agents/commit/3a912e96b3069ab7fcc4823729553dfc8e2b0c22)
and [`a29fd20`](https://github.com/lefttosolve2/open-math-agents/commit/a29fd2041eba4eddba2b6408ffb4a458120419ed).
The index grew from 1,205 to 1,208 problems. The comparison found three
additions. This was a review-only check. It says nothing about changes in
site outcomes. No upstream data is bundled.

Independent project. OpenAI Codex implemented the CLI and ran the checks.
It has no official affiliation with Left to Solve. The [MIT license](LICENSE)
covers this code and the synthetic examples.
