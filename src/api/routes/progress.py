"""
Progress Routes
Study analytics, streaks, mastery distribution, and readiness.

Architecture:
    Request → ProgressService → Response
    
No business logic in routes.
Read-only — never modifies state.
"""

import logging
from fastapi import APIRouter, Depends, HTTPException

from src.api.dependencies import get_container, get_current_profile
from src.api.models import (
    DashboardOverview,
    StudyStreaksResponse,
    ExamReadinessResponse,
    RecommendationResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Progress"])


def _get_service():
    """Get ProgressService from service container."""
    return get_container().progress_service


@router.get("/progress/dashboard")
async def get_dashboard(profile=Depends(get_current_profile)):
    """
    Get complete progress dashboard.
    
    Aggregates overview, mastery distribution, streaks,
    weekly activity, exam readiness, and recommendations.
    """
    service = _get_service()
    dashboard = service.get_dashboard(profile)
    
    overview = DashboardOverview(**dashboard["overview"])
    
    streaks = StudyStreaksResponse(**dashboard["study_streaks"])
    
    exam_readiness = ExamReadinessResponse(**dashboard["exam_readiness"])
    
    recommendations = [
        RecommendationResponse(**rec)
        for rec in dashboard["recommendations"]
    ]
    
    return {
        "overview": overview.model_dump(),
        "mastery_distribution": dashboard["mastery_distribution"],
        "study_streaks": streaks.model_dump(),
        "weekly_activity": dashboard["weekly_activity"],
        "exam_readiness": exam_readiness.model_dump(),
        "recommendations": [r.model_dump() for r in recommendations],
    }


@router.get("/progress/summary")
async def get_summary(profile=Depends(get_current_profile)):
    """
    Get concise progress summary.
    
    Returns key metrics: completion percentage, average mastery,
    current streak, exam readiness, total study hours.
    """
    service = _get_service()
    return service.get_progress_summary(profile)


@router.get("/progress/mastery")
async def get_mastery(profile=Depends(get_current_profile)):
    """
    Get mastery distribution across all topics.
    
    Returns topics grouped by proficiency level
    (beginner, intermediate, advanced, expert).
    """
    service = _get_service()
    dashboard = service.get_dashboard(profile)
    
    return {
        "mastery_distribution": dashboard["mastery_distribution"],
        "average_mastery": dashboard["overview"]["average_mastery"],
        "topic_breakdown": dashboard["topic_breakdown"],
    }


@router.get("/progress/activity")
async def get_activity(profile=Depends(get_current_profile)):
    """
    Get recent study activity timeline.
    
    Returns last 4 weeks of activity with topics studied per week.
    """
    service = _get_service()
    dashboard = service.get_dashboard(profile)
    
    return {
        "weekly_activity": dashboard["weekly_activity"],
        "total_study_time_hours": dashboard["overview"]["total_study_time_hours"],
    }


@router.get("/progress/streaks")
async def get_streaks(profile=Depends(get_current_profile)):
    """
    Get study streak data.
    
    Returns current streak, longest streak, total study days,
    and last 30 days activity count.
    """
    service = _get_service()
    return service.get_study_streaks(profile)


@router.get("/progress/timeline")
async def get_timeline(profile=Depends(get_current_profile)):
    """
    Get day-by-day study history.
    
    Returns all study dates with topics covered each day.
    """
    topics_by_date = {}
    
    for topic in profile.topics.values():
        if topic.last_studied_at:
            date_str = topic.last_studied_at.strftime("%Y-%m-%d")
            if date_str not in topics_by_date:
                topics_by_date[date_str] = []
            topics_by_date[date_str].append({
                "topic_id": topic.topic_id,
                "topic_name": topic.topic_name,
                "mastery": topic.mastery_score,
            })
    
    timeline = [
        {"date": date, "topics": topics}
        for date, topics in sorted(topics_by_date.items(), reverse=True)
    ]
    
    return {
        "total_study_days": len(timeline),
        "timeline": timeline,
    }