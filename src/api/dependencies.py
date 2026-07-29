"""
Dependency Injection
Provides all controllers and services to API endpoints.
"""

import os
import logging
from typing import Optional
from functools import lru_cache

from src.ingestion.vector_store import VectorStore
from src.retrieval.orchestrator import RetrievalOrchestrator
from src.generation.orchestrator import GenerationOrchestrator
from src.application.persistence import SQLiteProvider
from src.application.session_manager import SessionManager
from src.application.adaptive_engine import AdaptiveEngine
from src.application.learning_controller import LearningController
from src.application.planner_controller import PlannerController
from src.application.revision_controller import RevisionController
from src.application.progress_service import ProgressService
from src.application.config import StudentProfile, AppConfig
from src.application.exceptions import ProfileNotFoundError
from src.api.services.ingestion_service import IngestionService
from src.api.services.document_service import DocumentService

logger = logging.getLogger(__name__)

# ============================================================================
# Configuration
# ============================================================================

@lru_cache()
def get_config() -> AppConfig:
    """Load application configuration from environment."""
    return AppConfig.from_env()


class ServiceContainer:
    """
    Service container for all application services.
    
    Centralizes object creation and wiring.
    """
    
    def __init__(self):
        self._config = get_config()
        self._vector_store = None
        self._db_provider = None
        self._session_manager = None
        self._adaptive_engine = None
        self._retrieval_orchestrator = None
        self._generation_orchestrator = None
        
        # Controllers
        self._learning_controller = None
        self._planner_controller = None
        self._revision_controller = None
        self._progress_service = None
        self._document_service = None
        self._ingestion_service = None
    
    @property
    def config(self) -> AppConfig:
        return self._config
    
    @property
    def vector_store(self) -> VectorStore:
        if self._vector_store is None:
            self._vector_store = VectorStore(
                api_key=self.config.pinecone_api_key,
                index_name=self.config.pinecone_index,
                cloud=self.config.pinecone_cloud,
                region=self.config.pinecone_region,
            )
        return self._vector_store
    
    @property
    def db_provider(self) -> SQLiteProvider:
        if self._db_provider is None:
            self._db_provider = SQLiteProvider(db_path=self.config.db_path)
        return self._db_provider
    
    @property
    def session_manager(self) -> SessionManager:
        if self._session_manager is None:
            self._session_manager = SessionManager(
                profile_repo=self.db_provider.profiles,
                session_repo=self.db_provider.sessions,
            )
        return self._session_manager
    
    @property
    def adaptive_engine(self) -> AdaptiveEngine:
        if self._adaptive_engine is None:
            self._adaptive_engine = AdaptiveEngine()
        return self._adaptive_engine
    
    @property
    def retrieval_orchestrator(self) -> RetrievalOrchestrator:
        if self._retrieval_orchestrator is None:
            self._retrieval_orchestrator = RetrievalOrchestrator(
                vector_store=self.vector_store,
            )
        return self._retrieval_orchestrator
    
    @property
    def generation_orchestrator(self) -> GenerationOrchestrator:
        if self._generation_orchestrator is None:
            self._generation_orchestrator = GenerationOrchestrator()
        return self._generation_orchestrator
    
    @property
    def learning_controller(self) -> LearningController:
        if self._learning_controller is None:
            self._learning_controller = LearningController(
                session_manager=self.session_manager,
                retrieval_orchestrator=self.retrieval_orchestrator,
                generation_orchestrator=self.generation_orchestrator,
                adaptive_engine=self.adaptive_engine,
                document_service=self.document_service,
            )
        return self._learning_controller

    @property
    def planner_controller(self) -> PlannerController:
        if self._planner_controller is None:
            self._planner_controller = PlannerController(
                session_manager=self.session_manager,
                retrieval_orchestrator=self.retrieval_orchestrator,
                generation_orchestrator=self.generation_orchestrator,
                adaptive_engine=self.adaptive_engine,
                document_service=self.document_service,
            )
        return self._planner_controller

    @property
    def revision_controller(self) -> RevisionController:
        if self._revision_controller is None:
            self._revision_controller = RevisionController(
                session_manager=self.session_manager,
                retrieval_orchestrator=self.retrieval_orchestrator,
                generation_orchestrator=self.generation_orchestrator,
                revision_repo=self.db_provider.revisions,
                adaptive_engine=self.adaptive_engine,
                document_service=self.document_service,
            )
        return self._revision_controller
    
    @property
    def progress_service(self) -> ProgressService:
        if self._progress_service is None:
            self._progress_service = ProgressService(
                session_manager=self.session_manager,
                adaptive_engine=self.adaptive_engine,
            )
        return self._progress_service
    
    @property
    def document_service(self) -> DocumentService:
        if self._document_service is None:
            from src.api.services.document_service import DocumentService
            self._document_service = DocumentService(self.db_provider)
        return self._document_service

    @property
    def ingestion_service(self) -> IngestionService:
        if self._ingestion_service is None:
            from src.api.services.ingestion_service import IngestionService
            self._ingestion_service = IngestionService(
                vector_store=self.vector_store,
                document_service=self.document_service,
                hybrid_search=self.retrieval_orchestrator.hybrid_search,
            )
        return self._ingestion_service


# Global container instance
_container = None


def get_container() -> ServiceContainer:
    """Get or create the service container (singleton)."""
    global _container
    if _container is None:
        _container = ServiceContainer()
    return _container


# ============================================================================
# Dependency getters for FastAPI
# ============================================================================

async def get_current_profile(
    profile_id: str = "default",  # Override via header/auth later
) -> StudentProfile:
    """
    Get current user's profile.
    
    For MVP: uses a default profile_id.
    Future: extracted from auth token.
    """
    container = get_container()
    session_manager = container.session_manager
    profile = session_manager.get_or_create_profile(profile_id)
    return profile


# Convenience aliases
get_learning_controller = lambda: get_container().learning_controller
get_planner_controller = lambda: get_container().planner_controller
get_revision_controller = lambda: get_container().revision_controller
get_progress_service = lambda: get_container().progress_service
get_vector_store = lambda: get_container().vector_store
get_db_provider = lambda: get_container().db_provider