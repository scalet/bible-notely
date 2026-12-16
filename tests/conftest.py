import pytest

from backend.app.config import settings
from backend.app.services import ledger


@pytest.fixture(autouse=True)
def _no_shared_ledger(monkeypatch):
    """Os testes nunca falam com o Mongo compartilhado, mesmo com MONGO_URL no .env."""
    monkeypatch.setattr(settings, "mongo_url", "")
    ledger.reset()
    yield
    ledger.reset()
