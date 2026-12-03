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


def write_experiment_bundle(
    results: rf.BacktestResults,
    config: rf.BacktestConfig,
    strategy: str,
    output_dir: str | os.PathLike[str],
    *,
    source_config: str | os.PathLike[str] | None = None,
) -> Path:
    """Persist a backtest as a portable, checksummed experiment bundle.

    The bundle contains a sanitized config snapshot, report JSON/CSV, performance
    metrics, equity and trade CSVs, a manifest, and checksums. The manifest records
    the strategy name, RegimeFlow and runtime versions, Git commit/dirty state, and
    the source config fingerprint when ``source_config`` names an existing file.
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


def verify_experiment_bundle(bundle_dir: str | os.PathLike[str]) -> list[str]:
    """Check a bundle's manifest and top-level files against recorded SHA-256 hashes.

    Args:
        bundle_dir: Path to a directory produced by :func:`write_experiment_bundle`.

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
    return problems


__all__ = ["write_experiment_bundle", "verify_experiment_bundle"]
