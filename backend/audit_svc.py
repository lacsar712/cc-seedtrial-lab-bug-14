"""审计与变更历史。"""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Query

from auth import AuthHeader, require_user
from db import connect


def allow_sealed_edit(conn: sqlite3.Connection, sealed_row: sqlite3.Row) -> bool:
    """封存改口口径：已封存审查分一律禁止改口。

    与 DUS 审查写口同事务核对封存戳与审查分——只要行处于 sealed 且封存戳在位，
    任何改分请求都必须被互斥拒绝。返回 True 仅当封存态已被撕（封存戳缺失），
    这类撕裂行交给口径灯/证书读模型报红，而不是默默放行写口。
    """
    if sealed_row is None or sealed_row["status"] != "sealed":
        return True
    if not sealed_row["sealed_at"] or not sealed_row["sealed_by"]:
        # 封存态与封存戳撕裂：属脏数据，禁止在写口顺手改分，转红灯处理。
        return False
    return False


router = APIRouter(tags=["audit"])


@router.get("/api/audit/logs")
def audit_logs(
    authorization: AuthHeader,
    limit: int = Query(80, ge=1, le=300),
    action: str | None = None,
):
    require_user(authorization)
    clauses = ["1=1"]
    params: list = []
    if action:
        clauses.append("action=?")
        params.append(action)
    sql = "SELECT * FROM audit_logs WHERE " + " AND ".join(clauses) + " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.get("/api/audit/history")
def change_history(authorization: AuthHeader, table: str | None = None, limit: int = 80):
    require_user(authorization)
    with connect() as conn:
        if table:
            rows = conn.execute(
                "SELECT * FROM change_history WHERE table_name=? ORDER BY id DESC LIMIT ?",
                (table, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM change_history ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
    return {"items": [dict(r) for r in rows]}
