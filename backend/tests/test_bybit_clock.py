"""Поправка часов для подписанных запросов Bybit (ErrCode 10002 при спешащих часах сервера)."""
import time
import pytest

from app.adapters import bybit_clock
from app.adapters.bybit_executor import BybitExecutorAdapter  # до подмены pybit в test_install


def test_measure_offset_when_server_clock_runs_fast(monkeypatch):
    # часы сервера спешат на 4 с: Bybit показывает время на 4000 мс меньше локального
    monkeypatch.setattr(bybit_clock.time, "time", lambda: 1_000_004.0)
    offset = bybit_clock.measure(lambda: {"result": {"timeNano": str(1_000_000_000 * 10**6)}})
    assert offset == -4000


def test_sync_applies_offset_and_timestamp_lands_inside_bybit_window(monkeypatch):
    monkeypatch.setattr(bybit_clock.time, "time", lambda: 1_000_004.0)
    bybit_clock.sync(lambda: {"result": {"timeNano": str(1_000_000_000 * 10**6)}})
    server_ms = 1_000_000_000
    ts = bybit_clock.now_ms()
    # Bybit принимает: не больше 1 с вперёд и не больше recv_window (5 с) назад
    assert -5000 <= ts - server_ms < 1000
    bybit_clock.offset_ms = 0


def test_failed_measure_keeps_previous_offset():
    bybit_clock.offset_ms = -1234

    def boom():
        raise OSError("no network")

    assert bybit_clock.sync(boom) is None and bybit_clock.offset_ms == -1234
    bybit_clock.offset_ms = 0


def test_install_replaces_pybit_timestamp(monkeypatch):
    import types
    import sys
    fake = types.SimpleNamespace(generate_timestamp=lambda: int(time.time() * 1000))
    monkeypatch.setitem(sys.modules, "pybit._helpers", fake)
    monkeypatch.setattr(sys.modules["pybit"], "_helpers", fake, raising=False)
    bybit_clock.install()
    bybit_clock.install()  # повторно — без вложенных обёрток
    assert fake.generate_timestamp is bybit_clock.now_ms


def test_measure_takes_fastest_sample(monkeypatch):
    # первый замер с рукопожатием: долгий, время Bybit у его конца — поправка ушла бы вперёд
    samples = [(0.0, 2000.0, {"time": 1900}), (2000.0, 2100.0, {"time": 2050}), (2100.0, 2300.0, {"time": 2250})]
    monkeypatch.setattr(bybit_clock, "_fetch_samples", lambda n: samples)
    assert bybit_clock.measure() == 0


def test_slow_measure_keeps_offset(monkeypatch):
    monkeypatch.setattr(bybit_clock, "_fetch_samples", lambda n: [(0.0, 5000.0, {"time": 4000})])
    assert bybit_clock.measure() is None


def test_correct_from_error_uses_bybit_numbers(monkeypatch):
    bybit_clock.offset_ms, bybit_clock.last_correct = 1800, 0.0
    msg = ("invalid request, please check your server timestamp or recv_window param: "
           "req_timestamp[1798028026505],server_timestamp[1798028025167],recv_window[5000] (ErrCode: 10002)")
    assert bybit_clock.correct_from_error(msg)
    assert bybit_clock.offset_ms == 1800 - 1338
    # параллельный отказ с той же ошибкой — не поправляем второй раз
    assert bybit_clock.correct_from_error(msg) and bybit_clock.offset_ms == 1800 - 1338
    assert not bybit_clock.correct_from_error("Too many visits (ErrCode: 10006)")
    bybit_clock.offset_ms, bybit_clock.last_correct = 0, 0.0


@pytest.mark.asyncio
async def test_run_retries_once_after_timestamp_error():
    from unittest.mock import MagicMock
    ex = BybitExecutorAdapter.__new__(BybitExecutorAdapter)
    bybit_clock.last_correct = 0.0
    calls = MagicMock(side_effect=[
        RuntimeError("req_timestamp[2000],server_timestamp[1000],recv_window[5000] (ErrCode: 10002)"),
        {"retCode": 0}])
    assert await ex._run(calls) == {"retCode": 0} and calls.call_count == 2
    bybit_clock.offset_ms, bybit_clock.last_correct = 0, 0.0


def test_adapter_builds_with_real_pybit_and_skips_10002_retries():
    ex = BybitExecutorAdapter(api_key="k", api_secret="s")
    assert 10002 not in ex._client.retry_codes and 10006 in ex._client.retry_codes
