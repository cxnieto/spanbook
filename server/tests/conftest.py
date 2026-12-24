import os

import pytest
from fastapi.testclient import TestClient
from spanbook_server.api import create_app
from spanbook_server.db import migrate, pool

URL = os.environ.get("TEST_DATABASE_URL", "postgresql://spanbook:spanbook@127.0.0.1/spanbook_test")


@pytest.fixture(scope="session")
def db():
    connections = pool(URL)
    with connections.connection() as c:
        c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    migrate(connections)
    yield connections
    connections.close()


@pytest.fixture
def clean(db):
    with db.connection() as c:
        names = c.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'migration'")
        c.execute(f"TRUNCATE {', '.join(r['tablename'] for r in names)} RESTART IDENTITY CASCADE")
    return db


@pytest.fixture
def api(clean, monkeypatch):
    monkeypatch.delenv("SPANBOOK_KEY", raising=False)
    with TestClient(create_app(clean), base_url="http://localhost", headers={"X-Spanbook": "1"}) as client:
        yield client
