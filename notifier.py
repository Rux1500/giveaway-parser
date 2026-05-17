"""Telegram bot — rich notifications, admin commands, callback handlers"""

import asyncio
import logging
import time

from aiohttp import TCPConnector
from aiogram import Bot, Dispatcher, Router, types, F
from aiogram.filters import Command
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram import BaseMiddleware

import config
import database
import analyzer

log = logging.getLogger("notifier")


def _build_bot():
    token = config.BOT_TOKEN
    proxy_host = config.PROXY_HOST
    proxy_port = config.PROXY_PORT
    proxy_user = config.PROXY_USER
    proxy_pass = config.PROXY_PASS

    if proxy_host and proxy_port:
        if proxy_user and proxy_pass:
            proxy_url = f"socks5://{proxy_user}:{proxy_pass}@{proxy_host}:{proxy_port}"
        else:
            proxy_url = f"socks5://{proxy_host}:{proxy_port}"
        try:
            from aiohttp_socks import ProxyConnector

            class ProxiedSession(AiohttpSession):
                def __init__(self):
                    super().__init__()
                    self._connector_type = lambda **kwargs: ProxyConnector.from_url(proxy_url, **kwargs)

            log.info(f"Bot using proxy: {proxy_host}:{proxy_port}")
            return Bot(
                token=token,
                session=ProxiedSession(),
                default=DefaultBotProperties(parse_mode=ParseMode.HTML),
            )
        except ImportError:
            log.warning("aiohttp-socks not installed, trying without proxy")
        except Exception as e:
            log.warning(f"Proxy setup failed: {e}, trying without proxy")

    return Bot(
        token=token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


bot = None
router = Router()

_main_ref = None


def set_main_ref(main_module):
    global _main_ref
    _main_ref = main_module


class AdminOnlyMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        if user and user.id != config.ADMIN_ID:
            log.warning("[bot] DENIED user_id=%s (not admin %s)", user.id, config.ADMIN_ID)
            return
        # Log incoming events for debugging
        if hasattr(event, "data"):  # CallbackQuery
            log.info("[bot] callback data=%r user_id=%s", event.data, user.id if user else None)
        elif hasattr(event, "text") and event.text:  # Message
            log.info("[bot] message text=%r user_id=%s", event.text[:80], user.id if user else None)
        return await handler(event, data)


async def send_from_batcher(single=None, digest=None):
    if single:
        await _send_single(single)
        await _notify_subscribers(single)
    if digest:
        await _send_digest(digest)
        for item in digest:
            await _notify_subscribers(item)


async def _send_single(data):
    ch_display = f"@{data['channel_username']}" if data["channel_username"] else data["channel_title"]
    subs_str = analyzer.fmt_subs(data["channel_subs"]) if data["channel_subs"] else ""
    type_label = analyzer.TYPE_LABELS.get(data["gtype"], data["gtype"])
    type_emoji = analyzer.TYPE_EMOJI.get(data["gtype"], "🏷")
    tier = analyzer.prize_tier(data.get("prize_rub", 0))
    score_vis = analyzer.score_bar(data["score"])

    # ── Header ──
    lines = [f"{tier} <b>{type_label}</b>  ·  {type_emoji}"]
    lines.append("─" * 22)

    # ── Channel ──
    ch_line = f"📢 <b>{ch_display}</b>"
    if subs_str:
        ch_line += f"  ·  👥 {subs_str}"
    lines.append(ch_line)

    # ── Prize ──
    if data["is_native"] and data.get("native_months"):
        qty = data.get("native_quantity", 1)
        months = data["native_months"]
        desc = data.get("native_prize_desc", "")
        if desc:
            lines.append(f"🎁 <b>{desc}</b>  ·  {qty} победител{'ей' if qty > 1 else 'ь'}")
        else:
            lines.append(f"🎁 <b>{months} мес Telegram Premium</b>  ·  {qty} победител{'ей' if qty > 1 else 'ь'}")
        premium_rub = qty * months * 167
        if premium_rub > 0:
            lines.append(f"💰 ≈ {analyzer.fmt_prize(premium_rub)}")
    elif data["is_native"] and data.get("native_stars"):
        stars = data["native_stars"]
        stars_rub = analyzer.stars_to_rub(stars)
        lines.append(f"⭐ <b>{stars:,} Telegram Stars</b>  ≈  {analyzer.fmt_prize(stars_rub)}")
    elif data["prize_text"]:
        prize_display = data["prize_text"]
        if data["prize_rub"] > 0 and "₽" not in prize_display and "руб" not in prize_display.lower():
            prize_display += f"  (~{analyzer.fmt_prize(data['prize_rub'])})"
        lines.append(f"💰 <b>{prize_display}</b>")
    elif data["prize_rub"] > 0:
        lines.append(f"💰 <b>{analyzer.fmt_prize(data['prize_rub'])}</b>")
    else:
        lines.append("💰 <i>Приз не указан</i>")

    # ── Time info ──
    if data.get("end_date") and data["end_date"] > 0:
        time_left = analyzer.time_until(data["end_date"])
        if time_left:
            urgency_mark = "  ⚡" if data.get("urgency") else ""
            lines.append(f"⏰ {time_left}{urgency_mark}")

    if data.get("participants_count", 0) > 0:
        lines.append(f"🏷 Каналов-спонсоров: {data['participants_count']}")

    # ── Score ──
    lines.append("")
    lines.append(f"<code>{score_vis}</code>  {data['score']:.0f}/100")

    if data.get("duplicates"):
        dup_chs = ", ".join(d["channel_title"] or f"#{d['channel_id']}" for d in data["duplicates"][:2])
        lines.append(f"\n<i>⚠️ Похожее: {dup_chs}</i>")

    if data.get("ai_summary"):
        lines.append(f"\n🤖 <i>{data['ai_summary']}</i>")

    scam_flags = data.get("scam_flags")
    if scam_flags:
        flag_labels = {
            "unrealistic_prize": "💸 Нереальный приз",
            "repost_channel": "📋 Репост",
            "emoji_spam": "🤡 Emoji-спам",
            "fake_urgency": "⏰ Фейк срочность",
            "new_channel": "🆕 Новый канал",
        }
        flags_str = ", ".join(flag_labels.get(f, f) for f in scam_flags)
        lines.append(f"\n<i>🛡 Подозрительно: {flags_str}</i>")

    msg = "\n".join(lines)

    builder = InlineKeyboardBuilder()
    # Row 1: Direct action URLs (if available)
    if data.get("link"):
        builder.button(text="🎯 Участвовать", url=data["link"])
    if data.get("msg_link") and data.get("msg_link") != data.get("link"):
        builder.button(text="💬 Пост", url=data["msg_link"])
    # Row 2: Track participation + channel info
    builder.button(text="🙋 Я участвую", callback_data=f"participate:{data['row_id']}:{data['channel_id']}:{data.get('message_id', 0)}")
    builder.button(text="📊 Канал", callback_data=f"chinfo:{data['channel_id']}")
    # Row 3: Manage channel
    builder.button(text="⭐ В избранное", callback_data=f"whitelist:{data['channel_id']}")
    builder.button(text="🔇 Mute", callback_data=f"mute:{data['channel_id']}")
    builder.button(text="🚫 BL", callback_data=f"blacklist:{data['channel_id']}")

    # Row 4 (optional): banhammer for the action bot if known
    bot_uname = (data.get("bot_username") or "").lstrip("@")
    if bot_uname:
        builder.button(
            text=f"🚫 Забанен в @{bot_uname}",
            callback_data=f"banbot:{data['row_id']}",
        )

    # Calculate row layout based on available URL buttons
    url_count = (1 if data.get("link") else 0) + (1 if data.get("msg_link") and data.get("msg_link") != data.get("link") else 0)
    layout = []
    if url_count > 0:
        layout.append(url_count)
    layout.extend([2, 3])
    if bot_uname:
        layout.append(1)
    builder.adjust(*layout)

    for attempt in range(3):
        try:
            sent = await bot.send_message(
                config.ADMIN_ID,
                msg,
                disable_web_page_preview=False,
                reply_markup=builder.as_markup(),
            )
            await database.mark_notified([data["row_id"]])
            return
        except Exception as e:
            err_str = str(e)
            if "Flood" in err_str or "429" in err_str:
                import re as _re
                wait_match = _re.search(r"(\d+)", err_str)
                wait_sec = int(wait_match.group(1)) if wait_match else 10
                log.warning(f"Send FloodWait: waiting {wait_sec}s")
                await asyncio.sleep(wait_sec)
            elif attempt < 2:
                await asyncio.sleep(2 ** attempt)
            else:
                log.error(f"Send error after {attempt + 1} attempts: {e}")


async def _notify_subscribers(data):
    """Send notification to subscribers whose filters match."""
    try:
        subs = await database.get_active_subscriptions()
    except Exception:
        return

    for sub in subs:
        uid = sub.get("user_id", 0)
        if uid == config.ADMIN_ID:
            continue  # Admin already got the notification

        # Check filters
        min_prize = sub.get("min_prize_rub", 0) or 0
        min_score = sub.get("min_score", 0) or 0
        only_native = sub.get("only_native", 0)
        sub_types = sub.get("types", "")

        prize_rub = data.get("prize_rub", 0) or 0
        score = data.get("score", 0) or 0
        gtype = data.get("gtype", "")

        if min_prize > 0 and prize_rub < min_prize:
            continue
        if min_score > 0 and score < min_score:
            continue
        if only_native and not data.get("is_native"):
            continue
        if sub_types and gtype and gtype not in sub_types.split(","):
            continue

        # Build compact notification
        ch = data.get("channel_title") or data.get("channel_username") or "?"
        prize = data.get("prize_text") or analyzer.fmt_prize(prize_rub) if prize_rub else "—"
        tier = analyzer.prize_tier(prize_rub)
        type_emoji = analyzer.TYPE_EMOJI.get(gtype, "🏷")
        msg_link = data.get("msg_link", "")
        link_str = f'\n<a href="{msg_link}">💬 Пост</a>' if msg_link else ""

        text = (
            f"{tier} {type_emoji} <b>{ch}</b>\n"
            f"💰 {prize}  ·  Score: {score:.0f}"
            f"{link_str}"
        )

        try:
            await bot.send_message(uid, text, disable_web_page_preview=True)
        except Exception as e:
            log.debug(f"Subscriber notify error uid={uid}: {e}")


async def _send_digest(items):
    lines = [f"📬 <b>Пачка: {len(items)} розыгрышей</b>"]
    lines.append("─" * 22)

    for i, data in enumerate(items, 1):
        ch_display = f"@{data['channel_username']}" if data["channel_username"] else data["channel_title"]
        type_emoji = analyzer.TYPE_EMOJI.get(data["gtype"], "🏷")
        tier = analyzer.prize_tier(data.get("prize_rub", 0))
        prize = data["prize_text"] or (analyzer.fmt_prize(data["prize_rub"]) if data["prize_rub"] > 0 else "—")

        if data.get("msg_link"):
            entry = f'{tier} <a href="{data["msg_link"]}"><b>{ch_display}</b></a> — {prize} {type_emoji}'
        else:
            entry = f"{tier} <b>{ch_display}</b> — {prize} {type_emoji}"
        lines.append(entry)

    lines.append(f"\n📋 /recent  ·  /stats  ·  /active")

    msg = "\n".join(lines)
    try:
        row_ids = [it["row_id"] for it in items]
        await bot.send_message(config.ADMIN_ID, msg, disable_web_page_preview=True)
        await database.mark_notified(row_ids)
    except Exception as e:
        log.error(f"Digest send error: {e}")


async def start_bot():
    global bot
    bot = _build_bot()
    dp = Dispatcher()
    dp.message.middleware(AdminOnlyMiddleware())
    dp.callback_query.middleware(AdminOnlyMiddleware())
    dp.include_router(router)

    await bot.delete_webhook(drop_pending_updates=True)

    # Register command menu — slim list focused on quick actions
    from aiogram.types import BotCommand
    commands = [
        BotCommand(command="menu", description="🏠 Главное меню"),
        BotCommand(command="status", description="📊 Dashboard"),
        BotCommand(command="recent", description="🎁 Последние розыгрыши"),
        BotCommand(command="active", description="🟢 Активные розыгрыши"),
        BotCommand(command="top", description="🏆 Топ призов"),
        BotCommand(command="search", description="🔍 Поиск"),
        BotCommand(command="channels", description="📢 Список каналов"),
        BotCommand(command="settings", description="⚙️ Настройки"),
        BotCommand(command="help", description="❓ Все команды"),
    ]
    try:
        await bot.set_my_commands(commands)
        log.info(f"Bot menu: {len(commands)} commands registered")
    except Exception as e:
        log.warning(f"Failed to set bot commands: {e}")

    # Set persistent Menu Button (next to chat input) — opens Mini App if URL configured
    if config.WEBAPP_URL:
        try:
            from aiogram.types import MenuButtonWebApp, WebAppInfo
            await bot.set_chat_menu_button(
                chat_id=config.ADMIN_ID,
                menu_button=MenuButtonWebApp(text="🌐 App", web_app=WebAppInfo(url=config.WEBAPP_URL)),
            )
            log.info(f"Menu button → Mini App: {config.WEBAPP_URL}")
        except Exception as e:
            log.warning(f"Failed to set Menu Button: {e}")

    retry_delay = 5
    max_retry_delay = 120
    while True:
        try:
            # handle_signals=False: main.py installs its own SIGTERM/SIGINT
            # handlers via loop.add_signal_handler(); aiogram's default
            # handle_signals=True would override them and this notifier
            # would stop, but the other background tasks (scanner, telethon,
            # etc.) would keep running → systemctl stop times out.
            await dp.start_polling(bot, handle_signals=False)
        except asyncio.CancelledError:
            # Propagated from the top-level gather during shutdown.
            log.info("Bot polling cancelled — exiting retry loop")
            raise
        except Exception as e:
            err_str = str(e)
            if "Flood" in err_str or "429" in err_str:
                import re as _re
                wait_match = _re.search(r"(\d+)", err_str)
                wait_sec = int(wait_match.group(1)) if wait_match else 30
                log.warning(f"Bot FloodWait: waiting {wait_sec}s")
                await asyncio.sleep(wait_sec)
            else:
                log.error(f"Bot polling error: {e}")
                await asyncio.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, max_retry_delay)
            try:
                bot = _build_bot()
            except Exception:
                pass
        else:
            # Clean return from start_polling means aiogram received SIGTERM
            # and stopped gracefully — DO NOT restart, this is the shutdown
            # path.  Previously `retry_delay = 5` here caused an infinite
            # restart loop that deadlocked systemctl stop.
            log.info("Bot polling stopped cleanly — exiting retry loop")
            break


# Register command and callback handlers on the shared router
import bot_commands  # noqa: E402, F401
import bot_callbacks  # noqa: E402, F401
