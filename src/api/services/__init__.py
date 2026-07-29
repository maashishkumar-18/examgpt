"""
API Services
Business logic extracted from route handlers.

Each service has a single responsibility:
- DocumentService: CRUD for document metadata (SQLite-backed)
- IngestionService: Full ingestion pipeline orchestration
"""

from src.api.services.document_service import DocumentService, DocumentRecord
from src.api.services.ingestion_service import IngestionService

__all__ = [
    "DocumentService",
    "DocumentRecord",
    "IngestionService",
]