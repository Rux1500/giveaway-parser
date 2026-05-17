"""SQLite database — persistent connection, full schema, FTS5, cleanup"""

import aiosqlite
import time
import logging
from pathlib import Path

DB_PATH = Path(__file__).parent / "giveaways.db"

_db = None
_log = logging.getLogger("database")


async def get_db():
    global _db
    if _db is None:
        _db = await aiosqlite.connect(str(DB_PATH))
        _db.row_factory = aiosqlite.Row
        await _db.execute("PRAGMA journal_mode=WAL")
        await _db.execute("PRAGMA busy_timeout=5000")
        await _db.execute("PRAGMA synchronous=NORMAL")
        await _db.execute("PRAGMA cache_size=-64000")
        await _db.execute("PRAGMA temp_store=MEMORY")
    return _db


async def close_db():
    global _db
    if _db:
        await _db.close()
        _db = None


async def init_db():
    db = await get_db()

    migrate_cols = {
        "channels": [
            ("reputation_score", "REAL DEFAULT 50.0"),
            ("valid_giveaways", "INTEGER DEFAULT 0"),
            ("spam_posts", "INTEGER DEFAULT 0"),
            ("is_whitelisted", "INTEGER DEFAULT 0"),
            ("is_blacklisted", "INTEGER DEFAULT 0"),
            ("last_error", "TEXT"),
            ("error_count", "INTEGER DEFAULT 0"),
            ("is_joined", "INTEGER DEFAULT 0"),
            ("last_message_id", "INTEGER DEFAULT 0"),
        ],
        "giveaways": [
            ("score", "REAL DEFAULT 0"),
            ("channel_username", "TEXT DEFAULT ''"),
            ("channel_title", "TEXT DEFAULT ''"),
            ("channel_subs", "INTEGER DEFAULT 0"),
            ("notified_at", "REAL"),
            ("is_native", "INTEGER DEFAULT 0"),
            ("native_prize_desc", "TEXT"),
            ("native_quantity", "INTEGER DEFAULT 0"),
            ("native_months", "INTEGER DEFAULT 0"),
            ("end_date", "REAL"),
            ("participants_count", "INTEGER DEFAULT 0"),
            ("is_ended", "INTEGER DEFAULT 0"),
            ("native_stars", "INTEGER DEFAULT 0"),
            ("reminded_at", "REAL"),
            ("bot_username", "TEXT DEFAULT ''"),
        ],
        "muted_channels": [
            ("reason", "TEXT DEFAULT ''"),
        ],
    }
    for table, cols in migrate_cols.items():
        for col_name, col_type in cols:
            try:
                await db.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_type}")
            except (aiosqlite.OperationalError, Exception):
                pass
    await db.commit()

    await db.executescript("""
        CREATE TABLE IF NOT EXISTS channels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            channel_id INTEGER UNIQUE,
            username TEXT,
            title TEXT,
            subscriber_count INTEGER DEFAULT 0,
            last_scanned_at REAL DEFAULT 0,
            last_message_id INTEGER DEFAULT 0,
            discovered_at REAL,
            reputation_score REAL DEFAULT 50.0,
            valid_giveaways INTEGER DEFAULT 0,
            spam_posts INTEGER DEFAULT 0,
            is_whitelisted INTEGER DEFAULT 0,
            is_blacklisted INTEGER DEFAULT 0,
            last_error TEXT,
            error_count INTEGER DEFAULT 0,
            is_joined INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS giveaways (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            channel_id INTEGER,
            message_id INTEGER,
            url TEXT,
            type TEXT,
            prize_text TEXT,
            prize_amount_rub REAL DEFAULT 0,
            description TEXT,
            found_at REAL,
            notified INTEGER DEFAULT 0,
            notified_at REAL,
            score REAL DEFAULT 0,
            channel_username TEXT DEFAULT '',
            channel_title TEXT DEFAULT '',
            channel_subs INTEGER DEFAULT 0,
            is_native INTEGER DEFAULT 0,
            native_prize_desc TEXT,
            native_quantity INTEGER DEFAULT 0,
            native_months INTEGER DEFAULT 0,
            end_date REAL,
            participants_count INTEGER DEFAULT 0,
            is_ended INTEGER DEFAULT 0,
            native_stars INTEGER DEFAULT 0,
            UNIQUE(channel_id, message_id)
        );

        CREATE TABLE IF NOT EXISTS muted_channels (
            channel_id INTEGER PRIMARY KEY,
            username TEXT,
            title TEXT,
            muted_at REAL,
            reason TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at REAL
        );

        CREATE TABLE IF NOT EXISTS exchange_rates (
            pair TEXT PRIMARY KEY,
            rate REAL NOT NULL,
            updated_at REAL
        );

        CREATE TABLE IF NOT EXISTS giveaway_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            channel_id INTEGER,
            message_id INTEGER,
            winners_count INTEGER DEFAULT 0,
            prize_description TEXT,
            ended_at REAL,
            FOREIGN KEY (channel_id, message_id) REFERENCES giveaways(channel_id, message_id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS participation (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            giveaway_id INTEGER UNIQUE,
            channel_id INTEGER,
            message_id INTEGER,
            participated_at REAL,
            FOREIGN KEY (giveaway_id) REFERENCES giveaways(id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_participation_giveaway ON participation(giveaway_id);

        CREATE INDEX IF NOT EXISTS idx_giveaways_notified ON giveaways(notified);
        CREATE INDEX IF NOT EXISTS idx_channels_last_scanned ON channels(last_scanned_at);
        CREATE INDEX IF NOT EXISTS idx_giveaways_score ON giveaways(score);
        CREATE INDEX IF NOT EXISTS idx_giveaways_prize ON giveaways(prize_amount_rub);
        CREATE INDEX IF NOT EXISTS idx_giveaways_found_at ON giveaways(found_at);
        CREATE INDEX IF NOT EXISTS idx_giveaways_type ON giveaways(type);
        CREATE INDEX IF NOT EXISTS idx_giveaways_channel ON giveaways(channel_id);
        CREATE INDEX IF NOT EXISTS idx_channels_joined ON channels(is_joined);
        CREATE INDEX IF NOT EXISTS idx_giveaways_ended ON giveaways(is_ended);
        CREATE INDEX IF NOT EXISTS idx_giveaways_end_date ON giveaways(end_date);
        CREATE INDEX IF NOT EXISTS idx_giveaways_channel_msg ON giveaways(channel_id, message_id);
        CREATE INDEX IF NOT EXISTS idx_channels_blacklisted ON channels(is_blacklisted);
        CREATE INDEX IF NOT EXISTS idx_channels_whitelisted ON channels(is_whitelisted);
        CREATE INDEX IF NOT EXISTS idx_muted_channels_channel ON muted_channels(channel_id);

        CREATE TABLE IF NOT EXISTS subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            min_prize_rub REAL DEFAULT 0,
            min_score REAL DEFAULT 0,
            types TEXT DEFAULT '',
            only_native INTEGER DEFAULT 0,
            is_active INTEGER DEFAULT 1,
            created_at REAL,
            UNIQUE(user_id)
        );

        CREATE TABLE IF NOT EXISTS banned_bots (
            username TEXT PRIMARY KEY,
            added_at REAL,
            reason TEXT DEFAULT ''
        );

        CREATE INDEX IF NOT EXISTS idx_giveaways_active ON giveaways(is_ended, end_date) WHERE is_ended = 0;
        CREATE INDEX IF NOT EXISTS idx_giveaways_found_channel ON giveaways(found_at, channel_id);
        CREATE INDEX IF NOT EXISTS idx_giveaways_notified_found ON giveaways(notified, found_at);
        CREATE INDEX IF NOT EXISTS idx_results_channel_msg ON giveaway_results(channel_id, message_id);
        CREATE INDEX IF NOT EXISTS idx_channels_error ON channels(error_count);
        CREATE INDEX IF NOT EXISTS idx_channels_reputation ON channels(reputation_score);
    """)

    try:
        await db.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS giveaways_fts USING fts5(
                prize_text, description, channel_title,
                content=giveaways, content_rowid=id
            )
        """)
        try:
            count = await db.execute("SELECT COUNT(*) FROM giveaways")
            row = await count.fetchone()
            if row and row[0] > 0:
                existing = await db.execute("SELECT COUNT(*) FROM giveaways_fts")
                fts_row = await existing.fetchone()
                if not fts_row or fts_row[0] == 0:
                    _log.info("Rebuilding FTS5 index...")
                    await db.execute("INSERT INTO giveaways_fts(giveaways_fts) VALUES('rebuild')")
                    await db.commit()
        except Exception:
            pass
    except aiosqlite.OperationalError:
        _log.debug("FTS5 not available, using LIKE fallback")

    await _update_channel_giveaway_counts(db)


async def _update_channel_giveaway_counts(db):
    try:
        await db.execute("""
            UPDATE channels SET valid_giveaways = (
                SELECT COUNT(*) FROM giveaways g
                WHERE g.channel_id = channels.channel_id AND g.score >= 25
            )
        """)
        await db.commit()
    except Exception:
        pass


async def save_channel(channel_id, username, title, subscriber_count):
    db = await get_db()
    now = time.time()
    cur = await db.execute("SELECT id FROM channels WHERE channel_id = ?", (channel_id,))
    row = await cur.fetchone()
    if row:
        await db.execute(
            "UPDATE channels SET subscriber_count = ?, username = ?, title = ? WHERE channel_id = ?",
            (subscriber_count, username, title, channel_id),
        )
        await db.commit()
        return False
    await db.execute(
        "INSERT INTO channels (channel_id, username, title, subscriber_count, discovered_at) VALUES (?, ?, ?, ?, ?)",
        (channel_id, username, title, subscriber_count, now),
    )
    await db.commit()
    return True


async def get_channel(channel_id):
    db = await get_db()
    cur = await db.execute("SELECT * FROM channels WHERE channel_id = ?", (channel_id,))
    row = await cur.fetchone()
    return dict(row) if row else None


async def update_scan_time(channel_id, last_message_id=0):
    db = await get_db()
    if last_message_id:
        await db.execute(
            "UPDATE channels SET last_scanned_at = ?, last_message_id = ? WHERE channel_id = ?",
            (time.time(), last_message_id, channel_id),
        )
    else:
        await db.execute(
            "UPDATE channels SET last_scanned_at = ? WHERE channel_id = ?",
            (time.time(), channel_id),
        )
    await db.commit()


async def update_channel_error(channel_id, error_msg):
    db = await get_db()
    await db.execute(
        "UPDATE channels SET last_error = ?, error_count = error_count + 1 WHERE channel_id = ?",
        (error_msg[:200], channel_id),
    )
    await db.commit()


async def set_channel_joined(channel_id, joined=True):
    db = await get_db()
    await db.execute(
        "UPDATE channels SET is_joined = ? WHERE channel_id = ?",
        (1 if joined else 0, channel_id),
    )
    await db.commit()


async def get_channels_to_scan(limit=100):
    db = await get_db()
    cur = await db.execute(
        "SELECT * FROM channels WHERE is_blacklisted = 0 AND is_joined = 1 "
        "AND channel_id NOT IN (SELECT channel_id FROM muted_channels) "
        "ORDER BY last_scanned_at ASC LIMIT ?",
        (limit,),
    )
    return [dict(r) for r in await cur.fetchall()]


async def get_channels_not_joined():
    db = await get_db()
    cur = await db.execute(
        "SELECT * FROM channels WHERE is_joined = 0 AND is_blacklisted = 0"
    )
    return [dict(r) for r in await cur.fetchall()]


async def get_all_channels(limit=50, offset=0):
    db = await get_db()
    cur = await db.execute("""
        SELECT c.*,
            (SELECT COUNT(*) FROM giveaways g WHERE g.channel_id = c.channel_id) as giveaway_count,
            (SELECT COUNT(*) FROM giveaways g WHERE g.channel_id = c.channel_id AND g.notified = 1) as notified_count
        FROM channels c
        ORDER BY c.subscriber_count DESC
        LIMIT ? OFFSET ?
    """, (limit, offset))
    return [dict(r) for r in await cur.fetchall()]


async def get_channel_count():
    db = await get_db()
    cur = await db.execute("SELECT COUNT(*) FROM channels")
    row = await cur.fetchone()
    return row[0]


async def save_giveaway(channel_id, message_id, url, gtype, prize_text,
                        prize_amount_rub, description, score=0,
                        channel_username="", channel_title="", channel_subs=0,
                        is_native=0, native_prize_desc=None, native_quantity=0,
                        native_months=0, end_date=None, participants_count=0,
                        native_stars=0, bot_username=""):
    db = await get_db()
    now = time.time()
    try:
        cur = await db.execute(
            """INSERT INTO giveaways
               (channel_id, message_id, url, type, prize_text, prize_amount_rub,
                description, found_at, score, channel_username, channel_title,
                channel_subs, is_native, native_prize_desc, native_quantity,
                native_months, end_date, participants_count, native_stars, bot_username)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (channel_id, message_id, url, gtype, prize_text, prize_amount_rub,
             description, now, score, channel_username, channel_title, channel_subs,
             is_native, native_prize_desc, native_quantity, native_months,
             end_date, participants_count, native_stars, bot_username or ""),
        )
        await db.commit()
        row_id = cur.lastrowid
        try:
            await db.execute(
                "INSERT INTO giveaways_fts(rowid, prize_text, description, channel_title) VALUES (?, ?, ?, ?)",
                (row_id, prize_text or "", description or "", channel_title or ""),
            )
            await db.commit()
        except Exception:
            pass
        return row_id
    except aiosqlite.IntegrityError:
        return 0


