"""
Restart Test — Phase 4 → Phase 5 readiness gate.

Simulates a real process shutdown/restart against the Application layer:

    1. Create a study plan.
    2. Complete several learning sessions.
    3. Record quiz results.
    4. Generate a revision pack.
    5. Shut the application down completely (close the SQLite connection,
       discard every in-process Python object).
    6. Restart it (fresh SQLiteProvider, fresh SessionManager, fresh
       controllers — nothing carried over from step 1-4 except the
       on-disk .db file).
    7. Reload the same profile.
    8. Diff the dashboard, study plan, revision queue, mastery, and
       progress byte-for-byte, except fields that are legitimately
       recomputed from wall-clock time at read time (current_streak,
       days_until_exam, estimated_completion_date).

Only network-bound steps (embeddings/Pinecone, the live LLM call) are
faked — the same "real contract, faked network" mocking style used in
learning_controller.py's own __main__ validation, so this test exercises
the actual ContextBuilder/AssembledContext/GenerationResponse shapes.

Exits 0 and prints "RESTART TEST: PASS" only if every check succeeds.
Exits 1 and prints a precise diff of what didn't survive otherwise.
"""

import sys
import tempfile
import os
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.application.persistence import SQLiteProvider
from src.application.session_manager import SessionManager
from src.application.adaptive_engine import AdaptiveEngine
from src.application.planner_controller import PlannerController
from src.application.learning_controller import LearningController
from src.application.revision_controller import RevisionController
from src.application.progress_service import ProgressService
from src.application.config import RevisionPackSize, TopicStatus

from src.retrieval.context_builder import ContextBuilder
from src.retrieval.reranker import RerankedChunk
from src.retrieval.config import ContextTemplate, ConfidenceLevel as RetrievalConfidenceLevel
from src.retrieval.orchestrator import OrchestratorResult
from src.retrieval.confidence import ConfidenceResult
from src.generation.config import (
    GenerationResponse, Citation, ModelInfo, UsageStats, AnswerFormat,
)

PROFILE_ID = "restart-test-student"


# ============================================================================
# Real-contract mocks (network calls faked, every dataclass in between real)
# ============================================================================

class MockRetrievalOrchestrator:
    def __init__(self):
        self._cb = ContextBuilder()

    def retrieve(self, query, pipeline_config, conversation_state):
        chunks = [
            RerankedChunk(
                chunk_id="c1",
                content="Inventory is the stock of goods and materials a business holds.",
                raw_content="Inventory is the stock of goods and materials a business holds.",
                original_score=0.8, rerank_score=0.9, rank=1,
                metadata={
                    "course_name": "SCM", "chapter_title": "Inventory",
                    "page_start": 5, "page_end": 5,
                    "chunk_type": "topic_section", "file_type": "pptx",
                    "filename": "scm_ch1.pptx",
                },
            ),
        ]
        assembled = self._cb.build(chunks=chunks, template=list(ContextTemplate)[0], pipeline_name="learning")
        return OrchestratorResult(
            assembled_context=assembled,
            confidence=ConfidenceResult(score=0.87, level=RetrievalConfidenceLevel.HIGH, action="proceed", feature_scores={}),
            pipeline_name="learning",
            routing_decision="direct",
            total_time_ms=80.0,
            candidates_retrieved=3,
        )


class MockGenerationOrchestrator:
    """Returns topic JSON for planner extraction, or a generic answer otherwise."""

    def generate(self, request):
        if "Extract a structured list of topics" in request.query:
            import json
            topics = [
                {"topic_name": "Inventory Basics", "chapter": "Inventory", "course": "SCM", "subtopics": ["Types", "Costs"]},
                {"topic_name": "EOQ Calculation", "chapter": "Inventory", "course": "SCM", "subtopics": ["Formula", "Assumptions"]},
                {"topic_name": "Warehouse Operations", "chapter": "Logistics", "course": "SCM", "subtopics": ["Layout", "Picking"]},
            ]
            answer = json.dumps(topics)
        else:
            answer = "Inventory refers to the stock of goods and materials a business holds."

        citations = [
            Citation(
                index=i, chunk_id=chunk.chunk_id, course_name=chunk.course_name,
                chapter_title=chunk.chapter_title, location_type=chunk.location_type,
                location_start=chunk.location_start, location_end=chunk.location_end,
            )
            for i, chunk in enumerate(request.chunks)
        ]
        return GenerationResponse(
            answer=answer,
            mode=request.mode,
            answer_format=AnswerFormat.MARKDOWN,
            citations=citations,
            is_grounded=True,
            grounding_confidence=0.9,
            retrieval_metadata=request.retrieval_metadata,
            model_info=ModelInfo(provider="mock", model_name="mock-model"),
            usage=UsageStats(input_tokens=80, output_tokens=20, total_tokens=100),
            generation_time_ms=40.0,
            total_time_ms=50.0,
            request_id=request.request_id,
            generation_id="gen-mock",
        )


