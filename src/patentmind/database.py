from __future__ import annotations

from contextlib import contextmanager

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import DATABASE_URL
from .models import Base


def build_engine(url: str = DATABASE_URL, echo: bool = False) -> Engine:
    return create_engine(url, echo=echo, pool_pre_ping=True)


def initialize_database(engine: Engine) -> None:
    Base.metadata.create_all(engine)
    patent_columns = {column["name"] for column in inspect(engine).get_columns("patents")}
    migrations = {
        "description": "ALTER TABLE patents ADD COLUMN description TEXT DEFAULT ''",
        "fulltext_file": "ALTER TABLE patents ADD COLUMN fulltext_file VARCHAR(300) DEFAULT ''",
    }
    with engine.begin() as connection:
        for column, statement in migrations.items():
            if column not in patent_columns:
                connection.execute(text(statement))


def build_session_factory(engine: Engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@contextmanager
def session_scope(engine: Engine):
    factory = build_session_factory(engine)
    session: Session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

