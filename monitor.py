"""Real-time message monitor — handles NewMessage events"""

import asyncio
import logging

from telethon.tl.types import MessageMediaGiveaway, MessageMediaGiveawayResults
from telethon.tl.functions.channels import JoinChannelRequest

import config
import database
import analyzer

log = logging.getLogger("monitor")

_batcher = None
_client = None


async def _auto_join_giveaway_channels(msg, source_channel_id):
    """Auto-join channels listed in native giveaway to participate."""
    media = getattr(msg, "media", None)
    if not isinstance(media, MessageMediaGiveaway):
        return

    channel_ids = getattr(media, "channels", [])
    if not channel_ids or not _client:
        return

    joined = 0
    for ch_id in channel_ids:
        if ch_id == source_channel_id:
            continue
        try:
            db_ch = await database.get_channel(ch_id)
            if db_ch and db_ch.get("is_joined"):
                continue
            if db_ch and db_ch.get("is_blacklisted"):
                continue

            entity = await _client.get_entity(ch_id)
            await _client(JoinChannelRequest(entity))
            if db_ch:
                await database.set_channel_joined(ch_id, True)
            else:
                title = getattr(entity, "title", "") or ""
                username = getattr(entity, "username", "") or ""
                subs = getattr(entity, "participants_count", 0) or 0
                await database.save_channel(ch_id, username, title, subs)
                await database.set_channel_joined(ch_id, True)
            joined += 1
            await asyncio.sleep(1)
        except Exception as e:
            err_str = str(e)
            if "already" in err_str.lower() or "CHANNEL_PRIVATE" in err_str:
                if db_ch:
                    await database.set_channel_joined(ch_id, True)
            else:
                log.debug(f"Auto-join giveaway channel {ch_id}: {e}")

    if joined > 0:
        log.info(f"Auto-joined {joined} channels for giveaway participation")


def set_batcher(batcher):
    global _batcher
    _batcher = batcher


def set_client(client):
    global _client
    _client = client