async def find_similar_giveaways(description, channel_id, hours=24, limit=3):
    """Find giveaways from other channels with similar description in last N hours."""
    db = await get_db()
    cutoff = time.time() - hours * 3600
    cur = await db.execute(
        "SELECT id, channel_id, channel_title, prize_text, description, notified "
        "FROM giveaways WHERE channel_id != ? AND found_at > ? "
        "ORDER BY found_at DESC LIMIT ?",
        (channel_id, cutoff, limit * 5),
    )
    candidates = await cur.fetchall()

    from analyzer import is_similar_text
    results = []
    for row in candidates:
        other_desc = row[4] or ""
        if is_similar_text(description, other_desc):
            results.append({
                "id": row[0],
                "channel_id": row[1],
                "channel_title": row[2],
                "prize_text": row[3],
                "notified": row[5],
            })
            if len(results) >= limit:
                break
    return results


async def mark_notified(giveaway_ids):
    if not giveaway_ids:
        return
    db = await get_db()
    now = time.time()
    placeholders = ",".join("?" for _ in giveaway_ids)
    await db.execute(
        f"UPDATE giveaways SET notified = 1, notified_at = ? WHERE id IN ({placeholders})",
        [now] + list(giveaway_ids),
    )
    await db.commit()


async def mark_giveaway_ended(channel_id, message_id, winners_count=0):
    db = await get_db()
    await db.execute(
        "UPDATE giveaways SET is_ended = 1 WHERE channel_id = ? AND message_id = ?",
        (channel_id, message_id),
    )
    await db.commit()


