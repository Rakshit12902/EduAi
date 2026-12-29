import logging

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient

from app.core.config import settings

logger = logging.getLogger(__name__)
security = HTTPBearer()
ALLOWED_JWT_ALGS = frozenset({"HS256", "RS256", "ES256"})

# Initialize the JWKS client pointing to Supabase GoTrue Auth
jwks_url = f"{settings.SUPABASE_URL}/auth/v1/.well-known/jwks.json"
jwks_client = PyJWKClient(jwks_url)


def verify_supabase_token(credentials: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    """Verify a Supabase Bearer JWT using HS256 secret or JWKS asymmetric keys."""
    token = credentials.credentials
    try:
        header = jwt.get_unverified_header(token)
        alg = header.get("alg")
        if not isinstance(alg, str) or alg not in ALLOWED_JWT_ALGS:
            raise ValueError(f"Unsupported JWT algorithm: {alg}")

        # Legacy symmetric tokens use SUPABASE_JWT_SECRET; ES256/RS256 use Supabase JWKS.
        if alg == "HS256":
            if not settings.SUPABASE_JWT_SECRET:
                raise ValueError("SUPABASE_JWT_SECRET is not configured")
            signing_key = settings.SUPABASE_JWT_SECRET
        else:
            signing_key = jwks_client.get_signing_key_from_jwt(token).key

        payload = jwt.decode(
            token,
            signing_key,
            algorithms=[alg],
            options={"verify_aud": False, "require": ["sub", "exp"]},
        )
        return payload
    except Exception as e:
        logger.warning("Token verification failed: %s", e)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

def get_current_user_id(payload: dict = Depends(verify_supabase_token)) -> str:
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing subject (sub) claim",
        )
    return user_id
