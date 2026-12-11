from typing import Annotated

import jwt
from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.core.security import decode_access_token
from app.db.session import get_db
from app.models.user import UserAccount


def get_current_user(
    authorization: Annotated[str | None, Header()] = None,
    db: Session = Depends(get_db),
) -> UserAccount:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AppException(code=401, message="unauthorized")

    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise AppException(code=401, message="unauthorized")

    try:
        payload = decode_access_token(token)
    except jwt.ExpiredSignatureError as exc:
        raise AppException(code=401, message="token expired") from exc
    except jwt.InvalidTokenError as exc:
        raise AppException(code=401, message="invalid token") from exc

    subject = payload.get("sub")
    try:
        user_id = int(subject)
    except (TypeError, ValueError) as exc:
        raise AppException(code=401, message="invalid token") from exc

    user = db.get(UserAccount, user_id)
    if user is None:
        raise AppException(code=401, message="invalid token")
    if user.status != "active":
        raise AppException(code=403, message="user disabled")

    return user


def get_optional_current_user(
    authorization: Annotated[str | None, Header()] = None,
    db: Session = Depends(get_db),
) -> UserAccount | None:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None

    token = authorization.split(" ", 1)[1].strip()
    if not token:
        return None

    try:
        payload = decode_access_token(token)
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        return None

    subject = payload.get("sub")
    try:
        user_id = int(subject)
    except (TypeError, ValueError):
        return None

    user = db.get(UserAccount, user_id)
    if user is None or user.status != "active":
        return None

    return user


def require_admin(
    current_user: UserAccount = Depends(get_current_user),
) -> UserAccount:
    if current_user.role != "admin":
        raise AppException(code=403, message="forbidden")

    return current_user


def require_user(
    current_user: UserAccount = Depends(get_current_user),
) -> UserAccount:
    if current_user.role != "user":
        raise AppException(code=403, message="forbidden")

    return current_user


def get_current_admin(
    current_user: UserAccount = Depends(get_current_user),
) -> UserAccount:
    return require_admin(current_user)
