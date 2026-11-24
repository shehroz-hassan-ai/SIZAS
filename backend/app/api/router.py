from fastapi import APIRouter

from app.api.routes.admin import router as admin_router
from app.api.routes.assistant import router as assistant_router
from app.api.routes.agent import config_router as agent_config_router
from app.api.routes.agent import router as agent_router
from app.api.routes.auth import router as auth_router
from app.api.routes.dashboard import router as dashboard_router
from app.api.routes.health import router as health_router
from app.api.routes.projects import router as projects_router

api_router = APIRouter()
api_router.include_router(admin_router)
api_router.include_router(assistant_router)
api_router.include_router(agent_router)
api_router.include_router(agent_config_router)
api_router.include_router(dashboard_router)
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(projects_router)
