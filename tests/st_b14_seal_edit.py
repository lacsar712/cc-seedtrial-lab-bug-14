"""st_b14 红灯·甲路径：已封存态与改分请求须同事务互斥。

埋雷夹具「封存后仍可改分」先复现缺陷：未修时对已封存 DUS 再提交改分，
formal 审查分册被脏改、封存戳被清空、状态退回审查中。修复后须整笔拒写，
正式审查分册零脏改，且封存时刻戳与审查分在同一事务内核对一致。
"""
from __future__ import annotations


def _get_dus(client, auth, dus_id: int) -> dict:
    return next(d for d in client.get("/api/dus", headers=auth).json()["items"] if d["id"] == dus_id)


def test_sealed_review_rescore_is_mutually_exclusive(mine_sealed_edit):
    """失败测甲：已封存后 formal 审查分仍被改口。"""
    client = mine_sealed_edit["client"]
    auth = mine_sealed_edit["auth"]
    dus_id = mine_sealed_edit["dus_id"]
    before = mine_sealed_edit["sealed_snapshot"]

    # 把三柱全部压到达标线以下的恶意改口
    tampered = {"specificity": 0.1, "uniformity": 0.2, "stability": 0.3}
    r = client.post(
        "/api/dus/reviews",
        headers=auth,
        json={
            "season_id": mine_sealed_edit["season_id"],
            "variety_id": mine_sealed_edit["variety_id"],
            **tampered,
        },
    )

    # 甲路径：已封则事务失败
    assert r.status_code == 409, f"封存后改分必须互斥拒绝，实际 {r.status_code}"
    assert "封存" in r.json()["detail"]

    after = _get_dus(client, auth, dus_id)

    # 正式审查分册无脏改：分数、状态、封存戳、封存人逐字段对账
    assert after["status"] == "sealed"
    assert after["specificity"] == before["specificity"]
    assert after["uniformity"] == before["uniformity"]
    assert after["stability"] == before["stability"]
    assert after["sealed_at"] == before["sealed_at"]
    assert after["sealed_by"] == before["sealed_by"]
    assert after["id"] == dus_id
    assert after["season_id"] == mine_sealed_edit["season_id"]
    assert after["variety_id"] == mine_sealed_edit["variety_id"]
    # 列表口径与单行一致，不存在另一处仍读到脏分的读口
    listed = client.get("/api/dus", headers=auth).json()["items"]
    mirror = next(d for d in listed if d["id"] == dus_id)
    assert mirror["specificity"] == before["specificity"]
    assert mirror["status"] == "sealed"
    assert mirror["sealed_at"] == before["sealed_at"]


def test_sealed_row_carries_no_rescore_history_trace(mine_sealed_edit):
    """修侧盯改分痕撕裂：被拒改口不得在 change_history 留下分数旧→新痕。"""
    client = mine_sealed_edit["client"]
    auth = mine_sealed_edit["auth"]
    dus_id = mine_sealed_edit["dus_id"]

    r = client.post(
        "/api/dus/reviews",
        headers=auth,
        json={
            "season_id": mine_sealed_edit["season_id"],
            "variety_id": mine_sealed_edit["variety_id"],
            "specificity": 0.11,
            "uniformity": 0.22,
            "stability": 0.33,
        },
    )
    assert r.status_code == 409

    history = client.get(
        "/api/audit/history", headers=auth, params={"table": "dus_reviews"}
    ).json()["items"]
    score_fields = {h["field"] for h in history if h["row_id"] == dus_id}
    # 封存动作只允许留 status 变更痕，任何三柱分数痕都说明写口撕裂
    assert score_fields <= {"status"}


