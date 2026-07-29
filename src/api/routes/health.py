"""
Health check endpoint.
"""

import sys
import logging
from datetime import datetime, timezone
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from src.api.dependencies import get_container
from src.api import __version__ as api_version
from src.application import __version__ as app_version

logger = logging.getLogger(__name__)

router = APIRouter(tags=["System"])


@router.get("/health")
async def health_check(request: Request):
    """
    Health check with component status.
    
    Checks:
    - Database connectivity
    - Vector store availability
    - LLM provider availability (lazy)
    - Retrieval orchestrator initialization
    """
    container = get_container()
    components = {}
    config = container.config
    
    # Check database
    try:
        db = container.db_provider
        components["database"] = {
            "status": "healthy" if db.is_connected() else "unhealthy",
            "path": str(config.db_path),
        }
    except Exception as e:
        components["database"] = {
            "status": "unhealthy",
            "error": str(e),
        }
        logger.error(f"Database health check failed: {e}")
    
    # Check vector store (Pinecone)
    try:
        vs = container.vector_store
        stats = vs.get_index_stats()
        components["vector_store"] = {
            "status": "healthy",
            "index": config.pinecone_index,
            "dimension": stats.get("dimension"),
            "total_vector_count": stats.get("total_vector_count", 0),
        }
    except Exception as e:
        components["vector_store"] = {
            "status": "unhealthy",
            "error": str(e),
        }
        logger.error(f"Vector store health check failed: {e}")
    
    # Check LLM provider (without making a generation request)
    try:
        # Just check if the orchestrator initializes correctly
        gen_orch = container.generation_orchestrator
        components["llm_provider"] = {
            "status": "healthy",
        }
    except Exception as e:
        components["llm_provider"] = {
            "status": "unhealthy",
            "error": str(e),
        }
        logger.error(f"LLM provider health check failed: {e}")
    
    # Check retrieval orchestrator
    try:
        ret_orch = container.retrieval_orchestrator
        components["retrieval_orchestrator"] = {
            "status": "healthy",
        }
    except Exception as e:
        components["retrieval_orchestrator"] = {
            "status": "unhealthy",
            "error": str(e),
        }
        logger.error(f"Retrieval orchestrator health check failed: {e}")
    
    # Overall status
    all_healthy = all(
        comp.get("status") == "healthy" 
        for comp in components.values() 
        if isinstance(comp, dict)
    )
    
    return {
        "status": "healthy" if all_healthy else "degraded",
        "version": api_version,
        "app_version": app_version,
        "python_version": sys.version,
        "environment": config.environment,
        "components": components,
    }


@router.get("/health/ready")
async def readiness_check():
    """
    Readiness probe for container orchestration.

    Returns 200 only if all critical components are ready, 503 otherwise.
    """
    container = get_container()

    # Check critical components
    critical_checks = {
        "database": lambda: container.db_provider.is_connected(),
        "vector_store": lambda: container.vector_store.get_index_stats(),
    }

    all_ready = True
    for name, check in critical_checks.items():
        try:
            if not check():
                all_ready = False
        except Exception as e:
            logger.error(f"Readiness check failed for {name}: {e}")
            all_ready = False

    return JSONResponse(
        status_code=200 if all_ready else 503,
        content={
            "ready": all_ready,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
    )


@router.get("/health/live")
async def liveness_check():
    """
    Liveness probe for container orchestration.

    Always returns 200 if the process is alive.
    """
    return {
        "alive": True,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }