"""
Document Routes
Upload, status check, listing, and deletion of study materials.

Architecture:
    POST /documents/upload   → validate → return doc_id → background ingestion
    GET  /documents/{id}     → document metadata
    GET  /documents/{id}/status → ingestion progress
    GET  /documents          → list all documents (paginated)
    DELETE /documents/{id}   → remove document and vectors
"""

import uuid
import logging
from typing import Optional
from pathlib import Path
from datetime import datetime, timezone
from fastapi import APIRouter, UploadFile, File, Form, Query, HTTPException, BackgroundTasks, Depends
from fastapi.responses import JSONResponse

from src.application.config import StudentProfile
from src.api.dependencies import get_container, get_current_profile
from src.api.models import (
    DocumentUploadResponse,
    DocumentStatusResponse,
    DocumentStatus,
    MetaInfo,
    BaseResponse,
)
from src.api.services.document_service import DocumentService
from src.api.services.ingestion_service import IngestionService

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Documents"])

# The three upload zones the vision calls for: study material (mandatory
# for a plan to be generated at all — enforced by PlannerController, not
# here), syllabus (optional — if present, drives the topic hierarchy
# directly instead of deriving it), and sample/PYQ/assignment questions
# (optional — retrieved per-concept for exam-ready answers).
ALLOWED_DOCUMENT_TYPES = {"study_material", "syllabus", "sample_questions"}


# ============================================================================
# Services
# ============================================================================

def _get_document_service() -> DocumentService:
    """Get document service instance from container."""
    container = get_container()
    return container.document_service


def _get_ingestion_service() -> IngestionService:
    """Get ingestion service instance from container."""
    container = get_container()
    return container.ingestion_service


# ============================================================================
# Background Ingestion
# ============================================================================

def _run_ingestion_background(
    document_id: str,
    file_path: str,
    original_filename: str,
    course_name: str,
    chapter_title: str,
    namespace: str,
    document_type: str = "study_material",
):
    """
    Run the full ingestion pipeline in a background thread.
    Updates document status through the document service.
    """
    doc_service = _get_document_service()
    ingestion_service = _get_ingestion_service()

    try:
        # Update status to processing
        doc_service.update_status(
            document_id,
            DocumentStatus.PROCESSING,
        )

        # Run ingestion pipeline
        chunks_created = ingestion_service.ingest_document(
            file_path=file_path,
            original_filename=original_filename,
            course_name=course_name,
            chapter_title=chapter_title,
            namespace=namespace,
            document_id=document_id,
            upload_type=document_type,
        )

        # Update status to completed
        doc_service.update_status(
            document_id,
            DocumentStatus.COMPLETED,
            chunks_created=chunks_created,
        )

        logger.info(
            f"Ingestion complete: {document_id} "
            f"({chunks_created} chunks in namespace '{namespace}')"
        )

    except Exception as e:
        logger.error(f"Ingestion failed for {document_id}: {e}", exc_info=True)

        doc_service.update_status(
            document_id,
            DocumentStatus.FAILED,
            error_message=str(e),
        )
        
    finally:
        # Clean up temp file
        try:
            Path(file_path).unlink()
        except Exception as e:
            logger.warning(f"Failed to delete temp file {file_path}: {e}")


def _generate_namespace(filename: str, course_name: str) -> str:
    """Generate a deterministic namespace for a document."""
    import hashlib
    
    # Sanitize and limit lengths
    clean_name = filename.lower().replace(" ", "_")[:30]
    clean_course = course_name.lower().replace(" ", "_")[:30]
    
    # Create a unique hash for the document
    content_hash = hashlib.md5(f"{filename}:{course_name}".encode()).hexdigest()[:8]
    
    return f"{clean_course}_{clean_name}_{content_hash}"


def _validate_file(file: UploadFile) -> tuple[str, bool]:
    """
    Validate uploaded file.
    
    Returns:
        tuple: (file_extension, is_valid)
    """
    config = get_container().config

    # Check filename
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")
    
    # Get extension
    file_ext = Path(file.filename).suffix.lower()
    
    # Validate extension
    allowed_extensions = set(config.allowed_file_extensions)
    if file_ext not in allowed_extensions:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type: {file_ext}. Allowed: {', '.join(allowed_extensions)}"
        )
    
    # Note: MIME type validation should be done by reading first bytes
    # but we can't read the file here as it would consume the stream
    # This is done after saving the file
    
    return file_ext, True


# ============================================================================
# Routes
# ============================================================================

