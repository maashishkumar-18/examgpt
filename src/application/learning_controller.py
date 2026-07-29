"""
Learning Controller
Orchestrates the concept learning workflow.

Responsibilities:
- Start and manage learning sessions
- Generate explanations (context-aware + simple explanation modes)
- Handle follow-up questions with conversation context
- Track session progress
- Update topic mastery after learning
- Detect confusion and suggest remediation

Composes:
- SessionManager (state)
- RetrievalOrchestrator (context)
- GenerationOrchestrator (answers)
- AdaptiveEngine (decisions)

Architecture:
    API → LearningController → RetrievalOrchestrator + GenerationOrchestrator
"""

import logging
from typing import Optional, List, Dict, Any
from datetime import datetime, timezone

from src.application.config import (
    StudentProfile,
    LearningSession,
    SessionType,
    TopicStatus,
    ProficiencyLevel,
    LearningMode,
    LearningConfig,
)

from src.generation.config import(
    GenerationRequest,
    GenerationMode,
    RetrievedChunk,
    RetrievalMetadata,
    CitationLocationType,
    CitationFormatter,
    CitationStyle,
    ConfidenceLevel,
    ExamPattern,
)

from src.application.session_manager import SessionManager
from src.application.adaptive_engine import AdaptiveEngine
from src.application.retrieval_bridge import convert_retrieved_chunks
from src.application.json_parsing import parse_json_array_response

from src.application.exceptions import (
    SessionExpiredError,
    SessionAlreadyActiveError,
    ProfileValidationError,
)

logger = logging.getLogger(__name__)


# ============================================================================
# Learning Controller
# ============================================================================

