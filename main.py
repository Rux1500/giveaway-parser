"""
Telegram Giveaway Parser — Candy Edition
Real-time + retroactive + global search. Score-based filtering.
Premium optional (global search auto-enabled with Premium).

Usage: python main.py
"""

import asyncio
import logging
import signal
import sys
import time

from telethon import TelegramClient, events
from telethon.tl.functions.contacts import SearchRequest
from telethon.tl.types import Channel
from telethon.errors import SessionPasswordNeededError, FloodWaitError

import config
import database
import monitor
import scanner
import notifier
import rates
import batcher
import reminder

# ── Health metrics ──
_health = {
    "start_time": 0,
    "giveaways_found": 0,
    "errors": 0,
    "last_error": "",
    "last_scan_at": 0,
    "scans_total": 0,
}


def health_stats():
    return dict(_health)

logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("main")

running = True
paused = False
client = None
started_at = time.time()

_scan_requested = asyncio.Event()
_discover_requested = asyncio.Event()
_pause_requested = asyncio.Event()


def request_scan():
    _scan_requested.set()


def request_discover():
    _discover_requested.set()


def is_paused():
    return paused


def set_paused(value):
    global paused
    paused = value
    if value:
        _pause_requested.set()
    else:
        _pause_requested.clear()


async def bot_send_message(chat_id, text, **kwargs):
    """Send message via bot — used by reminder module."""
    if notifier.bot:
        try:
            await notifier.bot.send_message(chat_id, text, **kwargs)
        except Exception as e:
            log.error(f"bot_send_message error: {e}")


_stop_event: "asyncio.Event | None" = None


def signal_handler(sig, frame):
    """Legacy sync handler — kept for compatibility.  Production path uses
    loop.add_signal_handler (see main()) which also sets _stop_event.
    """
    global running
    log.info("Shutdown requested...")
    running = False
    if _stop_event is not None:
        try:
            _stop_event.set()
        except Exception:
            pass


async def ensure_connected():
    """Check if client is connected, reconnect if needed."""
    global client
    if client and client.is_connected():
        return True
    log.warning("Client disconnected — reconnecting...")
    try:
        await client.connect()
        if client.is_connected():
            await client.catch_up()
            await client.set_receive_updates(True)
            log.info("Reconnected successfully (updates enabled)")
            return True
    except Exception as e:
        log.error(f"Reconnect failed: {e}")
    return False


async def health_check_loop():
    """Periodic connection health check — reconnects if disconnected."""
    while True:
        await asyncio.sleep(120)  # check every 2 minutes
        if not running:
            return
        try:
            if client and not client.is_connected():
                log.warning("Health check: client disconnected — reconnecting...")
                await client.connect()
                if client.is_connected():
                    await client.catch_up()
                    await client.set_receive_updates(True)
                    log.info("Health check: reconnected OK (updates enabled)")
                else:
                    log.error("Health check: reconnect FAILED")
        except Exception as e:
            log.error(f"Health check error: {e}")


async def connect_client():
    global client
    proxy = config.get_telethon_proxy()
    client_kwargs = dict(
        session="sessions/giveaway_parser",
        api_id=config.API_ID,
        api_hash=config.API_HASH,
        request_retries=3,
        connection_retries=5,
        retry_delay=5,
    )
    if proxy:
        client_kwargs["proxy"] = proxy
    client = TelegramClient(**client_kwargs)

    log.info("Connecting to Telegram...")
    await client.connect()

    if not await client.is_user_authorized():
        if config.PHONE:
            log.info(f"Sending code to {config.PHONE}...")
            await client.send_code_request(config.PHONE)
            code = input("Enter the code you received: ")
            try:
                await client.sign_in(config.PHONE, code)
            except SessionPasswordNeededError:
                password = input("Enter 2FA password: ")
                await client.sign_in(password=password)
        else:
            log.error("Not authorized! Set PHONE or copy a session file.")
            sys.exit(1)

    me = await client.get_me()
    has_premium = bool(me.premium)

    # Enable real-time update stream — critical for event handlers
    await client.catch_up()
    await client.set_receive_updates(True)

    log.info(f"Connected as: {me.first_name} ({me.id}) Premium={'YES' if has_premium else 'NO'}")
    return client, has_premium


