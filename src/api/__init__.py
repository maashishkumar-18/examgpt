"""
ExamGPT API Layer
Thin translation layer: HTTP → Controller → HTTP.

Architecture:
    Request → Pydantic Validation → Controller Method → Response
    
No business logic in endpoints.
All state managed by application layer.
"""

__version__ = "1.0.0"