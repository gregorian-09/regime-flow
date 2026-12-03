# Feature Status: Experiment Ledger

The core Experiment Ledger is complete for the supported Python-backtest workflow: a run can
be saved as a portable bundle and checked end-to-end for file integrity. The broader
research-to-deployment vision is in [`unique.md`](unique.md).

## Complete Core Workflow

Run and save an experiment through either supported entry point:

```python
session = rf.research.ResearchSession(config_path="config.yaml")
results, bundle_path = session.run_experiment("buy_and_hold", "runs/run-001")
```

```bash
regimeflow-backtest \
  --config config.yaml \
  --strategy buy_and_hold \
  --experiment-output runs/run-001
```

Both create a new output directory. The Python method returns the usual backtest results and
the absolute bundle path. The CLI reports the created path. Existing output directories cause
an error rather than being overwritten. Both entry points capture input fingerprints before
starting the backtest.

The bundle currently contains:

- `manifest.json`: schema version, experiment ID, UTC creation time, strategy, RegimeFlow
  version, Git commit and dirty state, Python/platform details, source-config SHA-256 when
  available, hashes of the bundle artifacts, and a `data_fingerprints` field containing source
  type, capture time, status, sanitized source-configuration SHA-256, and each discovered file's
  absolute path, roles, symbols, byte size, and SHA-256. Missing or unreadable inputs are listed
  separately. Local CSV, tick CSV, and memory-mapped inputs (`mmap`, `mmap_ticks`, `mmap_books`)
  are content-hashed. Memory sources are recorded as having no external files. Remote, database,
  and plugin sources are explicitly marked `unverifiable`; their sanitized source configuration
  is fingerprinted, but source content is not available through the current data-source API.
- `resolved-config.json`: the effective backtest settings exposed by `BacktestConfig`
- `report.json`, `report.csv`, and `metrics.json`
- `equity.csv` and `trades.csv`
- `integrity.sha256`: hashes for the manifest and each generated artifact

Verify a bundle with:

```bash
regimeflow-experiment verify runs/run-001
```

Add `--inputs` to re-hash original files at the recorded absolute paths:

```bash
regimeflow-experiment verify runs/run-001 --inputs
```

Verification returns success when expected files match their recorded hashes. It reports
missing, changed, malformed, unreadable, and untracked top-level files. Checksums detect
inconsistency; they are not a digital signature or proof of bundle authorship.

Input verification also fails when fingerprints are incomplete or unverifiable, or an original
file is missing or has changed. The Python API exposes `rf.experiment.fingerprint_data_inputs(config)`
for capturing an input snapshot before a direct engine run and accepts that snapshot through the
`data_fingerprints` argument to `write_experiment_bundle`.

Secret-like keys are redacted recursively in every generated text artifact, including JSON,
CSV, reports, and the manifest. Known nontrivial secret values are also scrubbed wherever they
recur, including JSON-escaped and CSV-escaped forms; common inline credential forms such as URL
user-info, authorization headers, and `token=value` are masked. The original YAML file is not
copied; its SHA-256 fingerprint is recorded when available. Redaction protects bundle contents,
while the source-config and input hashes still identify the captured configuration and data.

Input verification hashes each local file at its recorded absolute path, which can reveal local
filesystem locations; only use `--inputs` with trusted manifests. Remote, database, and plugin
inputs cannot be content-verified and cause `--inputs` verification to report an issue.
If credential-like text is present in a source path, the path is redacted and that file cannot
be reopened by the verifier.

## Future Extensions

The core backtest-to-bundle-to-integrity-check workflow is complete for local file sources.
Remote, database, and plugin content cannot currently be fingerprinted because the data-source
interface does not expose a stable content snapshot; those sources are identified by a sanitized
configuration fingerprint and marked unverifiable. Planned extensions to the broader roadmap
include content snapshots for these sources, data-quality evidence, walk-forward run bundles,
experiment comparison and replay, signed artifacts, promotion gates, and paper or live-trading
artifacts. These extend the completed local-file workflow. See the
[Python API reference](docs/api/python.md),
[Python CLI reference](docs/python/cli.md), and [Python workflow guide](docs/python/workflow.md)
for current API and command details.
