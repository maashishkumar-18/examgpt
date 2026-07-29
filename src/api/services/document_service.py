"""
Document Service
Manages document metadata CRUD operations with SQLite persistence.

Single responsibility: document record lifecycle.
No ingestion logic, no vector store access.
"""

import sqlite3
import json
import logging
from typing import Optional, List, Tuple, Union, Any
from datetime import datetime, timezone
from dataclasses import dataclass
from enum import Enum

logger = logging.getLogger(__name__)


class DocumentStatus(str, Enum):
    """Document processing status."""
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class DocumentRecord:
    """Metadata for an uploaded document."""
    document_id: str
    filename: str
    namespace: str
    status: DocumentStatus
    course_name: str
    chapter_title: str
    file_size: int
    file_extension: str
    exam_id: str = ""
    document_type: str = "study_material"  # "study_material" | "syllabus" | "sample_questions"
    chunks_created: Optional[int] = None
    error_message: Optional[str] = None
    created_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    failed_at: Optional[datetime] = None

    def to_dict(self) -> dict:
        """Serialize to dictionary."""
        return {
            "document_id": self.document_id,
            "filename": self.filename,
            "namespace": self.namespace,
            "status": self.status.value,
            "course_name": self.course_name,
            "chapter_title": self.chapter_title,
            "file_size": self.file_size,
            "file_extension": self.file_extension,
            "exam_id": self.exam_id,
            "document_type": self.document_type,
            "chunks_created": self.chunks_created,
            "error_message": self.error_message,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "failed_at": self.failed_at.isoformat() if self.failed_at else None,
        }

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "DocumentRecord":
        """Create from a database row."""
        def parse_datetime(val: Optional[str]) -> Optional[datetime]:
            if val is None:
                return None
            try:
                dt = datetime.fromisoformat(val)
                return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
            except (ValueError, TypeError):
                return None

        return cls(
            document_id=row["document_id"],
            filename=row["filename"],
            namespace=row["namespace"],
            status=DocumentStatus(row["status"]),
            course_name=row["course_name"],
            chapter_title=row["chapter_title"],
            file_size=row["file_size"],
            file_extension=row["file_extension"],
            exam_id=row["exam_id"] if "exam_id" in row.keys() else "",
            document_type=row["document_type"] if "document_type" in row.keys() else "study_material",
            chunks_created=row["chunks_created"],
            error_message=row["error_message"],
            created_at=parse_datetime(row["created_at"]),
            started_at=parse_datetime(row["started_at"]),
            completed_at=parse_datetime(row["completed_at"]),
            failed_at=parse_datetime(row["failed_at"]),
        )


