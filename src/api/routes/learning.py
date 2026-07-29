"""
Learning Routes
Session lifecycle, Q&A, mode switching, quiz submission, and events.

Architecture:
    Request → Pydantic Validation → LearningController → Response
    
No business logic in routes.
All state managed by application layer.
"""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from src.api.dependencies import get_container, get_current_profile
from src.api.models import (
    LearningStartRequest,
    LearningStartResponse,
    AskQuestionRequest,
    QuestionAnswerResponse,
    SwitchModeRequest,
    SwitchConceptRequest,
    QuizResultRequest,
    QuizGenerateRequest,
    QuizGeneratedResponse,
    QuizQuestionResponse,
    LearningEventRequest,
    SessionStateResponse,
    CitationResponse,
    ExplanationAnswer,
    DualExplanation,
    LearningMode,
    SessionStatus,
    MetaInfo,
    ExamReadyAnswersResponse,
)
from src.application.config import LearningMode as AppLearningMode
from src.application.exceptions import (
    SessionExpiredError,
    SessionAlreadyActiveError,
    SessionNotFoundError,
    ProfileValidationError,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Learning"])


# ============================================================================
# Helpers
# ============================================================================

def _get_controller():
    """Get LearningController from service container."""
    return get_container().learning_controller


def _get_session_manager():
    """Get SessionManager from service container."""
    return get_container().session_manager


def _require_active_session(profile):
    """
    Verify profile has an active session.
    
    Raises 409 if no active session exists.
    """
    if not profile.active_session or not profile.active_session.is_active:
        raise HTTPException(
            status_code=409,
            detail="No active learning session. Use POST /learning/start first."
        )


def _build_meta(result: dict, request_id: str) -> MetaInfo:
    """Build MetaInfo from controller result."""
    return MetaInfo(
        request_id=request_id,
        total_time_ms=result.get("total_time_ms", 0.0),
    )


def _build_explanation_answer(data: dict) -> ExplanationAnswer:
    """Build a single-mode ExplanationAnswer from a controller answer dict."""
    return ExplanationAnswer(
        answer=data.get("answer", ""),
        citations=[
            CitationResponse(
                course=c.get("course", ""),
                chapter=c.get("chapter", ""),
                location=c.get("location", ""),
                formatted=c.get("formatted", ""),
            )
            for c in data.get("citations", [])
        ],
        grounded=data.get("is_grounded", False),
        confidence=data.get("confidence", 0.0),
        error_type=data.get("error_type"),
        retry_after_seconds=data.get("retry_after_seconds"),
        is_daily_quota=data.get("is_daily_quota", False),
    )


def _build_dual_explanation(data: dict) -> DualExplanation:
    """Build a DualExplanation from a controller {"context_aware", "simple_explanation"} dict."""
    return DualExplanation(
        context_aware=_build_explanation_answer(data.get("context_aware", {})),
        simple_explanation=_build_explanation_answer(data.get("simple_explanation", {})),
    )


# ============================================================================
# Routes
# ============================================================================

@router.post("/learning/start", response_model=LearningStartResponse)
async def start_learning(
    request: LearningStartRequest,
    profile=Depends(get_current_profile),
):
    """
    Start a new learning session.

    Creates a topic mastery record if needed, starts a session, and
    generates an initial side-by-side (context-aware + simple explanation)
    explanation for the specified concept.
    """
    controller = _get_controller()

    try:
        # Map API mode to application mode
        app_mode = (
            AppLearningMode.CONTEXT_AWARE
            if request.mode == LearningMode.CONTEXT_AWARE
            else AppLearningMode.SIMPLE_EXPLANATION
        )

        # Temporarily set preferred mode for this session start
        profile.preferred_mode = app_mode

        result = controller.start_learning(
            profile=profile,
            topic_id=request.topic_id,
            topic_name=request.topic_name,
            concept=request.concept,
            concept_id=request.concept_id,
            marks=request.marks,
        )

    except SessionAlreadyActiveError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ProfileValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))

    explanation = None
    if result.get("explanation"):
        explanation = _build_dual_explanation(result["explanation"])

    return LearningStartResponse(
        session_id=result["session_id"],
        topic_id=result["topic_id"],
        topic_name=result["topic_name"],
        concept_id=result.get("concept_id", ""),
        mode=LearningMode(result["mode"]),
        status=SessionStatus.ACTIVE,
        mastery=result["mastery"],
        explanation=explanation,
    )


