from concurrent.futures import ThreadPoolExecutor
import pytest


def manager(**kwargs):
    from app import sessions
    assert hasattr(sessions, "SessionManager"), "缺少实时会话管理"
    return sessions.SessionManager(**kwargs)


def test_confirmation_duplicate_and_failure_reset():
    m = manager(confirm_frames=3)
    good = lambda: dict(success=True, stages={})
    r = m.process(None, (1, "arcsoft"), 1, b"a", good, lambda x: 7)
    sid = r["session_id"]
    assert not r["success"] and r["confirm_count"] == 1
    r = m.process(sid, (1, "arcsoft"), 2, b"a", good, lambda x: 7)
    assert r["confirm_count"] == 1
    r = m.process(sid, (1, "arcsoft"), 3, b"b", lambda: dict(success=False), lambda x: 7)
    assert r["confirm_count"] == 0
    for seq in range(4, 7):
        r = m.process(sid, (1, "arcsoft"), seq, str(seq).encode(), good, lambda x: 7)
    assert r["success"] and r["record_id"] == 7


def test_concurrent_completion_persists_once():
    m = manager(confirm_frames=2)
    calls = []
    good = lambda: dict(success=True, stages={})
    persist = lambda x: calls.append(x) or 5
    sid = m.process(None, (1,), 1, b"a", good, persist)["session_id"]
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda n: m.process(sid, (1,), n, str(n).encode(), good, persist), range(2, 10)))
    assert len(calls) == 1
    assert all(r["record_id"] == 5 for r in results)


def test_persist_failure_allows_same_frame_retry_without_double_count():
    m = manager(confirm_frames=2)
    good = lambda: dict(success=True, stages={})
    sid = m.process(None, (1,), 1, b"a", good, lambda x: 1)["session_id"]
    def fail(result):
        raise RuntimeError("模拟数据库失败")
    with pytest.raises(RuntimeError):
        m.process(sid, (1,), 2, b"b", good, fail)
    assert m.sessions[sid].count == 1
    assert m.sessions[sid].sequence == 1
    assert not m.sessions[sid].completed
    saved = []
    result = m.process(sid, (1,), 2, b"b", good, lambda x: saved.append(x) or 8)
    assert result["success"] and result["record_id"] == 8
    assert result["confirm_count"] == 2 and len(saved) == 1
    repeat = m.process(sid, (1,), 2, b"b", good, fail)
    assert repeat["record_id"] == 8 and repeat["duplicate"]


def test_duplicate_sequence_with_different_image_does_not_confirm():
    m = manager(confirm_frames=2)
    good = lambda: dict(success=True, stages={})
    first = m.process(None, (1,), 1, b"a", good, lambda x: 1)
    repeated = m.process(first["session_id"], (1,), 1, b"b", good, lambda x: 1)
    assert repeated["confirm_count"] == 1 and not repeated["success"]
    assert repeated["duplicate"]


def test_binding_ttl_and_capacity():
    from app.engines.base import FaceError
    clock = [0]
    m = manager(confirm_frames=3, ttl=30, max_sessions=1, clock=lambda: clock[0])
    sid = m.process(None, (1,), 1, b"a", lambda: dict(success=False), lambda x: 1)["session_id"]
    with pytest.raises(FaceError):
        m.process(sid, (2,), 2, b"b", lambda: {}, lambda x: 1)
    with pytest.raises(FaceError):
        m.process(None, (2,), 1, b"b", lambda: {}, lambda x: 1)
    clock[0] = 31
    with pytest.raises(FaceError):
        m.process(sid, (1,), 2, b"b", lambda: {}, lambda x: 1)
    assert m.process(None, (2,), 1, b"b", lambda: dict(success=False), lambda x: 1)["session_id"] != sid
