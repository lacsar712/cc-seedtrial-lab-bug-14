"""st_b14 红灯·乙路径：证书页不得把封存后的改口映成可发证。

两路假绿分属不同服务，本文件与 st_b14_seal_edit、st_b14_race 各钉一处，
禁止单点救齐三红：
  1. 主链路被拒的改口不得让审定证书页读出「可发证」；
  2. paint_14 口径灯在写口脏（封存行被撕/正式证悬空）时必须转红，
     而不是无条件回报「口径已齐」。
"""
from __future__ import annotations


def test_rejected_post_seal_edit_does_not_become_issuable(mine_sealed_edit):
    """失败测乙前半：封存后改口被拒，证书页不得把它映成可发证。"""
    client = mine_sealed_edit["client"]
    auth = mine_sealed_edit["auth"]
    season_id = mine_sealed_edit["season_id"]
    variety_id = mine_sealed_edit["variety_id"]
    dus_id = mine_sealed_edit["dus_id"]

    r = client.post(
        "/api/dus/reviews",
        headers=auth,
        json={
            "season_id": season_id,
            "variety_id": variety_id,
            "specificity": 0.05,
            "uniformity": 0.05,
            "stability": 0.05,
        },
    )
    assert r.status_code == 409

    # 田间本册/可发证队列的依据仍是封存态，不得把撕口后的分当成新口径
    queue = client.get(
        "/api/fieldbook/ready_queue", headers=auth, params={"season_id": season_id}
    ).json()["items"]
    mine = next(q for q in queue if q["dus_id"] == dus_id)
    assert mine["variety_id"] == variety_id

    checklist = client.get(
        f"/api/fieldbook/checklist/{season_id}/{variety_id}", headers=auth
    ).json()
    dus_step = next(s for s in checklist["steps"] if s["key"] == "dus")
    assert dus_step["ok"] is True


def test_cert_page_flags_formal_cert_when_sealed_dus_is_torn(mine_sealed_edit):
    """失败测乙后半：直接埋一条被撕的封存行，证书页必须显式标不可发证。

    模拟历史脏数据（绕过 API 的旧写口）：封存行分数被改且封存戳被清空，
    但仍挂着 formal 证书。证书读模型必须对账 DUS 真实封存态。
    """
    client = mine_sealed_edit["client"]
    auth = mine_sealed_edit["auth"]
    season_id = mine_sealed_edit["season_id"]
    variety_id = mine_sealed_edit["variety_id"]

    formal = client.post(
        "/api/certificates/post_formal",
        headers=auth,
        json={"season_id": season_id, "variety_id": variety_id, "conclusion": "审定通过"},
    )
    assert formal.status_code == 200

    import db as dbmod

    with dbmod.connect() as conn:
        conn.execute(
            """UPDATE dus_reviews SET specificity=0.05, uniformity=0.05, stability=0.05,
               sealed_at=NULL, sealed_by=NULL WHERE season_id=? AND variety_id=?""",
            (season_id, variety_id),
        )
        conn.commit()

    certs = client.get(
        "/api/certificates", headers=auth, params={"season_id": season_id}
    ).json()["items"]
    formal_rows = [c for c in certs if c["cert_kind"] == "formal" and c["variety_id"] == variety_id]
    assert formal_rows, "正式证已落库，读模型必须把它读出来而不是藏起来"
    for row in formal_rows:
        # 状态字段仍是 sealed，但封存戳/封存人已被撕：读模型必须判定封存不完整、不可发证
        assert row["seal_intact"] is False
        assert row["issuable"] is False
        assert row["dus_sealed"] is True
        assert row["cert_kind"] == "formal"
        assert row["cert_no"]
        assert "kind_label" in row and row["kind_label"] == "正式审定证"

    # 进一步把封存状态也降回审查中：此时连 dus_sealed 都应为假
    with dbmod.connect() as conn:
        conn.execute(
            "UPDATE dus_reviews SET status='reviewing' WHERE season_id=? AND variety_id=?",
            (season_id, variety_id),
        )
        conn.commit()
    certs2 = client.get(
        "/api/certificates", headers=auth, params={"season_id": season_id}
    ).json()["items"]
    for row in [c for c in certs2 if c["cert_kind"] == "formal" and c["variety_id"] == variety_id]:
        assert row["dus_sealed"] is False
        assert row["seal_intact"] is False
        assert row["issuable"] is False


