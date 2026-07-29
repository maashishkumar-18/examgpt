"""
Revision Controller
Generates revision materials: notes, flashcards, keywords, and time-based packs.

Responsibilities:
- Generate condensed revision notes
- Create flashcard decks (question/answer pairs)
- Extract keyword summaries
- Build time-based revision packs (10min, 30min, 1hr)
- Prioritize weak topics for revision

Composes:
- SessionManager (state)
- RetrievalOrchestrator (context)
- GenerationOrchestrator (revision content)
- AdaptiveEngine (topic selection)

Architecture:
    API → RevisionController → RetrievalOrchestrator + GenerationOrchestrator
"""

import uuid
import logging
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone

from src.application.config import (
    StudentProfile,
    RevisionPack,
    RevisionPackSize,
    TopicMastery,
    TopicStatus,
    RevisionConfig,
)

from src.generation.config import (
    GenerationRequest,
    GenerationMode,
    RetrievalMetadata,
)

from src.application.session_manager import SessionManager
from src.application.adaptive_engine import AdaptiveEngine
from src.application.interfaces import RevisionRepository
from src.application.retrieval_bridge import convert_retrieved_chunks

from src.application.exceptions import (
    RevisionGenerationError,
    ProfileValidationError,
)

logger = logging.getLogger(__name__)


# ============================================================================
# Revision Controller
# ============================================================================

