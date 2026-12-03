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
an error rather than being overwritten.

The bundle currently contains:

- `manifest.json`: schema version, experiment ID, UTC creation time, strategy, RegimeFlow
  version, Git commit and dirty state, Python/platform details, source-config SHA-256 when
  available, fingerprints for configured local `csv` and `tick_csv` inputs, and hashes of the
  bundle artifacts
- `resolved-config.json`: the effective backtest settings exposed by `BacktestConfig`
- `report.json`, `report.csv`, and `metrics.json`
- `equity.csv` and `trades.csv`
- `integrity.sha256`: hashes for the manifest and each generated artifact

Verify a bundle with:

```bash
regimeflow-experiment verify runs/run-001
```

Add `--inputs` to re-hash the original source files recorded in the manifest:

```bash
regimeflow-experiment verify runs/run-001 --inputs
```

Verification returns success when expected files match their recorded hashes. It reports
missing, changed, malformed, unreadable, and untracked top-level files. Checksums detect
inconsistency; they are not a digital signature or proof of bundle authorship.

Config keys that look like secrets (including passwords, tokens, API keys, and credentials)
are redacted in the stored config and JSON report. Redaction is based on key names; it does not
scan arbitrary text values for embedded secrets. The original YAML file is not copied; its
SHA-256 fingerprint is recorded when the source file is available.
Input fingerprints currently cover local `csv` and `tick_csv` sources. Their absolute paths are
stored for optional verification, which reads those paths and can reveal local filesystem
locations; only use `--inputs` with trusted manifests. Other data-source types are marked
unsupported.

## Future Extensions

The core backtest-to-bundle-to-integrity-check workflow is complete. Planned extensions to the
broader roadmap include non-CSV data-source fingerprints and data-quality evidence, walk-forward run bundles,
experiment comparison and replay, signed artifacts, promotion gates, and paper or live-trading
artifacts. These extend the completed core workflow. See the [Python API reference](docs/api/python.md),
[Python CLI reference](docs/python/cli.md), and [Python workflow guide](docs/python/workflow.md)
for current API and command details.
