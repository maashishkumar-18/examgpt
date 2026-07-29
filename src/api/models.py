"""
Shared Pydantic models for API requests and responses.
"""

from typing import Optional, List, Dict, Any
from datetime import datetime
from enum import Enum
from pydantic import BaseModel, Field, ConfigDict, field_validator


# ============================================================================
# Enums
# ============================================================================

class LearningMode(str, Enum):
    """Learning mode options."""
    CONTEXT_AWARE = "context_aware"
    SIMPLE_EXPLANATION = "simple_explanation"


class RevisionPackSize(str, Enum):
    """Revision pack size options."""
    TEN_MIN = "10min"
    THIRTY_MIN = "30min"
    ONE_HOUR = "1hour"


class SessionStatus(str, Enum):
    """Learning session status."""
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    EXPIRED = "expired"


class DocumentStatus(str, Enum):
    """Document processing status."""
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class EventType(str, Enum):
    """Learning event types."""
    CONCEPT_UNDERSTOOD = "ConceptUnderstood"
    QUESTION_ASKED = "QuestionAsked"
    QUIZ_COMPLETED = "QuizCompleted"
    SESSION_PAUSED = "SessionPaused"
    SESSION_RESUMED = "SessionResumed"


class TopicStatus(str, Enum):
    """Topic progress status."""
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    REVISION_DUE = "revision_due"
    MASTERED = "mastered"


# ============================================================================
# Base Response (all responses include these)
# ============================================================================

class MetaInfo(BaseModel):
    """Metadata included in every API response."""
    model_config = ConfigDict(frozen=True)
    
    request_id: str = Field(..., description="Unique request identifier")
    retrieval_time_ms: float = Field(default=0.0, description="Time spent in retrieval")
    generation_time_ms: float = Field(default=0.0, description="Time spent in generation")
    total_time_ms: float = Field(default=0.0, description="Total request processing time")
    prompt_tokens: int = Field(default=0, description="Tokens in the prompt")
    completion_tokens: int = Field(default=0, description="Tokens in the completion")
    estimated_cost_usd: float = Field(default=0.0, description="Estimated API cost")


class BaseResponse(BaseModel):
    """Base response wrapper."""
    model_config = ConfigDict(frozen=True)
    
    success: bool = True
    meta: MetaInfo
    data: Optional[Dict[str, Any]] = None
    error: Optional[Dict[str, Any]] = None


# ============================================================================
# Document Models
# ============================================================================

class DocumentUploadResponse(BaseModel):
    """Response after document upload."""
    model_config = ConfigDict(frozen=True)

    document_id: str
    filename: str
    status: DocumentStatus = DocumentStatus.PENDING
    message: str = "Document uploaded. Ingestion in progress."


class DocumentStatusResponse(BaseModel):
    """Document ingestion status."""
    model_config = ConfigDict(frozen=True)

    document_id: str
    filename: str
    status: DocumentStatus
    chunks_created: int = 0
    namespace: str = ""
    error_message: Optional[str] = None
    created_at: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None


# ============================================================================
# Learning Models
# ============================================================================

class LearningStartRequest(BaseModel):
    """Request to start a learning session."""
    topic_id: str = Field(..., min_length=1)
    topic_name: str = Field(default="")
    concept: str = Field(default="")
    concept_id: Optional[str] = None
    mode: LearningMode = LearningMode.CONTEXT_AWARE
    marks: Optional[int] = Field(
        default=None, ge=1, le=100,
        description="If given, the initial explanation is generated marks-aware",
    )


class CitationResponse(BaseModel):
    """A single citation."""
    model_config = ConfigDict(frozen=True)

    course: str
    chapter: str
    location: str
    formatted: str


class ExplanationAnswer(BaseModel):
    """A single mode's answer within a dual (context-aware + simple) explanation."""
    model_config = ConfigDict(frozen=True)

    answer: str
    citations: List[CitationResponse] = Field(default_factory=list)
    grounded: bool = False
    confidence: float = 0.0
    # Populated only when generation failed (e.g. LLM provider rate limit)
    # rather than "no relevant material found" — lets the frontend show a
    # specific "quota exceeded, retry in Ns" message instead of treating
    # this the same as an ungrounded answer.
    error_type: Optional[str] = None
    retry_after_seconds: Optional[float] = None
    is_daily_quota: bool = False


