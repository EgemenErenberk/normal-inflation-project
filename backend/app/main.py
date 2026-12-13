from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pathlib import Path

from .services.publication_paths import generation, pinned

from fastapi.middleware.cors import CORSMiddleware
from .database import engine, settings
from .api.router import api_router
from sqlalchemy import text

# Configure CORS
origins = [origin.strip() for origin in settings.CORS_ORIGINS.split(",") if origin.strip()]

app = FastAPI(
    title="Enflasyon Hesaplama API",
    description="Web kazıma verileriyle Laspeyres/Jevons bazlı enflasyon hesaplama servisi",
    version="0.1.0",
)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Inflation-Generation", "X-Inflation-History-Status"],
)

@app.middleware("http")
async def select_inflation_generation(request: Request, call_next):
    if not settings.PUBLICATION_ROOT or not request.url.path.startswith("/api/v1/inflation"):
        return await call_next(request)
    requested = request.headers.get("X-Inflation-Generation")
    try:
        with pinned(Path(settings.PUBLICATION_ROOT), requested) as selected:
            token = generation.set(selected)
            try:
                response = await call_next(request)
                if selected is not None:
                    response.headers["X-Inflation-Generation"] = selected.name
                return response
            finally:
                generation.reset(token)
    except FileNotFoundError:
        if requested:
            return JSONResponse(status_code=409, content={"detail": "İstenen enflasyon yayını artık saklanmıyor."})
        return JSONResponse(status_code=503, content={"detail": "Enflasyon yayını okunamadı."})
    except (OSError, ValueError, KeyError):
        return JSONResponse(status_code=503, content={"detail": "Enflasyon yayını okunamadı."})


# Include versioned API router
app.include_router(api_router, prefix="/api/v1")

# Health endpoint – includes optional DB check
@app.get("/health")
def health_check():
    """Check API health and optionally verify DB connectivity.
    Returns HTTP 200 when the API is up. If the DB connection fails,
    returns HTTP 503 without exposing error details.
    """
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        from fastapi import HTTPException
        raise HTTPException(status_code=503, detail="Service unavailable")
    return {"status": "ok", "message": "Enflasyon API çalışıyor"}


# Serve production React frontend
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi import HTTPException

frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"

if frontend_dist.is_dir():
    app.mount(
        "/assets",
        StaticFiles(directory=frontend_dist / "assets"),
        name="frontend-assets",
    )

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_frontend(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404)

        requested = (frontend_dist / full_path).resolve()

        if not requested.is_relative_to(frontend_dist.resolve()):
            raise HTTPException(status_code=404)

        if requested.is_file():
            return FileResponse(requested)

        return FileResponse(frontend_dist / "index.html")
