import math
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.config import DB_PATH, DIARIES_DIR, ensure_soul_dirs


def get_conn() -> sqlite3.Connection:
    ensure_soul_dirs()
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = get_conn()
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            content TEXT NOT NULL,
            category TEXT DEFAULT 'chat',
            importance INTEGER DEFAULT 5,
            emotion_intensity REAL DEFAULT 0.2,
            emotion_label TEXT DEFAULT '平静',
            created_at REAL NOT NULL,
            last_accessed_at REAL NOT NULL,
            access_count INTEGER DEFAULT 0,
            archived INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS interests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            topic TEXT UNIQUE NOT NULL,
            score REAL DEFAULT 30.0,
            curiosity REAL DEFAULT 0.5,
            notes TEXT DEFAULT '',
            updated_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            brain_used TEXT DEFAULT '',
            cost_rmb REAL DEFAULT 0.0,
            mood_snapshot TEXT DEFAULT '',
            created_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS help_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            resolved INTEGER DEFAULT 0,
            resolution_note TEXT DEFAULT '',
            created_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS usage_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slot TEXT NOT NULL,
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            tokens_in INTEGER DEFAULT 0,
            tokens_out INTEGER DEFAULT 0,
            cost_rmb REAL DEFAULT 0.0,
            task_type TEXT DEFAULT '',
            created_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS agent_state (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS activity_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            action TEXT NOT NULL,
            detail TEXT NOT NULL,
            created_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS contacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            peer_key TEXT UNIQUE NOT NULL,
            display_name TEXT NOT NULL,
            wechat_id TEXT DEFAULT '',
            is_group INTEGER DEFAULT 0,
            relationship TEXT DEFAULT '微信联系人',
            notes TEXT DEFAULT '',
            last_seen_at REAL NOT NULL,
            message_count INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS peer_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            peer_key TEXT NOT NULL,
            channel TEXT DEFAULT 'wechat',
            sender_name TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS moments_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            action TEXT NOT NULL,
            author TEXT DEFAULT '',
            content TEXT NOT NULL,
            comment_text TEXT DEFAULT '',
            created_at REAL NOT NULL
        );
        """
    )
    # Safe additive column migrations for existing soul/memory.db
    for alter_sql in (
        "ALTER TABLE memories ADD COLUMN peer_key TEXT DEFAULT ''",
        "ALTER TABLE memories ADD COLUMN channel TEXT DEFAULT ''",
    ):
        try:
            cur.execute(alter_sql)
        except sqlite3.OperationalError:
            pass
    conn.commit()
    conn.close()


def _extract_tokens(text: str) -> set:
    """Lightweight Chinese + English tokenizer (char bigrams + words) for zero-dependency recall."""
    clean = re.sub(r"[^\w\u4e00-\u9fff]+", " ", text.lower()).strip()
    tokens = set()
    for part in clean.split():
        if re.search(r"[\u4e00-\u9fff]", part):
            for ch in part:
                tokens.add(ch)
            for i in range(len(part) - 1):
                tokens.add(part[i : i + 2])
        elif len(part) >= 2:
            tokens.add(part)
    return tokens


def compute_retention(
    last_accessed_at: float,
    importance: int,
    emotion_intensity: float,
    access_count: int,
    now_ts: Optional[float] = None,
    category: str = "chat",
) -> float:
    """
    Human-like forgetting curve:
    - 'noise' / 'trivial' (junk videos, boring news, empty small talk) fade rapidly within hours.
    - Ordinary daily chatter fades in a couple of days unless recalled.
    - Emotionally meaningful or high-importance memories stay vivid for months/years.
    """
    now = now_ts or time.time()
    hours_elapsed = max(0.0, (now - last_accessed_at) / 3600.0)

    if category in ("noise", "trivial") or importance <= 3:
        # Junk news / boring videos / meaningless small talk -> forget quickly (half-life ~4-8 hours)
        stability_hours = 6.0 * (1.0 + access_count * 0.3)
    elif importance >= 8 or emotion_intensity >= 0.65:
        # Core life moments / strong emotions -> very slow decay
        stability_hours = (
            180.0
            * (1.6 ** ((importance - 5) / 2.0))
            * (1.0 + emotion_intensity * 3.0)
            * (1.0 + access_count * 0.6)
        )
    else:
        stability_hours = (
            18.0
            * (1.45 ** (max(1, min(10, importance)) / 2.0))
            * (1.0 + max(0.0, min(1.0, emotion_intensity)) * 2.2)
            * (1.0 + access_count * 0.45)
        )

    retention = math.exp(-hours_elapsed / max(1.0, stability_hours))
    return round(max(0.0, min(1.0, retention)), 4)


def add_memory(
    content: str,
    category: str = "chat",
    importance: int = 5,
    emotion_intensity: float = 0.2,
    emotion_label: str = "平静",
    peer_key: str = "",
    channel: str = "",
) -> int:
    now = time.time()
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO memories (content, category, importance, emotion_intensity, emotion_label, peer_key, channel, created_at, last_accessed_at, access_count, archived)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0)
        """,
        (
            content.strip(),
            category,
            max(1, min(10, int(importance))),
            max(0.0, min(1.0, float(emotion_intensity))),
            emotion_label,
            (peer_key or "").strip(),
            (channel or "").strip(),
            now,
            now,
        ),
    )
    mid = cur.lastrowid
    conn.commit()
    conn.close()
    return int(mid)


