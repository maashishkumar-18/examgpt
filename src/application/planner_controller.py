"""
Planner Controller
Generates personalized study plans from syllabus, topics, and exam context.

Responsibilities:
- Extract topic hierarchy from study materials
- Estimate topic weightage and difficulty
- Build prioritized topic sequence
- Create daily/weekly study schedules
- Adapt plans based on student progress

Composes:
- SessionManager (state)
- RetrievalOrchestrator (syllabus/topic extraction)
- GenerationOrchestrator (plan generation)
- AdaptiveEngine (priority scoring)

Architecture:
    API → PlannerController → RetrievalOrchestrator + GenerationOrchestrator
"""

import json
import uuid
import logging
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone, timedelta

from src.application.json_parsing import parse_json_array_response

from src.application.config import (
    StudentProfile,
    StudyPlan,
    PlanTopic,
    TopicMastery,
    TopicStatus,
    ProficiencyLevel,
    PlannerConfig,
    ExamStage,
)

from src.generation.config import (
    GenerationRequest,
    GenerationMode,
    RetrievalMetadata,
)

from src.application.session_manager import SessionManager
from src.application.adaptive_engine import AdaptiveEngine
from src.application.retrieval_bridge import convert_retrieved_chunks

from src.application.exceptions import (
    PlanGenerationError,
    ProfileValidationError,
)

logger = logging.getLogger(__name__)


# ============================================================================
# Planner Controller
# ============================================================================

