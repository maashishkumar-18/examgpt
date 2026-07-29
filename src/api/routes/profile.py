"""
Profile Routes
Student profile management.

Architecture:
    Request → SessionManager → Response
    
No business logic in routes.
"""

import logging
from fastapi import APIRouter, Depends, HTTPException

from src.api.dependencies import get_container, get_current_profile
from src.api.models import (
    ProfileResponse,
    ProfileUpdateRequest,
    LearningMode,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Profile"])


def _get_session_manager():
    """Get SessionManager from service container."""
    return get_container().session_manager


@router.get("/profile", response_model=ProfileResponse)
async def get_profile(profile=Depends(get_current_profile)):
    """
    Get current user profile.
    
    Returns public-facing profile subset — never exposes
    internal model directly.
    """
    stats = profile.stats
    service = get_container().progress_service
    streaks = service.get_study_streaks(profile)
    
    return ProfileResponse(
        profile_id=profile.profile_id,
        display_name=profile.display_name,
        daily_goal_minutes=profile.daily_goal_minutes,
        preferred_mode=LearningMode(profile.preferred_mode.value),
        exam_date=profile.exam_date.isoformat() if profile.exam_date else None,
        total_topics=len(profile.topics),
        topics_completed=stats.total_topics_completed,
        average_mastery=round(stats.average_mastery_score, 2),
        current_streak=streaks.get("current_streak", 0),
        created_at=profile.created_at.isoformat(),
    )


@router.put("/profile", response_model=ProfileResponse)
async def update_profile(
    request: ProfileUpdateRequest,
    profile=Depends(get_current_profile),
):
    """
    Update profile preferences.
    
    Editable fields: display_name, daily_goal_minutes,
    preferred_mode, exam_date.
    """
    session_manager = _get_session_manager()
    
    if request.display_name is not None:
        profile.display_name = request.display_name
    
    if request.daily_goal_minutes is not None:
        profile.daily_goal_minutes = request.daily_goal_minutes
    
    if request.preferred_mode is not None:
        from src.application.config import LearningMode as AppLearningMode
        profile.preferred_mode = (
            AppLearningMode.CONTEXT_AWARE
            if request.preferred_mode == LearningMode.CONTEXT_AWARE
            else AppLearningMode.SIMPLE_EXPLANATION
        )
    
    if request.exam_date is not None:
        profile.exam_date = request.exam_date
    
    session_manager.save_profile(profile)
    
    return await get_profile(profile)


@router.put("/profile/exam")
async def update_exam(
    exam_date: str,
    profile=Depends(get_current_profile),
):
    """
    Update exam date and context.
    
    Triggers plan recalculation if an active plan exists.
    """
    from datetime import datetime, timezone
    
    try:
        profile.exam_date = datetime.fromisoformat(exam_date)
        if profile.exam_date.tzinfo is None:
            profile.exam_date = profile.exam_date.replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Invalid date format. Use ISO format: YYYY-MM-DD"
        )
    
    session_manager = _get_session_manager()
    session_manager.save_profile(profile)
    
    return {
        "profile_id": profile.profile_id,
        "exam_date": profile.exam_date.isoformat(),
        "message": "Exam date updated. Regenerate your study plan to reflect the new timeline.",
    }