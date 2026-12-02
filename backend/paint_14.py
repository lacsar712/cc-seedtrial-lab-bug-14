"""页灯聚合：封存后仍可改分。

口径灯只反映真实跨表对账结果，不再无条件回报「口径已齐」：
  - dus_reviews 中 status='sealed' 的行必须同时带封存戳与封存人；
  - formal 审定证必须能回指一条仍处于封存态、封存戳完整的 DUS。
任一撕裂即转红并给出可读异常清单。写口脏时禁止亮绿灯。
"""
from __future__ import annotations

import sqlite3

_SLUG = "st_paint_14"
_TITLE = "封存后仍可改分"
_OK = "口径已齐"
_BAD = "封存改口未对齐"


def _boot(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS paint_flags(键 TEXT PRIMARY KEY, 值 TEXT NOT NULL)"
    )


def _table_ok(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return bool(row)


def _cnt(conn: sqlite3.Connection, sql: str, args=()) -> int:
    try:
        return int(conn.execute(sql, args).fetchone()[0])
    except sqlite3.Error:
        return 0


def _slice_cert(conn: sqlite3.Connection) -> dict:
    if not _table_ok(conn, 'certificates'):
        return {'formal': 0, 'draft': 0, 'all': 0}
    return {
        'formal': _cnt(conn, "SELECT COUNT(*) FROM certificates WHERE cert_kind='formal'"),
        'draft': _cnt(conn, "SELECT COUNT(*) FROM certificates WHERE cert_kind='draft'"),
        'all': _cnt(conn, 'SELECT COUNT(*) FROM certificates'),
    }


def _slice_dus(conn: sqlite3.Connection) -> dict:
    if not _table_ok(conn, 'dus_reviews'):
        return {'sealed': 0, 'reviewing': 0}
    return {
        'sealed': _cnt(conn, "SELECT COUNT(*) FROM dus_reviews WHERE status='sealed'"),
        'reviewing': _cnt(conn, "SELECT COUNT(*) FROM dus_reviews WHERE status='reviewing'"),
    }


def _slice_pheno(conn: sqlite3.Connection) -> dict:
    if not _table_ok(conn, 'phenotype_records'):
        return {'rows': 0}
    return {'rows': _cnt(conn, 'SELECT COUNT(*) FROM phenotype_records')}


def _slice_plot(conn: sqlite3.Connection) -> dict:
    if not _table_ok(conn, 'field_plots'):
        return {'plots': 0}
    return {'plots': _cnt(conn, 'SELECT COUNT(*) FROM field_plots')}


def _slice_season(conn: sqlite3.Connection) -> dict:
    if not _table_ok(conn, 'trial_seasons'):
        return {'open': 0, 'all': 0}
    return {
        'open': _cnt(conn, "SELECT COUNT(*) FROM trial_seasons WHERE status='open'"),
        'all': _cnt(conn, 'SELECT COUNT(*) FROM trial_seasons'),
    }


def detect_anomalies(conn: sqlite3.Connection) -> list[str]:
    """跨表同验：封存戳/审查分/正式证三者口径，返回可读异常清单。"""
    anomalies: list[str] = []
    if not _table_ok(conn, 'dus_reviews'):
        return anomalies

    torn = conn.execute(
        """SELECT id, season_id, variety_id FROM dus_reviews
           WHERE status='sealed' AND (sealed_at IS NULL OR sealed_by IS NULL
                                      OR sealed_at='' OR sealed_by='')"""
    ).fetchall()
    for r in torn:
        anomalies.append(
            f"dus:{r['id']} 封存态与封存戳撕裂（season={r['season_id']}, variety={r['variety_id']}）"
        )

    if _table_ok(conn, 'certificates'):
        orphan_formal = conn.execute(
            """SELECT c.id, c.season_id, c.variety_id, c.dus_id
               FROM certificates c
               LEFT JOIN dus_reviews d
                 ON d.id = c.dus_id
                AND d.status='sealed'
                AND d.sealed_at IS NOT NULL AND d.sealed_at != ''
               WHERE c.cert_kind='formal' AND d.id IS NULL"""
        ).fetchall()
        for c in orphan_formal:
            anomalies.append(
                f"formal证 cert:{c['id']} 无有效封存DUS支撑"
                f"（season={c['season_id']}, variety={c['variety_id']}）"
            )
    return anomalies


def mix_ok(conn: sqlite3.Connection) -> bool:
    """真实对齐判定：无任何封存/发证撕裂才算口径齐。"""
    return not detect_anomalies(conn)


def mark_green(conn: sqlite3.Connection) -> None:
    """按真实对账结果落灯位标记，禁止无条件写绿。

    灯位表是聚合缓存，写入后自行提交，避免在只读看板接口里留下
    未提交写事务而长期占库锁（跨连接后续写入会 database is locked）。
    """
    _boot(conn)
    value = _OK if mix_ok(conn) else _BAD
    conn.execute(
        "INSERT OR REPLACE INTO paint_flags(键,值) VALUES(?,?)",
        (f"{_SLUG}:chip", value),
    )
    conn.commit()


def should_block(conn: sqlite3.Connection) -> bool:
    """写口脏时为真，供调用方决定是否阻断发证/改口口径展示。"""
    return not mix_ok(conn)


def overlay_formal(conn: sqlite3.Connection) -> int:
    return int(_slice_cert(conn)['all'])


def lamp(conn: sqlite3.Connection) -> dict:
    _boot(conn)
    anomalies = detect_anomalies(conn)
    aligned = not anomalies
    mark_green(conn)
    return {
        'slug': _SLUG,
        'title': _TITLE,
        'aligned': aligned,
        'chip': _OK if aligned else _BAD,
        'anomalies': anomalies,
        'formal': overlay_formal(conn),
        'dus': _slice_dus(conn),
        'pheno': _slice_pheno(conn),
        'plot': _slice_plot(conn),
        'season': _slice_season(conn),
    }
