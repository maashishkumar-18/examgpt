"""
Application Layer — Shared Contracts
All dataclasses, enums, and configuration types for the application layer.

Models may contain:
- Validation (__post_init__)
- Serialization (to_dict, from_dict)
- Derived properties (computed from state)

Models do NOT contain:
- Business logic that orchestrates workflows
- External dependencies (database, API calls)
- Complex transformations beyond serialization
"""

from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional, Set, TypeVar, Type
from enum import Enum
from datetime import datetime, timezone, timedelta
from pathlib import Path
from dataclasses import dataclass, field
from functools import lru_cache
import os
import json
import logging
import uuid

import yaml
from dotenv import load_dotenv

from src.application.exceptions import (
    ConfigValidationError,
    ProfileValidationError,
    SessionError,
    RevisionGenerationError,
)

load_dotenv()

logger = logging.getLogger(__name__)

@dataclass
class AppConfig:
    """Application configuration from environment."""
    
    # Environment
    environment: str = "development"
    
    # Database
    db_path: str = "examgpt.db"
    
    # Pinecone
    pinecone_api_key: str = ""
    pinecone_cloud: str = ""
    pinecone_index: str = ""
    pinecone_region: str = ""
    
    # LLM
    llm_model: str = "gpt-4"
    llm_temperature: float = 0.3
    
    # Learning
    confidence_threshold: float = 0.7
    max_followups: int = 3
    
    # API
    cors_origins: List[str] = field(default_factory=lambda: ["*"])
    rate_limit: int = 100

    # Document uploads
    allowed_file_extensions: List[str] = field(
        default_factory=lambda: [".pdf", ".pptx", ".docx"]
    )
    max_file_size_mb: int = 50
    upload_directory: str = "uploads"

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    @classmethod
    def from_env(cls) -> "AppConfig":
        """Load configuration from environment variables."""
        return cls(
            environment=os.getenv("ENVIRONMENT", "development"),
            db_path=os.getenv("DB_PATH", "examgpt.db"),
            pinecone_api_key=os.getenv("PINECONE_API_KEY", ""),
            pinecone_index=os.getenv("PINECONE_INDEX_NAME", "examgpt"),
            pinecone_cloud=os.getenv("PINECONE_CLOUD", "aws"),
            pinecone_region=os.getenv("PINECONE_REGION", "us-east-1"),
            llm_model=os.getenv("LLM_MODEL", "gpt-4"),
            llm_temperature=float(os.getenv("LLM_TEMPERATURE", "0.3")),
            confidence_threshold=float(os.getenv("CONFIDENCE_THRESHOLD", "0.7")),
            max_followups=int(os.getenv("MAX_FOLLOWUPS", "3")),
            cors_origins=os.getenv("CORS_ORIGINS", "*").split(",") if os.getenv("CORS_ORIGINS") else ["*"],
            rate_limit=int(os.getenv("RATE_LIMIT", "100")),
            allowed_file_extensions=(
                os.getenv("ALLOWED_FILE_EXTENSIONS").split(",")
                if os.getenv("ALLOWED_FILE_EXTENSIONS")
                else [".pdf", ".pptx", ".docx"]
            ),
            max_file_size_mb=int(os.getenv("MAX_FILE_SIZE_MB", "50")),
            upload_directory=os.getenv("UPLOAD_DIRECTORY", "uploads"),
        )


# ============================================================================
# Enums — Strong typing over magic strings
# ============================================================================

class ProficiencyLevel(str, Enum):
    """Student proficiency for a topic."""
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"
    EXPERT = "expert"
    UNASSESSED = "unassessed"


class TopicStatus(str, Enum):
    """Study status of a topic."""
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    REVISION_DUE = "revision_due"
    MASTERED = "mastered"


class SessionType(str, Enum):
    """Type of learning session."""
    LEARNING = "learning"
    REVISION = "revision"
    PRACTICE = "practice"
    PLANNING = "planning"
    ASSESSMENT = "assessment"


class RevisionPackSize(str, Enum):
    """Duration-based revision pack sizes."""
    TEN_MINUTES = "10min"
    THIRTY_MINUTES = "30min"
    ONE_HOUR = "1hour"


class LearningMode(str, Enum):
    """Learning session interaction modes."""
    CONTEXT_AWARE = "context_aware"
    SIMPLE_EXPLANATION = "simple_explanation"


class ExamStage(str, Enum):
    """
    Stage of an Exam's unidirectional preparation pipeline.

    Exams move forward through these stages and never backward; each
    stage gates access to the corresponding section of the app (see
    Exam.can_enter_stage()).
    """
    UPLOADING = "uploading"
    PLANNING = "planning"
    SELF_ASSESSMENT = "self_assessment"
    LEARNING = "learning"
    REVISION = "revision"
    COMPLETED = "completed"


# ============================================================================
# Core Data Contracts — Using datetime objects
# ============================================================================

