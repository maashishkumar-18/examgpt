"""
Exam Routes
Create, list, and switch between a profile's Exam containers.

An Exam is one self-contained exam-preparation pipeline — its own
documents, syllabus/plan, learning progress, and revision packs —
analogous to a chat thread. A profile can own several; at most one is
"active" at a time, and every other route (documents, planner, learning,
revision, progress) implicitly operates on whichever Exam is active.

Architecture:
    Request → SessionManager.create_exam/list_exams/activate_exam → Response

No business logic in routes.
"""

import logging
from fastapi import APIRouter, Depends, HTTPException

from src.api.dependencies import get_container, get_current_profile
from src.api.models import (
    ExamCreateRequest,
    ExamResponse,
    ExamPatternRequest,
    ExamPatternResponse,
)
from src.application.config import StudentProfile
from src.application.exceptions import ProfileValidationError

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Exams"])


def _get_session_manager():
    """Get SessionManager from service container."""
    return get_container().session_manager


def _to_response(exam, profile: StudentProfile) -> ExamResponse:
    return ExamResponse(
        exam_id=exam.exam_id,
        title=exam.title,
        current_stage=exam.current_stage.value,
        is_active=(profile.active_exam_id == exam.exam_id),
        created_at=exam.created_at.isoformat(),
        exam_date=exam.exam_date.isoformat() if exam.exam_date else None,
        total_topics=len(exam.topics),
        topics_completed=sum(1 for t in exam.topics.values() if t.status.value == "completed"),
        has_active_plan=exam.active_study_plan is not None,
    )


@router.post("/exams", response_model=ExamResponse)
async def create_exam(
    request: ExamCreateRequest,
    profile: StudentProfile = Depends(get_current_profile),
):
    """
    Create a new Exam and make it the active one.

    Mirrors starting a new chat thread — subsequent uploads, plan
    generation, and learning/revision sessions all operate on this Exam
    until another one is activated.
    """
    session_manager = _get_session_manager()
    exam = session_manager.create_exam(profile, request.title)
    return _to_response(exam, profile)


@router.get("/exams", response_model=list[ExamResponse])
async def list_exams(profile: StudentProfile = Depends(get_current_profile)):
    """List every Exam on the current profile, most recently created first."""
    session_manager = _get_session_manager()
    exams = session_manager.list_exams(profile)
    return [_to_response(exam, profile) for exam in exams]


@router.put("/exams/{exam_id}/activate", response_model=ExamResponse)
async def activate_exam(
    exam_id: str,
    profile: StudentProfile = Depends(get_current_profile),
):
    """
    Switch the active Exam — mirrors opening a different chat thread.

    Every subsequent document upload, plan generation, and learning/
    revision session operates on this Exam until another one is activated.
    """
    session_manager = _get_session_manager()
    try:
        exam = session_manager.activate_exam(profile, exam_id)
    except ProfileValidationError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return _to_response(exam, profile)


def _get_exam_or_404(profile: StudentProfile, exam_id: str):
    exam = profile.exams.get(exam_id)
    if exam is None:
        raise HTTPException(status_code=404, detail=f"Exam '{exam_id}' not found")
    return exam


@router.put("/exams/{exam_id}/pattern", response_model=ExamPatternResponse)
async def set_exam_pattern(
    exam_id: str,
    request: ExamPatternRequest,
    profile: StudentProfile = Depends(get_current_profile),
):
    """
    Set the marks-per-question pattern for an Exam.

    This is what makes generated answers marks-aware (a 2-mark question
    gets a short, direct answer; a 10-mark question gets a comprehensive
    one) once threaded into a GenerationRequest during learning/revision.
    """
    exam = _get_exam_or_404(profile, exam_id)
    exam.exam_pattern = request.model_dump()
    _get_session_manager().save_profile(profile)
    return ExamPatternResponse(**exam.exam_pattern)


@router.get("/exams/{exam_id}/pattern", response_model=ExamPatternResponse)
async def get_exam_pattern(
    exam_id: str,
    profile: StudentProfile = Depends(get_current_profile),
):
    """Get the current marks-per-question pattern for an Exam, if any was set."""
    exam = _get_exam_or_404(profile, exam_id)
    if not exam.exam_pattern:
        return ExamPatternResponse()
    return ExamPatternResponse(**exam.exam_pattern)
