"""Premium "Posts" search — uses channels.searchPosts (the same endpoint behind
the new Telegram "Posts" tab) to find giveaway posts in public channels.
Requires Telegram Premium."""

import asyncio
import json
import logging
import os
import time

from telethon.tl.functions.channels import SearchPostsRequest
from telethon.tl.types import InputPeerEmpty
from telethon.errors import FloodWaitError, ChatWriteForbiddenError

import config
import database
import monitor

log = logging.getLogger("search")

_last_search_times = {}
MIN_SEARCH_INTERVAL = 120

# Persistent FloodWait / pacing state. Survives restarts so we never hit the
# same FloodWait twice. File contains JSON with keys:
#   next_allowed_at  — unix ts; do not call SearchPosts before this
#   fw_count_24h     — list of unix ts of FloodWaits in last 24h (for backoff)
_STATE_PATH = "/opt/giveaway-parser/.search_state.json"


def _load_state():
    try:
        with open(_STATE_PATH) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"next_allowed_at": 0, "fw_count_24h": []}


def _save_state(state):
    try:
        tmp = _STATE_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(state, f)
        os.replace(tmp, _STATE_PATH)
    except OSError as e:
        log.warning(f"Could not save search state: {e}")


def _record_floodwait(seconds):
    """Persist FloodWait so subsequent calls (and restarts) wait it out."""
    state = _load_state()
    now = time.time()
    state["next_allowed_at"] = now + seconds + 60  # +60s safety margin
    # Keep only FWs from last 24h
    state["fw_count_24h"] = [t for t in state.get("fw_count_24h", []) if t > now - 86400]
    state["fw_count_24h"].append(now)
    _save_state(state)


def _seconds_until_allowed():
    state = _load_state()
    return max(0, state.get("next_allowed_at", 0) - time.time())


def _adaptive_interval(base_interval):
    """If we've had ≥2 FloodWaits in last 24h, double the interval."""
    state = _load_state()
    now = time.time()
    recent = [t for t in state.get("fw_count_24h", []) if t > now - 86400]
    if len(recent) >= 2:
        return base_interval * 2
    return base_interval


async def global_search(client, keywords, limit_per_query=None):
    """Run SearchGlobalRequest for each keyword, paginated until we either:
      - exhaust results,
      - reach messages older than GLOBAL_SEARCH_MAX_AGE_HOURS,
      - reach GLOBAL_SEARCH_MAX_PAGES,
      - hit FloodWait/disconnect.

    Returns list of (msg, channel_info_dict) tuples — channel_info is built from
    the chats returned in the same response, so the caller doesn't need to call
    msg.get_chat() (which fails: messages from SearchGlobal aren't bound to a client).
    """
    limit = limit_per_query or config.GLOBAL_SEARCH_LIMIT
    max_pages = getattr(config, "GLOBAL_SEARCH_MAX_PAGES", 5)
    max_age_seconds = getattr(config, "GLOBAL_SEARCH_MAX_AGE_HOURS", 24) * 3600

    results = []  # list of (msg, channel_info)
    seen_keys = set()
    chats_by_id = {}  # accumulate across pages/keywords
    cutoff_ts = time.time() - max_age_seconds

    for keyword in keywords:
        now = time.time()
        last_time = _last_search_times.get(keyword, 0)
        if now - last_time < MIN_SEARCH_INTERVAL:
            log.debug(f"Skipping '{keyword}' — too soon since last search")
            continue

        offset_rate = 0
        offset_peer = InputPeerEmpty()
        offset_id = 0
        keyword_added = 0
        pages_done = 0
        stop_keyword = False

        for page in range(max_pages):
            try:
                result = await client(SearchPostsRequest(
                    query=keyword,
                    offset_rate=offset_rate,
                    offset_peer=offset_peer,
                    offset_id=offset_id,
                    limit=limit,
                ))
            except FloodWaitError as e:
                # FloodWait is on the SearchPosts endpoint as a whole, not on
                # the keyword. Trying any other keyword in this cycle would just
                # hit the same wait. Persist it so restarts don't reset, then
                # abort the entire cycle.
                log.warning(
                    f"SearchPosts FloodWait {e.seconds}s ({e.seconds // 60} min) "
                    f"on '{keyword}' — persisting until "
                    f"{time.strftime('%H:%M:%S UTC', time.gmtime(time.time() + e.seconds))}, "
                    f"stopping all keywords this cycle."
                )
                _record_floodwait(e.seconds)
                return results  # bail out of global_search entirely
            except RuntimeError as e:
                if "disconnected" in str(e).lower():
                    log.warning("SearchPosts disconnected — will retry next cycle")
                    return results
                log.error(f"SearchPosts error: {e}")
                stop_keyword = True
                break
            except (ConnectionError, OSError):
                log.warning("SearchPosts connection error — will retry next cycle")
                return results
            except Exception as e:
                err_str = str(e)
                if "PREMIUM" in err_str.upper():
                    log.error("Premium required for SearchPosts — disabling")
                    return results
                log.error(f"SearchPosts error: {e}")
                stop_keyword = True
                break

            messages = getattr(result, "messages", [])
            if not messages:
                break

            # Collect chats from this page so we can build channel_info offline
            for ch in getattr(result, "chats", []) or []:
                if hasattr(ch, "id"):
                    chats_by_id[ch.id] = ch

            pages_done += 1
            page_added = 0
            oldest_ts_on_page = None
            last_msg = None

            for msg in messages:
                if not msg:
                    continue
                last_msg = msg

                msg_date = getattr(msg, "date", None)
                msg_ts = msg_date.timestamp() if msg_date else 0
                if oldest_ts_on_page is None or msg_ts < oldest_ts_on_page:
                    oldest_ts_on_page = msg_ts

                # Dedup by (channel_id, msg_id) since msg.id is per-channel
                peer = getattr(msg, "peer_id", None)
                ch_id = getattr(peer, "channel_id", 0) or getattr(peer, "chat_id", 0) or 0
                key = (ch_id, msg.id)
                if key in seen_keys:
                    continue
                seen_keys.add(key)

                chat = chats_by_id.get(ch_id)
                if not chat:
                    continue  # we cannot identify the channel — skip

                # Skip megagroups (chat groups) — Posts search returns regular
                # chat conversation from groups like DANLUDAN Gambling, KLP ЧАТ.
                if getattr(chat, "megagroup", False):
                    continue

                channel_info = {
                    "channel_id": chat.id,
                    "username": getattr(chat, "username", "") or "",
                    "title": getattr(chat, "title", "") or "",
                    "subscriber_count": getattr(chat, "participants_count", 0) or 0,
                }
                results.append((msg, channel_info))
                page_added += 1
                keyword_added += 1

            # Stop pagination if page reached older-than-cutoff or under-limit
            if oldest_ts_on_page and oldest_ts_on_page < cutoff_ts:
                log.debug(f"  '{keyword}' page {pages_done}: reached {max_age_seconds // 3600}h cutoff")
                break
            if len(messages) < limit:
                break

            # Prepare next page params
            next_rate = getattr(result, "next_rate", None)
            if not next_rate or not last_msg:
                break
            offset_rate = next_rate
            offset_id = last_msg.id
            try:
                offset_peer = await client.get_input_entity(last_msg.peer_id)
            except Exception:
                offset_peer = InputPeerEmpty()

            # Polite randomized gap between pages (3-5s) — more human-like
            # and reduces FloodWait risk vs fixed timing.
            await asyncio.sleep(3 + (time.time() % 2))

        _last_search_times[keyword] = now
        if not stop_keyword:
            log.info(f"Posts search '{keyword}': {keyword_added} new across {pages_done} page(s)")

        # Polite randomized gap between keywords (8-12s).
        await asyncio.sleep(8 + (time.time() % 4))

    return results