async def discover_and_join_channels():
    joined = 0
    seen_ids = set()

    # Ensure connected before searching
    if not await ensure_connected():
        log.error("Cannot search — client disconnected")
        return 0

    for keyword in config.SEARCH_KEYWORDS:
        log.info(f"Searching channels: {keyword}")
        try:
            result = await client(SearchRequest(q=keyword, limit=config.MAX_CHANNELS_PER_SCAN))
        except FloodWaitError as e:
            log.warning(f"FloodWait {e.seconds}s")
            await asyncio.sleep(e.seconds)
            continue
        except RuntimeError as e:
            if "disconnected" in str(e).lower():
                log.warning(f"Search disconnected: {e}")
                if not await ensure_connected():
                    break
                continue
            log.error(f"Search error: {e}")
            continue
        except (ConnectionError, OSError) as e:
            log.warning(f"Search connection error: {e}")
            if not await ensure_connected():
                break
            continue
        except Exception as e:
            log.error(f"Search error: {e}")
            continue

        for chat in result.chats:
            if not isinstance(chat, Channel):
                continue
            if chat.username and chat.username in config.BANNED_BOTS:
                continue
            if chat.participants_count and chat.participants_count < config.MIN_CHANNEL_SUBS:
                continue
            if chat.id in seen_ids:
                continue
            seen_ids.add(chat.id)

            await database.save_channel(chat.id, chat.username or "", chat.title or "", chat.participants_count or 0)

            if config.AUTO_JOIN_CHANNELS:
                db_ch = await database.get_channel(chat.id)
                if db_ch and db_ch.get("is_joined"):
                    continue
                try:
                    from telethon.tl.functions.channels import JoinChannelRequest
                    await client(JoinChannelRequest(chat))
                    await database.set_channel_joined(chat.id, True)
                    joined += 1
                    log.info(f"  Joined: {chat.title} (@{chat.username or 'n/a'}) — {chat.participants_count} subs")
                except Exception as e:
                    err_str = str(e)
                    if "already" in err_str.lower() or "CHANNEL_PRIVATE" in err_str:
                        await database.set_channel_joined(chat.id, True)
                    else:
                        log.debug(f"  Can't join {chat.title}: {e}")

        await asyncio.sleep(1)

    log.info(f"Discovery done: {len(seen_ids)} channels found, {joined} newly joined")
    return joined


async def auto_join_missed_channels():
    channels = await database.get_channels_not_joined()
    if not channels:
        return

    if not await ensure_connected():
        log.error("Cannot auto-join — client disconnected")
        return

    log.info(f"Auto-joining {len(channels)} missed channels...")
    joined = 0
    for ch in channels:
        try:
            if not ch.get("username"):
                continue
            from telethon.tl.functions.channels import JoinChannelRequest
            entity = await client.get_entity(ch["username"])
            await client(JoinChannelRequest(entity))
            await database.set_channel_joined(ch["channel_id"], True)
            joined += 1
            log.info(f"  Joined: {ch.get('title', ch['username'])}")
            await asyncio.sleep(1)
        except Exception as e:
            log.debug(f"  Can't join {ch.get('username', '?')}: {e}")
    log.info(f"Auto-join done: {joined}/{len(channels)}")


async def discover_loop():
    interval = config.SCAN_INTERVAL_MIN * 60
    while True:
        try:
            await asyncio.wait_for(_discover_requested.wait(), timeout=interval)
            _discover_requested.clear()
        except asyncio.TimeoutError:
            pass

        try:
            count = await discover_and_join_channels()
            log.info(f"Periodic discovery: {count} channels")
        except Exception as e:
            log.error(f"Discovery loop error: {e}")


async def scan_on_demand(client_ref):
    while True:
        await _scan_requested.wait()
        _scan_requested.clear()
        try:
            channels = await database.get_channels_to_scan()
            if channels:
                log.info(f"Manual scan: checking {len(channels)} channels...")
                sem = asyncio.Semaphore(config.SCAN_CONCURRENCY)

                async def _scan(ch):
                    async with sem:
                        await scanner.scan_channel(client_ref, ch)
                        await asyncio.sleep(0.5)

                await asyncio.gather(*[_scan(ch) for ch in channels])
                log.info("Manual scan complete")
        except Exception as e:
            log.error(f"Manual scan error: {e}")


