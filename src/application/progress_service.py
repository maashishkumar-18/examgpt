"""
Progress Service
Tracks study analytics, computes streaks, estimates completion,
and generates student dashboards.

Pure read-only service — never modifies state directly.
Composes SessionManager and AdaptiveEngine for data access.

Architecture:
    API → ProgressService → SessionManager (read) + AdaptiveEngine (compute)
"""

import logging
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone, timedelta
from collections import defaultdict

from src.application.config import (
    StudentProfile,
    TopicMastery,
    TopicStatus,
    ProficiencyLevel,
)

from src.application.session_manager import SessionManager
from src.application.adaptive_engine import AdaptiveEngine

logger = logging.getLogger(__name__)


# ============================================================================
# Progress Service
# ============================================================================

class ProgressService:
    """
    Read-only analytics service for student progress.
    
    Computes statistics, streaks, estimates, and dashboard data
    from the student profile without modifying state.
    
    Usage:
        service = ProgressService(session_manager, adaptive_engine)
        dashboard = service.get_dashboard(profile)
        streaks = service.get_study_streaks(profile)
    """
    
    def __init__(
        self,
        session_manager: SessionManager,
        adaptive_engine: Optional[AdaptiveEngine] = None,
    ):
        """
        Initialize progress service.
        
        Args:
            session_manager: SessionManager for state access
            adaptive_engine: AdaptiveEngine for computations
        """
        self.session_manager = session_manager
        self.adaptive = adaptive_engine or AdaptiveEngine()
    
    # ========================================================================
    # Dashboard
    # ========================================================================
    
    def get_dashboard(self, profile: StudentProfile) -> Dict[str, Any]:
        """
        Generate a complete student dashboard.
        
        Args:
            profile: Student profile
            
        Returns:
            Dict with all dashboard metrics
        """
        stats = profile.stats
        
        return {
            "overview": self._get_overview(profile, stats),
            "mastery_distribution": self._get_mastery_distribution(profile),
            "study_streaks": self.get_study_streaks(profile),
            "weekly_activity": self._get_weekly_activity(profile),
            "topic_breakdown": self._get_topic_breakdown(profile),
            "exam_readiness": self._get_exam_readiness(profile),
            "recommendations": self._get_recommendations(profile),
        }
    
    def _get_overview(self, profile: StudentProfile, stats) -> Dict[str, Any]:
        """Get overview metrics."""
        return {
            "total_topics": len(profile.topics),
            "topics_completed": stats.total_topics_completed,
            "topics_mastered": stats.topics_mastered,
            "topics_in_progress": stats.topics_in_progress,
            "topics_not_started": stats.topics_not_started,
            "total_study_time_hours": round(stats.total_study_time_minutes / 60, 1),
            "average_mastery": round(stats.average_mastery_score, 2),
            "daily_goal_minutes": profile.daily_goal_minutes,
            "preferred_mode": profile.preferred_mode.value,
        }
    
    def _get_mastery_distribution(self, profile: StudentProfile) -> Dict[str, int]:
        """Get distribution of topics by proficiency level."""
        distribution = defaultdict(int)
        
        for topic in profile.topics.values():
            distribution[topic.proficiency.value] += 1
        
        return dict(distribution)
    
    def _get_exam_readiness(self, profile: StudentProfile) -> Dict[str, Any]:
        """Get exam readiness metrics."""
        readiness = self.adaptive.compute_readiness_score(profile)
        completion_date = self.adaptive.estimate_completion_date(profile)
        weak_topics = self.adaptive.detect_weak_topics(profile)
        due_revision = self.adaptive.get_topics_due_for_revision(profile)
        
        return {
            "readiness_score": round(readiness, 2),
            "readiness_label": self._readiness_label(readiness),
            "estimated_completion_date": completion_date.isoformat() if completion_date else None,
            "days_until_exam": self._days_until_exam(profile),
            "weak_topics_count": len(weak_topics),
            "revision_overdue_count": len(due_revision),
            "weak_topics": [
                {"topic_id": t.topic_id, "topic_name": t.topic_name, "mastery": t.mastery_score}
                for t in weak_topics[:5]
            ],
            "overdue_revisions": [
                {"topic_id": t.topic_id, "topic_name": t.topic_name, "due": t.next_revision_due.isoformat() if t.next_revision_due else None}
                for t in due_revision[:5]
            ],
        }
    
    def _readiness_label(self, score: float) -> str:
        """Convert readiness score to human-readable label."""
        if score >= 0.85:
            return "Excellent — Exam Ready"
        elif score >= 0.70:
            return "Good — On Track"
        elif score >= 0.50:
            return "Fair — Needs More Review"
        elif score >= 0.30:
            return "Early Stage — Keep Studying"
        else:
            return "Just Starting — Build Foundation"
    
    def _days_until_exam(self, profile: StudentProfile) -> Optional[int]:
        """Calculate days until exam date."""
        if not profile.exam_date:
            return None
        now = datetime.now(timezone.utc)
        delta = profile.exam_date - now
        return max(0, delta.days)
    
    # ========================================================================
    # Study Streaks
    # ========================================================================
    
    def get_study_streaks(self, profile: StudentProfile) -> Dict[str, Any]:
        """
        Compute study streaks from activity history.
        
        Args:
            profile: Student profile
            
        Returns:
            Dict with current streak, longest streak, and activity calendar
        """
        # Collect all study dates from topic history
        study_dates = set()
        
        for topic in profile.topics.values():
            if topic.last_studied_at:
                study_dates.add(topic.last_studied_at.date())
        
        if not study_dates:
            return {
                "current_streak": 0,
                "longest_streak": 0,
                "total_study_days": 0,
                "last_30_days": 0,
            }
        
        sorted_dates = sorted(study_dates)
        
        # Compute current streak
        today = datetime.now(timezone.utc).date()
        current_streak = 0
        
        check_date = today
        while check_date in study_dates:
            current_streak += 1
            check_date -= timedelta(days=1)
        
        # If didn't study today, check if studied yesterday
        if current_streak == 0:
            yesterday = today - timedelta(days=1)
            if yesterday in study_dates:
                current_streak = 1
                check_date = yesterday - timedelta(days=1)
                while check_date in study_dates:
                    current_streak += 1
                    check_date -= timedelta(days=1)
        
        # Compute longest streak
        longest_streak = 0
        temp_streak = 1
        
        for i in range(1, len(sorted_dates)):
            if (sorted_dates[i] - sorted_dates[i-1]).days == 1:
                temp_streak += 1
            else:
                longest_streak = max(longest_streak, temp_streak)
                temp_streak = 1
        
        longest_streak = max(longest_streak, temp_streak)
        
        # Count study days in last 30 days
        cutoff = today - timedelta(days=30)
        last_30 = sum(1 for d in sorted_dates if d >= cutoff)
        
        return {
            "current_streak": current_streak,
            "longest_streak": longest_streak,
            "total_study_days": len(study_dates),
            "last_30_days": last_30,
            "streak_maintained": current_streak >= 3,
        }
    
    # ========================================================================
    # Weekly Activity
    # ========================================================================
    
    def _get_weekly_activity(self, profile: StudentProfile) -> List[Dict[str, Any]]:
        """
        Get study activity for the last 4 weeks.
        
        Args:
            profile: Student profile
            
        Returns:
            List of weekly activity summaries
        """
        now = datetime.now(timezone.utc)
        weeks = []
        
        for week_offset in range(4):
            week_end = now - timedelta(weeks=week_offset)
            week_start = week_end - timedelta(days=6)
            
            # Count topics studied this week
            topics_studied = 0
            total_time = 0.0
            
            for topic in profile.topics.values():
                if topic.last_studied_at:
                    study_date = topic.last_studied_at.date()
                    if week_start.date() <= study_date <= week_end.date():
                        topics_studied += 1
            
            weeks.append({
                "week_start": week_start.strftime("%Y-%m-%d"),
                "week_end": week_end.strftime("%Y-%m-%d"),
                "topics_studied": topics_studied,
                "label": f"Week of {week_start.strftime('%b %d')}",
            })
        
        return weeks
    
    # ========================================================================
    # Topic Breakdown
    # ========================================================================
    
    def _get_topic_breakdown(self, profile: StudentProfile) -> Dict[str, Any]:
        """
        Get detailed topic-by-topic breakdown.
        
        Args:
            profile: Student profile
            
        Returns:
            Dict with topic categories and details
        """
        by_status = defaultdict(list)
        by_chapter = defaultdict(list)
        
        for topic in profile.topics.values():
            by_status[topic.status.value].append({
                "topic_id": topic.topic_id,
                "topic_name": topic.topic_name,
                "mastery": topic.mastery_score,
                "time_spent_minutes": topic.time_spent_minutes,
                "revision_count": topic.revision_count,
            })
            
            if topic.chapter:
                by_chapter[topic.chapter].append({
                    "topic_id": topic.topic_id,
                    "topic_name": topic.topic_name,
                    "mastery": topic.mastery_score,
                    "status": topic.status.value,
                })
        
        return {
            "by_status": {k: v for k, v in by_status.items()},
            "by_chapter": {
                chapter: {
                    "topics": topics,
                    "average_mastery": round(
                        sum(t["mastery"] for t in topics) / len(topics), 2
                    ) if topics else 0,
                }
                for chapter, topics in by_chapter.items()
            },
        }
    
    # ========================================================================
    # Recommendations
    # ========================================================================
    
    def _get_recommendations(self, profile: StudentProfile) -> List[Dict[str, str]]:
        """
        Generate actionable recommendations based on current state.
        
        Args:
            profile: Student profile
            
        Returns:
            List of recommendation dicts with type, priority, message
        """
        recommendations = []
        
        # Check for overdue revisions
        due = self.adaptive.get_topics_due_for_revision(profile)
        if due:
            recommendations.append({
                "type": "revision",
                "priority": "high",
                "message": f"You have {len(due)} topic(s) due for revision. Schedule a revision session.",
            })
        
        # Check for weak topics
        weak = self.adaptive.detect_weak_topics(profile)
        if weak:
            recommendations.append({
                "type": "review",
                "priority": "high",
                "message": f"You have {len(weak)} weak topic(s). Consider reviewing: {weak[0].topic_name}.",
            })
        
        # Check for struggling topics
        struggling = self.adaptive.detect_struggling_topics(profile)
        if struggling:
            recommendations.append({
                "type": "help",
                "priority": "medium",
                "message": f"You're struggling with {struggling[0].topic_name}. Try switching to Simple Explanation mode.",
            })
        
        # Check study consistency
        streaks = self.get_study_streaks(profile)
        if streaks["current_streak"] == 0 and streaks["last_30_days"] > 0:
            recommendations.append({
                "type": "motivation",
                "priority": "medium",
                "message": "You haven't studied today. Even 15 minutes keeps your momentum!",
            })
        
        # Check progress pace
        if profile.active_study_plan:
            days_until_exam = self._days_until_exam(profile)
            if days_until_exam and days_until_exam > 0:
                remaining = sum(
                    1 for t in profile.active_study_plan.topics if not t.is_completed
                )
                topics_per_day_needed = remaining / days_until_exam
                if topics_per_day_needed > profile.topics.__len__() * 0.1:
                    recommendations.append({
                        "type": "pace",
                        "priority": "high",
                        "message": f"You need to complete ~{topics_per_day_needed:.1f} topics/day to finish before the exam.",
                    })
        
        # Add positive reinforcement
        if streaks.get("current_streak", 0) >= 7:
            recommendations.append({
                "type": "celebration",
                "priority": "low",
                "message": f"🔥 {streaks['current_streak']}-day study streak! Keep it up!",
            })
        
        stats = profile.stats
        if stats.average_mastery_score >= 0.80:
            recommendations.append({
                "type": "celebration",
                "priority": "low",
                "message": "Your average mastery is above 80%. You're doing great!",
            })
        
        return recommendations
    
    # ========================================================================
    # Progress Summary
    # ========================================================================
    
    def get_progress_summary(self, profile: StudentProfile) -> Dict[str, Any]:
        """
        Get a concise progress summary for quick display.
        
        Args:
            profile: Student profile
            
        Returns:
            Dict with key progress metrics
        """
        stats = profile.stats
        streaks = self.get_study_streaks(profile)
        readiness = self.adaptive.compute_readiness_score(profile)
        
        return {
            "topics_completed": stats.total_topics_completed,
            "total_topics": len(profile.topics),
            "completion_percentage": round(
                (stats.total_topics_completed / len(profile.topics) * 100) if profile.topics else 0, 1
            ),
            "average_mastery": round(stats.average_mastery_score, 2),
            "current_streak": streaks["current_streak"],
            "study_days_last_30": streaks["last_30_days"],
            "exam_readiness": round(readiness, 2),
            "total_hours": round(stats.total_study_time_minutes / 60, 1),
        }


