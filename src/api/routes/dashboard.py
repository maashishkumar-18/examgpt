"""
Dashboard Route (Backend-for-Frontend)
Aggregates data from multiple services into a single response.

Architecture:
    ProgressService + PlannerController + SessionManager → Dashboard
    
One API call for the entire home screen.
"""

import logging
from datetime import datetime, timezone
from fastapi import APIRouter, Depends

from src.api.dependencies import get_container, get_current_profile

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Dashboard"])


@router.get("/dashboard")
async def get_dashboard(profile=Depends(get_current_profile)):
    """
    Get aggregated dashboard data for the home screen.
    
    Combines progress summary, today's tasks, streaks,
    next topic, and overdue revisions into a single response.
    
    This is a Backend-for-Frontend endpoint — reduces
    network requests from 4 to 1 for the home screen.
    """
    container = get_container()
    
    # Progress summary
    progress_service = container.progress_service
    summary = progress_service.get_progress_summary(profile)
    streaks = progress_service.get_study_streaks(profile)
    
    # Today's tasks
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    today_tasks = []
    
    plan = profile.active_study_plan
    if plan:
        for day in plan.daily_schedule:
            if day["date"] >= today:
                for topic_ref in day.get("topics", []):
                    tid = topic_ref.get("topic_id", "")
                    topic_info = {
                        "topic_id": tid,
                        "topic_name": "",
                        "mastery": 0.0,
                        "status": "not_started",
                        "estimated_hours": topic_ref.get("estimated_hours", 0.0),
                    }
                    if tid in profile.topics:
                        t = profile.topics[tid]
                        topic_info["topic_name"] = t.topic_name
                        topic_info["mastery"] = t.mastery_score
                        topic_info["status"] = t.status.value
                    today_tasks.append(topic_info)
                break
    
    # Next recommended topic
    planner = container.planner_controller
    next_topic = planner.get_next_topic(profile)
    
    # Overdue revisions
    adaptive = container.adaptive_engine
    due_revisions = adaptive.get_topics_due_for_revision(profile)
    overdue = [
        {
            "topic_id": t.topic_id,
            "topic_name": t.topic_name,
            "mastery": t.mastery_score,
            "due_date": t.next_revision_due.isoformat() if t.next_revision_due else None,
        }
        for t in due_revisions[:5]
    ]
    
    # Weak topics
    weak_topics = adaptive.detect_weak_topics(profile)
    weak = [
        {
            "topic_id": t.topic_id,
            "topic_name": t.topic_name,
            "mastery": t.mastery_score,
        }
        for t in weak_topics[:3]
    ]
    
    # Active session
    active_session = None
    if profile.active_session and profile.active_session.is_active:
        session = profile.active_session
        active_session = {
            "session_id": session.session_id,
            "topic_name": session.current_topic_name,
            "mode": session.mode.value,
            "elapsed_minutes": round(session.elapsed_minutes, 1),
            "questions_asked": session.questions_asked,
        }
    
    return {
        # Progress
        "completion_percentage": summary["completion_percentage"],
        "average_mastery": summary["average_mastery"],
        "total_hours": summary["total_hours"],
        "exam_readiness": summary["exam_readiness"],
        
        # Streaks
        "current_streak": streaks["current_streak"],
        "study_days_last_30": streaks["last_30_days"],
        
        # Today
        "today_date": today,
        "today_tasks": today_tasks,
        
        # Next steps
        "next_topic": next_topic,
        "overdue_revisions": overdue,
        "weak_topics": weak,
        
        # Active session (for resume)
        "active_session": active_session,
    }