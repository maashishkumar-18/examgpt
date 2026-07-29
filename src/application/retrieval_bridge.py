"""
Retrieval → Generation chunk bridge.

Every controller that retrieves context and then generates an answer from
it needs to convert the retrieval layer's real per-chunk data
(`retrieval_result.assembled_context.chunks`, a list of
`src.retrieval.config.RetrievedChunk`) into the shape Generation's
`GenerationRequest.chunks` expects (`src.generation.config.RetrievedChunk`).

This used to be reimplemented three different (and inconsistent) ways
across LearningController, PlannerController, and RevisionController —
Learning read real per-chunk data, while Planner/Revision each wrapped the
single pre-assembled `formatted_context` string into one synthetic chunk
with a fabricated score and empty course/chapter, losing citation
attribution (see Audit_phase4.md, Section 4.3). Centralized here so all
three controllers share one correct implementation.

`assembled_context.citations` is a separate, display-only list of
pre-formatted strings and must never be parsed for structure — always
convert via `chunks`, not `citations`.
"""

from typing import List

from src.generation.config import RetrievedChunk, CitationLocationType


def convert_retrieved_chunks(retrieval_result) -> List[RetrievedChunk]:
    """
    Convert a retrieval result's real per-chunk data into Generation's
    RetrievedChunk contract.
    """
    chunks: List[RetrievedChunk] = []
    ctx = getattr(retrieval_result, "assembled_context", None)
    if not ctx:
        return chunks

    for rc in getattr(ctx, "chunks", []):
        location_type = (
            CitationLocationType.SLIDE
            if rc.file_type == "pptx"
            else CitationLocationType.PAGE
        )
        chunks.append(RetrievedChunk(
            chunk_id=rc.chunk_id,
            content=rc.content,
            score=rc.score,
            course_name=rc.course_name,
            chapter_title=rc.chapter_title,
            location_type=location_type,
            location_start=rc.page_start,
            location_end=rc.page_end,
        ))
    return chunks