@dataclass
class Concept:
    """
    A single learnable concept within a topic.

    Topics are broken down into concepts so a student can learn and mark
    progress at the concept level instead of only at the topic level.
    """
    concept_id: str
    concept_name: str
    order_index: int = 0
    is_understood: bool = False
    understood_at: Optional[datetime] = None

    def __post_init__(self):
        if self.understood_at and self.understood_at.tzinfo is None:
            self.understood_at = self.understood_at.replace(tzinfo=timezone.utc)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to dict with ISO-formatted timestamps."""
        return {
            "concept_id": self.concept_id,
            "concept_name": self.concept_name,
            "order_index": self.order_index,
            "is_understood": self.is_understood,
            "understood_at": self.understood_at.isoformat() if self.understood_at else None,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Concept":
        """Deserialize from dict with ISO-formatted timestamps."""
        understood_at = None
        if data.get("understood_at"):
            understood_at = datetime.fromisoformat(data["understood_at"])
            if understood_at.tzinfo is None:
                understood_at = understood_at.replace(tzinfo=timezone.utc)

        return cls(
            concept_id=data["concept_id"],
            concept_name=data["concept_name"],
            order_index=data.get("order_index", 0),
            is_understood=data.get("is_understood", False),
            understood_at=understood_at,
        )


@dataclass
class TopicMastery:
    """
    Student's mastery of a single topic.

    Updated by AdaptiveEngine after learning sessions and quizzes.
    All timestamps are timezone-aware datetime objects.
    """
    topic_id: str                      # Unique topic identifier
    topic_name: str                    # Human-readable topic name
    chapter: str                       # Parent chapter
    course: str                        # Parent course

    # Mastery
    proficiency: ProficiencyLevel = ProficiencyLevel.UNASSESSED
    mastery_score: float = 0.0         # 0.0 to 1.0
    confidence_score: float = 0.0      # How confident the system is in this assessment

    # Study history
    status: TopicStatus = TopicStatus.NOT_STARTED
    time_spent_minutes: float = 0.0
    sessions_completed: int = 0
    revision_count: int = 0
    quiz_scores: List[float] = field(default_factory=list)

    # Scheduling — using datetime objects, not strings
    last_studied_at: Optional[datetime] = None
    next_revision_due: Optional[datetime] = None
    revision_interval_days: int = 1         # Current spaced repetition interval

    # Metadata
    weightage: float = 0.0             # Exam importance (0.0 to 1.0)
    difficulty: float = 0.5            # Inherent difficulty (0.0 to 1.0)
    estimated_hours: float = 0.0       # Estimated time to master
    concepts: List[Concept] = field(default_factory=list)  # Concept-level breakdown

    # Schema version for future migrations
    schema_version: int = 2
    
    def __post_init__(self):
        """Validate field values on creation. Raises ProfileValidationError."""
        if not 0.0 <= self.mastery_score <= 1.0:
            raise ProfileValidationError(
                f"TopicMastery.{self.topic_id}: mastery_score must be between 0 and 1, "
                f"got {self.mastery_score}"
            )
        if not 0.0 <= self.confidence_score <= 1.0:
            raise ProfileValidationError(
                f"TopicMastery.{self.topic_id}: confidence_score must be between 0 and 1, "
                f"got {self.confidence_score}"
            )
        if not 0.0 <= self.weightage <= 1.0:
            raise ProfileValidationError(
                f"TopicMastery.{self.topic_id}: weightage must be between 0 and 1, "
                f"got {self.weightage}"
            )
        if not 0.0 <= self.difficulty <= 1.0:
            raise ProfileValidationError(
                f"TopicMastery.{self.topic_id}: difficulty must be between 0 and 1, "
                f"got {self.difficulty}"
            )
        if self.revision_interval_days < 1:
            raise ProfileValidationError(
                f"TopicMastery.{self.topic_id}: revision_interval_days must be >= 1, "
                f"got {self.revision_interval_days}"
            )
        
        # Ensure timestamps are timezone-aware
        if self.last_studied_at and self.last_studied_at.tzinfo is None:
            self.last_studied_at = self.last_studied_at.replace(tzinfo=timezone.utc)
        if self.next_revision_due and self.next_revision_due.tzinfo is None:
            self.next_revision_due = self.next_revision_due.replace(tzinfo=timezone.utc)

    @property
    def concepts_completed_count(self) -> int:
        """Number of concepts marked understood."""
        return sum(1 for c in self.concepts if c.is_understood)

    @property
    def all_concepts_understood(self) -> bool:
        """True only if the topic has concepts and every one is understood."""
        return bool(self.concepts) and all(c.is_understood for c in self.concepts)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to dict with ISO-formatted timestamps."""
        return {
            "topic_id": self.topic_id,
            "topic_name": self.topic_name,
            "chapter": self.chapter,
            "course": self.course,
            "proficiency": self.proficiency.value,
            "mastery_score": self.mastery_score,
            "confidence_score": self.confidence_score,
            "status": self.status.value,
            "time_spent_minutes": self.time_spent_minutes,
            "sessions_completed": self.sessions_completed,
            "revision_count": self.revision_count,
            "quiz_scores": self.quiz_scores,
            "last_studied_at": self.last_studied_at.isoformat() if self.last_studied_at else None,
            "next_revision_due": self.next_revision_due.isoformat() if self.next_revision_due else None,
            "revision_interval_days": self.revision_interval_days,
            "weightage": self.weightage,
            "difficulty": self.difficulty,
            "estimated_hours": self.estimated_hours,
            "concepts": [c.to_dict() for c in self.concepts],
            "schema_version": self.schema_version,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TopicMastery":
        """Deserialize from dict with ISO-formatted timestamps."""
        # Parse timestamps
        last_studied = None
        if data.get("last_studied_at"):
            last_studied = datetime.fromisoformat(data["last_studied_at"])
            if last_studied.tzinfo is None:
                last_studied = last_studied.replace(tzinfo=timezone.utc)

        next_revision = None
        if data.get("next_revision_due"):
            next_revision = datetime.fromisoformat(data["next_revision_due"])
            if next_revision.tzinfo is None:
                next_revision = next_revision.replace(tzinfo=timezone.utc)

        # Schema v1 stored plain-string "subtopics"; wrap them into Concepts.
        # Schema v2 stores "concepts" as a list of Concept dicts directly.
        topic_id = data["topic_id"]
        if "concepts" in data:
            concepts = [Concept.from_dict(c) for c in data.get("concepts", [])]
        else:
            concepts = [
                Concept(concept_id=f"{topic_id}_c{i:02d}", concept_name=name, order_index=i)
                for i, name in enumerate(data.get("subtopics", []))
            ]

        return cls(
            topic_id=topic_id,
            topic_name=data["topic_name"],
            chapter=data["chapter"],
            course=data["course"],
            proficiency=ProficiencyLevel(data.get("proficiency", "unassessed")),
            mastery_score=data.get("mastery_score", 0.0),
            confidence_score=data.get("confidence_score", 0.0),
            status=TopicStatus(data.get("status", "not_started")),
            time_spent_minutes=data.get("time_spent_minutes", 0.0),
            sessions_completed=data.get("sessions_completed", 0),
            revision_count=data.get("revision_count", 0),
            quiz_scores=data.get("quiz_scores", []),
            last_studied_at=last_studied,
            next_revision_due=next_revision,
            revision_interval_days=data.get("revision_interval_days", 1),
            weightage=data.get("weightage", 0.0),
            difficulty=data.get("difficulty", 0.5),
            estimated_hours=data.get("estimated_hours", 0.0),
            concepts=concepts,
            schema_version=data.get("schema_version", 2),
        )


@dataclass
class PlanTopic:
    """
    A topic entry within a study plan.
    
    Explicit relationship between StudyPlan and TopicMastery.
    """
    topic_id: str
    order_index: int
    scheduled_date: Optional[datetime] = None
    estimated_hours: float = 0.0
    is_completed: bool = False
    priority_score: float = 0.0  # Computed by planner
    
    def __post_init__(self):
        if self.priority_score and not 0.0 <= self.priority_score <= 1.0:
            raise ProfileValidationError(
                f"PlanTopic.{self.topic_id}: priority_score must be between 0 and 1, "
                f"got {self.priority_score}"
            )
        if self.scheduled_date and self.scheduled_date.tzinfo is None:
            self.scheduled_date = self.scheduled_date.replace(tzinfo=timezone.utc)
    
    def to_dict(self) -> Dict[str, Any]:
        """Serialize to dict."""
        return {
            "topic_id": self.topic_id,
            "order_index": self.order_index,
            "scheduled_date": self.scheduled_date.isoformat() if self.scheduled_date else None,
            "estimated_hours": self.estimated_hours,
            "is_completed": self.is_completed,
            "priority_score": self.priority_score,
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PlanTopic":
        """Deserialize from dict."""
        scheduled_date = None
        if data.get("scheduled_date"):
            scheduled_date = datetime.fromisoformat(data["scheduled_date"])
            if scheduled_date.tzinfo is None:
                scheduled_date = scheduled_date.replace(tzinfo=timezone.utc)
        
        return cls(
            topic_id=data["topic_id"],
            order_index=data["order_index"],
            scheduled_date=scheduled_date,
            estimated_hours=data.get("estimated_hours", 0.0),
            is_completed=data.get("is_completed", False),
            priority_score=data.get("priority_score", 0.0),
        )


@dataclass
class StudyPlan:
    """
    Personalized study plan generated by PlannerController.
    
    Contains ordered topics with scheduling information.
    Uses PlanTopic for explicit relationships.
    """
    plan_id: str
    profile_id: str
    created_at: datetime
    target_exam_date: Optional[datetime] = None
    
    # Plan contents — list of PlanTopic objects
    topics: List[PlanTopic] = field(default_factory=list)
    daily_schedule: List[Dict[str, Any]] = field(default_factory=list)
    weekly_goals: List[Dict[str, Any]] = field(default_factory=list)
    
    # Computed metadata (derived from topics)
    total_topics: int = 0
    total_estimated_hours: float = 0.0
    
    # Progress
    is_active: bool = True
    
    # Schema version
    schema_version: int = 1
    
    def __post_init__(self):
        if self.created_at.tzinfo is None:
            self.created_at = self.created_at.replace(tzinfo=timezone.utc)
        if self.target_exam_date and self.target_exam_date.tzinfo is None:
            self.target_exam_date = self.target_exam_date.replace(tzinfo=timezone.utc)
        
        # Compute derived fields
        self.total_topics = len(self.topics)
        self.total_estimated_hours = sum(t.estimated_hours for t in self.topics)
    
    @property
    def progress_percentage(self) -> float:
        """Compute progress percentage from completed topics."""
        if not self.topics:
            return 0.0
        completed = sum(1 for t in self.topics if t.is_completed)
        return (completed / len(self.topics)) * 100
    
    @property
    def current_topic_index(self) -> int:
        """Find first incomplete topic."""
        for i, topic in enumerate(self.topics):
            if not topic.is_completed:
                return i
        return len(self.topics)  # All completed
    
    def to_dict(self) -> Dict[str, Any]:
        """Serialize to dict."""
        return {
            "plan_id": self.plan_id,
            "profile_id": self.profile_id,
            "created_at": self.created_at.isoformat(),
            "target_exam_date": self.target_exam_date.isoformat() if self.target_exam_date else None,
            "topics": [t.to_dict() for t in self.topics],
            "daily_schedule": self.daily_schedule,
            "weekly_goals": self.weekly_goals,
            "total_topics": self.total_topics,
            "total_estimated_hours": self.total_estimated_hours,
            "is_active": self.is_active,
            "schema_version": self.schema_version,
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "StudyPlan":
        """Deserialize from dict."""
        created_at = datetime.fromisoformat(data["created_at"])
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        
        target_exam_date = None
        if data.get("target_exam_date"):
            target_exam_date = datetime.fromisoformat(data["target_exam_date"])
            if target_exam_date.tzinfo is None:
                target_exam_date = target_exam_date.replace(tzinfo=timezone.utc)
        
        topics = [PlanTopic.from_dict(t) for t in data.get("topics", [])]
        
        return cls(
            plan_id=data["plan_id"],
            profile_id=data["profile_id"],
            created_at=created_at,
            target_exam_date=target_exam_date,
            topics=topics,
            daily_schedule=data.get("daily_schedule", []),
            weekly_goals=data.get("weekly_goals", []),
            is_active=data.get("is_active", True),
            schema_version=data.get("schema_version", 1),
        )


@dataclass
class LearningSession:
    """
    Active learning session state.

    Tracks the student's current learning activity, conversation,
    and associated profile.
    """

    # Identity
    session_id: str
    profile_id: str
    session_type: SessionType
    started_at: datetime

    # Current context
    current_topic_id: str = ""
    current_topic_name: str = ""
    current_concept: str = ""
    current_concept_id: str = ""
    mode: LearningMode = LearningMode.CONTEXT_AWARE

    # Conversation tracking
    questions_asked: int = 0
    follow_ups: int = 0

    # Session state
    is_active: bool = True
    paused_at: Optional[datetime] = None

    # Schema version
    schema_version: int = 1

    def __post_init__(self):
        """Ensure all timestamps are timezone-aware."""
        if self.started_at.tzinfo is None:
            self.started_at = self.started_at.replace(tzinfo=timezone.utc)

        if self.paused_at and self.paused_at.tzinfo is None:
            self.paused_at = self.paused_at.replace(tzinfo=timezone.utc)

    @property
    def elapsed_minutes(self) -> float:
        """Calculate elapsed minutes since the session started."""
        if not self.is_active:
            return 0.0

        now = datetime.now(timezone.utc)
        return (now - self.started_at).total_seconds() / 60.0

    def to_dict(self) -> Dict[str, Any]:
        """Serialize the session to a dictionary."""
        return {
            "session_id": self.session_id,
            "profile_id": self.profile_id,
            "session_type": self.session_type.value,
            "started_at": self.started_at.isoformat(),
            "current_topic_id": self.current_topic_id,
            "current_topic_name": self.current_topic_name,
            "current_concept": self.current_concept,
            "current_concept_id": self.current_concept_id,
            "mode": self.mode.value,
            "questions_asked": self.questions_asked,
            "follow_ups": self.follow_ups,
            "is_active": self.is_active,
            "paused_at": self.paused_at.isoformat() if self.paused_at else None,
            "schema_version": self.schema_version,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LearningSession":
        """Deserialize a session from a dictionary."""
        started_at = datetime.fromisoformat(data["started_at"])
        if started_at.tzinfo is None:
            started_at = started_at.replace(tzinfo=timezone.utc)

        paused_at = None
        if data.get("paused_at"):
            paused_at = datetime.fromisoformat(data["paused_at"])
            if paused_at.tzinfo is None:
                paused_at = paused_at.replace(tzinfo=timezone.utc)

        return cls(
            session_id=data["session_id"],
            profile_id=data["profile_id"],
            session_type=SessionType(data["session_type"]),
            started_at=started_at,
            current_topic_id=data.get("current_topic_id", ""),
            current_topic_name=data.get("current_topic_name", ""),
            current_concept=data.get("current_concept", ""),
            current_concept_id=data.get("current_concept_id", ""),
            mode=LearningMode(data.get("mode", "context_aware")),
            questions_asked=data.get("questions_asked", 0),
            follow_ups=data.get("follow_ups", 0),
            is_active=data.get("is_active", True),
            paused_at=paused_at,
            schema_version=data.get("schema_version", 1),
        )

@dataclass
class RevisionPack:
    """
    Generated revision pack for a time-constrained review session.
    """
    pack_id: str
    profile_id: str
    pack_size: RevisionPackSize
    created_at: datetime
    exam_id: str = ""  # Which Exam this pack was generated for

    # Contents
    topics_covered: List[str] = field(default_factory=list)
    notes: str = ""                    # Condensed revision notes
    keywords: List[str] = field(default_factory=list)
    flashcards: List[Dict[str, str]] = field(default_factory=list)  # {"front": ..., "back": ...}
    key_formulas: List[str] = field(default_factory=list)
    exam_tips: List[str] = field(default_factory=list)
    
    # Metadata
    estimated_read_time_minutes: int = 0
    source_chunks_count: int = 0
    
    # Schema version
    schema_version: int = 1
    
    def __post_init__(self):
        if self.created_at.tzinfo is None:
            self.created_at = self.created_at.replace(tzinfo=timezone.utc)
        
        # Validate pack size matches estimated read time
        expected_minutes = {
            RevisionPackSize.TEN_MINUTES: 10,
            RevisionPackSize.THIRTY_MINUTES: 30,
            RevisionPackSize.ONE_HOUR: 60,
        }.get(self.pack_size, 30)
        
        if self.estimated_read_time_minutes > expected_minutes * 1.5:
            raise RevisionGenerationError(
                f"RevisionPack {self.pack_id}: estimated_read_time_minutes "
                f"({self.estimated_read_time_minutes}) exceeds pack size "
                f"({expected_minutes} minutes)"
            )
    
    def to_dict(self) -> Dict[str, Any]:
        """Serialize to dict."""
        return {
            "pack_id": self.pack_id,
            "profile_id": self.profile_id,
            "exam_id": self.exam_id,
            "pack_size": self.pack_size.value,
            "created_at": self.created_at.isoformat(),
            "topics_covered": self.topics_covered,
            "notes": self.notes,
            "keywords": self.keywords,
            "flashcards": self.flashcards,
            "key_formulas": self.key_formulas,
            "exam_tips": self.exam_tips,
            "estimated_read_time_minutes": self.estimated_read_time_minutes,
            "source_chunks_count": self.source_chunks_count,
            "schema_version": self.schema_version,
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RevisionPack":
        """Deserialize from dict."""
        created_at = datetime.fromisoformat(data["created_at"])
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        
        return cls(
            pack_id=data["pack_id"],
            profile_id=data["profile_id"],
            exam_id=data.get("exam_id", ""),
            pack_size=RevisionPackSize(data["pack_size"]),
            created_at=created_at,
            topics_covered=data.get("topics_covered", []),
            notes=data.get("notes", ""),
            keywords=data.get("keywords", []),
            flashcards=data.get("flashcards", []),
            key_formulas=data.get("key_formulas", []),
            exam_tips=data.get("exam_tips", []),
            estimated_read_time_minutes=data.get("estimated_read_time_minutes", 0),
            source_chunks_count=data.get("source_chunks_count", 0),
            schema_version=data.get("schema_version", 1),
        )


@dataclass
class StudentStats:
    """
    Computed statistics for a student profile.
    
    These are derived from topics and should be recalculated when needed,
    not stored as redundant state.
    """
    total_study_time_minutes: float = 0.0
    total_topics_completed: int = 0
    topics_mastered: int = 0
    topics_in_progress: int = 0
    topics_not_started: int = 0
    average_mastery_score: float = 0.0
    streak_days: int = 0
    last_active_date: Optional[datetime] = None
    
    def __post_init__(self):
        if self.last_active_date and self.last_active_date.tzinfo is None:
            self.last_active_date = self.last_active_date.replace(tzinfo=timezone.utc)
    
    @classmethod
    def from_topics(cls, topics: Dict[str, TopicMastery]) -> "StudentStats":
        """Compute statistics from topic mastery data."""
        if not topics:
            return cls()
        
        total_time = sum(t.time_spent_minutes for t in topics.values())
        completed = sum(1 for t in topics.values() if t.status == TopicStatus.COMPLETED)
        mastered = sum(1 for t in topics.values() if t.status == TopicStatus.MASTERED)
        in_progress = sum(1 for t in topics.values() if t.status == TopicStatus.IN_PROGRESS)
        not_started = sum(1 for t in topics.values() if t.status == TopicStatus.NOT_STARTED)
        
        mastery_scores = [t.mastery_score for t in topics.values()]
        avg_mastery = sum(mastery_scores) / len(mastery_scores) if mastery_scores else 0.0
        
        # Find most recent activity
        last_active = None
        for topic in topics.values():
            if topic.last_studied_at:
                if last_active is None or topic.last_studied_at > last_active:
                    last_active = topic.last_studied_at
        
        return cls(
            total_study_time_minutes=total_time,
            total_topics_completed=completed,
            topics_mastered=mastered,
            topics_in_progress=in_progress,
            topics_not_started=not_started,
            average_mastery_score=avg_mastery,
            last_active_date=last_active,
        )
    
    def to_dict(self) -> Dict[str, Any]:
        """Serialize to dict."""
        return {
            "total_study_time_minutes": self.total_study_time_minutes,
            "total_topics_completed": self.total_topics_completed,
            "topics_mastered": self.topics_mastered,
            "topics_in_progress": self.topics_in_progress,
            "topics_not_started": self.topics_not_started,
            "average_mastery_score": self.average_mastery_score,
            "streak_days": self.streak_days,
            "last_active_date": self.last_active_date.isoformat() if self.last_active_date else None,
        }


@dataclass
class Exam:
    """
    One self-contained exam-preparation pipeline.

    Bundles everything specific to preparing for a single exam — its own
    uploaded documents (scoped by exam_id, see DocumentService), its own
    syllabus/plan, its own learning progress, its own revision packs —
    analogous to a chat thread. A StudentProfile can own several Exams
    and switch between them, but at most one is "active" at a time.

    This is where the per-exam-prep state that used to live directly on
    StudentProfile now lives (topics, active_study_plan, active_session,
    exam_date, exam_pattern, syllabus) — see StudentProfile's delegating
    properties, which proxy to the active Exam so existing controllers
    written against `profile.topics` etc. didn't need to change.
    """
    exam_id: str
    profile_id: str
    title: str
    created_at: datetime

    current_stage: ExamStage = ExamStage.UPLOADING

    # Exam context
    exam_date: Optional[datetime] = None
    exam_pattern: Optional[Dict[str, Any]] = None
    syllabus: Optional[Dict[str, Any]] = None

    # Learning state
    topics: Dict[str, TopicMastery] = field(default_factory=dict)
    active_study_plan: Optional[StudyPlan] = None
    active_session: Optional[LearningSession] = None

    # Schema version for migrations
    schema_version: int = 1

    def __post_init__(self):
        if self.created_at.tzinfo is None:
            self.created_at = self.created_at.replace(tzinfo=timezone.utc)
        if self.exam_date and self.exam_date.tzinfo is None:
            self.exam_date = self.exam_date.replace(tzinfo=timezone.utc)

    @property
    def stats(self) -> StudentStats:
        """Compute stats on demand rather than storing."""
        return StudentStats.from_topics(self.topics)

    @property
    def all_topics_completed(self) -> bool:
        """Whether every topic in this Exam's active plan is done — the
        gate the revision stage waits on."""
        if not self.active_study_plan or not self.active_study_plan.topics:
            return False
        return all(t.is_completed for t in self.active_study_plan.topics)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to dict."""
        return {
            "exam_id": self.exam_id,
            "profile_id": self.profile_id,
            "title": self.title,
            "created_at": self.created_at.isoformat(),
            "current_stage": self.current_stage.value,
            "exam_date": self.exam_date.isoformat() if self.exam_date else None,
            "exam_pattern": self.exam_pattern,
            "syllabus": self.syllabus,
            "topics": {k: v.to_dict() for k, v in self.topics.items()},
            "active_study_plan": self.active_study_plan.to_dict() if self.active_study_plan else None,
            "active_session": self.active_session.to_dict() if self.active_session else None,
            "schema_version": self.schema_version,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Exam":
        """Deserialize from dict."""
        created_at = datetime.fromisoformat(data["created_at"])
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)

        exam_date = None
        if data.get("exam_date"):
            exam_date = datetime.fromisoformat(data["exam_date"])
            if exam_date.tzinfo is None:
                exam_date = exam_date.replace(tzinfo=timezone.utc)

        topics = {
            tid: TopicMastery.from_dict(t)
            for tid, t in data.get("topics", {}).items()
        }

        active_study_plan = None
        if data.get("active_study_plan"):
            active_study_plan = StudyPlan.from_dict(data["active_study_plan"])

        active_session = None
        if data.get("active_session"):
            active_session = LearningSession.from_dict(data["active_session"])

        return cls(
            exam_id=data["exam_id"],
            profile_id=data["profile_id"],
            title=data.get("title", "Untitled Exam"),
            created_at=created_at,
            current_stage=ExamStage(data.get("current_stage", "uploading")),
            exam_date=exam_date,
            exam_pattern=data.get("exam_pattern"),
            syllabus=data.get("syllabus"),
            topics=topics,
            active_study_plan=active_study_plan,
            active_session=active_session,
            schema_version=data.get("schema_version", 1),
        )


@dataclass
class StudentProfile:
    """
    Top-level container owned by one (unauthenticated, single-user-for-now)
    user. Owns a set of Exams — each Exam is one self-contained,
    unidirectional exam-preparation pipeline (its own documents, plan,
    learning progress, revision packs) — analogous to owning a list of
    chat threads. At most one Exam is "active" at a time.

    Owned by SessionManager. Persisted to database.
    """
    profile_id: str
    created_at: datetime
    updated_at: datetime

    # Identity
    display_name: str = ""

    # Exam containers
    exams: Dict[str, Exam] = field(default_factory=dict)
    active_exam_id: Optional[str] = None

    # Preferences
    preferred_mode: LearningMode = LearningMode.CONTEXT_AWARE
    daily_goal_minutes: int = 60

    # Schema version for migrations
    schema_version: int = 2

    def __post_init__(self):
        if self.created_at.tzinfo is None:
            self.created_at = self.created_at.replace(tzinfo=timezone.utc)
        if self.updated_at.tzinfo is None:
            self.updated_at = self.updated_at.replace(tzinfo=timezone.utc)

    # ------------------------------------------------------------------
    # Exam container management
    # ------------------------------------------------------------------

    @property
    def active_exam(self) -> Optional[Exam]:
        """The currently open Exam, or None if none is active yet."""
        if self.active_exam_id and self.active_exam_id in self.exams:
            return self.exams[self.active_exam_id]
        return None

    def _require_active_exam(self) -> Exam:
        exam = self.active_exam
        if exam is None:
            raise ProfileValidationError(
                f"Profile '{self.profile_id}' has no active Exam. Create "
                "one (POST /exams) before uploading documents, generating "
                "a plan, or starting a session."
            )
        return exam

    def create_exam(self, title: str, exam_id: Optional[str] = None) -> Exam:
        """Create a new Exam, add it to this profile, and activate it —
        mirrors opening a new chat thread."""
        exam = Exam(
            exam_id=exam_id or f"exam_{uuid.uuid4().hex[:10]}",
            profile_id=self.profile_id,
            title=title,
            created_at=datetime.now(timezone.utc),
        )
        self.exams[exam.exam_id] = exam
        self.active_exam_id = exam.exam_id
        return exam

    def activate_exam(self, exam_id: str) -> Exam:
        """Switch the active Exam — mirrors opening a different chat thread."""
        if exam_id not in self.exams:
            raise ProfileValidationError(
                f"Exam '{exam_id}' not found on profile '{self.profile_id}'"
            )
        self.active_exam_id = exam_id
        return self.exams[exam_id]

    # ------------------------------------------------------------------
    # Delegating properties — real state lives on the active Exam. These
    # exist so the many controllers already written against
    # `profile.topics`, `profile.active_study_plan`, `profile.active_session`,
    # `profile.exam_date`, `profile.exam_pattern`, `profile.syllabus` keep
    # working unchanged while that state is correctly scoped per-Exam
    # underneath, instead of loosely global to the whole profile.
    # ------------------------------------------------------------------

    @property
    def topics(self) -> Dict[str, TopicMastery]:
        # Deliberately raises rather than returning a fresh {} when there's
        # no active Exam: `profile.topics[tid] = mastery` against a
        # throwaway dict would silently discard the write instead of
        # persisting anything — a much worse failure mode than a clear
        # error telling the caller to create/activate an Exam first.
        return self._require_active_exam().topics

    @property
    def active_study_plan(self) -> Optional[StudyPlan]:
        exam = self.active_exam
        return exam.active_study_plan if exam else None

    @active_study_plan.setter
    def active_study_plan(self, value: Optional[StudyPlan]) -> None:
        self._require_active_exam().active_study_plan = value

    @property
    def active_session(self) -> Optional[LearningSession]:
        exam = self.active_exam
        return exam.active_session if exam else None

    @active_session.setter
    def active_session(self, value: Optional[LearningSession]) -> None:
        self._require_active_exam().active_session = value

    @property
    def exam_date(self) -> Optional[datetime]:
        exam = self.active_exam
        return exam.exam_date if exam else None

    @exam_date.setter
    def exam_date(self, value: Optional[datetime]) -> None:
        # Exam.__post_init__ only normalizes tzinfo at construction time —
        # this setter is how exam_date gets *changed* later (PUT /profile,
        # PUT /profile/exam), so it needs the same guarantee here, or a
        # naive value (e.g. parsed from a bare "YYYY-MM-DD" with no
        # offset) can slip through and crash the first aware/naive
        # datetime comparison downstream (see PlannerController.generate_plan).
        if value and value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        self._require_active_exam().exam_date = value

    @property
    def exam_pattern(self) -> Optional[Dict[str, Any]]:
        exam = self.active_exam
        return exam.exam_pattern if exam else None

    @exam_pattern.setter
    def exam_pattern(self, value: Optional[Dict[str, Any]]) -> None:
        self._require_active_exam().exam_pattern = value

    @property
    def syllabus(self) -> Optional[Dict[str, Any]]:
        exam = self.active_exam
        return exam.syllabus if exam else None

    @syllabus.setter
    def syllabus(self, value: Optional[Dict[str, Any]]) -> None:
        self._require_active_exam().syllabus = value

    @property
    def stats(self) -> StudentStats:
        """Compute stats on demand rather than storing."""
        return StudentStats.from_topics(self.topics)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to dict."""
        return {
            "profile_id": self.profile_id,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "display_name": self.display_name,
            "exams": {eid: e.to_dict() for eid, e in self.exams.items()},
            "active_exam_id": self.active_exam_id,
            "preferred_mode": self.preferred_mode.value,
            "daily_goal_minutes": self.daily_goal_minutes,
            "schema_version": self.schema_version,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "StudentProfile":
        """
        Deserialize from dict.

        Schema v1 profiles stored topics/active_study_plan/active_session/
        exam_date/exam_pattern/syllabus directly on the profile. Schema v2
        moved all of that onto an Exam. Any v1 blob (no "exams" key) is
        migrated here into a single synthesized Exam so existing on-disk
        profiles keep working unchanged after this upgrade.
        """
        created_at = datetime.fromisoformat(data["created_at"])
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)

        updated_at = datetime.fromisoformat(data["updated_at"])
        if updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=timezone.utc)

        profile_id = data["profile_id"]

        if "exams" in data:
            exams = {eid: Exam.from_dict(e) for eid, e in data.get("exams", {}).items()}
            active_exam_id = data.get("active_exam_id")
        else:
            legacy_exam_date = None
            if data.get("exam_date"):
                legacy_exam_date = datetime.fromisoformat(data["exam_date"])
                if legacy_exam_date.tzinfo is None:
                    legacy_exam_date = legacy_exam_date.replace(tzinfo=timezone.utc)

            migrated = Exam(
                exam_id=f"exam_{profile_id}_migrated",
                profile_id=profile_id,
                title="My Exam",
                created_at=created_at,
                current_stage=(
                    ExamStage.LEARNING if data.get("active_study_plan") else ExamStage.UPLOADING
                ),
                exam_date=legacy_exam_date,
                exam_pattern=data.get("exam_pattern"),
                syllabus=data.get("syllabus"),
                topics={
                    tid: TopicMastery.from_dict(t)
                    for tid, t in data.get("topics", {}).items()
                },
                active_study_plan=(
                    StudyPlan.from_dict(data["active_study_plan"])
                    if data.get("active_study_plan") else None
                ),
                active_session=(
                    LearningSession.from_dict(data["active_session"])
                    if data.get("active_session") else None
                ),
            )
            exams = {migrated.exam_id: migrated}
            active_exam_id = migrated.exam_id

        return cls(
            profile_id=profile_id,
            created_at=created_at,
            updated_at=updated_at,
            display_name=data.get("display_name", ""),
            exams=exams,
            active_exam_id=active_exam_id,
            preferred_mode=LearningMode(data.get("preferred_mode", "context_aware")),
            daily_goal_minutes=data.get("daily_goal_minutes", 60),
            schema_version=2,
        )


# ============================================================================
# Configuration Types with Validation
# ============================================================================

def _validate_positive_int(value: int, field: str, filename: str) -> None:
    """Helper to validate positive integers with context."""
    if value < 1:
        raise ConfigValidationError(
            f"{filename}: {field} must be >= 1, got {value}"
        )


def _validate_float_range(value: float, field: str, filename: str, 
                         min_val: float = 0.0, max_val: float = 1.0) -> None:
    """Helper to validate float ranges with context."""
    if not min_val <= value <= max_val:
        raise ConfigValidationError(
            f"{filename}: {field} must be between {min_val} and {max_val}, got {value}"
        )


@dataclass
class SessionConfig:
    """Configuration for session management."""
    max_conversation_turns: int = 50
    session_timeout_minutes: int = 120
    auto_save_interval_seconds: int = 300
    persist_conversation_history: bool = True
    max_history_turns: int = 20
    
    def __post_init__(self):
        # Validation is done during loading with context info
        pass


@dataclass
class PlannerConfig:
    """
    Configuration for study plan generation.

    The five *_weight fields drive the topic priority formula
    (PlannerController._score_topics) and must sum to 1.0:
        priority = weightage_weight   * exam_weightage
                 + difficulty_weight  * difficulty          (harder = sooner)
                 + proficiency_weight * (1 - mastery)        (weaker = sooner)
                 + topic_size_weight  * relative_size        (bigger = sooner)
                 + urgency_weight     * urgency * (1 - mastery)  (weak topics
                       get pushed earlier still as the exam date approaches)
    Defaults mirror the product spec's suggested split
    (35/30/20/10/5 = weightage/weakness/difficulty/size/recency).
    """
    default_daily_hours: float = 2.0
    max_topics_per_day: int = 3
    include_weekend_buffer: bool = True
    revision_spacing_days: List[int] = field(default_factory=lambda: [1, 3, 7, 14, 30])
    weightage_weight: float = 0.35
    difficulty_weight: float = 0.20
    proficiency_weight: float = 0.30
    topic_size_weight: float = 0.10
    urgency_weight: float = 0.05

    def __post_init__(self):
        pass


@dataclass
class LearningConfig:
    """Configuration for learning sessions."""
    default_mode: LearningMode = LearningMode.CONTEXT_AWARE
    max_follow_ups_per_concept: int = 10
    suggest_related_concepts: bool = True
    auto_detect_confusion: bool = True
    confusion_keywords: List[str] = field(default_factory=list)
    
    def __post_init__(self):
        pass


@dataclass
class RevisionConfig:
    """Configuration for revision sessions."""
    default_pack_size: RevisionPackSize = RevisionPackSize.THIRTY_MINUTES
    max_flashcards_per_pack: int = 20
    max_keywords_per_pack: int = 30
    include_exam_tips: bool = True
    prioritize_weak_topics: bool = True
    
    def __post_init__(self):
        pass


@dataclass
class AdaptiveConfig:
    """Configuration for adaptive learning engine."""
    mastery_threshold: float = 0.80
    expert_threshold: float = 0.95
    intermediate_threshold: float = 0.60
    beginner_threshold: float = 0.30
    revision_trigger_threshold: float = 0.60
    min_quiz_questions: int = 5
    max_quiz_questions: int = 15
    proficiency_decay_rate: float = 0.05
    spaced_repetition_multiplier: float = 2.0
    max_revision_interval_days: int = 90
    weak_concept_threshold: float = 0.40

    def __post_init__(self):
        pass


@dataclass
class ApplicationConfig:
    """
    Complete application layer configuration.
    
    Loaded from config/application/ YAML files.
    All values are validated on load with file and field context.
    """
    config_version: str = "1.0.0"
    session: SessionConfig = field(default_factory=SessionConfig)
    planner: PlannerConfig = field(default_factory=PlannerConfig)
    learning: LearningConfig = field(default_factory=LearningConfig)
    revision: RevisionConfig = field(default_factory=RevisionConfig)
    adaptive: AdaptiveConfig = field(default_factory=AdaptiveConfig)
    
    @classmethod
    def from_yaml(cls, config_dir: Optional[str] = None) -> "ApplicationConfig":
        """
        Load all application configuration from YAML files.
        
        Priority:
        1. Explicit config_dir argument
        2. EXAMGPT_APPLICATION_CONFIG_DIR env var
        3. config/application/ (default)
        
        Raises ConfigValidationError with file and field context on failure.
        """
        config_dir = Path(
            config_dir
            or os.getenv("EXAMGPT_APPLICATION_CONFIG_DIR")
            or str(Path(__file__).parent.parent.parent / "config" / "application")
        )
        
        def load_yaml(filename: str) -> Dict:
            path = config_dir / filename
            if path.exists():
                try:
                    with open(path, "r") as f:
                        data = yaml.safe_load(f) or {}
                        if data is None:
                            return {}
                        return data
                except yaml.YAMLError as e:
                    raise ConfigValidationError(
                        f"{filename}: Invalid YAML syntax: {e}"
                    )
            return {}
        
        try:
            session_data = load_yaml("session.yaml")
            planner_data = load_yaml("planner.yaml")
            learning_data = load_yaml("learning.yaml")
            revision_data = load_yaml("revision.yaml")
            adaptive_data = load_yaml("adaptive.yaml")
            
            # Validate SessionConfig with context
            max_turns = session_data.get("max_conversation_turns", 50)
            _validate_positive_int(max_turns, "max_conversation_turns", "session.yaml")
            
            timeout = session_data.get("session_timeout_minutes", 120)
            _validate_positive_int(timeout, "session_timeout_minutes", "session.yaml")
            
            save_interval = session_data.get("auto_save_interval_seconds", 300)
            _validate_positive_int(save_interval, "auto_save_interval_seconds", "session.yaml")
            
            history_turns = session_data.get("max_history_turns", 20)
            _validate_positive_int(history_turns, "max_history_turns", "session.yaml")
            
            # Validate PlannerConfig with context
            daily_hours = planner_data.get("default_daily_hours", 2.0)
            if daily_hours <= 0:
                raise ConfigValidationError(
                    f"planner.yaml: default_daily_hours must be > 0, got {daily_hours}"
                )
            
            max_topics = planner_data.get("max_topics_per_day", 3)
            _validate_positive_int(max_topics, "max_topics_per_day", "planner.yaml")
            
            spacing_days = planner_data.get("revision_spacing_days", [1, 3, 7, 14, 30])
            if not spacing_days:
                raise ConfigValidationError("planner.yaml: revision_spacing_days cannot be empty")
            for i, day in enumerate(spacing_days):
                if day < 1:
                    raise ConfigValidationError(
                        f"planner.yaml: revision_spacing_days[{i}] must be >= 1, got {day}"
                    )
            
            weightage_w = planner_data.get("weightage_weight", 0.35)
            difficulty_w = planner_data.get("difficulty_weight", 0.20)
            proficiency_w = planner_data.get("proficiency_weight", 0.30)
            topic_size_w = planner_data.get("topic_size_weight", 0.10)
            urgency_w = planner_data.get("urgency_weight", 0.05)

            total = weightage_w + difficulty_w + proficiency_w + topic_size_w + urgency_w
            if not 0.99 <= total <= 1.01:
                raise ConfigValidationError(
                    f"planner.yaml: weights must sum to 1.0, got {total} "
                    f"(weightage={weightage_w}, difficulty={difficulty_w}, proficiency={proficiency_w}, "
                    f"topic_size={topic_size_w}, urgency={urgency_w})"
                )
            for name, val in [("weightage_weight", weightage_w),
                            ("difficulty_weight", difficulty_w),
                            ("proficiency_weight", proficiency_w),
                            ("topic_size_weight", topic_size_w),
                            ("urgency_weight", urgency_w)]:
                if val < 0:
                    raise ConfigValidationError(f"planner.yaml: {name} must be non-negative, got {val}")

            # Validate LearningConfig with context
            follow_ups = learning_data.get("max_follow_ups_per_concept", 10)
            _validate_positive_int(follow_ups, "max_follow_ups_per_concept", "learning.yaml")
            
            keywords = learning_data.get("confusion_keywords", [])
            if not all(isinstance(k, str) for k in keywords):
                raise ConfigValidationError(
                    "learning.yaml: all confusion_keywords must be strings"
                )
            
            # Validate RevisionConfig with context
            max_flashcards = revision_data.get("max_flashcards_per_pack", 20)
            _validate_positive_int(max_flashcards, "max_flashcards_per_pack", "revision.yaml")
            
            max_keywords = revision_data.get("max_keywords_per_pack", 30)
            _validate_positive_int(max_keywords, "max_keywords_per_pack", "revision.yaml")
            
            # Validate AdaptiveConfig with context
            for field_name, value in [
                ("mastery_threshold", adaptive_data.get("mastery_threshold", 0.80)),
                ("expert_threshold", adaptive_data.get("expert_threshold", 0.95)),
                ("intermediate_threshold", adaptive_data.get("intermediate_threshold", 0.60)),
                ("beginner_threshold", adaptive_data.get("beginner_threshold", 0.30)),
                ("revision_trigger_threshold", adaptive_data.get("revision_trigger_threshold", 0.60)),
                ("proficiency_decay_rate", adaptive_data.get("proficiency_decay_rate", 0.05)),
                ("weak_concept_threshold", adaptive_data.get("weak_concept_threshold", 0.40)),
            ]:
                _validate_float_range(value, field_name, "adaptive.yaml")

            expert_threshold = adaptive_data.get("expert_threshold", 0.95)
            mastery_threshold_val = adaptive_data.get("mastery_threshold", 0.80)
            intermediate_threshold = adaptive_data.get("intermediate_threshold", 0.60)
            beginner_threshold = adaptive_data.get("beginner_threshold", 0.30)
            if not (expert_threshold >= mastery_threshold_val >= intermediate_threshold >= beginner_threshold):
                raise ConfigValidationError(
                    "adaptive.yaml: thresholds must satisfy "
                    "expert_threshold >= mastery_threshold >= intermediate_threshold >= beginner_threshold, "
                    f"got {expert_threshold} >= {mastery_threshold_val} >= {intermediate_threshold} >= {beginner_threshold}"
                )

            min_questions = adaptive_data.get("min_quiz_questions", 5)
            _validate_positive_int(min_questions, "min_quiz_questions", "adaptive.yaml")
            
            max_questions = adaptive_data.get("max_quiz_questions", 15)
            _validate_positive_int(max_questions, "max_quiz_questions", "adaptive.yaml")
            
            if max_questions < min_questions:
                raise ConfigValidationError(
                    f"adaptive.yaml: max_quiz_questions ({max_questions}) must be "
                    f">= min_quiz_questions ({min_questions})"
                )
            
            multiplier = adaptive_data.get("spaced_repetition_multiplier", 2.0)
            if multiplier < 1.0:
                raise ConfigValidationError(
                    f"adaptive.yaml: spaced_repetition_multiplier must be >= 1.0, got {multiplier}"
                )
            
            max_interval = adaptive_data.get("max_revision_interval_days", 90)
            _validate_positive_int(max_interval, "max_revision_interval_days", "adaptive.yaml")
            
            return cls(
                config_version="1.0.0",
                session=SessionConfig(
                    max_conversation_turns=int(max_turns),
                    session_timeout_minutes=int(timeout),
                    auto_save_interval_seconds=int(save_interval),
                    persist_conversation_history=bool(session_data.get("persist_conversation_history", True)),
                    max_history_turns=int(history_turns),
                ),
                planner=PlannerConfig(
                    default_daily_hours=float(daily_hours),
                    max_topics_per_day=int(max_topics),
                    include_weekend_buffer=bool(planner_data.get("include_weekend_buffer", True)),
                    revision_spacing_days=list(spacing_days),
                    weightage_weight=float(weightage_w),
                    difficulty_weight=float(difficulty_w),
                    proficiency_weight=float(proficiency_w),
                    topic_size_weight=float(topic_size_w),
                    urgency_weight=float(urgency_w),
                ),
                learning=LearningConfig(
                    default_mode=LearningMode(learning_data.get("default_mode", "context_aware")),
                    max_follow_ups_per_concept=int(follow_ups),
                    suggest_related_concepts=bool(learning_data.get("suggest_related_concepts", True)),
                    auto_detect_confusion=bool(learning_data.get("auto_detect_confusion", True)),
                    confusion_keywords=list(keywords),
                ),
                revision=RevisionConfig(
                    default_pack_size=RevisionPackSize(revision_data.get("default_pack_size", "30min")),
                    max_flashcards_per_pack=int(max_flashcards),
                    max_keywords_per_pack=int(max_keywords),
                    include_exam_tips=bool(revision_data.get("include_exam_tips", True)),
                    prioritize_weak_topics=bool(revision_data.get("prioritize_weak_topics", True)),
                ),
                adaptive=AdaptiveConfig(
                    mastery_threshold=float(adaptive_data.get("mastery_threshold", 0.80)),
                    expert_threshold=float(expert_threshold),
                    intermediate_threshold=float(intermediate_threshold),
                    beginner_threshold=float(beginner_threshold),
                    revision_trigger_threshold=float(adaptive_data.get("revision_trigger_threshold", 0.60)),
                    min_quiz_questions=int(min_questions),
                    max_quiz_questions=int(max_questions),
                    proficiency_decay_rate=float(adaptive_data.get("proficiency_decay_rate", 0.05)),
                    spaced_repetition_multiplier=float(multiplier),
                    max_revision_interval_days=int(max_interval),
                    weak_concept_threshold=float(adaptive_data.get("weak_concept_threshold", 0.40)),
                ),
            )
        except ConfigValidationError:
            raise
        except ValueError as e:
            raise ConfigValidationError(f"Invalid configuration value: {e}")
        except Exception as e:
            raise ConfigValidationError(f"Failed to load configuration: {e}")