def get_uptime():
    diff = time.time() - started_at
    if diff < 60:
        return f"{int(diff)}с"
    if diff < 3600:
        return f"{int(diff / 60)}мин"
    if diff < 86400:
        return f"{int(diff / 3600)}ч {int((diff % 3600) / 60)}мин"
    return f"{int(diff / 86400)}д {int((diff % 86400) / 3600)}ч"


async def self_test():
    errors = []
    if not config.API_ID or not config.API_HASH:
        errors.append("API_ID/API_HASH not set")
    if not config.BOT_TOKEN:
        errors.append("BOT_TOKEN not set")
    if not config.ADMIN_ID:
        errors.append("ADMIN_ID not set")
    return errors


async def expired_giveaways_loop():
    """Periodically mark giveaways past their end_date as ended."""
    while True:
        await asyncio.sleep(600)  # every 10 minutes
        if not running:
            return
        try:
            count = await database.mark_expired_giveaways()
            if count:
                log.info(f"Marked {count} expired giveaways as ended")
        except Exception as e:
            log.error(f"Expired giveaways check error: {e}")


async def auto_cleanup_loop():
    """Daily cleanup of old ended giveaways."""
    while True:
        await asyncio.sleep(86400)  # once per day
        if not running:
            return
        try:
            deleted = await database.cleanup_old_giveaways(max_age_days=config.MAX_GIVEAWAY_AGE_DAYS)
            if deleted:
                log.info(f"Auto-cleanup: removed {deleted} old giveaways")
        except Exception as e:
            log.error(f"Auto-cleanup error: {e}")


async def business_health_loop():
    """Alert admin if no giveaways found in 6 hours during active hours."""
    while True:
        await asyncio.sleep(3600)  # check every hour
        if not running or paused:
            return
        try:
            from datetime import datetime
            hour = datetime.now().hour
            if 8 <= hour <= 23:
                stats = await database.get_stats()
                if stats["today"] == 0:
                    await bot_send_message(
                        config.ADMIN_ID,
                        "⚠️ <b>Алерт:</b> 0 розыгрышей найдено за последние 24ч.\n"
                        "Проверьте /status — возможно парсер не работает.",
                    )
                    log.warning("Business health alert: 0 giveaways in 24h")
        except Exception as e:
            log.error(f"Business health check error: {e}")


async def refresh_subscriber_counts():
    """Periodically update subscriber counts for joined channels."""
    while True:
        await asyncio.sleep(43200)  # every 12 hours
        if not running:
            return
        try:
            db = await database.get_db()
            cur = await db.execute(
                "SELECT channel_id, username, title FROM channels WHERE is_joined = 1 LIMIT 50"
            )
            rows = [dict(r) for r in await cur.fetchall()]
            updated = 0
            for ch in rows:
                try:
                    entity = await client.get_entity(ch["channel_id"])
                    subs = getattr(entity, "participants_count", 0) or 0
                    if subs > 0:
                        await db.execute(
                            "UPDATE channels SET subscriber_count = ? WHERE channel_id = ?",
                            (subs, ch["channel_id"]),
                        )
                        updated += 1
                    await asyncio.sleep(1)
                except Exception:
                    pass
            if updated:
                await db.commit()
                log.info(f"Refreshed subscriber counts for {updated} channels")
        except Exception as e:
            log.error(f"Subscriber refresh error: {e}")


