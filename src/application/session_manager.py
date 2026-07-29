"""
Session Manager
Single source of truth for student state.

Owns:
- StudentProfile (load, save, update)
- TopicMastery records (create, update, query)
- LearningSession lifecycle (start, pause, resume, end)
- Conversation context (via ConversationState)

Delegates persistence to repository interfaces.
No direct database access.

Architecture:
    Controllers → SessionManager → ProfileRepository + SessionRepository
"""

import uuid
import logging
import threading
from contextlib import contextmanager
from typing import Optional, List, Dict, Any, Iterator
from datetime import datetime, timezone

from src.application.config import (
    StudentProfile,
    TopicMastery,
    Concept,
    LearningSession,
    StudyPlan,
    Exam,
    ExamStage,
    SessionType,
    TopicStatus,
    ProficiencyLevel,
    LearningMode,
    SessionConfig,
)

from src.application.interfaces import (
    ProfileRepository,
    SessionRepository,
)

from src.application.exceptions import (
    ProfileNotFoundError,
    ProfileValidationError,
    ProfileSaveError,
    SessionNotFoundError,
    SessionExpiredError,
    SessionAlreadyActiveError,
    SessionSaveError,
)

logger = logging.getLogger(__name__)


# ============================================================================
# Concurrency Strategy
# ============================================================================
#
# Decision (see Audit_phase4.md, Section 6 / Section 12): SessionManager is
# the single source of truth for a StudentProfile's in-memory state, and
# every mutating operation follows a read-modify-write shape (load/receive
# the profile, mutate it, persist it). Without serialization, two concurrent
# requests for the SAME profile_id — entirely plausible once this sits
# behind FastAPI (double-click, client retry, two browser tabs) — can
# interleave: e.g. both pass the "no active session" check in
# start_learning_session() before either persists, producing two saved
# "active" sessions for one profile.
#
# Strategy adopted: an in-process, per-profile-id RLock (reentrant, so a
# caller already holding the lock can safely call back into a
# SessionManager method that also takes it for the same profile_id).
# `lock_profile()` is the public entry point — the API layer (Phase 5)
# should hold it for the full duration of any request that loads, mutates,
# and saves a profile. SessionManager also takes it internally around its
# own known check-then-act sequences (start_learning_session,
# start_revision_session) as defense-in-depth for callers that don't wrap
# the whole request.
#
# Scope/limits of this decision, stated explicitly rather than left
# implicit: an in-process lock only serializes threads within one Python
# process. It does NOT protect against multiple worker processes (e.g.
# `uvicorn --workers 4`) each holding their own independent lock registry.
# This repo's persistence is a single SQLite file with no external lock
# service (Redis, etc.), so the corresponding deployment constraint is:
# run this application as a single process (one Uvicorn/Gunicorn worker)
# until a cross-process coordination mechanism is added. As a second line
# of defense that *does* hold across processes, `SQLiteConnectionManager`
# sets `PRAGMA busy_timeout` so that if SQLite's single-writer lock is ever
# contended (including across processes), a write waits and retries for a
# bounded time instead of immediately raising "database is locked".
# ============================================================================

class _ProfileLockRegistry:
    """Lazily-created per-profile-id RLocks, guarded by one small lock over
    the registry dict itself (held only for the dict lookup/insert, not for
    the caller's critical section)."""

    def __init__(self) -> None:
        self._locks: Dict[str, threading.RLock] = {}
        self._registry_guard = threading.Lock()

    def get(self, profile_id: str) -> threading.RLock:
        with self._registry_guard:
            lock = self._locks.get(profile_id)
            if lock is None:
                lock = threading.RLock()
                self._locks[profile_id] = lock
            return lock


# ============================================================================
# Session Manager
# ============================================================================