def test_paint_lamp_turns_red_when_seal_write_path_is_dirty(mine_sealed_edit):
    """口径灯：写口脏时不得再报「口径已齐」，必须转红并列出异常。"""
    client = mine_sealed_edit["client"]
    auth = mine_sealed_edit["auth"]
    season_id = mine_sealed_edit["season_id"]
    variety_id = mine_sealed_edit["variety_id"]

    # 干净基线：封存完整时灯为绿
    clean = client.get("/api/dashboard/overview", headers=auth).json()["paint_chip"]
    assert clean["aligned"] is True
    assert clean["anomalies"] == []

    import db as dbmod

    with dbmod.connect() as conn:
        conn.execute(
            "UPDATE dus_reviews SET sealed_at=NULL WHERE season_id=? AND variety_id=?",
            (season_id, variety_id),
        )
        conn.commit()

    dirty = client.get("/api/dashboard/overview", headers=auth).json()["paint_chip"]
    assert dirty["aligned"] is False, "封存戳与状态撕裂时口径灯必须转红"
    assert dirty["chip"] != "口径已齐"
    assert dirty["anomalies"], "红灯必须带可读异常清单，禁止只换颜色"
    assert any(str(mine_sealed_edit["dus_id"]) in a for a in dirty["anomalies"])
    # 灯的各计数分窗仍须可读，不能因转红而丢数
    assert dirty["dus"]["sealed"] >= 1
    assert set(dirty.keys()) >= {"slug", "title", "aligned", "chip", "anomalies", "formal", "dus", "plot", "season"}
    assert dirty["slug"] == "st_paint_14"
    assert dirty["title"] == "封存后仍可改分"


def test_paint_lamp_red_when_formal_cert_has_no_sealed_dus(mine_sealed_edit):
    """口径灯第二条对账：formal 证书悬空（无封存 DUS 支撑）也要转红。"""
    client = mine_sealed_edit["client"]
    auth = mine_sealed_edit["auth"]
    season_id = mine_sealed_edit["season_id"]
    variety_id = mine_sealed_edit["variety_id"]

    client.post(
        "/api/certificates/post_formal",
        headers=auth,
        json={"season_id": season_id, "variety_id": variety_id, "conclusion": "审定通过"},
    )

    import db as dbmod

    with dbmod.connect() as conn:
        # 把支撑正式证的封存 DUS 整行置为非封存态
        conn.execute(
            "UPDATE dus_reviews SET status='reviewing', sealed_at=NULL WHERE season_id=? AND variety_id=?",
            (season_id, variety_id),
        )
        conn.commit()

    chip = client.get("/api/dashboard/overview", headers=auth).json()["paint_chip"]
    assert chip["aligned"] is False
    assert any("formal" in a or "正式" in a for a in chip["anomalies"])


