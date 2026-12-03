"""Create and verify portable backtest experiment bundles."""

from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast

import regimeflow as rf

## Key-name fragments that trigger value redaction in persisted JSON artifacts.
_SECRET_MARKERS = (
    "secret",
    "password",
    "token",
    "api_key",
    "apikey",
    "access_key",
    "accesskey",
    "private_key",
    "privatekey",
    "credential",
    "authorization",
)


def _json_value(value: Any) -> Any:
    """Convert nested values into JSON-compatible primitives.

    Non-finite floats become ``None``; unsupported values become their string
    representation so experiment metadata remains serializable.
    """
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _redact(value: Any, key: str = "") -> Any:
    """Recursively replace values under secret-like mapping keys.

    Redaction is based on key names and applies to config/report JSON before writing.
    It does not scan arbitrary text values for embedded credentials.
    """
    if any(marker in key.lower() for marker in _SECRET_MARKERS):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {
            str(child_key): _redact(child, str(child_key)) for child_key, child in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact(child) for child in value]
    return _json_value(value)


def _backtest_config_dict(config: rf.BacktestConfig) -> dict[str, Any]:
    """Copy the native backtest settings into a JSON-safe, redacted mapping."""
    fields = (
        "data_source",
        "data_config",
        "symbols",
        "start_date",
        "end_date",
        "bar_type",
        "initial_capital",
        "currency",
        "regime_detector",
        "regime_params",
        "plugins_search_paths",
        "plugins_load",
        "execution_model",
        "execution_params",
        "slippage_model",
        "slippage_params",
        "commission_model",
        "commission_params",
        "risk_params",
        "strategy_params",
    )
    sanitized = _redact({field: getattr(config, field) for field in fields})
    return cast(dict[str, Any], sanitized)


def _sha256(path: Path) -> str:
    """Return the SHA-256 digest of a file without loading it all into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_metadata() -> dict[str, Any]:
    """Return the current working tree's commit and dirty status when available."""
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, check=True, text=True, timeout=2
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"], capture_output=True, check=True, text=True, timeout=2
        ).stdout.strip()
        return {"commit": commit, "dirty": bool(dirty)}
    except (OSError, subprocess.SubprocessError):
        return {"commit": None, "dirty": None}