async def mark_expired_giveaways():
    db = await get_db()
    now = time.time()
    cur = await db.execute(
        "UPDATE giveaways SET is_ended = 1 WHERE is_ended = 0 AND end_date IS NOT NULL AND end_date < ?",
        (now,),
    )
    await db.commit()
    return cur.rowcount


async def get_unnotified():
    db = await get_db()
    cur = await db.execute(
        "SELECT g.*, c.username, c.title as channel_title, c.subscriber_count "
        "FROM giveaways g LEFT JOIN channels c ON g.channel_id = c.channel_id "
        "WHERE g.notified = 0 ORDER BY g.found_at DESC"
    )
    return [dict(r) for r in await cur.fetchall()]


async def get_stats():
    db = await get_db()
    ch = await (await db.execute("SELECT COUNT(*) FROM channels")).fetchone()
    gv = await (await db.execute("SELECT COUNT(*) FROM giveaways")).fetchone()
    un = await (await db.execute("SELECT COUNT(*) FROM giveaways WHERE notified = 0")).fetchone()
    native = await (await db.execute("SELECT COUNT(*) FROM giveaways WHERE is_native = 1")).fetchone()
    avg_score = await (await db.execute("SELECT AVG(score) FROM giveaways WHERE score > 0")).fetchone()
    top_prize = await (await db.execute("SELECT MAX(prize_amount_rub) FROM giveaways")).fetchone()
    today = await (await db.execute(
        "SELECT COUNT(*) FROM giveaways WHERE found_at > ?", (time.time() - 86400,)
    )).fetchone()
    active = await (await db.execute(
        "SELECT COUNT(*) FROM giveaways WHERE is_ended = 0 AND (end_date IS NULL OR end_date > ?)",
        (time.time(),)
    )).fetchone()
    joined = await (await db.execute("SELECT COUNT(*) FROM channels WHERE is_joined = 1")).fetchone()
    errored = await (await db.execute("SELECT COUNT(*) FROM channels WHERE error_count > 3")).fetchone()
    total_prize = await (await db.execute("SELECT SUM(prize_amount_rub) FROM giveaways WHERE prize_amount_rub > 0")).fetchone()
    avg_prize = await (await db.execute("SELECT AVG(prize_amount_rub) FROM giveaways WHERE prize_amount_rub > 0")).fetchone()
    native_count = await (await db.execute("SELECT COUNT(*) FROM giveaways WHERE is_native = 1")).fetchone()
    by_type = await db.execute("SELECT type, COUNT(*) FROM giveaways GROUP BY type")
    type_counts = {r[0] or "unknown": r[1] for r in await by_type.fetchall()}
    return {
        "channels": ch[0], "giveaways": gv[0], "unnotified": un[0],
        "native": native[0], "avg_score": avg_score[0] or 0,
        "top_prize": top_prize[0] or 0, "today": today[0],
        "active": active[0], "joined": joined[0], "errored": errored[0],
        "total_prize_rub": total_prize[0] or 0, "avg_prize_rub": avg_prize[0] or 0,
        "native_count": native_count[0] or 0, "type_counts": type_counts,
    }


