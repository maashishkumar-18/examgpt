"""
Revision Routes
Revision pack generation, flashcards, and keyword summaries.

Architecture:
    Request → Pydantic Validation → RevisionController → Response
    
No business logic in routes.
All state managed by application layer.
"""

import logging
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from src.api.dependencies import get_container, get_current_profile
from src.api.models import (
    RevisionPackRequest,
    RevisionPackResponse,
    FlashcardRequest,
    FlashcardResponse,
    RevisionPackSize,
)
from src.application.exceptions import (
    RevisionGenerationError,
    ProfileValidationError,
)
from src.application.config import RevisionPackSize as AppRevisionPackSize

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Revision"])


# ============================================================================
# Helpers
# ============================================================================

def _get_controller():
    """Get RevisionController from service container."""
    return get_container().revision_controller


def _map_pack_size(size: RevisionPackSize) -> AppRevisionPackSize:
    """Map API pack size to application pack size."""
    mapping = {
        RevisionPackSize.TEN_MIN: AppRevisionPackSize.TEN_MINUTES,
        RevisionPackSize.THIRTY_MIN: AppRevisionPackSize.THIRTY_MINUTES,
        RevisionPackSize.ONE_HOUR: AppRevisionPackSize.ONE_HOUR,
    }
    return mapping.get(size, AppRevisionPackSize.THIRTY_MINUTES)


# ============================================================================
# Routes
# ============================================================================

@router.post("/revision/pack", response_model=RevisionPackResponse)
async def generate_revision_pack(
    request: RevisionPackRequest,
    profile=Depends(get_current_profile),
):
    """
    Generate a time-constrained revision pack.
    
    Creates condensed notes, flashcards, keywords, formulas,
    and exam tips for the selected topics.
    
    If no topic_ids provided, auto-selects weak topics
    and overdue revisions using AdaptiveEngine.
    """
    controller = _get_controller()
    app_size = _map_pack_size(request.size)
    
    try:
        pack = controller.generate_revision_pack(
            profile=profile,
            size=app_size,
            topic_ids=request.topic_ids,
        )
    except RevisionGenerationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ProfileValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    
    # Build flashcards
    flashcards = []
    for fc in pack.flashcards:
        flashcards.append(FlashcardResponse(
            front=fc.get("front", ""),
            back=fc.get("back", ""),
        ))
    
    return RevisionPackResponse(
        pack_id=pack.pack_id,
        pack_size=RevisionPackSize(request.size.value),
        topics_covered=pack.topics_covered,
        notes=pack.notes,
        keywords=pack.keywords,
        flashcards=flashcards,
        key_formulas=pack.key_formulas,
        exam_tips=pack.exam_tips,
        estimated_read_time_minutes=pack.estimated_read_time_minutes,
    )


@router.post("/revision/flashcards")
async def generate_flashcards(
    request: FlashcardRequest,
    profile=Depends(get_current_profile),
):
    """
    Generate flashcards for specific topics.
    
    Returns question/answer pairs suitable for rapid review.
    Specify max_cards to control the number generated.
    """
    controller = _get_controller()
    
    try:
        flashcards = controller.generate_flashcards(
            profile=profile,
            topic_ids=request.topic_ids,
            max_cards=request.max_cards,
        )
    except ProfileValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    
    result = []
    for fc in flashcards:
        result.append(FlashcardResponse(
            front=fc.get("front", ""),
            back=fc.get("back", ""),
        ))
    
    return {
        "topic_ids": request.topic_ids,
        "flashcards": result,
        "total": len(result),
    }


@router.post("/revision/keywords")
async def generate_keywords(
    topic_ids: list[str] = Body(..., embed=True),
    profile=Depends(get_current_profile),
):
    """
    Generate keyword-only summary for rapid review.
    
    Returns a list of key terms and concepts for the
    specified topics. Useful for last-minute recall.
    """
    controller = _get_controller()
    
    keywords = controller.generate_keyword_summary(
        profile=profile,
        topic_ids=topic_ids,
    )
    
    return {
        "topic_ids": topic_ids,
        "keywords": keywords,
        "total": len(keywords),
    }


@router.get("/revision/packs")
async def list_revision_packs(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    all_exams: bool = Query(default=False, description="If true, list packs across every Exam instead of just the active one"),
    profile=Depends(get_current_profile),
):
    """
    List previously generated revision packs for the active Exam
    (pass all_exams=true to bypass scoping).
    """
    provider = get_container().db_provider

    try:
        packs = provider.revisions.find_by_profile(
            profile_id=profile.profile_id,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to list packs: {e}")

    if not all_exams:
        active_exam_id = profile.active_exam.exam_id if profile.active_exam else ""
        packs = [p for p in packs if p.exam_id == active_exam_id]

    total = len(packs)
    paginated = packs[offset:offset + limit]
    
    result = []
    for pack in paginated:
        result.append({
            "pack_id": pack.pack_id,
            "pack_size": pack.pack_size.value,
            "topics_covered": pack.topics_covered,
            "flashcard_count": len(pack.flashcards),
            "keyword_count": len(pack.keywords),
            "estimated_read_time_minutes": pack.estimated_read_time_minutes,
            "created_at": pack.created_at.isoformat() if pack.created_at else None,
        })
    
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "packs": result,
    }