@router.post("/learning/ask", response_model=QuestionAnswerResponse)
async def ask_question(
    request: AskQuestionRequest,
    profile=Depends(get_current_profile),
):
    """
    Ask a question within the active learning session.

    Handles follow-up detection and confusion detection automatically.
    Returns both context-aware and simple-explanation answers side by side.
    """
    _require_active_session(profile)
    controller = _get_controller()

    try:
        result = controller.ask_question(
            profile=profile,
            query=request.query,
            marks=request.marks,
        )
    except SessionExpiredError:
        raise HTTPException(
            status_code=410,
            detail="Session has expired. Please start a new session."
        )

    return QuestionAnswerResponse(
        session_id=result["session_id"],
        query=result["query"],
        context_aware=_build_explanation_answer(result["context_aware"]),
        simple_explanation=_build_explanation_answer(result["simple_explanation"]),
        is_followup=result.get("is_followup", False),
        confusion_detected=result.get("confusion_detected", False),
        suggestion=result.get("suggestion"),
        followup_limit_reached=result.get("followup_limit_reached", False),
    )


@router.put("/learning/mode")
async def switch_mode(
    request: SwitchModeRequest,
    profile=Depends(get_current_profile),
):
    """
    Switch between context-aware and simple explanation modes.
    """
    _require_active_session(profile)
    controller = _get_controller()
    
    app_mode = (
        AppLearningMode.CONTEXT_AWARE
        if request.mode == LearningMode.CONTEXT_AWARE
        else AppLearningMode.SIMPLE_EXPLANATION
    )
    
    result = controller.switch_mode(profile=profile, mode=app_mode)
    
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    
    return {
        "session_id": result["session_id"],
        "previous_mode": result["previous_mode"],
        "current_mode": result["current_mode"],
    }


@router.put("/learning/concept")
async def switch_concept(
    request: SwitchConceptRequest,
    profile=Depends(get_current_profile),
):
    """
    Move the active session to a different concept within its topic and
    generate a fresh side-by-side explanation for it, without ending the
    session. Used to advance to the next concept after marking one
    understood, or to jump between concepts via the Learning page's
    concept dropdown.
    """
    _require_active_session(profile)
    controller = _get_controller()

    try:
        result = controller.switch_concept(profile=profile, concept_id=request.concept_id, marks=request.marks)
    except ProfileValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])

    return {
        "session_id": result["session_id"],
        "topic_id": result["topic_id"],
        "concept_id": result["concept_id"],
        "concept_name": result["concept_name"],
        "explanation": _build_dual_explanation(result["explanation"]),
    }


@router.get("/learning/exam-ready-answers", response_model=ExamReadyAnswersResponse)
async def get_exam_ready_answers(
    topic_id: str,
    concept_id: Optional[str] = None,
    marks: Optional[int] = None,
    profile=Depends(get_current_profile),
):
    """
    Find sample/PYQ/assignment questions relevant to a topic or concept
    and generate exam-ready answers for them, grounded in the uploaded
    study material. Returns has_sample_questions=false (not an error) if
    no sample questions were uploaded for this Exam — that upload zone is
    optional.
    """
    controller = _get_controller()

    try:
        result = controller.get_exam_ready_answers(
            profile=profile, topic_id=topic_id, concept_id=concept_id, marks=marks,
        )
    except ProfileValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return ExamReadyAnswersResponse(
        has_sample_questions=result["has_sample_questions"],
        questions=result.get("questions", []),
        answer=result.get("answer", ""),
        citations=[
            CitationResponse(
                course=c.get("course", ""),
                chapter=c.get("chapter", ""),
                location=c.get("location", ""),
                formatted=c.get("formatted", ""),
            )
            for c in result.get("citations", [])
        ],
        is_grounded=result.get("is_grounded", False),
        message=result.get("message"),
    )


@router.post("/learning/quiz/generate", response_model=QuizGeneratedResponse)
async def generate_quiz(
    request: QuizGenerateRequest,
    profile=Depends(get_current_profile),
):
    """
    Generate a short multiple-choice quiz for a topic/concept from study
    material — the closed loop's missing piece: topic learned -> this
    quiz -> grade client-side against correct_index -> submit the score
    via POST /learning/quiz -> mastery updates -> plan re-prioritizes.
    """
    controller = _get_controller()

    try:
        result = controller.generate_quiz(
            profile=profile,
            topic_id=request.topic_id,
            concept_id=request.concept_id,
            num_questions=request.num_questions,
        )
    except ProfileValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return QuizGeneratedResponse(
        topic_id=result["topic_id"],
        concept_id=result.get("concept_id"),
        questions=[
            QuizQuestionResponse(
                question=q["question"], options=q["options"],
                correct_index=q["correct_index"], explanation=q.get("explanation", ""),
            )
            for q in result.get("questions", [])
        ],
        message=result.get("message"),
    )


