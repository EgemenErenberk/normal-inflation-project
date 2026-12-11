from fastapi import FastAPI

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
)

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
