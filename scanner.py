"""Retroactive channel scanning — incremental with error recovery"""

import asyncio
import logging
import time

import config
import database
import monitor

log = logging.getLogger("scanner")

MAX_CONSECUTIVE_ERRORS = 5
ERROR_BACKOFF_BASE = 300

# Adaptive concurrency: reduce on FloodWait, restore when calm
_flood_count = 0
_last_flood_time = 0


async def scan_channel(client, channel_info):
    channel_id = channel_info["channel_id"]
    title = channel_info.get("title", f"Channel {channel_id}")

    try:
        username = channel_info.get("username", "") or ""
        entity_ref = username if username else channel_id
        entity = await client.get_entity(entity_ref)
    except Exception as e:
        err_str = str(e)[:200]
        log.debug(f"Cannot get entity for {title}: {err_str}")
        await database.update_scan_time(channel_id)
        await database.update_channel_error(channel_id, err_str)
        return

    now = time.time()
    fresh_limit = now - (config.FRESH_HOURS * 3600)

    last_message_id = channel_info.get("last_message_id", 0)
    error_count = channel_info.get("error_count", 0) or 0

    if error_count >= MAX_CONSECUTIVE_ERRORS:
        log.debug(f"Skipping {title}: too many errors ({error_count})")
        await database.update_scan_time(channel_id)
        return

    count = 0
    new_last_id = last_message_id
    has_error = False

    try:
        async for msg in client.iter_messages(entity, limit=config.MESSAGES_PER_CHANNEL, min_id=last_message_id):
            msg_time = msg.date.timestamp() if msg.date else 0
            if msg_time < fresh_limit and last_message_id == 0:
                break

            await monitor.process_message(msg, channel_info=channel_info, source="retro_scan")
            count += 1

            if msg.id > new_last_id:
                new_last_id = msg.id

    except Exception as e:
        err_str = str(e)[:200]
        log.warning(f"Scan error for {title}: {err_str}")
        await database.update_channel_error(channel_id, err_str)
        has_error = True

    if not has_error and error_count > 0:
        db = await database.get_db()
        await db.execute(
            "UPDATE channels SET error_count = 0, last_error = NULL WHERE channel_id = ?",
            (channel_id,),
        )
        await db.commit()

    await database.update_scan_time(channel_id, last_message_id=new_last_id)
    log.info(f"Scanned {title}: {count} new messages (last_id={new_last_id})")


def _adaptive_concurrency():
    """Reduce concurrency after FloodWait, restore after 10 min of calm."""
    global _flood_count
    base = config.SCAN_CONCURRENCY
    now = time.time()
    # Restore after 10 min without floods
    if _flood_count > 0 and now - _last_flood_time > 600:
        _flood_count = max(0, _flood_count - 1)
    effective = max(1, base - _flood_count)
    return effective


def _register_flood():
    global _flood_count, _last_flood_time
    _flood_count = min(_flood_count + 2, 10)
    _last_flood_time = time.time()


async def scan_loop(client):
    interval = config.SCAN_INTERVAL_MIN * 60
    log.info(f"Retroactive scanner started (interval: {config.SCAN_INTERVAL_MIN} min, base concurrency: {config.SCAN_CONCURRENCY})")

    while True:
        try:
            import main as main_module
            if main_module.is_paused():
                await asyncio.sleep(30)
                continue

            concurrency = _adaptive_concurrency()
            channels = await database.get_channels_to_scan(limit=config.MAX_CHANNELS_PER_SCAN)
            if channels:
                log.info(f"Starting retro scan of {len(channels)} channels (concurrency={concurrency})...")
                sem = asyncio.Semaphore(concurrency)

                async def _scan(ch):
                    async with sem:
                        try:
                            await scan_channel(client, ch)
                        except Exception as e:
                            err_str = str(e)
                            if "flood" in err_str.lower() or "420" in err_str:
                                _register_flood()
                                import re
                                wait_match = re.search(r"(\d+)", err_str)
                                wait_sec = int(wait_match.group(1)) if wait_match else 30
                                log.warning(f"FloodWait {wait_sec}s — reducing concurrency to {_adaptive_concurrency()}")
                                await asyncio.sleep(min(wait_sec, 60))
                            else:
                                log.error(f"Scan task error for {ch.get('title', '?')}: {e}")
                        await asyncio.sleep(0.5)

                await asyncio.gather(*[_scan(ch) for ch in channels])
                log.info(f"Retro scan complete (concurrency was {concurrency})")
            else:
                log.info("No channels to scan")
        except Exception as e:
            log.error(f"Scan loop error: {e}")

        await asyncio.sleep(interval)
