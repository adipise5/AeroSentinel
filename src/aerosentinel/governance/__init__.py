"""Deterministic and auditable model recovery."""


class RecoveryError(RuntimeError):
    """A recovery request cannot safely proceed."""
