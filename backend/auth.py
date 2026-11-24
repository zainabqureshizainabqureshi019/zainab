
"""Authentication and role-based authorization for Smart Inventory."""

import os
from pathlib import Path
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from jose import JWTError, jwt
from passlib.context import CryptContext
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel

from backend.database import get_connection


# Load environment variables from both .env files.
BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent

load_dotenv(BACKEND_DIR / ".env", override=False)
load_dotenv(PROJECT_ROOT / ".env", override=False)


router = APIRouter(prefix="/auth", tags=["Authentication"])

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")


from backend.config import validate_jwt_config

JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", "").strip()
JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60

ALLOWED_ROLES = {"admin", "manager", "cashier"}


class TokenResponse(BaseModel):
    access_token: str
    token_type: str
    user_id: int
    username: str
    role: str


def create_access_token(user_id: int) -> str:
    """Generate a signed JWT access token."""

    secret, expiry = validate_jwt_config()

    expire = datetime.now(timezone.utc) + timedelta(
        minutes=expiry
    )

    payload = {
        "sub": str(user_id),
        "exp": expire
    }

    issuer = os.getenv("JWT_ISSUER", "").strip()
    audience = os.getenv("JWT_AUDIENCE", "").strip()
    if issuer:
        payload["iss"] = issuer
    if audience:
        payload["aud"] = audience

    return jwt.encode(
        payload,
        secret,
        algorithm=JWT_ALGORITHM
    )


@router.post("/login", response_model=TokenResponse)
def login(form_data: OAuth2PasswordRequestForm = Depends()):
    """Authenticate user and return an access token."""

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT user_id, username, password_hash, role
                FROM users
                WHERE username = %s
                """,
                (form_data.username,)
            )

            user = cursor.fetchone()

    password_valid = False
    if user is not None:
        try:
            password_valid = pwd_context.verify(
                form_data.password,
                user["password_hash"],
            )
        except (TypeError, ValueError):
            password_valid = False

    if not password_valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"}
        )

    if user["role"] not in ALLOWED_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid user role"
        )

    token = create_access_token(user["user_id"])

    return {
        "access_token": token,
        "token_type": "bearer",
        "user_id": user["user_id"],
        "username": user["username"],
        "role": user["role"]
    }


def get_current_user(token: str = Depends(oauth2_scheme)):
    """Verify token and retrieve the current database user."""

    credentials_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired authentication token",
        headers={"WWW-Authenticate": "Bearer"}
    )

    try:
        secret, _ = validate_jwt_config()
        issuer = os.getenv("JWT_ISSUER", "").strip()
        audience = os.getenv("JWT_AUDIENCE", "").strip()

        payload = jwt.decode(
            token,
            secret,
            algorithms=[JWT_ALGORITHM],
            issuer=issuer or None,
            audience=audience or None,
        )

        user_id = payload.get("sub")

        if user_id is None:
            raise credentials_error

        user_id = int(user_id)

    except (JWTError, ValueError, TypeError):
        raise credentials_error

    with get_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT user_id, username, role
                FROM users
                WHERE user_id = %s
                """,
                (user_id,)
            )

            user = cursor.fetchone()

    if user is None or user["role"] not in ALLOWED_ROLES:
        raise credentials_error

    return dict(user)


def require_roles(*allowed_roles):
    """Restrict an endpoint to selected user roles."""

    def role_checker(current_user: dict = Depends(get_current_user)):
        if current_user["role"] not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to access this resource"
            )

        return current_user

    return role_checker


@router.get("/me")
def get_my_account(current_user: dict = Depends(get_current_user)):
    """Return the authenticated user's account."""

    return current_user