async def get_stats_for_period(days=7):
    """Get aggregated stats for a specific time period."""
    db = await get_db()
    cutoff = time.time() - days * 86400
    count = await (await db.execute(
        "SELECT COUNT(*) FROM giveaways WHERE found_at > ?", (cutoff,)
    )).fetchone()
    top_prize = await (await db.execute(
        "SELECT MAX(prize_amount_rub) FROM giveaways WHERE found_at > ?", (cutoff,)
    )).fetchone()
    total_prize = await (await db.execute(
        "SELECT SUM(prize_amount_rub) FROM giveaways WHERE found_at > ? AND prize_amount_rub > 0",
        (cutoff,)
    )).fetchone()
    avg_prize = await (await db.execute(
        "SELECT AVG(prize_amount_rub) FROM giveaways WHERE found_at > ? AND prize_amount_rub > 0",
        (cutoff,)
    )).fetchone()
    avg_score = await (await db.execute(
        "SELECT AVG(score) FROM giveaways WHERE found_at > ? AND score > 0", (cutoff,)
    )).fetchone()
    by_type = await db.execute(
        "SELECT type, COUNT(*) FROM giveaways WHERE found_at > ? GROUP BY type", (cutoff,)
    )
    type_counts = {r[0] or "unknown": r[1] for r in await by_type.fetchall()}
    top_ch = await db.execute(
        "SELECT channel_title, COUNT(*) as cnt FROM giveaways "
        "WHERE found_at > ? GROUP BY channel_id ORDER BY cnt DESC LIMIT 5",
        (cutoff,),
    )
    top_channels = [{"title": r[0] or "?", "count": r[1]} for r in await top_ch.fetchall()]
    return {
        "count": count[0] or 0,
        "top_prize": top_prize[0] or 0,
        "total_prize_rub": total_prize[0] or 0,
        "avg_prize_rub": avg_prize[0] or 0,
        "avg_score": avg_score[0] or 0,
        "type_counts": type_counts,
        "top_channels": top_channels,
    }


async def get_recent(limit=10, offset=0, hours=None, with_prize=False, gtype=None):
    """Get recent giveaways with optional filters.

    Args:
        hours: Filter to last N hours (None = all time)
        with_prize: Only giveaways with prize_amount_rub > 0
        gtype: Filter by giveaway type (e.g. 'native', 'bot', 'channel')
    """
    db = await get_db()
    sql = (
        "SELECT g.*, c.username as ch_username "
        "FROM giveaways g LEFT JOIN channels c ON g.channel_id = c.channel_id "
        "WHERE 1=1"
    )
    params = []
    if hours is not None:
        sql += " AND g.found_at > ?"
        params.append(time.time() - hours * 3600)
    if with_prize:
        sql += " AND g.prize_amount_rub > 0"
    if gtype:
        sql += " AND g.type = ?"
        params.append(gtype)
    sql += " ORDER BY g.found_at DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    cur = await db.execute(sql, tuple(params))
    return [dict(r) for r in await cur.fetchall()]


async def get_top_prizes(limit=10):
    db = await get_db()
    cur = await db.execute(
        "SELECT g.*, c.username as ch_username "
        "FROM giveaways g LEFT JOIN channels c ON g.channel_id = c.channel_id "
        "WHERE g.prize_amount_rub > 0 ORDER BY g.prize_amount_rub DESC LIMIT ?", (limit,)
    )
    return [dict(r) for r in await cur.fetchall()]


async def get_active_giveaways(limit=20, offset=0):
    db = await get_db()
    now = time.time()
    cur = await db.execute(
        "SELECT g.*, c.username as ch_username "
        "FROM giveaways g LEFT JOIN channels c ON g.channel_id = c.channel_id "
        "WHERE g.is_ended = 0 AND (g.end_date IS NULL OR g.end_date > ?) "
        "ORDER BY g.prize_amount_rub DESC LIMIT ? OFFSET ?",
        (now, limit, offset),
    )
    return [dict(r) for r in await cur.fetchall()]


async def get_expiring_soon(hours=6, limit=10):
    db = await get_db()
    now = time.time()
    cutoff = now + hours * 3600
    cur = await db.execute(
        "SELECT g.*, c.username as ch_username "
        "FROM giveaways g LEFT JOIN channels c ON g.channel_id = c.channel_id "
        "WHERE g.is_ended = 0 AND g.end_date IS NOT NULL AND g.end_date > ? AND g.end_date < ? "
        "ORDER BY g.end_date ASC LIMIT ?",
        (now, cutoff, limit),
    )
    return [dict(r) for r in await cur.fetchall()]