def fingerprint_data_inputs(config: rf.BacktestConfig) -> dict[str, Any]:
    """Fingerprint configured local CSV inputs for a backtest.

    The current implementation supports ``csv`` and ``tick_csv`` sources. Paths
    are resolved against the process working directory, matching the native data
    source behavior. Input paths are stored as absolute paths so the optional
    verifier can locate them later.

    Args:
        config: Effective backtest configuration whose data inputs should be hashed.

    Returns:
        A manifest-ready mapping containing source type, capture time, status,
        SHA-256 and byte size for discovered files, and any unavailable paths.
        Unsupported source types and incomplete CSV inputs are represented in
        ``status`` and ``missing`` rather than raising.

    This function reads source files but does not modify them. Fingerprinting can
    take time for large datasets. Call it immediately before a run when the hash
    should describe the inputs at run start.
    """
    source_type = str(config.data_source)
    snapshot: dict[str, Any] = {
        "source_type": source_type,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "status": "unsupported",
        "files": [],
        "missing": [],
    }
    if source_type not in {"csv", "tick_csv"}:
        snapshot["reason"] = "Only local csv and tick_csv sources are fingerprinted."
        return snapshot

    data_config = dict(config.data_config)
    data_directory = data_config.get("data_directory", "")
    root = (
        Path(data_directory).expanduser().resolve()
        if isinstance(data_directory, str) and data_directory.strip()
        else None
    )
    missing: list[dict[str, str]] = []
    if root is None:
        missing.append({"path": "<data_directory>", "reason": "not configured"})
    pattern = data_config.get("file_pattern")
    if not isinstance(pattern, str) or not pattern:
        pattern = "{symbol}_ticks.csv" if source_type == "tick_csv" else "{symbol}.csv"
    symbols = [str(symbol) for symbol in config.symbols]
    symbol_paths: list[tuple[str, Path]] = []
    if symbols and root is not None:
        symbol_paths = [
            (symbol, root / pattern.replace("{symbol}", symbol, 1)) for symbol in symbols
        ]
    elif not symbols and root is not None and root.is_dir():
        marker = pattern.find("{symbol}")
        prefix = pattern[:marker] if marker >= 0 else ""
        suffix = pattern[marker + len("{symbol}") :] if marker >= 0 else ""
        for path in root.iterdir():
            filename = path.name
            if not path.is_file():
                continue
            if prefix and not filename.startswith(prefix):
                continue
            if suffix and not filename.endswith(suffix):
                continue
            inferred_symbol = filename[
                len(prefix) : len(filename) - len(suffix) if suffix else None
            ]
            if inferred_symbol:
                symbol_paths.append((inferred_symbol, path))

    candidates: dict[str, dict[str, Any]] = {}

    def add_candidate(path: Path, role: str, symbol: str | None = None) -> None:
        resolved = path.expanduser().resolve()
        key = str(resolved)
        entry = candidates.setdefault(key, {"path": key, "roles": set(), "symbols": set()})
        entry["roles"].add(role)
        if symbol:
            entry["symbols"].add(symbol)

    for symbol, path in symbol_paths:
        add_candidate(path, "bars" if source_type == "csv" else "ticks", symbol)

    if source_type == "csv":
        actions_directory = data_config.get("actions_directory") or data_directory
        actions_root = (
            Path(str(actions_directory)).expanduser().resolve() if actions_directory else None
        )
        actions_pattern = data_config.get("actions_file_pattern", "{symbol}_actions.csv")
        if not isinstance(actions_pattern, str) or not actions_pattern:
            actions_pattern = "{symbol}_actions.csv"
        if actions_root is not None:
            for symbol, _ in symbol_paths:
                primary = actions_root / actions_pattern.replace("{symbol}", symbol, 1)
                fallback = actions_root / f"{symbol}_actions.csv"
                for action_path in (primary, fallback):
                    if action_path.is_file():
                        add_candidate(action_path, "corporate_actions", symbol)

    metadata_path = data_config.get("symbol_metadata_csv")
    if isinstance(metadata_path, str) and metadata_path:
        add_candidate(Path(metadata_path), "symbol_metadata")

    files: list[dict[str, Any]] = []
    for entry in candidates.values():
        path = Path(entry["path"])
        try:
            if not path.is_file():
                missing.append({"path": str(path), "reason": "file not found"})
                continue
            files.append(
                {
                    "path": str(path),
                    "roles": sorted(entry["roles"]),
                    "symbols": sorted(entry["symbols"]),
                    "size_bytes": path.stat().st_size,
                    "sha256": _sha256(path),
                }
            )
        except OSError as exc:
            missing.append({"path": str(path), "reason": str(exc)})

    snapshot["files"] = files
    snapshot["missing"] = missing
    snapshot["status"] = "complete" if files and not missing else "partial"
    if not files and not missing:
        snapshot["status"] = "unavailable"
        snapshot["reason"] = "No input files were discovered from the configuration."
    return snapshot