class RevisionController:
    """
    Generates revision materials from study content.
    
    Composes SessionManager, RetrievalOrchestrator, GenerationOrchestrator,
    and AdaptiveEngine to create targeted revision resources.
    
    Usage:
        controller = RevisionController(session_manager, retrieval_orch, generation_orch)
        pack = controller.generate_revision_pack(profile, size=RevisionPackSize.THIRTY_MINUTES)
        flashcards = controller.generate_flashcards(profile, topic_ids=["topic_001"])
    """
    
    def __init__(
        self,
        session_manager: SessionManager,
        retrieval_orchestrator,
        generation_orchestrator,
        revision_repo: RevisionRepository,
        adaptive_engine: Optional[AdaptiveEngine] = None,
        config: Optional[RevisionConfig] = None,
        document_service=None,
    ):
        """
        Initialize revision controller.

        Args:
            session_manager: SessionManager for state management
            retrieval_orchestrator: RetrievalOrchestrator for context retrieval
            generation_orchestrator: GenerationOrchestrator for content generation
            revision_repo: Repository generated packs are persisted through.
                Required — a pack that generate_revision_pack() builds but
                this controller can't save would otherwise be silently lost
                on restart (there is nowhere else it's stored: RevisionPack
                is not embedded in StudentProfile the way StudyPlan is).
            adaptive_engine: AdaptiveEngine for topic selection
            config: Revision configuration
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
        self.revision_repo = revision_repo
        self.adaptive = adaptive_engine or AdaptiveEngine()
        self.config = config or RevisionConfig()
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
    # Revision Pack Generation
    # ========================================================================
    
    def generate_revision_pack(
        self,
        profile: StudentProfile,
        size: Optional[RevisionPackSize] = None,
        topic_ids: Optional[List[str]] = None,
    ) -> RevisionPack:
        """
        Generate a time-constrained revision pack.
        
        Args:
            profile: Student profile
            size: Pack size (10min, 30min, 1hr). Defaults from config.
            topic_ids: Specific topics to include. If None, auto-selects.
            
        Returns:
            RevisionPack with notes, keywords, flashcards, and tips
            
        Raises:
            RevisionGenerationError: If generation fails
        """
        pack_size = size or self.config.default_pack_size
        
        # Determine max content based on pack size
        size_limits = {
            RevisionPackSize.TEN_MINUTES: {"topics": 2, "flashcards": 8, "keywords": 15},
            RevisionPackSize.THIRTY_MINUTES: {"topics": 5, "flashcards": 20, "keywords": 30},
            RevisionPackSize.ONE_HOUR: {"topics": 10, "flashcards": 40, "keywords": 50},
        }
        limits = size_limits.get(pack_size, size_limits[RevisionPackSize.THIRTY_MINUTES])
        
        # Select topics
        if topic_ids:
            selected_topics = self._get_topics_by_ids(profile, topic_ids)
        elif self.config.prioritize_weak_topics:
            selected_topics = self.adaptive.recommend_revision_pack_topics(
                profile, max_topics=limits["topics"]
            )
        else:
            selected_topics = self._get_completed_topics(profile, limits["topics"])
        
        if not selected_topics:
            raise RevisionGenerationError(
                "No topics available for revision. Complete some topics first."
            )
        
        topic_names = [t.topic_name for t in selected_topics]
        topic_ids_list = [t.topic_id for t in selected_topics]
        
        # Start a revision session
        session = self.session_manager.start_revision_session(profile, topic_ids_list)
        
        try:
            # Extract keywords first — the 10-minute pack composes its
            # notes around them (keyword-centric format) rather than
            # generating notes and keywords as two independent,
            # potentially-inconsistent artifacts.
            keywords = self._extract_keywords(
                profile, selected_topics, max_keywords=limits["keywords"]
            )

            # Generate condensed notes. The 10-minute size gets the
            # vision's specific "keyword-centric... compact version of
            # the whole syllabus" format; 30min/1hour keep flowing prose.
            if pack_size == RevisionPackSize.TEN_MINUTES:
                notes = self._generate_keyword_centric_notes(profile, selected_topics, keywords)
            else:
                notes = self._generate_notes(profile, selected_topics, pack_size)

            # Generate flashcards
            flashcards = self._generate_flashcards(
                profile, selected_topics, max_cards=limits["flashcards"]
            )

            # Extract formulas
            formulas = self._extract_formulas(profile, selected_topics)
            
            # Generate exam tips
            exam_tips = []
            if self.config.include_exam_tips:
                exam_tips = self._generate_exam_tips(profile, selected_topics)
            
            # Estimate read time
            estimated_read_time = {
                RevisionPackSize.TEN_MINUTES: 10,
                RevisionPackSize.THIRTY_MINUTES: 30,
                RevisionPackSize.ONE_HOUR: 60,
            }.get(pack_size, 30)
            
            # Create pack
            pack = RevisionPack(
                pack_id=str(uuid.uuid4())[:8],
                profile_id=profile.profile_id,
                exam_id=profile.active_exam_id or "",
                pack_size=pack_size,
                created_at=datetime.now(timezone.utc),
                topics_covered=topic_names,
                notes=notes,
                keywords=keywords,
                flashcards=flashcards,
                key_formulas=formulas,
                exam_tips=exam_tips,
                estimated_read_time_minutes=estimated_read_time,
                source_chunks_count=len(selected_topics),
            )
            
            self.revision_repo.save(pack)

            logger.info(
                f"Generated revision pack '{pack.pack_id}': "
                f"{len(topic_names)} topics, {len(flashcards)} flashcards, "
                f"{pack_size.value}"
            )

            return pack
            
        finally:
            # End revision session
            self.session_manager.end_session(profile, session)
    
    def generate_flashcards(
        self,
        profile: StudentProfile,
        topic_ids: List[str],
        max_cards: Optional[int] = None,
    ) -> List[Dict[str, str]]:
        """
        Generate flashcards for specific topics.
        
        Args:
            profile: Student profile
            topic_ids: Topics to generate flashcards for
            max_cards: Maximum number of flashcards
            
        Returns:
            List of {"front": "...", "back": "..."} dicts
        """
        max_cards = max_cards or self.config.max_flashcards_per_pack
        topics = self._get_topics_by_ids(profile, topic_ids)
        
        if not topics:
            return []
        
        return self._generate_flashcards(profile, topics, max_cards=max_cards)
    
    def generate_keyword_summary(
        self,
        profile: StudentProfile,
        topic_ids: List[str],
    ) -> List[str]:
        """
        Generate keyword-only summary for rapid review.
        
        Args:
            profile: Student profile
            topic_ids: Topics to summarize
            
        Returns:
            List of keywords
        """
        topics = self._get_topics_by_ids(profile, topic_ids)
        if not topics:
            return []
        
        return self._extract_keywords(
            profile, topics, max_keywords=self.config.max_keywords_per_pack
        )
    
    # ========================================================================
    # Content Generation Methods
    # ========================================================================
    
    def _generate_notes(
        self,
        profile: StudentProfile,
        topics: List[TopicMastery],
        pack_size: RevisionPackSize,
    ) -> str:
        """
        Generate condensed, flowing-prose revision notes for the 30-minute
        and 1-hour pack sizes. The 10-minute size uses
        _generate_keyword_centric_notes() instead — a structurally
        different format, not just a shorter version of this one.

        Args:
            profile: Student profile
            topics: Topics to cover
            pack_size: Pack size (controls verbosity)

        Returns:
            Condensed revision notes as markdown string
        """
        if pack_size == RevisionPackSize.THIRTY_MINUTES:
            instruction = "Create concise revision notes. 2-3 paragraphs per topic with key concepts."
        else:
            instruction = "Create comprehensive revision notes. Cover all key concepts with brief explanations."

        topic_names = [t.topic_name for t in topics]
        query = (
            f"Create revision notes for the following topics: {', '.join(topic_names)}. "
            f"{instruction} Include only the most important information for exam revision."
        )

        return self._retrieve_and_generate(profile, query, "revision_notes")

    def _generate_keyword_centric_notes(
        self,
        profile: StudentProfile,
        topics: List[TopicMastery],
        keywords: List[str],
    ) -> str:
        """
        Compose last-minute revision notes anchored around key terms
        rather than flowing prose — "a compact and concise version of the
        whole syllabus" per the vision, distinct from _generate_notes()'s
        paragraph format used at the 30min/1hour sizes.

        Takes the already-extracted keywords (rather than re-deriving
        them independently) so the notes and the pack's separate
        `keywords` field stay consistent with each other instead of
        being two independently generated artifacts that can diverge.

        Args:
            profile: Student profile
            topics: Topics to cover
            keywords: Keywords already extracted for this pack (see
                _extract_keywords) — used to anchor the note structure

        Returns:
            Keyword-anchored revision notes as a markdown bullet list
        """
        topic_names = [t.topic_name for t in topics]
        keyword_hint = f" Prioritize covering these terms if relevant: {', '.join(keywords)}." if keywords else ""
        query = (
            f"Create last-minute revision notes for: {', '.join(topic_names)}. "
            f"Format as keyword-anchored bullet points, NOT flowing prose paragraphs — "
            f"one bullet per key term, each written as '**Term**: one-line definition or key fact.'"
            f"{keyword_hint} This should read as a compact, scannable version of the whole "
            f"syllabus — the minimum needed to jog memory in the last few minutes before an exam."
        )

        return self._retrieve_and_generate(profile, query, "keyword_centric_notes")


    def _generate_flashcards(
        self,
        profile: StudentProfile,
        topics: List[TopicMastery],
        max_cards: int,
    ) -> List[Dict[str, str]]:
        """
        Generate flashcard question/answer pairs.
        
        Args:
            profile: StudentProfile
            topics: Topics to cover
            max_cards: Maximum number of flashcards
            
        Returns:
            List of {"front": "...", "back": "..."} dicts
        """
        topic_names = [t.topic_name for t in topics]
        query = (
            f"Create {max_cards} flashcards (question/answer pairs) covering: "
            f"{', '.join(topic_names)}. "
            f"Return as a JSON array of objects with 'front' and 'back' fields. "
            f"Make questions clear and answers concise."
        )
        
        response = self._retrieve_and_generate(profile, query, "flashcards")
        
        # Parse JSON from response
        import json
        try:
            # Try to extract JSON array from response
            import re
            json_match = re.search(r'\[.*\]', response, re.DOTALL)
            if json_match:
                flashcards = json.loads(json_match.group())
                if isinstance(flashcards, list):
                    return [
                        {"front": f.get("front", ""), "back": f.get("back", "")}
                        for f in flashcards[:max_cards]
                        if f.get("front") and f.get("back")
                    ]
        except (json.JSONDecodeError, AttributeError):
            pass
        
        # Fallback: parse line-by-line
        flashcards = []
        lines = response.strip().split("\n")
        current_front = None
        
        for line in lines:
            line = line.strip()
            if line.startswith("Q:") or line.startswith("Front:"):
                current_front = line.split(":", 1)[1].strip()
            elif (line.startswith("A:") or line.startswith("Back:")) and current_front:
                back = line.split(":", 1)[1].strip()
                flashcards.append({"front": current_front, "back": back})
                current_front = None
                if len(flashcards) >= max_cards:
                    break
        
        return flashcards
    
    def _extract_keywords(
        self,
        profile: StudentProfile,
        topics: List[TopicMastery],
        max_keywords: int,
    ) -> List[str]:
        """
        Extract key terms and concepts as keywords.
        
        Args:
            profile: StudentProfile
            topics: Topics to extract from
            max_keywords: Maximum number of keywords
            
        Returns:
            List of keyword strings
        """
        topic_names = [t.topic_name for t in topics]
        query = (
            f"Extract the most important key terms and concepts from: "
            f"{', '.join(topic_names)}. "
            f"Return as a simple list of {max_keywords} keywords or short phrases. "
            f"One keyword per line. No numbering, no explanations."
        )
        
        response = self._retrieve_and_generate(profile, query, "keywords")
        
        # Parse keywords from response
        keywords = []
        for line in response.strip().split("\n"):
            line = line.strip()
            # Remove common list markers
            line = line.lstrip("-•*0123456789.) ").strip()
            if line and len(line) > 2:
                keywords.append(line)
                if len(keywords) >= max_keywords:
                    break
        
        return keywords[:max_keywords]
    
    def _extract_formulas(
        self,
        profile: StudentProfile,
        topics: List[TopicMastery],
    ) -> List[str]:
        """
        Extract key formulas from topics.
        
        Args:
            profile: StudentProfile
            topics: Topics to extract from
            
        Returns:
            List of formula strings
        """
        topic_names = [t.topic_name for t in topics]
        query = (
            f"List all important formulas, equations, and calculations from: "
            f"{', '.join(topic_names)}. "
            f"Return one formula per line. Include the formula name and the equation. "
            f"If no formulas exist, return 'No formulas found.'"
        )
        
        response = self._retrieve_and_generate(profile, query, "formulas")
        
        formulas = []
        for line in response.strip().split("\n"):
            line = line.strip().lstrip("-•*0123456789.) ").strip()
            if line and len(line) > 5 and "no formulas" not in line.lower():
                formulas.append(line)
        
        return formulas
    
    def _generate_exam_tips(
        self,
        profile: StudentProfile,
        topics: List[TopicMastery],
    ) -> List[str]:
        """
        Generate exam-focused tips and common pitfalls.
        
        Args:
            profile: StudentProfile
            topics: Topics to generate tips for
            
        Returns:
            List of exam tip strings
        """
        topic_names = [t.topic_name for t in topics]
        query = (
            f"Based on the study materials for: {', '.join(topic_names)}, "
            f"list 5-10 exam tips. Include: common mistakes, frequently tested concepts, "
            f"and how to structure answers. One tip per line."
        )
        
        response = self._retrieve_and_generate(profile, query, "exam_tips")
        
        tips = []
        for line in response.strip().split("\n"):
            line = line.strip().lstrip("-•*0123456789.) ").strip()
            if line and len(line) > 10:
                tips.append(line)
        
        return tips[:10]
    
    # ========================================================================
    # Internal Helpers
    # ========================================================================
    
    def _retrieve_and_generate(
        self,
        profile: StudentProfile,
        query: str,
        context_type: str,
    ) -> str:
        """
        Execute retrieval + generation for revision content.
        
        Args:
            profile: StudentProfile
            query: Generation query
            context_type: Type of content being generated (for logging)
            
        Returns:
            Generated text response
        """
        # Build retrieval state
        from src.retrieval.query_rewriter import ConversationState
        from src.retrieval.pipelines import REVISION_PIPELINE
        
        retrieval_state = ConversationState(
            session_id=f"revision_{context_type}",
        )
        
        # Retrieve context
        try:
            result = self.retrieval.retrieve(
                query=query,
                pipeline_config=REVISION_PIPELINE,
                conversation_state=retrieval_state,
                namespace=self._resolve_namespaces(profile.active_exam_id) or "default",
            )
            
            if not result.is_ready_for_generation:
                logger.warning(f"Revision retrieval failed for {context_type}")
                return ""
            
        except Exception as e:
            logger.error(f"Revision retrieval error: {e}")
            return ""

        # Build generation request from the retrieval layer's real
        # per-chunk data (course/chapter/location per source), not a
        # single synthetic chunk wrapping the pre-assembled text — see
        # src.application.retrieval_bridge for why this matters.
        chunks = convert_retrieved_chunks(result)

        gen_request = GenerationRequest(
            request_id=f"rev_{context_type}_{uuid.uuid4().hex[:6]}",
            query=query,
            mode=GenerationMode.CONTEXT_AWARE,
            chunks=chunks,
            retrieval_metadata=RetrievalMetadata(
                confidence_score=result.confidence.score,
                confidence_level=result.confidence.level,
                retrieval_time_ms=result.total_time_ms,
                total_chunks_retrieved=result.candidates_retrieved,
                namespace="",
            ),
        )
        
        try:
            gen_response = self.generation.generate(gen_request)
            return gen_response.answer
        except Exception as e:
            logger.error(f"Revision generation error: {e}")
            return ""
    
    def _get_topics_by_ids(
        self,
        profile: StudentProfile,
        topic_ids: List[str],
    ) -> List[TopicMastery]:
        """Get topic mastery records by IDs."""
        return [
            profile.topics[tid]
            for tid in topic_ids
            if tid in profile.topics
        ]
    
    def _get_completed_topics(
        self,
        profile: StudentProfile,
        max_topics: int,
    ) -> List[TopicMastery]:
        """Get completed topics for revision."""
        completed = [
            t for t in profile.topics.values()
            if t.status in (TopicStatus.COMPLETED, TopicStatus.MASTERED)
        ]
        completed.sort(key=lambda t: t.mastery_score)
        return completed[:max_topics]


# ============================================================================
# Validation
# ============================================================================

if __name__ == "__main__":
    print("=" * 60)
    print("Revision Controller - Validation")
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
        # the fixed _retrieve_and_generate() now uses, instead of masking it
        # behind a single hand-shaped fake chunk.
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
                    pipeline_name="revision",
                )

                return OrchestratorResult(
                    assembled_context=assembled_context,
                    confidence=ConfidenceResult(
                        score=0.85, level=RetrievalConfidenceLevel.HIGH,
                        action="proceed", feature_scores={},
                    ),
                    pipeline_name="revision",
                    routing_decision="direct",
                    total_time_ms=50.0,
                    candidates_retrieved=3,
                )

        class MockGenerationOrchestrator:
            def generate(self, request):
                from types import SimpleNamespace
                query = request.query
                
                if "flashcards" in query:
                    answer = '[{"front": "What is EOQ?", "back": "Economic Order Quantity - optimal order size"}, {"front": "What is safety stock?", "back": "Buffer inventory to prevent stockouts"}]'
                elif "keyword-anchored" in query:
                    answer = "- **Inventory**: stock of goods held by a business\n- **EOQ**: sqrt(2DS/H), minimizes total inventory cost"
                elif "keywords" in query:
                    answer = "Inventory\nEOQ\nSafety Stock\nReorder Point\nHolding Cost\nOrdering Cost"
                elif "formulas" in query:
                    answer = "EOQ = sqrt(2DS/H)\nReorder Point = Lead Time Demand + Safety Stock"
                elif "exam tips" in query:
                    answer = "Remember EOQ formula\nDon't confuse holding and ordering costs\nSafety stock depends on demand variability"
                else:
                    answer = "## Revision Notes\n\nInventory refers to the stock of goods held by a business."
                
                return SimpleNamespace(
                    answer=answer,
                    is_grounded=True,
                    citations=[],
                    model_info=SimpleNamespace(model_name="mock-model"),
                    usage=SimpleNamespace(total_tokens=100),
                )
        
        controller = RevisionController(
            session_manager=session_manager,
            retrieval_orchestrator=MockRetrievalOrchestrator(),
            generation_orchestrator=MockGenerationOrchestrator(),
            revision_repo=provider.revisions,
            adaptive_engine=adaptive,
        )
        
        # Setup profile with completed topics
        profile = session_manager.get_or_create_profile("student-1", "Alice")

        topic_data = [
            ("t1", "Inventory Basics", 0.25, TopicStatus.IN_PROGRESS),
            ("t2", "EOQ Calculation", 0.40, TopicStatus.IN_PROGRESS),
            ("t3", "Safety Stock", 0.65, TopicStatus.COMPLETED),
            ("t4", "Warehousing", 0.90, TopicStatus.COMPLETED),
        ]

        for i, (tid, name, mastery, status) in enumerate(topic_data):
            topic = session_manager.get_or_create_topic_mastery(
                profile,
                topic_id=tid,
                topic_name=name,
                chapter=f"Chapter {i + 1}",
                course="SCM",
            )

            topic.mastery_score = mastery
            topic.status = status
        
        # Test 1: Generate revision pack
        print(f"\n{'─' * 50}")
        print("Test 1: Generate Revision Pack (30 min)")
        pack = controller.generate_revision_pack(
            profile,
            size=RevisionPackSize.THIRTY_MINUTES,
        )
        print(f"   Pack ID: {pack.pack_id}")
        print(f"   Topics: {pack.topics_covered}")
        print(f"   Flashcards: {len(pack.flashcards)}")
        print(f"   Keywords: {len(pack.keywords)}")
        print(f"   Formulas: {len(pack.key_formulas)}")
        print(f"   Exam tips: {len(pack.exam_tips)}")
        print(f"   Notes preview: {pack.notes[:100]}...")

        # Assert the pack actually made it to the repository — the whole
        # point of taking a revision_repo dependency is that a generated
        # pack must survive a restart, not just live in the return value.
        persisted = provider.revisions.load(pack.pack_id)
        assert persisted is not None, "Generated revision pack was not persisted"
        assert persisted.pack_id == pack.pack_id
        print(f"   ✅ Persisted and reloadable via RevisionRepository.load('{pack.pack_id}')")

        # Test 2: Generate flashcards only
        print(f"\n{'─' * 50}")
        print("Test 2: Generate Flashcards")
        flashcards = controller.generate_flashcards(
            profile, topic_ids=["t1", "t2"], max_cards=5
        )
        for fc in flashcards[:3]:
            print(f"   Q: {fc['front']}")
            print(f"   A: {fc['back']}")
        
        # Test 3: Keyword summary
        print(f"\n{'─' * 50}")
        print("Test 3: Keyword Summary")
        keywords = controller.generate_keyword_summary(profile, topic_ids=["t1", "t2"])
        print(f"   Keywords: {keywords}")
        
        # Test 4: Ten-minute pack
        print(f"\n{'─' * 50}")
        print("Test 4: Generate 10-Minute Pack")
        small_pack = controller.generate_revision_pack(
            profile,
            size=RevisionPackSize.TEN_MINUTES,
            topic_ids=["t1", "t2"],
        )
        print(f"   Topics: {len(small_pack.topics_covered)}")
        print(f"   Flashcards: {len(small_pack.flashcards)}")
        print(f"   Keywords: {len(small_pack.keywords)}")
        print(f"   Notes: {small_pack.notes}")
        assert "**Inventory**" in small_pack.notes and "**EOQ**" in small_pack.notes, (
            "10-minute pack notes should use the keyword-anchored format, not flowing prose"
        )
        print("   ✅ 10-minute pack notes are keyword-anchored, not flowing prose")

        # 30-minute pack should still get flowing prose, not the keyword-anchored format
        medium_pack = controller.generate_revision_pack(
            profile, size=RevisionPackSize.THIRTY_MINUTES, topic_ids=["t1", "t2"],
        )
        assert "**Inventory**" not in medium_pack.notes, (
            "30-minute pack should keep the flowing-prose format, not the 10-minute keyword format"
        )
        print("   ✅ 30-minute pack still uses flowing-prose notes (unchanged)")

        # Test 5: No topics error
        print(f"\n{'─' * 50}")
        print("Test 5: No Topics Error")
        empty_profile = session_manager.get_or_create_profile("student-empty", "Bob")
        try:
            controller.generate_revision_pack(empty_profile)
            print(f"   ❌ Should have raised error")
        except RevisionGenerationError as e:
            print(f"   ✅ Correctly raised: {type(e).__name__}")
        
        print(f"\n{'=' * 60}")
        print("✅ Revision Controller — All tests passed")
        print("=" * 60)
        
    finally:
        provider.close()
        os.unlink(temp_db)