def retrieve_memories(query: str, limit: int = 5, peer_key: str = "") -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Recall by provenance and relevance. Candidate selection must not reinforce a memory."""
    from contextlib import closing
    from core.recall import search
    with closing(get_conn()) as conn:
        return search(conn,query,limit,peer_key,compute_retention)


def run_forgetting_sweep(now_ts: Optional[float] = None) -> Dict[str, int]:
    """
    Archive junk/trivial memories quickly and low-retention ordinary memories over time.
    Important/emotional memories are preserved.
    """
    now = now_ts or time.time()
    conn = get_conn()
    rows = conn.execute("SELECT * FROM memories WHERE archived = 0").fetchall()
    archived_now = 0
    for r in rows:
        ret = compute_retention(
            r["last_accessed_at"],
            r["importance"],
            r["emotion_intensity"],
            r["access_count"],
            now,
            r["category"],
        )
        is_junk = r["category"] in ("noise", "trivial") or r["importance"] <= 3
        # Forget junk/meaningless daily trivia once retention drops below 45%; ordinary stuff below 22%
        if (is_junk and ret < 0.45) or (ret < 0.22 and r["importance"] <= 6):
            conn.execute("UPDATE memories SET archived = 1 WHERE id = ?", (r["id"],))
            archived_now += 1
    conn.commit()
    total_active = conn.execute("SELECT COUNT(*) FROM memories WHERE archived = 0").fetchone()[0]
    total_archived = conn.execute("SELECT COUNT(*) FROM memories WHERE archived = 1").fetchone()[0]
    conn.close()
    return {
        "archived_now": archived_now,
        "total_active": total_active,
        "total_archived": total_archived,
    }


def simulate_time_pass(days: float = 7.0) -> Dict[str, int]:
    """Shift memory & interest timestamps backwards so the user can test forgetting live."""
    shift_sec = days * 86400.0
    conn = get_conn()
    conn.execute("UPDATE memories SET last_accessed_at = last_accessed_at - ?", (shift_sec,))
    conn.execute("UPDATE interests SET score = MAX(5.0, score - ?), updated_at = updated_at - ?", (days * 2.2, shift_sec))
    conn.commit()
    conn.close()
    return run_forgetting_sweep()


def list_memories(limit: int = 40) -> List[Dict[str, Any]]:
    now = time.time()
    conn = get_conn()
    rows = conn.execute("SELECT * FROM memories ORDER BY archived ASC, id DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    out = []
    for r in rows:
        item = dict(r)
        item["retention"] = compute_retention(
            r["last_accessed_at"],
            r["importance"],
            r["emotion_intensity"],
            r["access_count"],
            now,
            r["category"],
        )
        item["created_str"] = datetime.fromtimestamp(r["created_at"]).strftime("%m-%d %H:%M")
        out.append(item)
    return out


def upsert_interest(topic: str, score_delta: float, curiosity: float = 0.6, notes: str = "") -> Dict[str, Any]:
    now = time.time()
    topic = topic.strip()[:30]
    conn = get_conn()
    row = conn.execute("SELECT * FROM interests WHERE topic = ?", (topic,)).fetchone()
    if row:
        new_score = max(0.0, min(100.0, row["score"] + score_delta))
        new_notes = notes or row["notes"]
        conn.execute(
            "UPDATE interests SET score = ?, curiosity = ?, notes = ?, updated_at = ? WHERE id = ?",
            (round(new_score, 1), round(curiosity, 2), new_notes, now, row["id"]),
        )
    else:
        init_score = max(10.0, min(100.0, 35.0 + score_delta))
        conn.execute(
            "INSERT INTO interests (topic, score, curiosity, notes, updated_at) VALUES (?, ?, ?, ?, ?)",
            (topic, round(init_score, 1), round(curiosity, 2), notes, now),
        )
    conn.commit()
    updated = dict(conn.execute("SELECT * FROM interests WHERE topic = ?", (topic,)).fetchone())
    conn.close()
    return updated


def list_interests() -> List[Dict[str, Any]]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM interests ORDER BY score DESC, updated_at DESC LIMIT 15").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def save_message(
    role: str,
    content: str,
    brain_used: str = "",
    cost_rmb: float = 0.0,
    mood_snapshot: str = "",
) -> Dict[str, Any]:
    now = time.time()
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO messages (role, content, brain_used, cost_rmb, mood_snapshot, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (role, content, brain_used, round(cost_rmb, 6), mood_snapshot, now),
    )
    mid = cur.lastrowid
    conn.commit()
    conn.close()
    return {
        "id": mid,
        "role": role,
        "content": content,
        "brain_used": brain_used,
        "cost_rmb": round(cost_rmb, 6),
        "mood_snapshot": mood_snapshot,
        "created_at": now,
        "time_str": datetime.fromtimestamp(now).strftime("%H:%M"),
    }


def list_messages(limit: int = 60) -> List[Dict[str, Any]]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM messages ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    rows = list(reversed(rows))
    out = []
    for r in rows:
        item = dict(r)
        item["time_str"] = datetime.fromtimestamp(r["created_at"]).strftime("%H:%M")
        out.append(item)
    return out


def create_help_request(kind: str, title: str, message: str) -> Dict[str, Any]:
    now = time.time()
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO help_requests (kind, title, message, resolved, created_at) VALUES (?, ?, ?, 0, ?)",
        (kind, title, message, now),
    )
    hid = cur.lastrowid
    conn.commit()
    conn.close()
    return {
        "id": hid,
        "kind": kind,
        "title": title,
        "message": message,
        "resolved": 0,
        "created_at": now,
    }


def list_help_requests(only_open: bool = False) -> List[Dict[str, Any]]:
    conn = get_conn()
    if only_open:
        rows = conn.execute("SELECT * FROM help_requests WHERE resolved = 0 ORDER BY id DESC").fetchall()
    else:
        rows = conn.execute("SELECT * FROM help_requests ORDER BY resolved ASC, id DESC LIMIT 20").fetchall()
    conn.close()
    out = []
    for r in rows:
        item = dict(r)
        item["time_str"] = datetime.fromtimestamp(r["created_at"]).strftime("%m-%d %H:%M")
        out.append(item)
    return out


def resolve_help_request(help_id: int, note: str = "") -> Optional[Dict[str, Any]]:
    conn = get_conn()
    row = conn.execute("SELECT * FROM help_requests WHERE id = ?", (help_id,)).fetchone()
    if not row:
        conn.close()
        return None
    conn.execute("UPDATE help_requests SET resolved = 1, resolution_note = ? WHERE id = ?", (note, help_id))
    conn.commit()
    updated = dict(conn.execute("SELECT * FROM help_requests WHERE id = ?", (help_id,)).fetchone())
    conn.close()
    return updated


def log_usage(slot: str, provider: str, model: str, tokens_in: int, tokens_out: int, cost_rmb: float, task_type: str) -> None:
    conn = get_conn()
    conn.execute(
        """
        INSERT INTO usage_log (slot, provider, model, tokens_in, tokens_out, cost_rmb, task_type, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (slot, provider, model, tokens_in, tokens_out, round(cost_rmb, 6), task_type, time.time()),
    )
    conn.commit()
    conn.close()


