"""目的: 失敗した試行のレート制限が、記録する鍵の数に上限を持つこと。
評価: 失敗回数の limiter の鍵の数が有界。
対象: feature:auth-access, file:backend/app/security
"""
from app.security import ratelimit


def test_failed_attempt_limiter_bounds_key_count(monkeypatch):
    monkeypatch.setattr(ratelimit, "_MAX_KEYS", 2)
    with ratelimit._lock:
        ratelimit._attempts.clear()
    try:
        ratelimit.record("oldest")
        ratelimit.record("middle")
        ratelimit.record("newest")
        assert len(ratelimit._attempts) <= 2
        assert "oldest" not in ratelimit._attempts

        # checkだけで生成される空bucketも無制限に残さない。
        assert ratelimit.check("empty", max_attempts=1, window_seconds=60)
        assert len(ratelimit._attempts) <= 2
    finally:
        with ratelimit._lock:
            ratelimit._attempts.clear()
