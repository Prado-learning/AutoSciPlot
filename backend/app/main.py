from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.research_routes import router as research_router
from app.api.routes import router
from app.core.config import settings
from app.infra.gateway.routes import router as profile_router


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Scientific figure generation and durable research tasks.",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": settings.app_name}

    app.include_router(router, prefix="/api")
    app.include_router(research_router, prefix="/api")
    app.include_router(profile_router, prefix="/api")
    return app


app = create_app()