async def search_giveaways(query, limit=20):
    db = await get_db()
    try:
        cur = await db.execute(
            "SELECT rowid FROM giveaways_fts WHERE giveaways_fts MATCH ? ORDER BY rank LIMIT ?",
            (query, limit),
        )
        rowids = [r[0] for r in await cur.fetchall()]
        if rowids:
            placeholders = ",".join("?" for _ in rowids)
            cur = await db.execute(
                f"SELECT g.*, c.username as ch_username "
                f"FROM giveaways g LEFT JOIN channels c ON g.channel_id = c.channel_id "
                f"WHERE g.id IN ({placeholders}) ORDER BY g.found_at DESC",
                rowids,
            )
            return [dict(r) for r in await cur.fetchall()]
    except Exception:
        pass
    like = f"%{query}%"
    cur = await db.execute(
        "SELECT g.*, c.username as ch_username "
        "FROM giveaways g LEFT JOIN channels c ON g.channel_id = c.channel_id "
        "WHERE g.description LIKE ? OR g.prize_text LIKE ? OR g.channel_title LIKE ? "
        "ORDER BY g.found_at DESC LIMIT ?",
        (like, like, like, limit),
    )
    return [dict(r) for r in await cur.fetchall()]


async def cleanup_old_giveaways(max_age_days=30):
    db = await get_db()
    cutoff = time.time() - max_age_days * 86400
    try:
        await db.execute(
            "DELETE FROM giveaways_fts WHERE rowid IN "
            "(SELECT id FROM giveaways WHERE found_at < ? AND is_ended = 1)",
            (cutoff,),
        )
    except Exception:
        pass
    cur = await db.execute(
        "DELETE FROM giveaways WHERE found_at < ? AND is_ended = 1", (cutoff,)
    )
    deleted = cur.rowcount
    # Clean orphan records in related tables
    try:
        await db.execute(
            "DELETE FROM giveaway_results WHERE channel_id || ':' || message_id NOT IN "
            "(SELECT channel_id || ':' || message_id FROM giveaways)"
        )
        await db.execute(
            "DELETE FROM participation WHERE giveaway_id NOT IN "
            "(SELECT id FROM giveaways)"
        )
    except Exception:
        pass
    try:
        await db.execute("INSERT INTO giveaways_fts(giveaways_fts) VALUES('optimize')")
    except Exception:
        pass
    await db.commit()
    return deleted


async def is_muted(channel_id):
    db = await get_db()
    cur = await db.execute("SELECT 1 FROM muted_channels WHERE channel_id = ?", (channel_id,))
    row = await cur.fetchone()
    return row is not None


async def mute_channel(channel_id, username="", title="", reason=""):
    db = await get_db()
    await db.execute(
        "INSERT OR REPLACE INTO muted_channels (channel_id, username, title, muted_at, reason) VALUES (?, ?, ?, ?, ?)",
        (channel_id, username, title, time.time(), reason),
    )
    await db.commit()


async def unmute_channel(channel_id):
    db = await get_db()
    await db.execute("DELETE FROM muted_channels WHERE channel_id = ?", (channel_id,))
    await db.commit()


async def get_muted_channels():
    db = await get_db()
    cur = await db.execute("SELECT * FROM muted_channels ORDER BY muted_at DESC")
    return [dict(r) for r in await cur.fetchall()]


async def get_participation_stats():
    """Get participation/win statistics."""
    db = await get_db()
    total = await (await db.execute("SELECT COUNT(*) FROM participation")).fetchone()
    # Won = participation where giveaway_results has our win
    ended = await (await db.execute(
        "SELECT COUNT(*) FROM participation p "
        "JOIN giveaways g ON p.giveaway_id = g.id "
        "WHERE g.is_ended = 1"
    )).fetchone()
    active = await (await db.execute(
        "SELECT COUNT(*) FROM participation p "
        "JOIN giveaways g ON p.giveaway_id = g.id "
        "WHERE g.is_ended = 0"
    )).fetchone()
    total_prize = await (await db.execute(
        "SELECT SUM(g.prize_amount_rub) FROM participation p "
        "JOIN giveaways g ON p.giveaway_id = g.id "
        "WHERE g.prize_amount_rub > 0"
    )).fetchone()
    # Recent participations
    recent = await (await db.execute(
        "SELECT g.channel_title, g.prize_text, g.prize_amount_rub, g.score, "
        "g.is_ended, g.end_date, p.participated_at, g.channel_username, g.message_id "
        "FROM participation p "
        "JOIN giveaways g ON p.giveaway_id = g.id "
        "ORDER BY p.participated_at DESC LIMIT 10"
    )).fetchall()
    return {
        "total": total[0] or 0,
        "ended": ended[0] or 0,
        "active": active[0] or 0,
        "total_prize_rub": total_prize[0] or 0,
        "recent": [dict(r) for r in recent],
    }


async def get_dead_channels(days=30, max_errors=10):
    """Get channels that should be unsubscribed: dead/broken or already blacklisted but still joined."""
    db = await get_db()
    cutoff = time.time() - days * 86400
    cur = await db.execute(
        "SELECT * FROM channels WHERE is_whitelisted = 0 AND ("
        "  (last_scanned_at > 0 AND last_scanned_at < ? AND error_count >= ?) "
        "  OR (error_count >= ? AND is_blacklisted = 0) "
        "  OR (is_joined = 1 AND is_blacklisted = 1) "
        ") ORDER BY error_count DESC LIMIT 100",
        (cutoff, 3, max_errors),
    )
    return [dict(r) for r in await cur.fetchall()]


async def cleanup_dead_channels(days=30, max_errors=10):
    """Mark dead channels as blacklisted in DB. Returns list of (channel_id, title)
    so the caller can perform LeaveChannel via Telethon client.
    """
    dead = await get_dead_channels(days, max_errors)
    if not dead:
        return []
    db = await get_db()
    cleaned = []
    for ch in dead:
        ch_id = ch["channel_id"]
        if ch.get("is_whitelisted"):
            continue
        await db.execute(
            "UPDATE channels SET is_blacklisted = 1, is_joined = 0 WHERE channel_id = ?",
            (ch_id,),
        )
        cleaned.append({
            "channel_id": ch_id,
            "title": ch.get("title") or ch.get("username") or str(ch_id),
        })
    await db.commit()
    return cleaned


async def get_subscription(user_id):
    db = await get_db()
    cur = await db.execute("SELECT * FROM subscriptions WHERE user_id = ?", (user_id,))
    row = await cur.fetchone()
    return dict(row) if row else None