def test_sealed_edit_rejection_leaves_contention_audit(mine_sealed_edit):
    """拒写须有审计改分痕可查，但动作是封存互斥拒绝，不是一次成功改分。"""
    client = mine_sealed_edit["client"]
    auth = mine_sealed_edit["auth"]
    r = client.post(
        "/api/dus/reviews",
        headers=auth,
        json={
            "season_id": mine_sealed_edit["season_id"],
            "variety_id": mine_sealed_edit["variety_id"],
            "specificity": 0.31,
            "uniformity": 0.41,
            "stability": 0.51,
        },
    )
    assert r.status_code == 409
    logs = client.get("/api/audit/logs", headers=auth).json()["items"]
    sealed_guard = [a for a in logs if a["action"] == "封存改分互斥"]
    assert sealed_guard, "落败改口会话必须留下封存改分互斥审计痕"
    assert sealed_guard[0]["target"] == f"dus:{mine_sealed_edit['dus_id']}"
    # 审计改分痕须含被拒三柱与封存坐标，保证痕可回放且不撕裂
    import json as _json

    detail = _json.loads(sealed_guard[0]["detail_json"])
    assert detail["reason"]
    assert detail["sealed_at"] == mine_sealed_edit["sealed_snapshot"]["sealed_at"]
    assert detail["sealed_by"] == mine_sealed_edit["sealed_snapshot"]["sealed_by"]
    assert set(detail["rejected_pillars"]) == {"specificity", "uniformity", "stability"}
    assert sealed_guard[0]["actor"] == "dispatcher"
    assert sealed_guard[0]["created_at"]


def test_unsealed_review_still_editable_with_history(mine_sealed_edit):
    """对照：审查中（未封存）的审查分仍可正常改口，且留三柱变更痕，证明不是一刀切拒写。"""
    client = mine_sealed_edit["client"]
    auth = mine_sealed_edit["auth"]
    vars_ = client.get("/api/trials/varieties", headers=auth).json()["items"]
    other = next(v for v in vars_ if v["code"] == "VN-RY-02")
    seasons = client.get("/api/trials/seasons", headers=auth).json()["items"]
    season_id = mine_sealed_edit["season_id"]

    first = client.post(
        "/api/dus/reviews",
        headers=auth,
        json={
            "season_id": season_id,
            "variety_id": other["id"],
            "specificity": 0.81,
            "uniformity": 0.82,
            "stability": 0.72,
        },
    )
    assert first.status_code == 200
    rid = first.json()["id"]
    second = client.post(
        "/api/dus/reviews",
        headers=auth,
        json={
            "season_id": season_id,
            "variety_id": other["id"],
            "specificity": 0.91,
            "uniformity": 0.92,
            "stability": 0.93,
        },
    )
    assert second.status_code == 200
    row = next(d for d in client.get("/api/dus", headers=auth).json()["items"] if d["id"] == rid)
    assert row["specificity"] == 0.91
    history = client.get(
        "/api/audit/history", headers=auth, params={"table": "dus_reviews"}
    ).json()["items"]
    fields = {h["field"] for h in history if h["row_id"] == rid}
    assert {"specificity", "uniformity", "stability"} <= fields


def test_rejected_review_cannot_be_edited_when_later_sealed(mine_sealed_edit):
    """rejected 行一旦被封存（理论上 seal 接口会拦，这里验封存态统一受互斥保护）。"""
    client = mine_sealed_edit["client"]
    auth = mine_sealed_edit["auth"]
    # 已封存行再次封存也必须被拦，且不改任何分
    dus_id = mine_sealed_edit["dus_id"]
    reseal = client.post(f"/api/dus/{dus_id}/seal", headers=auth)
    assert reseal.status_code == 409
    after = next(
        d for d in client.get("/api/dus", headers=auth).json()["items"] if d["id"] == dus_id
    )
    assert after["sealed_at"] == mine_sealed_edit["sealed_snapshot"]["sealed_at"]


def test_sealed_edit_guard_is_same_transaction_no_partial_write(mine_sealed_edit):
    """同事务互斥：拒写后即便只改一柱，其它柱与封存戳也必须原样，无半截脏写。"""
    client = mine_sealed_edit["client"]
    auth = mine_sealed_edit["auth"]
    base = mine_sealed_edit["sealed_snapshot"]
    r = client.post(
        "/api/dus/reviews",
        headers=auth,
        json={
            "season_id": mine_sealed_edit["season_id"],
            "variety_id": mine_sealed_edit["variety_id"],
            # 仅改一柱，其余保持原值，验不存在“部分列写入”
            "specificity": 0.42,
            "uniformity": base["uniformity"],
            "stability": base["stability"],
        },
    )
    assert r.status_code == 409
    after = next(
        d for d in client.get("/api/dus", headers=auth).json()["items"]
        if d["id"] == mine_sealed_edit["dus_id"]
    )
    assert after["specificity"] == base["specificity"]
    assert after["uniformity"] == base["uniformity"]
    assert after["stability"] == base["stability"]
    assert after["detail_json"] == base["detail_json"]


