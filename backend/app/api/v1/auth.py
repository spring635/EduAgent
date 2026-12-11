from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import get_current_user
from app.core.exceptions import AppException
from app.core.response import success_response
from app.core.security import (
    create_access_token,
    hash_password,
    verify_password,
)
from app.db.session import get_db
from app.models.profile import LearnerProfile
from app.models.user import UserAccount

router = APIRouter(prefix="/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=6, max_length=128)
    email: str | None = Field(default=None, max_length=128)
    phone: str | None = Field(default=None, max_length=32)

    @field_validator("username", "password")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("field cannot be blank")
        return stripped

    @field_validator("email", "phone", mode="before")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class LoginRequest(BaseModel):
    account: str = Field(..., min_length=1, max_length=128)
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("account", "password")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("field cannot be blank")
        return stripped


class AccountUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nickname: str | None = Field(default=None, max_length=64)
    avatar_url: str | None = Field(default=None, max_length=255)
    email: str | None = Field(default=None, max_length=128)
    phone: str | None = Field(default=None, max_length=32)

    @model_validator(mode="after")
    def require_change(self):
        if not self.model_fields_set:
            raise ValueError("at least one field is required")
        return self

    @field_validator("nickname", "avatar_url", "email", "phone")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class PasswordChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)

    @field_validator("current_password", "new_password")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("field cannot be blank")
        return value


def _user_data(user: UserAccount) -> dict[str, object]:
    return {
        "id": user.id,
        "username": user.username,
        "role": user.role,
        "nickname": user.nickname,
    }


def _current_user_data(user: UserAccount) -> dict[str, object]:
    return {
        "id": user.id,
        "username": user.username,
        "nickname": user.nickname,
        "role": user.role,
        "avatar_url": user.avatar_url,
        "email": user.email,
        "phone": user.phone,
    }


def _needs_profile_questionnaire(db: Session, user: UserAccount) -> bool:
    if user.role != "user":
        return False

    profile_id = db.scalar(
        select(LearnerProfile.id).where(LearnerProfile.user_id == user.id)
    )
    return profile_id is None


@router.post("/register")
async def register_user(
    payload: RegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    existing_user = db.scalar(
        select(UserAccount).where(UserAccount.username == payload.username)
    )
    if existing_user is not None:
        raise AppException(
            code=409,
            message="username already exists",
            error={"field": "username"},
        )

    user = UserAccount(
        username=payload.username,
        email=payload.email,
        phone=payload.phone,
        password_hash=hash_password(payload.password),
        role="user",
        status="active",
    )
    db.add(user)

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise AppException(
            code=409,
            message="account already exists",
            error={"field": "username/email/phone"},
        ) from exc

    db.refresh(user)
    return success_response(
        data={"user_id": user.id, "username": user.username},
        trace_id=request.state.trace_id,
    )


@router.post("/login")
async def login_user(
    payload: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    user = db.scalar(
        select(UserAccount).where(
            or_(
                UserAccount.username == payload.account,
                UserAccount.email == payload.account,
                UserAccount.phone == payload.account,
            )
        )
    )
    if user is None or not verify_password(payload.password, user.password_hash):
        raise AppException(code=401, message="invalid account or password")
    if user.status != "active":
        raise AppException(code=403, message="user disabled")

    is_first_login = user.last_login_at is None
    need_profile_questionnaire = _needs_profile_questionnaire(db, user)
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(user)

    settings = get_settings()
    access_token = create_access_token(subject=user.id, role=user.role)

    return success_response(
        data={
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": settings.access_token_expire_minutes * 60,
            "user": _user_data(user),
            "is_first_login": is_first_login,
            "need_profile_questionnaire": need_profile_questionnaire,
        },
        trace_id=request.state.trace_id,
    )


@router.get("/me")
async def get_me(
    request: Request,
    current_user: UserAccount = Depends(get_current_user),
):
    return success_response(
        data=_current_user_data(current_user),
        trace_id=request.state.trace_id,
    )


@router.patch("/me")
async def update_me(
    payload: AccountUpdateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(get_current_user),
):
    updates = payload.model_dump(exclude_unset=True)
    for field in ("email", "phone"):
        if field not in updates or updates[field] is None:
            continue
        existing = db.scalar(
            select(UserAccount.id).where(
                getattr(UserAccount, field) == updates[field],
                UserAccount.id != current_user.id,
            )
        )
        if existing is not None:
            raise AppException(code=409, message="account field already exists", error={"field": field})
    for field, value in updates.items():
        setattr(current_user, field, value)
    db.commit()
    db.refresh(current_user)
    return success_response(data=_current_user_data(current_user), trace_id=request.state.trace_id)


@router.post("/change-password")
async def change_password(
    payload: PasswordChangeRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(get_current_user),
):
    if not verify_password(payload.current_password, current_user.password_hash):
        raise AppException(code=401, message="invalid current password")
    current_user.password_hash = hash_password(payload.new_password)
    db.commit()
    return success_response(data={}, trace_id=request.state.trace_id)


@router.post("/logout")
async def logout(
    request: Request,
    current_user: UserAccount = Depends(get_current_user),
):
    return success_response(
        data={},
        trace_id=request.state.trace_id,
    )
