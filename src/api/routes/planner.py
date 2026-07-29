"""
Planner Routes
Study plan generation, daily tasks, task lifecycle, progress, and regeneration.

Architecture:
    Request → Pydantic Validation → PlannerController → Response
    
No business logic in routes.
All state managed by application layer.
"""

import logging
from typing import List, Optional
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query

from src.api.dependencies import get_container, get_current_profile
from src.api.models import (
    PlanGenerateRequest,
    StudyPlanResponse,
    PlanProgressResponse,
    NextTopicResponse,
    DailyScheduleEntry,
    WeeklyGoalEntry,
    TopicStatus,
    TopicWithConceptsResponse,
    ConceptResponse,
    SelfAssessmentQuestion,
    SelfAssessmentQuestionsResponse,
    SelfAssessmentSubmitRequest,
    SelfAssessmentSubmitResponse,
)
from src.application.exceptions import (
    PlanGenerationError,
    ProfileValidationError,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Planner"])


# ============================================================================
# Helpers
# ============================================================================

def _get_controller():
    """Get PlannerController from service container."""
    return get_container().planner_controller


# ============================================================================
# Routes
# ============================================================================

@router.post("/planner/generate", response_model=StudyPlanResponse)
async def generate_plan(
    request: PlanGenerateRequest,
    profile=Depends(get_current_profile),
):
    """
    Generate a personalized study plan.
    
    Extracts topics from study materials, scores by priority
    (weightage × difficulty × proficiency gap), and builds
    a daily/weekly schedule.
    
    If exam_date is provided, schedule is time-bound.
    Otherwise, generates a flexible plan.
    """
    controller = _get_controller()
    
    try:
        plan = controller.generate_plan(
            profile=profile,
            exam_date=request.exam_date,
        )
    except PlanGenerationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    
    # Build daily schedule
    daily_schedule = []
    for day in plan.daily_schedule:
        daily_schedule.append(DailyScheduleEntry(
            date=day["date"],
            day_of_week=day["day_of_week"],
            topics=day["topics"],
            total_hours=day["total_hours"],
        ))
    
    # Build weekly goals
    weekly_goals = []
    for week in plan.weekly_goals:
        weekly_goals.append(WeeklyGoalEntry(
            week=week["week"],
            start_date=week["start_date"],
            end_date=week["end_date"],
            topic_count=week["topic_count"],
            total_hours=week["total_hours"],
        ))
    
    return StudyPlanResponse(
        plan_id=plan.plan_id,
        total_topics=plan.total_topics,
        total_hours=round(plan.total_estimated_hours, 1),
        progress_percentage=round(plan.progress_percentage, 1),
        exam_date=plan.target_exam_date.isoformat() if plan.target_exam_date else None,
        daily_schedule=daily_schedule,
        weekly_goals=weekly_goals,
        current_topic_index=plan.current_topic_index,
    )


@router.get("/planner")
async def get_plan(profile=Depends(get_current_profile)):
    """
    Get the complete active study plan.
    
    Returns the full plan with all topics, daily schedule,
    weekly goals, and progress information.
    """
    plan = profile.active_study_plan
    
    if not plan:
        raise HTTPException(
            status_code=404,
            detail="No active study plan. Use POST /planner/generate first."
        )
    
    daily_schedule = []
    for day in plan.daily_schedule:
        daily_schedule.append(DailyScheduleEntry(
            date=day["date"],
            day_of_week=day["day_of_week"],
            topics=day["topics"],
            total_hours=day["total_hours"],
        ))
    
    weekly_goals = []
    for week in plan.weekly_goals:
        weekly_goals.append(WeeklyGoalEntry(
            week=week["week"],
            start_date=week["start_date"],
            end_date=week["end_date"],
            topic_count=week["topic_count"],
            total_hours=week["total_hours"],
        ))
    
    return StudyPlanResponse(
        plan_id=plan.plan_id,
        total_topics=plan.total_topics,
        total_hours=round(plan.total_estimated_hours, 1),
        progress_percentage=round(plan.progress_percentage, 1),
        exam_date=plan.target_exam_date.isoformat() if plan.target_exam_date else None,
        daily_schedule=daily_schedule,
        weekly_goals=weekly_goals,
        current_topic_index=plan.current_topic_index,
    )


@router.get("/planner/today")
async def get_today_tasks(profile=Depends(get_current_profile)):
    """
    Get today's study tasks from the active plan.
    
    Returns the list of topics scheduled for today.
    """
    plan = profile.active_study_plan
    
    if not plan:
        raise HTTPException(
            status_code=404,
            detail="No active study plan. Use POST /planner/generate first."
        )
    
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    
    today_tasks = None
    for day in plan.daily_schedule:
        if day["date"] == today:
            today_tasks = day
            break
    
    if not today_tasks:
        # Find the next upcoming day with tasks
        for day in plan.daily_schedule:
            if day["date"] >= today:
                today_tasks = day
                break
    
    if not today_tasks:
        return {
            "date": today,
            "message": "No tasks scheduled for today. You're ahead of schedule!",
            "topics": [],
            "total_hours": 0.0,
        }
    
    # Enrich topics with mastery info
    enriched_topics = []
    for topic_ref in today_tasks.get("topics", []):
        topic_id = topic_ref.get("topic_id", "")
        topic_info = {
            "topic_id": topic_id,
            "order": topic_ref.get("order", 0),
            "estimated_hours": topic_ref.get("estimated_hours", 0.0),
            "mastery": 0.0,
            "status": "not_started",
            "topic_name": "",
        }
        
        if topic_id in profile.topics:
            t = profile.topics[topic_id]
            topic_info["mastery"] = t.mastery_score
            topic_info["status"] = t.status.value
            topic_info["topic_name"] = t.topic_name
        
        enriched_topics.append(topic_info)
    
    return {
        "date": today_tasks.get("date", today),
        "day_of_week": today_tasks.get("day_of_week", ""),
        "topics": enriched_topics,
        "total_hours": today_tasks.get("total_hours", 0.0),
    }


@router.get("/planner/next", response_model=NextTopicResponse)
async def get_next_topic(profile=Depends(get_current_profile)):
    """
    Get the next recommended topic to study.
    
    Uses AdaptiveEngine to prioritize:
    1. Overdue revisions
    2. Weak topics
    3. Next in study plan
    4. Highest priority incomplete
    """
    controller = _get_controller()
    
    result = controller.get_next_topic(profile)
    
    if result is None:
        raise HTTPException(
            status_code=404,
            detail="All topics completed. You're ready for the exam!"
        )
    
    return NextTopicResponse(
        topic_id=result["topic_id"],
        topic_name=result["topic_name"],
        chapter=result["chapter"],
        course=result["course"],
        mastery=result["mastery"],
        status=TopicStatus(result["status"]),
        weightage=result["weightage"],
        difficulty=result["difficulty"],
    )


@router.get("/planner/topics", response_model=List[TopicWithConceptsResponse])
async def list_topics(profile=Depends(get_current_profile)):
    """
    List every topic in the profile with its concept-level breakdown.

    Source of truth for the Learning page's topic/concept dropdowns —
    each topic includes its concepts and which ones are already marked
    understood.
    """
    return [
        TopicWithConceptsResponse(
            topic_id=t.topic_id,
            topic_name=t.topic_name,
            chapter=t.chapter,
            course=t.course,
            status=TopicStatus(t.status.value),
            mastery=t.mastery_score,
            concepts=[
                ConceptResponse(
                    concept_id=c.concept_id,
                    concept_name=c.concept_name,
                    order_index=c.order_index,
                    is_understood=c.is_understood,
                )
                for c in sorted(t.concepts, key=lambda c: c.order_index)
            ],
        )
        for t in profile.topics.values()
    ]


@router.get("/planner/progress", response_model=PlanProgressResponse)
async def get_plan_progress(profile=Depends(get_current_profile)):
    """
    Get progress summary for the active study plan.
    
    Returns completion percentage, mastery stats,
    readiness score, and estimated completion date.
    """
    controller = _get_controller()
    
    result = controller.get_plan_progress(profile)
    
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    
    return PlanProgressResponse(
        plan_id=result["plan_id"],
        progress_percentage=result["progress_percentage"],
        total_topics=result["total_topics"],
        total_hours=result["total_hours"],
        topics_completed=result["topics_completed"],
        topics_mastered=result["topics_mastered"],
        topics_in_progress=result["topics_in_progress"],
        topics_not_started=result["topics_not_started"],
        average_mastery=result["average_mastery"],
        readiness=result["readiness"],
        estimated_completion_date=(
            result["estimated_completion"].isoformat()
            if result.get("estimated_completion") else None
        ),
    )


@router.get("/planner/self-assessment", response_model=SelfAssessmentQuestionsResponse)
async def get_self_assessment(profile=Depends(get_current_profile)):
    """
    Get the self-assessment questions for the active plan's topics.

    One fixed Likert-scale question per topic: "How would you rate your
    current knowledge of <topic>?" Entirely optional — skip via
    POST /planner/self-assessment/skip if not wanted.
    """
    controller = _get_controller()
    try:
        questions = controller.get_self_assessment_questions(profile)
    except PlanGenerationError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return SelfAssessmentQuestionsResponse(
        questions=[
            SelfAssessmentQuestion(
                topic_id=q["topic_id"], topic_name=q["topic_name"], chapter=q["chapter"]
            )
            for q in questions
        ],
    )


@router.post("/planner/self-assessment", response_model=SelfAssessmentSubmitResponse)
async def submit_self_assessment(
    request: SelfAssessmentSubmitRequest,
    profile=Depends(get_current_profile),
):
    """
    Submit self-assessment answers.

    Seeds mastery for each answered topic and re-prioritizes the plan so
    study order reflects self-reported weakness. Answers are optional
    per-topic — only topics present in `answers` are updated.
    """
    controller = _get_controller()
    try:
        result = controller.submit_self_assessment(profile, request.answers)
    except ProfileValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return SelfAssessmentSubmitResponse(
        topics_assessed=result["topics_assessed"],
        plan_id=result["plan_id"],
        current_stage=profile.active_exam.current_stage.value if profile.active_exam else "",
    )


@router.post("/planner/self-assessment/skip", response_model=SelfAssessmentSubmitResponse)
async def skip_self_assessment(profile=Depends(get_current_profile)):
    """Skip self-assessment entirely — planning proceeds on weightage/difficulty alone."""
    controller = _get_controller()
    controller.skip_self_assessment(profile)

    return SelfAssessmentSubmitResponse(
        topics_assessed=0,
        plan_id=profile.active_study_plan.plan_id if profile.active_study_plan else None,
        current_stage=profile.active_exam.current_stage.value if profile.active_exam else "",
    )


@router.post("/planner/tasks/{topic_id}/complete")
async def complete_task(
    topic_id: str,
    profile=Depends(get_current_profile),
):
    """
    Mark a topic as completed in the study plan.
    
    Updates plan progress, topic mastery status,
    and schedules revision.
    """
    plan = profile.active_study_plan
    if not plan:
        raise HTTPException(status_code=404, detail="No active study plan")
    
    session_manager = get_container().session_manager
    session_manager.complete_plan_topic(profile, topic_id)
    
    # Schedule revision for the completed topic
    if topic_id in profile.topics:
        adaptive = get_container().adaptive_engine
        adaptive.schedule_revision(profile.topics[topic_id])
    
    return {
        "topic_id": topic_id,
        "completed": True,
        "progress_percentage": round(plan.progress_percentage, 1),
    }


@router.post("/planner/tasks/{topic_id}/skip")
async def skip_task(
    topic_id: str,
    profile=Depends(get_current_profile),
):
    """
    Skip a topic and reschedule it.
    
    Moves the topic to the end of the current schedule
    or to the next available day.
    """
    plan = profile.active_study_plan
    if not plan:
        raise HTTPException(status_code=404, detail="No active study plan")
    
    # Mark as not completed (if it was) and move to end
    for plan_topic in plan.topics:
        if plan_topic.topic_id == topic_id:
            plan_topic.is_completed = False
            # Move to end by giving it the highest order index
            max_order = max((t.order_index for t in plan.topics), default=0)
            plan_topic.order_index = max_order + 1
            break
    
    return {
        "topic_id": topic_id,
        "skipped": True,
        "message": "Topic moved to end of schedule.",
    }


@router.post("/planner/regenerate")
async def regenerate_plan(
    profile=Depends(get_current_profile),
):
    """
    Regenerate the study plan after significant progress changes.
    
    Rebuilds the plan accounting for:
    - Updated mastery scores
    - Completed topics
    - Remaining time until exam
    """
    controller = _get_controller()
    
    try:
        plan = controller.generate_plan(
            profile=profile,
            exam_date=profile.exam_date,
        )
    except PlanGenerationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    
    daily_schedule = []
    for day in plan.daily_schedule:
        daily_schedule.append(DailyScheduleEntry(
            date=day["date"],
            day_of_week=day["day_of_week"],
            topics=day["topics"],
            total_hours=day["total_hours"],
        ))
    
    return StudyPlanResponse(
        plan_id=plan.plan_id,
        total_topics=plan.total_topics,
        total_hours=round(plan.total_estimated_hours, 1),
        progress_percentage=round(plan.progress_percentage, 1),
        exam_date=plan.target_exam_date.isoformat() if plan.target_exam_date else None,
        daily_schedule=daily_schedule,
        weekly_goals=[],
        current_topic_index=plan.current_topic_index,
    )