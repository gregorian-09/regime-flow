# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.0.17] - 2026-12-03

### Added
- Added portable experiment bundles with provenance metadata, artifact checksums, and verification.
- Added local input fingerprints for CSV, tick CSV, and memory-mapped sources, with explicit
  no-file and unverifiable states for memory and remote/database/plugin sources.

### Fixed
- Redacted known credentials across experiment bundle artifacts, including JSON-escaped and
  CSV-escaped representations.

## [1.0.16] - 2026-09-14

### Fixed
- Kept Linux manylinux wheel builds on binary-compatible NumPy and pandas dependencies while
  excluding the unsupported Python 3.14 Linux target.

## [1.0.15] - 2026-09-14

### Fixed
- Linked the platform thread target to threaded engine and live executables so source and wheel
  builds resolve `pthread_create` on older Linux toolchains.

## [1.0.14] - 2026-09-14

### Fixed
- Prevented cibuildwheel's explicit CMake environment from re-enabling repository tests during
  package builds on older manylinux toolchains.

## [1.0.13] - 2026-09-14

### Added
- Added a public research-to-deployment feature direction covering reproducible experiment
  manifests, data lineage, run comparison, promotion gates, and paper-to-live workflows in
  `unique.md`.
- Added thread-safe snapshot accessors for live execution-quality metrics.

### Changed
- Replaced unsafe pending linked-list ownership in event queues and live event delivery with
  synchronized storage and explicit shutdown admission control.
- Made backtest timing, forced liquidation, callbacks, and live order state more deterministic
  and auditable.
- Hardened allocation, order-book validation, mmap checksum persistence, and websocket retry
  handling.
- Scoped compiler diagnostics and sanitizer settings to RegimeFlow targets and tightened
  dependency/source configuration.
- Improved Python binding discovery, native re-exports, integer validation, and modern typing.

### Fixed
- Prevented concurrent producers, broker callbacks, and shutdown paths from racing over shared
  state.
- Preserved legacy `Ok`/`Err` and execution-quality APIs while adding safer alternatives.
- Added stronger regression coverage for concurrency, normalization, cleanup, persistence, and
  binding behavior.

## [1.0.12] - 2026-06-14

### Changed
- Documented the native-code quality gates, concurrency hardening, mmap checksum persistence, live thread-safety boundaries, and tag-based publishing workflow.
- Added a release metadata validation gate so tag-based publishing fails when package versions drift.
- Standardized publishing ownership around `.github/workflows/publish.yml` and removed stale release logic from CI.
- Expanded wheel publishing to include Python 3.13 and 3.14.
- Switched PyPI release publishing to Trusted Publishing/OIDC and added `twine check` validation before upload.
- Published Linux package repositories under `gh-pages/packages` to avoid overwriting the documentation site.
- Expanded the public README with prerequisites, installation paths, platform support, a working example, and links to the published docs site.
- Added `CONTRIBUTING.md` with contributor build, test, and plugin-development guidance.
- Removed `progress.md` from the repository root to keep the public repo surface focused on user and contributor documentation.
- Moved Python packaging to the repository root so source distributions include the native CMake project they need to build.

### Fixed
- Fixed `pip install regimeflow` source builds by generating sdists from the repository root instead of the `python/` subdirectory.
- Updated editable-install docs and release workflows to use `pip install -e .` and root-level Python packaging metadata.

## [1.0.11] - 2026-04-10

### Changed
- Aligned the project, Python package, and Linux package metadata with the `1.0.11` release series.
- Standardized release packaging around tag-derived versioning so release artifacts follow the published tag.

### Fixed
- Fixed Windows release wheel builds by correcting Windows system-header include order in the live engine.
- Made Linux package publication tolerate missing or misconfigured signing secrets by falling back to unsigned repository metadata when no signing key is available in CI.

## [1.0.1] - 2026-02-20

### Fixed
- Built Python wheels from the `python/` package directory in the release job.
- Resolved a Windows stack overflow in live engine integration tests by allocating the engine on the heap.
- Fixed Windows dynamic plugin test lookup for `regimeflow_test_plugin.dll`.
- Ensured cibuildwheel uses a compatible CMake policy minimum when fetching dependencies.

## [1.0.0] - 2026-02-19

### Added
- Windows support for dynamic plugin loading, plus docs updates for plugin platform support.

### Changed
- Skipped Windows Debug tests in CI to keep pipelines fast while keeping Release as the gating test run.
- Triggered CI on version tags (`v*`) so tag pushes can create releases.
