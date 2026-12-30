# ADR 0001 · Local package foundation

Accepted 28 December 2026

AeroSentinel needs a developer workflow that works with a 16 GB Apple Silicon laptop and a ₹0 cloud budget. The available uv-managed Python 3.12 runtime meets the foundation requirements. The proposed CrewAI metadata accepts 3.12, so the project targets that minor version and will verify full dependency compatibility by layer.

Use a single src-layout Python distribution and a console entry point, with uv for dependency resolution and installation. Use Pydantic Settings to validate process configuration. Use Ruff and pytest for development checks. Adopt Apache-2.0 for AeroSentinel application code. Future service dependencies get their own version, license and architecture checks when introduced.

The diagnostic can run with a provisioned environment and has no service dependencies. The repository starts with one Python runtime and one dependency graph. Later dependencies must justify their resource cost and have native Apple Silicon or Linux ARM64 support where applicable.

[ADR 0002](0002-wire-contracts-and-local-profiles.md) records the later Layer 0 additions.
