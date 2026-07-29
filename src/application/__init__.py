"""
ExamGPT Application Layer
Orchestrates educational workflows on top of retrieval and generation.

Models may contain:
- Validation (__post_init__)
- Serialization (to_dict, from_dict)
- Derived properties (computed from state)

Models do NOT contain:
- Business logic that orchestrates workflows
- External dependencies (database, API calls)
- Complex transformations beyond serialization

Modules (to be implemented):
    session_manager.py    — Student state, topic mastery, conversation history
    planner_controller.py — Study plan generation + scheduling
    learning_controller.py — Concept learning loop + dual-mode
    revision_controller.py — Notes, flashcards, time-based packs
    progress_service.py   — Tracking, analytics, pace estimation
    adaptive_engine.py    — Mastery scoring, weak concept detection, recommendations
    persistence.py        — Database abstraction implementations

Architecture:
    Controllers → RetrievalOrchestrator + GenerationOrchestrator
    Controllers do NOT depend on each other
    SessionManager is the single source of truth for student state
"""

__version__ = "1.0.0"

from src.application.config import (
    ProficiencyLevel,
    TopicStatus,
    SessionType,
    RevisionPackSize,
    LearningMode,
    TopicMastery,
    PlanTopic,
    StudyPlan,
    LearningSession,
    RevisionPack,
    StudentStats,
    StudentProfile,
    SessionConfig,
    PlannerConfig,
    LearningConfig,
    RevisionConfig,
    AdaptiveConfig,
    ApplicationConfig,
)

from src.application.exceptions import (
    ApplicationError,
    ConfigValidationError,
    ConfigLoadError,
    ProfileError,
    ProfileNotFoundError,
    ProfileValidationError,
    ProfileSaveError,
    ProfileLoadError,
    SessionError,
    SessionNotFoundError,
    SessionExpiredError,
    SessionAlreadyActiveError,
    SessionSaveError,
    PlanGenerationError,
    PlanNotFoundError,
    RevisionGenerationError,
    RevisionNotFoundError,
    PersistenceError,
    PersistenceConnectionError,
    PersistenceTransactionError,
)

from src.application.interfaces import (
    ProfileRepository,
    SessionRepository,
    StudyPlanRepository,
    RevisionRepository,
    TransactionAware,
    SearchableProfileRepository,
    ConnectionAware,
    PersistenceProvider,
)

__all__ = [
    # Enums
    "ProficiencyLevel",
    "TopicStatus",
    "SessionType",
    "RevisionPackSize",
    "LearningMode",
    
    # Data Models
    "TopicMastery",
    "PlanTopic",
    "StudyPlan",
    "LearningSession",
    "RevisionPack",
    "StudentStats",
    "StudentProfile",
    
    # Configuration
    "SessionConfig",
    "PlannerConfig",
    "LearningConfig",
    "RevisionConfig",
    "AdaptiveConfig",
    "ApplicationConfig",
    
    # Exceptions
    "ApplicationError",
    "ConfigValidationError",
    "ConfigLoadError",
    "ProfileError",
    "ProfileNotFoundError",
    "ProfileValidationError",
    "ProfileSaveError",
    "ProfileLoadError",
    "SessionError",
    "SessionNotFoundError",
    "SessionExpiredError",
    "SessionAlreadyActiveError",
    "SessionSaveError",
    "PlanGenerationError",
    "PlanNotFoundError",
    "RevisionGenerationError",
    "RevisionNotFoundError",
    "PersistenceError",
    "PersistenceConnectionError",
    "PersistenceTransactionError",
    
    # Interfaces
    "ProfileRepository",
    "SessionRepository",
    "StudyPlanRepository",
    "RevisionRepository",
    "TransactionAware",
    "SearchableProfileRepository",
    "ConnectionAware",
    "PersistenceProvider",
]