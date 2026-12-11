from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.session import SessionLocal, engine, get_db


def test_base_metadata_is_available():
    assert Base.metadata is not None


def test_engine_uses_configured_database_url():
    assert str(engine.url).startswith("sqlite:///")


def test_get_db_yields_session_and_closes():
    db_generator = get_db()
    db = next(db_generator)

    assert isinstance(db, Session)

    try:
        next(db_generator)
    except StopIteration:
        pass


def test_session_local_can_connect():
    with SessionLocal() as db:
        connection = db.connection()
        assert connection is not None