async def process_message(msg, channel_info=None, source="realtime"):
    text = msg.text or ""
    media = getattr(msg, "media", None)

    if isinstance(media, MessageMediaGiveaway) and not text:
        parts = ["розыгрыш"]
        desc = getattr(media, "prize_description", None) or ""
        quantity = getattr(media, "quantity", 1) or 1
        months = getattr(media, "months", 0) or 0
        stars = getattr(media, "stars", 0) or 0
        if desc:
            parts.append(desc)
        if months:
            parts.append(f"{quantity} победителей {months} мес Premium")
        if stars:
            parts.append(f"{stars} Telegram Stars")
        text = " ".join(parts)

    if not text and not media:
        return

    if channel_info is None:
        try:
            chat = await msg.get_chat()
            # Skip megagroups (chat groups, e.g. DANLUDAN Gambling, KLP ЧАТ).
            # Real giveaways are posted in broadcast channels or by giveaway bots,
            # not in chat groups where we'd otherwise pick up regular conversation.
            if getattr(chat, "megagroup", False):
                return
            ch_info = {
                "channel_id": chat.id,
                "username": getattr(chat, "username", "") or "",
                "title": getattr(chat, "title", "") or "",
                "subscriber_count": getattr(chat, "participants_count", 0) or 0,
            }
            db_ch = await database.get_channel(chat.id)
            if db_ch:
                ch_info["is_whitelisted"] = db_ch.get("is_whitelisted", 0)
                ch_info["is_blacklisted"] = db_ch.get("is_blacklisted", 0)
                ch_info["reputation_score"] = db_ch.get("reputation_score", 50)
                ch_info["valid_giveaways"] = db_ch.get("valid_giveaways", 0)
                ch_info["spam_posts"] = db_ch.get("spam_posts", 0)
                ch_info["is_muted"] = await database.is_muted(chat.id)
                # Prefer DB subscriber_count — chat from event often has 0
                db_subs = db_ch.get("subscriber_count", 0) or 0
                if db_subs > ch_info.get("subscriber_count", 0):
                    ch_info["subscriber_count"] = db_subs
            else:
                ch_info["is_muted"] = False
                await database.save_channel(
                    chat.id,
                    getattr(chat, "username", "") or "",
                    getattr(chat, "title", "") or "",
                    getattr(chat, "participants_count", 0) or 0,
                )
            channel_info = ch_info
        except Exception as e:
            log.debug(f"Could not get channel info: {e}")
            return
    else:
        if "is_muted" not in channel_info:
            channel_info["is_muted"] = await database.is_muted(channel_info.get("channel_id", 0))

    score, meta = analyzer.score_giveaway(msg, text, channel_info)

    if score <= -100:
        return

    # Channel frequency spam filter — too many "giveaways" = signal/bot spam
    channel_id = channel_info.get("channel_id", 0)
    if channel_id and not channel_info.get("is_whitelisted"):
        try:
            hourly_count = await database.count_channel_giveaways(channel_id, hours=1)
            if hourly_count >= config.SPAM_CHANNEL_PER_HOUR:
                log.debug(
                    f"Channel spam filter: {channel_info.get('title', '?')} "
                    f"posted {hourly_count} giveaways/hour (limit {config.SPAM_CHANNEL_PER_HOUR})"
                )
                return
        except Exception:
            pass

    if score < config.SCORE_THRESHOLD:
        log.debug(
            f"Below threshold ({score:.0f} < {config.SCORE_THRESHOLD}): "
            f"{channel_info.get('title', '?')} — {meta.get('prize_text', 'no prize')}"
        )
        return

    subs = channel_info.get("subscriber_count", 0) or 0
    if not channel_info.get("is_whitelisted") and subs > 0 and subs < config.MIN_CHANNEL_SUBS:
        return

    prize_rub = meta.get("prize_rub", 0)
    if not channel_info.get("is_whitelisted") and prize_rub > 0 and prize_rub < config.MIN_PRIZE_RUB:
        return

    channel_id = channel_info.get("channel_id", 0)
    message_id = msg.id
    gtype = meta.get("gtype", analyzer.classify_post(msg))

    # Type filter — skip types not in ALLOWED_TYPES
    if config.ALLOWED_TYPES and gtype not in config.ALLOWED_TYPES:
        log.debug(f"Type filter: {gtype} not in {config.ALLOWED_TYPES}")
        return

    # Banned bot filter — skip giveaways whose action button leads to a banned bot.
    # Run independently of gtype: even posts classified as 'channel' / 'native' may
    # have inline buttons pointing to a bot mini-app (e.g. t.me/RandomGodBot/raffle).
    bot_username = analyzer.extract_bot_username(msg) or ""
    if bot_username:
        banned_set = set(config.BANNED_BOTS) | await database.get_banned_bots_set()
        if bot_username.lower() in banned_set:
            log.info(
                f"BANNED BOT: @{bot_username} in {channel_info.get('title', '?')} — skipped"
            )
            return

    # Definitive bot-action URLs (t.me/<bot>?start= or t.me/<bot>/<app>?startapp=)
    # are real giveaway-bot actions — skip AI gate to avoid false-negatives on
    # short "🎁 iPhone 16 Pro Max — нажми участвовать" posts.
    has_definitive_bot_url = False
    reply_markup = getattr(msg, "reply_markup", None)
    if reply_markup:
        for row in getattr(reply_markup, "rows", []):
            for btn in getattr(row, "buttons", [row]):
                u = getattr(btn, "url", "") or ""
                if "?start=" in u or "?startapp=" in u or "&startapp=" in u:
                    has_definitive_bot_url = True
                    break
            if has_definitive_bot_url:
                break

    # AI analysis — enrich prize/date/legitimacy. Run only when no definitive
    # bot-action URL is present (otherwise the post is genuine by construction).
    has_ai_key = bool(config.GEMINI_API_KEY or config.GROQ_API_KEY)
    if (config.AI_ENABLED and has_ai_key and score >= config.AI_MIN_SCORE
            and not has_definitive_bot_url):
        try:
            import ai_analyzer
            # Extract button texts for context
            buttons_text = ""
            reply_markup = getattr(msg, "reply_markup", None)
            if reply_markup:
                btn_parts = []
                for row in getattr(reply_markup, "rows", []):
                    for btn in getattr(row, "buttons", [row]):
                        t = getattr(btn, "text", "") or ""
                        u = getattr(btn, "url", "") or ""
                        if t or u:
                            btn_parts.append(f"{t} → {u}" if u else t)
                buttons_text = " | ".join(btn_parts)

            ai_result = await ai_analyzer.analyze_giveaway(text, channel_info, buttons_text)
            meta = ai_analyzer.merge_ai_result(meta, ai_result)

            # Apply AI score penalty if detected scam
            if meta.get("ai_penalty", 0):
                score += meta["ai_penalty"]
                if score < config.SCORE_THRESHOLD:
                    log.info(
                        f"AI downgraded below threshold: {channel_info.get('title', '?')} "
                        f"score={score:.0f}"
                    )
                    return
        except Exception as e:
            log.debug(f"AI analysis error: {e}")

    link = analyzer.extract_link(msg)
    prize_text = meta.get("prize_text", "")
    is_native = 1 if meta.get("is_native") else 0
    end_date = meta.get("end_date")
    participants_count = meta.get("participants_count", 0)
    native_stars = meta.get("native_stars", 0)

    # If bot_username wasn't extracted earlier (e.g. native type), try once now
    if not bot_username:
        bot_username = analyzer.extract_bot_username(msg) or ""

    row_id = await database.save_giveaway(
        channel_id=channel_id,
        message_id=message_id,
        url=link,
        gtype=gtype,
        prize_text=prize_text,
        prize_amount_rub=prize_rub,
        description=text[:500].replace("\n", " ").strip(),
        score=score,
        channel_username=channel_info.get("username", ""),
        channel_title=channel_info.get("title", ""),
        channel_subs=subs,
        is_native=is_native,
        native_prize_desc=meta.get("native_prize_desc", ""),
        native_quantity=meta.get("native_quantity", 0),
        native_months=meta.get("native_months", 0),
        end_date=end_date,
        participants_count=participants_count,
        native_stars=native_stars,
        bot_username=bot_username,
    )
    if not row_id:
        return

    if not channel_info.get("is_whitelisted") and not channel_info.get("is_blacklisted"):
        await database.update_channel_reputation(channel_id, "valid")

    channel_username = channel_info.get("username", "")
    if channel_username:
        msg_link = f"https://t.me/{channel_username}/{message_id}"
    else:
        stripped_id = channel_id - 1000000000000 if channel_id < -1000000000000 else channel_id
        msg_link = f"https://t.me/c/{abs(stripped_id)}/{message_id}"

    notification = {
        "row_id": row_id,
        "channel_id": channel_id,
        "channel_title": channel_info.get("title", ""),
        "channel_username": channel_username,
        "channel_subs": subs,
        "gtype": gtype,
        "prize_rub": prize_rub,
        "prize_text": prize_text,
        "link": link,
        "msg_link": msg_link,
        "score": score,
        "is_native": is_native,
        "native_prize_desc": meta.get("native_prize_desc", ""),
        "native_quantity": meta.get("native_quantity", 0),
        "native_months": meta.get("native_months", 0),
        "native_stars": native_stars,
        "end_date": end_date,
        "participants_count": participants_count,
        "urgency": meta.get("urgency", False),
        "found_at": msg.date.timestamp() if msg.date else 0,
        "message_id": message_id,
        "scam_flags": meta.get("scam_flags", []),
        "ai_summary": meta.get("ai_summary", ""),
        "bot_username": bot_username,
    }

    # Auto-join channels required for native giveaway participation
    if is_native and config.AUTO_JOIN_CHANNELS:
        await _auto_join_giveaway_channels(msg, channel_id)

    # Auto-participate in native giveaways (participation = being subscribed)
    if is_native and config.AUTO_PARTICIPATE and score >= config.AUTO_PARTICIPATE_MIN_SCORE:
        try:
            await database.mark_participating(row_id, channel_id, message_id)
            log.info(
                f"AUTO-PARTICIPATE: {channel_info.get('title', '?')} "
                f"score={score:.0f} prize={prize_text}"
            )
        except Exception as e:
            log.debug(f"Auto-participate error: {e}")

    description = text[:500].replace("\n", " ").strip()
    suppress_notification = False
    if description and not channel_info.get("is_whitelisted"):
        try:
            duplicates = await database.find_similar_giveaways(
                description, channel_id, hours=24, limit=2
            )
            if duplicates:
                notification["duplicates"] = duplicates
                # Suppress if any duplicate was already notified
                if any(d.get("notified") for d in duplicates):
                    suppress_notification = True
                    log.info(
                        f"DUPLICATE [{source}]: {channel_info.get('title', '?')} — "
                        f"similar to {duplicates[0].get('channel_title', '?')}, skipping notification"
                    )
        except Exception:
            pass

    log.info(
        f"GIVEAWAY [{source}]: [{gtype}] score={score:.0f} "
        f"{channel_info.get('title', '?')} — {prize_text or 'приз не указан'}"
    )

    if suppress_notification or source == "retro_scan":
        await database.mark_notified([row_id])
    elif _batcher:
        # High-value giveaways bypass batching — send immediately
        if prize_rub >= config.PRIZE_TIER_DIGEST:
            notification["_priority"] = True
        await _batcher.enqueue(notification)


