"""st_b14 红灯·并发修段：占位键「封存改分互斥」的行级争用。

两路会话同键抢锁：无锁仍双成则维持红灯。落败会话只记改分争用痕，
已封审查分禁动。本段只验锁争用语义，不写进修册取舍正文。
"""
from __future__ import annotations

import threading

LOCK_KEY = "封存改分互斥"


def _acquire(client, auth, barrier, outcomes, index):
    barrier.wait()
    r = client.post(
        "/api/locks/acquire", headers=auth, json={"lock_key": LOCK_KEY, "ttl_seconds": 120}
    )
    outcomes[index] = r


def test_two_sessions_racing_same_key_cannot_both_win(client, auth, second_dispatcher_auth):
    """争用失败测：两路抢「封存改分互斥」，无锁仍双成则红灯。"""
    barrier = threading.Barrier(2)
    outcomes: dict = {}
    t1 = threading.Thread(target=_acquire, args=(client, auth, barrier, outcomes, 0))
    t2 = threading.Thread(target=_acquire, args=(client, second_dispatcher_auth, barrier, outcomes, 1))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    statuses = sorted(outcomes[i].status_code for i in outcomes)
    # 原子互斥：恰有一路 200，另一路 409；双 200（无锁双成）维持红灯
    assert sorted(statuses) == sorted([200, 409]), f"互斥锁须一胜一负，实际 {statuses}"
    assert 500 not in statuses, "争用不得炸成 500，败方应被干净拒绝"

    rows = client.get("/api/locks", headers=auth).json()["items"]
    holders = {r["holder"] for r in rows if r["lock_key"] == LOCK_KEY}
    assert len(holders) == 1, f"同键只能有一个持有人，实际 {holders}"
    winner = next(r for r in rows if r["lock_key"] == LOCK_KEY)
    assert winner["holder"] in {"dispatcher", "dispatcher2"}
    assert winner["ttl_seconds"] == 120
    assert winner["acquired_at"]


def test_loser_session_only_leaves_contention_trace(client, auth, second_dispatcher_auth):
    """落败会话只记改分争用痕，锁表不出现第二持有人。"""
    barrier = threading.Barrier(2)
    outcomes: dict = {}
    t1 = threading.Thread(target=_acquire, args=(client, auth, barrier, outcomes, 0))
    t2 = threading.Thread(target=_acquire, args=(client, second_dispatcher_auth, barrier, outcomes, 1))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    loser_resp = next(r for r in outcomes.values() if r.status_code == 409)
    assert "占用" in loser_resp.json()["detail"]

    logs = client.get("/api/audit/logs", headers=auth).json()["items"]
    contention = [a for a in logs if a["action"] == "争用失败" and a["target"] == LOCK_KEY]
    assert contention, "落败会话必须只留下一条争用失败痕"
    assert len(contention) == 1
    # 败方不得留下「获取锁」成功痕
    acquired = [
        a
        for a in logs
        if a["action"] == "获取锁" and a["target"] == LOCK_KEY and a["actor"] == contention[0]["actor"]
    ]
    assert not acquired


def test_race_never_touches_sealed_review_scores(mine_sealed_edit, second_dispatcher_auth):
    """并发段隔离承诺：抢锁过程中已封审查分禁动。"""
    client = mine_sealed_edit["client"]
    auth = mine_sealed_edit["auth"]
    snapshot = mine_sealed_edit["sealed_snapshot"]

    barrier = threading.Barrier(2)
    outcomes: dict = {}
    t1 = threading.Thread(target=_acquire, args=(client, auth, barrier, outcomes, 0))
    t2 = threading.Thread(
        target=_acquire, args=(client, second_dispatcher_auth, barrier, outcomes, 1)
    )
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert sorted(r.status_code for r in outcomes.values()) == sorted([200, 409])
    after = next(
        d
        for d in client.get("/api/dus", headers=auth).json()["items"]
        if d["id"] == mine_sealed_edit["dus_id"]
    )
    assert after["specificity"] == snapshot["specificity"]
    assert after["uniformity"] == snapshot["uniformity"]
    assert after["stability"] == snapshot["stability"]
    assert after["sealed_at"] == snapshot["sealed_at"]
    assert after["status"] == "sealed"


def test_repeated_race_rounds_always_single_winner(client, auth, second_dispatcher_auth):
    """压测：多轮同键争用每轮都恰好一胜一负，不允许任何一轮双成。"""
    rounds = 6
    for rnd in range(rounds):
        # 每轮换新键，避免上一轮持锁干扰
        key = f"{LOCK_KEY}:轮{rnd}"
        barrier = threading.Barrier(2)
        outcomes: dict = {}

        def fire(idx, headers):
            barrier.wait()
            outcomes[idx] = client.post(
                "/api/locks/acquire", headers=headers, json={"lock_key": key, "ttl_seconds": 60}
            )

        t1 = threading.Thread(target=fire, args=(0, auth))
        t2 = threading.Thread(target=fire, args=(1, second_dispatcher_auth))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
        codes = sorted(outcomes[i].status_code for i in outcomes)
        assert codes == [200, 409], f"第 {rnd} 轮争用异常: {codes}"
        holders = {
            row["holder"]
            for row in client.get("/api/locks", headers=auth).json()["items"]
            if row["lock_key"] == key
        }
        assert holders <= {"dispatcher", "dispatcher2"}
        assert len(holders) == 1


def test_same_holder_reacquire_is_idempotent(client, auth):
    """同一持有人重入自己的锁应成功（沿用既有语义），不产生争用失败痕。"""
    r1 = client.post(
        "/api/locks/acquire", headers=auth, json={"lock_key": LOCK_KEY, "ttl_seconds": 60}
    )
    r2 = client.post(
        "/api/locks/acquire", headers=auth, json={"lock_key": LOCK_KEY, "ttl_seconds": 60}
    )
    assert r1.status_code == 200
    assert r2.status_code == 200
    logs = client.get("/api/audit/logs", headers=auth).json()["items"]
    assert not [a for a in logs if a["action"] == "争用失败" and a["target"] == LOCK_KEY]


def test_non_holder_cannot_release_lock(client, auth, second_dispatcher_auth):
    """败方/非持有人不得释放他人持有的锁。"""
    got = client.post(
        "/api/locks/acquire", headers=auth, json={"lock_key": LOCK_KEY, "ttl_seconds": 60}
    )
    assert got.status_code == 200
    rel = client.post(
        "/api/locks/release", headers=second_dispatcher_auth, json={"lock_key": LOCK_KEY}
    )
    assert rel.status_code == 403
    rows = [
        r for r in client.get("/api/locks", headers=auth).json()["items"]
        if r["lock_key"] == LOCK_KEY
    ]
    assert len(rows) == 1
    assert rows[0]["holder"] == "dispatcher"