def write_experiment_bundle(
    results: rf.BacktestResults,
    config: rf.BacktestConfig,
    strategy: str,
    output_dir: str | os.PathLike[str],
    *,
    source_config: str | os.PathLike[str] | None = None,
    data_fingerprints: dict[str, Any] | None = None,
) -> Path:
    """Persist a backtest as a portable, checksummed experiment bundle.

    The bundle contains a sanitized config snapshot, report JSON/CSV, performance
    metrics, equity and trade CSVs, a manifest, and checksums. The manifest records
    the strategy name, RegimeFlow and runtime versions, Git commit/dirty state, and
    the source config fingerprint when ``source_config`` names an existing file.
    It also records fingerprints for configured local CSV inputs. Pass a snapshot
    captured before execution with ``data_fingerprints`` to preserve run-start state.
    Secret-like config keys are replaced with ``[REDACTED]`` in the config snapshot
    and JSON report. The original YAML file is fingerprinted but not copied.

    Args:
        results: Completed native backtest results to serialize.
        config: Effective ``BacktestConfig`` used for the run.
        strategy: Registered strategy name or Python strategy identifier.
        output_dir: New bundle directory. Its parent is created when necessary;
            the target itself must not already exist.
        source_config: Optional path to the YAML config file. If it exists, its
            bytes are fingerprinted with SHA-256.
        data_fingerprints: Optional input snapshot captured before execution. If
            omitted, configured local CSV files are fingerprinted while writing.

    Returns:
        The absolute path to the created bundle directory.

    Raises:
        FileExistsError: If ``output_dir`` already exists.
        OSError: If the bundle cannot be written to its parent directory.
        ValueError: If results contain values that cannot be serialized.

    Checksums detect accidental or uncoordinated file changes. They are not a
    digital signature or proof of who created the bundle.
    """
    target = Path(output_dir).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(f"Experiment output already exists: {target}")

    temp_dir = Path(tempfile.mkdtemp(prefix=f".{target.name}-", dir=str(target.parent)))
    try:
        config_snapshot = _backtest_config_dict(config)
        (temp_dir / "resolved-config.json").write_text(
            json.dumps(config_snapshot, indent=2, sort_keys=True, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        report = _redact(json.loads(results.report_json()))
        (temp_dir / "report.json").write_text(
            json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8"
        )
        metrics = _redact(results.performance_summary())
        (temp_dir / "metrics.json").write_text(
            json.dumps(metrics, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8"
        )
        results.equity_curve().to_csv(temp_dir / "equity.csv", index=True)
        results.trades().to_csv(temp_dir / "trades.csv", index=True)
        (temp_dir / "report.csv").write_text(results.report_csv(), encoding="utf-8")

        artifact_hashes = {
            path.name: _sha256(path) for path in sorted(temp_dir.iterdir()) if path.is_file()
        }
        source_hash = None
        if source_config is not None:
            source_path = Path(source_config).expanduser().resolve()
            if source_path.is_file():
                source_hash = _sha256(source_path)
        manifest = {
            "schema_version": 1,
            "experiment_id": target.name,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "strategy": strategy,
            "regimeflow_version": rf.__version__,
            "git": _git_metadata(),
            "environment": {
                "python": sys.version.split()[0],
                "platform": platform.platform(),
                "machine": platform.machine(),
            },
            "source_config_sha256": source_hash,
            "data_fingerprints": (
                data_fingerprints
                if data_fingerprints is not None
                else fingerprint_data_inputs(config)
            ),
            "artifacts": artifact_hashes,
        }
        (temp_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8"
        )
        checksummed = ["manifest.json", *sorted(artifact_hashes)]
        (temp_dir / "integrity.sha256").write_text(
            "".join(f"{_sha256(temp_dir / name)}  {name}\n" for name in checksummed),
            encoding="utf-8",
        )
        os.replace(temp_dir, target)
    except Exception:
        import shutil

        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    return target


def verify_experiment_bundle(
    bundle_dir: str | os.PathLike[str], *, verify_inputs: bool = False
) -> list[str]:
    """Check a bundle's manifest and top-level files against recorded SHA-256 hashes.

    Args:
        bundle_dir: Path to a directory produced by :func:`write_experiment_bundle`.
        verify_inputs: When true, also check each recorded local source file against
            its SHA-256 fingerprint.

    Returns:
        An empty list when all expected files are present and their hashes match;
        otherwise, human-readable problem descriptions. Extra top-level files are
        reported as untracked. This verifies consistency only and does not establish
        authenticity because the manifest and checksum file are not signed.

    The function does not modify the bundle. A nonexistent directory, unreadable
    manifest, unsupported schema, malformed checksum list, missing file, or changed
    artifact is reported in the returned list.
    """
    root = Path(bundle_dir).expanduser().resolve()
    problems: list[str] = []
    manifest_path = root / "manifest.json"
    integrity_path = root / "integrity.sha256"
    if not root.is_dir():
        return [f"Experiment directory does not exist: {root}"]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"Cannot read manifest.json: {exc}"]
    if not isinstance(manifest, dict):
        return ["manifest.json must contain a JSON object"]
    if manifest.get("schema_version") != 1:
        problems.append(f"Unsupported schema_version: {manifest.get('schema_version')!r}")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict) or not all(
        isinstance(name, str) and isinstance(digest, str) for name, digest in artifacts.items()
    ):
        return [*problems, "manifest.json artifacts must map filenames to SHA-256 strings"]
    try:
        lines = integrity_path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        return [*problems, f"Cannot read integrity.sha256: {exc}"]

    recorded: dict[str, str] = {}
    for line in lines:
        try:
            digest, name = line.split("  ", 1)
        except ValueError:
            problems.append(f"Malformed checksum line: {line!r}")
            continue
        if Path(name).name != name:
            problems.append(f"Unsafe artifact path in checksum file: {name!r}")
            continue
        recorded[name] = digest

    if any(Path(name).name != name for name in artifacts):
        return [*problems, "manifest.json contains an unsafe artifact path"]
    expected_names = {"manifest.json", *artifacts.keys()}
    if set(recorded) != expected_names:
        problems.append("Checksum file entries do not match the manifest artifacts")
    try:
        actual_names = {path.name for path in root.iterdir() if path.is_file()}
    except OSError as exc:
        return [*problems, f"Cannot list experiment directory: {exc}"]
    untracked_names = actual_names - expected_names - {"integrity.sha256"}
    if untracked_names:
        problems.append(f"Untracked bundle files: {', '.join(sorted(untracked_names))}")
    for name in sorted(expected_names):
        path = root / name
        expected = recorded.get(name)
        if not path.is_file():
            problems.append(f"Missing artifact: {name}")
        elif expected:
            try:
                if _sha256(path) != expected:
                    problems.append(f"Checksum mismatch: {name}")
            except OSError as exc:
                problems.append(f"Cannot read artifact {name}: {exc}")
    for name, digest in artifacts.items():
        if recorded.get(name) != digest:
            problems.append(f"Manifest checksum mismatch: {name}")
    if verify_inputs:
        data_fingerprints = manifest.get("data_fingerprints")
        if not isinstance(data_fingerprints, dict):
            problems.append("Manifest has no data input fingerprints")
        else:
            if data_fingerprints.get("status") != "complete":
                problems.append(
                    "Data input fingerprints are incomplete: "
                    f"{data_fingerprints.get('status', 'unknown')}"
                )
            input_files = data_fingerprints.get("files")
            if not isinstance(input_files, list):
                problems.append("Manifest data input files must be a list")
            else:
                for item in input_files:
                    if not isinstance(item, dict):
                        problems.append("Malformed data input fingerprint entry")
                        continue
                    raw_path = item.get("path")
                    expected_hash = item.get("sha256")
                    if not isinstance(raw_path, str) or not isinstance(expected_hash, str):
                        problems.append("Data input entry is missing path or SHA-256")
                        continue
                    input_path = Path(raw_path).expanduser()
                    if not input_path.is_absolute():
                        problems.append(f"Data input path is not absolute: {raw_path}")
                        continue
                    if not input_path.is_file():
                        problems.append(f"Data input is missing: {raw_path}")
                        continue
                    try:
                        if _sha256(input_path) != expected_hash:
                            problems.append(f"Data input checksum mismatch: {raw_path}")
                    except OSError as exc:
                        problems.append(f"Cannot read data input {raw_path}: {exc}")
    return problems


__all__ = ["fingerprint_data_inputs", "write_experiment_bundle", "verify_experiment_bundle"]
