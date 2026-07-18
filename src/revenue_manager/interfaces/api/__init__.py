"""FastAPI HTTP interface."""

from revenue_manager.interfaces.api.routes import api_router, operational_router

__all__ = ["api_router", "operational_router"]
