"""DIAG-001r (0.2.88): display-кеш снапшоту гаманця за токеном голови журналу.

Статусні ендпоїнти (wallet/status, protective/status) опитувалися кожні
кілька секунд і кожен перечитував+аудитив увесь журнал угод. Кеш — лише
для статусних payload'ів: кожен post у журнал змінює токен, тож стан
після угод одразу свіжий; торгові шляхи викликають snapshot() напряму.
"""
from backend.app import main as main_module


class _FakeWallet:
    def __init__(self):
        self.token = (0, 0)
        self.snapshot_calls = 0

    def ledger_head_token(self):
        return self.token

    def snapshot(self):
        self.snapshot_calls += 1
        return object()


def test_wallet_snapshot_cached_by_ledger_head_token(monkeypatch):
    fake = _FakeWallet()
    monkeypatch.setattr(main_module, "_get_wallet", lambda: fake)
    monkeypatch.setattr(
        main_module, "_WALLET_SNAPSHOT_CACHE",
        {"token": None, "at": 0.0, "snapshot": None},
    )
    clock = [1000.0]
    monkeypatch.setattr(main_module.time, "monotonic", lambda: clock[0])

    first = main_module._wallet_snapshot_cached()
    second = main_module._wallet_snapshot_cached()
    assert second is first
    assert fake.snapshot_calls == 1

    # Нова угода змінює токен голови — кеш одразу невалідний.
    fake.token = (3, 7)
    third = main_module._wallet_snapshot_cached()
    assert third is not first
    assert fake.snapshot_calls == 2

    # Інший гаманець із тим самим токеном — кеш не віддає чужий снапшот.
    other = _FakeWallet()
    other.token = fake.token
    monkeypatch.setattr(main_module, "_get_wallet", lambda: other)
    foreign = main_module._wallet_snapshot_cached()
    assert foreign is not third
    assert other.snapshot_calls == 1
    monkeypatch.setattr(main_module, "_get_wallet", lambda: fake)

    # TTL 30 с: без нових записів кеш усе одно оновлюється після межі.
    clock[0] += 31.0
    fourth = main_module._wallet_snapshot_cached()
    assert fourth is not third
    assert fake.snapshot_calls == 3