async def save_subscription(user_id, min_prize_rub=0, min_score=0, types="", only_native=0):
    db = await get_db()
    await db.execute(
        "INSERT OR REPLACE INTO subscriptions "
        "(user_id, min_prize_rub, min_score, types, only_native, is_active, created_at) "
        "VALUES (?, ?, ?, ?, ?, 1, ?)",
        (user_id, min_prize_rub, min_score, types, only_native, time.time()),
    )
    await db.commit()


async def toggle_subscription(user_id):
    db = await get_db()
    cur = await db.execute("SELECT is_active FROM subscriptions WHERE user_id = ?", (user_id,))
    row = await cur.fetchone()
    if not row:
        return None
    new_val = 0 if row[0] else 1
    await db.execute("UPDATE subscriptions SET is_active = ? WHERE user_id = ?", (new_val, user_id))
    await db.commit()
    return new_val


async def get_active_subscriptions():
    db = await get_db()
    cur = await db.execute("SELECT * FROM subscriptions WHERE is_active = 1")
    return [dict(r) for r in await cur.fetchall()]


async def get_channel_by_username(username):
    db = await get_db()
    cur = await db.execute("SELECT * FROM channels WHERE username = ?", (username,))
    row = await cur.fetchone()
    return dict(row) if row else None


async def get_trends_data(days=7):
    """Get trend data for the dashboard."""
    db = await get_db()
    cutoff = time.time() - days * 86400

    # Daily giveaway counts
    daily = await (await db.execute(
        "SELECT date(found_at, 'unixepoch') as day, COUNT(*), "
        "AVG(prize_amount_rub), SUM(prize_amount_rub) "
        "FROM giveaways WHERE found_at > ? "
        "GROUP BY day ORDER BY day",
        (cutoff,),
    )).fetchall()

    # Type distribution
    types = await (await db.execute(
        "SELECT type, COUNT(*) FROM giveaways WHERE found_at > ? GROUP BY type ORDER BY COUNT(*) DESC",
        (cutoff,),
    )).fetchall()

    # Top channels by giveaway count
    top_channels = await (await db.execute(
        "SELECT channel_title, channel_username, COUNT(*) as cnt, "
        "AVG(score) as avg_score, MAX(prize_amount_rub) as max_prize "
        "FROM giveaways WHERE found_at > ? "
        "GROUP BY channel_id ORDER BY cnt DESC LIMIT 10",
        (cutoff,),
    )).fetchall()

    # Top prizes
    top_prizes = await (await db.execute(
        "SELECT channel_title, prize_text, prize_amount_rub, channel_username, message_id "
        "FROM giveaways WHERE found_at > ? AND prize_amount_rub > 0 "
        "ORDER BY prize_amount_rub DESC LIMIT 5",
        (cutoff,),
    )).fetchall()

    # Score distribution
    score_dist = await (await db.execute(
        "SELECT "
        "SUM(CASE WHEN score >= 70 THEN 1 ELSE 0 END), "
        "SUM(CASE WHEN score >= 40 AND score < 70 THEN 1 ELSE 0 END), "
        "SUM(CASE WHEN score >= 25 AND score < 40 THEN 1 ELSE 0 END), "
        "SUM(CASE WHEN score < 25 THEN 1 ELSE 0 END) "
        "FROM giveaways WHERE found_at > ?",
        (cutoff,),
    )).fetchone()

    # Total stats
    total = await (await db.execute(
        "SELECT COUNT(*), AVG(prize_amount_rub), SUM(prize_amount_rub), AVG(score) "
        "FROM giveaways WHERE found_at > ?",
        (cutoff,),
    )).fetchone()

    return {
        "days": days,
        "daily": [dict(zip(["day", "count", "avg_prize", "total_prize"], r)) for r in daily],
        "types": {r[0] or "unknown": r[1] for r in types},
        "top_channels": [dict(zip(["title", "username", "count", "avg_score", "max_prize"], r)) for r in top_channels],
        "top_prizes": [dict(zip(["title", "prize_text", "prize_rub", "username", "msg_id"], r)) for r in top_prizes],
        "score_dist": {
            "high": score_dist[0] or 0,
            "medium": score_dist[1] or 0,
            "low": score_dist[2] or 0,
            "below": score_dist[3] or 0,
        },
        "total_count": total[0] or 0,
        "avg_prize": total[1] or 0,
        "total_prize": total[2] or 0,
        "avg_score": total[3] or 0,
    }


async def get_channel_analytics(channel_id):
    """Get detailed analytics for a channel."""
    db = await get_db()
    total = await (await db.execute(
        "SELECT COUNT(*) FROM giveaways WHERE channel_id = ?", (channel_id,)
    )).fetchone()
    active = await (await db.execute(
        "SELECT COUNT(*) FROM giveaways WHERE channel_id = ? AND is_ended = 0", (channel_id,)
    )).fetchone()
    avg_score = await (await db.execute(
        "SELECT AVG(score) FROM giveaways WHERE channel_id = ? AND score > 0", (channel_id,)
    )).fetchone()
    avg_prize = await (await db.execute(
        "SELECT AVG(prize_amount_rub) FROM giveaways WHERE channel_id = ? AND prize_amount_rub > 0",
        (channel_id,),
    )).fetchone()
    max_prize = await (await db.execute(
        "SELECT MAX(prize_amount_rub) FROM giveaways WHERE channel_id = ?", (channel_id,)
    )).fetchone()
    total_prize = await (await db.execute(
        "SELECT SUM(prize_amount_rub) FROM giveaways WHERE channel_id = ? AND prize_amount_rub > 0",
        (channel_id,),
    )).fetchone()
    by_type = await db.execute(
        "SELECT type, COUNT(*) FROM giveaways WHERE channel_id = ? GROUP BY type", (channel_id,)
    )
    type_counts = {r[0] or "unknown": r[1] for r in await by_type.fetchall()}
    # Last 5 giveaways
    recent = await (await db.execute(
        "SELECT prize_text, prize_amount_rub, score, found_at, is_ended "
        "FROM giveaways WHERE channel_id = ? ORDER BY found_at DESC LIMIT 5",
        (channel_id,),
    )).fetchall()
    recent_list = [dict(r) for r in recent]
    # Participation stats
    participated = await (await db.execute(
        "SELECT COUNT(*) FROM participation p JOIN giveaways g ON p.giveaway_id = g.id "
        "WHERE g.channel_id = ?", (channel_id,)
    )).fetchone()
    return {
        "total_giveaways": total[0] or 0,
        "active_giveaways": active[0] or 0,
        "avg_score": avg_score[0] or 0,
        "avg_prize_rub": avg_prize[0] or 0,
        "max_prize_rub": max_prize[0] or 0,
        "total_prize_rub": total_prize[0] or 0,
        "type_counts": type_counts,
        "recent": recent_list,
        "participated": participated[0] or 0,
    }