class LearningController:
    """
    Orchestrates concept learning sessions.
    
    Composes SessionManager, RetrievalOrchestrator, GenerationOrchestrator,
    and AdaptiveEngine into educational workflows.
    
    Usage:
        controller = LearningController(session_manager, retrieval_orch, generation_orch)
        
        # Start learning a topic
        result = controller.start_learning(profile, topic_id="topic_001")
        
        # Ask a question
        answer = controller.ask_question(profile, "What is inventory?")
        
        # Follow up
        followup = controller.ask_question(profile, "Why is that important?")
        
        # Switch to simple explanation
        controller.switch_mode(profile, LearningMode.SIMPLE_EXPLANATION)
        
        # End session
        controller.end_learning(profile)
    """
    
    def __init__(
        self,
        session_manager: SessionManager,
        retrieval_orchestrator,
        generation_orchestrator,
        adaptive_engine: Optional[AdaptiveEngine] = None,
        config: Optional[LearningConfig] = None,
        document_service=None,
    ):
        """
        Initialize learning controller.

        Args:
            session_manager: SessionManager for state management
            retrieval_orchestrator: RetrievalOrchestrator for context retrieval
            generation_orchestrator: GenerationOrchestrator for answer generation
            adaptive_engine: AdaptiveEngine for mastery decisions
            config: Learning configuration
            document_service: Optional document metadata service (duck-typed:
                any object with a list_documents(status, limit) method) used
                to resolve which Pinecone namespaces this profile's ingested
                documents live in, so retrieval actually searches them. If
                omitted, retrieval falls back to the orchestrator's default
                namespace.
        """
        self.session_manager = session_manager
        self.retrieval = retrieval_orchestrator
        self.generation = generation_orchestrator
        self.adaptive = adaptive_engine or AdaptiveEngine()
        self.config = config or LearningConfig()
        self.document_service = document_service

    def _resolve_namespaces(self, exam_id: str, document_type: Optional[str] = None) -> List[str]:
        """Namespaces of this Exam's successfully-ingested documents, to
        search across. Scoped to exam_id so retrieval for one Exam never
        surfaces another Exam's uploaded material. Pass document_type
        ("syllabus", "sample_questions", ...) to further narrow to just
        that upload zone."""
        if not self.document_service:
            return []
        docs, _ = self.document_service.list_documents(
            status="completed", limit=1000, exam_id=exam_id, document_type=document_type
        )
        return [d.namespace for d in docs if d.namespace]

    @staticmethod
    def _build_exam_pattern(profile: StudentProfile, marks: Optional[int] = None) -> Optional[ExamPattern]:
        """
        Build a generation-layer ExamPattern from the Exam's stored
        pattern (set via PUT /exams/{id}/pattern) and/or an explicit
        per-question marks override, so PromptBuilder can turn it into a
        real answer-length instruction (see
        PromptBuilder._build_exam_pattern_instruction). Returns None —
        existing unmarked behavior — when neither is available.

        Args:
            profile: Student profile
            marks: Marks value for this specific question/concept, if the
                caller knows it (e.g. selected in the UI). Independent of
                whether an exam pattern was ever stored — a marks value
                can be supplied ad hoc even with no stored pattern.
        """
        exam = profile.active_exam
        stored = exam.exam_pattern if exam else None
        if marks is None and not stored:
            return None
        answer_style = stored.get("default_answer_style") if stored else None
        return ExamPattern(marks_per_question=marks, answer_style=answer_style)

    @staticmethod
    def _build_concept_query(concept: str, topic_name: str) -> str:
        """
        Build the retrieval/generation query for a concept's initial
        explanation. Folds in the topic name so a short or generic concept
        name (e.g. "Manufacturer") isn't the entire semantic search signal
        — it's too short to be enriched by QueryRewriter on its own, and
        retrieval has no topic/concept metadata filter to fall back on
        (see the note in metadata_filter.py on why exact-match filters were
        reverted for this taxonomy mismatch).
        """
        if topic_name:
            return f"Explain {concept}, in the context of the topic '{topic_name}'"
        return f"Explain {concept}"

    # ========================================================================
    # Session Lifecycle
    # ========================================================================
    
    def start_learning(
        self,
        profile: StudentProfile,
        topic_id: str,
        topic_name: str = "",
        concept: str = "",
        concept_id: Optional[str] = None,
        marks: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Start a learning session for a topic.

        Args:
            profile: Student profile
            topic_id: Topic to study
            topic_name: Human-readable topic name
            concept: Initial concept to explain (free text; ignored if
                concept_id resolves to a known concept)
            concept_id: Concept to study, selected from the topic's concept
                breakdown — takes precedence over `concept` when given
            marks: If given, the initial explanation is generated
                marks-aware (see _build_exam_pattern)

        Returns:
            Dict with session info and initial dual explanation
        """
        # Ensure topic mastery record exists
        topic = self.session_manager.get_or_create_topic_mastery(
            profile,
            topic_id=topic_id,
            topic_name=topic_name,
        )

        # Update topic status
        if topic.status == TopicStatus.NOT_STARTED:
            topic.status = TopicStatus.IN_PROGRESS

        # Resolve concept text/id from the topic's concept breakdown
        resolved_concept_id = ""
        if concept_id:
            matched = next((c for c in topic.concepts if c.concept_id == concept_id), None)
            if matched:
                resolved_concept_id = matched.concept_id
                concept = matched.concept_name

        # Start session
        session = self.session_manager.start_learning_session(
            profile,
            topic_id=topic_id,
            topic_name=topic_name or topic.topic_name,
            concept=concept,
            mode=profile.preferred_mode,
        )
        session.current_concept_id = resolved_concept_id
        # start_learning_session() already persisted the profile once, but
        # that happened before current_concept_id was set above — without
        # this, the concept selection is lost the moment this request ends
        # (each request reloads the profile fresh from the repository).
        self.session_manager.save_profile(profile)

        logger.info(
            f"Started learning: topic='{topic_name}', mode={session.mode.value}"
        )

        result = {
            "session_id": session.session_id,
            "topic_id": topic_id,
            "topic_name": topic_name or topic.topic_name,
            "concept_id": resolved_concept_id,
            "mode": session.mode.value,
            "status": topic.status.value,
            "mastery": topic.mastery_score,
        }

        # Generate initial dual explanation if a concept was resolved
        if concept:
            resolved_topic_name = topic_name or topic.topic_name
            explanation = self.explain_concept_dual(
                profile=profile,
                session=session,
                query=self._build_concept_query(concept, resolved_topic_name),
                topic_name=resolved_topic_name,
                marks=marks,
            )
            result["explanation"] = explanation

        return result
    
    def end_learning(self, profile: StudentProfile) -> Dict[str, Any]:
        """
        End the active learning session and update mastery.
        
        Args:
            profile: Student profile
            
        Returns:
            Dict with session summary
        """
        session = profile.active_session
        if not session:
            return {"error": "No active session"}
        
        # Collect session stats
        summary = {
            "session_id": session.session_id,
            "topic_id": session.current_topic_id,
            "topic_name": session.current_topic_name,
            "questions_asked": session.questions_asked,
            "follow_ups": session.follow_ups,
            "duration_minutes": round(session.elapsed_minutes, 1),
        }
        
        # End the session
        self.session_manager.end_session(profile, session)
        
        logger.info(
            f"Ended learning: topic='{summary['topic_name']}', "
            f"questions={summary['questions_asked']}, "
            f"duration={summary['duration_minutes']}min"
        )
        
        return summary
    
    def pause_learning(self, profile: StudentProfile) -> None:
        """Pause the active session."""
        session = profile.active_session
        if session:
            self.session_manager.pause_session(session)
    
    def resume_learning(self, profile: StudentProfile) -> Dict[str, Any]:
        """Resume a paused session."""
        session = profile.active_session
        if not session:
            return {"error": "No active session"}
        
        self.session_manager.resume_session(session)
        
        return {
            "session_id": session.session_id,
            "topic_id": session.current_topic_id,
            "topic_name": session.current_topic_name,
            "mode": session.mode.value,
        }
    
    # ========================================================================
    # Question & Answer
    # ========================================================================
    
    def ask_question(
        self,
        profile: StudentProfile,
        query: str,
        marks: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Answer a student question within the active learning session.

        Handles:
        - Follow-up detection (short queries with context)
        - Mode-specific generation
        - Confusion detection
        - Session validation

        Args:
            profile: Student profile
            query: Student's question
            marks: If given, the answer is generated marks-aware (see
                _build_exam_pattern) — e.g. a 2-mark question gets a
                short direct answer, a 10-mark question a comprehensive one

        Returns:
            Dict with answer, citations, and metadata
        """
        session = profile.active_session
        if not session:
            return {"error": "No active session. Use start_learning() first."}
        
        # Validate session hasn't expired
        try:
            self.session_manager.ensure_valid_session(session)
        except SessionExpiredError:
            return {"error": "Session has expired. Please start a new session."}
        
        # Determine if this is a follow-up
        is_followup = self._is_followup(query, session)
        
        # Update conversation context for the session
        if is_followup:
            # Keep existing topic/concept context
            pass
        else:
            # New question — update context
            self.session_manager.update_session_context(
                session,
                concept=query[:100],  # Use truncated query as concept
            )
        
        # Record the question
        self.session_manager.record_question(session, is_followup=is_followup)

        # Generate both context-aware and simple-explanation answers
        dual_answers = self.explain_concept_dual(
            profile=profile,
            session=session,
            query=query,
            topic_name=session.current_topic_name,
            marks=marks,
        )

        # Detect confusion
        confusion_detected = self._detect_confusion(query)

        # Build response
        response = {
            "session_id": session.session_id,
            "query": query,
            "context_aware": dual_answers["context_aware"],
            "simple_explanation": dual_answers["simple_explanation"],
            "is_followup": is_followup,
        }
        
        if confusion_detected:
            response["confusion_detected"] = True
            response["suggestion"] = "Would you like me to explain this differently?"
        
        # Check follow-up limit
        if session.follow_ups >= self.config.max_follow_ups_per_concept:
            response["followup_limit_reached"] = True
            response["suggestion"] = "Consider moving to the next concept or taking a short quiz."

        # Each request reloads the profile fresh from the repository, so
        # the question/follow-up counters and context updates above are
        # lost after this call returns unless persisted here.
        self.session_manager.save_profile(profile)

        return response
    
    def switch_mode(
        self,
        profile: StudentProfile,
        mode: LearningMode,
    ) -> Dict[str, Any]:
        """
        Switch the learning mode for the active session.
        
        Args:
            profile: Student profile
            mode: New learning mode
            
        Returns:
            Dict with updated session info
        """
        session = profile.active_session
        if not session:
            return {"error": "No active session"}
        
        old_mode = session.mode
        self.session_manager.update_session_context(session, mode=mode)
        
        logger.info(f"Switched mode: {old_mode.value} → {mode.value}")
        
        return {
            "session_id": session.session_id,
            "previous_mode": old_mode.value,
            "current_mode": mode.value,
        }
    
    # ========================================================================
    # Mastery Updates
    # ========================================================================
    
    def record_quiz_result(
        self,
        profile: StudentProfile,
        topic_id: str,
        quiz_scores: List[float],
    ) -> Dict[str, Any]:
        """
        Record quiz results and update topic mastery.
        
        Args:
            profile: Student profile
            topic_id: Topic that was quizzed
            quiz_scores: List of scores (0.0-1.0)
            
        Returns:
            Dict with updated mastery info
        """
        if topic_id not in profile.topics:
            raise ProfileValidationError(
                f"Topic '{topic_id}' not found in profile"
            )

        topic = profile.topics[topic_id]
        previous_mastery = topic.mastery_score  # captured before mutation below

        # Compute new mastery
        new_mastery = self.adaptive.compute_mastery_from_quiz(topic, quiz_scores)
        new_proficiency = self.adaptive.determine_proficiency(new_mastery)

        # Update topic
        self.session_manager.update_mastery(
            profile,
            topic_id,
            mastery_score=new_mastery,
            proficiency=new_proficiency,
        )

        # Record each quiz score
        for score in quiz_scores:
            self.session_manager.update_mastery(
                profile, topic_id, quiz_score=score
            )

        # Check if mastered
        if new_mastery >= self.adaptive.config.mastery_threshold:
            self.session_manager.update_mastery(
                profile, topic_id, status=TopicStatus.COMPLETED
            )
            # Keep the active study plan's per-topic completion flag in
            # sync with mastery — otherwise plan.progress_percentage never
            # advances even as topics get mastered via quizzes.
            self.session_manager.complete_plan_topic(profile, topic_id)
            # Schedule first revision
            self.adaptive.schedule_revision(topic)

        # update_mastery() only mutates the in-memory profile; without this,
        # quiz-driven mastery gains are lost the moment the process restarts.
        self.session_manager.save_profile(profile)

        return {
            "topic_id": topic_id,
            "previous_mastery": previous_mastery,
            "new_mastery": new_mastery,
            "proficiency": new_proficiency.value,
            "quiz_scores": quiz_scores,
        }
    
    def mark_concept_understood(
        self,
        profile: StudentProfile,
        topic_id: str,
        concept_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Mark a concept as understood and update mastery.

        If the topic has a concept breakdown, `concept_id` (or the active
        session's current concept, if omitted) is marked understood
        individually and mastery becomes the fraction of concepts done —
        letting the caller advance through a topic one concept at a time.
        If the topic has no concepts (legacy/manual topics), falls back to
        the original flat +0.15 whole-topic bump.

        Args:
            profile: Student profile
            topic_id: Topic that was understood
            concept_id: Concept that was understood; defaults to the
                active session's current concept

        Returns:
            Dict with updated mastery, topic_completed, and next_concept
        """
        if topic_id not in profile.topics:
            raise ProfileValidationError(f"Topic '{topic_id}' not found")

        topic = profile.topics[topic_id]
        previous_mastery = topic.mastery_score  # captured before mutation below

        resolved_concept_id = concept_id
        if not resolved_concept_id and profile.active_session:
            resolved_concept_id = profile.active_session.current_concept_id

        if topic.concepts and resolved_concept_id:
            self.session_manager.mark_concept_understood(profile, topic_id, resolved_concept_id)
            new_mastery = topic.mastery_score
        else:
            # No concept breakdown available — fall back to a flat bump
            # for the whole topic.
            new_mastery = min(1.0, topic.mastery_score + 0.15)
            self.session_manager.update_mastery(
                profile,
                topic_id,
                mastery_score=new_mastery,
                status=TopicStatus.COMPLETED,
            )
            self.session_manager.complete_plan_topic(profile, topic_id)

        topic_completed = topic.all_concepts_understood or topic.status == TopicStatus.COMPLETED
        next_concept = self.session_manager.get_next_concept(profile, topic_id, resolved_concept_id)

        if topic_completed:
            self.adaptive.schedule_revision(topic)

        self.session_manager.save_profile(profile)

        return {
            "topic_id": topic_id,
            "concept_id": resolved_concept_id,
            "previous_mastery": previous_mastery,
            "new_mastery": new_mastery,
            "topic_completed": topic_completed,
            "next_concept": (
                {"concept_id": next_concept.concept_id, "concept_name": next_concept.concept_name}
                if next_concept else None
            ),
        }

    def switch_concept(
        self,
        profile: StudentProfile,
        concept_id: str,
        marks: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Move the active session to a different concept within its topic
        and generate a fresh dual explanation for it, without ending the
        session (mirrors switch_mode()).

        Args:
            profile: Student profile
            concept_id: Concept to switch to
            marks: If given, the new explanation is generated marks-aware
                (see _build_exam_pattern)

        Returns:
            Dict with session info and the new dual explanation

        Raises:
            ProfileValidationError: If there's no active session, or the
                concept doesn't belong to the session's topic
        """
        session = profile.active_session
        if not session:
            return {"error": "No active session"}

        topic = profile.topics.get(session.current_topic_id)
        concept = next((c for c in (topic.concepts if topic else []) if c.concept_id == concept_id), None)
        if not concept:
            raise ProfileValidationError(
                f"Concept '{concept_id}' not found in topic '{session.current_topic_id}'"
            )

        self.session_manager.update_session_context(
            session,
            concept=concept.concept_name,
        )
        session.current_concept_id = concept.concept_id

        explanation = self.explain_concept_dual(
            profile=profile,
            session=session,
            query=self._build_concept_query(concept.concept_name, session.current_topic_name),
            topic_name=session.current_topic_name,
            marks=marks,
        )

        # Persist the concept switch — otherwise the next request (e.g. a
        # followup or mark-understood call) reloads the profile fresh and
        # sees the old concept_id again.
        self.session_manager.save_profile(profile)

        return {
            "session_id": session.session_id,
            "topic_id": session.current_topic_id,
            "concept_id": concept.concept_id,
            "concept_name": concept.concept_name,
            "explanation": explanation,
        }

    # ========================================================================
    # Exam-Ready Answers (from uploaded PYQs/assignments/sample questions)
    # ========================================================================

    def get_exam_ready_answers(
        self,
        profile: StudentProfile,
        topic_id: str,
        concept_id: Optional[str] = None,
        marks: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Find sample/PYQ/assignment questions relevant to a concept (or
        whole topic) and generate exam-ready answers for them, grounded
        in the uploaded study material.

        Two retrieval passes: first the sample-questions upload zone (to
        find what's actually been asked before on this topic), then the
        study-material zone (to answer those questions correctly) —
        deliberately kept separate so the "what's asked" and "how to
        answer it" signals don't get mixed into one retrieval call, and
        so the answer is never grounded in the sample questions themselves.

        Args:
            profile: Student profile
            topic_id: Topic to find exam questions for
            concept_id: Narrow to a specific concept within the topic, if
                given; otherwise searches the whole topic
            marks: Marks value to answer at (see _build_exam_pattern) —
                if not given, falls back to the Exam's stored
                default_answer_style with no specific length target

        Returns:
            Dict with has_sample_questions, questions (raw retrieved
            question text), answer, citations, is_grounded

        Raises:
            ProfileValidationError: If topic_id doesn't exist
        """
        topic = profile.topics.get(topic_id)
        if not topic:
            raise ProfileValidationError(f"Topic '{topic_id}' not found")

        concept_name = ""
        if concept_id:
            concept = next((c for c in topic.concepts if c.concept_id == concept_id), None)
            concept_name = concept.concept_name if concept else ""

        focus = concept_name or topic.topic_name

        empty_result = {
            "has_sample_questions": False,
            "questions": [],
            "answer": "",
            "citations": [],
            "is_grounded": False,
        }

        sample_q_namespaces = self._resolve_namespaces(
            profile.active_exam_id, document_type="sample_questions"
        )
        if not sample_q_namespaces:
            return {**empty_result, "message": "No sample questions/PYQs/assignments uploaded for this exam."}

        from src.retrieval.query_rewriter import ConversationState
        from src.retrieval.pipelines import LEARNING_PIPELINE

        retrieval_state = ConversationState(
            session_id=f"examready_{topic_id}_{concept_id or 'topic'}",
            subject=topic.course,
            chapter=topic.chapter,
            current_topic=topic.topic_name,
            current_concept=concept_name,
        )

        # Pass 1: find the actual sample/PYQ/assignment questions
        try:
            sq_result = self.retrieval.retrieve(
                query=f"Questions about {focus}",
                pipeline_config=LEARNING_PIPELINE,
                conversation_state=retrieval_state,
                namespace=sample_q_namespaces,
            )
        except Exception as e:
            logger.error(f"Sample-question retrieval failed: {e}")
            return {**empty_result, "message": "Sample-question retrieval failed."}

        if not sq_result.is_ready_for_generation:
            return {**empty_result, "message": f"No sample questions found for '{focus}'."}

        sample_chunks = convert_retrieved_chunks(sq_result)
        extracted_questions = [c.content for c in sample_chunks if c.content]
        if not extracted_questions:
            return {**empty_result, "message": f"No sample questions found for '{focus}'."}

        # Pass 2: retrieve study material to ground the answer in
        material_namespaces = self._resolve_namespaces(
            profile.active_exam_id, document_type="study_material"
        ) or self._resolve_namespaces(profile.active_exam_id)

        try:
            material_result = self.retrieval.retrieve(
                query=f"Answer exam questions about {focus}",
                pipeline_config=LEARNING_PIPELINE,
                conversation_state=retrieval_state,
                namespace=material_namespaces or "default",
            )
        except Exception as e:
            logger.error(f"Study-material retrieval failed: {e}")
            return {**empty_result, "has_sample_questions": True, "questions": extracted_questions,
                    "message": "Found sample questions, but study-material retrieval failed."}

        if not material_result.is_ready_for_generation:
            return {**empty_result, "has_sample_questions": True, "questions": extracted_questions,
                    "message": "Found sample questions, but no study material to ground an answer in."}

        material_chunks = convert_retrieved_chunks(material_result)
        exam_pattern = self._build_exam_pattern(profile, marks)

        gen_request = GenerationRequest(
            request_id=f"examready_{topic_id}_{concept_id or 'topic'}",
            query=(
                f"Here are exam questions related to '{focus}' from past papers/assignments:\n\n"
                + "\n---\n".join(extracted_questions[:5])
                + "\n\nProvide exam-ready answers to these questions using the study material context, "
                "in the style and structure expected for a real exam answer."
            ),
            mode=GenerationMode.CONTEXT_AWARE,
            chunks=material_chunks,
            retrieval_metadata=RetrievalMetadata(
                confidence_score=material_result.confidence.score,
                confidence_level=material_result.confidence.level,
                retrieval_time_ms=material_result.total_time_ms,
                total_chunks_retrieved=material_result.candidates_retrieved,
                namespace="",
            ),
            exam_pattern=exam_pattern,
        )

        try:
            gen_response = self.generation.generate(gen_request)
        except Exception as e:
            logger.error(f"Exam-ready answer generation failed: {e}")
            return {**empty_result, "has_sample_questions": True, "questions": extracted_questions,
                    "message": "Found sample questions, but answer generation failed."}

        return {
            "has_sample_questions": True,
            "questions": extracted_questions[:5],
            "answer": gen_response.answer,
            "citations": [
                {
                    "course": c.course_name,
                    "chapter": c.chapter_title,
                    "location": (
                        f"Slide {c.location_start}"
                        if c.location_type == CitationLocationType.SLIDE
                        else f"Page {c.location_start}"
                    ),
                    "formatted": CitationFormatter.format_citation(c, CitationStyle.INLINE),
                }
                for c in gen_response.citations
            ],
            "is_grounded": gen_response.is_grounded,
        }

    # ========================================================================
    # Adaptive Quiz Generation
    # ========================================================================

    def generate_quiz(
        self,
        profile: StudentProfile,
        topic_id: str,
        concept_id: Optional[str] = None,
        num_questions: int = 5,
    ) -> Dict[str, Any]:
        """
        Generate a short multiple-choice quiz from study material for a
        topic or concept — the missing piece of the adaptive closed loop
        (topic learned → auto-generated quiz → score submitted via
        record_quiz_result() → mastery updates → plan re-prioritizes).
        All the "after the quiz" plumbing already existed; this generates
        the quiz content itself.

        Args:
            profile: Student profile
            topic_id: Topic to quiz on
            concept_id: Narrow to a specific concept, if given; otherwise
                quizzes on the whole topic
            num_questions: How many questions to generate (clamped 1-10)

        Returns:
            Dict with topic_id, concept_id, and questions — each
            {question, options (4), correct_index, explanation}. questions
            is [] (with a "message" explaining why) if there wasn't enough
            study material to generate from, or generation/parsing failed
            — never raises for those cases, only for an unknown topic_id.

        Raises:
            ProfileValidationError: If topic_id doesn't exist
        """
        topic = profile.topics.get(topic_id)
        if not topic:
            raise ProfileValidationError(f"Topic '{topic_id}' not found")

        concept_name = ""
        if concept_id:
            concept = next((c for c in topic.concepts if c.concept_id == concept_id), None)
            concept_name = concept.concept_name if concept else ""

        focus = concept_name or topic.topic_name
        num_questions = max(1, min(10, num_questions))
        empty_result = {"topic_id": topic_id, "concept_id": concept_id, "questions": []}

        from src.retrieval.query_rewriter import ConversationState
        from src.retrieval.pipelines import LEARNING_PIPELINE

        retrieval_state = ConversationState(
            session_id=f"quiz_{topic_id}_{concept_id or 'topic'}",
            subject=topic.course,
            chapter=topic.chapter,
            current_topic=topic.topic_name,
            current_concept=concept_name,
        )

        try:
            result = self.retrieval.retrieve(
                query=f"Key facts and concepts about {focus}",
                pipeline_config=LEARNING_PIPELINE,
                conversation_state=retrieval_state,
                namespace=self._resolve_namespaces(profile.active_exam_id) or "default",
            )
        except Exception as e:
            logger.error(f"Quiz retrieval failed: {e}")
            return {**empty_result, "message": "Retrieval failed."}

        if not result.is_ready_for_generation:
            return {**empty_result, "message": f"Not enough study material found for '{focus}' to generate a quiz."}

        chunks = convert_retrieved_chunks(result)
        retrieval_metadata = RetrievalMetadata(
            confidence_score=result.confidence.score,
            confidence_level=result.confidence.level,
            retrieval_time_ms=result.total_time_ms,
            total_chunks_retrieved=result.candidates_retrieved,
            namespace="",
        )

        gen_request = GenerationRequest(
            request_id=f"quiz_{topic_id}_{concept_id or 'topic'}",
            query=f"Generate {num_questions} multiple-choice questions testing understanding of {focus}.",
            mode=GenerationMode.QUIZ_GENERATION,
            chunks=chunks,
            retrieval_metadata=retrieval_metadata,
        )

        try:
            gen_response = self.generation.generate(gen_request)
        except Exception as e:
            logger.error(f"Quiz generation failed: {e}")
            return {**empty_result, "message": "Quiz generation failed."}

        parsed = parse_json_array_response(gen_response.answer)

        if parsed is None:
            # The strict-JSON prompt still occasionally slips in prose or
            # fences — retry once, showing the model its own malformed
            # output so it can self-correct (mirrors
            # PlannerController._extract_topics's retry pattern).
            logger.warning("Quiz generation returned invalid JSON; retrying once.")
            retry_request = GenerationRequest(
                request_id=f"quiz_{topic_id}_{concept_id or 'topic'}_retry",
                query=(
                    "Your previous response was not valid JSON:\n\n"
                    f"{gen_response.answer}\n\n"
                    "Return ONLY the corrected JSON array as specified in the "
                    "system instructions — no markdown fences, no commentary."
                ),
                mode=GenerationMode.QUIZ_GENERATION,
                chunks=chunks,
                retrieval_metadata=retrieval_metadata,
            )
            try:
                retry_response = self.generation.generate(retry_request)
                parsed = parse_json_array_response(retry_response.answer)
            except Exception as e:
                logger.error(f"Quiz generation retry failed: {e}")
                parsed = None

        questions = [
            {
                "question": q.get("question", ""),
                "options": q.get("options", []),
                "correct_index": q.get("correct_index", 0),
                "explanation": q.get("explanation", ""),
            }
            for q in (parsed or [])
            if isinstance(q, dict) and q.get("question") and len(q.get("options", [])) == 4
        ][:num_questions]

        if not questions:
            return {**empty_result, "message": "Quiz generation did not produce valid questions."}

        return {"topic_id": topic_id, "concept_id": concept_id, "questions": questions}

    # ========================================================================
    # Internal Helpers
    # ========================================================================
    
    def explain_concept_dual(
        self,
        profile: StudentProfile,
        session: LearningSession,
        query: str,
        topic_name: str,
        marks: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Generate both a context-aware and a simple-explanation answer for
        the same query.

        Retrieval is performed only once and the resulting chunks are
        reused for both generations, so a dual answer costs one retrieval
        round-trip plus two (parallelizable) generation calls rather than
        two full retrieval+generation round-trips.

        Args:
            profile: Student profile
            session: Active learning session
            query: Query to answer
            topic_name: Topic for context
            marks: If given, both answers are generated marks-aware (see
                _build_exam_pattern)

        Returns:
            Dict with "context_aware" and "simple_explanation" keys, each a
            dict with answer, citations, confidence, grounding
        """
        retrieval_result, chunks = self._retrieve_for_query(profile, session, query, topic_name)

        if retrieval_result is None:
            empty = {
                "answer": "I couldn't find enough information in your study materials to answer this question.",
                "citations": [],
                "is_grounded": False,
                "confidence": 0.0,
            }
            return {"context_aware": dict(empty), "simple_explanation": dict(empty)}

        exam_pattern = self._build_exam_pattern(profile, marks)

        return {
            "context_aware": self._generate_from_chunks(
                session, query, retrieval_result, chunks, GenerationMode.CONTEXT_AWARE, exam_pattern
            ),
            "simple_explanation": self._generate_from_chunks(
                session, query, retrieval_result, chunks, GenerationMode.SIMPLE_EXPLANATION, exam_pattern
            ),
        }

    def _retrieve_for_query(
        self,
        profile: StudentProfile,
        session: LearningSession,
        query: str,
        topic_name: str,
    ):
        """
        Retrieve context chunks for a query.

        Returns:
            (retrieval_result, chunks) tuple, or (None, None) if retrieval
            found nothing usable or failed outright — callers should treat
            that as an ungrounded-answer case.
        """
        from src.retrieval.query_rewriter import ConversationState
        from src.retrieval.pipelines import LEARNING_PIPELINE

        topic = profile.topics.get(session.current_topic_id)
        retrieval_state = ConversationState(
            session_id=session.session_id,
            subject=topic.course if topic else "",
            chapter=topic.chapter if topic else "",
            current_topic=topic_name,
            current_concept=session.current_concept,
        )

        try:
            retrieval_result = self.retrieval.retrieve(
                query=query,
                pipeline_config=LEARNING_PIPELINE,
                conversation_state=retrieval_state,
                namespace=self._resolve_namespaces(profile.active_exam_id) or "default",
            )

            if not retrieval_result.is_ready_for_generation:
                return None, None

            # Chunk conversion reads attributes off the retrieval layer's
            # contract (ctx.chunks / per-chunk fields) — kept inside this
            # try block so a future retrieval-layer shape change degrades
            # to an ungrounded-answer response instead of an uncaught
            # exception reaching the API boundary (see Audit_phase4.md
            # Finding #2).
            return retrieval_result, convert_retrieved_chunks(retrieval_result)
        except Exception as e:
            logger.error(f"Retrieval failed: {e}")
            return None, None

    def _generate_from_chunks(
        self,
        session: LearningSession,
        query: str,
        retrieval_result,
        chunks: List[RetrievedChunk],
        mode: GenerationMode,
        exam_pattern: Optional[ExamPattern] = None,
    ) -> Dict[str, Any]:
        """Build a GenerationRequest from already-retrieved chunks and generate an answer for `mode`."""
        gen_request = GenerationRequest(
            request_id=f"learn_{session.session_id}_{session.questions_asked}_{mode.value}",
            query=query,
            mode=mode,
            chunks=chunks,
            retrieval_metadata=RetrievalMetadata(
                confidence_score=retrieval_result.confidence.score,
                confidence_level=retrieval_result.confidence.level,
                retrieval_time_ms=retrieval_result.total_time_ms,
                total_chunks_retrieved=retrieval_result.candidates_retrieved,
                namespace="",
            ),
            exam_pattern=exam_pattern,
        )

        try:
            gen_response = self.generation.generate(gen_request)

            return {
                "answer": gen_response.answer,
                "citations": [
                    {
                        "course": c.course_name,
                        "chapter": c.chapter_title,
                        "location": (
                            f"Slide {c.location_start}"
                            if c.location_type == CitationLocationType.SLIDE
                            else f"Page {c.location_start}"
                        ),
                        "formatted": CitationFormatter.format_citation(c, CitationStyle.INLINE),
                    }
                    for c in gen_response.citations
                ],
                "is_grounded": gen_response.is_grounded,
                "confidence": retrieval_result.confidence.score,
                "model": gen_response.model_info.model_name,
                "tokens": gen_response.usage.total_tokens,
                "error_type": gen_response.error_type,
                "retry_after_seconds": gen_response.retry_after_seconds,
                "is_daily_quota": gen_response.is_daily_quota,
            }

        except Exception as e:
            logger.error(f"Generation failed ({mode.value}): {e}")
            return {
                "answer": "An error occurred while generating the answer.",
                "citations": [],
                "is_grounded": False,
                "confidence": 0.0,
                "error_type": "api_error",
                "retry_after_seconds": None,
                "is_daily_quota": False,
            }

    def _is_followup(self, query: str, session: LearningSession) -> bool:
        """
        Determine if a query is a follow-up question.
        
        Short queries with existing conversation context are follow-ups.
        """
        words = query.strip().split()
        
        # Very short queries are follow-ups
        if len(words) <= 3:
            return True
        
        # Question words with few additional words
        question_starters = {"why", "how", "what", "when", "where", "who", "can", "does", "is", "are"}
        if words[0].lower() in question_starters and len(words) <= 5:
            return True
        
        # Explicit follow-up patterns
        followup_patterns = [
            "explain again", "elaborate", "go on", "continue",
            "what about", "tell me more", "example", "for instance",
        ]
        query_lower = query.lower()
        if any(pattern in query_lower for pattern in followup_patterns):
            return True
        
        return False
    
    def _detect_confusion(self, query: str) -> bool:
        """
        Detect if a student is expressing confusion.
        
        Args:
            query: Student's query
            
        Returns:
            True if confusion detected
        """
        if not self.config.auto_detect_confusion:
            return False
        
        query_lower = query.lower()
        return any(keyword in query_lower for keyword in self.config.confusion_keywords)


# ============================================================================
# Validation
# ============================================================================

if __name__ == "__main__":
    print("=" * 60)
    print("Learning Controller - Validation")
    print("=" * 60)
    
    # Setup in-memory infrastructure
    from src.application.persistence import SQLiteProvider
    import tempfile, os
    
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        temp_db = f.name
    
    try:
        provider = SQLiteProvider(temp_db)
        
        session_manager = SessionManager(
            profile_repo=provider.profiles,
            session_repo=provider.sessions,
        )
        
        adaptive = AdaptiveEngine()

        # ------------------------------------------------------------------
        # Mock orchestrators — but built from REAL production contracts,
        # not hand-shaped stand-ins. Only the network-bound steps (Pinecone/
        # embeddings for retrieval, the live LLM call for generation) are
        # skipped; every dataclass in between is the actual class the real
        # RetrievalOrchestrator / GenerationOrchestrator produce, so this
        # validation breaks the moment the real contract changes shape
        # instead of silently continuing to "pass" against stale assumptions
        # (see Audit_phase4.md, Section 9 / Section 4.2).
        # ------------------------------------------------------------------
        from src.retrieval.context_builder import ContextBuilder
        from src.retrieval.reranker import RerankedChunk
        from src.retrieval.config import ContextTemplate, ConfidenceLevel as RetrievalConfidenceLevel
        from src.retrieval.orchestrator import OrchestratorResult
        from src.retrieval.confidence import ConfidenceResult
        from src.generation.config import (
            GenerationResponse, Citation, ModelInfo, UsageStats, AnswerFormat,
        )

        _real_context_builder = ContextBuilder()

        class MockRetrievalOrchestrator:
            """Fakes only the network-bound retrieval steps (query rewrite,
            hybrid search, reranking); assembly runs through the real
            ContextBuilder so the returned AssembledContext has the exact
            shape (including the real per-chunk `chunks` field) that
            LearningController._convert_retrieved_chunks() actually
            consumes in production."""

            def retrieve(self, query, pipeline_config, conversation_state, namespace="default"):
                reranked_chunks = [
                    RerankedChunk(
                        chunk_id="c1",
                        content="Inventory is the stock of goods and materials a business holds.",
                        raw_content="Inventory is the stock of goods and materials a business holds.",
                        original_score=0.80,
                        rerank_score=0.91,
                        rank=1,
                        metadata={
                            "course_name": "SCM", "chapter_title": "Inventory",
                            "page_start": 5, "page_end": 5,
                            "chunk_type": "topic_section", "file_type": "pptx",
                            "filename": "scm_ch1.pptx",
                        },
                    ),
                    RerankedChunk(
                        chunk_id="c2",
                        content="EOQ = sqrt(2DS/H) minimizes total inventory cost.",
                        raw_content="EOQ = sqrt(2DS/H) minimizes total inventory cost.",
                        original_score=0.70,
                        rerank_score=0.85,
                        rank=2,
                        metadata={
                            "course_name": "SCM", "chapter_title": "Inventory",
                            "page_start": 12, "page_end": 12,
                            "chunk_type": "formula", "file_type": "pdf",
                            "filename": "scm_notes.pdf",
                        },
                    ),
                ]

                assembled_context = _real_context_builder.build(
                    chunks=reranked_chunks,
                    template=list(ContextTemplate)[0],
                    pipeline_name="learning",
                )

                return OrchestratorResult(
                    assembled_context=assembled_context,
                    confidence=ConfidenceResult(
                        score=0.87,
                        level=RetrievalConfidenceLevel.HIGH,
                        action="proceed",
                        feature_scores={},
                    ),
                    pipeline_name="learning",
                    routing_decision="direct",
                    total_time_ms=100.0,
                    candidates_retrieved=5,
                )

        class MockGenerationOrchestrator:
            """Fakes only the live LLM call. Citations are built from the
            request's actual chunks (what LearningController._convert_
            retrieved_chunks() produced), so a wrong location_type or empty
            content on any chunk surfaces here rather than being masked."""

            def generate(self, request):
                citations = [
                    Citation(
                        index=i,
                        chunk_id=chunk.chunk_id,
                        course_name=chunk.course_name,
                        chapter_title=chunk.chapter_title,
                        location_type=chunk.location_type,
                        location_start=chunk.location_start,
                        location_end=chunk.location_end,
                    )
                    for i, chunk in enumerate(request.chunks)
                ]
                return GenerationResponse(
                    answer="Inventory refers to the stock of goods and materials a business holds.",
                    mode=request.mode,
                    answer_format=AnswerFormat.MARKDOWN,
                    citations=citations,
                    is_grounded=True,
                    grounding_confidence=0.9,
                    retrieval_metadata=request.retrieval_metadata,
                    model_info=ModelInfo(provider="mock", model_name="mock-model"),
                    usage=UsageStats(input_tokens=80, output_tokens=20, total_tokens=100),
                    generation_time_ms=50.0,
                    total_time_ms=60.0,
                    request_id=request.request_id,
                    generation_id="gen-mock-1",
                )

        controller = LearningController(
            session_manager=session_manager,
            retrieval_orchestrator=MockRetrievalOrchestrator(),
            generation_orchestrator=MockGenerationOrchestrator(),
            adaptive_engine=adaptive,
        )
        
        # Test 1: Start learning
        print(f"\n{'─' * 50}")
        print("Test 1: Start Learning Session")
        profile = session_manager.get_or_create_profile("student-1", "Alice")
        result = controller.start_learning(
            profile,
            topic_id="topic_inventory",
            topic_name="Inventory Management",
            concept="Types of Inventory",
        )
        print(f"   Session ID: {result['session_id']}")
        print(f"   Topic: {result['topic_name']}")
        print(f"   Mode: {result['mode']}")
        assert "explanation" in result, "No explanation generated — retrieval→generation bridge failed"
        explanation = result["explanation"]
        ctx_answer = explanation["context_aware"]
        simple_answer = explanation["simple_explanation"]
        print(f"   Context-aware: {ctx_answer['answer'][:80]}...")
        print(f"   Simple: {simple_answer['answer'][:80]}...")

        # Assert against the REAL retrieval contract, not eyeballed prints:
        # this is exactly the path that used to raise AttributeError before
        # the retrieval→learning contract fix (Audit_phase4.md Finding #1).
        assert ctx_answer.get("answer") and simple_answer.get("answer"), "Dual explanation bridge broken"
        assert not ctx_answer.get("error") and not simple_answer.get("error")
        citations = ctx_answer["citations"]
        assert len(citations) == 2, f"Expected 2 real citations from the 2 retrieved chunks, got {len(citations)}"
        assert len(simple_answer["citations"]) == 2, "Simple-explanation branch should also carry real citations"
        # Assembly order is not guaranteed (ContextBuilder groups by
        # section), so compare as a set rather than by position.
        locations = {c["location"] for c in citations}
        assert locations == {"Slide 5", "Page 12"}, (
            f"Expected one Slide and one Page citation from the two mixed-source chunks, got: {citations} "
            f"(this is the exact bug where 'formatted' used to hardcode 'Slide' regardless of source type)"
        )
        formatted = {c["formatted"] for c in citations}
        assert formatted == {"[SCM | Inventory | Slide 5]", "[SCM | Inventory | Page 12]"}, formatted
        print(f"   ✅ Citations correctly distinguish Slide vs Page per source: {sorted(formatted)}")

        # Test 2: Ask question
        print(f"\n{'─' * 50}")
        print("Test 2: Ask Question")
        answer = controller.ask_question(profile, "What are the main types of inventory?")
        print(f"   Query: {answer['query']}")
        print(f"   Follow-up: {answer['is_followup']}")
        print(f"   Context-aware: {answer['context_aware']['answer'][:80]}...")
        assert not answer.get("error"), f"ask_question returned an error: {answer.get('error')}"
        assert answer["context_aware"]["is_grounded"] is True
        assert answer["simple_explanation"]["is_grounded"] is True
        assert len(answer["context_aware"]["citations"]) == 2, "ask_question should also route through the real retrieval contract"
        assert len(answer["simple_explanation"]["citations"]) == 2

        # Test 3: Follow-up question
        print(f"\n{'─' * 50}")
        print("Test 3: Follow-up Question")
        followup = controller.ask_question(profile, "Why?")
        print(f"   Query: {followup['query']}")
        print(f"   Follow-up: {followup['is_followup']}")
        
        # Test 4: Switch mode
        print(f"\n{'─' * 50}")
        print("Test 4: Switch Mode")
        switch = controller.switch_mode(profile, LearningMode.SIMPLE_EXPLANATION)
        print(f"   Previous: {switch['previous_mode']}")
        print(f"   Current: {switch['current_mode']}")
        
        # Test 5: Confusion detection
        print(f"\n{'─' * 50}")
        print("Test 5: Confusion Detection")
        confused = controller.ask_question(profile, "I don't understand this at all")
        print(f"   Confusion detected: {confused.get('confusion_detected', False)}")
        
        # Test 6: Record quiz
        print(f"\n{'─' * 50}")
        print("Test 6: Record Quiz Results")
        quiz_result = controller.record_quiz_result(
            profile, "topic_inventory", [0.8, 0.9, 0.85]
        )
        print(f"   Previous mastery: {quiz_result['previous_mastery']:.2f}")
        print(f"   New mastery: {quiz_result['new_mastery']:.2f}")
        print(f"   Proficiency: {quiz_result['proficiency']}")
        
        # Test 7: End session
        print(f"\n{'─' * 50}")
        print("Test 7: End Session")
        summary = controller.end_learning(profile)
        print(f"   Questions: {summary['questions_asked']}")
        print(f"   Duration: {summary['duration_minutes']}min")

        # Test 7b: Concept-level learning flow
        print(f"\n{'─' * 50}")
        print("Test 7b: Concept-Level Learning Flow")
        concept_topic = session_manager.get_or_create_topic_mastery(
            profile,
            topic_id="topic_warehousing",
            topic_name="Warehouse Operations",
            chapter="Logistics",
            course="SCM",
            concepts=[{"concept_name": "Layout"}, {"concept_name": "Picking"}],
        )
        first_concept = concept_topic.concepts[0]
        result2 = controller.start_learning(
            profile,
            topic_id="topic_warehousing",
            topic_name="Warehouse Operations",
            concept_id=first_concept.concept_id,
        )
        print(f"   Started on concept: {result2['concept_id']}")
        assert result2["concept_id"] == first_concept.concept_id

        mark_result = controller.mark_concept_understood(profile, "topic_warehousing")
        print(f"   Marked understood: {mark_result['concept_id']}, next: {mark_result['next_concept']}")
        assert mark_result["concept_id"] == first_concept.concept_id
        assert mark_result["topic_completed"] is False
        assert mark_result["next_concept"]["concept_name"] == "Picking"

        switch_result = controller.switch_concept(profile, mark_result["next_concept"]["concept_id"])
        print(f"   Switched to concept: {switch_result['concept_name']}")
        assert switch_result["concept_name"] == "Picking"
        assert switch_result["explanation"]["context_aware"]["answer"]

        final_mark = controller.mark_concept_understood(profile, "topic_warehousing")
        print(f"   Topic completed: {final_mark['topic_completed']}")
        assert final_mark["topic_completed"] is True
        assert profile.topics["topic_warehousing"].status.value == "completed"
        controller.end_learning(profile)
        print("   ✅ Concept flow: start on concept → mark understood → next concept → switch → topic completed")

        # Test 8: No active session error
        print(f"\n{'─' * 50}")
        print("Test 8: No Session Error")
        error = controller.ask_question(profile, "What is safety stock?")
        print(f"   Error: {error.get('error', 'None')}")

        # Test 9: Marks-aware generation actually threads exam_pattern through
        print(f"\n{'─' * 50}")
        print("Test 9: Marks-Aware Generation")
        controller.start_learning(profile, topic_id="topic_inventory", topic_name="Inventory Management")
        marks_answer = controller.ask_question(profile, "What is EOQ?", marks=5)
        assert not marks_answer.get("error"), f"Marks-aware ask_question failed: {marks_answer.get('error')}"
        assert marks_answer["context_aware"]["answer"], "Marks-aware generation produced no answer"
        print("   ✅ ask_question(marks=5) generated successfully without breaking the normal path")

        built_pattern = controller._build_exam_pattern(profile, marks=5)
        assert built_pattern is not None and built_pattern.marks_per_question == 5
        assert controller._build_exam_pattern(profile, marks=None) is None, (
            "No marks and no stored exam_pattern should yield None — unmarked behavior must be unchanged"
        )
        print("   ✅ _build_exam_pattern: marks=5 -> real ExamPattern, no marks/no stored pattern -> None")
        controller.end_learning(profile)

        # Test 10: Exam-ready answers gracefully reports no sample questions
        # when none were uploaded (this mock setup has no document_service),
        # rather than erroring — matches the vision's "PYQ upload is optional"
        print(f"\n{'─' * 50}")
        print("Test 10: Exam-Ready Answers (no sample questions uploaded)")
        exam_ready = controller.get_exam_ready_answers(profile, "topic_inventory")
        print(f"   has_sample_questions: {exam_ready['has_sample_questions']}")
        print(f"   message: {exam_ready.get('message')}")
        assert exam_ready["has_sample_questions"] is False
        assert exam_ready["questions"] == []
        try:
            controller.get_exam_ready_answers(profile, "nonexistent_topic")
            print("   ❌ Should have raised for unknown topic")
        except ProfileValidationError:
            print("   ✅ Correctly raised for unknown topic")

        print(f"\n{'=' * 60}")
        print("✅ Learning Controller — All tests passed")
        print("=" * 60)
        
    finally:
        provider.close()
        os.unlink(temp_db)