import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

os.environ["SEEDTRIAL_DB"] = str(ROOT / "data" / "test_seedtrial.db")
os.environ["SEEDTRIAL_STATIC"] = str(ROOT / "frontend")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db = tmp_path / "t.db"
    monkeypatch.setenv("SEEDTRIAL_DB", str(db))
    import db as dbmod
    import app as appmod

    dbmod.DB_PATH = db
    dbmod.init_db(force=True)
    with TestClient(appmod.app) as c:
        yield c


@pytest.fixture()
def token(client):
    r = client.post("/api/auth/login", json={"username": "dispatcher", "password": "seedtrial"})
    assert r.status_code == 200
    return r.json()["token"]


@pytest.fixture()
def auth(token):
    return {"Authorization": f"Bearer {token}"}


SEAL_EDIT_LOCK_KEY = "封存改分互斥"
MINE_SLUG = "封存后仍可改分"


@pytest.fixture()
def mine_sealed_edit(client, auth):
    """埋雷夹具「封存后仍可改分」。

    走主链路起一条审查中的 DUS 审查分并完成封存，返回封存坐标与封存时刻快照，
    供三个 st_b14 红灯测试复现「封存后改口洞」。夹具本身只造合法封存态，不做任何脏改。
    """
    seasons = client.get("/api/trials/seasons", headers=auth).json()["items"]
    season = next(s for s in seasons if s["code"] == "SQ-2025A")
    vars_ = client.get("/api/trials/varieties", headers=auth).json()["items"]
    rice = next(v for v in vars_ if v["code"] == "VN-RY-01")
    passing = {"specificity": 0.9, "uniformity": 0.88, "stability": 0.82}
    up = client.post(
        "/api/dus/reviews",
        headers=auth,
        json={"season_id": season["id"], "variety_id": rice["id"], **passing},
    )
    assert up.status_code == 200
    dus_id = up.json()["id"]
    seal = client.post(f"/api/dus/{dus_id}/seal", headers=auth)
    assert seal.status_code == 200
    snapshot = next(
        d for d in client.get("/api/dus", headers=auth).json()["items"] if d["id"] == dus_id
    )
    assert snapshot["status"] == "sealed"
    assert snapshot["sealed_at"]
    return {
        "slug": MINE_SLUG,
        "lock_key": SEAL_EDIT_LOCK_KEY,
        "client": client,
        "auth": auth,
        "season_id": season["id"],
        "variety_id": rice["id"],
        "dus_id": dus_id,
        "passing": passing,
        "sealed_snapshot": snapshot,
    }


@pytest.fixture()
def second_dispatcher_auth():
    """再起一名调度员，供争用测试构造两个互不相持的会话。"""
    import db as dbmod
    from auth import issue_token

    with dbmod.connect() as conn:
        conn.execute(
            "INSERT INTO users(username,password_hash,display_name,role) VALUES (?,?,?,?)",
            ("dispatcher2", dbmod.sha_password("seedtrial"), "审定调度员乙", "dispatcher"),
        )
        conn.commit()
    token2 = issue_token("dispatcher2", "dispatcher")
    return {"Authorization": f"Bearer {token2}"}
