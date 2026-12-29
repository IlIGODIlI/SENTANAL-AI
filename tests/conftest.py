from __future__ import annotations

import os

# Set before anything imports the app. No test may reach a real service.
os.environ["SECRET_KEY"] = "sentinel-ai-integration-test-key-32-chars-long"
os.environ["GEMINI_API_KEY"] = "mock-gemini-key-for-testing"
os.environ["GEMINI_API_KEY_2"] = os.environ["GEMINI_API_KEY_3"] = ""

from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database.models import Base


@pytest.fixture()
def sqlite_engine(tmp_path: Path):
    engine = create_engine(f"sqlite:///{tmp_path / 'sentinel_test.db'}", future=True)
    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


@pytest.fixture()
def session(sqlite_engine):
    Session = sessionmaker(bind=sqlite_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    db = Session()
    try:
        yield db
    finally:
        db.close()