def build_stack(db_path: str):
    """Construct a fresh provider + fresh controllers against db_path.

    Called once before "shutdown" and once after "restart" — each call
    produces entirely new Python objects, so nothing can survive between
    the two calls except what's actually on disk.
    """
    provider = SQLiteProvider(db_path)
    session_manager = SessionManager(profile_repo=provider.profiles, session_repo=provider.sessions)
    adaptive = AdaptiveEngine()
    retrieval = MockRetrievalOrchestrator()
    generation = MockGenerationOrchestrator()

    planner = PlannerController(session_manager, retrieval, generation, adaptive_engine=adaptive)
    learning = LearningController(session_manager, retrieval, generation, adaptive_engine=adaptive)
    revision = RevisionController(session_manager, retrieval, generation, adaptive_engine=adaptive,
                                   revision_repo=provider.revisions)
    progress = ProgressService(session_manager, adaptive_engine=adaptive)

    return provider, session_manager, planner, learning, revision, progress


# ============================================================================
# Snapshot + diff helpers
# ============================================================================

def snapshot(profile, planner, revision, progress, revision_repo):
    """Capture everything the restart test needs to compare."""
    packs = revision_repo.find_by_profile(profile.profile_id)
    return {
        "profile": profile.to_dict(),
        "dashboard": progress.get_dashboard(profile),
        "plan_progress": planner.get_plan_progress(profile),
        "revision_packs": [p.to_dict() for p in packs],
    }


# Paths (dot-separated) that are legitimately recomputed from wall-clock
# time at read time, per the test brief — excluded from equality checks.
TIME_VARYING_PATHS = {
    "profile.updated_at",
    "dashboard.study_streaks.current_streak",
    "dashboard.study_streaks.streak_maintained",
    "dashboard.exam_readiness.days_until_exam",
    "dashboard.exam_readiness.estimated_completion_date",
    "dashboard.recommendations",  # text can reference the streak
    "plan_progress.estimated_completion",
}


def diff(before, after, path="", mismatches=None):
    if mismatches is None:
        mismatches = []
    if path in TIME_VARYING_PATHS:
        return mismatches
    if isinstance(before, dict) and isinstance(after, dict):
        keys = set(before.keys()) | set(after.keys())
        for k in keys:
            child_path = f"{path}.{k}" if path else k
            if k not in before:
                mismatches.append(f"{child_path}: missing BEFORE, present AFTER ({after[k]!r})")
            elif k not in after:
                mismatches.append(f"{child_path}: present BEFORE ({before[k]!r}), missing AFTER")
            else:
                diff(before[k], after[k], child_path, mismatches)
    elif isinstance(before, list) and isinstance(after, list):
        if len(before) != len(after):
            mismatches.append(f"{path}: length differs BEFORE={len(before)} AFTER={len(after)}")
        else:
            for i, (b, a) in enumerate(zip(before, after)):
                diff(b, a, f"{path}[{i}]", mismatches)
    else:
        if before != after:
            mismatches.append(f"{path}: BEFORE={before!r} != AFTER={after!r}")
    return mismatches


# ============================================================================
# Test
# ============================================================================

