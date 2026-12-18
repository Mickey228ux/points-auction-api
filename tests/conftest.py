from collections.abc import Iterator
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.main import app


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    db_file = tmp_path / "test_auction.db"
    monkeypatch.setenv("AUCTION_DB_PATH", str(db_file))
    with TestClient(app) as test_client:
        yield test_client
