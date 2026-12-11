from scalper.credentials import Credentials


def test_credentials_round_trip(store):
    c = Credentials("k", "s", "mk", "ms"); store.save(c); assert store.load() == c
def test_credentials_repr_hides_secrets():
    r = repr(Credentials("APPKEY1", "SECRET1", "MKEY1", "MSECRET1"))
    assert not any(v in r for v in ("APPKEY1", "SECRET1", "MKEY1", "MSECRET1"))
