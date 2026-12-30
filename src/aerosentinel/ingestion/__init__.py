"""Durable ingestion of historical air-quality observations."""


class IngestionError(RuntimeError):
    """An ingestion operation failed with a user-facing explanation."""