def get_recent_usage(limit: int = 12) -> List[Dict[str, Any]]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM usage_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    out = []
    for r in rows:
        item = dict(r)
        item["time_str"] = datetime.fromtimestamp(r["created_at"]).strftime("%H:%M:%S")
        out.append(item)
    return out


def append_diary(title: str, body: str) -> Path:
    ensure_soul_dirs()
    today = datetime.now().strftime("%Y-%m-%d")
    path = DIARIES_DIR / f"{today}.md"
    now_str = datetime.now().strftime("%H:%M")
    entry = f"\n## {now_str} · {title}\n\n{body.strip()}\n"
    if not path.exists():
        path.write_text(f"# {today} 的日记\n{entry}", encoding="utf-8")
    else:
        with open(path, "a", encoding="utf-8") as f:
            f.write(entry)
    return path


def list_diaries(limit: int = 7) -> List[Dict[str, str]]:
    ensure_soul_dirs()
    files = sorted(DIARIES_DIR.glob("*.md"), reverse=True)[:limit]
    out = []
    for p in files:
        out.append({"date": p.stem, "filename": p.name, "content": p.read_text(encoding="utf-8")})
    return out


def log_activity(action: str, detail: str) -> None:
    conn = get_conn()
    conn.execute(
        "INSERT INTO activity_log (action, detail, created_at) VALUES (?, ?, ?)",
        (action.strip(), detail.strip(), time.time()),
    )
    conn.commit()
    conn.close()