def main():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name

    try:
        print("=" * 70)
        print("RESTART TEST")
        print("=" * 70)

        # -------------------------------------------------------------
        # BEFORE: create a plan, learn, quiz, revise
        # -------------------------------------------------------------
        provider, sm, planner, learning, revision, progress = build_stack(db_path)

        profile = sm.get_or_create_profile(PROFILE_ID, "Restart Tester")

        print("\n[1] Creating study plan...")
        plan = planner.generate_plan(profile, exam_date=datetime.now(timezone.utc) + timedelta(days=21))
        sm.save_profile(profile)
        print(f"    Plan '{plan.plan_id}': {plan.total_topics} topics")

        topic_ids = [t.topic_id for t in plan.topics]

        print("\n[2] Completing learning sessions...")
        for tid in topic_ids[:2]:
            topic_name = profile.topics[tid].topic_name
            learning.start_learning(profile, topic_id=tid, topic_name=topic_name, concept=topic_name)
            learning.ask_question(profile, f"Explain {topic_name} in detail")
            learning.end_learning(profile)
        print(f"    Completed sessions for: {[profile.topics[t].topic_name for t in topic_ids[:2]]}")

        print("\n[3] Recording quiz results...")
        learning.record_quiz_result(profile, topic_ids[0], [0.9, 0.95, 0.92])  # -> mastered
        learning.record_quiz_result(profile, topic_ids[1], [0.5, 0.55])        # -> in progress
        print(f"    {profile.topics[topic_ids[0]].topic_name}: mastery={profile.topics[topic_ids[0]].mastery_score:.2f}, status={profile.topics[topic_ids[0]].status.value}")
        print(f"    {profile.topics[topic_ids[1]].topic_name}: mastery={profile.topics[topic_ids[1]].mastery_score:.2f}, status={profile.topics[topic_ids[1]].status.value}")

        print("\n[4] Generating revision pack...")
        # Explicit topic_ids (a supported, realistic call pattern) rather
        # than auto-select: these two topics have low estimated weightage
        # (few subtopics in the mock data) and aren't overdue for revision
        # yet, so the adaptive engine's auto-select tiers correctly find
        # nothing revision-worthy — that's the engine working as intended,
        # not something this test should route around by faking better data.
        pack = revision.generate_revision_pack(
            profile, size=RevisionPackSize.THIRTY_MINUTES, topic_ids=topic_ids[:2]
        )
        print(f"    Pack '{pack.pack_id}': {len(pack.topics_covered)} topics, {len(pack.flashcards)} flashcards")

        before = snapshot(profile, planner, revision, progress, provider.revisions)

        print("\n[5] Shutting down completely (closing connection, discarding all objects)...")
        provider.close()
        del provider, sm, planner, learning, revision, progress, profile
        print("    Done.")

        # -------------------------------------------------------------
        # RESTART
        # -------------------------------------------------------------
        print("\n[6] Restarting (fresh provider, fresh SessionManager, fresh controllers)...")
        provider2, sm2, planner2, learning2, revision2, progress2 = build_stack(db_path)

        print("\n[7] Reloading the same profile...")
        profile2 = sm2.get_or_create_profile(PROFILE_ID)
        assert profile2.topics, "Profile reloaded with zero topics — was it actually persisted, or silently re-created empty?"
        print(f"    Reloaded profile with {len(profile2.topics)} topics — confirms it came from disk, not a fresh create.")

        after = snapshot(profile2, planner2, revision2, progress2, provider2.revisions)
        provider2.close()

        # -------------------------------------------------------------
        # COMPARE
        # -------------------------------------------------------------
        print("\n[8] Comparing BEFORE vs AFTER (excluding intentionally time-computed fields)...")
        mismatches = diff(before, after)

        if mismatches:
            print(f"\n❌ RESTART TEST: FAIL — {len(mismatches)} mismatch(es)\n")
            for m in mismatches:
                print(f"   - {m}")
            sys.exit(1)

        # Sanity checks beyond pure equality: prove real data actually
        # exists, so this isn't vacuously passing on empty structures.
        assert after["profile"]["topics"], "No topics survived restart"
        assert after["plan_progress"].get("plan_id"), "No study plan survived restart"
        assert after["revision_packs"], "No revision pack survived restart"
        assert after["dashboard"]["overview"]["total_topics"] == before["dashboard"]["overview"]["total_topics"]
        completed = [t for t in after["profile"]["topics"].values() if t["status"] == "completed"]
        assert completed, "Mastery from quiz results did not survive restart"
        assert after["plan_progress"]["progress_percentage"] > 0, (
            "Plan progress did not advance even though a topic was completed via quiz "
            "— PlanTopic.is_completed and TopicMastery.status are out of sync"
        )

        print("\n✅ RESTART TEST: PASS")
        print(f"   Profile, {len(after['profile']['topics'])} topics, study plan, "
              f"{len(after['revision_packs'])} revision pack(s), and dashboard "
              f"are byte-identical before/after a full shutdown+restart.")

    finally:
        try:
            os.unlink(db_path)
        except OSError:
            pass


if __name__ == "__main__":
    main()
