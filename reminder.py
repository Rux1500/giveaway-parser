"""Reminder loop — expiring giveaways + daily digest"""

import asyncio
import logging
import time
from datetime import datetime

import config
import database
import analyzer

log = logging.getLogger("reminder")

_bot_send = None


def set_send_func(send_func):
    global _bot_send
    _bot_send = send_func


def _is_quiet_hours():
    """Check if current time is in quiet hours (1:00-9:00 local)."""
    hour = datetime.now().hour
    return 1 <= hour < 9


_pending_reminders = []


async def reminder_loop():
    """Check for expiring giveaways every 5 minutes."""
    global _pending_reminders
    log.info("Reminder loop started")
    while True:
        try:
            # Flush pending reminders when quiet hours end
            if not _is_quiet_hours() and _pending_reminders and _bot_send:
                log.info(f"Quiet hours ended — sending {len(_pending_reminders)} pending reminders")
                lines = [
                    f"🌅 <b>УТРЕННИЕ УВЕДОМЛЕНИЯ  ·  {len(_pending_reminders)}</b>",
                    "─" * 22,
                    "",
                ]
                for r in _pending_reminders[:10]:
                    lines.append(r)
                try:
                    await _bot_send(config.ADMIN_ID, "\n".join(lines), disable_web_page_preview=True)
                except Exception as e:
                    log.error(f"Pending reminders send error: {e}")
                _pending_reminders = []

            hours = config.REMINDER_HOURS_BEFORE
            min_prize = config.REMINDER_MIN_PRIZE_RUB

            giveaways = await database.get_giveaways_for_reminder(hours, min_prize)
            if giveaways and _bot_send:
                for g in giveaways:
                    ch = g.get("channel_title") or g.get("ch_username", "?")
                    prize = g.get("prize_text") or analyzer.fmt_prize(g.get("prize_amount_rub", 0))
                    prize_rub = g.get("prize_amount_rub", 0) or 0
                    tier = analyzer.prize_tier(prize_rub)
                    time_left = analyzer.time_until(g.get("end_date", 0))
                    username = g.get("channel_username") or g.get("ch_username", "")
                    msg_link = f"https://t.me/{username}/{g['message_id']}" if username else ""
                    link_str = f'  ·  <a href="{msg_link}">💬 Пост</a>' if msg_link else ""

                    if _is_quiet_hours():
                        _pending_reminders.append(f"{tier} <b>{ch}</b> — {prize}  ·  ⏰ {time_left}")
                    else:
                        lines = [
                            f"⏰ <b>СКОРО ЗАВЕРШАЕТСЯ</b>",
                            "─" * 22,
                            f"{tier} <b>{ch}</b>",
                            f"💰 {prize}",
                            f"⏰ Осталось: {time_left}{link_str}",
                        ]
                        try:
                            await _bot_send(config.ADMIN_ID, "\n".join(lines), disable_web_page_preview=True)
                        except Exception as e:
                            log.error(f"Reminder send error: {e}")

                reminded_ids = [g["id"] for g in giveaways]
                await database.mark_reminded(reminded_ids)
                log.info(f"Sent {len(giveaways)} reminders")

        except Exception as e:
            log.error(f"Reminder loop error: {e}")

        try:
            await send_participation_reminders()
        except Exception as e:
            log.error(f"Participation reminder error: {e}")

        await asyncio.sleep(300)


async def daily_digest_loop():
    """Send daily summary at configured hour."""
    log.info(f"Daily digest loop started (hour={config.DAILY_DIGEST_HOUR})")
    last_sent_date = None

    while True:
        try:
            now = datetime.now()
            if now.hour == config.DAILY_DIGEST_HOUR and now.date() != last_sent_date:
                last_sent_date = now.date()
                await _send_daily_digest()
            await asyncio.sleep(1800)
        except Exception as e:
            log.error(f"Daily digest error: {e}")
            await asyncio.sleep(3600)


async def _send_daily_digest():
    stats = await database.get_daily_stats()
    if not stats or stats["count"] == 0:
        return

    total_str = analyzer.fmt_prize(stats["total_prize_rub"]) if stats["total_prize_rub"] > 0 else "—"
    avg_str = analyzer.fmt_prize(stats.get("avg_prize_rub", 0)) if stats.get("avg_prize_rub", 0) > 0 else "—"

    # Type breakdown with bars
    type_lines = []
    type_total = sum(stats.get("type_counts", {}).values()) or 1
    for t, cnt in sorted(stats.get("type_counts", {}).items(), key=lambda x: -x[1]):
        emoji = analyzer.TYPE_EMOJI.get(t, "🏷")
        bar = analyzer.progress_bar(cnt, type_total, width=8)
        type_lines.append(f"{emoji} <code>{bar}</code> {analyzer.TYPE_LABELS.get(t, t)}")

    lines = [
        f"📊 <b>ДНЕВНАЯ СВОДКА</b>",
        "─" * 22,
        "",
        f"🎁 Розыгрышей: <b>{stats['count']}</b>",
        f"💵 Сумма: {total_str}  ·  📊 Средний: {avg_str}",
        f"📢 Новых каналов: {stats['new_channels']}",
    ]

    if type_lines:
        lines.append("")
        lines.extend(type_lines)

    if stats["top_prizes"]:
        lines.append("")
        lines.append("<b>🏆 Топ призов:</b>")
        medals = ["🥇", "🥈", "🥉"]
        for i, g in enumerate(stats["top_prizes"], 1):
            prize = g.get("prize_text") or analyzer.fmt_prize(g.get("prize_amount_rub", 0))
            ch = g.get("channel_title", "?")
            rub = g.get("prize_amount_rub", 0) or 0
            tier = analyzer.prize_tier(rub)
            medal = medals[i - 1] if i <= 3 else f"{i}."
            lines.append(f"{medal} {tier} <b>{ch}</b> — {prize}")

    lines.append("\n📊 /stats 1d  ·  /recent  ·  /active")

    if _bot_send:
        try:
            await _bot_send(config.ADMIN_ID, "\n".join(lines), disable_web_page_preview=True)
        except Exception as e:
            log.error(f"Daily digest send error: {e}")


async def send_participation_reminders():
    """Check for ended giveaways where user participated."""
    ended = await database.get_participating_ended()
    if not ended or not _bot_send:
        return

    lines = [
        f"🔔 <b>РЕЗУЛЬТАТЫ РОЗЫГРЫШЕЙ</b>",
        "─" * 22,
        "",
    ]
    for g in ended[:5]:
        ch = g.get("channel_title", "?")
        prize = g.get("prize_text") or "приз"
        prize_rub = g.get("prize_amount_rub", 0) or 0
        tier = analyzer.prize_tier(prize_rub)
        username = g.get("channel_username") or ""
        msg_link = f"https://t.me/{username}/{g['message_id']}" if username else ""
        link_str = f'  ·  <a href="{msg_link}">📋</a>' if msg_link else ""
        lines.append(f"{tier} <b>{ch}</b> — {prize}{link_str}")

    try:
        await _bot_send(config.ADMIN_ID, "\n".join(lines), disable_web_page_preview=True)
    except Exception as e:
        log.error(f"Participation reminder send error: {e}")