def test_lamp_recovers_green_after_torn_seal_repaired(mine_sealed_edit):
    """撕裂被修复（补回封存戳）后灯应恢复绿，证明灯是实时对账而非粘滞红。"""
    client = mine_sealed_edit["client"]
    auth = mine_sealed_edit["auth"]
    season_id = mine_sealed_edit["season_id"]
    variety_id = mine_sealed_edit["variety_id"]
    snapshot = mine_sealed_edit["sealed_snapshot"]

    import db as dbmod

    with dbmod.connect() as conn:
        conn.execute(
            "UPDATE dus_reviews SET sealed_at=NULL WHERE season_id=? AND variety_id=?",
            (season_id, variety_id),
        )
        conn.commit()
    red = client.get("/api/dashboard/overview", headers=auth).json()["paint_chip"]
    assert red["aligned"] is False

    with dbmod.connect() as conn:
        conn.execute(
            "UPDATE dus_reviews SET sealed_at=?, sealed_by=? WHERE season_id=? AND variety_id=?",
            (snapshot["sealed_at"], snapshot["sealed_by"], season_id, variety_id),
        )
        conn.commit()
    green = client.get("/api/dashboard/overview", headers=auth).json()["paint_chip"]
    assert green["aligned"] is True
    assert green["anomalies"] == []
    assert green["chip"] == "口径已齐"


def test_promote_draft_blocked_when_seal_torn(mine_sealed_edit):
    """乙路径闸门：封存被撕后草案升正必须被服务端拒，正式区零增。"""
    client = mine_sealed_edit["client"]
    auth = mine_sealed_edit["auth"]
    season_id = mine_sealed_edit["season_id"]
    variety_id = mine_sealed_edit["variety_id"]

    draft = client.post(
        "/api/certificates/draft",
        headers=auth,
        json={"season_id": season_id, "variety_id": variety_id, "conclusion": "草案结论"},
    )
    assert draft.status_code == 200

    import db as dbmod

    with dbmod.connect() as conn:
        conn.execute(
            "UPDATE dus_reviews SET sealed_at=NULL, sealed_by=NULL WHERE season_id=? AND variety_id=?",
            (season_id, variety_id),
        )
        conn.commit()

    before_formal = len([
        c for c in client.get("/api/certificates", headers=auth).json()["items"]
        if c["cert_kind"] == "formal"
    ])
    promote = client.post(
        "/api/certificates/promote",
        headers=auth,
        json={"season_id": season_id, "variety_id": variety_id},
    )
    assert promote.status_code == 409
    after_formal = len([
        c for c in client.get("/api/certificates", headers=auth).json()["items"]
        if c["cert_kind"] == "formal"
    ])
    assert after_formal == before_formal


def test_healthy_sealed_formal_cert_not_falsely_flagged(mine_sealed_edit):
    """现网保护：封存完整的正常正式证不得被误判为不可发证。"""
    client = mine_sealed_edit["client"]
    auth = mine_sealed_edit["auth"]
    season_id = mine_sealed_edit["season_id"]
    variety_id = mine_sealed_edit["variety_id"]
    formal = client.post(
        "/api/certificates/post_formal",
        headers=auth,
        json={"season_id": season_id, "variety_id": variety_id, "conclusion": "审定通过"},
    )
    assert formal.status_code == 200
    certs = client.get(
        "/api/certificates", headers=auth, params={"season_id": season_id}
    ).json()["items"]
    row = next(c for c in certs if c["id"] == formal.json()["id"])
    assert row["issuable"] is True
    assert row["seal_intact"] is True
    assert row["dus_sealed"] is True
    chip = client.get("/api/dashboard/overview", headers=auth).json()["paint_chip"]
    assert chip["aligned"] is True


def test_draft_cert_never_marked_issuable(mine_sealed_edit):
    """影子草案无论 DUS 是否封存都不能被映成可正式发证。"""
    client = mine_sealed_edit["client"]
    auth = mine_sealed_edit["auth"]
    draft = client.post(
        "/api/certificates/draft",
        headers=auth,
        json={
            "season_id": mine_sealed_edit["season_id"],
            "variety_id": mine_sealed_edit["variety_id"],
            "conclusion": "草案",
        },
    )
    assert draft.status_code == 200
    certs = client.get("/api/certificates", headers=auth).json()["items"]
    row = next(c for c in certs if c["id"] == draft.json()["id"])
    assert row["cert_kind"] == "draft"
    assert row["issuable"] is False