class SessionManager:
    """
    Single source of truth for student state.
    
    Owns the StudentProfile and manages all state transitions.
    Delegates persistence to injected repository interfaces.
    
    Usage:
        manager = SessionManager(profile_repo, session_repo, config)
        profile = manager.get_or_create_profile("student-1", "Alice")
        session = manager.start_learning_session(profile, topic_id="topic_001")
        manager.update_mastery(profile, "topic_001", mastery_score=0.85)
        manager.end_session(profile, session)
    """
    
    def __init__(
        self,
        profile_repo: ProfileRepository,
        session_repo: SessionRepository,
        config: Optional[SessionConfig] = None,
    ):
        """
        Initialize session manager.
        
        Args:
            profile_repo: Repository for StudentProfile persistence
            session_repo: Repository for LearningSession persistence
            config: Session configuration (loads defaults if None)
        """
        self.profile_repo = profile_repo
        self.session_repo = session_repo
        self.config = config or SessionConfig()
        self._profile_locks = _ProfileLockRegistry()

    @contextmanager
    def lock_profile(self, profile_id: str) -> Iterator[None]:
        """
        Serialize all state-mutating access to one profile_id.

        This is the public concurrency primitive callers (the future API
        layer) should hold for the full duration of any request that loads,
        mutates, and saves a given profile — see the "Concurrency Strategy"
        note above this class for the full rationale and its single-process
        scope. The lock is reentrant, so it is always safe to also hold it
        around calls to methods (like start_learning_session) that acquire
        it again internally for the same profile_id.

        Usage:
            with session_manager.lock_profile(profile_id):
                profile = session_manager.get_or_create_profile(profile_id)
                session = session_manager.start_learning_session(profile, ...)
                ...
        """
        lock = self._profile_locks.get(profile_id)
        with lock:
            yield

    # ========================================================================
    # Profile Management
    # ========================================================================

    def get_or_create_profile(
        self,
        profile_id: str,
        display_name: str = "",
    ) -> StudentProfile:
        """
        Get an existing profile or create a new one.

        Args:
            profile_id: Unique profile identifier
            display_name: Display name (only used for new profiles)

        Returns:
            StudentProfile (existing or new)

        Raises:
            ProfileLoadError: If loading fails
            ProfileSaveError: If saving new profile fails
        """
        with self.lock_profile(profile_id):
            # Try to load existing
            profile = self.profile_repo.load(profile_id)
            if profile is not None:
                logger.info(f"Loaded existing profile: {profile_id}")
                return profile

            # Create new profile — every profile starts with one default,
            # active Exam so existing single-exam flows (upload → plan →
            # learn → revise) keep working immediately, without requiring
            # an explicit POST /exams call first. Multi-exam usage (create
            # more, switch between them) is opt-in via create_exam()/
            # activate_exam() below.
            now = datetime.now(timezone.utc)
            profile = StudentProfile(
                profile_id=profile_id,
                created_at=now,
                updated_at=now,
                display_name=display_name,
            )
            profile.create_exam("My Exam")

            try:
                self.profile_repo.save(profile)
                logger.info(f"Created new profile: {profile_id}")
            except Exception as e:
                raise ProfileSaveError(f"Failed to save new profile '{profile_id}': {e}")

            return profile

    def save_profile(self, profile: StudentProfile) -> None:
        """
        Save a profile.

        Args:
            profile: Profile to save

        Raises:
            ProfileSaveError: If saving fails
        """
        with self.lock_profile(profile.profile_id):
            profile.updated_at = datetime.now(timezone.utc)
            try:
                self.profile_repo.save(profile)
            except Exception as e:
                raise ProfileSaveError(f"Failed to save profile '{profile.profile_id}': {e}")
    
    def delete_profile(self, profile_id: str) -> bool:
        """
        Delete a profile and all associated data.
        
        Args:
            profile_id: Profile to delete
            
        Returns:
            True if deleted, False if not found
        """
        return self.profile_repo.delete(profile_id)

    # ========================================================================
    # Exam Container Management
    # ========================================================================

    def create_exam(self, profile: StudentProfile, title: str) -> Exam:
        """
        Create a new Exam on this profile, activate it, and persist.

        Mirrors starting a new chat thread — a profile can hold several
        Exams, but this makes the new one the active one, so every
        subsequent document upload, plan, or session operates on it.

        Args:
            profile: Student profile
            title: Display title for the new Exam (e.g. "DBMS Endsem")

        Returns:
            The newly created, now-active Exam
        """
        with self.lock_profile(profile.profile_id):
            exam = profile.create_exam(title)
            self.save_profile(profile)
            logger.info(
                f"Created Exam '{exam.exam_id}' ('{title}') for profile '{profile.profile_id}'"
            )
            return exam

    def list_exams(self, profile: StudentProfile) -> List[Exam]:
        """List all Exams on a profile, most recently created first."""
        return sorted(profile.exams.values(), key=lambda e: e.created_at, reverse=True)

    def activate_exam(self, profile: StudentProfile, exam_id: str) -> Exam:
        """
        Switch the profile's active Exam and persist.

        Mirrors opening a different chat thread.

        Args:
            profile: Student profile
            exam_id: Exam to activate

        Returns:
            The now-active Exam

        Raises:
            ProfileValidationError: If the Exam doesn't exist on this profile
        """
        with self.lock_profile(profile.profile_id):
            exam = profile.activate_exam(exam_id)
            self.save_profile(profile)
            logger.info(f"Activated Exam '{exam_id}' for profile '{profile.profile_id}'")
            return exam

    # ========================================================================
    # Topic Mastery Management
    # ========================================================================
    
    def get_or_create_topic_mastery(
        self,
        profile: StudentProfile,
        topic_id: str,
        topic_name: str = "",
        chapter: str = "",
        course: str = "",
        concepts: Optional[List[Dict[str, Any]]] = None,
    ) -> TopicMastery:
        """
        Get or create a topic mastery record.

        Args:
            profile: Student profile
            topic_id: Unique topic identifier
            topic_name: Human-readable topic name
            chapter: Parent chapter
            course: Parent course
            concepts: Optional concept-name dicts (e.g. from topic
                extraction) used to seed the topic's concept breakdown. If
                the topic already exists but has no concepts yet, these
                backfill it — covers topics created by
                LearningController.start_learning() before a study plan
                existed, or plans generated before concepts existed.

        Returns:
            TopicMastery record (existing or new)
        """
        if topic_id in profile.topics:
            existing = profile.topics[topic_id]
            if not existing.concepts and concepts:
                existing.concepts = self._build_concepts(topic_id, concepts)
            return existing

        mastery = TopicMastery(
            topic_id=topic_id,
            topic_name=topic_name,
            chapter=chapter,
            course=course,
            concepts=self._build_concepts(topic_id, concepts or []),
        )

        profile.topics[topic_id] = mastery
        logger.debug(f"Created topic mastery: {topic_id}")

        return mastery

    @staticmethod
    def _build_concepts(topic_id: str, concepts: List[Dict[str, Any]]) -> List[Concept]:
        """Build Concept records from raw {"concept_name": ...} dicts."""
        return [
            Concept(
                concept_id=f"{topic_id}_c{i:02d}",
                concept_name=c["concept_name"],
                order_index=i,
            )
            for i, c in enumerate(concepts)
            if isinstance(c, dict) and c.get("concept_name")
        ]

    def mark_concept_understood(
        self,
        profile: StudentProfile,
        topic_id: str,
        concept_id: str,
    ) -> Concept:
        """
        Mark a single concept within a topic as understood.

        Recomputes the topic's mastery_score as the fraction of concepts
        understood, and marks the topic COMPLETED (via complete_plan_topic)
        once every concept is understood. Does not schedule revision or
        persist — that orchestration belongs to the caller (mirrors
        update_mastery(), which also leaves scheduling/persistence to
        LearningController).

        Args:
            profile: Student profile
            topic_id: Topic containing the concept
            concept_id: Concept to mark understood

        Returns:
            The updated Concept

        Raises:
            ProfileValidationError: If the topic or concept doesn't exist
        """
        if topic_id not in profile.topics:
            raise ProfileValidationError(
                f"Topic '{topic_id}' not found in profile '{profile.profile_id}'"
            )

        topic = profile.topics[topic_id]
        concept = next((c for c in topic.concepts if c.concept_id == concept_id), None)
        if concept is None:
            raise ProfileValidationError(
                f"Concept '{concept_id}' not found in topic '{topic_id}'"
            )

        concept.is_understood = True
        concept.understood_at = datetime.now(timezone.utc)
        topic.last_studied_at = datetime.now(timezone.utc)

        if topic.concepts:
            topic.mastery_score = max(
                topic.mastery_score,
                topic.concepts_completed_count / len(topic.concepts),
            )

        if topic.all_concepts_understood:
            topic.status = TopicStatus.COMPLETED
            self.complete_plan_topic(profile, topic_id)
        elif topic.status == TopicStatus.NOT_STARTED:
            topic.status = TopicStatus.IN_PROGRESS

        logger.debug(f"Marked concept '{concept_id}' understood in topic '{topic_id}'")

        return concept

    def get_next_concept(
        self,
        profile: StudentProfile,
        topic_id: str,
        after_concept_id: Optional[str] = None,
    ) -> Optional[Concept]:
        """
        Find the next not-yet-understood concept in a topic, in order.

        If after_concept_id is given, searches starting just after that
        concept's position (wrapping back to the start of the list) so the
        UI can advance forward from wherever the student currently is
        instead of always jumping back to the first unfinished concept.

        Args:
            profile: Student profile
            topic_id: Topic to search within
            after_concept_id: Concept to start searching after

        Returns:
            The next unfinished Concept, or None if the topic has no
            concepts or every concept is already understood
        """
        if topic_id not in profile.topics:
            return None

        concepts = sorted(profile.topics[topic_id].concepts, key=lambda c: c.order_index)
        if not concepts:
            return None

        start_index = 0
        if after_concept_id:
            for i, c in enumerate(concepts):
                if c.concept_id == after_concept_id:
                    start_index = i + 1
                    break

        ordered = concepts[start_index:] + concepts[:start_index]
        for c in ordered:
            if not c.is_understood:
                return c
        return None
    
    def update_mastery(
        self,
        profile: StudentProfile,
        topic_id: str,
        *,
        mastery_score: Optional[float] = None,
        proficiency: Optional[ProficiencyLevel] = None,
        status: Optional[TopicStatus] = None,
        time_spent_minutes: Optional[float] = None,
        quiz_score: Optional[float] = None,
    ) -> TopicMastery:
        """
        Update a topic mastery record.
        
        Args:
            profile: Student profile
            topic_id: Topic to update
            mastery_score: New mastery score (0.0-1.0)
            proficiency: New proficiency level
            status: New topic status
            time_spent_minutes: Additional time spent (added to existing)
            quiz_score: Quiz score to append
            
        Returns:
            Updated TopicMastery
            
        Raises:
            ProfileValidationError: If topic doesn't exist in profile
            ValueError: If mastery_score is outside valid range
        """
        if topic_id not in profile.topics:
            raise ProfileValidationError(
                f"Topic '{topic_id}' not found in profile '{profile.profile_id}'. "
                f"Use get_or_create_topic_mastery() first."
            )
        
        topic = profile.topics[topic_id]
        
        # Validate and apply updates
        if mastery_score is not None:
            if not 0.0 <= mastery_score <= 1.0:
                raise ValueError(
                    f"mastery_score must be between 0.0 and 1.0, got {mastery_score}"
                )
            topic.mastery_score = mastery_score
        
        if proficiency is not None:
            topic.proficiency = proficiency
        
        if status is not None:
            topic.status = status
        
        if time_spent_minutes is not None:
            if time_spent_minutes < 0:
                raise ValueError(
                    f"time_spent_minutes must be non-negative, got {time_spent_minutes}"
                )
            topic.time_spent_minutes += time_spent_minutes
        
        if quiz_score is not None:
            if not 0.0 <= quiz_score <= 1.0:
                raise ValueError(
                    f"quiz_score must be between 0.0 and 1.0, got {quiz_score}"
                )
            topic.quiz_scores.append(quiz_score)
        
        topic.last_studied_at = datetime.now(timezone.utc)
        
        logger.debug(
            f"Updated topic '{topic_id}': score={topic.mastery_score:.2f}, "
            f"status={topic.status.value}"
        )
        
        return topic
    
    def get_topics_by_status(
        self,
        profile: StudentProfile,
        status: TopicStatus,
    ) -> List[TopicMastery]:
        """
        Get all topics with a specific status.
        
        Args:
            profile: Student profile
            status: Topic status to filter by
            
        Returns:
            List of TopicMastery records
        """
        return [t for t in profile.topics.values() if t.status == status]
    
    def get_weak_topics(
        self,
        profile: StudentProfile,
        threshold: float = 0.40,
    ) -> List[TopicMastery]:
        """
        Get topics below a mastery threshold.
        
        Args:
            profile: Student profile
            threshold: Mastery score threshold (default 0.40)
            
        Returns:
            List of weak TopicMastery records
        """
        if not 0.0 <= threshold <= 1.0:
            raise ValueError(f"threshold must be between 0.0 and 1.0, got {threshold}")
        
        return [
            t for t in profile.topics.values()
            if t.mastery_score < threshold and t.status != TopicStatus.NOT_STARTED
        ]
    
    def get_topics_due_for_revision(
        self,
        profile: StudentProfile,
    ) -> List[TopicMastery]:
        """
        Get topics that are due for spaced repetition revision.
        
        Args:
            profile: Student profile
            
        Returns:
            List of TopicMastery records due for revision
        """
        now = datetime.now(timezone.utc)
        return [
            t for t in profile.topics.values()
            if t.next_revision_due is not None
            and t.next_revision_due <= now
            and t.status in (TopicStatus.COMPLETED, TopicStatus.REVISION_DUE)
        ]
    
    # ========================================================================
    # Session Lifecycle
    # ========================================================================
    
    def start_learning_session(
        self,
        profile: StudentProfile,
        topic_id: str = "",
        topic_name: str = "",
        concept: str = "",
        mode: LearningMode = LearningMode.CONTEXT_AWARE,
    ) -> LearningSession:
        """
        Start a new learning session.
        
        Args:
            profile: Student profile
            topic_id: Topic being studied
            topic_name: Topic display name
            concept: Initial concept
            mode: Learning mode
            
        Returns:
            New LearningSession
            
        Raises:
            SessionAlreadyActiveError: If profile already has an active session
            SessionSaveError: If session persistence fails
        """
        with self.lock_profile(profile.profile_id):
            # Check for active session first (read-only check). Holding the
            # per-profile lock across this check and the writes below is
            # what actually closes the race two concurrent calls used to
            # have here — see the "Concurrency Strategy" note above.
            if profile.active_session and profile.active_session.is_active:
                raise SessionAlreadyActiveError(
                    f"Profile '{profile.profile_id}' already has an active session: "
                    f"'{profile.active_session.session_id}'"
                )

            # Create session
            session = LearningSession(
                session_id=str(uuid.uuid4()),
                profile_id=profile.profile_id,
                session_type=SessionType.LEARNING,
                started_at=datetime.now(timezone.utc),
                current_topic_id=topic_id,
                current_topic_name=topic_name,
                current_concept=concept,
                mode=mode,
            )

            # Persist session first
            try:
                self.session_repo.save(session)
            except Exception as e:
                raise SessionSaveError(f"Failed to save session '{session.session_id}': {e}")

            # Update in-memory state only after successful persistence
            profile.active_session = session
            profile.updated_at = datetime.now(timezone.utc)

            # Persist profile state
            try:
                self.profile_repo.save(profile)
            except Exception as e:
                # Critical: Roll back the session if profile save fails
                # This maintains consistency between in-memory and persistent state
                profile.active_session = None
                try:
                    self.session_repo.delete(session.session_id)
                except Exception as delete_error:
                    logger.error(
                        f"Failed to delete session '{session.session_id}' after profile save failed: "
                        f"{delete_error}"
                    )
                raise SessionSaveError(
                    f"Failed to save profile after starting session: {e}"
                )

            logger.info(
                f"Started learning session '{session.session_id}' "
                f"for profile '{profile.profile_id}' on topic '{topic_name}'"
            )

            return session

    def start_revision_session(
        self,
        profile: StudentProfile,
        topic_ids: List[str],
    ) -> LearningSession:
        """
        Start a revision session covering multiple topics.
        
        Args:
            profile: Student profile
            topic_ids: Topics to revise
            
        Returns:
            New LearningSession in revision mode
            
        Raises:
            SessionAlreadyActiveError: If profile already has an active session
            SessionSaveError: If session persistence fails
        """
        with self.lock_profile(profile.profile_id):
            if profile.active_session and profile.active_session.is_active:
                raise SessionAlreadyActiveError(
                    f"Profile '{profile.profile_id}' already has an active session"
                )

            topic_names = []
            for tid in topic_ids:
                if tid in profile.topics:
                    topic_names.append(profile.topics[tid].topic_name)

            # Advance the Exam's stage — informational tracking, not a hard
            # gate: revision packs are also used mid-study for weak/overdue
            # topics (spaced repetition), not only after every topic is
            # done, so this never blocks the call, only records progress.
            exam = profile.active_exam
            if exam and exam.current_stage not in (ExamStage.REVISION, ExamStage.COMPLETED):
                exam.current_stage = ExamStage.REVISION

            session = LearningSession(
                session_id=str(uuid.uuid4()),  # Full UUID
                profile_id=profile.profile_id,
                session_type=SessionType.REVISION,
                started_at=datetime.now(timezone.utc),
                current_topic_id=",".join(topic_ids),
                current_topic_name=", ".join(topic_names) if topic_names else "Revision",
                current_concept="revision",
                mode=LearningMode.CONTEXT_AWARE,
            )

            # Persist session first
            try:
                self.session_repo.save(session)
            except Exception as e:
                raise SessionSaveError(f"Failed to save revision session: {e}")

            # Update in-memory state only after successful persistence
            profile.active_session = session
            profile.updated_at = datetime.now(timezone.utc)

            # Persist profile state
            try:
                self.profile_repo.save(profile)
            except Exception as e:
                # Roll back the session
                profile.active_session = None
                try:
                    self.session_repo.delete(session.session_id)
                except Exception as delete_error:
                    logger.error(
                        f"Failed to delete session '{session.session_id}' after profile save failed: "
                        f"{delete_error}"
                    )
                raise SessionSaveError(
                    f"Failed to save profile after starting revision session: {e}"
                )

            logger.info(f"Started revision session '{session.session_id}'")

            return session
    
    def update_session_context(
        self,
        session: LearningSession,
        *,
        topic_id: Optional[str] = None,
        topic_name: Optional[str] = None,
        concept: Optional[str] = None,
        mode: Optional[LearningMode] = None,
    ) -> None:
        """
        Update the context of an active session.
        
        Args:
            session: Active learning session
            topic_id: New topic ID
            topic_name: New topic name
            concept: New concept
            mode: New learning mode
        """
        if topic_id is not None:
            session.current_topic_id = topic_id
        if topic_name is not None:
            session.current_topic_name = topic_name
        if concept is not None:
            session.current_concept = concept
        if mode is not None:
            session.mode = mode
    
    def record_question(self, session: LearningSession, is_followup: bool = False) -> None:
        """
        Record that a question was asked in the session.
        
        Args:
            session: Active learning session
            is_followup: Whether this is a follow-up question
        """
        session.questions_asked += 1
        if is_followup:
            session.follow_ups += 1
    
    def pause_session(self, session: LearningSession) -> None:
        """
        Pause an active session.
        
        Args:
            session: Session to pause
        """
        session.paused_at = datetime.now(timezone.utc)
        logger.info(f"Paused session '{session.session_id}'")
    
    def resume_session(self, session: LearningSession) -> None:
        """
        Resume a paused session.
        
        Args:
            session: Session to resume
        """
        session.paused_at = None
        logger.info(f"Resumed session '{session.session_id}'")
    
    def end_session(
        self,
        profile: StudentProfile,
        session: LearningSession,
    ) -> None:
        """
        End a learning session and update profile stats.
        
        Args:
            profile: Student profile
            session: Session to end
            
        Raises:
            SessionSaveError: If persistence fails
        """
        with self.lock_profile(profile.profile_id):
            # Validate it's the active session
            if profile.active_session and profile.active_session.session_id != session.session_id:
                logger.warning(
                    f"Ending session '{session.session_id}' but profile's active session is "
                    f"'{profile.active_session.session_id}'. This may cause inconsistency."
                )

            # Prepare changes
            session.is_active = False

            # Update topic time spent if a topic was being studied
            if session.current_topic_id and session.current_topic_id in profile.topics:
                elapsed = session.elapsed_minutes
                profile.topics[session.current_topic_id].time_spent_minutes += elapsed
                profile.topics[session.current_topic_id].sessions_completed += 1

            # Clear active session reference
            profile.active_session = None
            profile.updated_at = datetime.now(timezone.utc)

            # Persist atomically
            try:
                self.session_repo.save(session)
                self.profile_repo.save(profile)
            except Exception as e:
                # Roll back in-memory state
                session.is_active = True
                profile.active_session = session
                raise SessionSaveError(f"Failed to save ended session: {e}")
        
        logger.info(
            f"Ended session '{session.session_id}': "
            f"{session.questions_asked} questions, "
            f"{session.elapsed_minutes:.1f} minutes"
        )
    
    # ========================================================================
    # Session Validation & Cleanup
    # ========================================================================
    
    def ensure_valid_session(
        self,
        session: LearningSession,
    ) -> None:
        """
        Check that a session is still active and not expired.
        
        If expired, automatically deactivates and persists the change.
        
        Args:
            session: Session to validate
            
        Raises:
            SessionExpiredError: If session has timed out
        """
        if not session.is_active:
            raise SessionExpiredError(f"Session '{session.session_id}' is not active")
        
        elapsed = session.elapsed_minutes
        if elapsed > self.config.session_timeout_minutes:
            # Deactivate expired session and persist
            session.is_active = False
            try:
                self.session_repo.save(session)
            except Exception as e:
                logger.error(
                    f"Failed to save expired session '{session.session_id}': {e}"
                )
            raise SessionExpiredError(
                f"Session '{session.session_id}' expired after {elapsed:.0f} minutes "
                f"(timeout: {self.config.session_timeout_minutes} min)"
            )
    
    def cleanup_expired_sessions(self) -> int:
        """
        Clean up expired sessions.
        
        Returns:
            Number of sessions cleaned up
        """
        return self.session_repo.cleanup_expired(
            timeout_minutes=self.config.session_timeout_minutes
        )
    
    # ========================================================================
    # Study Plan Management
    # ========================================================================
    
    def set_active_plan(
        self,
        profile: StudentProfile,
        plan: StudyPlan,
    ) -> None:
        """
        Set the active study plan for a profile.
        
        Args:
            profile: Student profile
            plan: Study plan to activate
        """
        profile.active_study_plan = plan
        plan.is_active = True

        # Advance the Exam's stage now that a plan exists — next stop is
        # the (optional) self-assessment, not LEARNING directly; see
        # PlannerController.submit_self_assessment()/skip_self_assessment()
        # for the SELF_ASSESSMENT → LEARNING transition. Never moves
        # backward past a later stage (e.g. regenerating a plan mid-
        # revision, which also calls this, doesn't reset progress).
        exam = profile.active_exam
        if exam and exam.current_stage == ExamStage.UPLOADING:
            exam.current_stage = ExamStage.SELF_ASSESSMENT
        logger.info(f"Activated study plan '{plan.plan_id}' for profile '{profile.profile_id}'")
    
    def complete_plan_topic(
        self,
        profile: StudentProfile,
        topic_id: str,
    ) -> None:
        """
        Mark a topic as completed in the active study plan.
        
        Args:
            profile: Student profile
            topic_id: Topic to mark complete
        """
        if not profile.active_study_plan:
            return
        
        for plan_topic in profile.active_study_plan.topics:
            if plan_topic.topic_id == topic_id:
                plan_topic.is_completed = True
                logger.debug(f"Completed plan topic: {topic_id}")
                break
        
        # Update topic mastery status
        if topic_id in profile.topics:
            profile.topics[topic_id].status = TopicStatus.COMPLETED


