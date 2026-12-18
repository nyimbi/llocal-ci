import pytest


@pytest.fixture(autouse=True)
def _isolate_user_cache(tmp_path, monkeypatch):
    """The shared cache defaults to the per-user store.

    Tests must never read or write the developer's real `~/.cache/llocal-ci`:
    a hit there would make a test pass for a reason the test never set up, and
    a run would leave entries behind. Pointing XDG at the test's own tree keeps
    the default path real while isolating it.
    """
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg-cache"))