def list_activities(limit: int = 20) -> List[Dict[str, Any]]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM activity_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    out = []
    for r in rows:
        item = dict(r)
        item["time_str"] = datetime.fromtimestamp(r["created_at"]).strftime("%H:%M")
        out.append(item)
    return out


def upsert_contact(
    display_name: str,
    peer_key: Optional[str] = None,
    wechat_id: str = "",
    is_group: bool = False,
    relationship: str = "",
    notes: str = "",
    increment_msg: bool = False,
) -> Dict[str, Any]:
    name = (display_name or "").strip()[:80] or "未知联系人"
    prefix = "wx_group:" if is_group else "wx:"
    key = (peer_key or f"{prefix}{name}").strip()
    now = time.time()
    conn = get_conn()
    row = conn.execute("SELECT * FROM contacts WHERE peer_key = ?", (key,)).fetchone()
    if row:
        new_rel = relationship.strip() or row["relationship"]
        new_wid = wechat_id.strip() or row["wechat_id"]
        new_notes = notes.strip() or row["notes"]
        new_cnt = row["message_count"] + (1 if increment_msg else 0)
        conn.execute(
            """
            UPDATE contacts
            SET display_name = ?, wechat_id = ?, is_group = ?, relationship = ?, notes = ?, last_seen_at = ?, message_count = ?
            WHERE peer_key = ?
            """,
            (name, new_wid, 1 if is_group else 0, new_rel, new_notes, now, new_cnt, key),
        )
    else:
        rel = relationship.strip() or ("微信群聊" if is_group else "微信联系人")
        conn.execute(
            """
            INSERT INTO contacts (peer_key, display_name, wechat_id, is_group, relationship, notes, last_seen_at, message_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (key, name, wechat_id.strip(), 1 if is_group else 0, rel, notes.strip(), now, 1 if increment_msg else 0),
        )
    conn.commit()
    updated = dict(conn.execute("SELECT * FROM contacts WHERE peer_key = ?", (key,)).fetchone())
    conn.close()
    return updated


def get_contact(peer_key: str) -> Optional[Dict[str, Any]]:
    conn = get_conn()
    row = conn.execute("SELECT * FROM contacts WHERE peer_key = ?", (peer_key.strip(),)).fetchone()
    conn.close()
    return dict(row) if row else None


def list_contacts(limit: int = 50) -> List[Dict[str, Any]]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM contacts ORDER BY last_seen_at DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    out = []
    for r in rows:
        item = dict(r)
        item["time_str"] = datetime.fromtimestamp(r["last_seen_at"]).strftime("%m-%d %H:%M")
        out.append(item)
    return out


def save_peer_message(
    peer_key: str,
    sender_name: str,
    content: str,
    channel: str = "wechat",
) -> Dict[str, Any]:
    now = time.time()
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO peer_messages (peer_key, channel, sender_name, content, created_at) VALUES (?, ?, ?, ?, ?)",
        (peer_key.strip(), channel, sender_name.strip(), content.strip(), now),
    )
    mid = cur.lastrowid
    conn.commit()
    conn.close()
    return {
        "id": mid,
        "peer_key": peer_key.strip(),
        "channel": channel,
        "sender_name": sender_name.strip(),
        "content": content.strip(),
        "created_at": now,
        "time_str": datetime.fromtimestamp(now).strftime("%H:%M"),
    }


def list_peer_messages(peer_key: str, limit: int = 20) -> List[Dict[str, Any]]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM peer_messages WHERE peer_key = ? ORDER BY id DESC LIMIT ?",
        (peer_key.strip(), limit),
    ).fetchall()
    conn.close()
    rows = list(reversed(rows))
    out = []
    for r in rows:
        item = dict(r)
        item["time_str"] = datetime.fromtimestamp(r["created_at"]).strftime("%H:%M")
        out.append(item)
    return out


def log_moment(action: str, content: str, author: str = "", comment_text: str = "") -> int:
    now = time.time()
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO moments_log (action, author, content, comment_text, created_at) VALUES (?, ?, ?, ?, ?)",
        (action.strip(), author.strip(), content.strip(), comment_text.strip(), now),
    )
    mid = cur.lastrowid
    conn.commit()
    conn.close()
    return int(mid)


def list_moments(limit: int = 30) -> List[Dict[str, Any]]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM moments_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    out = []
    for r in rows:
        item = dict(r)
        item["time_str"] = datetime.fromtimestamp(r["created_at"]).strftime("%m-%d %H:%M")
        out.append(item)
    return out
