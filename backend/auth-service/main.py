import re
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from pwdlib import PasswordHash
from psycopg.errors import UniqueViolation

from common.db import connect
from common.http import configure_cors
from common.retry import retry_sync
from common.security import bearer, create_access_token, decode_access_token

password_hash = PasswordHash.recommended()
DEMO_EMAIL = "demo@soa.edu"
DEMO_PASSWORD = "Pass123!"


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=1, max_length=120)


class LoginRequest(BaseModel):
    email: str
    password: str


@asynccontextmanager
async def lifespan(_: FastAPI):
    def check_database():
        with connect() as connection:
            connection.execute("SELECT 1")
        return True

    retry_sync(check_database, "PostgreSQL")
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO users (email, password_hash, full_name, role)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (email) DO NOTHING
            """,
            (DEMO_EMAIL, password_hash.hash(DEMO_PASSWORD), "SOA Demo", "user"),
        )
    yield


app = FastAPI(title="Ticketing Auth Service", lifespan=lifespan)
configure_cors(app)


@app.get("/health")
def health():
    with connect() as connection:
        connection.execute("SELECT 1")
    return {"status": "ok", "service": "auth-service"}


@app.post("/register", status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest):
    normalized_email = payload.email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", normalized_email):
        raise HTTPException(status_code=422, detail="A valid email address is required")
    try:
        with connect() as connection:
            user = connection.execute(
                """
                INSERT INTO users (email, password_hash, full_name, role)
                VALUES (%s, %s, %s, 'user')
                RETURNING id, email, full_name, role, created_at
                """,
                (
                    normalized_email,
                    password_hash.hash(payload.password),
                    payload.full_name.strip(),
                ),
            ).fetchone()
    except UniqueViolation as exc:
        raise HTTPException(status_code=409, detail="Email is already registered") from exc
    return {
        "user": {
            "id": str(user[0]),
            "email": user[1],
            "full_name": user[2],
            "role": user[3],
            "created_at": user[4],
        },
        "access_token": create_access_token(user[0], user[3]),
        "token_type": "bearer",
    }


@app.post("/login")
def login(payload: LoginRequest):
    with connect() as connection:
        user = connection.execute(
            "SELECT id, email, full_name, role, password_hash FROM users WHERE email = %s",
            (payload.email.strip().lower(),),
        ).fetchone()
    if user is None or not password_hash.verify(payload.password, user[4]):
        raise HTTPException(
            status_code=401,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return {
        "user": {
            "id": str(user[0]),
            "email": user[1],
            "full_name": user[2],
            "role": user[3],
        },
        "access_token": create_access_token(user[0], user[3]),
        "token_type": "bearer",
    }


@app.get("/verify")
def verify(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Bearer token required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    claims = decode_access_token(credentials.credentials)
    return {"valid": True, "sub": claims["sub"], "role": claims["role"]}