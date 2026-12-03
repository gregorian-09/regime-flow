"""Create and verify portable backtest experiment bundles."""

from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import math
import os
import platform
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast

import regimeflow as rf

## Key-name fragments that trigger redaction in persisted bundle artifacts.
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
    "passphrase",
)

_SECRET_TEXT = re.compile(
    r"(?i)(\b[\w.-]*(?:api[_.\-\s]*key|access[_.\-\s]*key|secret|password|passphrase|token|"
    r"credential|authorization)[\w.-]*\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;&]+)"
)
_URL_CREDENTIALS = re.compile(r"(?i)([a-z][a-z0-9+.-]*://)[^/@\s]+@")
_AUTH_HEADER = re.compile(r"(?i)(\bauthorization\s*:\s*)(?:bearer|basic)\s+[^\s,;]+")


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


def _is_secret_key(key: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", key.lower())
    return any(re.sub(r"[^a-z0-9]", "", marker) in normalized for marker in _SECRET_MARKERS)


def _redact(value: Any, key: str = "", secrets: set[str] | None = None) -> Any:
    """Replace sensitive fields and collect their literal values for artifact scrubbing."""
    if _is_secret_key(key):
        if secrets is not None:
            _collect_secret_values(value, secrets)
        return "[REDACTED]"
    if isinstance(value, dict):
        return {
            str(child_key): _redact(child, str(child_key), secrets)
            for child_key, child in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact(child, secrets=secrets) for child in value]
    return _json_value(value)


def _collect_secret_values(value: Any, secrets: set[str]) -> None:
    if isinstance(value, dict):
        for item in value.values():
            _collect_secret_values(item, secrets)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _collect_secret_values(item, secrets)
    elif isinstance(value, (str, int, float)) and str(value):
        secrets.add(str(value))


def _redact_csv(value: str, secrets: set[str]) -> str:
    """Redact sensitive columns and key/value rows in CSV text."""
    reader = csv.reader(io.StringIO(value))
    header = next(reader, None)
    if header is None:
        return value
    sensitive_columns = {index for index, key in enumerate(header) if _is_secret_key(key)}
    for row in reader:
        key_value_row = bool(row) and _is_secret_key(row[0])
        for index, cell in enumerate(row):
            if cell and (index in sensitive_columns or (key_value_row and index > 0)):
                secrets.add(cell)
    reader = csv.reader(io.StringIO(value))
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    for row_number, row in enumerate(reader):
        if row_number == 0:
            writer.writerow(row)
            continue
        key_value_row = bool(row) and _is_secret_key(row[0])
        writer.writerow(
            [
                (
                    "[REDACTED]"
                    if cell and (index in sensitive_columns or (key_value_row and index > 0))
                    else cell
                )
                for index, cell in enumerate(row)
            ]
        )
    return output.getvalue()


def _frame_csv(frame: Any, secrets: set[str]) -> str:
    """Collect sensitive column values, then serialize a result table once."""
    for column in frame.columns:
        if _is_secret_key(str(column)):
            secrets.update(str(value) for value in frame[column].dropna() if str(value))
    return cast(str, frame.to_csv(index=True))


def _redact_text(value: str, secrets: set[str]) -> str:
    """Scrub common inline credentials and known secret values from artifact text."""
    value = _URL_CREDENTIALS.sub(r"\1[REDACTED]@", value)
    value = _AUTH_HEADER.sub(r"\1[REDACTED]", value)
    value = _SECRET_TEXT.sub(r"\1[REDACTED]", value)
    forms: dict[str, bool] = {}
    for secret in secrets:
        if not secret:
            continue
        variants = {
            secret,
            json.dumps(secret, ensure_ascii=True)[1:-1],
            secret.replace('"', '""'),
        }
        for form in variants:
            if form:
                forms[form] = forms.get(form, False) or len(secret) >= 4
    longer = sorted((form for form, broad in forms.items() if broad), key=len, reverse=True)
    shorter = sorted((form for form, broad in forms.items() if not broad), key=len, reverse=True)
    if longer:
        value = re.sub("|".join(map(re.escape, longer)), "[REDACTED]", value)
    if shorter:
        value = re.sub(
            rf"(?<![\w])(?:{'|'.join(map(re.escape, shorter))})(?![\w])",
            "[REDACTED]",
            value,
        )
    return value


def _backtest_config_dict(
    config: rf.BacktestConfig, secrets: set[str] | None = None
) -> dict[str, Any]:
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
    sanitized = _redact({field: getattr(config, field) for field in fields}, secrets=secrets)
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
    """Fingerprint configured local files and describe non-file input sources.

    CSV and memory-mapped sources are content-hashed. Remote/database/plugin
    sources cannot be content-fingerprinted through the current DataSource API;
    their sanitized effective configuration is hashed and their status says so.

    Args:
        config: Effective backtest configuration whose data inputs should be hashed.

    Returns:
        A manifest-ready mapping with a sanitized source-configuration hash,
        per-file SHA-256 and byte size, and explicit missing/unverifiable status.

    This function reads source files but does not modify them. Fingerprinting can
    take time for large datasets. Call it immediately before a run when the hash
    should describe the inputs at run start.
    """
    source_type = str(config.data_source)
    data_config = dict(config.data_config)
    config_secrets: set[str] = set()
    safe_source_config = _redact(data_config, secrets=config_secrets)
    source_config_bytes = _redact_text(
        json.dumps(safe_source_config, sort_keys=True, separators=(",", ":")), config_secrets
    ).encode()
    snapshot: dict[str, Any] = {
        "source_type": source_type,
        "source_config_sha256": hashlib.sha256(source_config_bytes).hexdigest(),
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "status": "unsupported",
        "files": [],
        "missing": [],
    }
    if source_type == "memory":
        snapshot.update(status="complete", reason="Memory source has no external input files.")
        return snapshot

    data_directory = data_config.get("data_directory", "")
    root = (
        Path(data_directory).expanduser().resolve()
        if isinstance(data_directory, str) and data_directory.strip()
        else None
    )
    missing: list[dict[str, str]] = []
    symbols = [str(symbol) for symbol in config.symbols]
    symbol_paths: list[tuple[str, Path]] = []
    local_types = {"csv", "tick_csv", "mmap", "mmap_ticks", "mmap_books"}
    if source_type not in local_types:
        snapshot.update(
            status="unverifiable",
            reason="Source contents are not exposed for fingerprinting; only sanitized source configuration is hashed.",
        )
        return snapshot

    if root is None:
        missing.append({"path": "<data_directory>", "reason": "not configured"})
    elif source_type in {"mmap", "mmap_ticks", "mmap_books"}:
        extension = {"mmap": ".rfb", "mmap_ticks": ".rft", "mmap_books": ".rfob"}[source_type]
        bar_suffixes = {
            "1m": "1m",
            "1min": "1m",
            "5m": "5m",
            "5min": "5m",
            "15m": "15m",
            "15min": "15m",
            "30m": "30m",
            "30min": "30m",
            "1h": "1h",
            "1hour": "1h",
            "4h": "4h",
            "4hour": "4h",
            "1d": "1d",
            "1day": "1d",
            "1w": "1w",
            "1week": "1w",
            "1mo": "1mo",
            "1month": "1mo",
            "volume": "volume",
            "tick": "tick",
            "dollar": "dollar",
        }
        suffix = (
            bar_suffixes.get(str(config.bar_type).lower(), "1d") if source_type == "mmap" else None
        )
        if symbols:
            symbol_paths = [
                (
                    symbol,
                    root / (f"{symbol}_{suffix}{extension}" if suffix else f"{symbol}{extension}"),
                )
                for symbol in symbols
            ]
        elif root.is_dir():
            for path in root.iterdir():
                if (
                    path.is_file()
                    and path.suffix == extension
                    and (suffix is None or path.stem.endswith(f"_{suffix}"))
                ):
                    inferred = path.stem[: -(len(suffix) + 1)] if suffix else path.stem
                    symbol_paths.append((inferred, path))
    else:
        pattern = data_config.get("file_pattern")
        if not isinstance(pattern, str) or not pattern:
            pattern = "{symbol}_ticks.csv" if source_type == "tick_csv" else "{symbol}.csv"
        if root is not None and symbols:
            symbol_paths = [
                (symbol, root / pattern.replace("{symbol}", symbol, 1)) for symbol in symbols
            ]
        elif root is not None and root.is_dir():
            marker = pattern.find("{symbol}")
            prefix = pattern[:marker] if marker >= 0 else ""
            suffix = pattern[marker + len("{symbol}") :] if marker >= 0 else ""
            for path in root.iterdir():
                filename = path.name
                if not path.is_file() or (prefix and not filename.startswith(prefix)):
                    continue
                if suffix and not filename.endswith(suffix):
                    continue
                inferred = filename[len(prefix) : len(filename) - len(suffix) if suffix else None]
                if inferred:
                    symbol_paths.append((inferred, path))

    candidates: dict[str, dict[str, Any]] = {}

    def add_candidate(path: Path, role: str, symbol: str | None = None) -> None:
        resolved = path.expanduser().resolve()
        key = str(resolved)
        entry = candidates.setdefault(
            key,
            {
                "path": key,
                "display_path": _redact_text(key, config_secrets),
                "roles": set(),
                "symbols": set(),
            },
        )
        entry["roles"].add(role)
        if symbol:
            entry["symbols"].add(symbol)

    for symbol, path in symbol_paths:
        role = (
            "bars"
            if source_type in {"csv", "mmap"}
            else "order_books" if source_type == "mmap_books" else "ticks"
        )
        add_candidate(path, role, symbol)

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
                action_path = primary if primary.is_file() else fallback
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
                missing.append({"path": entry["display_path"], "reason": "file not found"})
                continue
            files.append(
                {
                    "path": entry["display_path"],
                    "path_redacted": entry["display_path"] != entry["path"],
                    "roles": sorted(entry["roles"]),
                    "symbols": sorted(entry["symbols"]),
                    "size_bytes": path.stat().st_size,
                    "sha256": _sha256(path),
                }
            )
        except OSError as exc:
            missing.append(
                {
                    "path": entry["display_path"],
                    "reason": _redact_text(str(exc), config_secrets),
                }
            )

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
    It also records fingerprints for configured local inputs. Pass a snapshot
    captured before execution with ``data_fingerprints`` to preserve run-start state.
    Secret-like keys and known secret values are redacted in all generated text
    artifacts. The original YAML file is fingerprinted but not copied.

    Args:
        results: Completed native backtest results to serialize.
        config: Effective ``BacktestConfig`` used for the run.
        strategy: Registered strategy name or Python strategy identifier.
        output_dir: New bundle directory. Its parent is created when necessary;
            the target itself must not already exist.
        source_config: Optional path to the YAML config file. If it exists, its
            bytes are fingerprinted with SHA-256.
        data_fingerprints: Optional input snapshot captured before execution. If
            omitted, configured local files are fingerprinted while writing.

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
        secrets: set[str] = set()
        config_snapshot = _backtest_config_dict(config, secrets)
        report = _redact(json.loads(results.report_json()), secrets=secrets)
        metrics = _redact(results.performance_summary(), secrets=secrets)
        equity_csv = _frame_csv(results.equity_curve(), secrets)
        trades_csv = _frame_csv(results.trades(), secrets)
        report_csv = _redact_csv(results.report_csv(), secrets)
        (temp_dir / "resolved-config.json").write_text(
            _redact_text(
                json.dumps(config_snapshot, indent=2, sort_keys=True, allow_nan=False) + "\n",
                secrets,
            ),
            encoding="utf-8",
        )
        (temp_dir / "report.json").write_text(
            _redact_text(
                json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n", secrets
            ),
            encoding="utf-8",
        )
        (temp_dir / "metrics.json").write_text(
            _redact_text(
                json.dumps(metrics, indent=2, sort_keys=True, allow_nan=False) + "\n", secrets
            ),
            encoding="utf-8",
        )
        for name, content in (
            ("equity.csv", equity_csv),
            ("trades.csv", trades_csv),
        ):
            (temp_dir / name).write_text(_redact_text(content, secrets), encoding="utf-8")
        (temp_dir / "report.csv").write_text(_redact_text(report_csv, secrets), encoding="utf-8")

        artifact_hashes = {
            path.name: _sha256(path) for path in sorted(temp_dir.iterdir()) if path.is_file()
        }
        source_hash = None
        if source_config is not None:
            source_path = Path(source_config).expanduser().resolve()
            if source_path.is_file():
                source_hash = _sha256(source_path)
        fingerprints = copy.deepcopy(
            data_fingerprints if data_fingerprints is not None else fingerprint_data_inputs(config)
        )
        if isinstance(fingerprints, dict):
            for item in fingerprints.get("files", []):
                if isinstance(item, dict) and isinstance(item.get("path"), str):
                    path = item["path"]
                    safe_path = _redact_text(path, secrets)
                    item["path_redacted"] = item.get("path_redacted", False) or safe_path != path
                    item["path"] = safe_path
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
            "data_fingerprints": fingerprints,
            "artifacts": artifact_hashes,
        }
        (temp_dir / "manifest.json").write_text(
            _redact_text(
                json.dumps(manifest, indent=2, sort_keys=True, allow_nan=False) + "\n", secrets
            ),
            encoding="utf-8",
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
                    if item.get("path_redacted") is True:
                        problems.append(
                            "Data input path contains redacted credentials and cannot be re-opened"
                        )
                        continue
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
