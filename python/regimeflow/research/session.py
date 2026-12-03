from __future__ import annotations

from dataclasses import dataclass
from os import PathLike
from typing import Any

import regimeflow as rf


@dataclass
class ParityResult:
    """Structured result returned by backtest/live configuration parity checks.

    Attributes:
        status: Overall check status, normally ``pass``, ``warn``, or ``fail``.
        hard_errors: Compatibility failures that prevent parity.
        warnings: Differences that do not independently fail the check.
        backtest_values: Relevant values extracted from the backtest config.
        live_values: Relevant values extracted from the live config.
        compat_matrix: Per-setting compatibility result details.
    """

    ## Overall check status, normally ``pass``, ``warn``, or ``fail``.
    status: str
    ## Compatibility failures that prevent parity.
    hard_errors: list[str]
    ## Differences that do not independently fail the check.
    warnings: list[str]
    ## Relevant values extracted from the backtest config.
    backtest_values: dict[str, str]
    ## Relevant values extracted from the live config.
    live_values: dict[str, str]
    ## Per-setting compatibility result details.
    compat_matrix: dict[str, str]


def parity_check(
    backtest_config: rf.Config | dict[str, Any], live_config: rf.Config | dict[str, Any]
) -> ParityResult:
    """Compare the backtest and live configuration surfaces for parity.

    Args:
        backtest_config: Native ``Config`` object or mapping for the backtest.
        live_config: Native ``Config`` object or mapping for live execution.

    Returns:
        A :class:`ParityResult` containing the overall status, errors, warnings,
        extracted values, and per-setting compatibility details.

    Raises:
        TypeError: If a mapping cannot be converted to the native config type.
        RuntimeError: If the native parity checker rejects either config.
    """
    if isinstance(backtest_config, dict):
        backtest_cfg = rf.Config(backtest_config)
    else:
        backtest_cfg = backtest_config
    if isinstance(live_config, dict):
        live_cfg = rf.Config(live_config)
    else:
        live_cfg = live_config

    report = rf._core.parity_check(backtest_cfg, live_cfg)
    return ParityResult(
        status=report.get("status", "unknown"),
        hard_errors=list(report.get("hard_errors", [])),
        warnings=list(report.get("warnings", [])),
        backtest_values=dict(report.get("backtest_values", {})),
        live_values=dict(report.get("live_values", {})),
        compat_matrix=dict(report.get("compat_matrix", {})),
    )


class ResearchSession:
    """Own a backtest configuration for repeated research and parity workflows.

    Construct a session from either a YAML path or a Python mapping. The session
    keeps both the native backtest configuration and (when available) a generic
    config object used by parity checks. Runs are synchronous and delegate to the
    native backtest engine.
    """

    def __init__(self, config_path: str | None = None, config: dict[str, Any] | None = None):
        """Load a research config from a YAML path or a Python mapping.

        Args:
            config_path: Optional YAML path. When provided, it takes precedence
                over ``config`` and is retained for experiment provenance.
            config: Optional mapping used when ``config_path`` is omitted.

        If neither argument is provided, the session is created without a config;
        run and parity methods then raise ``ValueError``. Create a new session with
        a config to use those methods. Config loading and validation errors from
        the native bindings propagate to the caller.
        """
        ## Source YAML path retained for experiment provenance.
        self._config_path = config_path
        ## Generic native config used by parity checks.
        self._raw_config = None
        ## Parsed config used by the backtest engine and artifact writer.
        self._backtest_config = None

        if config_path:
            self._raw_config = rf.load_config(config_path)
            self._backtest_config = rf.BacktestConfig.from_yaml(config_path)
        elif config is not None:
            self._raw_config = rf.Config(config)
            self._backtest_config = rf.BacktestConfig.from_dict(config)

    @property
    def backtest_config(self) -> rf.BacktestConfig | None:
        """Return the native backtest config, or ``None`` if none was loaded."""
        return self._backtest_config

    @property
    def raw_config(self) -> rf.Config | None:
        """Return the generic native config used by parity checks, if available."""
        return self._raw_config

    def run_backtest(self, strategy: rf.Strategy | str) -> rf.BacktestResults:
        """Run the configured backtest synchronously and return native results.

        Args:
            strategy: Registered strategy name or a Python ``Strategy`` instance.

        Returns:
            Native ``BacktestResults`` containing metrics, equity, trades, and reports.

        Raises:
            ValueError: If no backtest config was loaded.
            RuntimeError: If the engine cannot execute the config or strategy.
        """
        if self._backtest_config is None:
            raise ValueError("No backtest config loaded")
        engine = rf.BacktestEngine(self._backtest_config)
        return engine.run(strategy)

    def run_experiment(
        self,
        strategy: rf.Strategy | str,
        output_dir: str | PathLike[str],
    ) -> tuple[rf.BacktestResults, str]:
        """Run a backtest and persist its results as a checksummed experiment bundle.

        Args:
            strategy: Registered strategy name or an initialized Python strategy.
            output_dir: New directory for the bundle. Its parent is created when
                needed; an existing target raises ``FileExistsError``.

        Returns:
            A pair containing the native ``BacktestResults`` and the absolute bundle
            directory path as a string.

        Raises:
            ValueError: If this session has no backtest config loaded.
            FileExistsError: If ``output_dir`` already exists.
            OSError: If the experiment artifacts cannot be written.

        Configuration fields identified as secret-like are redacted in stored JSON.
        The source YAML is fingerprinted when the session was created from a path.
        Local CSV inputs are hashed before the run; other data sources are marked
        unsupported in the manifest. Hashing large input files adds disk I/O.
        """
        if self._backtest_config is None:
            raise ValueError("No backtest config loaded")
        from ..experiment import fingerprint_data_inputs, write_experiment_bundle

        data_fingerprints = fingerprint_data_inputs(self._backtest_config)
        results = self.run_backtest(strategy)
        strategy_name = (
            strategy
            if isinstance(strategy, str)
            else (f"{strategy.__class__.__module__}:{strategy.__class__.__qualname__}")
        )
        bundle_path = write_experiment_bundle(
            results,
            self._backtest_config,
            strategy_name,
            output_dir,
            source_config=self._config_path,
            data_fingerprints=data_fingerprints,
        )
        return results, str(bundle_path)

    def parity_check(
        self, live_config_path: str | None = None, live_config: dict[str, Any] | None = None
    ) -> ParityResult:
        """Compare this session's backtest config with a live config.

        Args:
            live_config_path: YAML config path for live execution. Takes precedence
                over ``live_config`` when both are provided.
            live_config: Mapping for live execution, used when no path is given.

        Returns:
            A :class:`ParityResult` summarizing parity and compatibility evidence.

        Raises:
            ValueError: If this session has no config or neither live config input
                is provided.
        """
        if self._raw_config is None:
            raise ValueError("No backtest config loaded")
        if live_config_path:
            live_cfg = rf.load_config(live_config_path)
        elif live_config is not None:
            live_cfg = rf.Config(live_config)
        else:
            raise ValueError("live_config_path or live_config is required")
        return parity_check(self._raw_config, live_cfg)
