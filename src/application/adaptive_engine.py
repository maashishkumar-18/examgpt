"""
Adaptive Engine
Mastery scoring, weak concept detection, spaced repetition scheduling,
and learning recommendations.

Reads from StudentProfile, writes decisions.
Does NOT retrieve or generate content — that's the controllers' job.

Architecture:
    Controllers → AdaptiveEngine → StudentProfile (read/write)
"""

import logging
from typing import List, Dict, Optional, Tuple
from datetime import datetime, timezone, timedelta

from src.application.config import (
    StudentProfile,
    TopicMastery,
    TopicStatus,
    ProficiencyLevel,
    AdaptiveConfig,
)

from src.application.exceptions import ProfileValidationError

logger = logging.getLogger(__name__)


# ============================================================================
# Adaptive Engine
# ============================================================================

class AdaptiveEngine:
    """
    Makes adaptive learning decisions based on student state.
    
    Responsibilities:
    - Compute mastery scores from quiz results
    - Detect weak concepts needing review
    - Schedule spaced repetition revisions
    - Recommend next topics to study
    - Apply proficiency decay for neglected topics
    
    Does NOT retrieve or generate content.
    """
    
    def __init__(self, config: Optional[AdaptiveConfig] = None):
        """
        Initialize adaptive engine.
        
        Args:
            config: Adaptive configuration (loads defaults if None)
        """
        self.config = config or AdaptiveConfig()
    
    # ========================================================================
    # Mastery Scoring
    # ========================================================================
    
    def compute_mastery_from_quiz(
        self,
        topic: TopicMastery,
        quiz_scores: List[float],
    ) -> float:
        """
        Compute mastery score from recent quiz results.
        
        Uses weighted average: recent scores weight more.
        
        Args:
            topic: Topic mastery record
            quiz_scores: New quiz scores (0.0-1.0 each)
            
        Returns:
            Computed mastery score (0.0-1.0)
        """
        if not quiz_scores:
            return topic.mastery_score
        
        # Combine existing and new scores
        all_scores = topic.quiz_scores + quiz_scores
        
        # Weighted: recent 60%, historical 40%
        if len(all_scores) <= 3:
            # Few scores: simple average
            return sum(all_scores) / len(all_scores)
        
        recent_scores = all_scores[-3:]
        historical_scores = all_scores[:-3]
        
        recent_avg = sum(recent_scores) / len(recent_scores)
        historical_avg = sum(historical_scores) / len(historical_scores)
        
        return (0.6 * recent_avg) + (0.4 * historical_avg)
    
    def determine_proficiency(self, mastery_score: float) -> ProficiencyLevel:
        """
        Map a mastery score to a proficiency level.

        Args:
            mastery_score: Mastery score (0.0-1.0)

        Returns:
            ProficiencyLevel
        """
        if mastery_score >= self.config.expert_threshold:
            return ProficiencyLevel.EXPERT
        elif mastery_score >= self.config.mastery_threshold:
            return ProficiencyLevel.ADVANCED
        elif mastery_score >= self.config.intermediate_threshold:
            return ProficiencyLevel.INTERMEDIATE
        else:
            return ProficiencyLevel.BEGINNER

    # 1-5 Likert scale used by the pre-learning self-assessment (see
    # PlannerController.submit_self_assessment). Deliberately a fixed
    # mapping, not config-driven: this is a student's own self-report,
    # not a computed threshold like determine_proficiency()'s — there's
    # no tuning knob that would make sense here.
    SELF_ASSESSMENT_MASTERY = {
        1: 0.0,   # "Never studied / hearing about this for the first time"
        2: 0.25,  # Basic
        3: 0.5,   # Intermediate
        4: 0.75,  # Comfortable
        5: 0.95,  # Mastered
    }
    SELF_ASSESSMENT_PROFICIENCY = {
        1: ProficiencyLevel.BEGINNER,
        2: ProficiencyLevel.BEGINNER,
        3: ProficiencyLevel.INTERMEDIATE,
        4: ProficiencyLevel.ADVANCED,
        5: ProficiencyLevel.EXPERT,
    }

    def mastery_from_self_assessment(self, level: int) -> Tuple[float, ProficiencyLevel]:
        """
        Map a 1-5 self-assessment Likert answer to an initial mastery
        score and proficiency level, used to seed TopicMastery before any
        actual learning has happened in the app — purely a starting point
        for the priority formula's weakness term, not a claim that the
        topic has been "completed" (TopicStatus is left untouched by the
        caller).

        Args:
            level: 1 (never studied) through 5 (mastered)

        Returns:
            (mastery_score, proficiency_level)

        Raises:
            ValueError: If level is outside 1-5
        """
        if level not in self.SELF_ASSESSMENT_MASTERY:
            raise ValueError(f"Self-assessment level must be 1-5, got {level}")
        return self.SELF_ASSESSMENT_MASTERY[level], self.SELF_ASSESSMENT_PROFICIENCY[level]

    # ========================================================================
    # Weak Concept Detection
    # ========================================================================
    
    def detect_weak_topics(
        self,
        profile: StudentProfile,
    ) -> List[TopicMastery]:
        """
        Identify topics that need additional review.
        
        Weak = mastery below weak_concept_threshold AND has been studied.
        
        Args:
            profile: Student profile
            
        Returns:
            List of weak topics, sorted by mastery (lowest first)
        """
        threshold = self.config.weak_concept_threshold
        
        weak = [
            t for t in profile.topics.values()
            if t.mastery_score < threshold
            and t.status != TopicStatus.NOT_STARTED
        ]
        
        # Sort: weakest first
        weak.sort(key=lambda t: t.mastery_score)
        
        return weak
    
    def detect_struggling_topics(
        self,
        profile: StudentProfile,
    ) -> List[TopicMastery]:
        """
        Identify topics where the student is actively struggling.
        
        Struggling = multiple attempts but mastery not improving
        OR mastery is declining despite study time.
        
        Args:
            profile: Student profile
            
        Returns:
            List of struggling topics
        """
        struggling = []
        
        for topic in profile.topics.values():
            if topic.status == TopicStatus.NOT_STARTED:
                continue
            
            # Multiple quiz attempts but low scores
            if len(topic.quiz_scores) >= 3:
                recent_avg = sum(topic.quiz_scores[-3:]) / 3
                if recent_avg < self.config.weak_concept_threshold:
                    struggling.append(topic)
                    continue
            
            # High study time but low mastery
            if topic.time_spent_minutes > 60 and topic.mastery_score < 0.50:
                struggling.append(topic)
        
        struggling.sort(key=lambda t: t.mastery_score)
        
        return struggling
    
    # ========================================================================
    # Spaced Repetition Scheduling
    # ========================================================================
    
    def schedule_revision(
        self,
        topic: TopicMastery,
    ) -> None:
        """
        Schedule the next revision for a topic using spaced repetition.
        
        Interval grows with each revision: 1 → 2 → 4 → 8 → 16 ... days.
        Capped at max_revision_interval_days.
        
        Args:
            topic: Topic mastery record to schedule
        """
        multiplier = self.config.spaced_repetition_multiplier
        max_interval = self.config.max_revision_interval_days
        
        # Calculate next interval
        current_interval = topic.revision_interval_days
        next_interval = min(
            int(current_interval * multiplier),
            max_interval,
        )
        
        topic.revision_interval_days = next_interval
        topic.next_revision_due = datetime.now(timezone.utc) + timedelta(days=next_interval)
        topic.revision_count += 1
        
        logger.debug(
            f"Scheduled revision for '{topic.topic_name}': "
            f"interval={next_interval}d, due={topic.next_revision_due.isoformat()}"
        )
    
    def get_topics_due_for_revision(
        self,
        profile: StudentProfile,
    ) -> List[TopicMastery]:
        """
        Get all topics due for revision, sorted by urgency.
        
        Args:
            profile: Student profile
            
        Returns:
            List of topics due for revision
        """
        now = datetime.now(timezone.utc)
        
        due = [
            t for t in profile.topics.values()
            if t.next_revision_due is not None
            and t.next_revision_due <= now
            and t.status in (TopicStatus.COMPLETED, TopicStatus.REVISION_DUE)
        ]
        
        # Sort: most overdue first
        due.sort(key=lambda t: t.next_revision_due or datetime.max.replace(tzinfo=timezone.utc))
        
        return due
    
    def apply_proficiency_decay(
        self,
        profile: StudentProfile,
    ) -> List[TopicMastery]:
        """
        Apply proficiency decay to topics not recently reviewed.
        
        Mastery decays by proficiency_decay_rate per day since last study.
        Topics that fall below revision_trigger_threshold are flagged
        for revision.
        
        Args:
            profile: Student profile
            
        Returns:
            List of topics that now need revision due to decay
        """
        now = datetime.now(timezone.utc)
        decay_rate = self.config.proficiency_decay_rate
        trigger_threshold = self.config.revision_trigger_threshold
        flagged = []
        
        for topic in profile.topics.values():
            if topic.status not in (TopicStatus.COMPLETED, TopicStatus.MASTERED):
                continue
            if topic.last_studied_at is None:
                continue
            
            days_since = (now - topic.last_studied_at).days
            
            if days_since < 1:
                continue
            
            # Apply decay
            decay = decay_rate * days_since
            previous_score = topic.mastery_score
            topic.mastery_score = max(0.0, topic.mastery_score - decay)
            
            logger.debug(
                f"Decay applied to '{topic.topic_name}': "
                f"{previous_score:.2f} → {topic.mastery_score:.2f} "
                f"({days_since}d, -{decay:.3f})"
            )
            
            # Flag if below revision threshold
            if topic.mastery_score < trigger_threshold:
                topic.status = TopicStatus.REVISION_DUE
                flagged.append(topic)
        
        return flagged
    
    # ========================================================================
    # Learning Recommendations
    # ========================================================================
    
    def recommend_next_topic(
        self,
        profile: StudentProfile,
    ) -> Optional[TopicMastery]:
        """
        Recommend the next topic to study.
        
        Priority order:
        1. Topics due for revision (most overdue first)
        2. Weak topics (lowest mastery first)
        3. Next incomplete topic in active study plan
        4. Highest priority incomplete topic
        
        Args:
            profile: Student profile
            
        Returns:
            Recommended TopicMastery or None if all topics mastered
        """
        # Priority 1: Overdue revisions
        due_revisions = self.get_topics_due_for_revision(profile)
        if due_revisions:
            return due_revisions[0]
        
        # Priority 2: Weak topics
        weak = self.detect_weak_topics(profile)
        if weak:
            return weak[0]
        
        # Priority 3: Next in active study plan
        if profile.active_study_plan:
            for plan_topic in profile.active_study_plan.topics:
                if not plan_topic.is_completed:
                    topic_id = plan_topic.topic_id
                    if topic_id in profile.topics:
                        return profile.topics[topic_id]
        
        # Priority 4: Any incomplete topic, sorted by priority
        incomplete = [
            t for t in profile.topics.values()
            if t.status in (TopicStatus.NOT_STARTED, TopicStatus.IN_PROGRESS)
        ]
        
        if incomplete:
            # Sort by weightage (high) × difficulty (low mastery needs more attention)
            incomplete.sort(
                key=lambda t: t.weightage * (1.0 - t.mastery_score),
                reverse=True,
            )
            return incomplete[0]
        
        return None
    
    def recommend_revision_pack_topics(
        self,
        profile: StudentProfile,
        max_topics: int = 5,
    ) -> List[TopicMastery]:
        """
        Recommend topics to include in a revision pack.
        
        Prioritizes:
        1. Overdue revisions
        2. Weak/struggling topics
        3. High-weightage topics
        
        Args:
            profile: Student profile
            max_topics: Maximum topics to include
            
        Returns:
            List of recommended topics for revision
        """
        recommended: List[TopicMastery] = []
        seen_ids = set()
        
        # Overdue revisions first
        due = self.get_topics_due_for_revision(profile)
        for topic in due:
            if len(recommended) >= max_topics:
                break
            if topic.topic_id not in seen_ids:
                recommended.append(topic)
                seen_ids.add(topic.topic_id)
        
        # Weak topics next
        if len(recommended) < max_topics:
            weak = self.detect_weak_topics(profile)
            for topic in weak:
                if len(recommended) >= max_topics:
                    break
                if topic.topic_id not in seen_ids:
                    recommended.append(topic)
                    seen_ids.add(topic.topic_id)
        
        # High-weightage completed topics last
        if len(recommended) < max_topics:
            high_weight = [
                t for t in profile.topics.values()
                if t.weightage > 0.5
                and t.status in (TopicStatus.COMPLETED, TopicStatus.MASTERED)
            ]
            high_weight.sort(key=lambda t: t.weightage, reverse=True)
            for topic in high_weight:
                if len(recommended) >= max_topics:
                    break
                if topic.topic_id not in seen_ids:
                    recommended.append(topic)
                    seen_ids.add(topic.topic_id)
        
        return recommended
    
    # ========================================================================
    # Progress Estimation
    # ========================================================================
    
    def estimate_completion_date(
        self,
        profile: StudentProfile,
    ) -> Optional[datetime]:
        """
        Estimate when the student will complete all topics.
        
        Based on: remaining topics × average time per topic ÷ daily goal.
        
        Args:
            profile: Student profile
            
        Returns:
            Estimated completion datetime or None if cannot estimate
        """
        remaining = [
            t for t in profile.topics.values()
            if t.status in (TopicStatus.NOT_STARTED, TopicStatus.IN_PROGRESS)
        ]
        
        if not remaining:
            return None
        
        # Average time per completed topic
        completed = [
            t for t in profile.topics.values()
            if t.status in (TopicStatus.COMPLETED, TopicStatus.MASTERED)
        ]
        
        if completed:
            avg_time = sum(t.time_spent_minutes for t in completed) / len(completed)
        else:
            avg_time = 45.0  # Default assumption: 45 min per topic
        
        # Total remaining minutes
        total_remaining = avg_time * len(remaining)
        
        # Daily study minutes
        daily_minutes = profile.daily_goal_minutes
        
        if daily_minutes <= 0:
            return None
        
        # Days needed
        days_needed = total_remaining / daily_minutes
        
        return datetime.now(timezone.utc) + timedelta(days=days_needed)
    
    def compute_readiness_score(
        self,
        profile: StudentProfile,
    ) -> float:
        """
        Compute overall exam readiness score.
        
        Factors:
        - Average mastery across all topics
        - Percentage of topics completed
        - Revision coverage
        
        Args:
            profile: Student profile
            
        Returns:
            Readiness score (0.0-1.0)
        """
        if not profile.topics:
            return 0.0
        
        topics = list(profile.topics.values())
        
        # Average mastery (weighted by weightage if available)
        total_weight = sum(t.weightage for t in topics) or len(topics)
        weighted_mastery = sum(
            t.mastery_score * (t.weightage if t.weightage > 0 else 1.0)
            for t in topics
        ) / total_weight
        
        # Completion ratio
        completed = sum(
            1 for t in topics
            if t.status in (TopicStatus.COMPLETED, TopicStatus.MASTERED, TopicStatus.REVISION_DUE)
        )
        completion_ratio = completed / len(topics)
        
        # Revision coverage (topics with at least one revision)
        revised = sum(1 for t in topics if t.revision_count > 0)
        revision_ratio = revised / len(topics) if topics else 0
        
        # Weighted readiness
        readiness = (
            0.5 * weighted_mastery +
            0.3 * completion_ratio +
            0.2 * revision_ratio
        )
        
        return min(1.0, max(0.0, readiness))


