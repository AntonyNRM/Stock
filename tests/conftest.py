import pytest


@pytest.fixture(autouse=True)
def _never_start_real_ollama(monkeypatch):
    """Tests run on Antony's Mac during ./update.sh: never open the real Ollama app from a test."""
    import trader.ai.local as L
    monkeypatch.setattr(L, "start_ollama", lambda log_dir=None: "starting")