def test_sealed_edit_denial_repeats_and_each_logs(mine_sealed_edit):
    """连发改口每次都拒，且每次各留一条互斥痕，审计不丢不重。"""
    client = mine_sealed_edit["client"]
    auth = mine_sealed_edit["auth"]
    target = f"dus:{mine_sealed_edit['dus_id']}"
    for score in (0.1, 0.2, 0.3):
        r = client.post(
            "/api/dus/reviews",
            headers=auth,
            json={
                "season_id": mine_sealed_edit["season_id"],
                "variety_id": mine_sealed_edit["variety_id"],
                "specificity": score,
                "uniformity": 0.5,
                "stability": 0.5,
            },
        )
        assert r.status_code == 409
    logs = client.get("/api/audit/logs", headers=auth).json()["items"]
    guards = [a for a in logs if a["action"] == "封存改分互斥" and a["target"] == target]
    assert len(guards) == 3
    for g in guards:
        assert g["actor"] == "dispatcher"
        assert "rejected_pillars" in g["detail_json"]


def test_observer_cannot_reach_rescore_write_path(mine_sealed_edit):
    """只读角色即便绕过页面直打写口，也在权限层被挡，封存分不受影响。"""
    client = mine_sealed_edit["client"]
    login = client.post(
        "/api/auth/login", json={"username": "observer", "password": "seedtrial"}
    )
    assert login.status_code == 200
    obs = {"Authorization": f"Bearer {login.json()['token']}"}
    r = client.post(
        "/api/dus/reviews",
        headers=obs,
        json={
            "season_id": mine_sealed_edit["season_id"],
            "variety_id": mine_sealed_edit["variety_id"],
            "specificity": 0.1,
            "uniformity": 0.1,
            "stability": 0.1,
        },
    )
    assert r.status_code == 403
    base = mine_sealed_edit["sealed_snapshot"]
    after = next(
        d for d in client.get("/api/dus", headers=mine_sealed_edit["auth"]).json()["items"]
        if d["id"] == mine_sealed_edit["dus_id"]
    )
    assert after["specificity"] == base["specificity"]
    assert after["status"] == "sealed"


def test_full_chain_seal_blocks_edit_but_formal_cert_remains_valid(mine_sealed_edit):
    """主链路端到端：封存→拒改口→正式发证仍基于原封存分，现网审定库口径维持。"""
    client = mine_sealed_edit["client"]
    auth = mine_sealed_edit["auth"]
    season_id = mine_sealed_edit["season_id"]
    variety_id = mine_sealed_edit["variety_id"]

    denied = client.post(
        "/api/dus/reviews",
        headers=auth,
        json={
            "season_id": season_id,
            "variety_id": variety_id,
            "specificity": 0.01,
            "uniformity": 0.01,
            "stability": 0.01,
        },
    )
    assert denied.status_code == 409

    formal = client.post(
        "/api/certificates/post_formal",
        headers=auth,
        json={"season_id": season_id, "variety_id": variety_id, "conclusion": "审定通过"},
    )
    assert formal.status_code == 200
    assert formal.json()["dus_id"] == mine_sealed_edit["dus_id"]
    assert formal.json()["formal_after"] == formal.json()["formal_before"] + 1

    certs = client.get(
        "/api/certificates", headers=auth, params={"season_id": season_id}
    ).json()["items"]
    formal_row = next(
        c for c in certs
        if c["cert_kind"] == "formal" and c["variety_id"] == variety_id
        and c["id"] == formal.json()["id"]
    )
    assert formal_row["issuable"] is True
    assert formal_row["seal_intact"] is True
    assert formal_row["dus_sealed"] is True
