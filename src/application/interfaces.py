"""
Application Layer — Persistence Interfaces

Segregated interfaces following Interface Segregation Principle.
Composition over inheritance for flexibility.
"""

from abc import ABC, abstractmethod
from typing import Optional, List, Dict, Any
from datetime import datetime

from .config import StudentProfile, LearningSession, StudyPlan, RevisionPack


# ============================================================================
# Repository Interfaces (Segregated)
# ============================================================================

class ProfileRepository(ABC):
    """Repository for StudentProfile operations."""
    
    @abstractmethod
    def save(self, profile: StudentProfile) -> None:
        """Save or update a student profile."""
        pass
    
    @abstractmethod
    def load(self, profile_id: str) -> Optional[StudentProfile]:
        """Load a student profile by ID."""
        pass
    
    @abstractmethod
    def delete(self, profile_id: str) -> bool:
        """Delete a student profile. Returns True if deleted."""
        pass
    
    @abstractmethod
    def list_all(self, limit: int = 100, offset: int = 0) -> List[StudentProfile]:
        """List all profiles with pagination."""
        pass


class SessionRepository(ABC):
    """Repository for LearningSession operations."""
    
    @abstractmethod
    def save(self, session: LearningSession) -> None:
        """Save or update a learning session."""
        pass
    
    @abstractmethod
    def load(self, session_id: str) -> Optional[LearningSession]:
        """Load a learning session by ID."""
        pass
    
    @abstractmethod
    def delete(self, session_id: str) -> bool:
        """Delete a session. Returns True if deleted."""
        pass
    
    @abstractmethod
    def get_active(self) -> List[LearningSession]:
        """Get all currently active sessions."""
        pass
    
    @abstractmethod
    def cleanup_expired(self, timeout_minutes: int) -> int:
        """Mark sessions as expired if inactive for too long. Returns count cleaned up."""
        pass


class StudyPlanRepository(ABC):
    """Repository for StudyPlan operations."""
    
    @abstractmethod
    def save(self, plan: StudyPlan) -> None:
        """Save or update a study plan."""
        pass
    
    @abstractmethod
    def load(self, plan_id: str) -> Optional[StudyPlan]:
        """Load a study plan by ID."""
        pass
    
    @abstractmethod
    def delete(self, plan_id: str) -> bool:
        """Delete a plan. Returns True if deleted."""
        pass
    
    @abstractmethod
    def find_by_profile(self, profile_id: str) -> List[StudyPlan]:
        """Find all plans for a profile."""
        pass


class RevisionRepository(ABC):
    """Repository for RevisionPack operations."""
    
    @abstractmethod
    def save(self, pack: RevisionPack) -> None:
        """Save or update a revision pack."""
        pass
    
    @abstractmethod
    def load(self, pack_id: str) -> Optional[RevisionPack]:
        """Load a revision pack by ID."""
        pass
    
    @abstractmethod
    def delete(self, pack_id: str) -> bool:
        """Delete a pack. Returns True if deleted."""
        pass
    
    @abstractmethod
    def find_by_profile(self, profile_id: str) -> List[RevisionPack]:
        """Find all packs for a profile."""
        pass


# ============================================================================
# Optional Interfaces (Mixins)
# ============================================================================

class TransactionAware(ABC):
    """Optional interface for providers that support transactions."""
    
    @abstractmethod
    def begin_transaction(self) -> None:
        """Begin a transaction."""
        pass
    
    @abstractmethod
    def commit_transaction(self) -> None:
        """Commit the current transaction."""
        pass
    
    @abstractmethod
    def rollback_transaction(self) -> None:
        """Rollback the current transaction."""
        pass


class SearchableProfileRepository(ABC):
    """Optional interface for search capabilities."""
    
    @abstractmethod
    def search(self, query: str, limit: int = 20) -> List[StudentProfile]:
        """Search profiles by name or ID."""
        pass
    
    @abstractmethod
    def find_by_topic(self, topic_id: str) -> List[StudentProfile]:
        """Find all profiles that have studied a specific topic."""
        pass


class ConnectionAware(ABC):
    """Optional interface for connection management."""
    
    @abstractmethod
    def close(self) -> None:
        """Close the persistence connection."""
        pass
    
    @abstractmethod
    def is_connected(self) -> bool:
        """Check if connection is active."""
        pass


# ============================================================================
# Composite Interface (for convenience)
# ============================================================================

class PersistenceProvider(ConnectionAware, ABC):
    """
    Container/facade for repository implementations.

    Exposes the application's repositories through properties.
    """

    @property
    @abstractmethod
    def profiles(self) -> ProfileRepository:
        pass

    @property
    @abstractmethod
    def sessions(self) -> SessionRepository:
        pass

    @property
    @abstractmethod
    def plans(self) -> StudyPlanRepository:
        pass

    @property
    @abstractmethod
    def revisions(self) -> RevisionRepository:
        pass