"""
Application Layer Exceptions

All application-specific exceptions with clear error messages.
Hierarchical structure for granular error handling.
"""

class ApplicationError(Exception):
    """Base exception for application layer errors."""
    pass


# ============================================================================
# Configuration Errors
# ============================================================================

class ConfigValidationError(ApplicationError):
    """Configuration validation failed."""
    pass


class ConfigLoadError(ConfigValidationError):
    """Failed to load configuration from file."""
    pass


# ============================================================================
# Profile Errors
# ============================================================================

class ProfileError(ApplicationError):
    """Base exception for profile-related errors."""
    pass


class ProfileNotFoundError(ProfileError):
    """Student profile not found."""
    pass


class ProfileValidationError(ProfileError):
    """Student profile validation failed."""
    pass


class ProfileSaveError(ProfileError):
    """Failed to save profile."""
    pass


class ProfileLoadError(ProfileError):
    """Failed to load profile."""
    pass


# ============================================================================
# Session Errors
# ============================================================================

class SessionError(ApplicationError):
    """Base exception for session-related errors."""
    pass


class SessionNotFoundError(SessionError):
    """Session not found."""
    pass


class SessionExpiredError(SessionError):
    """Session has expired."""
    pass


class SessionAlreadyActiveError(SessionError):
    """Session is already active."""
    pass


class SessionSaveError(SessionError):
    """Failed to save session."""
    pass


# ============================================================================
# Plan Errors
# ============================================================================

class PlanGenerationError(ApplicationError):
    """Failed to generate study plan."""
    pass


class PlanNotFoundError(ApplicationError):
    """Study plan not found."""
    pass


# ============================================================================
# Revision Errors
# ============================================================================

class RevisionGenerationError(ApplicationError):
    """Failed to generate revision pack."""
    pass


class RevisionNotFoundError(ApplicationError):
    """Revision pack not found."""
    pass


# ============================================================================
# Persistence Errors
# ============================================================================

class PersistenceError(ApplicationError):
    """Persistence operation failed."""
    pass


class PersistenceConnectionError(PersistenceError):
    """Failed to connect to persistence layer."""
    pass


class PersistenceTransactionError(PersistenceError):
    """Transaction operation failed."""
    pass