class DualExplanation(BaseModel):
    """Side-by-side context-aware and simple-explanation answers."""
    model_config = ConfigDict(frozen=True)

    context_aware: ExplanationAnswer
    simple_explanation: ExplanationAnswer


class LearningStartResponse(BaseModel):
    """Response after starting a learning session."""
    model_config = ConfigDict(frozen=True)

    session_id: str
    topic_id: str
    topic_name: str
    concept_id: str = ""
    mode: LearningMode
    status: SessionStatus
    mastery: float
    explanation: Optional[DualExplanation] = None


class AskQuestionRequest(BaseModel):
    """Request to ask a question."""
    query: str = Field(..., min_length=1, max_length=2000)
    marks: Optional[int] = Field(
        default=None, ge=1, le=100,
        description="If given, the answer is generated marks-aware",
    )


class QuestionAnswerResponse(BaseModel):
    """Response to a question — both explanation modes side by side."""
    model_config = ConfigDict(frozen=True)

    session_id: str
    query: str
    context_aware: ExplanationAnswer
    simple_explanation: ExplanationAnswer
    is_followup: bool
    confusion_detected: bool = False
    suggestion: Optional[str] = None
    followup_limit_reached: bool = False


class SwitchModeRequest(BaseModel):
    """Request to switch learning mode."""
    mode: LearningMode


class SwitchConceptRequest(BaseModel):
    """Request to switch the active session to a different concept."""
    concept_id: str = Field(..., min_length=1)
    marks: Optional[int] = Field(
        default=None, ge=1, le=100,
        description="If given, the new explanation is generated marks-aware",
    )


class ExamReadyAnswersResponse(BaseModel):
    """Sample/PYQ/assignment questions for a concept, with a generated exam-ready answer."""
    model_config = ConfigDict(frozen=True)

    has_sample_questions: bool
    questions: List[str] = Field(default_factory=list)
    answer: str = ""
    citations: List[CitationResponse] = Field(default_factory=list)
    is_grounded: bool = False
    message: Optional[str] = None


class QuizResultRequest(BaseModel):
    """Request to submit quiz results."""
    topic_id: str
    scores: List[float] = Field(..., min_length=1)


class QuizGenerateRequest(BaseModel):
    """Request to generate an adaptive quiz for a topic/concept."""
    topic_id: str = Field(..., min_length=1)
    concept_id: Optional[str] = None
    num_questions: int = Field(default=5, ge=1, le=10)


class QuizQuestionResponse(BaseModel):
    """One generated multiple-choice quiz question."""
    model_config = ConfigDict(frozen=True)

    question: str
    options: List[str]
    correct_index: int
    explanation: str = ""


class QuizGeneratedResponse(BaseModel):
    """Generated quiz for a topic/concept. Grade client-side against
    correct_index and submit the resulting score(s) via POST /learning/quiz."""
    model_config = ConfigDict(frozen=True)

    topic_id: str
    concept_id: Optional[str] = None
    questions: List[QuizQuestionResponse] = Field(default_factory=list)
    message: Optional[str] = None


class LearningEventRequest(BaseModel):
    """Generic learning event."""
    event_type: EventType
    topic_id: Optional[str] = None
    concept_id: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None


class SessionStateResponse(BaseModel):
    """Current learning session state."""
    model_config = ConfigDict(frozen=True)

    session_id: str
    topic_id: str
    topic_name: str
    concept_id: str = ""
    current_concept: str
    mode: LearningMode
    questions_asked: int
    follow_ups: int
    elapsed_minutes: float
    mastery: float
    status: SessionStatus
    last_interaction: Optional[str] = None


# ============================================================================
# Planner Models
# ============================================================================

class PlanGenerateRequest(BaseModel):
    """Request to generate a study plan."""
    exam_date: Optional[datetime] = None


class DailyScheduleEntry(BaseModel):
    """A single day in the study schedule."""
    model_config = ConfigDict(frozen=True)
    
    date: str
    day_of_week: str
    topics: List[Dict[str, Any]] = Field(default_factory=list)
    total_hours: float


class WeeklyGoalEntry(BaseModel):
    """A weekly goal summary."""
    model_config = ConfigDict(frozen=True)
    
    week: int
    start_date: str
    end_date: str
    topic_count: int
    total_hours: float


class StudyPlanResponse(BaseModel):
    """Full study plan response."""
    model_config = ConfigDict(frozen=True)
    
    plan_id: str
    total_topics: int
    total_hours: float
    progress_percentage: float
    exam_date: Optional[str] = None
    daily_schedule: List[DailyScheduleEntry] = Field(default_factory=list)
    weekly_goals: List[WeeklyGoalEntry] = Field(default_factory=list)
    current_topic_index: int = 0


class PlanProgressResponse(BaseModel):
    """Plan progress summary."""
    model_config = ConfigDict(frozen=True)
    
    plan_id: str
    progress_percentage: float
    total_topics: int
    total_hours: float
    topics_completed: int
    topics_mastered: int
    topics_in_progress: int
    topics_not_started: int
    average_mastery: float
    readiness: float
    estimated_completion_date: Optional[str] = None


# ============================================================================
# Self-Assessment Models
# ============================================================================

SELF_ASSESSMENT_SCALE = [
    {"level": 1, "label": "Never studied — hearing about this for the first time"},
    {"level": 2, "label": "Basic — I've heard of it but don't know the details"},
    {"level": 3, "label": "Intermediate — I understand the core ideas"},
    {"level": 4, "label": "Comfortable — I can apply this confidently"},
    {"level": 5, "label": "Mastered — I could teach this to someone else"},
]


class SelfAssessmentQuestion(BaseModel):
    """One Likert-scale self-rating question for a single topic."""
    model_config = ConfigDict(frozen=True)

    topic_id: str
    topic_name: str
    chapter: str


class SelfAssessmentQuestionsResponse(BaseModel):
    """The full set of self-assessment questions plus the fixed 1-5 scale."""
    model_config = ConfigDict(frozen=True)

    questions: List[SelfAssessmentQuestion] = Field(default_factory=list)
    scale: List[Dict[str, Any]] = Field(default_factory=lambda: SELF_ASSESSMENT_SCALE)


class SelfAssessmentSubmitRequest(BaseModel):
    """
    Self-assessment answers. Optional per-topic (not every topic needs an
    answer) and optional overall (see POST /planner/self-assessment/skip).
    """
    answers: Dict[str, int] = Field(
        default_factory=dict,
        description="topic_id -> level (1=never studied, 5=mastered)",
    )

    @field_validator("answers")
    @classmethod
    def validate_levels(cls, v: Dict[str, int]) -> Dict[str, int]:
        for topic_id, level in v.items():
            if not 1 <= level <= 5:
                raise ValueError(f"Level for topic '{topic_id}' must be 1-5, got {level}")
        return v


class SelfAssessmentSubmitResponse(BaseModel):
    """Result of submitting (or skipping) self-assessment."""
    model_config = ConfigDict(frozen=True)

    topics_assessed: int
    plan_id: Optional[str] = None
    current_stage: str


class NextTopicResponse(BaseModel):
    """Next recommended topic."""
    model_config = ConfigDict(frozen=True)

    topic_id: str
    topic_name: str
    chapter: str
    course: str
    mastery: float
    status: TopicStatus
    weightage: float
    difficulty: float


class ConceptResponse(BaseModel):
    """A single concept within a topic's breakdown."""
    model_config = ConfigDict(frozen=True)

    concept_id: str
    concept_name: str
    order_index: int
    is_understood: bool


class TopicWithConceptsResponse(BaseModel):
    """A topic and its concept-level breakdown, for the Learning page's dropdowns."""
    model_config = ConfigDict(frozen=True)

    topic_id: str
    topic_name: str
    chapter: str
    course: str
    status: TopicStatus
    mastery: float
    concepts: List[ConceptResponse] = Field(default_factory=list)


# ============================================================================
# Revision Models
# ============================================================================

class RevisionPackRequest(BaseModel):
    """Request to generate a revision pack."""
    size: RevisionPackSize = RevisionPackSize.THIRTY_MIN
    topic_ids: Optional[List[str]] = None


class FlashcardResponse(BaseModel):
    """A single flashcard."""
    model_config = ConfigDict(frozen=True)
    
    front: str
    back: str


class RevisionPackResponse(BaseModel):
    """Generated revision pack."""
    model_config = ConfigDict(frozen=True)
    
    pack_id: str
    pack_size: RevisionPackSize
    topics_covered: List[str] = Field(default_factory=list)
    notes: str
    keywords: List[str] = Field(default_factory=list)
    flashcards: List[FlashcardResponse] = Field(default_factory=list)
    key_formulas: List[str] = Field(default_factory=list)
    exam_tips: List[str] = Field(default_factory=list)
    estimated_read_time_minutes: int = 0