async def toggle_whitelist(channel_id):
    db = await get_db()
    cur = await db.execute("SELECT is_whitelisted FROM channels WHERE channel_id = ?", (channel_id,))
    row = await cur.fetchone()
    if not row:
        return 0
    new_val = 0 if row[0] else 1
    await db.execute("UPDATE channels SET is_whitelisted = ? WHERE channel_id = ?", (new_val, channel_id))
    await db.commit()
    return new_val


async def toggle_blacklist(channel_id):
    db = await get_db()
    cur = await db.execute("SELECT is_blacklisted FROM channels WHERE channel_id = ?", (channel_id,))
    row = await cur.fetchone()
    if not row:
        return 0
    new_val = 0 if row[0] else 1
    await db.execute("UPDATE channels SET is_blacklisted = ? WHERE channel_id = ?", (new_val, channel_id))
    await db.commit()
    return new_val


async def get_whitelisted():
    db = await get_db()
    cur = await db.execute("SELECT * FROM channels WHERE is_whitelisted = 1")
    return [dict(r) for r in await cur.fetchall()]


async def get_blacklisted():
    db = await get_db()
    cur = await db.execute("SELECT * FROM channels WHERE is_blacklisted = 1")
    return [dict(r) for r in await cur.fetchall()]


async def update_channel_reputation(channel_id, signal):
    db = await get_db()
    if signal == "valid":
        await db.execute(
            "UPDATE channels SET valid_giveaways = valid_giveaways + 1 WHERE channel_id = ?",
            (channel_id,),
        )
    elif signal == "spam":
        await db.execute(
            "UPDATE channels SET spam_posts = spam_posts + 1 WHERE channel_id = ?",
            (channel_id,),
        )
    await db.execute("""
        UPDATE channels SET reputation_score =
            CASE WHEN (valid_giveaways + spam_posts) > 0
                THEN (valid_giveaways * 100.0 / (valid_giveaways + spam_posts))
                ELSE 50.0
            END
        WHERE channel_id = ?
    """, (channel_id,))
    await db.commit()

    import config
    cur = await db.execute(
        "SELECT spam_posts, reputation_score FROM channels WHERE channel_id = ?", (channel_id,)
    )
    row = await cur.fetchone()
    if row and row[0] >= config.AUTO_MUTE_SPAM_THRESHOLD and row[1] < config.AUTO_MUTE_REPUTATION_BELOW:
        if not await is_muted(channel_id):
            await mute_channel(channel_id, title="(auto-muted)", reason="low reputation")


async def save_giveaway_result(channel_id, message_id, winners_count=0, prize_description=""):
    db = await get_db()
    await db.execute(
        "INSERT INTO giveaway_results (channel_id, message_id, winners_count, prize_description, ended_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (channel_id, message_id, winners_count, prize_description, time.time()),
    )
    await mark_giveaway_ended(channel_id, message_id, winners_count)


async def get_setting(key, default=None):
    db = await get_db()
    cur = await db.execute("SELECT value FROM settings WHERE key = ?", (key,))
    row = await cur.fetchone()
    return row[0] if row else default


async def save_setting(key, value):
    db = await get_db()
    await db.execute(
        "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
        (key, str(value), time.time()),
    )
    await db.commit()


async def get_all_settings():
    db = await get_db()
    cur = await db.execute("SELECT * FROM settings")
    return {r[0]: r[1] for r in await cur.fetchall()}


async def save_rate(pair, rate):
    db = await get_db()
    await db.execute(
        "INSERT OR REPLACE INTO exchange_rates (pair, rate, updated_at) VALUES (?, ?, ?)",
        (pair, rate, time.time()),
    )
    await db.commit()


async def load_rates():
    db = await get_db()
    cur = await db.execute("SELECT pair, rate FROM exchange_rates")
    return {r[0]: r[1] for r in await cur.fetchall()}


# --- Reminders ---

async def get_giveaways_for_reminder(hours_before, min_prize_rub):
    """Get active giveaways ending within hours_before that haven't been reminded yet."""
    db = await get_db()
    now = time.time()
    cutoff = now + hours_before * 3600
    cur = await db.execute(
        "SELECT g.*, c.username as ch_username "
        "FROM giveaways g LEFT JOIN channels c ON g.channel_id = c.channel_id "
        "WHERE g.is_ended = 0 AND g.end_date IS NOT NULL "
        "AND g.end_date > ? AND g.end_date < ? "
        "AND g.prize_amount_rub >= ? "
        "AND g.reminded_at IS NULL "
        "ORDER BY g.prize_amount_rub DESC",
        (now, cutoff, min_prize_rub),
    )
    return [dict(r) for r in await cur.fetchall()]


async def mark_reminded(giveaway_ids):
    if not giveaway_ids:
        return
    db = await get_db()
    now = time.time()
    placeholders = ",".join("?" for _ in giveaway_ids)
    await db.execute(
        f"UPDATE giveaways SET reminded_at = ? WHERE id IN ({placeholders})",
        [now] + list(giveaway_ids),
    )
    await db.commit()


