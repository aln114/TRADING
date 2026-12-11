import pytest

from scalper.audit import AuditLog


@pytest.fixture
def log():
    a = AuditLog(":memory:")
    yield a
    a.close()


def test_append_and_read_in_order(log):
    log.append("ENTRY", {"trade_id": "t1"}); log.append("EXIT", {"trade_id": "t1"})
    assert [e[1] for e in log.events()] == ["ENTRY", "EXIT"]
def test_survives_reopen(tmp_path):
    p = tmp_path / "a.db"; AuditLog(p).append("ENTRY", {"x": 1})
    assert AuditLog(p).events()[0][2] == {"x": 1}
def test_rejects_secret_keys(log):
    with pytest.raises(ValueError): log.append("ENTRY", {"app_secret": "s"})