async def global_search_loop(client):
    try:
        me = await client.get_me()
        if not me.premium:
            log.info("No Telegram Premium — Posts search disabled")
            return
    except Exception as e:
        log.warning(f"Cannot check Premium status: {e}")
        return

    base_interval = config.GLOBAL_SEARCH_INTERVAL_MIN * 60
    log.info(f"Premium Posts search enabled (interval: {config.GLOBAL_SEARCH_INTERVAL_MIN} min)")

    # Honour persisted FloodWait from previous run — never blast the API at startup.
    fw_remaining = _seconds_until_allowed()
    if fw_remaining > 0:
        log.warning(
            f"Posts search in persisted FloodWait — sleeping "
            f"{int(fw_remaining)}s ({int(fw_remaining // 60)} min) before first cycle."
        )
        await asyncio.sleep(fw_remaining)

    while True:
        try:
            # Use the client we were given. Do NOT import main — when started via
            # `python main.py` the running module is `__main__`; importing `main`
            # creates a *second* module with client=None and breaks reconnect.
            if not client.is_connected():
                log.warning("Posts search: client disconnected — reconnecting...")
                try:
                    await client.connect()
                    if client.is_connected():
                        await client.catch_up()
                        await client.set_receive_updates(True)
                        log.info("Posts search: reconnected OK")
                    else:
                        log.error("Posts search: reconnect failed — retrying in 60s")
                        await asyncio.sleep(60)
                        continue
                except Exception as e:
                    log.error(f"Posts search: reconnect error: {e}")
                    await asyncio.sleep(60)
                    continue

            results = await global_search(client, config.SEARCH_KEYWORDS)
            if results:
                log.info(f"Posts search: processing {len(results)} messages...")
                err_count = 0
                hits = 0
                for msg, channel_info in results:
                    try:
                        await monitor.process_message(
                            msg, channel_info=channel_info, source="global_search"
                        )
                        hits += 1
                    except Exception as e:
                        err_count += 1
                        if err_count <= 5:
                            log.warning(f"global_search msg error: {type(e).__name__}: {e}")
                    await asyncio.sleep(0.05)
                log.info(
                    f"Posts search: processed {hits}/{len(results)} (errors={err_count})"
                )
        except Exception as e:
            log.error(f"Posts search loop error: {e}")

        # Adaptive interval: 2× if we've had ≥2 FloodWaits in last 24h.
        # Plus respect any FloodWait recorded inside this cycle.
        interval = _adaptive_interval(base_interval)
        fw_remaining = _seconds_until_allowed()
        sleep_s = max(interval, fw_remaining)
        if fw_remaining > 0:
            log.info(
                f"Posts search: next cycle in {int(sleep_s)}s "
                f"(FloodWait remaining: {int(fw_remaining)}s)"
            )
        await asyncio.sleep(sleep_s)
