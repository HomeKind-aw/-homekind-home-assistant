"""A paired household with uninterrupted access for existing functional tests."""
def paired(factory, *args, **kwargs):
    client = factory(*args, **kwargs)
    client.credentials.setdefault("bridge_id", "fixture")
    client._window_request = lambda bridge: dict(
        protocol=1, permitted=True, bridge_id=bridge, expires_ms=15000, history_from=0)
    client._ensure_window()
    return client