class PlannerController:
    """
    Generates personalized study plans.
    
    Composes SessionManager, RetrievalOrchestrator, GenerationOrchestrator,
    and AdaptiveEngine to build structured study schedules.
    
    Usage:
        controller = PlannerController(session_manager, retrieval_orch, generation_orch)
        plan = controller.generate_plan(profile)
        next_topic = controller.get_next_topic(profile)
    """
    
    def __init__(
        self,
        session_manager: SessionManager,
        retrieval_orchestrator,
        generation_orchestrator,
        adaptive_engine: Optional[AdaptiveEngine] = None,
        config: Optional[PlannerConfig] = None,
        document_service=None,
    ):
        """
        Initialize planner controller.

        Args:
            session_manager: SessionManager for state management
            retrieval_orchestrator: RetrievalOrchestrator for topic extraction
            generation_orchestrator: GenerationOrchestrator for plan generation
            adaptive_engine: AdaptiveEngine for priority scoring
            config: Planner configuration
            document_service: Optional document metadata service (duck-typed:
                any object with a list_documents(status, limit) method) used
                to resolve which Pinecone namespaces this profile's ingested
                documents live in, so topic extraction actually searches
                them. If omitted, retrieval falls back to the orchestrator's
                default namespace.
        """
        self.session_manager = session_manager
        self.retrieval = retrieval_orchestrator
        self.generation = generation_orchestrator
        self.adaptive = adaptive_engine or AdaptiveEngine()
        self.config = config or PlannerConfig()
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

    # ========================================================================
    # Plan Generation
    # ========================================================================
    
    def generate_plan(
        self,
        profile: StudentProfile,
        exam_date: Optional[datetime] = None,
    ) -> StudyPlan:
        """
        Generate a personalized study plan.
        
        Args:
            profile: Student profile
            exam_date: Target exam date (uses profile.exam_date if None)
            
        Returns:
            StudyPlan with ordered topics and schedule
            
        Raises:
            PlanGenerationError: If plan generation fails
        """
        target_date = exam_date or profile.exam_date
        # profile.exam_date is always normalized to UTC-aware (Exam.__post_init__),
        # but a caller-supplied exam_date (e.g. from an API request parsed from a
        # bare "YYYY-MM-DD" with no offset) may be naive. Normalize once, here,
        # rather than requiring every downstream consumer (_score_topics,
        # _build_daily_schedule, etc.) to defensively re-check — a naive value
        # reaching a comparison against an aware datetime raises TypeError.
        if target_date and target_date.tzinfo is None:
            target_date = target_date.replace(tzinfo=timezone.utc)

        # Step 1: Extract topics from study materials
        topics = self._extract_topics(profile)
        
        if not topics:
            raise PlanGenerationError(
                "No topics found. Upload study materials or add topics manually."
            )
        
        # Step 2: Estimate weightage and difficulty for each topic
        scored_topics = self._score_topics(topics, profile, target_date)
        
        # Step 3: Sort by priority score
        scored_topics.sort(key=lambda t: t["priority_score"], reverse=True)
        
        # Step 4: Build plan topics
        plan_topics = []
        for i, topic_data in enumerate(scored_topics):
            plan_topic = PlanTopic(
                topic_id=topic_data["topic_id"],
                order_index=i,
                estimated_hours=topic_data.get("estimated_hours", 1.0),
                priority_score=topic_data["priority_score"],
            )
            plan_topics.append(plan_topic)
            
            # Ensure topic mastery record exists
            self.session_manager.get_or_create_topic_mastery(
                profile,
                topic_id=topic_data["topic_id"],
                topic_name=topic_data["topic_name"],
                chapter=topic_data.get("chapter", ""),
                course=topic_data.get("course", ""),
                concepts=topic_data.get("concepts", []),
            )
            
            # Update weightage and difficulty in mastery record
            if topic_data["topic_id"] in profile.topics:
                profile.topics[topic_data["topic_id"]].weightage = topic_data.get("weightage", 0.0)
                profile.topics[topic_data["topic_id"]].difficulty = topic_data.get("difficulty", 0.5)
                profile.topics[topic_data["topic_id"]].estimated_hours = topic_data.get("estimated_hours", 1.0)
        
        # Step 5: Build daily schedule
        daily_schedule = self._build_daily_schedule(plan_topics, target_date)

        # Step 6: Build weekly goals — derived from the daily schedule so it
        # can never diverge from (or drop topics relative to) what the daily
        # schedule actually contains
        weekly_goals = self._build_weekly_goals(daily_schedule)
        
        # Step 7: Create plan
        plan = StudyPlan(
            plan_id=str(uuid.uuid4())[:8],
            profile_id=profile.profile_id,
            created_at=datetime.now(timezone.utc),
            target_exam_date=target_date,
            topics=plan_topics,
            daily_schedule=daily_schedule,
            weekly_goals=weekly_goals,
        )
        
        # Activate the plan and persist — set_active_plan() only mutates
        # profile.active_study_plan in memory; without this, the plan (and
        # the topic mastery records _extract_topics/_score_topics just
        # created) would vanish on restart.
        self.session_manager.set_active_plan(profile, plan)
        self.session_manager.save_profile(profile)

        logger.info(
            f"Generated plan '{plan.plan_id}': "
            f"{plan.total_topics} topics, "
            f"{plan.total_estimated_hours:.1f} hours estimated"
        )
        
        return plan
    
    def get_next_topic(self, profile: StudentProfile) -> Optional[Dict[str, Any]]:
        """
        Get the next topic to study based on the active plan.
        
        Args:
            profile: Student profile
            
        Returns:
            Dict with topic info or None if all topics completed
        """
        # Use adaptive engine recommendation
        recommendation = self.adaptive.recommend_next_topic(profile)
        
        if recommendation is None:
            return None
        
        return {
            "topic_id": recommendation.topic_id,
            "topic_name": recommendation.topic_name,
            "chapter": recommendation.chapter,
            "course": recommendation.course,
            "mastery": recommendation.mastery_score,
            "status": recommendation.status.value,
            "weightage": recommendation.weightage,
            "difficulty": recommendation.difficulty,
            "estimated_hours": recommendation.estimated_hours,
        }
    
    def get_plan_progress(self, profile: StudentProfile) -> Dict[str, Any]:
        """
        Get progress summary for the active study plan.
        
        Args:
            profile: Student profile
            
        Returns:
            Dict with progress metrics
        """
        plan = profile.active_study_plan
        if not plan:
            return {"error": "No active study plan"}
        
        stats = profile.stats
        
        return {
            "plan_id": plan.plan_id,
            "progress_percentage": round(plan.progress_percentage, 1),
            "total_topics": plan.total_topics,
            "total_hours": round(plan.total_estimated_hours, 1),
            "topics_completed": stats.total_topics_completed,
            "topics_mastered": stats.topics_mastered,
            "topics_in_progress": stats.topics_in_progress,
            "topics_not_started": stats.topics_not_started,
            "average_mastery": round(stats.average_mastery_score, 2),
            "readiness": round(self.adaptive.compute_readiness_score(profile), 2),
            "estimated_completion": self.adaptive.estimate_completion_date(profile),
        }

    # ========================================================================
    # Self-Assessment (optional, gates PLANNING → LEARNING)
    # ========================================================================

    def get_self_assessment_questions(self, profile: StudentProfile) -> List[Dict[str, Any]]:
        """
        One fixed Likert-scale question per topic in the active plan:
        "How would you rate your current knowledge of <topic>?"

        The question format is fixed/deterministic (not LLM-generated —
        there's nothing per-topic to generate beyond the topic name
        itself), so this only needs the plan's topic list.

        Args:
            profile: Student profile

        Returns:
            List of {topic_id, topic_name, chapter} dicts, one per topic

        Raises:
            PlanGenerationError: If no plan/topics exist yet
        """
        if not profile.topics:
            raise PlanGenerationError(
                "No topics to self-assess. Generate a study plan first."
            )
        return [
            {"topic_id": tid, "topic_name": t.topic_name, "chapter": t.chapter}
            for tid, t in profile.topics.items()
        ]

    def submit_self_assessment(
        self,
        profile: StudentProfile,
        answers: Dict[str, int],
    ) -> Dict[str, Any]:
        """
        Record self-assessment answers, seed each answered topic's
        mastery/proficiency from them, advance the Exam past the
        self-assessment stage, and re-prioritize the plan so study order
        reflects self-reported weakness (topics not answered keep
        whatever mastery they already had — self-assessment is optional
        per-topic, not just optional overall).

        Args:
            profile: Student profile
            answers: {topic_id: level} — level is 1 (never studied)
                through 5 (mastered)

        Returns:
            Dict summarizing what was recorded and the re-scored plan

        Raises:
            ProfileValidationError: If a topic_id doesn't exist, or a
                level is outside 1-5
        """
        for topic_id, level in answers.items():
            if topic_id not in profile.topics:
                raise ProfileValidationError(f"Topic '{topic_id}' not found in profile")
            try:
                mastery_score, proficiency = self.adaptive.mastery_from_self_assessment(level)
            except ValueError as e:
                raise ProfileValidationError(str(e))
            self.session_manager.update_mastery(
                profile, topic_id, mastery_score=mastery_score, proficiency=proficiency
            )

        self._advance_past_self_assessment(profile)

        # Re-score plan order using the mastery data self-assessment just
        # seeded — _extract_topics() reuses the already-extracted topics
        # (profile.topics is non-empty), so this only re-runs _score_topics()
        # and rebuilds the schedule, not the LLM extraction step.
        plan = self.generate_plan(profile, exam_date=profile.exam_date)

        return {
            "topics_assessed": len(answers),
            "plan_id": plan.plan_id,
        }

    def skip_self_assessment(self, profile: StudentProfile) -> None:
        """Advance past the self-assessment stage without recording any
        answers — planning proceeds on weightage/difficulty alone, per
        the vision's "self-assessment is optional" requirement."""
        self._advance_past_self_assessment(profile)
        self.session_manager.save_profile(profile)

    def _advance_past_self_assessment(self, profile: StudentProfile) -> None:
        exam = profile.active_exam
        if exam and exam.current_stage in (ExamStage.PLANNING, ExamStage.SELF_ASSESSMENT):
            exam.current_stage = ExamStage.LEARNING

    # ========================================================================
    # Topic Extraction & Scoring
    # ========================================================================
    
    def _extract_topics(self, profile: StudentProfile) -> List[Dict[str, Any]]:
        """
        Extract topics — from an uploaded syllabus if one exists for this
        Exam, otherwise derived from study material via retrieval.

        This is an explicit branch (not "always derive when profile.topics
        is empty"): a syllabus document declares the topic structure
        directly and should be trusted over an LLM's inference from raw
        study material, per the vision's "if syllabus is available, build
        the plan from it; otherwise derive it" requirement.

        Args:
            profile: Student profile

        Returns:
            List of topic dicts with name, chapter, course
        """
        # If profile already has topics, use those
        if profile.topics:
            return [
                {
                    "topic_id": tid,
                    "topic_name": t.topic_name,
                    "chapter": t.chapter,
                    "course": t.course,
                    "weightage": t.weightage,
                    "difficulty": t.difficulty,
                    "estimated_hours": t.estimated_hours,
                    "concepts": [
                        {"concept_name": c.concept_name} for c in t.concepts
                    ],
                }
                for tid, t in profile.topics.items()
            ]

        syllabus_namespaces = self._resolve_namespaces(profile.active_exam_id, document_type="syllabus")
        if syllabus_namespaces:
            topics = self._run_topic_extraction(
                namespaces=syllabus_namespaces,
                retrieval_query="List the complete syllabus structure: every topic, chapter, and subtopic it declares.",
                generation_query=(
                    "This context is the official course syllabus. Extract its EXACT topic/chapter "
                    "structure as declared — do not infer, reorganize, or add topics beyond what the "
                    "syllabus lists. Break each topic down into the subtopics/concepts the syllabus "
                    "itself specifies. If the syllabus only lists a chapter-level heading with no further "
                    "breakdown and that heading covers one narrow idea, keep it as a single concept rather "
                    "than inventing subdivisions — only split further where the syllabus's own stated scope "
                    "clearly spans multiple distinct, substantively different ideas."
                ),
                source="syllabus",
            )
            if topics:
                self._set_syllabus_record(profile, topics, source="uploaded")
                return topics
            logger.warning(
                "Syllabus document present but extraction failed; falling back to study-material derivation."
            )

        material_namespaces = self._resolve_namespaces(profile.active_exam_id)
        topics = self._run_topic_extraction(
            namespaces=material_namespaces,
            retrieval_query="List all topics and chapters covered in the study materials. Include subtopics.",
            generation_query=(
                "Extract every topic covered in this study material. Break a topic into multiple "
                "concepts only where the material itself covers multiple distinct, separately-"
                "explainable sub-ideas with real supporting content behind each one — otherwise keep "
                "the topic as a single concept rather than manufacturing a split."
            ),
            source="derived",
        )
        if topics:
            self._set_syllabus_record(profile, topics, source="derived")
        return topics

    def _set_syllabus_record(
        self, profile: StudentProfile, topics: List[Dict[str, Any]], source: str
    ) -> None:
        """Populate profile.syllabus (previously a declared-but-dead field)
        so it reflects whichever path produced the plan's topic structure."""
        profile.syllabus = {
            "source": source,  # "uploaded" (from a syllabus doc) or "derived" (from study material)
            "topics": [
                {"topic_name": t["topic_name"], "chapter": t.get("chapter", "")}
                for t in topics
            ],
        }

    def _run_topic_extraction(
        self,
        namespaces: List[str],
        retrieval_query: str,
        generation_query: str,
        source: str,
    ) -> List[Dict[str, Any]]:
        """
        Shared retrieval + generation + retry-on-malformed-JSON logic for
        turning a namespace's content into a topic list. Used by both the
        syllabus branch and the study-material-derivation fallback in
        _extract_topics() — they differ only in which namespaces they
        search and how the extraction is framed to the LLM.

        Args:
            namespaces: Namespaces to search (syllabus-only, or all study material)
            retrieval_query: Query used for the retrieval step
            generation_query: Instruction given to the LLM for parsing the
                retrieved context into topics
            source: "syllabus" or "derived" — only used for logging

        Returns:
            List of topic dicts with name, chapter, course, concepts —
            empty list if retrieval/generation/parsing didn't produce
            usable topics
        """
        try:
            from src.retrieval.query_rewriter import ConversationState
            from src.retrieval.pipelines import PLANNER_PIPELINE

            retrieval_state = ConversationState(session_id="planner")

            result = self.retrieval.retrieve(
                query=retrieval_query,
                pipeline_config=PLANNER_PIPELINE,
                conversation_state=retrieval_state,
                namespace=namespaces or "default",
            )

            if not result.is_ready_for_generation:
                return []

            # Use generation to parse topics — built from the retrieval
            # layer's real per-chunk data (course/chapter/location per
            # source), not a single synthetic chunk wrapping the
            # pre-assembled text. See src.application.retrieval_bridge.
            chunks = convert_retrieved_chunks(result)

            retrieval_metadata = RetrievalMetadata(
                confidence_score=result.confidence.score,
                confidence_level=result.confidence.level,
                retrieval_time_ms=result.total_time_ms,
                total_chunks_retrieved=result.candidates_retrieved,
                namespace="",
            )

            gen_request = GenerationRequest(
                request_id=f"extract_topics_{source}",
                query=generation_query,
                mode=GenerationMode.TOPIC_EXTRACTION,
                chunks=chunks,
                retrieval_metadata=retrieval_metadata,
            )

            gen_response = self.generation.generate(gen_request)
            parsed = self._parse_topics_response(gen_response.answer)

            if parsed is None:
                # The strict-JSON prompt still occasionally slips in
                # prose or fences — retry once, showing the model its
                # own malformed output so it can self-correct.
                logger.warning(
                    f"Topic extraction ({source}) returned invalid JSON; retrying once."
                )
                retry_request = GenerationRequest(
                    request_id=f"extract_topics_{source}_retry",
                    query=(
                        "Your previous response was not valid JSON:\n\n"
                        f"{gen_response.answer}\n\n"
                        "Return ONLY the corrected JSON array as specified "
                        "in the system instructions — no markdown fences, "
                        "no commentary."
                    ),
                    mode=GenerationMode.TOPIC_EXTRACTION,
                    chunks=chunks,
                    retrieval_metadata=retrieval_metadata,
                )
                retry_response = self.generation.generate(retry_request)
                parsed = self._parse_topics_response(retry_response.answer)

            if not parsed:
                return []

            return [
                {
                    "topic_id": f"topic_{i:03d}",
                    "topic_name": (
                        t.get("topic_name")
                        or t.get("chapter")
                        or f"Untitled Topic {i + 1}"
                    ),
                    "chapter": t.get("chapter", ""),
                    "course": t.get("course", ""),
                    "concepts": [
                        {"concept_name": c.get("concept_name", "")}
                        for c in t.get("concepts", [])
                        if isinstance(c, dict) and c.get("concept_name")
                    ],
                }
                for i, t in enumerate(parsed)
                if isinstance(t, dict)
            ]

        except Exception as e:
            logger.warning(f"Topic extraction ({source}) via retrieval failed: {e}")
            return []

    def _parse_topics_response(self, raw: str) -> Optional[List[Dict[str, Any]]]:
        """Parse a topic-extraction LLM response into a list of topic dicts.
        See json_parsing.parse_json_array_response for the shared fence-
        stripping/parse-failure handling this delegates to."""
        return parse_json_array_response(raw)


    def _score_topics(
        self,
        topics: List[Dict[str, Any]],
        profile: StudentProfile,
        exam_date: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        """
        Score topics by priority using configurable weights (see
        PlannerConfig's docstring for the full formula).

        Higher score = study sooner. Two factors are topic-relative,
        computed once per call rather than per-topic: `topic_size` is
        normalized against the largest topic in *this* batch (so "big"
        is relative to the current plan, not an arbitrary fixed cap), and
        `urgency_intensity` is derived once from days-remaining-until-exam
        and then applied per-topic scaled by that topic's own weakness —
        the mechanism that makes weak topics get pushed earlier as the
        exam date approaches, without needing per-topic date logic.

        Args:
            topics: List of topic dicts
            profile: Student profile
            exam_date: Target exam date, if set — drives the urgency term

        Returns:
            Topics with priority_score added
        """
        w_weightage = self.config.weightage_weight
        w_difficulty = self.config.difficulty_weight
        w_proficiency = self.config.proficiency_weight
        w_size = self.config.topic_size_weight
        w_urgency = self.config.urgency_weight

        # Compute hours up front — topic_size is relative to this batch's
        # own max, so every topic needs every other topic's hours first.
        for topic in topics:
            topic["estimated_hours"] = self._estimate_hours(topic)
        max_hours = max((t["estimated_hours"] for t in topics), default=1.0) or 1.0

        pyq_mentions = self._count_pyq_mentions(profile, topics)
        urgency_intensity = self._compute_urgency_intensity(exam_date)

        for topic in topics:
            # Estimate weightage if not set
            weightage = topic.get("weightage", 0.0)
            if weightage == 0.0:
                weightage = self._estimate_weightage(topic, pyq_mentions)

            # Estimate difficulty if not set
            difficulty = topic.get("difficulty", 0.5)
            if difficulty == 0.0:
                difficulty = self._estimate_difficulty(topic)

            # Get current mastery
            mastery = 0.0
            tid = topic["topic_id"]
            if tid in profile.topics:
                mastery = profile.topics[tid].mastery_score

            weakness = 1.0 - mastery
            size_term = topic["estimated_hours"] / max_hours

            priority = (
                w_weightage * weightage
                # Harder topics are prioritized sooner — resolved in favor
                # of front-loading risk while there's still runway left,
                # rather than saving the hardest material for last.
                + w_difficulty * difficulty
                + w_proficiency * weakness
                + w_size * size_term
                # As the exam approaches, weak topics get an extra push
                # toward the front of the queue — a topic already mastered
                # (weakness≈0) gets none of this boost regardless of urgency.
                + w_urgency * urgency_intensity * weakness
            )

            topic["weightage"] = weightage
            topic["difficulty"] = difficulty
            topic["priority_score"] = round(priority, 4)

        return topics

    def _count_pyq_mentions(
        self, profile: StudentProfile, topics: List[Dict[str, Any]]
    ) -> Dict[str, int]:
        """
        Count how often each topic name appears across this Exam's
        uploaded sample-question/PYQ/assignment content — a real exam-
        weightage signal, not just a concept-count heuristic. One
        retrieval call for the whole plan (not one per topic).

        Returns {} if no sample-questions were uploaded for this Exam —
        weightage then falls back to the heuristic-only estimate, matching
        the vision's "sample questions are optional" requirement.
        """
        if not self.document_service:
            return {}

        sample_q_namespaces = self._resolve_namespaces(
            profile.active_exam_id, document_type="sample_questions"
        )
        if not sample_q_namespaces:
            return {}

        try:
            from src.retrieval.query_rewriter import ConversationState
            from src.retrieval.pipelines import PLANNER_PIPELINE

            result = self.retrieval.retrieve(
                query="List every question, problem, and topic covered in these sample/assignment/previous-year questions.",
                pipeline_config=PLANNER_PIPELINE,
                conversation_state=ConversationState(session_id="planner_pyq_weightage"),
                namespace=sample_q_namespaces,
            )
            if not result.is_ready_for_generation:
                return {}

            chunks = convert_retrieved_chunks(result)
            combined_text = " ".join(c.content for c in chunks).lower()
        except Exception as e:
            logger.warning(f"PYQ weightage signal unavailable: {e}")
            return {}

        return {
            topic["topic_name"].lower(): combined_text.count(topic["topic_name"].lower())
            for topic in topics
            if topic.get("topic_name")
        }

    @staticmethod
    def _compute_urgency_intensity(exam_date: Optional[datetime]) -> float:
        """
        0.0 when the exam is far off (or undated) rising linearly to 1.0
        once it's <=3 days away. Feeds the urgency term in _score_topics,
        which applies this scaled by each topic's own weakness.
        """
        if exam_date is None:
            return 0.0

        if exam_date.tzinfo is None:
            exam_date = exam_date.replace(tzinfo=timezone.utc)
        days_remaining = (exam_date - datetime.now(timezone.utc)).total_seconds() / 86400.0

        if days_remaining <= 3:
            return 1.0
        if days_remaining >= 30:
            return 0.0
        return round((30 - days_remaining) / 27, 4)

    def _estimate_weightage(
        self,
        topic: Dict[str, Any],
        pyq_mentions: Optional[Dict[str, int]] = None,
    ) -> float:
        """
        Estimate exam weightage for a topic.

        Based on (in order of how much signal is actually available):
        - PYQ/sample-question mention frequency, when sample questions
          were uploaded for this Exam (real evidence of exam importance)
        - Number of subtopics and topic name keywords (heuristic fallback,
          always computed as a baseline even when PYQ data exists)

        Args:
            topic: Topic dict
            pyq_mentions: {topic_name.lower(): mention_count} from
                _count_pyq_mentions(), or None/{} if no sample questions
                were uploaded for this Exam

        Returns:
            Estimated weightage (0.0-1.0)
        """
        concepts = topic.get("concepts", [])
        num_concepts = len(concepts) if isinstance(concepts, list) else 0

        # More concepts → higher weightage
        base = min(1.0, num_concepts / 10.0)

        # Boost for key topics
        name_lower = topic.get("topic_name", "").lower()
        high_weight_keywords = ["fundamental", "core", "essential", "important", "key"]
        if any(kw in name_lower for kw in high_weight_keywords):
            base = min(1.0, base + 0.2)

        base = max(0.1, base)

        if pyq_mentions:
            # 3+ mentions across the uploaded PYQs/assignments is treated
            # as maximum weightage signal from that source.
            mentions = pyq_mentions.get(name_lower, 0)
            pyq_signal = min(1.0, mentions / 3.0)
            return round(0.5 * base + 0.5 * pyq_signal, 4)

        return base

    def _estimate_difficulty(self, topic: Dict[str, Any]) -> float:
        """
        Estimate topic difficulty.

        Args:
            topic: Topic dict

        Returns:
            Estimated difficulty (0.0-1.0)
        """
        name_lower = topic.get("topic_name", "").lower()

        hard_keywords = ["advanced", "complex", "optimization", "algorithm", "theory"]
        easy_keywords = ["introduction", "basics", "overview", "fundamentals"]

        if any(kw in name_lower for kw in hard_keywords):
            return 0.8
        elif any(kw in name_lower for kw in easy_keywords):
            return 0.3

        return 0.5

    def _estimate_hours(self, topic: Dict[str, Any]) -> float:
        """
        Estimate study hours for a topic.

        Args:
            topic: Topic dict

        Returns:
            Estimated hours
        """
        concepts = topic.get("concepts", [])
        num_concepts = len(concepts) if isinstance(concepts, list) else 0

        # Base: 1 hour per topic, +0.5 per concept
        return 1.0 + (num_concepts * 0.5)
    
    # ========================================================================
    # Schedule Building
    # ========================================================================

    def _compute_topics_per_day(
        self,
        plan_topics: List[PlanTopic],
        exam_date: Optional[datetime],
    ) -> int:
        """
        How many topics to schedule per study day.

        Uses the configured default (PlannerConfig.max_topics_per_day)
        unless the exam is close enough that the default pace wouldn't
        finish every topic in time — then compresses the pace (more
        topics/day) so the plan actually fits, up to a 3x sanity cap
        beyond which cramming more into a day stops being realistic and
        the "schedule extends past exam_date" warning in
        _build_daily_schedule is the more honest signal.
        """
        base_per_day = max(1, self.config.max_topics_per_day)
        if not exam_date or not plan_topics:
            return base_per_day

        if exam_date.tzinfo is None:
            exam_date = exam_date.replace(tzinfo=timezone.utc)
        days_until_exam = (exam_date - datetime.now(timezone.utc)).days
        if days_until_exam <= 0:
            return base_per_day  # Exam is today/overdue — nothing to compress

        if self.config.include_weekend_buffer:
            full_weeks, remainder = divmod(days_until_exam, 7)
            available_study_days = full_weeks * 5 + min(remainder, 5)
        else:
            available_study_days = days_until_exam
        available_study_days = max(1, available_study_days)

        required_per_day = -(-len(plan_topics) // available_study_days)  # ceil division

        if required_per_day <= base_per_day:
            return base_per_day

        compressed = min(required_per_day, base_per_day * 3)
        logger.info(
            f"Compressing pace to {compressed} topics/day (from {base_per_day}) — "
            f"{len(plan_topics)} topics need to fit in ~{available_study_days} study day(s) "
            f"before the exam on {exam_date.strftime('%Y-%m-%d')}."
        )
        return compressed

    def _build_daily_schedule(
        self,
        plan_topics: List[PlanTopic],
        exam_date: Optional[datetime],
    ) -> List[Dict[str, Any]]:
        """
        Build a day-by-day study schedule.

        Rolls forward day by day, consuming up to `max_topics_per_day`
        topics from the front of the queue each study day (skipping
        weekends if configured), until every topic has been placed.
        This guarantees no topic is ever silently dropped — regardless of
        whether `len(plan_topics)` divides evenly into the available days,
        and regardless of how many days get skipped as weekends — unlike a
        fixed-day-count / fixed-index-window approach, which loses the
        remainder in both of those cases.

        The daily pace (topics/day) compresses automatically as `exam_date`
        approaches — see _compute_topics_per_day() — so a close exam date
        actually changes the schedule, not just triggers a warning. If
        even the compressed pace can't fit everything in time (capped at
        3x the configured default — beyond that, cramming more topics into
        a day stops being realistic), the schedule intentionally extends
        past the exam date (with a warning logged) rather than dropping
        topics to force-fit the deadline.

        Args:
            plan_topics: Ordered plan topics
            exam_date: Target exam date — drives pacing compression, and
                is used to warn if even the compressed pace won't fit

        Returns:
            List of daily schedule entries covering every topic in
            `plan_topics` exactly once
        """
        if not plan_topics:
            return []

        per_day = self._compute_topics_per_day(plan_topics, exam_date)

        schedule: List[Dict[str, Any]] = []
        current_date = datetime.now(timezone.utc)
        remaining = list(plan_topics)
        day_offset = 0

        # Safety cap: guarantees termination even under a pathological
        # config, without ever silently dropping a topic to do so.
        max_day_offset = max(730, len(plan_topics) * 14)

        while remaining and day_offset < max_day_offset:
            day_date = current_date + timedelta(days=day_offset)
            day_offset += 1

            # Skip weekends if configured — the topics simply roll to the
            # next study day instead of being dropped.
            if self.config.include_weekend_buffer and day_date.weekday() >= 5:
                continue

            day_topics, remaining = remaining[:per_day], remaining[per_day:]

            schedule.append({
                "date": day_date.strftime("%Y-%m-%d"),
                "day_of_week": day_date.strftime("%A"),
                "topics": [
                    {
                        "topic_id": t.topic_id,
                        "order": t.order_index,
                        "estimated_hours": t.estimated_hours,
                    }
                    for t in day_topics
                ],
                "total_hours": sum(t.estimated_hours for t in day_topics),
            })

        if remaining:
            # Unreachable in practice given max_day_offset above, but a loud
            # failure here is far preferable to a silently incomplete plan.
            raise PlanGenerationError(
                f"Failed to schedule {len(remaining)} topic(s) within "
                f"{max_day_offset} days — check planner configuration."
            )

        if exam_date and schedule:
            last_scheduled = datetime.strptime(
                schedule[-1]["date"], "%Y-%m-%d"
            ).replace(tzinfo=timezone.utc)
            if last_scheduled > exam_date:
                logger.warning(
                    f"Study plan needs {len(schedule)} study day(s) to cover all "
                    f"{len(plan_topics)} topics at {per_day}/day, which extends "
                    f"{(last_scheduled - exam_date).days} day(s) past the exam date "
                    f"({exam_date.strftime('%Y-%m-%d')}). No topics were dropped to "
                    f"fit the deadline — consider raising max_topics_per_day or "
                    f"default_daily_hours."
                )

        return schedule

    def _build_weekly_goals(
        self,
        daily_schedule: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """
        Summarize the daily schedule into weekly (Mon-Sun) goal entries.

        Derived from `daily_schedule` — the authoritative, already-complete
        source of truth — rather than re-slicing `plan_topics` with its own
        separate index math. This makes it structurally impossible for
        weekly goals to diverge from, or drop topics relative to, the daily
        schedule the student actually sees.

        Args:
            daily_schedule: Output of `_build_daily_schedule` — every topic
                appears in exactly one day entry

        Returns:
            List of weekly goal entries covering every topic in
            `daily_schedule` exactly once
        """
        if not daily_schedule:
            return []

        weeks: List[Dict[str, Any]] = []
        week_by_key: Dict[str, Dict[str, Any]] = {}

        for day in daily_schedule:
            day_date = datetime.strptime(day["date"], "%Y-%m-%d").replace(tzinfo=timezone.utc)
            week_start = day_date - timedelta(days=day_date.weekday())  # Monday
            week_key = week_start.strftime("%Y-%m-%d")

            week = week_by_key.get(week_key)
            if week is None:
                week = {
                    "week": len(weeks) + 1,
                    "start_date": week_key,
                    "end_date": (week_start + timedelta(days=6)).strftime("%Y-%m-%d"),
                    "topic_count": 0,
                    "total_hours": 0.0,
                    "topics": [],
                }
                week_by_key[week_key] = week
                weeks.append(week)

            for t in day["topics"]:
                week["topics"].append(t["topic_id"])
                week["total_hours"] += t["estimated_hours"]
            week["topic_count"] += len(day["topics"])

        return weeks


# ============================================================================
# Validation
# ============================================================================

if __name__ == "__main__":
    print("=" * 60)
    print("Planner Controller - Validation")
    print("=" * 60)
    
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

        # Built from REAL production contracts (see learning_controller.py's
        # __main__ for the rationale) so this validation exercises the same
        # real per-chunk conversion (retrieval_bridge.convert_retrieved_chunks)
        # _extract_topics() now uses, instead of masking it behind a single
        # hand-shaped fake chunk.
        from src.retrieval.context_builder import ContextBuilder
        from src.retrieval.reranker import RerankedChunk
        from src.retrieval.config import ContextTemplate, ConfidenceLevel as RetrievalConfidenceLevel
        from src.retrieval.orchestrator import OrchestratorResult
        from src.retrieval.confidence import ConfidenceResult

        _real_context_builder = ContextBuilder()

        class MockRetrievalOrchestrator:
            def retrieve(self, query, pipeline_config, conversation_state, namespace="default"):
                reranked_chunks = [
                    RerankedChunk(
                        chunk_id="c1",
                        content="Topics: Inventory Management, Warehousing, Transportation",
                        raw_content="Topics: Inventory Management, Warehousing, Transportation",
                        original_score=0.75,
                        rerank_score=0.88,
                        rank=1,
                        metadata={
                            "course_name": "SCM", "chapter_title": "Syllabus",
                            "page_start": 1, "page_end": 2,
                            "chunk_type": "topic_section", "file_type": "pdf",
                            "filename": "scm_syllabus.pdf",
                        },
                    ),
                ]

                assembled_context = _real_context_builder.build(
                    chunks=reranked_chunks,
                    template=list(ContextTemplate)[0],
                    pipeline_name="planner",
                )

                return OrchestratorResult(
                    assembled_context=assembled_context,
                    confidence=ConfidenceResult(
                        score=0.8, level=RetrievalConfidenceLevel.HIGH,
                        action="proceed", feature_scores={},
                    ),
                    pipeline_name="planner",
                    routing_decision="direct",
                    total_time_ms=50.0,
                    candidates_retrieved=5,
                )

        class MockGenerationOrchestrator:
            def generate(self, request):
                from types import SimpleNamespace
                import json
                def _concepts(*names):
                    return [{"concept_name": n} for n in names]

                topics = [
                    {"topic_name": "Inventory Basics", "chapter": "Inventory", "course": "SCM", "concepts": _concepts("Types", "Costs", "EOQ")},
                    {"topic_name": "Warehouse Operations", "chapter": "Logistics", "course": "SCM", "concepts": _concepts("Layout", "Picking", "Packing")},
                    {"topic_name": "Transportation Management", "chapter": "Logistics", "course": "SCM", "concepts": _concepts("Modes", "Routing", "Cost")},
                    {"topic_name": "Supply Chain Coordination", "chapter": "Advanced", "course": "SCM", "concepts": _concepts("Bullwhip", "CPFR", "VMI")},
                    {"topic_name": "Advanced Forecasting", "chapter": "Advanced", "course": "SCM", "concepts": _concepts("ARIMA", "ML Models", "Ensemble")},
                ]
                return SimpleNamespace(
                    answer=json.dumps(topics),
                    is_grounded=True,
                    citations=[],
                    model_info=SimpleNamespace(model_name="mock-model"),
                    usage=SimpleNamespace(total_tokens=100),
                )
        
        controller = PlannerController(
            session_manager=session_manager,
            retrieval_orchestrator=MockRetrievalOrchestrator(),
            generation_orchestrator=MockGenerationOrchestrator(),
            adaptive_engine=adaptive,
        )
        
        # Test 1: Generate plan
        print(f"\n{'─' * 50}")
        print("Test 1: Generate Study Plan")
        profile = session_manager.get_or_create_profile("student-1", "Alice")
        exam_date = datetime.now(timezone.utc) + timedelta(days=30)
        
        plan = controller.generate_plan(profile, exam_date=exam_date)
        print(f"   Plan ID: {plan.plan_id}")
        print(f"   Topics: {plan.total_topics}")
        print(f"   Total hours: {plan.total_estimated_hours:.1f}")
        print(f"   Progress: {plan.progress_percentage:.1f}%")
        
        # Test 2: Daily schedule
        print(f"\n{'─' * 50}")
        print("Test 2: Daily Schedule")
        print(f"   Days scheduled: {len(plan.daily_schedule)}")
        for day in plan.daily_schedule[:3]:
            print(f"   {day['date']} ({day['day_of_week']}): {len(day['topics'])} topics, {day['total_hours']:.1f}h")
        if len(plan.daily_schedule) > 3:
            print(f"   ... and {len(plan.daily_schedule) - 3} more days")
        
        # Test 3: Weekly goals
        print(f"\n{'─' * 50}")
        print("Test 3: Weekly Goals")
        for week in plan.weekly_goals:
            print(f"   Week {week['week']}: {week['topic_count']} topics, {week['total_hours']:.1f}h")
        
        # Test 4: Next topic
        print(f"\n{'─' * 50}")
        print("Test 4: Next Topic")
        next_topic = controller.get_next_topic(profile)
        if next_topic:
            print(f"   {next_topic['topic_name']} (mastery: {next_topic['mastery']:.2f})")
        
        # Test 5: Plan progress
        print(f"\n{'─' * 50}")
        print("Test 5: Plan Progress")
        progress = controller.get_plan_progress(profile)
        print(f"   Progress: {progress.get('progress_percentage', 0)}%")
        print(f"   Completed: {progress.get('topics_completed', 0)}")
        print(f"   In progress: {progress.get('topics_in_progress', 0)}")
        print(f"   Not started: {progress.get('topics_not_started', 0)}")
        print(f"   Readiness: {progress.get('readiness', 0):.2%}")
        
        # Test 6: Topic scoring
        print(f"\n{'─' * 50}")
        print("Test 6: Topic Priority Scoring")
        for plan_topic in plan.topics[:3]:
            print(f"   {plan_topic.topic_id}: priority={plan_topic.priority_score:.3f}")
        
        print(f"\n{'=' * 60}")
        print("✅ Planner Controller — All tests passed")
        print("=" * 60)
        
    finally:
        provider.close()
        os.unlink(temp_db)