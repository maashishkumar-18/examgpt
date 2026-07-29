"""
Ingestion Service
Orchestrates the full ingestion pipeline: parse → clean → metadata → chunk → enrich → embed → store.

Single responsibility: ingest a document and return the chunk count.
No HTTP concerns, no document record CRUD.
"""

import logging
from pathlib import Path
from typing import Optional

from src.api.services.document_service import DocumentService, DocumentStatus

logger = logging.getLogger(__name__)


class IngestionService:
    """
    Orchestrates the full ingestion pipeline for a single document.
    
    Composes all ingestion components in the correct order.
    No HTTP concerns, no document record CRUD.
    """
    
    def __init__(
        self,
        vector_store,
        document_service: Optional[DocumentService] = None,
        hybrid_search=None,
    ):
        """
        Initialize ingestion service.

        Args:
            vector_store: VectorStore instance for Pinecone
            document_service: DocumentService for status updates (optional)
            hybrid_search: Shared HybridSearch instance (optional). When
                provided, each ingested document's chunks are also added to
                the BM25 keyword index so retrieval stops silently falling
                back to semantic-only search.
        """
        self.vector_store = vector_store
        self.document_service = document_service
        self.hybrid_search = hybrid_search
    
    def ingest_document(
        self,
        document_id: str,
        file_path: str,
        original_filename: str,
        course_name: str,
        chapter_title: str,
        namespace: str,
        upload_type: str = "study_material",
    ) -> int:
        """
        Run the full ingestion pipeline.

        Args:
            document_id: Document identifier
            file_path: Path to the uploaded file
            original_filename: Original filename
            course_name: Course name for metadata
            chapter_title: Chapter title for metadata
            namespace: Pinecone namespace for storage
            upload_type: Document category — "study_material" (default),
                "syllabus", or "sample_questions". Stamped onto every
                chunk's metadata so retrieval can filter on it later.

        Returns:
            Number of chunks created

        Raises:
            Exception: If any pipeline step fails
        """
        self._update_status(document_id, DocumentStatus.PROCESSING)
        
        try:
            # Step 1: Parse
            logger.info(f"[{document_id}] Step 1/8: Parsing document...")
            from src.ingestion.parser import DocumentParser
            parser = DocumentParser()
            parsed = parser.parse(file_path)
            
            # Step 2: Clean
            logger.info(f"[{document_id}] Step 2/8: Cleaning text...")
            from src.ingestion.cleaner import TextCleaner
            cleaner = TextCleaner()
            cleaned = cleaner.clean(parsed)
            
            # Step 3: Extract metadata
            logger.info(f"[{document_id}] Step 3/8: Extracting metadata...")
            from src.ingestion.metadata_extractor import MetadataExtractor
            extractor = MetadataExtractor()
            metadata = extractor.extract_with_retry(cleaned)
            
            # Override with user-provided values if extraction failed
            if metadata.course_name == "Unknown" and course_name:
                metadata.course_name = course_name
            if metadata.chapter_title == "Unknown" and chapter_title:
                metadata.chapter_title = chapter_title
            
            # Step 4: Chunk
            logger.info(f"[{document_id}] Step 4/8: Creating semantic chunks...")
            from src.ingestion.chunker import SemanticChunker
            chunker = SemanticChunker()
            chunks = chunker.chunk(cleaned, metadata)
            
            # Step 5: Enrich
            logger.info(f"[{document_id}] Step 5/8: Enriching chunks...")
            from src.ingestion.enricher import ChunkEnricher
            enricher = ChunkEnricher()
            enriched = enricher.enrich(chunks, upload_type=upload_type)
            
            # Step 6: Embed
            logger.info(f"[{document_id}] Step 6/8: Generating embeddings...")
            from src.ingestion.embedder import EmbeddingGenerator
            embedder = EmbeddingGenerator()
            embedding_result = embedder.embed_chunks(enriched)
            
            # Step 7: Store
            logger.info(f"[{document_id}] Step 7/8: Storing in vector database...")
            upsert_result = self.vector_store.upsert(
                embedding_result, namespace=namespace
            )
            
            chunks_created = upsert_result.chunks_upserted

            # Step 8: Update BM25 keyword index (best-effort — a stale/missing
            # BM25 corpus degrades keyword search to a semantic fallback but
            # must never fail an otherwise-successful ingestion).
            if self.hybrid_search is not None:
                logger.info(f"[{document_id}] Step 8/8: Updating BM25 keyword index...")
                try:
                    self._update_bm25_index(enriched, namespace, enricher)
                except Exception as e:
                    logger.warning(f"[{document_id}] BM25 index update failed (non-fatal): {e}")

            self._update_status(
                document_id,
                DocumentStatus.COMPLETED,
                chunks_created=chunks_created,
            )
            
            logger.info(
                f"[{document_id}] Ingestion complete: "
                f"{chunks_created} chunks in namespace '{namespace}'"
            )
            
            return chunks_created
            
        except Exception as e:
            logger.error(f"[{document_id}] Ingestion failed: {e}", exc_info=True)
            self._update_status(
                document_id,
                DocumentStatus.FAILED,
                error_message=str(e),
            )
            raise
        
        finally:
            # Clean up temporary file
            try:
                Path(file_path).unlink()
                logger.debug(f"[{document_id}] Cleaned up temp file: {file_path}")
            except Exception as e:
                logger.warning(f"[{document_id}] Failed to clean up temp file: {e}")
    
    def delete_document_vectors(self, namespace: str) -> None:
        """
        Delete all vectors for a document from Pinecone.

        Args:
            namespace: Pinecone namespace to delete
        """
        if not namespace:
            return

        try:
            self.vector_store.delete_namespace(namespace)
            logger.info(f"Deleted namespace: {namespace}")
        except Exception as e:
            logger.error(f"Failed to delete namespace '{namespace}': {e}")
            raise
        finally:
            # Best-effort — keep the BM25 corpus consistent with Pinecone so
            # a deleted document's chunks can't still surface via keyword search.
            if self.hybrid_search is not None:
                try:
                    self._purge_bm25_namespace(namespace)
                except Exception as e:
                    logger.warning(f"Failed to purge BM25 entries for namespace '{namespace}': {e}")

    def _update_bm25_index(self, enriched, namespace: str, enricher) -> None:
        """
        Append this document's chunks to the shared BM25 corpus and rebuild
        the index so keyword search can find them without falling back to
        semantic-only search.
        """
        bm25_index = self.hybrid_search.keyword_search.bm25_index
        new_docs = []
        for chunk in enriched:
            metadata = enricher.to_metadata(chunk)
            metadata["namespace"] = namespace
            new_docs.append({
                "id": chunk.chunk_id,
                "content": chunk.content,
                "raw_content": chunk.raw_content,
                "metadata": metadata,
            })

        existing_ids = {doc["id"] for doc in bm25_index.documents}
        combined = bm25_index.documents + [d for d in new_docs if d["id"] not in existing_ids]
        bm25_index.build_index(combined)

        self.hybrid_search.keyword_search._bm25_available = True
        self.hybrid_search._keyword_backend_used = "bm25"

    def _purge_bm25_namespace(self, namespace: str) -> None:
        """Remove a namespace's chunks from the shared BM25 corpus and rebuild."""
        bm25_index = self.hybrid_search.keyword_search.bm25_index
        if not bm25_index.documents:
            return
        remaining = [
            doc for doc in bm25_index.documents
            if doc.get("metadata", {}).get("namespace") != namespace
        ]
        if len(remaining) != len(bm25_index.documents):
            bm25_index.build_index(remaining)
    
    def _update_status(
        self,
        document_id: str,
        status: DocumentStatus,
        chunks_created: Optional[int] = None,
        error_message: Optional[str] = None,
    ) -> None:
        """Update document status via DocumentService if available."""
        if self.document_service:
            self.document_service.update_status(
                document_id=document_id,
                status=status,
                chunks_created=chunks_created,
                error_message=error_message,
            )