async def process_giveaway_result(msg, channel_info=None):
    """Handle MessageMediaGiveawayResults — mark giveaway as ended."""
    media = getattr(msg, "media", None)
    if not isinstance(media, MessageMediaGiveawayResults):
        return

    channel_id = 0
    message_id = 0
    if channel_info:
        channel_id = channel_info.get("channel_id", 0)
    else:
        try:
            chat = await msg.get_chat()
            channel_id = chat.id
        except Exception:
            return

    winners_count = getattr(media, "winners_count", 0) or 0
    prize_description = ""
    if hasattr(media, "prize_description"):
        prize_description = media.prize_description or ""

    await database.save_giveaway_result(
        channel_id=channel_id,
        message_id=msg.id,
        winners_count=winners_count,
        prize_description=prize_description,
    )

    # Mark the giveaway as ended in main table
    try:
        db = await database.get_db()
        await db.execute(
            "UPDATE giveaways SET is_ended = 1 WHERE channel_id = ? AND message_id = ?",
            (channel_id, msg.id),
        )
        # Bump channel's valid_giveaways count
        await db.execute(
            "UPDATE channels SET valid_giveaways = valid_giveaways + 1 WHERE channel_id = ?",
            (channel_id,),
        )
        await db.commit()
    except Exception:
        pass

    ch_title = channel_info.get("title", "") if channel_info else f"channel {channel_id}"
    log.info(f"GIVEAWAY RESULT: {ch_title} winners={winners_count}")

    # Check if we participated in this giveaway
    was_participating = False
    try:
        db = await database.get_db()
        cur = await db.execute(
            "SELECT p.id FROM participation p "
            "JOIN giveaways g ON p.giveaway_id = g.id "
            "WHERE g.channel_id = ? AND g.message_id = ?",
            (channel_id, msg.id),
        )
        was_participating = bool(await cur.fetchone())
    except Exception:
        pass

    winners = getattr(media, "winners", []) or []
    if _client:
        try:
            me = await _client.get_me()
            my_id = me.id if me else 0
            we_won = my_id in winners

            import notifier
            import config as cfg

            if we_won and notifier.bot:
                log.info(f"🎉 WE WON giveaway in {ch_title}!")
                username = channel_info.get("username", "") if channel_info else ""
                msg_link = f"https://t.me/{username}/{msg.id}" if username else ""
                link_line = f'\n\n<a href="{msg_link}">🔗 Перейти к посту</a>' if msg_link else ""
                await notifier.bot.send_message(
                    cfg.ADMIN_ID,
                    f"🎉🎉🎉 <b>ПОБЕДА!</b>\n"
                    f"{'─' * 22}\n\n"
                    f"📢 <b>{ch_title}</b>\n"
                    f"🏆 {prize_description or 'Приз розыгрыша'}\n"
                    f"👥 Победителей: {winners_count}"
                    f"{link_line}",
                )
            elif was_participating and not we_won and notifier.bot:
                log.info(f"😔 Did not win giveaway in {ch_title}")
                await notifier.bot.send_message(
                    cfg.ADMIN_ID,
                    f"😔 <b>Не выиграли</b>\n"
                    f"📢 {ch_title} — розыгрыш завершён\n"
                    f"👥 Победителей: {winners_count}",
                )
        except Exception as e:
            log.debug(f"Win check error: {e}")

    # Auto-leave sponsor channels after giveaway ends
    if _client and config.AUTO_JOIN_CHANNELS:
        await _auto_leave_sponsor_channels(msg, channel_id)


