"""API Routers."""

from app.routers.users import router as users_router
from app.routers.doors import router as doors_router
from app.routers.hooks import router as hooks_router
from app.routers.identifiers import router as identifiers_router
from app.routers.jingles import router as jingles_router
from app.routers.pos import router as pos_router
from app.routers.ui import router as ui_router

__all__ = [
    "users_router",
    "doors_router",
    "hooks_router",
    "identifiers_router",
    "jingles_router",
    "pos_router",
    "ui_router",
]