@router.post("/learning/quiz")
async def submit_quiz(
    request: QuizResultRequest,
    profile=Depends(get_current_profile),
):
    """
    Submit quiz results and update topic mastery.
    
    Computes new mastery score from quiz performance,
    updates proficiency level, and schedules revision if mastered.
    """
    controller = _get_controller()
    
    try:
        result = controller.record_quiz_result(
            profile=profile,
            topic_id=request.topic_id,
            quiz_scores=request.scores,
        )
    except ProfileValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    
    return {
        "topic_id": result["topic_id"],
        "previous_mastery": result["previous_mastery"],
        "new_mastery": result["new_mastery"],
        "proficiency": result["proficiency"],
        "quiz_scores": result["quiz_scores"],
    }


@router.post("/learning/events")
async def record_event(
    request: LearningEventRequest,
    profile=Depends(get_current_profile),
):
    """
    Record a learning event.
    
    Supported events:
    - ConceptUnderstood: Mark a concept as mastered
    - QuestionAsked: Track question count (handled automatically by /ask)
    - QuizCompleted: Submit quiz results (use /quiz instead)
    - SessionPaused: Pause the active session
    - SessionResumed: Resume a paused session
    """
    controller = _get_controller()
    session_manager = _get_session_manager()
    session = profile.active_session
    
    event_type = request.event_type.value
    
    if event_type == "ConceptUnderstood":
        if not request.topic_id:
            raise HTTPException(
                status_code=400,
                detail="topic_id is required for ConceptUnderstood event"
            )

        try:
            result = controller.mark_concept_understood(
                profile=profile,
                topic_id=request.topic_id,
                concept_id=request.concept_id,
            )
            return {
                "event": "concept_understood",
                "topic_id": result["topic_id"],
                "concept_id": result.get("concept_id"),
                "new_mastery": result["new_mastery"],
                "topic_completed": result.get("topic_completed", False),
                "next_concept": result.get("next_concept"),
            }
        except ProfileValidationError as e:
            raise HTTPException(status_code=400, detail=str(e))
    
    elif event_type == "SessionPaused":
        if not session:
            raise HTTPException(status_code=409, detail="No active session")
        controller.pause_learning(profile)
        return {"event": "session_paused", "session_id": session.session_id}
    
    elif event_type == "SessionResumed":
        if not session:
            raise HTTPException(status_code=409, detail="No active session")
        result = controller.resume_learning(profile)
        if "error" in result:
            raise HTTPException(status_code=400, detail=result["error"])
        return {"event": "session_resumed", "session_id": session.session_id}
    
    else:
        return {"event": event_type, "status": "recorded"}


@router.get("/learning/session", response_model=SessionStateResponse)
async def get_session_state(profile=Depends(get_current_profile)):
    """
    Get current learning session state.
    
    Returns everything needed to restore the learning screen:
    current topic, elapsed time, mode, mastery, questions asked.
    """
    session = profile.active_session
    
    if not session or not session.is_active:
        raise HTTPException(
            status_code=404,
            detail="No active learning session"
        )
    
    # Get mastery for current topic
    mastery = 0.0
    status = SessionStatus.ACTIVE
    
    if session.current_topic_id and session.current_topic_id in profile.topics:
        topic = profile.topics[session.current_topic_id]
        mastery = topic.mastery_score
        status = SessionStatus.ACTIVE
    
    if session.paused_at:
        status = SessionStatus.PAUSED
    
    return SessionStateResponse(
        session_id=session.session_id,
        topic_id=session.current_topic_id,
        topic_name=session.current_topic_name,
        concept_id=session.current_concept_id,
        current_concept=session.current_concept,
        mode=LearningMode(session.mode.value),
        questions_asked=session.questions_asked,
        follow_ups=session.follow_ups,
        elapsed_minutes=round(session.elapsed_minutes, 1),
        mastery=mastery,
        status=status,
        last_interaction=session.paused_at.isoformat() if session.paused_at else None,
    )


@router.post("/learning/end")
async def end_learning(profile=Depends(get_current_profile)):
    """
    End the active learning session.
    
    Saves session summary, updates time spent on topic,
    and persists all changes.
    """
    _require_active_session(profile)
    controller = _get_controller()
    
    result = controller.end_learning(profile)
    
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    
    return {
        "session_id": result["session_id"],
        "topic_id": result["topic_id"],
        "topic_name": result["topic_name"],
        "questions_asked": result["questions_asked"],
        "follow_ups": result["follow_ups"],
        "duration_minutes": result["duration_minutes"],
    }