@router.post("/documents/upload", response_model=DocumentUploadResponse)
async def upload_document(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    course_name: str = Form(default="Unknown Course"),
    chapter_title: str = Form(default="Unknown Chapter"),
    document_type: str = Form(
        default="study_material",
        description="One of: study_material, syllabus, sample_questions",
    ),
    profile: StudentProfile = Depends(get_current_profile),
):
    """
    Upload a document for ingestion, tagged with which of the three
    upload zones it belongs to (study_material / syllabus /
    sample_questions).

    Returns immediately with a document_id.
    Ingestion runs in the background.
    Poll GET /documents/{id}/status for progress.

    Supported formats: PDF, PPTX, DOCX
    Max file size: 50MB (configurable)
    """
    config = get_container().config
    doc_service = _get_document_service()

    exam = profile.active_exam
    if exam is None:
        raise HTTPException(
            status_code=400,
            detail="No active Exam. Create one (POST /exams) before uploading documents.",
        )

    if document_type not in ALLOWED_DOCUMENT_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid document_type '{document_type}'. Must be one of: {', '.join(sorted(ALLOWED_DOCUMENT_TYPES))}",
        )

    # Validate file
    file_ext, _ = _validate_file(file)

    # Read file content
    content = await file.read()

    # Validate file size
    if len(content) > config.max_file_size_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File too large. Maximum size: {config.max_file_size_mb}MB"
        )

    # Validate empty file
    if len(content) == 0:
        raise HTTPException(status_code=400, detail="Empty file uploaded")

    # Generate document ID and namespace
    document_id = f"doc_{uuid.uuid4().hex[:12]}"
    namespace = _generate_namespace(file.filename, course_name)
    original_filename = file.filename

    # Save uploaded file temporarily
    temp_dir = Path(config.upload_directory)
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_path = temp_dir / f"{document_id}{file_ext}"
    temp_path.write_bytes(content)

    # Create document record, scoped to the active Exam so retrieval for
    # this Exam never searches another Exam's documents (see
    # DocumentService.list_documents(exam_id=...) and each controller's
    # _resolve_namespaces())
    doc_service.create_document(
        document_id=document_id,
        filename=original_filename,
        namespace=namespace,
        course_name=course_name,
        chapter_title=chapter_title,
        file_size=len(content),
        file_extension=file_ext,
        exam_id=exam.exam_id,
        document_type=document_type,
    )

    # Start background ingestion
    background_tasks.add_task(
        _run_ingestion_background,
        document_id=document_id,
        file_path=str(temp_path),
        original_filename=original_filename,
        course_name=course_name,
        chapter_title=chapter_title,
        namespace=namespace,
        document_type=document_type,
    )

    logger.info(f"Document upload started: {document_id} ({file.filename}, type={document_type})")
    
    return DocumentUploadResponse(
        document_id=document_id,
        filename=original_filename,
        status=DocumentStatus.PENDING,
    )


@router.get("/documents/{document_id}/status", response_model=DocumentStatusResponse)
async def get_document_status(document_id: str):
    """
    Check ingestion status for a document.
    
    Returns:
    - pending: Waiting to start
    - processing: Still being ingested
    - completed: Ingestion successful
    - failed: Ingestion error
    """
    doc_service = _get_document_service()
    
    doc = doc_service.get_document(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {document_id}")
    
    return DocumentStatusResponse(
        document_id=doc.document_id,
        filename=doc.filename,
        status=doc.status,
        chunks_created=doc.chunks_created or 0,
        namespace=doc.namespace,
        error_message=doc.error_message,
        created_at=doc.created_at.isoformat() if doc.created_at else None,
        completed_at=doc.completed_at.isoformat() if doc.completed_at else None,
        started_at=doc.started_at.isoformat() if doc.started_at else None,
    )


@router.get("/documents/{document_id}")
async def get_document(document_id: str):
    """Get document metadata."""
    doc_service = _get_document_service()
    
    doc = doc_service.get_document(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {document_id}")
    
    return {
        "document_id": doc.document_id,
        "filename": doc.filename,
        "status": doc.status,
        "chunks_created": doc.chunks_created or 0,
        "namespace": doc.namespace,
        "course_name": doc.course_name,
        "chapter_title": doc.chapter_title,
        "file_size": doc.file_size,
        "file_extension": doc.file_extension,
        "document_type": doc.document_type,
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
        "started_at": doc.started_at.isoformat() if doc.started_at else None,
        "completed_at": doc.completed_at.isoformat() if doc.completed_at else None,
    }


@router.get("/documents")
async def list_documents(
    status: Optional[DocumentStatus] = Query(None, description="Filter by status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    all_exams: bool = Query(default=False, description="If true, list documents across every Exam instead of just the active one"),
    document_type: Optional[str] = Query(default=None, description="Filter by study_material, syllabus, or sample_questions"),
    profile: StudentProfile = Depends(get_current_profile),
):
    """List uploaded documents for the active Exam (pass all_exams=true to bypass scoping)."""
    doc_service = _get_document_service()

    exam_id = None if all_exams else (profile.active_exam.exam_id if profile.active_exam else "")

    docs, total = doc_service.list_documents(
        status=status,
        limit=limit,
        offset=offset,
        exam_id=exam_id,
        document_type=document_type,
    )

    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "documents": [
            {
                "document_id": doc.document_id,
                "filename": doc.filename,
                "status": doc.status,
                "chunks_created": doc.chunks_created or 0,
                "namespace": doc.namespace,
                "course_name": doc.course_name,
                "chapter_title": doc.chapter_title,
                "document_type": doc.document_type,
                "created_at": doc.created_at.isoformat() if doc.created_at else None,
                "completed_at": doc.completed_at.isoformat() if doc.completed_at else None,
            }
            for doc in docs
        ],
    }


@router.delete("/documents/{document_id}")
async def delete_document(document_id: str):
    """
    Delete a document and its vectors from the vector store.
    """
    doc_service = _get_document_service()
    ingestion_service = _get_ingestion_service()
    
    # Get document metadata
    doc = doc_service.get_document(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {document_id}")
    
    try:
        # Delete vectors from vector store
        if doc.namespace:
            ingestion_service.delete_document_vectors(doc.namespace)
            logger.info(f"Deleted namespace '{doc.namespace}' for document {document_id}")
        
        # Clean up any persisted files
        config = get_container().config
        upload_dir = Path(config.upload_directory)
        file_ext = doc.file_extension or ""
        temp_file = upload_dir / f"{document_id}{file_ext}"
        if temp_file.exists():
            temp_file.unlink()
            logger.info(f"Deleted temporary file: {temp_file}")
        
        # Delete document record
        doc_service.delete_document(document_id)
        
        return {"document_id": document_id, "deleted": True}
        
    except Exception as e:
        logger.error(f"Failed to delete document {document_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to delete document: {str(e)}")