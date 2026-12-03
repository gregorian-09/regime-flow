# Python CLI

The Python package installs a CLI entry point:

```bash
regimeflow-backtest
```

It is implemented in `python/regimeflow/cli.py` and is intended for Python-facing
backtest runs that export reports and summaries.

## What The CLI Is For

Use the CLI when you want:

- a reproducible command for a Python-run backtest
- report export without writing a wrapper script
- a quick bridge from YAML config to JSON/CSV outputs
- Python strategy loading through `module:Class`

## Command Form

```bash
regimeflow-backtest --config <path> --strategy <strategy>
```

Equivalent module form:

```bash
.venv/bin/python -m regimeflow.cli --config <path> --strategy <strategy>
```

## Arguments

| Argument | Meaning |
| --- | --- |
| `--config` | YAML backtest config path |
| `--strategy` | Built-in/registered strategy name, or `module:Class` for a Python strategy |
| `--strategy-params` | Optional JSON file merged into `strategy_params` |
| `--output-json` | Write serialized report JSON |
| `--output-csv` | Write serialized report CSV |
| `--output-equity` | Write equity curve CSV |
| `--output-trades` | Write trades CSV |
| `--experiment-output` | Write a complete checksummed experiment bundle to a new directory |
| `--print-summary` | Print performance summary JSON to stdout |

## Built-In Strategy Example

```bash
regimeflow-backtest \
  --config examples/backtest_basic/config.yaml \
  --strategy moving_average_cross \
  --output-json report.json \
  --output-equity equity.csv \
  --output-trades trades.csv \
  --print-summary
```

## Python Strategy Example

```bash
regimeflow-backtest \
  --config examples/backtest_basic/config.yaml \
  --strategy my_strategies:MyStrategy
```

The class must:

- be importable from the given module
- subclass `regimeflow.Strategy`

## Save And Verify An Experiment

Add `--experiment-output` to save the run and its provenance as a bundle. The target
directory must not already exist:

```bash
regimeflow-backtest \
  --config examples/backtest_basic/config.yaml \
  --strategy moving_average_cross \
  --experiment-output runs/moving-average-2026-12-03
```

The directory contains:

- `manifest.json`: schema version, experiment ID, creation time, strategy, RegimeFlow version,
  Git commit/dirty state, runtime environment, source config SHA-256, local file input
  fingerprints, and artifact checksums
- `resolved-config.json`: the backtest configuration snapshot
- `report.json`, `report.csv`, and `metrics.json`
- `equity.csv` and `trades.csv`
- `integrity.sha256`: checksums for the manifest and generated artifacts

Secret-like config keys and known secret values are redacted across generated JSON, CSV, report,
and manifest text, including JSON-escaped and CSV-escaped forms. Common inline credentials in
URLs, authorization headers, and `key=value` strings are masked. The original config is
represented by its SHA-256 fingerprint and is not copied into the bundle.

Verify the bundle after copying or archiving it:

```bash
regimeflow-experiment verify runs/moving-average-2026-12-03 --inputs
```

Verification exits with `0` when the manifest and artifacts match their recorded checksums,
and `1` when a file is missing, changed, malformed, or untracked. Add `--inputs` to also
re-hash original local source files. Fingerprints cover `csv`, `tick_csv`, `mmap`, `mmap_ticks`,
and `mmap_books` files. Memory sources are recorded as having no external files. Remote, database,
and plugin sources carry a sanitized configuration fingerprint but their content is marked
unverifiable; `--inputs` therefore reports an issue for these sources. Input file paths are
absolute and the verifier reads those paths, so use `--inputs` only with a trusted bundle. The
verifier cannot reopen a path that was redacted because it contained credential-like text. The
checksums detect changes; they are not a signed authenticity claim.

## Strategy Parameters

If you want to inject `strategy_params` from a JSON file:

```bash
regimeflow-backtest \
  --config examples/backtest_basic/config.yaml \
  --strategy my_strategies:MyStrategy \
  --strategy-params params.json
```

The JSON file must contain an object.

## What The CLI Returns

On success:

- exit code `0`
- optional files written to the requested paths
- optional summary printed to stdout

On failure:

- exit code `1`
- a human-readable error message to stderr

## When To Use The CLI Vs Python API

Use the CLI when:

- you want a single shell command for a run
- your configuration is already YAML-driven
- your output is report/export oriented

Use the Python API directly when:

- you are iterating inside notebooks or scripts
- you want multi-step programmatic control
- you need direct access to `results`, dataframes, NumPy arrays, or dashboards

## Related Pages

- `python/overview.md`
- `python/workflow.md`
- `tutorials/python-usage.md`