async def _auto_leave_sponsor_channels(msg, source_channel_id):
    """Leave sponsor channels that were joined only for this giveaway."""
    from telethon.tl.functions.channels import LeaveChannelRequest

    # Get the original giveaway message to find sponsor channels
    # The results message references the same channel, but the original
    # giveaway had a list of sponsor channels
    try:
        db = await database.get_db()
        cur = await db.execute(
            "SELECT channel_id FROM channels "
            "WHERE is_joined = 1 AND is_whitelisted = 0 AND is_blacklisted = 0 "
            "AND reputation_score < 60 AND valid_giveaways <= 1 "
            "AND channel_id != ?",
            (source_channel_id,),
        )
        candidates = await cur.fetchall()
        if not candidates:
            return

        left = 0
        for row in candidates:
            ch_id = row[0]
            # Check if this channel has any active giveaways
            active = await db.execute(
                "SELECT 1 FROM giveaways WHERE channel_id = ? AND is_ended = 0 LIMIT 1",
                (ch_id,),
            )
            if await active.fetchone():
                continue  # Still has active giveaways

            # Check if channel was discovered recently (< 7 days = probably a sponsor)
            ch = await database.get_channel(ch_id)
            if not ch:
                continue
            import time as _time
            age_days = (_time.time() - (ch.get("discovered_at") or 0)) / 86400
            if age_days > 7:
                continue  # Old channel, probably not just a sponsor

            # Count total giveaways from this channel
            cnt = await db.execute(
                "SELECT COUNT(*) FROM giveaways WHERE channel_id = ?", (ch_id,)
            )
            total = (await cnt.fetchone())[0]
            if total > 2:
                continue  # Has multiple giveaways, probably a good source

            try:
                entity = await _client.get_entity(ch_id)
                await _client(LeaveChannelRequest(entity))
                await database.set_channel_joined(ch_id, False)
                left += 1
                title = ch.get("title") or ch.get("username") or str(ch_id)
                log.info(f"AUTO-LEAVE: {title} (rep={ch.get('reputation_score', 0):.0f}, giveaways={total})")
            except Exception as e:
                log.debug(f"Auto-leave error for {ch_id}: {e}")

        if left:
            log.info(f"Auto-leave: left {left} sponsor channels")
    except Exception as e:
        log.debug(f"Auto-leave scan error: {e}")


async def on_new_message(event):
    msg = event.message
    text = msg.text or ""
    media = getattr(msg, "media", None)

    if isinstance(media, MessageMediaGiveawayResults):
        await process_giveaway_result(msg)
        return

    if not text and not isinstance(media, MessageMediaGiveaway):
        return

    import main as main_module
    if main_module.is_paused():
        return

    await process_message(msg, source="realtime")