class DocumentService:
    """
    CRUD operations for document metadata.
    
    Backed by SQLite — survives server restarts.
    No ingestion logic, no vector store access.
    """
    
    def __init__(self, db_provider):
        """
        Initialize document service.
        
        Args:
            db_provider: SQLiteProvider instance (shares the same DB)
        """
        self._cm = db_provider._cm
        self._ensure_table()
    
    def _ensure_table(self) -> None:
        """Create documents table if it doesn't exist, and migrate older
        tables (created before exam scoping existed) with an ALTER TABLE."""
        conn = self._cm.get_connection()
        conn.execute("""
            CREATE TABLE IF NOT EXISTS documents (
                document_id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                namespace TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                course_name TEXT NOT NULL DEFAULT '',
                chapter_title TEXT NOT NULL DEFAULT '',
                file_size INTEGER NOT NULL DEFAULT 0,
                file_extension TEXT NOT NULL DEFAULT '',
                exam_id TEXT NOT NULL DEFAULT '',
                document_type TEXT NOT NULL DEFAULT 'study_material',
                chunks_created INTEGER,
                error_message TEXT,
                created_at TEXT,
                started_at TEXT,
                completed_at TEXT,
                failed_at TEXT
            )
        """)

        existing_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(documents)").fetchall()
        }
        if "exam_id" not in existing_columns:
            conn.execute("ALTER TABLE documents ADD COLUMN exam_id TEXT NOT NULL DEFAULT ''")
            logger.info("Migrated documents table: added exam_id column")
        if "document_type" not in existing_columns:
            conn.execute(
                "ALTER TABLE documents ADD COLUMN document_type TEXT NOT NULL DEFAULT 'study_material'"
            )
            logger.info("Migrated documents table: added document_type column")

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_documents_status
            ON documents(status)
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_documents_exam
            ON documents(exam_id)
        """)
        conn.commit()
    
    # ========================================================================
    # CRUD Operations
    # ========================================================================
    
    def create_document(
        self,
        document_id: str,
        filename: str,
        namespace: str,
        course_name: str,
        chapter_title: str,
        file_size: int,
        file_extension: str,
        exam_id: str = "",
        document_type: str = "study_material",
    ) -> DocumentRecord:
        """
        Create a new document record with PENDING status.

        Args:
            document_id: Unique document identifier
            filename: Original filename
            namespace: Pinecone namespace
            course_name: Course name from user or metadata
            chapter_title: Chapter title from user or metadata
            file_size: File size in bytes
            file_extension: File extension (e.g., ".pdf")
            exam_id: The Exam this document was uploaded to — scopes which
                Exam's retrieval calls can search it (see
                list_documents(exam_id=...) and each controller's
                _resolve_namespaces())
            document_type: "study_material" (default), "syllabus", or
                "sample_questions" — propagated onto every ingested
                chunk's metadata (see ChunkEnricher.enrich(upload_type=...))

        Returns:
            Created DocumentRecord
        """
        now = datetime.now(timezone.utc).isoformat()
        conn = self._cm.get_connection()

        conn.execute(
            """INSERT INTO documents
               (document_id, filename, namespace, status, course_name, chapter_title,
                file_size, file_extension, exam_id, document_type, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (document_id, filename, namespace, DocumentStatus.PENDING.value,
             course_name, chapter_title, file_size, file_extension, exam_id,
             document_type, now)
        )
        conn.commit()

        logger.info(f"Created document record: {document_id} ({filename}, exam_id={exam_id!r})")

        return self.get_document(document_id)
    
    def get_document(self, document_id: str) -> Optional[DocumentRecord]:
        """
        Get a document by ID.
        
        Args:
            document_id: Document identifier
            
        Returns:
            DocumentRecord or None if not found
        """
        conn = self._cm.get_connection()
        row = conn.execute(
            "SELECT * FROM documents WHERE document_id = ?",
            (document_id,)
        ).fetchone()
        
        if row is None:
            return None
        
        return DocumentRecord.from_row(row)
    
    def list_documents(
        self,
        status: Optional[Union[DocumentStatus, str]] = None,
        limit: int = 20,
        offset: int = 0,
        exam_id: Optional[str] = None,
        document_type: Optional[str] = None,
    ) -> Tuple[List[DocumentRecord], int]:
        """
        List documents with optional status/Exam/type filtering and pagination.

        Args:
            status: Optional status filter — a DocumentStatus enum member,
                or its raw string value (accepted so callers outside the
                API layer, e.g. application-layer controllers, don't need
                to import this API-layer enum)
            limit: Maximum documents to return
            offset: Number of documents to skip
            exam_id: Optional Exam filter. Pass the current Exam's ID so
                retrieval only searches documents uploaded to that Exam —
                omitting this returns documents across every Exam, which
                is almost never what a controller wants (it's how document
                isolation between Exams used to be missing entirely).
            document_type: Optional filter — "study_material", "syllabus",
                or "sample_questions". E.g. pass "syllabus" to check
                whether an Exam has an uploaded syllabus at all.

        Returns:
            Tuple of (documents, total_count)
        """
        conn = self._cm.get_connection()

        conditions = []
        params: List[Any] = []
        if status:
            conditions.append("status = ?")
            params.append(status.value if isinstance(status, DocumentStatus) else status)
        if exam_id is not None:
            conditions.append("exam_id = ?")
            params.append(exam_id)
        if document_type is not None:
            conditions.append("document_type = ?")
            params.append(document_type)

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

        rows = conn.execute(
            f"SELECT * FROM documents {where_clause} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (*params, limit, offset)
        ).fetchall()

        count_row = conn.execute(
            f"SELECT COUNT(*) as cnt FROM documents {where_clause}",
            params
        ).fetchone()

        documents = [DocumentRecord.from_row(row) for row in rows]
        total = count_row["cnt"] if count_row else 0

        return documents, total
    
    def update_status(
        self,
        document_id: str,
        status: DocumentStatus,
        chunks_created: Optional[int] = None,
        error_message: Optional[str] = None,
    ) -> Optional[DocumentRecord]:
        """
        Update document status and associated fields.
        
        Args:
            document_id: Document identifier
            status: New status
            chunks_created: Number of chunks (set on completion)
            error_message: Error description (set on failure)
            
        Returns:
            Updated DocumentRecord or None if not found
        """
        conn = self._cm.get_connection()
        now = datetime.now(timezone.utc).isoformat()
        
        # Build update query dynamically based on status
        updates = ["status = ?"]
        params = [status.value]
        
        if status == DocumentStatus.PROCESSING:
            updates.append("started_at = ?")
            params.append(now)
        elif status == DocumentStatus.COMPLETED:
            updates.append("completed_at = ?")
            params.append(now)
            if chunks_created is not None:
                updates.append("chunks_created = ?")
                params.append(chunks_created)
        elif status == DocumentStatus.FAILED:
            updates.append("failed_at = ?")
            params.append(now)
            if error_message:
                updates.append("error_message = ?")
                params.append(error_message)
        
        params.append(document_id)
        
        conn.execute(
            f"UPDATE documents SET {', '.join(updates)} WHERE document_id = ?",
            params
        )
        conn.commit()
        
        logger.info(f"Updated document {document_id} status: {status.value}")
        
        return self.get_document(document_id)
    
    def delete_document(self, document_id: str) -> bool:
        """
        Delete a document record.
        
        Args:
            document_id: Document identifier
            
        Returns:
            True if deleted, False if not found
        """
        conn = self._cm.get_connection()
        cursor = conn.execute(
            "DELETE FROM documents WHERE document_id = ?",
            (document_id,)
        )
        conn.commit()
        
        deleted = cursor.rowcount > 0
        if deleted:
            logger.info(f"Deleted document record: {document_id}")
        
        return deleted
    
    def get_total_chunks(self) -> int:
        """Get total chunks across all completed documents."""
        conn = self._cm.get_connection()
        row = conn.execute(
            "SELECT COALESCE(SUM(chunks_created), 0) as total FROM documents WHERE status = ?",
            (DocumentStatus.COMPLETED.value,)
        ).fetchone()
        return row["total"] if row else 0
    
    def get_document_count_by_status(self) -> dict:
        """Get count of documents grouped by status."""
        conn = self._cm.get_connection()
        rows = conn.execute(
            "SELECT status, COUNT(*) as cnt FROM documents GROUP BY status"
        ).fetchall()
        return {row["status"]: row["cnt"] for row in rows}