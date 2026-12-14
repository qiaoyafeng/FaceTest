"""单 worker 实时确认：绑定配置、去重、有限内存和并发幂等。"""
from dataclasses import dataclass, field
from threading import Lock, RLock
from time import monotonic
from uuid import uuid4
import hashlib
from .engines.base import FaceError


@dataclass
class Session:
    binding: tuple
    touched: float
    lock: Lock = field(default_factory=Lock)
    count: int = 0
    sequence: int = -1
    hashes: set = field(default_factory=set)
    result: dict = field(default_factory=dict)
    completed: bool = False


class SessionManager:
    def __init__(self, confirm_frames=1, ttl=30, max_sessions=512, clock=monotonic):
        self.confirm_frames, self.ttl, self.max_sessions, self.clock = confirm_frames, ttl, max_sessions, clock
        self.sessions, self.lock = {}, RLock()

    def process(self, session_id, binding, sequence, data, evaluate, persist):
        with self.lock:
            now = self.clock()
            for sid, item in list(self.sessions.items()):
                if now - item.touched > self.ttl and item.lock.acquire(blocking=False):
                    del self.sessions[sid]
                    item.lock.release()
            if session_id is None:
                if len(self.sessions) >= self.max_sessions:
                    raise FaceError("实时会话数量达到上限，请稍后重试", "session_capacity", 503)
                session_id = uuid4().hex
                self.sessions[session_id] = Session(tuple(binding), now)
            session = self.sessions.get(session_id)
            if session is None:
                raise FaceError("实时会话已过期，请重新开始", "session_expired", 409)
            if session.binding != tuple(binding):
                raise FaceError("人员、引擎或配置已变更，请创建新会话", "session_mismatch", 409)
            # 在全局锁内获取，避免清理线程删除刚取出的会话。
            session.lock.acquire()
        try:
            session.touched = self.clock()
            if session.completed:
                return {**session.result, "duplicate": True}
            digest = hashlib.sha256(data).digest()
            seq = session.sequence + 1 if sequence is None else sequence
            if seq <= session.sequence or digest in session.hashes:
                session.sequence = max(seq, session.sequence)
                return {**session.result, "duplicate": True}
            if len(session.hashes) >= 4096:
                raise FaceError("会话帧数达到上限，请重新开始", "session_capacity", 409)
            result = evaluate()
            next_count = session.count + 1 if result["success"] else 0
            confirmed = next_count >= self.confirm_frames
            result.update(session_id=session_id, confirm_count=next_count, confirm_frames=self.confirm_frames)
            if confirmed:
                result["record_id"] = persist(result)
                session.completed = True
            elif result["success"]:
                result.update(success=False, status="confirming", reason="confirming", message="请保持姿态，等待连续帧确认")
                result.setdefault("stages", {})["decision"] = "pending"
            session.count, session.sequence = next_count, seq
            session.hashes.add(digest)
            session.result = result
            return dict(result)
        finally:
            session.lock.release()