# ============================================================================
# Validation
# ============================================================================

if __name__ == "__main__":
    print("=" * 60)
    print("Adaptive Engine - Validation")
    print("=" * 60)
    
    from src.application.config import StudentProfile
    from datetime import datetime, timezone, timedelta
    
    engine = AdaptiveEngine()
    
    print(f"\n📋 Configuration:")
    print(f"   Mastery threshold: {engine.config.mastery_threshold}")
    print(f"   Weak concept threshold: {engine.config.weak_concept_threshold}")
    print(f"   Decay rate: {engine.config.proficiency_decay_rate}/day")
    print(f"   Spaced repetition multiplier: {engine.config.spaced_repetition_multiplier}x")
    print(f"   Max revision interval: {engine.config.max_revision_interval_days}d")
    
    # Create a profile with topics
    now = datetime.now(timezone.utc)
    profile = StudentProfile(
        profile_id="test-adaptive",
        created_at=now,
        updated_at=now,
        display_name="Test Student",
    )
    profile.create_exam("Adaptive Engine Test Exam")

    # Add topics at various mastery levels
    topics_data = [
        ("topic_01", "Inventory Basics", "SCM", "Inventory", 0.92, TopicStatus.MASTERED, 0.8),
        ("topic_02", "EOQ Calculation", "SCM", "Inventory", 0.65, TopicStatus.COMPLETED, 0.7),
        ("topic_03", "Safety Stock", "SCM", "Inventory", 0.35, TopicStatus.IN_PROGRESS, 0.6),
        ("topic_04", "Warehousing", "SCM", "Logistics", 0.15, TopicStatus.IN_PROGRESS, 0.5),
        ("topic_05", "Transportation", "SCM", "Logistics", 0.0, TopicStatus.NOT_STARTED, 0.4),
    ]
    
    for tid, name, course, chapter, mastery, status, weight in topics_data:
        from src.application.config import TopicMastery
        topic = TopicMastery(
            topic_id=tid,
            topic_name=name,
            course=course,
            chapter=chapter,
            mastery_score=mastery,
            status=status,
            weightage=weight,
            last_studied_at=now - timedelta(days=3) if mastery > 0 else None,
        )
        # Add some quiz history for studied topics
        if mastery > 0:
            topic.quiz_scores = [mastery - 0.1, mastery, mastery + 0.05]
        profile.topics[tid] = topic
    
    # Test 1: Detect weak topics
    print(f"\n{'─' * 50}")
    print("Test 1: Detect Weak Topics")
    weak = engine.detect_weak_topics(profile)
    print(f"   Found {len(weak)} weak topics:")
    for t in weak:
        print(f"   - {t.topic_name}: mastery={t.mastery_score:.2f}")
    
    # Test 2: Detect struggling topics
    print(f"\n{'─' * 50}")
    print("Test 2: Detect Struggling Topics")
    struggling = engine.detect_struggling_topics(profile)
    print(f"   Found {len(struggling)} struggling topics:")
    for t in struggling:
        print(f"   - {t.topic_name}: mastery={t.mastery_score:.2f}")
    
    # Test 3: Spaced repetition scheduling
    print(f"\n{'─' * 50}")
    print("Test 3: Spaced Repetition")
    topic_eoq = profile.topics["topic_02"]
    print(f"   Before: interval={topic_eoq.revision_interval_days}d, "
          f"revision_count={topic_eoq.revision_count}")
    engine.schedule_revision(topic_eoq)
    print(f"   After:  interval={topic_eoq.revision_interval_days}d, "
          f"revision_count={topic_eoq.revision_count}, "
          f"due={topic_eoq.next_revision_due.isoformat()}")
    
    # Test 4: Proficiency decay
    print(f"\n{'─' * 50}")
    print("Test 4: Proficiency Decay")
    # Create a topic that was studied 10 days ago
    old_topic = TopicMastery(
        topic_id="topic_old",
        topic_name="Old Topic",
        course="SCM",
        chapter="History",
        mastery_score=0.85,
        status=TopicStatus.COMPLETED,
        last_studied_at=now - timedelta(days=10),
    )
    profile.topics["topic_old"] = old_topic
    
    flagged = engine.apply_proficiency_decay(profile)
    print(f"   Before decay: mastery={0.85:.2f}")
    print(f"   After decay:  mastery={old_topic.mastery_score:.2f}")
    print(f"   Flagged for revision: {len(flagged)} topics")
    
    # Test 5: Next topic recommendation
    print(f"\n{'─' * 50}")
    print("Test 5: Next Topic Recommendation")
    next_topic = engine.recommend_next_topic(profile)
    if next_topic:
        print(f"   Recommended: {next_topic.topic_name} "
              f"(mastery={next_topic.mastery_score:.2f}, status={next_topic.status.value})")
    
    # Test 6: Revision pack recommendation
    print(f"\n{'─' * 50}")
    print("Test 6: Revision Pack Topics")
    pack_topics = engine.recommend_revision_pack_topics(profile, max_topics=3)
    print(f"   Recommended {len(pack_topics)} topics for revision pack:")
    for t in pack_topics:
        print(f"   - {t.topic_name}: mastery={t.mastery_score:.2f}")
    
    # Test 7: Readiness score
    print(f"\n{'─' * 50}")
    print("Test 7: Exam Readiness")
    readiness = engine.compute_readiness_score(profile)
    print(f"   Readiness: {readiness:.2%}")
    
    # Test 8: Completion date estimate
    print(f"\n{'─' * 50}")
    print("Test 8: Completion Estimate")
    completion = engine.estimate_completion_date(profile)
    if completion:
        days = (completion - now).days
        print(f"   Estimated completion: {completion.strftime('%Y-%m-%d')} ({days} days)")
    
    # Test 9: Mastery from quiz
    print(f"\n{'─' * 50}")
    print("Test 9: Mastery from Quiz")
    topic_test = profile.topics["topic_03"]
    old_mastery = topic_test.mastery_score
    new_mastery = engine.compute_mastery_from_quiz(topic_test, [0.8, 0.9, 0.85])
    print(f"   Old mastery: {old_mastery:.2f}")
    print(f"   New quiz scores: [0.8, 0.9, 0.85]")
    print(f"   New mastery: {new_mastery:.2f}")
    
    # Test 10: Proficiency level mapping
    print(f"\n{'─' * 50}")
    print("Test 10: Proficiency Mapping")
    expected = [
        (0.97, ProficiencyLevel.EXPERT),
        (0.82, ProficiencyLevel.ADVANCED),
        (0.65, ProficiencyLevel.INTERMEDIATE),
        (0.25, ProficiencyLevel.BEGINNER),
    ]
    for score, expected_level in expected:
        level = engine.determine_proficiency(score)
        print(f"   Score {score:.2f} → {level.value}")
        assert level == expected_level, f"Score {score} expected {expected_level}, got {level}"
    print("   ✅ EXPERT is reachable and no two branches map to the same level")

    print(f"\n{'=' * 60}")
    print("✅ Adaptive Engine — All tests passed")
    print("=" * 60)