import math
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import List

class Settings(BaseSettings):
    PROJECT_NAME: str = "EduAI Assistant API"
    VERSION: str = "1.0.0"
    API_V1_STR: str = "/api/v1"
    
    # CORS
    FRONTEND_URL: str = "http://localhost:3000"
    
    @property
    def BACKEND_CORS_ORIGINS(self) -> List[str]:
        return list(set(["http://localhost:3000", "http://127.0.0.1:3000", self.FRONTEND_URL]))

    # Database
    DATABASE_URL: str

    # Supabase
    SUPABASE_URL: str
    SUPABASE_SERVICE_ROLE_KEY: str # Service role key
    SUPABASE_JWT_SECRET: str
    
    # LLM APIs
    GROQ_API_KEY: str
    GEMINI_API_KEY: str = ""
    NVIDIA_API_KEY: str = ""
    NVIDIA_BASE_URL: str = "https://integrate.api.nvidia.com/v1"
    
    # Redis (optional; enables atomic sliding-window rate limiting)
    REDIS_URL: str = ""
    
    # Qdrant
    QDRANT_URL: str
    QDRANT_API_KEY: str

    # AWS S3
    AWS_BUCKET_NAME: str
    AWS_REGION: str
    AWS_ACCESS_KEY_ID: str
    AWS_SECRET_ACCESS_KEY: str

    # RAG Configuration
    RAG_MIN_SCORE: float = Field(default=0.42, ge=0.0, le=1.0)

    # Video Ingestion Configuration (optional; never log YOUTUBE_PROXY_URL or SUPADATA_API_KEY)
    YOUTUBE_PROXY_URL: str = ""
    SUPADATA_API_KEY: str = ""
    MAX_VIDEO_DURATION_SECONDS: int = Field(default=5400, ge=60, le=21600)
    MAX_GEMINI_VIDEO_DURATION_SECONDS: int = Field(default=1800, ge=60, le=5400)
    MAX_VIDEOS_PER_HOUR_PER_USER: int = Field(default=10, ge=1, le=200)
    MAX_VISUAL_VIDEOS_PER_HOUR_PER_USER: int = Field(default=3, ge=1, le=50)

    # Rate Limiting Configuration (Redis-backed when REDIS_URL is set)
    MAX_MESSAGES_PER_MINUTE_PER_USER: int = Field(default=10, ge=1, le=600)
    MAX_DOCUMENTS_PER_HOUR_PER_USER: int = Field(default=20, ge=1, le=500)

    @field_validator("RAG_MIN_SCORE", mode="before")
    @classmethod
    def _validate_rag_min_score(cls, value):
        if value is None or (isinstance(value, str) and not value.strip()):
            return 0.42
        num = float(value)
        if not math.isfinite(num):
            raise ValueError("RAG_MIN_SCORE must be a finite number between 0.0 and 1.0.")
        return num

    model_config = SettingsConfigDict(env_file=".env", case_sensitive=True, extra="ignore")

settings = Settings()