class FlashcardRequest(BaseModel):
    """Request to generate flashcards."""
    topic_ids: List[str] = Field(..., min_length=1)
    max_cards: int = Field(default=20, ge=1, le=100)


# ============================================================================
# Progress Models
# ============================================================================

class DashboardOverview(BaseModel):
    """Dashboard overview metrics."""
    model_config = ConfigDict(frozen=True)
    
    total_topics: int
    topics_completed: int
    topics_mastered: int
    topics_in_progress: int
    topics_not_started: int
    total_study_time_hours: float
    average_mastery: float
    daily_goal_minutes: int


class StudyStreaksResponse(BaseModel):
    """Study streak data."""
    model_config = ConfigDict(frozen=True)
    
    current_streak: int
    longest_streak: int
    total_study_days: int
    last_30_days: int


class ExamReadinessResponse(BaseModel):
    """Exam readiness assessment."""
    model_config = ConfigDict(frozen=True)
    
    readiness_score: float
    readiness_label: str
    estimated_completion_date: Optional[str]
    days_until_exam: Optional[int]
    weak_topics_count: int
    revision_overdue_count: int


class RecommendationResponse(BaseModel):
    """A single recommendation."""
    model_config = ConfigDict(frozen=True)
    
    type: str
    priority: str
    message: str


class DashboardResponse(BaseModel):
    """Complete dashboard."""
    model_config = ConfigDict(frozen=True)
    
    overview: DashboardOverview
    mastery_distribution: Dict[str, int] = Field(default_factory=dict)
    study_streaks: StudyStreaksResponse
    weekly_activity: List[Dict[str, Any]] = Field(default_factory=list)
    exam_readiness: ExamReadinessResponse
    recommendations: List[RecommendationResponse] = Field(default_factory=list)


# ============================================================================
# Exam Models
# ============================================================================

class ExamCreateRequest(BaseModel):
    """Fields to create a new Exam container."""
    title: str = Field(..., min_length=1, max_length=200, description="e.g. 'DBMS Endsem'")


class ExamResponse(BaseModel):
    """One Exam — a self-contained exam-preparation pipeline."""
    model_config = ConfigDict(frozen=True)

    exam_id: str
    title: str
    current_stage: str
    is_active: bool
    created_at: str
    exam_date: Optional[str] = None
    total_topics: int
    topics_completed: int
    has_active_plan: bool


class ExamPatternQuestionBracket(BaseModel):
    """One 'N questions worth M marks each' bracket in an exam's pattern."""
    marks: int = Field(..., ge=1, le=100)
    count: int = Field(..., ge=1, le=200)


class ExamPatternRequest(BaseModel):
    """
    Marks-per-question breakdown for an Exam, used to tailor generated
    answer length/depth (see PromptBuilder._build_exam_pattern_instruction).
    """
    question_brackets: List[ExamPatternQuestionBracket] = Field(default_factory=list)
    total_marks: Optional[int] = Field(default=None, ge=1)
    exam_duration_minutes: Optional[int] = Field(default=None, ge=1)
    default_answer_style: Optional[str] = Field(
        default=None, description="'concise', 'detailed', or 'step_by_step'"
    )


class ExamPatternResponse(ExamPatternRequest):
    """Same shape as the request — returned after get/set."""
    pass


# ============================================================================
# Profile Models
# ============================================================================

class ProfileResponse(BaseModel):
    """Public-facing profile (subset of internal model)."""
    model_config = ConfigDict(frozen=True)
    
    profile_id: str
    display_name: str
    daily_goal_minutes: int
    preferred_mode: LearningMode
    exam_date: Optional[str] = None
    total_topics: int
    topics_completed: int
    average_mastery: float
    current_streak: int
    created_at: str


class ProfileUpdateRequest(BaseModel):
    """Fields that can be updated on a profile."""
    display_name: Optional[str] = None
    daily_goal_minutes: Optional[int] = Field(default=None, ge=1, le=480)
    preferred_mode: Optional[LearningMode] = None
    exam_date: Optional[datetime] = None


# ============================================================================
# Error Models
# ============================================================================

class ErrorDetail(BaseModel):
    """Error detail for API responses."""
    model_config = ConfigDict(frozen=True)
    
    code: str
    message: str
    request_id: Optional[str] = None
    details: Optional[Dict[str, Any]] = None