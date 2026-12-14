from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker, declarative_base


class Settings(BaseSettings):
    DATABASE_HOST: str = "127.0.0.1"
    DATABASE_PORT: int = 5433
    DATABASE_NAME: str = "enf"
    DATABASE_USER: str = ""
    DATABASE_PASSWORD: str = ""
    DATABASE_SSLMODE: str = "disable"
    CORS_ORIGINS: str = "http://localhost:3000"
    PUBLICATION_ROOT: str = ""
    BASKET_INDEX_PATH: str = ""
    PRELIMINARY_BASKET_PATH: str = ""
    PRELIMINARY_EXPORT_PATH: str = ""
    PRELIMINARY_HISTORY_PATH: str = ""
    PRELIMINARY_ROLLOVER_ROOT: str = ""
    PRELIMINARY_HEADLINE_POLICY_PATH: str = ""
    PRELIMINARY_JEVONS_POLICY_PATH: str = ""
    CATEGORY_INDEX_PATH: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

settings = Settings()


# Build the database URL using SQLAlchemy's URL helper to safely handle special characters
DATABASE_URL = URL.create(
    drivername="postgresql+psycopg",
    username=settings.DATABASE_USER,
    password=settings.DATABASE_PASSWORD,
    host=settings.DATABASE_HOST,
    port=settings.DATABASE_PORT,
    database=settings.DATABASE_NAME,
    query={"sslmode": settings.DATABASE_SSLMODE},
)

engine = create_engine(
    DATABASE_URL,
    echo=False,
    future=True,
    pool_pre_ping=True,
    connect_args={"options": "-c statement_timeout=15000"},
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db():
    """FastAPI dependency that yields a DB session and ensures cleanup."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