# --- Participation ---

async def mark_participating(giveaway_id, channel_id, message_id):
    db = await get_db()
    try:
        await db.execute(
            "INSERT OR IGNORE INTO participation (giveaway_id, channel_id, message_id, participated_at) "
            "VALUES (?, ?, ?, ?)",
            (giveaway_id, channel_id, message_id, time.time()),
        )
        await db.commit()
        return True
    except Exception:
        return False


async def unmark_participating(giveaway_id):
    db = await get_db()
    await db.execute("DELETE FROM participation WHERE giveaway_id = ?", (giveaway_id,))
    await db.commit()


async def get_participating():
    db = await get_db()
    cur = await db.execute(
        "SELECT p.*, g.prize_text, g.prize_amount_rub, g.end_date, "
        "g.channel_title, g.channel_username, g.url, g.message_id, g.type, g.is_ended "
        "FROM participation p JOIN giveaways g ON p.giveaway_id = g.id "
        "ORDER BY p.participated_at DESC"
    )
    return [dict(r) for r in await cur.fetchall()]


async def get_participating_ended():
    """Get participated giveaways that have ended but user hasn't checked results."""
    db = await get_db()
    cur = await db.execute(
        "SELECT p.*, g.prize_text, g.prize_amount_rub, g.channel_title, "
        "g.channel_username, g.url, g.message_id "
        "FROM participation p JOIN giveaways g ON p.giveaway_id = g.id "
        "WHERE g.is_ended = 1 "
        "ORDER BY g.end_date DESC"
    )
    return [dict(r) for r in await cur.fetchall()]


# --- Dead channels ---

async def get_dead_channels(days_inactive=30):
    """Get channels that haven't had any messages scanned in a long time."""
    db = await get_db()
    cutoff = time.time() - days_inactive * 86400
    cur = await db.execute(
        "SELECT c.* FROM channels c "
        "WHERE c.is_joined = 1 AND c.is_whitelisted = 0 AND c.is_blacklisted = 0 "
        "AND c.last_scanned_at > 0 AND c.last_scanned_at < ? "
        "AND c.channel_id NOT IN (SELECT channel_id FROM muted_channels) "
        "ORDER BY c.last_scanned_at ASC",
        (cutoff,),
    )
    return [dict(r) for r in await cur.fetchall()]


# --- Daily stats ---

async def get_daily_stats():
    """Get stats for the last 24 hours."""
    db = await get_db()
    now = time.time()
    cutoff = now - 86400

    count = await (await db.execute(
        "SELECT COUNT(*) FROM giveaways WHERE found_at > ?", (cutoff,)
    )).fetchone()

    total_prize = await (await db.execute(
        "SELECT SUM(prize_amount_rub) FROM giveaways WHERE found_at > ? AND prize_amount_rub > 0",
        (cutoff,),
    )).fetchone()

    top = await db.execute(
        "SELECT prize_text, prize_amount_rub, channel_title FROM giveaways "
        "WHERE found_at > ? ORDER BY prize_amount_rub DESC LIMIT 5",
        (cutoff,),
    )
    top_list = [dict(r) for r in await top.fetchall()]

    new_channels = await (await db.execute(
        "SELECT COUNT(*) FROM channels WHERE discovered_at > ?", (cutoff,)
    )).fetchone()

    by_type = await db.execute(
        "SELECT type, COUNT(*) FROM giveaways WHERE found_at > ? GROUP BY type",
        (cutoff,),
    )
    type_counts = {r[0] or "unknown": r[1] for r in await by_type.fetchall()}

    return {
        "count": count[0],
        "total_prize_rub": total_prize[0] or 0,
        "top_prizes": top_list,
        "new_channels": new_channels[0],
        "type_counts": type_counts,
    }


async def count_channel_giveaways(channel_id, hours=1):
    """Count giveaways from a channel in the last N hours."""
    db = await get_db()
    cutoff = time.time() - hours * 3600
    row = await (await db.execute(
        "SELECT COUNT(*) FROM giveaways WHERE channel_id = ? AND found_at > ?",
        (channel_id, cutoff),
    )).fetchone()
    return row[0] if row else 0


# --- Banned bots (dynamic via DB) ---

async def add_banned_bot(username, reason=""):
    """Add bot to banned list. Returns True if added (was not present)."""
    db = await get_db()
    uname = (username or "").lstrip("@").lower()
    if not uname:
        return False
    cur = await db.execute(
        "INSERT OR IGNORE INTO banned_bots (username, added_at, reason) VALUES (?, ?, ?)",
        (uname, time.time(), reason or ""),
    )
    await db.commit()
    return cur.rowcount > 0


async def remove_banned_bot(username):
    """Remove bot from banned list. Returns True if removed."""
    db = await get_db()
    uname = (username or "").lstrip("@").lower()
    cur = await db.execute("DELETE FROM banned_bots WHERE username = ?", (uname,))
    await db.commit()
    return cur.rowcount > 0


async def list_banned_bots():
    """Return list of dicts: [{username, added_at, reason}, ...]"""
    db = await get_db()
    cur = await db.execute(
        "SELECT username, added_at, reason FROM banned_bots ORDER BY added_at DESC"
    )
    return [dict(r) for r in await cur.fetchall()]


async def get_banned_bots_set():
    """Return a lowercase set of banned bot usernames (DB only, no env)."""
    db = await get_db()
    cur = await db.execute("SELECT username FROM banned_bots")
    return {row[0] for row in await cur.fetchall()}


async def get_giveaway_by_id(row_id):
    """Get giveaway by primary key id."""
    db = await get_db()
    cur = await db.execute("SELECT * FROM giveaways WHERE id = ?", (row_id,))
    row = await cur.fetchone()
    return dict(row) if row else None