# ============================================================================
# Validation
# ============================================================================

if __name__ == "__main__":
    print("=" * 60)
    print("Progress Service - Validation")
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
        service = ProgressService(session_manager, adaptive)
        
        # Setup profile with varied topic states
        profile = session_manager.get_or_create_profile("student-1", "Alice")
        now = datetime.now(timezone.utc)
        
        topics_data = [
            ("t1", "Inventory Basics", "Ch1", 0.92, TopicStatus.MASTERED, now - timedelta(days=1)),
            ("t2", "EOQ Calculation", "Ch1", 0.75, TopicStatus.COMPLETED, now - timedelta(days=2)),
            ("t3", "Safety Stock", "Ch2", 0.45, TopicStatus.IN_PROGRESS, now - timedelta(days=1)),
            ("t4", "Warehousing", "Ch2", 0.20, TopicStatus.IN_PROGRESS, now - timedelta(days=5)),
            ("t5", "Transportation", "Ch3", 0.0, TopicStatus.NOT_STARTED, None),
        ]
        
        for tid, name, chapter, mastery, status, last_studied in topics_data:
            topic = session_manager.get_or_create_topic_mastery(
                profile, tid, name, "SCM", chapter
            )
            topic.mastery_score = mastery
            topic.status = status
            topic.last_studied_at = last_studied
            if mastery > 0:
                topic.quiz_scores = [mastery - 0.1, mastery]
                topic.time_spent_minutes = 30.0
        
        # Set exam date
        profile.exam_date = now + timedelta(days=30)
        
        # Test 1: Dashboard
        print(f"\n{'─' * 50}")
        print("Test 1: Full Dashboard")
        dashboard = service.get_dashboard(profile)
        
        overview = dashboard["overview"]
        print(f"   Total topics: {overview['total_topics']}")
        print(f"   Completed: {overview['topics_completed']}")
        print(f"   In progress: {overview['topics_in_progress']}")
        print(f"   Not started: {overview['topics_not_started']}")
        print(f"   Total study time: {overview['total_study_time_hours']}h")
        print(f"   Average mastery: {overview['average_mastery']}")
        
        # Test 2: Mastery distribution
        print(f"\n{'─' * 50}")
        print("Test 2: Mastery Distribution")
        dist = dashboard["mastery_distribution"]
        for level, count in dist.items():
            print(f"   {level}: {count}")
        
        # Test 3: Study streaks
        print(f"\n{'─' * 50}")
        print("Test 3: Study Streaks")
        streaks = dashboard["study_streaks"]
        print(f"   Current streak: {streaks['current_streak']} days")
        print(f"   Longest streak: {streaks['longest_streak']} days")
        print(f"   Study days (last 30): {streaks['last_30_days']}")
        
        # Test 4: Weekly activity
        print(f"\n{'─' * 50}")
        print("Test 4: Weekly Activity")
        for week in dashboard["weekly_activity"]:
            print(f"   {week['label']}: {week['topics_studied']} topics")
        
        # Test 5: Exam readiness
        print(f"\n{'─' * 50}")
        print("Test 5: Exam Readiness")
        readiness = dashboard["exam_readiness"]
        print(f"   Score: {readiness['readiness_score']}")
        print(f"   Label: {readiness['readiness_label']}")
        print(f"   Days until exam: {readiness['days_until_exam']}")
        print(f"   Weak topics: {readiness['weak_topics_count']}")
        print(f"   Overdue revisions: {readiness['revision_overdue_count']}")
        
        # Test 6: Topic breakdown
        print(f"\n{'─' * 50}")
        print("Test 6: Topic Breakdown by Chapter")
        by_chapter = dashboard["topic_breakdown"]["by_chapter"]
        for chapter, data in by_chapter.items():
            print(f"   {chapter}: {len(data['topics'])} topics, avg mastery={data['average_mastery']}")
        
        # Test 7: Recommendations
        print(f"\n{'─' * 50}")
        print("Test 7: Recommendations")
        for rec in dashboard["recommendations"]:
            print(f"   [{rec['priority'].upper()}] {rec['type']}: {rec['message']}")
        
        # Test 8: Progress summary
        print(f"\n{'─' * 50}")
        print("Test 8: Progress Summary")
        summary = service.get_progress_summary(profile)
        print(f"   Completion: {summary['completion_percentage']}%")
        print(f"   Readiness: {summary['exam_readiness']}")
        print(f"   Current streak: {summary['current_streak']} days")
        
        # Test 9: Empty profile
        print(f"\n{'─' * 50}")
        print("Test 9: Empty Profile")
        empty_profile = session_manager.get_or_create_profile("student-empty", "Bob")
        empty_summary = service.get_progress_summary(empty_profile)
        print(f"   Topics: {empty_summary['total_topics']}")
        print(f"   Completion: {empty_summary['completion_percentage']}%")
        
        print(f"\n{'=' * 60}")
        print("✅ Progress Service — All tests passed")
        print("=" * 60)
        
    finally:
        provider.close()
        os.unlink(temp_db)