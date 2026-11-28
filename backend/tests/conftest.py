"""测试夹具：独立测试库、每用例重置并重新播种。"""

from __future__ import annotations

import os

os.environ.setdefault(
    "DATABASE_URL", "postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/vote_test"
)
os.environ.setdefault("SEED_SHORT_DEADLINE_SECONDS", "120")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed_demo_data  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _prepare_database() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


@pytest.fixture()
def db() -> SessionLocal:  # type: ignore[name-defined]
    session = SessionLocal()
    # 清空全部业务表并重置种子，保证用例相互隔离
    for table in reversed(Base.metadata.sorted_tables):
        session.execute(table.delete())
    session.commit()
    seed_demo_data(session)
    session.close()
    yield session
    session.close()


@pytest.fixture()
def client(db) -> TestClient:
    # startup 事件在 TestClient 上下文内触发；表与种子已由夹具准备
    with TestClient(app) as c:
        yield c


def login(client: TestClient, code: str, password: str = "demo123") -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"code": code, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


@pytest.fixture()
def auth() -> type:
    class _Auth:
        @staticmethod
        def headers(client: TestClient, code: str) -> dict[str, str]:
            return login(client, code)

    return _Auth
