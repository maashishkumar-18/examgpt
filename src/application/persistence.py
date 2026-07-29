"""
Persistence Provider — SQLite Implementation
Implements all segregated repository interfaces via composition.

Architecture:
    SQLiteProvider composes:
    - SQLiteProfileRepository
    - SQLiteSessionRepository
    - SQLiteStudyPlanRepository
    - SQLiteRevisionRepository

Each repository shares a single SQLite connection via SQLiteConnectionManager.
"""

import sqlite3
import json
import os
import logging
import threading
from typing import Optional, List, Dict, Any
from datetime import datetime, timezone
from pathlib import Path

from src.application.config import (
    StudentProfile,
    LearningSession,
    StudyPlan,
    RevisionPack,
    TopicMastery,
    SessionType,
    LearningMode,
    TopicStatus,
)

from src.application.interfaces import (
    ProfileRepository,
    SessionRepository,
    StudyPlanRepository,
    RevisionRepository,
    PersistenceProvider,
    ConnectionAware,
)

from src.application.exceptions import (
    PersistenceError,
    PersistenceConnectionError,
)

logger = logging.getLogger(__name__)


# ============================================================================
# SQLite Connection Manager
# ============================================================================

class SQLiteConnectionManager(ConnectionAware):
    """
    Manages SQLite database connections with thread-local storage.
    Handles connection lifecycle and table initialization.
    """
    
    def __init__(self, db_path: str = "examgpt.db"):
        db_path = os.getenv("EXAMGPT_DB_PATH", db_path)
        self.db_path = str(Path(db_path).resolve())
        self._local = threading.local()
        self._ensure_tables()
        logger.info(f"SQLiteConnectionManager initialized: {self.db_path}")
    
    def get_connection(self) -> sqlite3.Connection:
        """Get thread-local database connection."""
        if not hasattr(self._local, 'connection') or self._local.connection is None:
            try:
                conn = sqlite3.connect(self.db_path)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA foreign_keys=ON")
                # Second line of defense behind SessionManager's in-process
                # per-profile locks (see session_manager.py's "Concurrency
                # Strategy" note): if SQLite's single-writer lock is ever
                # contended — including across multiple OS processes, which
                # in-process locks cannot serialize — wait and retry for up
                # to 5s instead of immediately raising "database is locked".
                conn.execute("PRAGMA busy_timeout=5000")
                self._local.connection = conn
            except sqlite3.Error as e:
                raise PersistenceConnectionError(f"Failed to connect to database: {e}")
        return self._local.connection
    
    def close(self) -> None:
        """Close the database connection."""
        if hasattr(self._local, 'connection') and self._local.connection:
            try:
                self._local.connection.close()
            except sqlite3.Error as e:
                logger.warning(f"Error closing connection: {e}")
            finally:
                self._local.connection = None
    
    def is_connected(self) -> bool:
        """Check if connection is active."""
        if not hasattr(self._local, 'connection') or self._local.connection is None:
            return False
        try:
            self._local.connection.execute("SELECT 1")
            return True
        except sqlite3.Error:
            return False
    
    def _ensure_tables(self) -> None:
        """Create tables if they don't exist."""
        conn = self.get_connection()
        
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS profiles (
                profile_id TEXT PRIMARY KEY,
                data JSON NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                profile_id TEXT NOT NULL,
                data JSON NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (profile_id) REFERENCES profiles(profile_id)
                    ON DELETE CASCADE
            );
            
            CREATE TABLE IF NOT EXISTS study_plans (
                plan_id TEXT PRIMARY KEY,
                profile_id TEXT NOT NULL,
                data JSON NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (profile_id) REFERENCES profiles(profile_id)
                    ON DELETE CASCADE
            );
            
            CREATE TABLE IF NOT EXISTS revision_packs (
                pack_id TEXT PRIMARY KEY,
                profile_id TEXT NOT NULL,
                data JSON NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (profile_id) REFERENCES profiles(profile_id)
                    ON DELETE CASCADE
            );
            
            CREATE INDEX IF NOT EXISTS idx_sessions_profile 
                ON sessions(profile_id);
            CREATE INDEX IF NOT EXISTS idx_study_plans_profile 
                ON study_plans(profile_id);
            CREATE INDEX IF NOT EXISTS idx_revision_packs_profile 
                ON revision_packs(profile_id);
            
            CREATE INDEX IF NOT EXISTS idx_sessions_updated 
                ON sessions(updated_at);
            CREATE INDEX IF NOT EXISTS idx_study_plans_updated 
                ON study_plans(updated_at);
        """)
        
        conn.commit()
        logger.debug("Database tables ensured")


# ============================================================================
# SQLite Profile Repository
# ============================================================================

class SQLiteProfileRepository(ProfileRepository):
    """SQLite implementation of ProfileRepository."""
    
    def __init__(self, connection_manager: SQLiteConnectionManager):
        self._cm = connection_manager
    
    def save(self, profile: StudentProfile) -> None:
        """Save or update a student profile."""
        conn = self._cm.get_connection()
        now = datetime.now(timezone.utc).isoformat()
        profile.updated_at = datetime.now(timezone.utc)
        
        try:
            conn.execute(
                """INSERT INTO profiles (profile_id, data, created_at, updated_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(profile_id) DO UPDATE SET
                   data = excluded.data,
                   updated_at = excluded.updated_at""",
                (profile.profile_id, json.dumps(profile.to_dict()), now, now)
            )
            conn.commit()
            logger.debug(f"Saved profile: {profile.profile_id}")
        except sqlite3.Error as e:
            conn.rollback()
            raise PersistenceError(f"Failed to save profile '{profile.profile_id}': {e}")
    
    def load(self, profile_id: str) -> Optional[StudentProfile]:
        """Load a student profile by ID."""
        conn = self._cm.get_connection()
        
        try:
            row = conn.execute(
                "SELECT data FROM profiles WHERE profile_id = ?",
                (profile_id,)
            ).fetchone()
            
            if row is None:
                return None
            
            data = json.loads(row["data"])
            return StudentProfile.from_dict(data)
            
        except sqlite3.Error as e:
            raise PersistenceError(f"Failed to load profile '{profile_id}': {e}")
        except Exception as e:
            raise PersistenceError(f"Failed to deserialize profile '{profile_id}': {e}")
    
    def delete(self, profile_id: str) -> bool:
        """
        Delete a profile and all associated data.
        
        Note: ON DELETE CASCADE handles the related records.
        """
        conn = self._cm.get_connection()
        
        try:
            cursor = conn.execute(
                "DELETE FROM profiles WHERE profile_id = ?",
                (profile_id,)
            )
            conn.commit()
            deleted = cursor.rowcount > 0
            
            if deleted:
                logger.info(f"Deleted profile: {profile_id}")
            
            return deleted
            
        except sqlite3.Error as e:
            conn.rollback()
            raise PersistenceError(f"Failed to delete profile '{profile_id}': {e}")
    
    def list_all(self, limit: int = 100, offset: int = 0) -> List[StudentProfile]:
        """List all profiles with pagination."""
        conn = self._cm.get_connection()
        
        try:
            rows = conn.execute(
                "SELECT data FROM profiles ORDER BY updated_at DESC LIMIT ? OFFSET ?",
                (limit, offset)
            ).fetchall()
            
            return [StudentProfile.from_dict(json.loads(row["data"])) for row in rows]
            
        except sqlite3.Error as e:
            raise PersistenceError(f"Failed to list profiles: {e}")


# ============================================================================
# SQLite Session Repository
# ============================================================================

class SQLiteSessionRepository(SessionRepository):
    """SQLite implementation of SessionRepository."""
    
    def __init__(self, connection_manager: SQLiteConnectionManager):
        self._cm = connection_manager
    
    def save(self, session: LearningSession) -> None:
        """Save or update a learning session with proper profile reference."""
        conn = self._cm.get_connection()
        now = datetime.now(timezone.utc).isoformat()
        
        profile_id = session.profile_id
        if not profile_id:
            raise PersistenceError(
                f"Session '{session.session_id}' has no profile_id. "
                "Cannot save session without a profile reference."
            )
        
        # Ensure the profile exists
        profile_check = conn.execute(
            "SELECT 1 FROM profiles WHERE profile_id = ?",
            (profile_id,)
        ).fetchone()
        
        if not profile_check:
            raise PersistenceError(
                f"Cannot save session: profile '{profile_id}' does not exist"
            )
        
        try:
            conn.execute(
                """INSERT INTO sessions (session_id, profile_id, data, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(session_id) DO UPDATE SET
                   data = excluded.data,
                   profile_id = excluded.profile_id,
                   updated_at = excluded.updated_at""",
                (session.session_id, profile_id, json.dumps(session.to_dict()), now, now)
            )
            conn.commit()
            logger.debug(f"Saved session: {session.session_id} for profile: {profile_id}")
        except sqlite3.Error as e:
            conn.rollback()
            raise PersistenceError(f"Failed to save session '{session.session_id}': {e}")
    
    def load(self, session_id: str) -> Optional[LearningSession]:
        """Load a learning session by ID."""
        conn = self._cm.get_connection()
        
        try:
            row = conn.execute(
                "SELECT data FROM sessions WHERE session_id = ?",
                (session_id,)
            ).fetchone()
            
            if row is None:
                return None
            
            return LearningSession.from_dict(json.loads(row["data"]))
            
        except sqlite3.Error as e:
            raise PersistenceError(f"Failed to load session '{session_id}': {e}")
    
    def delete(self, session_id: str) -> bool:
        """Delete a session."""
        conn = self._cm.get_connection()
        
        try:
            cursor = conn.execute(
                "DELETE FROM sessions WHERE session_id = ?",
                (session_id,)
            )
            conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as e:
            conn.rollback()
            raise PersistenceError(f"Failed to delete session '{session_id}': {e}")
    
    def get_active(self) -> List[LearningSession]:
        """Get all currently active sessions."""
        conn = self._cm.get_connection()
        
        try:
            rows = conn.execute(
                "SELECT data FROM sessions WHERE json_extract(data, '$.is_active') = 1"
            ).fetchall()
            
            sessions = []
            for row in rows:
                session = LearningSession.from_dict(json.loads(row["data"]))
                if session.is_active:
                    sessions.append(session)
            
            return sessions
            
        except sqlite3.Error as e:
            raise PersistenceError(f"Failed to get active sessions: {e}")
    
    def get_sessions_for_profile(self, profile_id: str) -> List[LearningSession]:
        """Get all sessions for a specific profile."""
        conn = self._cm.get_connection()
        
        try:
            rows = conn.execute(
                "SELECT data FROM sessions WHERE profile_id = ? ORDER BY updated_at DESC",
                (profile_id,)
            ).fetchall()
            
            return [LearningSession.from_dict(json.loads(row["data"])) for row in rows]
            
        except sqlite3.Error as e:
            raise PersistenceError(f"Failed to get sessions for profile '{profile_id}': {e}")
    
    def cleanup_expired(self, timeout_minutes: int) -> int:
        """Mark sessions as expired if inactive for too long."""
        conn = self._cm.get_connection()
        count = 0
        
        try:
            rows = conn.execute(
                "SELECT session_id, data FROM sessions WHERE json_extract(data, '$.is_active') = 1"
            ).fetchall()
            
            now = datetime.now(timezone.utc)
            
            for row in rows:
                session_data = json.loads(row["data"])
                started_at = datetime.fromisoformat(session_data["started_at"])
                
                elapsed = (now - started_at).total_seconds() / 60.0
                
                if elapsed > timeout_minutes:
                    session_data["is_active"] = False
                    session_data["ended_at"] = now.isoformat()
                    conn.execute(
                        """UPDATE sessions 
                           SET data = ?, updated_at = ? 
                           WHERE session_id = ?""",
                        (json.dumps(session_data), now.isoformat(), row["session_id"])
                    )
                    count += 1
            
            conn.commit()
            
            if count > 0:
                logger.info(f"Cleaned up {count} expired sessions")
            
            return count
            
        except sqlite3.Error as e:
            conn.rollback()
            raise PersistenceError(f"Failed to cleanup sessions: {e}")


# ============================================================================
# SQLite Study Plan Repository
# ============================================================================

class SQLiteStudyPlanRepository(StudyPlanRepository):
    """SQLite implementation of StudyPlanRepository."""
    
    def __init__(self, connection_manager: SQLiteConnectionManager):
        self._cm = connection_manager
    
    def save(self, plan: StudyPlan) -> None:
        """Save or update a study plan with proper profile reference."""
        conn = self._cm.get_connection()
        now = datetime.now(timezone.utc).isoformat()
        
        profile_id = plan.profile_id
        if not profile_id:
            raise PersistenceError(
                f"Study plan '{plan.plan_id}' has no profile_id. "
                "Cannot save plan without a profile reference."
            )
        
        # Ensure the profile exists
        profile_check = conn.execute(
            "SELECT 1 FROM profiles WHERE profile_id = ?",
            (profile_id,)
        ).fetchone()
        
        if not profile_check:
            raise PersistenceError(
                f"Cannot save study plan: profile '{profile_id}' does not exist"
            )
        
        try:
            conn.execute(
                """INSERT INTO study_plans (plan_id, profile_id, data, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(plan_id) DO UPDATE SET
                   data = excluded.data,
                   profile_id = excluded.profile_id,
                   updated_at = excluded.updated_at""",
                (plan.plan_id, profile_id, json.dumps(plan.to_dict()), now, now)
            )
            conn.commit()
            logger.debug(f"Saved study plan: {plan.plan_id} for profile: {profile_id}")
        except sqlite3.Error as e:
            conn.rollback()
            raise PersistenceError(f"Failed to save study plan '{plan.plan_id}': {e}")
    
    def load(self, plan_id: str) -> Optional[StudyPlan]:
        """Load a study plan by ID."""
        conn = self._cm.get_connection()
        
        try:
            row = conn.execute(
                "SELECT data FROM study_plans WHERE plan_id = ?",
                (plan_id,)
            ).fetchone()
            
            if row is None:
                return None
            
            return StudyPlan.from_dict(json.loads(row["data"]))
            
        except sqlite3.Error as e:
            raise PersistenceError(f"Failed to load study plan '{plan_id}': {e}")
    
    def delete(self, plan_id: str) -> bool:
        """Delete a study plan."""
        conn = self._cm.get_connection()
        try:
            cursor = conn.execute("DELETE FROM study_plans WHERE plan_id = ?", (plan_id,))
            conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as e:
            conn.rollback()
            raise PersistenceError(f"Failed to delete study plan '{plan_id}': {e}")
    
    def find_by_profile(self, profile_id: str) -> List[StudyPlan]:
        """Find all plans for a profile."""
        conn = self._cm.get_connection()
        try:
            rows = conn.execute(
                "SELECT data FROM study_plans WHERE profile_id = ? ORDER BY updated_at DESC",
                (profile_id,)
            ).fetchall()
            return [StudyPlan.from_dict(json.loads(row["data"])) for row in rows]
        except sqlite3.Error as e:
            raise PersistenceError(f"Failed to find plans for profile '{profile_id}': {e}")


# ============================================================================
# SQLite Revision Repository
# ============================================================================

class SQLiteRevisionRepository(RevisionRepository):
    """SQLite implementation of RevisionRepository."""
    
    def __init__(self, connection_manager: SQLiteConnectionManager):
        self._cm = connection_manager
    
    def save(self, pack: RevisionPack) -> None:
        """Save or update a revision pack with proper profile reference."""
        conn = self._cm.get_connection()
        now = datetime.now(timezone.utc).isoformat()
        
        profile_id = pack.profile_id
        if not profile_id:
            raise PersistenceError(
                f"Revision pack '{pack.pack_id}' has no profile_id. "
                "Cannot save pack without a profile reference."
            )
        
        # Ensure the profile exists
        profile_check = conn.execute(
            "SELECT 1 FROM profiles WHERE profile_id = ?",
            (profile_id,)
        ).fetchone()
        
        if not profile_check:
            raise PersistenceError(
                f"Cannot save revision pack: profile '{profile_id}' does not exist"
            )
        
        try:
            conn.execute(
                """INSERT INTO revision_packs (pack_id, profile_id, data, created_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(pack_id) DO UPDATE SET
                   data = excluded.data,
                   profile_id = excluded.profile_id""",
                (pack.pack_id, profile_id, json.dumps(pack.to_dict()), now)
            )
            conn.commit()
            logger.debug(f"Saved revision pack: {pack.pack_id} for profile: {profile_id}")
        except sqlite3.Error as e:
            conn.rollback()
            raise PersistenceError(f"Failed to save revision pack '{pack.pack_id}': {e}")
    
    def load(self, pack_id: str) -> Optional[RevisionPack]:
        """Load a revision pack by ID."""
        conn = self._cm.get_connection()
        
        try:
            row = conn.execute(
                "SELECT data FROM revision_packs WHERE pack_id = ?",
                (pack_id,)
            ).fetchone()
            
            if row is None:
                return None
            
            return RevisionPack.from_dict(json.loads(row["data"]))
            
        except sqlite3.Error as e:
            raise PersistenceError(f"Failed to load revision pack '{pack_id}': {e}")
    
    def delete(self, pack_id: str) -> bool:
        """Delete a revision pack."""
        conn = self._cm.get_connection()
        try:
            cursor = conn.execute("DELETE FROM revision_packs WHERE pack_id = ?", (pack_id,))
            conn.commit()
            return cursor.rowcount > 0
        except sqlite3.Error as e:
            conn.rollback()
            raise PersistenceError(f"Failed to delete revision pack '{pack_id}': {e}")
    
    def find_by_profile(self, profile_id: str) -> List[RevisionPack]:
        """Find all packs for a profile."""
        conn = self._cm.get_connection()
        try:
            rows = conn.execute(
                "SELECT data FROM revision_packs WHERE profile_id = ? ORDER BY created_at DESC",
                (profile_id,)
            ).fetchall()
            return [RevisionPack.from_dict(json.loads(row["data"])) for row in rows]
        except sqlite3.Error as e:
            raise PersistenceError(f"Failed to find packs for profile '{profile_id}': {e}")


# ============================================================================
# SQLite Provider (Composition)
# ============================================================================

class SQLiteProvider(PersistenceProvider, ConnectionAware):
    """
    SQLite implementation of all repository interfaces.
    
    Composes the four repository implementations and exposes them
    via the required properties.
    """
    
    def __init__(self, db_path: str = "examgpt.db"):
        self._cm = SQLiteConnectionManager(db_path)
        
        self._profiles = SQLiteProfileRepository(self._cm)
        self._sessions = SQLiteSessionRepository(self._cm)
        self._plans = SQLiteStudyPlanRepository(self._cm)
        self._revisions = SQLiteRevisionRepository(self._cm)
        
        logger.info(f"SQLiteProvider initialized: {self._cm.db_path}")
    
    # ========================================================================
    # Required Properties from PersistenceProvider interface
    # ========================================================================
    
    @property
    def profiles(self) -> ProfileRepository:
        """Get the profile repository."""
        return self._profiles
    
    @property
    def sessions(self) -> SessionRepository:
        """Get the session repository."""
        return self._sessions
    
    @property
    def plans(self) -> StudyPlanRepository:
        """Get the study plan repository."""
        return self._plans
    
    @property
    def revisions(self) -> RevisionRepository:
        """Get the revision repository."""
        return self._revisions
    
    # ========================================================================
    # ConnectionAware implementation
    # ========================================================================
    
    def close(self) -> None:
        """Close the database connection."""
        self._cm.close()
    
    def is_connected(self) -> bool:
        """Check if connection is active."""
        return self._cm.is_connected()


# ============================================================================
# Validation
# ============================================================================

if __name__ == "__main__":
    print("=" * 60)
    print("SQLite Provider - Validation")
    print("=" * 60)
    
    import tempfile
    
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        temp_db = f.name
    
    try:
        provider = SQLiteProvider(temp_db)
        
        print(f"\n📋 Database: {temp_db}")
        print(f"   Connected: {provider.is_connected()}")
        
        # Test 1: Save and load profile (uses profiles.save)
        print(f"\n{'─' * 50}")
        print("Test 1: Save and Load Profile")
        
        now = datetime.now(timezone.utc)
        profile = StudentProfile(
            profile_id="test-student",
            created_at=now,
            updated_at=now,
            display_name="Test Student",
        )
        
        provider.profiles.save(profile)
        loaded = provider.profiles.load("test-student")
        print(f"   Saved: {profile.profile_id}")
        print(f"   Loaded: {loaded.profile_id if loaded else 'None'}")
        print(f"   Match: {loaded is not None and loaded.profile_id == profile.profile_id}")
        
        # Test 2: Save and load session (uses sessions.save)
        print(f"\n{'─' * 50}")
        print("Test 2: Save and Load Session")
        session = LearningSession(
            session_id="test-session-001",
            profile_id="test-student",
            session_type=SessionType.LEARNING,
            started_at=now,
            current_topic_name="Inventory Management",
            mode=LearningMode.CONTEXT_AWARE,
        )
        provider.sessions.save(session)
        loaded_session = provider.sessions.load("test-session-001")
        print(f"   Session ID: {loaded_session.session_id if loaded_session else 'None'}")
        print(f"   Topic: {loaded_session.current_topic_name if loaded_session else 'None'}")
        
        # Test 3: Save and load study plan (uses plans.save)
        print(f"\n{'─' * 50}")
        print("Test 3: Save and Load Study Plan")
        plan = StudyPlan(
            plan_id="test-plan-001",
            profile_id="test-student",
            created_at=now,
        )
        provider.plans.save(plan)
        loaded_plan = provider.plans.load("test-plan-001")
        print(f"   Plan ID: {loaded_plan.plan_id if loaded_plan else 'None'}")
        
        # Test 4: Save and load revision pack (uses revisions.save)
        print(f"\n{'─' * 50}")
        print("Test 4: Save and Load Revision Pack")
        from src.application.config import RevisionPackSize
        pack = RevisionPack(
            pack_id="test-pack-001",
            profile_id="test-student",
            pack_size=RevisionPackSize.THIRTY_MINUTES,
            created_at=now,
            notes="Sample revision notes",
        )
        provider.revisions.save(pack)
        loaded_pack = provider.revisions.load("test-pack-001")
        print(f"   Pack ID: {loaded_pack.pack_id if loaded_pack else 'None'}")
        print(f"   Notes: {loaded_pack.notes[:50] if loaded_pack else 'None'}...")
        
        # Test 5: Verify all saves went to correct tables
        print(f"\n{'─' * 50}")
        print("Test 5: Cross-Table Verification")
        print(f"   Profile exists: {provider.profiles.load('test-student') is not None}")
        print(f"   Session exists: {provider.sessions.load('test-session-001') is not None}")
        print(f"   Plan exists: {provider.plans.load('test-plan-001') is not None}")
        print(f"   Pack exists: {provider.revisions.load('test-pack-001') is not None}")
        
        # Test 6: Serialization roundtrip
        print(f"\n{'─' * 50}")
        print("Test 6: Serialization Roundtrip")
        profile2 = StudentProfile(
            profile_id="roundtrip-test",
            created_at=now,
            updated_at=now,
            display_name="Roundtrip",
        )
        profile2.create_exam("Roundtrip Exam")
        topic = TopicMastery(
            topic_id="t1",
            topic_name="Test Topic",
            chapter="Ch1",
            course="Course",
            mastery_score=0.85,
            status=TopicStatus.COMPLETED,
            last_studied_at=now,
        )
        profile2.topics["t1"] = topic
        
        provider.profiles.save(profile2)
        loaded2 = provider.profiles.load("roundtrip-test")
        
        print(f"   Original topics: {len(profile2.topics)}")
        print(f"   Loaded topics: {len(loaded2.topics) if loaded2 else 0}")
        assert loaded2 is not None and "t1" in loaded2.topics, (
            "Topic mutated via profile2.topics['t1']=... did not survive a save/load "
            "roundtrip through the active Exam"
        )
        t = loaded2.topics["t1"]
        print(f"   Topic mastery: {t.mastery_score:.2f}")
        print(f"   Topic status: {t.status.value}")
        assert loaded2.active_exam.title == "Roundtrip Exam"
        print(f"   ✅ Exam container ('{loaded2.active_exam.title}') survived the roundtrip too")

        # Test 7: Verify repository types
        print(f"\n{'─' * 50}")
        print("Test 7: Repository Type Verification")
        print(f"   profiles type: {type(provider.profiles).__name__}")
        print(f"   sessions type: {type(provider.sessions).__name__}")
        print(f"   plans type: {type(provider.plans).__name__}")
        print(f"   revisions type: {type(provider.revisions).__name__}")
        
        # Cleanup
        provider.profiles.delete("roundtrip-test")
        provider.profiles.delete("test-student")
        
        print(f"\n{'=' * 60}")
        print("✅ SQLite Provider — All tests passed")
        print("=" * 60)
        
    finally:
        provider.close()
        os.unlink(temp_db)