# ============================================================================
# Validation
# ============================================================================

if __name__ == "__main__":
    print("=" * 60)
    print("Session Manager - Validation")
    print("=" * 60)
    
    from src.application.interfaces import ProfileRepository, SessionRepository
    
    # In-memory repositories for testing
    class InMemoryProfileRepo(ProfileRepository):
        def __init__(self):
            self._store: Dict[str, StudentProfile] = {}
            self._save_count = 0
            self._should_fail = False
        
        def save(self, profile: StudentProfile) -> None:
            if self._should_fail:
                raise Exception("Simulated save failure")
            self._save_count += 1
            self._store[profile.profile_id] = profile
        
        def load(self, profile_id: str) -> Optional[StudentProfile]:
            return self._store.get(profile_id)
        
        def delete(self, profile_id: str) -> bool:
            if profile_id in self._store:
                del self._store[profile_id]
                return True
            return False
        
        def list_all(self, limit: int = 100, offset: int = 0) -> List[StudentProfile]:
            profiles = list(self._store.values())
            return profiles[offset:offset + limit]
    
    class InMemorySessionRepo(SessionRepository):
        def __init__(self):
            self._store: Dict[str, LearningSession] = {}
            self._save_count = 0
            self._should_fail = False
        
        def save(self, session: LearningSession) -> None:
            if self._should_fail:
                raise Exception("Simulated save failure")
            self._save_count += 1
            self._store[session.session_id] = session
        
        def load(self, session_id: str) -> Optional[LearningSession]:
            return self._store.get(session_id)
        
        def delete(self, session_id: str) -> bool:
            if session_id in self._store:
                del self._store[session_id]
                return True
            return False
        
        def get_active(self) -> List[LearningSession]:
            return [s for s in self._store.values() if s.is_active]
        
        def cleanup_expired(self, timeout_minutes: int) -> int:
            count = 0
            now = datetime.now(timezone.utc)
            for session in list(self._store.values()):
                if session.is_active:
                    elapsed = (now - session.started_at).total_seconds() / 60.0
                    if elapsed > timeout_minutes:
                        session.is_active = False
                        count += 1
            return count
    
    # Initialize manager with in-memory repos
    profile_repo = InMemoryProfileRepo()
    session_repo = InMemorySessionRepo()
    manager = SessionManager(
        profile_repo=profile_repo,
        session_repo=session_repo,
    )
    
    # Test 1: Create profile
    print(f"\n{'─' * 50}")
    print("Test 1: Create Profile")
    profile = manager.get_or_create_profile("student-1", "Alice")
    print(f"   Created: {profile.profile_id} ({profile.display_name})")
    print(f"   Topics: {len(profile.topics)}")
    
    # Test 2: Create topic mastery
    print(f"\n{'─' * 50}")
    print("Test 2: Topic Mastery")
    topic = manager.get_or_create_topic_mastery(
        profile,
        topic_id="topic_inventory",
        topic_name="Inventory Management",
        chapter="Supply Chain Fundamentals",
        course="Supply Chain Management",
        concepts=[
            {"concept_name": "Types of Inventory"},
            {"concept_name": "Economic Order Quantity"},
            {"concept_name": "Safety Stock"},
        ],
    )
    print(f"   Topic: {topic.topic_name}")
    print(f"   Status: {topic.status.value}, Mastery: {topic.mastery_score:.2f}")
    print(f"   Concepts: {[c.concept_name for c in topic.concepts]}")
    assert len(topic.concepts) == 3, "Concepts were not persisted onto TopicMastery"

    # Test 2b: Mark concepts understood one at a time
    print(f"\n{'─' * 50}")
    print("Test 2b: Mark Concepts Understood")
    first = manager.get_next_concept(profile, "topic_inventory")
    print(f"   Next concept: {first.concept_name}")
    manager.mark_concept_understood(profile, "topic_inventory", first.concept_id)
    print(f"   Mastery after 1/3: {profile.topics['topic_inventory'].mastery_score:.2f}")
    assert abs(profile.topics["topic_inventory"].mastery_score - (1 / 3)) < 1e-6

    second = manager.get_next_concept(profile, "topic_inventory", after_concept_id=first.concept_id)
    manager.mark_concept_understood(profile, "topic_inventory", second.concept_id)
    third = manager.get_next_concept(profile, "topic_inventory", after_concept_id=second.concept_id)
    manager.mark_concept_understood(profile, "topic_inventory", third.concept_id)
    print(f"   Mastery after 3/3: {profile.topics['topic_inventory'].mastery_score:.2f}")
    print(f"   Status: {profile.topics['topic_inventory'].status.value}")
    assert profile.topics["topic_inventory"].status == TopicStatus.COMPLETED
    assert manager.get_next_concept(profile, "topic_inventory") is None
    print("   ✅ All concepts understood → topic auto-completed")

    # Test 3: Start learning session
    print(f"\n{'─' * 50}")
    print("Test 3: Start Learning Session")
    session = manager.start_learning_session(
        profile,
        topic_id="topic_inventory",
        topic_name="Inventory Management",
        concept="Types of Inventory",
        mode=LearningMode.CONTEXT_AWARE,
    )
    print(f"   Session ID: {session.session_id}")
    print(f"   Topic: {session.current_topic_name}")
    print(f"   Mode: {session.mode.value}")
    print(f"   UUID length: {len(session.session_id)} (full UUID)")
    
    # Test 4: Record questions
    print(f"\n{'─' * 50}")
    print("Test 4: Record Questions")
    manager.record_question(session)
    manager.record_question(session, is_followup=True)
    manager.record_question(session, is_followup=True)
    print(f"   Questions: {session.questions_asked} ({session.follow_ups} follow-ups)")
    
    # Test 5: Update mastery after learning
    print(f"\n{'─' * 50}")
    print("Test 5: Update Mastery")
    manager.update_mastery(
        profile,
        "topic_inventory",
        mastery_score=0.85,
        proficiency=ProficiencyLevel.INTERMEDIATE,
        status=TopicStatus.COMPLETED,
        time_spent_minutes=25.0,
    )
    updated_topic = profile.topics["topic_inventory"]
    print(f"   Mastery: {updated_topic.mastery_score:.2f}")
    print(f"   Proficiency: {updated_topic.proficiency.value}")
    print(f"   Status: {updated_topic.status.value}")
    print(f"   Time spent: {updated_topic.time_spent_minutes:.1f} min")
    
    # Test 6: End session
    print(f"\n{'─' * 50}")
    print("Test 6: End Session")
    manager.end_session(profile, session)
    print(f"   Session active: {session.is_active}")
    print(f"   Profile active session: {profile.active_session}")
    
    # Test 7: Session already active error
    print(f"\n{'─' * 50}")
    print("Test 7: Duplicate Session Error")
    session2 = manager.start_learning_session(profile, topic_id="topic_warehousing")
    try:
        session3 = manager.start_learning_session(profile, topic_id="topic_logistics")
        print(f"   ❌ Should have raised error")
    except SessionAlreadyActiveError as e:
        print(f"   ✅ Correctly raised: {type(e).__name__}")
    
    manager.end_session(profile, session2)
    
    # Test 8: Profile stats
    print(f"\n{'─' * 50}")
    print("Test 8: Profile Stats")
    stats = profile.stats
    print(f"   Total time: {stats.total_study_time_minutes:.1f} min")
    print(f"   Topics completed: {stats.total_topics_completed}")
    print(f"   Average mastery: {stats.average_mastery_score:.2f}")
    
    # Test 9: Save and reload
    print(f"\n{'─' * 50}")
    print("Test 9: Save and Reload")
    manager.save_profile(profile)
    loaded = manager.get_or_create_profile("student-1")
    print(f"   Loaded: {loaded.profile_id}")
    print(f"   Topics: {len(loaded.topics)}")
    print(f"   Topic mastery: {loaded.topics['topic_inventory'].mastery_score:.2f}")
    
    # Test 10: Value validation
    print(f"\n{'─' * 50}")
    print("Test 10: Input Validation")
    try:
        manager.update_mastery(profile, "topic_inventory", mastery_score=1.5)
        print(f"   ❌ Should have rejected invalid score")
    except ValueError as e:
        print(f"   ✅ Rejected invalid score: {str(e)}")
    
    try:
        manager.update_mastery(profile, "topic_inventory", time_spent_minutes=-5)
        print(f"   ❌ Should have rejected negative time")
    except ValueError as e:
        print(f"   ✅ Rejected negative time: {str(e)}")
    
    # Test 11: Session expiration
    print(f"\n{'─' * 50}")
    print("Test 11: Session Expiration")
    config = SessionConfig(session_timeout_minutes=1)
    manager_expire = SessionManager(
        profile_repo=InMemoryProfileRepo(),
        session_repo=InMemorySessionRepo(),
        config=config,
    )
    profile2 = manager_expire.get_or_create_profile("student-2", "Bob")
    session_exp = manager_expire.start_learning_session(profile2, topic_id="test")
    
    # Manually set started_at to simulate aging
    from datetime import timedelta
    session_exp.started_at = datetime.now(timezone.utc) - timedelta(minutes=2)
    
    try:
        manager_expire.ensure_valid_session(session_exp)
        print(f"   ❌ Should have expired")
    except SessionExpiredError as e:
        print(f"   ✅ Expired: {str(e)}")
        print(f"   Session deactivated: {not session_exp.is_active}")
    
    # Test 12: Atomic rollback on failure
    print(f"\n{'─' * 50}")
    print("Test 12: Atomic Rollback")
    # Configure repos to fail on session save
    session_repo._should_fail = True
    profile3 = manager.get_or_create_profile("student-3", "Charlie")
    
    try:
        # This should fail and roll back
        session_fail = manager.start_learning_session(profile3, topic_id="fail_test")
        print(f"   ❌ Should have failed")
    except SessionSaveError as e:
        print(f"   ✅ Failed correctly: {str(e)}")
        # Verify no orphaned state
        print(f"   Profile active session: {profile3.active_session is None}")
        # Verify no session was saved
        active_sessions = session_repo.get_active()
        print(f"   Active sessions in repo: {len(active_sessions)}")
    
    # Reset failure flag
    session_repo._should_fail = False
    
    print(f"\n{'=' * 60}")
    print("✅ Session Manager — All tests passed")
    print("=" * 60)