async def main():
    global _stop_event
    _stop_event = asyncio.Event()

    # Install asyncio-aware signal handlers so SIGTERM actually wakes the
    # event loop (sync signal.signal() only runs between syscalls and gets
    # blocked when asyncio.gather is waiting on long-lived tasks).
    loop = asyncio.get_running_loop()

    def _request_stop():
        global running
        log.info("Shutdown requested (signal)...")
        running = False
        _stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _request_stop)
        except NotImplementedError:
            # Windows fallback (not used in production).
            signal.signal(sig, signal_handler)

    errors = await self_test()
    if errors:
        for e in errors:
            log.error(f"Config error: {e}")
        return

    await database.init_db()
    await rates.load_cached_rates()
    _health["start_time"] = time.time()

    client_ref, has_premium = await connect_client()

    log.info(f"Keywords: {', '.join(config.SEARCH_KEYWORDS)}")
    log.info(f"Min prize: {config.MIN_PRIZE_RUB}₽ | Score threshold: {config.SCORE_THRESHOLD}")
    log.info(f"Min subs: {config.MIN_CHANNEL_SUBS} | Banned: {', '.join(config.BANNED_BOTS)}")
    log.info(f"Auto-join: {'ON' if config.AUTO_JOIN_CHANNELS else 'OFF'} | Concurrency: {config.SCAN_CONCURRENCY}")
    if has_premium:
        log.info(f"Premium: YES — Posts search enabled (every {config.GLOBAL_SEARCH_INTERVAL_MIN} min)")
    else:
        log.info("Premium: NO — real-time monitoring only")

    await discover_and_join_channels()

    # Don't await — run in background so monitoring starts immediately
    if config.AUTO_JOIN_CHANNELS:
        asyncio.create_task(auto_join_missed_channels())

    notif_batcher = batcher.NotificationBatcher()

    monitor.set_batcher(notif_batcher)
    monitor.set_client(client_ref)
    notifier.set_main_ref(sys.modules[__name__])
    reminder.set_send_func(bot_send_message)

    client_ref.add_event_handler(
        monitor.on_new_message,
        events.NewMessage(incoming=True),
    )
    log.info("Real-time monitoring started!")

    import search

    log.info("=" * 50)
    log.info("All systems running. Listening for giveaways...")
    log.info("=" * 50)

    async def _safe(coro, name):
        try:
            await coro
        except asyncio.CancelledError:
            pass
        except Exception as e:
            log.error(f"{name} crashed: {e}")

    background_tasks = [
        _safe(health_check_loop(), "health_check"),
        _safe(notifier.start_bot(), "notifier"),
        _safe(notif_batcher.run(notifier.send_from_batcher), "batcher"),
        _safe(scanner.scan_loop(client_ref), "scanner"),
        _safe(rates.rates_refresh_loop(), "rates"),
        _safe(expired_giveaways_loop(), "expired_check"),
        _safe(auto_cleanup_loop(), "auto_cleanup"),
        _safe(business_health_loop(), "business_health"),
        _safe(refresh_subscriber_counts(), "subs_refresh"),
        _safe(discover_loop(), "discovery"),
        _safe(scan_on_demand(client_ref), "scan_on_demand"),
        _safe(reminder.reminder_loop(), "reminders"),
        _safe(reminder.daily_digest_loop(), "daily_digest"),
        _safe(client_ref.run_until_disconnected(), "telethon"),
    ]
    if has_premium:
        background_tasks.append(_safe(search.global_search_loop(client_ref), "global_search"))

    # Run everything concurrently, but unblock on SIGTERM via _stop_event.
    gather_task = asyncio.gather(*background_tasks, return_exceptions=True)
    stop_task = asyncio.ensure_future(_stop_event.wait())

    try:
        await asyncio.wait(
            [gather_task, stop_task],
            return_when=asyncio.FIRST_COMPLETED,
        )
    except asyncio.CancelledError:
        pass

    log.info("Shutting down...")

    # Cancel background tasks and give them a bounded window to clean up.
    if not gather_task.done():
        gather_task.cancel()
        try:
            await asyncio.wait_for(gather_task, timeout=8)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass
        except Exception as e:
            log.debug(f"Background tasks shutdown: {type(e).__name__}: {e}")

    if not stop_task.done():
        stop_task.cancel()

    try:
        await asyncio.wait_for(client_ref.disconnect(), timeout=5)
    except Exception:
        pass
    try:
        await asyncio.wait_for(database.close_db(), timeout=5)
    except Exception:
        pass
    log.info("Shutdown complete.")


if __name__ == "__main__":
    asyncio.run(main())
