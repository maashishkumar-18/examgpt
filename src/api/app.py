"""
FastAPI Application Factory
Builds the FastAPI app with all middleware, routers, and error handlers.
"""

from contextlib import asynccontextmanager
import logging
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from starlette.middleware.base import BaseHTTPMiddleware

from src.api.middleware import (
    RequestIDMiddleware,
    TimingMiddleware,
    StructuredLoggingMiddleware,
    ErrorHandlingMiddleware,
    validation_error_handler,
)
from src.api.dependencies import get_container, get_config

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application lifespan manager.
    
    Startup: Initialize DB, warm vector store, verify LLM provider.
    Shutdown: Close connections, flush logs.
    """
    logger.info("Starting ExamGPT application...")
    
    container = get_container()
    config = get_config()
    
    # Initialize database
    try:
        db = container.db_provider
        logger.info(f"✅ Database initialized at {config.db_path}")
    except Exception as e:
        logger.error(f"❌ Database initialization failed: {e}")
        raise
    
    # Initialize vector store
    try:
        vs = container.vector_store
        stats = vs.get_index_stats()
        logger.info(
            f"✅ Vector store initialized "
            f"(dimension: {stats.get('dimension')}, "
            f"vectors: {stats.get('total_vector_count', 0)})"
        )
    except Exception as e:
        logger.error(f"❌ Vector store initialization failed: {e}")
        raise
    
    # Warm LLM provider (non-fatal)
    try:
        gen_orch = container.generation_orchestrator
        logger.info("✅ LLM provider warmed up")
    except Exception as e:
        logger.warning(f"⚠️ LLM provider warmup failed: {e}")

    # Warm the reranker's cross-encoder model (non-fatal). It's lazy-loaded
    # from sentence-transformers on first use — downloading/initializing
    # the PyTorch model takes ~30-50s, which otherwise happens inside the
    # first real retrieval request and blows the retrieval timeout budget
    # every time, discarding an otherwise-successful retrieval.
    try:
        retrieval_orch = container.retrieval_orchestrator
        _ = retrieval_orch.reranker.backend.model  # triggers lazy CrossEncoder load
        logger.info("✅ Reranker model warmed up")
    except Exception as e:
        logger.warning(f"⚠️ Reranker warmup failed: {e}")

    # Load the persisted BM25 keyword-search corpus from disk (non-fatal —
    # a brand-new deployment has no corpus yet; it's built as documents are
    # ingested, see IngestionService).
    try:
        hybrid_search = container.retrieval_orchestrator.hybrid_search
        hybrid_search.initialize_indices()
        if hybrid_search._keyword_backend_used == "bm25":
            logger.info(
                f"✅ BM25 keyword index loaded "
                f"({len(hybrid_search.keyword_search.bm25_index.documents)} chunks)"
            )
        else:
            logger.info("ℹ️ No BM25 index on disk yet — keyword search will build it as documents are ingested")
    except Exception as e:
        logger.warning(f"⚠️ BM25 index load failed: {e}")

    logger.info(f"✅ ExamGPT v1.0.0 ready (environment: {config.environment})")
    
    yield
    
    # Shutdown
    logger.info("Shutting down ExamGPT...")
    try:
        db.close()
        logger.info("✅ Database connections closed")
    except Exception as e:
        logger.error(f"❌ Error closing database: {e}")
    
    try:
        vs.close()
        logger.info("✅ Vector store connections closed")
    except Exception as e:
        logger.error(f"❌ Error closing vector store: {e}")
    
    logging.shutdown()
    logger.info("✅ Application shutdown complete")


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    config = get_config()
    
    app = FastAPI(
        title="ExamGPT",
        description="AI-powered exam preparation platform",
        version="1.0.0",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )
    
    # ── Middleware (outermost first) ──────────────────────────────
    
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origins or ["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    
    app.add_middleware(ErrorHandlingMiddleware)
    app.add_middleware(StructuredLoggingMiddleware)
    app.add_middleware(RequestIDMiddleware)
    app.add_middleware(TimingMiddleware)
    
    # ── Error Handlers ───────────────────────────────────────────
    
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    
    # ── Routers ──────────────────────────────────────────────────
    
    from src.api.routes.health import router as health_router
    from src.api.routes.exams import router as exams_router
    from src.api.routes.documents import router as documents_router
    from src.api.routes.learning import router as learning_router
    from src.api.routes.planner import router as planner_router
    from src.api.routes.revision import router as revision_router
    from src.api.routes.progress import router as progress_router
    from src.api.routes.profile import router as profile_router
    from src.api.routes.dashboard import router as dashboard_router

    app.include_router(health_router, prefix="/api/v1")
    app.include_router(exams_router, prefix="/api/v1")
    app.include_router(documents_router, prefix="/api/v1")
    app.include_router(learning_router, prefix="/api/v1")
    app.include_router(planner_router, prefix="/api/v1")
    app.include_router(revision_router, prefix="/api/v1")
    app.include_router(progress_router, prefix="/api/v1")
    app.include_router(profile_router, prefix="/api/v1")
    app.include_router(dashboard_router, prefix="/api/v1")

    logger.info(
        f"Registered {len(app.routes)} routes across 9 route modules"
    )
    
    return app


if __name__ == "__main__":
    import uvicorn
    
    app = create_app()
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="info")