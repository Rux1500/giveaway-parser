"""Telegram bot command handlers — all @router.message(Command(...)) handlers"""

import asyncio
import csv
import io
import logging
import time

from aiogram import types
from aiogram.filters import Command
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
import database
import analyzer
import notifier
from notifier import router, bot

log = logging.getLogger("notifier")


# Compact reply keyboard — only most-used + menu access
MAIN_KEYBOARD = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="📊 Статус"), KeyboardButton(text="🎁 Последние")],
        [KeyboardButton(text="🏆 Топ"), KeyboardButton(text="☰ Меню")],
    ],
    resize_keyboard=True,
    is_persistent=True,
)

# Map button text to command handlers
_BUTTON_MAP = {
    "📊 Статус": "status",
    "🎁 Последние": "recent",
    "🏆 Топ": "top",
    "☰ Меню": "menu",
}


def build_main_menu_kb():
    """Main hierarchical menu — entry point for navigation."""
    builder = InlineKeyboardBuilder()
    if config.WEBAPP_URL:
        builder.button(text="🌐 Mini App", web_app=WebAppInfo(url=config.WEBAPP_URL))
    builder.button(text="📊 Статус", callback_data="cmd:status")
    builder.button(text="📈 Аналитика", callback_data="nav:analytics")
    builder.button(text="🎁 Розыгрыши", callback_data="nav:giveaways")
    builder.button(text="📢 Каналы", callback_data="nav:channels")
    builder.button(text="⚙️ Настройки", callback_data="nav:settings")
    builder.button(text="❓ Помощь", callback_data="cmd:help")
    if config.WEBAPP_URL:
        builder.adjust(1, 2, 2, 2)
    else:
        builder.adjust(2, 2, 2)
    return builder.as_markup()


def build_giveaways_menu_kb():
    builder = InlineKeyboardBuilder()
    builder.button(text="📬 Последние", callback_data="cmd:recent")
    builder.button(text="🟢 Активные", callback_data="cmd:active")
    builder.button(text="🏆 Топ призов", callback_data="cmd:top")
    builder.button(text="⏰ Скоро завершатся", callback_data="cmd:expiring")
    builder.button(text="🔍 Поиск", callback_data="cmd:search_help")
    builder.button(text="🎯 Мои участия", callback_data="cmd:my_participations")
    builder.button(text="🏠 Меню", callback_data="nav:main")
    builder.adjust(2, 2, 2, 1)
    return builder.as_markup()


def build_channels_menu_kb():
    builder = InlineKeyboardBuilder()
    builder.button(text="📋 Все каналы", callback_data="cmd:channels")
    builder.button(text="⭐ Избранные", callback_data="cmd:whitelist")
    builder.button(text="🚫 Чёрный список", callback_data="cmd:blacklist")
    builder.button(text="🔇 Заглушённые", callback_data="cmd:muted")
    builder.button(text="💀 Мёртвые", callback_data="cmd:dead_channels")
    builder.button(text="🧹 Очистить", callback_data="cmd:cleanup")
    builder.button(text="🏠 Меню", callback_data="nav:main")
    builder.adjust(2, 2, 2, 1)
    return builder.as_markup()


def build_analytics_menu_kb():
    builder = InlineKeyboardBuilder()
    builder.button(text="📊 Статистика 7д", callback_data="cmd:stats:7")
    builder.button(text="📊 Статистика 30д", callback_data="cmd:stats:30")
    builder.button(text="📈 Тренды", callback_data="cmd:trends")
    builder.button(text="⚡ Health", callback_data="cmd:health")
    builder.button(text="🏠 Меню", callback_data="nav:main")
    builder.adjust(2, 2, 1)
    return builder.as_markup()


def build_settings_menu_kb():
    builder = InlineKeyboardBuilder()
    builder.button(text="⚙️ Параметры", callback_data="cmd:settings")
    builder.button(text="🔔 Подписки", callback_data="cmd:subscribe")
    builder.button(text="🔍 Сканировать", callback_data="cmd:scan")
    builder.button(text="⏸ Пауза/Возобновить", callback_data="cmd:pause")
    builder.button(text="🏠 Меню", callback_data="nav:main")
    builder.adjust(2, 2, 1)
    return builder.as_markup()


def back_kb(parent="main"):
    """Footer with Back/Home buttons. Use after any text response."""
    builder = InlineKeyboardBuilder()
    if parent != "main":
        builder.button(text="← Назад", callback_data=f"nav:{parent}")
    builder.button(text="🏠 Меню", callback_data="nav:main")
    builder.adjust(2 if parent != "main" else 1)
    return builder.as_markup()


# Render functions for each menu screen
_SEP = "─" * 22

MENU_TEXTS = {
    "main": f"🏠 <b>ГЛАВНОЕ МЕНЮ</b>\n{_SEP}\nВыбери раздел:",
    "giveaways": f"🎁 <b>РОЗЫГРЫШИ</b>\n{_SEP}\nПросмотр и поиск розыгрышей",
    "channels": f"📢 <b>КАНАЛЫ</b>\n{_SEP}\nУправление списками каналов",
    "analytics": f"📈 <b>АНАЛИТИКА</b>\n{_SEP}\nСтатистика и тренды",
    "settings": f"⚙️ <b>НАСТРОЙКИ</b>\n{_SEP}\nПараметры парсера и уведомлений",
}

MENU_KBS = {
    "main": build_main_menu_kb,
    "giveaways": build_giveaways_menu_kb,
    "channels": build_channels_menu_kb,
    "analytics": build_analytics_menu_kb,
    "settings": build_settings_menu_kb,
}


async def show_menu(message, section="main", edit=False):
    """Show a menu screen. Use edit=True to update existing message."""
    text = MENU_TEXTS.get(section, MENU_TEXTS["main"])
    kb = MENU_KBS.get(section, build_main_menu_kb)()
    if edit:
        try:
            await message.edit_text(text, reply_markup=kb)
            return
        except Exception:
            pass
    await message.answer(text, reply_markup=kb)


@router.message(Command("start"))
async def cmd_start(message: types.Message):
    # Show reply keyboard once, then main menu
    await message.answer(
        f"🎁 <b>GIVEAWAY PARSER</b>\n{_SEP}\nПарсим розыгрыши · Скорим · Уведомляем",
        reply_markup=MAIN_KEYBOARD,
    )
    await show_menu(message, "main")


@router.message(Command("menu"))
async def cmd_menu(message: types.Message):
    await show_menu(message, "main")


@router.message(Command("status"))
async def cmd_status(message: types.Message):
    stats = await database.get_stats()
    muted = len(await database.get_muted_channels())
    whitelisted = len(await database.get_whitelisted())
    blacklisted = len(await database.get_blacklisted())

    import rates
    ton_r = rates.get_rate("TON_RUB")
    usd_r = rates.get_rate("USD_RUB")

    uptime = notifier._main_ref.get_uptime() if notifier._main_ref else "?"
    is_paused = notifier._main_ref.is_paused() if notifier._main_ref else False

    top_prize_str = analyzer.fmt_prize(stats["top_prize"]) if stats["top_prize"] > 0 else "—"
    total_prize_str = analyzer.fmt_prize(stats["total_prize_rub"]) if stats["total_prize_rub"] > 0 else "—"
    avg_prize_str = analyzer.fmt_prize(stats["avg_prize_rub"]) if stats["avg_prize_rub"] > 0 else "—"

    # Type breakdown with emojis
    type_parts = []
    for t, cnt in sorted(stats.get("type_counts", {}).items(), key=lambda x: -x[1]):
        emoji = analyzer.TYPE_EMOJI.get(t, "🏷")
        label = analyzer.TYPE_LABELS.get(t, t)
        type_parts.append(f"{emoji} {label}: <b>{cnt}</b>")

    status_emoji = "⏸" if is_paused else "🟢"
    ch_bar = analyzer.progress_bar(stats['joined'], stats['channels'])

    text_out = (
        f"{status_emoji} <b>GIVEAWAY PARSER</b>\n{_SEP}\n"
        f"⏱ <code>{uptime}</code>\n"
        f"\n"
        f"<b>📢 Каналы</b>  {stats['joined']}/{stats['channels']}\n"
        f"<code>{ch_bar}</code>\n"
        f"⭐ {whitelisted}  ·  🚫 {blacklisted}  ·  🔇 {muted}  ·  ⚠️ {stats['errored']}\n"
        f"\n"
        f"<b>🎁 Розыгрыши</b>\n"
        f"📦 Всего: <b>{stats['giveaways']}</b>  ·  🟢 Активно: <b>{stats['active']}</b>\n"
        f"📅 За 24ч: <b>{stats['today']}</b>  ·  🏷 Native: <b>{stats['native_count']}</b>\n"
        f"\n"
        f"<b>💰 Призы</b>\n"
        f"🏆 Макс: {top_prize_str}  ·  💵 Сумма: {total_prize_str}\n"
        f"📊 Средний: {avg_prize_str}  ·  📈 Score: {stats['avg_score']:.0f}\n"
        f"\n"
        + "\n".join(type_parts) + "\n"
        f"\n"
        f"💱 <code>TON={ton_r:.0f}₽  USD={usd_r:.0f}₽</code>\n"
        f"🎯 <code>Порог={config.SCORE_THRESHOLD}  Приз≥{config.MIN_PRIZE_RUB}₽</code>"
    )
    await message.answer(text_out, reply_markup=back_kb("main"))


@router.message(Command("stats"))
async def cmd_stats(message: types.Message):
    args = message.text.split()[1:] if message.text else []
    period = args[0] if args else "7d"

    # Parse period: "7d", "30d", "24h", "1d"
    days = 7
    if period.endswith("d") and period[:-1].isdigit():
        days = int(period[:-1])
    elif period.endswith("h") and period[:-1].isdigit():
        days = max(1, int(period[:-1]) // 24) or 1
    elif period.isdigit():
        days = int(period)
    days = min(days, 365)

    stats = await database.get_stats_for_period(days)

    total_str = analyzer.fmt_prize(stats["total_prize_rub"]) if stats["total_prize_rub"] > 0 else "—"
    avg_str = analyzer.fmt_prize(stats["avg_prize_rub"]) if stats["avg_prize_rub"] > 0 else "—"
    top_str = analyzer.fmt_prize(stats["top_prize"]) if stats["top_prize"] > 0 else "—"

    # Type breakdown with emoji bars
    type_lines = []
    type_total = sum(stats.get("type_counts", {}).values()) or 1
    for t, cnt in sorted(stats.get("type_counts", {}).items(), key=lambda x: -x[1]):
        emoji = analyzer.TYPE_EMOJI.get(t, "🏷")
        bar = analyzer.progress_bar(cnt, type_total, width=8)
        type_lines.append(f"{emoji} <code>{bar}</code> {analyzer.TYPE_LABELS.get(t, t)}")

    lines = [
        f"📊 <b>СТАТИСТИКА  ·  {days} дн.</b>",
        "─" * 22,
        "",
        f"🎁 Розыгрышей: <b>{stats['count']}</b>",
        f"🏆 Макс: {top_str}  ·  💵 Сумма: {total_str}",
        f"📊 Средний: {avg_str}  ·  📈 Score: {stats['avg_score']:.0f}",
    ]

    if type_lines:
        lines.append("")
        lines.append("<b>По типам:</b>")
        lines.extend(type_lines)

    if stats.get("top_channels"):
        lines.append("")
        lines.append("<b>🏅 Топ каналов:</b>")
        medals = ["🥇", "🥈", "🥉", "4.", "5."]
        for i, ch in enumerate(stats["top_channels"][:5]):
            lines.append(f"{medals[i]} {ch['title']} — <b>{ch['count']}</b>")

    # Period selector
    builder = InlineKeyboardBuilder()
    for d in [1, 7, 30, 90]:
        label = f"{'✅ ' if d == days else ''}{d}д"
        builder.button(text=label, callback_data=f"cmd:stats:{d}")
    builder.adjust(4)

    await message.answer("\n".join(lines), reply_markup=builder.as_markup())


@router.message(Command("recent"))
async def cmd_recent(message: types.Message):
    args = message.text.split()[1:] if message.text else []
    page = int(args[0]) if args and args[0].isdigit() else 1
    await _send_recent_page(message, page, filt="all")


# Filter labels and config
RECENT_FILTERS = {
    "all":     ("Все",       {}),
    "1h":      ("1ч",        {"hours": 1}),
    "6h":      ("6ч",        {"hours": 6}),
    "24h":     ("24ч",       {"hours": 24}),
    "7d":      ("7д",        {"hours": 168}),
    "prize":   ("💰 С призом", {"with_prize": True}),
    "native":  ("📦 Native",   {"gtype": "native"}),
}


async def _send_recent_page(message, page=1, per_page=5, filt="all", edit=False):
    offset = (page - 1) * per_page
    label, kwargs = RECENT_FILTERS.get(filt, RECENT_FILTERS["all"])
    giveaways = await database.get_recent(per_page + 1, offset, **kwargs)
    has_more = len(giveaways) > per_page
    giveaways = giveaways[:per_page]

    lines = [
        f"📬 <b>ПОСЛЕДНИЕ</b>  ·  {label}  ·  стр. {page}",
        "─" * 22,
        "",
    ]
    if not giveaways:
        lines.append("<i>Пока ничего не найдено</i>")
    for g in giveaways:
        ch = g.get("channel_title") or g.get("channel_username") or g.get("ch_username", "?")
        prize = g.get("prize_text") or "не указан"
        gtype = g.get("type", "")
        type_emoji = analyzer.TYPE_EMOJI.get(gtype, "🏷")
        time_str = analyzer.time_ago(g.get("found_at", 0))
        score = g.get("score", 0)
        prize_rub = g.get("prize_amount_rub", 0) or 0
        tier = analyzer.prize_tier(prize_rub)
        score_vis = analyzer.score_bar(score)
        username = g.get("channel_username") or g.get("ch_username", "")
        msg_link = f"https://t.me/{username}/{g['message_id']}" if username else ""

        line = f"{tier} {type_emoji} <b>{ch}</b>  ·  {time_str}"
        if msg_link:
            line = f'{tier} {type_emoji} <a href="{msg_link}"><b>{ch}</b></a>  ·  {time_str}'
        lines.append(line)
        lines.append(f"    💰 {prize}  ·  <code>{score_vis}</code> {score:.0f}")

    builder = InlineKeyboardBuilder()
    # Filter row: highlight current filter
    for fk, (flabel, _) in RECENT_FILTERS.items():
        text = f"• {flabel} •" if fk == filt else flabel
        builder.button(text=text, callback_data=f"recent_filt:{fk}:1")
    # Pagination row
    if page > 1:
        builder.button(text="← Назад", callback_data=f"recent_filt:{filt}:{page - 1}")
    if has_more:
        builder.button(text="Далее →", callback_data=f"recent_filt:{filt}:{page + 1}")
    # Menu navigation
    builder.button(text="🏠 Меню", callback_data="nav:main")

    # Layout: 4 filter buttons per row, then pagination, then menu
    filter_count = len(RECENT_FILTERS)
    nav_count = (1 if page > 1 else 0) + (1 if has_more else 0)
    if filter_count == 7:
        rows = [4, 3]
    else:
        rows = [filter_count]
    if nav_count > 0:
        rows.append(nav_count)
    rows.append(1)  # Menu button alone on last row
    builder.adjust(*rows)

    text_out = "\n".join(lines)
    if edit:
        try:
            await message.edit_text(text_out, reply_markup=builder.as_markup(), disable_web_page_preview=True)
            return
        except Exception:
            pass
    await message.answer(text_out, reply_markup=builder.as_markup(), disable_web_page_preview=True)


@router.message(Command("active"))
async def cmd_active(message: types.Message):
    args = message.text.split()[1:] if message.text else []
    page = int(args[0]) if args and args[0].isdigit() else 1
    await _send_active_page(message, page)


async def _send_active_page(message, page=1, per_page=5):
    offset = (page - 1) * per_page
    giveaways = await database.get_active_giveaways(per_page + 1, offset)
    has_more = len(giveaways) > per_page
    giveaways = giveaways[:per_page]

    if not giveaways:
        await message.answer("Нет активных розыгрышей")
        return

    lines = [
        f"🟢 <b>АКТИВНЫЕ</b>  ·  стр. {page}",
        "─" * 22,
        "",
    ]
    for g in giveaways:
        ch = g.get("channel_title") or g.get("ch_username", "?")
        prize = g.get("prize_text") or "не указан"
        gtype = g.get("type", "")
        type_emoji = analyzer.TYPE_EMOJI.get(gtype, "🏷")
        prize_rub = g.get("prize_amount_rub", 0) or 0
        tier = analyzer.prize_tier(prize_rub)
        username = g.get("channel_username") or g.get("ch_username", "")
        msg_link = f"https://t.me/{username}/{g['message_id']}" if username else ""

        line = f"{tier} {type_emoji} <b>{ch}</b>"
        if msg_link:
            line = f'{tier} {type_emoji} <a href="{msg_link}"><b>{ch}</b></a>'
        lines.append(line)

        details = f"    💰 {prize}"
        if g.get("end_date") and g["end_date"] > 0:
            details += f"  ·  ⏰ {analyzer.time_until(g['end_date'])}"
        lines.append(details)

    builder = InlineKeyboardBuilder()
    if page > 1:
        builder.button(text="← Назад", callback_data=f"page:active:{page - 1}")
    if has_more:
        builder.button(text="Далее →", callback_data=f"page:active:{page + 1}")
    builder.adjust(2)

    await message.answer("\n".join(lines), reply_markup=builder.as_markup(), disable_web_page_preview=True)


@router.message(Command("expiring"))
async def cmd_expiring(message: types.Message):
    args = message.text.split()[1:] if message.text else []
    hours = int(args[0]) if args and args[0].isdigit() else 6

    giveaways = await database.get_expiring_soon(hours=hours)
    if not giveaways:
        await message.answer(f"Нет розыгрышей, завершающихся в ближайшие {hours} ч")
        return

    lines = [
        f"⏰ <b>СКОРО ЗАВЕРШАТСЯ  ·  {len(giveaways)}</b>",
        "─" * 22,
        "",
    ]
    for g in giveaways:
        ch = g.get("channel_title") or g.get("ch_username", "?")
        prize = g.get("prize_text") or "не указан"
        prize_rub = g.get("prize_amount_rub", 0) or 0
        tier = analyzer.prize_tier(prize_rub)
        time_left = analyzer.time_until(g.get("end_date", 0)) if g.get("end_date") else "?"
        lines.append(f"{tier} <b>{ch}</b>")
        lines.append(f"    💰 {prize}  ·  ⏰ {time_left}")

    await message.answer("\n".join(lines))


@router.message(Command("top"))
async def cmd_top(message: types.Message):
    args = message.text.split()[1:] if message.text else []
    limit = int(args[0]) if args and args[0].isdigit() else 5
    limit = min(limit, 20)

    giveaways = await database.get_top_prizes(limit)
    if not giveaways:
        await message.answer("Нет розыгрышей с указанным призом")
        return

    lines = [
        f"🏆 <b>ТОП ПРИЗОВ</b>",
        "─" * 22,
        "",
    ]
    medals = ["🥇", "🥈", "🥉"]
    for i, g in enumerate(giveaways, 1):
        ch = g.get("channel_title") or g.get("ch_username", "?")
        prize = g.get("prize_text", "?")
        rub = g.get("prize_amount_rub", 0)
        rub_str = f"  ·  {analyzer.fmt_prize(rub)}" if rub > 0 else ""
        tier = analyzer.prize_tier(rub)
        medal = medals[i - 1] if i <= 3 else f"{i}."
        lines.append(f"{medal} {tier} <b>{ch}</b>")
        lines.append(f"    💰 {prize}{rub_str}")

    await message.answer("\n".join(lines))


@router.message(Command("search"))
async def cmd_search(message: types.Message):
    query = message.text.partition(" ")[2].strip()
    if not query:
        await message.answer("Используйте: /search <запрос>")
        return

    giveaways = await database.search_giveaways(query, limit=10)
    if not giveaways:
        await message.answer(f"Ничего не найдено по запросу «{query}»")
        return

    for g in giveaways:
        ch = g.get("channel_title") or g.get("ch_username", "?")
        prize = g.get("prize_text") or "не указан"
        time_str = analyzer.time_ago(g.get("found_at", 0))
        url = g.get("url", "")

        lines = [
            f"🔥 <b>{ch}</b> | {time_str}",
            f"💰 {prize}",
        ]
        if url:
            lines.append(f'🔗 <a href="{url}">Участвовать</a>')

        await message.answer("\n".join(lines))
        await asyncio.sleep(0.3)


async def cmd_search_help(message: types.Message):
    await message.answer("Используйте: /search <запрос>\n\nПримеры:\n/search iPhone\n/search 1000 TON\n/search розыгрыш Premium")


@router.message(Command("channels"))
async def cmd_channels(message: types.Message):
    args = message.text.split()[1:] if message.text else []
    page = int(args[0]) if args and args[0].isdigit() else 1
    per_page = 10
    offset = (page - 1) * per_page

    channels = await database.get_all_channels(limit=per_page, offset=offset)
    total = await database.get_channel_count()

    if not channels:
        await message.answer("Нет отслеживаемых каналов. Используйте /discover чтобы найти каналы.")
        return

    lines = [
        f"📢 <b>КАНАЛЫ  ·  {total}</b>  ·  стр. {page}",
        "─" * 22,
        "",
    ]
    for ch in channels:
        username = ch.get("username") or ""
        title = ch.get("title") or "Без названия"
        subs = ch.get("subscriber_count", 0) or 0
        subs_str = analyzer.fmt_subs(subs) if subs else "?"
        rep = ch.get("reputation_score", 50) or 50
        gw_count = ch.get("giveaway_count", 0) or 0
        is_wl = ch.get("is_whitelisted", 0)
        is_bl = ch.get("is_blacklisted", 0)
        is_joined = ch.get("is_joined", 0)
        err_count = ch.get("error_count", 0) or 0

        badges = []
        if is_wl:
            badges.append("⭐")
        if is_bl:
            badges.append("🚫")
        if is_joined:
            badges.append("✅")
        if err_count > 3:
            badges.append("⚠️")
        rep_emoji = "🟢" if rep >= 70 else "🟡" if rep >= 40 else "🔴"
        badges.append(rep_emoji)

        ch_display = f"@{username}" if username else title
        lines.append(
            f"{''.join(badges)} <b>{ch_display}</b> — {subs_str} подп. | {gw_count} роз. | rep={rep:.0f}"
        )

    total_pages = max(1, (total + per_page - 1) // per_page)
    if total_pages > 1:
        lines.append(f"\n📄 Страница {page}/{total_pages}")

    builder = InlineKeyboardBuilder()
    if page > 1:
        builder.button(text="◀ Назад", callback_data=f"chpage:{page - 1}")
    if page < total_pages:
        builder.button(text="Вперед ▶", callback_data=f"chpage:{page + 1}")
    if page > 1 or page < total_pages:
        builder.adjust(2)

    try:
        await message.answer(
            "\n".join(lines),
            reply_markup=builder.as_markup() if (page > 1 or page < total_pages) else None,
        )
    except Exception as e:
        log.error(f"Channels command error: {e}")


@router.message(Command("muted"))
async def cmd_muted(message: types.Message):
    channels = await database.get_muted_channels()
    if not channels:
        await message.answer("Нет заглушенных каналов")
        return

    builder = InlineKeyboardBuilder()
    for ch in channels[:20]:
        title = ch.get("title") or f"Канал {ch['channel_id']}"
        builder.button(text=f"🔊 {title}", callback_data=f"unmute:{ch['channel_id']}")
    builder.adjust(1)

    await message.answer(
        f"<b>🔇 Заглушенные каналы ({len(channels)})</b>",
        reply_markup=builder.as_markup(),
    )


@router.message(Command("whitelist"))
async def cmd_whitelist(message: types.Message):
    channels = await database.get_whitelisted()
    if not channels:
        await message.answer("Нет каналов в whitelist. Используйте /recent чтобы найти каналы.")
        return

    builder = InlineKeyboardBuilder()
    for ch in channels[:20]:
        title = ch.get("title") or f"Канал {ch['channel_id']}"
        builder.button(text=f"❌ {title}", callback_data=f"whitelist:{ch['channel_id']}")
    builder.adjust(1)

    await message.answer(
        f"<b>⭐ Whitelist каналы ({len(channels)})</b> — всегда уведомлять",
        reply_markup=builder.as_markup(),
    )


@router.message(Command("blacklist"))
async def cmd_blacklist(message: types.Message):
    channels = await database.get_blacklisted()
    if not channels:
        await message.answer("Нет каналов в blacklist")
        return

    builder = InlineKeyboardBuilder()
    for ch in channels[:20]:
        title = ch.get("title") or f"Канал {ch['channel_id']}"
        builder.button(text=f"✅ {title}", callback_data=f"blacklist:{ch['channel_id']}")
    builder.adjust(1)

    await message.answer(
        f"<b>🚫 Blacklist каналы ({len(channels)})</b> — никогда не уведомлять",
        reply_markup=builder.as_markup(),
    )


@router.message(Command("banbot"))
async def cmd_banbot(message: types.Message):
    username = message.text.partition(" ")[2].strip().lstrip("@")
    if not username:
        await message.answer(
            "Используйте: <code>/banbot @username</code>\n"
            "Розыгрыши с участием через этого бота будут пропускаться."
        )
        return
    added = await database.add_banned_bot(username, reason="manual /banbot")
    if added:
        await message.answer(f"🚫 <b>@{username}</b> добавлен в бан-лист ботов")
    else:
        await message.answer(f"ℹ️ @{username} уже в бан-листе")


@router.message(Command("unbanbot"))
async def cmd_unbanbot(message: types.Message):
    username = message.text.partition(" ")[2].strip().lstrip("@")
    if not username:
        await message.answer("Используйте: <code>/unbanbot @username</code>")
        return
    removed = await database.remove_banned_bot(username)
    if removed:
        await message.answer(f"✅ <b>@{username}</b> удалён из бан-листа")
    else:
        await message.answer(f"ℹ️ @{username} не был в бан-листе")


@router.message(Command("banbots"))
async def cmd_banbots(message: types.Message):
    db_bots = await database.list_banned_bots()
    env_bots = list(config.BANNED_BOTS)

    lines = [f"🚫 <b>БАН-ЛИСТ БОТОВ  ·  {len(db_bots) + len(env_bots)}</b>", "─" * 22]

    if env_bots:
        lines.append(f"\n<b>Из .env</b> (статичные, {len(env_bots)})")
        for u in env_bots:
            lines.append(f"  • @{u}")

    if db_bots:
        lines.append(f"\n<b>Динамические</b> ({len(db_bots)})")
        for b in db_bots:
            lines.append(f"  • @{b['username']}  ·  <i>{b.get('reason', '') or '—'}</i>")
    else:
        lines.append("\n<i>Динамический список пуст. Добавляй через /banbot @user или кнопку «🚫 Забанен» в карточке.</i>")

    await message.answer("\n".join(lines))


@router.message(Command("mute"))
async def cmd_mute_channel(message: types.Message):
    username = message.text.partition(" ")[2].strip().lstrip("@")
    if not username:
        await message.answer("Используйте: /mute @username")
        return

    ch = await database.get_channel_by_username(username)
    if not ch:
        await message.answer(f"Канал @{username} не найден в базе")
        return

    channel_id = ch["channel_id"]
    title = ch.get("title") or f"@{username}"
    await database.mute_channel(channel_id, username=username, title=title)
    await database.update_channel_reputation(channel_id, "spam")
    await message.answer(f"🔇 Канал <b>{title}</b> заглушен")


@router.message(Command("unmute"))
async def cmd_unmute_channel(message: types.Message):
    username = message.text.partition(" ")[2].strip().lstrip("@")
    if not username:
        await message.answer("Используйте: /unmute @username")
        return

    ch = await database.get_channel_by_username(username)
    if not ch:
        await message.answer(f"Канал @{username} не найден в базе")
        return

    channel_id = ch["channel_id"]
    title = ch.get("title") or f"@{username}"
    await database.unmute_channel(channel_id)
    await message.answer(f"🔊 Канал <b>{title}</b> разглушен")


@router.message(Command("leave"))
async def cmd_leave(message: types.Message):
    username = message.text.partition(" ")[2].strip().lstrip("@")
    if not username:
        await message.answer("Используйте: /leave @username")
        return

    ch = await database.get_channel_by_username(username)
    if not ch:
        await message.answer(f"Канал @{username} не найден в базе")
        return

    channel_id = ch["channel_id"]
    title = ch.get("title") or f"@{username}"

    if notifier._main_ref and hasattr(notifier._main_ref, "client") and notifier._main_ref.client:
        try:
            from telethon.tl.functions.channels import LeaveChannelRequest
            await notifier._main_ref.client(LeaveChannelRequest(channel_id))
            await database.set_channel_joined(channel_id, False)
            await message.answer(f"🚪 Покинут канал <b>{title}</b>")
        except Exception as e:
            await message.answer(f"Не удалось покинуть: {e}")
    else:
        await message.answer("⚠️ Не могу покинуть — клиент не подключен")

    await database.toggle_blacklist(channel_id)


@router.message(Command("settings"))
async def cmd_settings(message: types.Message):
    await cmd_settings_impl(message)


async def cmd_settings_impl(message_or_callback_msg):
    builder = InlineKeyboardBuilder()

    builder.button(text=f"💰 Мин. приз: {config.MIN_PRIZE_RUB}₽", callback_data="noop")
    for val in [500, 1000, 2000, 5000]:
        builder.button(text=f"{val}₽", callback_data=f"set:MIN_PRIZE_RUB:{val}")

    builder.button(text=f"🎯 Порог: {config.SCORE_THRESHOLD}", callback_data="noop")
    for val in [15, 25, 35, 50]:
        builder.button(text=f"{val}", callback_data=f"set:SCORE_THRESHOLD:{val}")

    builder.button(text=f"📢 Мин. подписчики: {config.MIN_CHANNEL_SUBS}", callback_data="noop")
    for val in [100, 500, 1000, 5000]:
        builder.button(text=f"{val}", callback_data=f"set:MIN_CHANNEL_SUBS:{val}")

    builder.button(text=f"📬 Макс/мин: {config.NOTIFICATIONS_PER_MIN}", callback_data="noop")
    for val in [5, 10, 20, 50]:
        builder.button(text=f"{val}", callback_data=f"set:NOTIFICATIONS_PER_MIN:{val}")

    btn_label = "✅ Только с кнопкой" if config.REQUIRE_BUTTON else "❌ Все посты"
    builder.button(text=f"🔘 Фильтр: {btn_label}", callback_data="noop")
    builder.button(text="Только кнопки", callback_data="set:REQUIRE_BUTTON:1")
    builder.button(text="Все посты", callback_data="set:REQUIRE_BUTTON:0")

    # Type filters
    all_types = ["native", "webapp", "bot", "link", "text"]
    builder.button(text="🏷 Типы:", callback_data="noop")
    for t in all_types:
        emoji = analyzer.TYPE_EMOJI.get(t, "🏷")
        enabled = t in config.ALLOWED_TYPES
        marker = "✅" if enabled else "❌"
        builder.button(text=f"{marker} {emoji}", callback_data=f"toggle_type:{t}")

    builder.adjust(5, 5, 5, 3, 6)

    import rates
    ton_r = rates.get_rate("TON_RUB")
    usd_r = rates.get_rate("USD_RUB")
    btn_status = "✅ Только с кнопкой" if config.REQUIRE_BUTTON else "❌ Все посты"

    types_str = " ".join(
        f"{analyzer.TYPE_EMOJI.get(t, '🏷')}" for t in config.ALLOWED_TYPES
    ) or "все выкл."

    text = (
        f"⚙️ <b>НАСТРОЙКИ</b>\n"
        f"{'─' * 22}\n\n"
        f"💰 Мин. приз: <b>{config.MIN_PRIZE_RUB}₽</b>\n"
        f"🎯 Порог скоринга: <b>{config.SCORE_THRESHOLD}</b>\n"
        f"📢 Мин. подписчики: <b>{config.MIN_CHANNEL_SUBS}</b>\n"
        f"📬 Макс уведомлений/мин: <b>{config.NOTIFICATIONS_PER_MIN}</b>\n"
        f"🔘 Фильтр: <b>{btn_status}</b>\n"
        f"🏷 Типы: {types_str}\n"
        f"\n💱 <code>TON={ton_r:.0f}₽  USD={usd_r:.0f}₽</code>"
    )

    try:
        await message_or_callback_msg.edit_text(text, reply_markup=builder.as_markup())
    except Exception:
        await message_or_callback_msg.answer(text, reply_markup=builder.as_markup())


@router.message(Command("export"))
async def cmd_export(message: types.Message):
    args = message.text.split()[1:] if message.text else []
    days = int(args[0]) if args and args[0].isdigit() else 7

    giveaways = await database.get_recent(limit=500)
    cutoff = time.time() - days * 86400
    giveaways = [g for g in giveaways if g.get("found_at", 0) > cutoff]

    if not giveaways:
        await message.answer(f"Нет розыгрышей за последние {days} дней")
        return

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Channel", "Prize", "Prize_RUB", "Type", "Score", "URL", "Found_At", "End_Date"])

    for g in giveaways:
        ch = g.get("channel_title") or g.get("ch_username", "")
        writer.writerow([
            ch,
            g.get("prize_text", ""),
            g.get("prize_amount_rub", 0),
            g.get("type", ""),
            f"{g.get('score', 0):.0f}",
            g.get("url", ""),
            time.strftime("%Y-%m-%d %H:%M", time.localtime(g.get("found_at", 0))) if g.get("found_at") else "",
            time.strftime("%Y-%m-%d %H:%M", time.localtime(g["end_date"])) if g.get("end_date") else "",
        ])

    output.seek(0)
    csv_bytes = io.BytesIO(output.getvalue().encode("utf-8-sig"))

    from aiogram.types import BufferedInputFile
    doc = BufferedInputFile(csv_bytes.read(), filename=f"giveaways_{days}d.csv")
    await message.answer_document(doc, caption=f"📊 Экспорт розыгрышей за {days} дней ({len(giveaways)} шт.)")


@router.message(Command("purge_db"))
async def cmd_purge_db(message: types.Message):
    args = message.text.split()[1:] if message.text else []
    days = int(args[0]) if args and args[0].isdigit() else 30

    deleted = await database.cleanup_old_giveaways(max_age_days=days)
    await message.answer(f"🧹 Удалено {deleted} старых завершённых розыгрышей (>{days} дней)")


@router.message(Command("scan"))
async def cmd_scan(message: types.Message):
    if notifier._main_ref:
        notifier._main_ref.request_scan()
        await message.answer("🔍 Ретросканирование запущено!")
    else:
        await message.answer("❌ Ошибка: парсер не готов")


@router.message(Command("pause"))
async def cmd_pause(message: types.Message):
    if not notifier._main_ref:
        await message.answer("❌ Ошибка: парсер не готов")
        return
    if notifier._main_ref.is_paused():
        await message.answer("⏸ Парсер уже на паузе")
        return
    notifier._main_ref.set_paused(True)
    await message.answer("⏸ Парсер приостановлен. Розыгрыши не отслеживаются. /resume для возобновления.")


@router.message(Command("resume"))
async def cmd_resume(message: types.Message):
    if not notifier._main_ref:
        await message.answer("❌ Ошибка: парсер не готов")
        return
    if not notifier._main_ref.is_paused():
        await message.answer("▶ Парсер уже работает")
        return
    notifier._main_ref.set_paused(False)
    await message.answer("▶ Парсер возобновлён! Отслеживание розыгрышей активно.")


@router.message(Command("participate"))
async def cmd_participate(message: types.Message):
    args = message.text.split()[1:] if message.text else []
    if not args or not args[0].isdigit():
        await message.answer("Используйте: /participate <id розыгрыша>\n\nID видно в /recent или /active")
        return
    giveaway_id = int(args[0])
    g = await database.get_recent(1)
    await database.mark_participating(giveaway_id, 0, 0)
    await message.answer(f"🙋 Розыгрыш #{giveaway_id} отмечен: участвую!")


@router.message(Command("unparticipate"))
async def cmd_unparticipate(message: types.Message):
    args = message.text.split()[1:] if message.text else []
    if not args or not args[0].isdigit():
        await message.answer("Используйте: /unparticipate <id розыгрыша>")
        return
    giveaway_id = int(args[0])
    await database.unmark_participating(giveaway_id)
    await message.answer(f"❌ Участие в розыгрыше #{giveaway_id} отменено")


@router.message(Command("my"))
async def cmd_my_participations(message: types.Message):
    participating = await database.get_participating()
    if not participating:
        await message.answer("Вы ещё не отметили ни одного розыгрыша для участия")
        return

    active = [g for g in participating if not g.get("is_ended")]
    ended = [g for g in participating if g.get("is_ended")]

    lines = [
        f"🙋 <b>МОИ УЧАСТИЯ</b>",
        "─" * 22,
    ]
    if active:
        lines.append(f"\n🟢 <b>Активные ({len(active)})</b>")
        for g in active[:10]:
            ch = g.get("channel_title", "?")
            prize = g.get("prize_text") or "приз не указан"
            prize_rub = g.get("prize_amount_rub", 0) or 0
            tier = analyzer.prize_tier(prize_rub)
            time_left = f"  ·  ⏰ {analyzer.time_until(g.get('end_date', 0))}" if g.get("end_date") else ""
            lines.append(f"{tier} {ch} — {prize}{time_left}")

    if ended:
        lines.append(f"\n⬛ <b>Завершённые ({len(ended)})</b>")
        for g in ended[:5]:
            ch = g.get("channel_title", "?")
            prize = g.get("prize_text") or "приз"
            lines.append(f"▪️ {ch} — {prize}")

    await message.answer("\n".join(lines))


@router.message(Command("dead"))
async def cmd_dead_channels(message: types.Message):
    dead = await database.get_dead_channels(days=config.DEAD_CHANNEL_DAYS)
    if not dead:
        await message.answer(f"Нет мёртвых каналов (без постов >{config.DEAD_CHANNEL_DAYS} дней)")
        return

    builder = InlineKeyboardBuilder()
    for ch in dead[:20]:
        title = ch.get("title") or f"Канал {ch['channel_id']}"
        username = ch.get("username", "")
        ch_str = f"@{username}" if username else title
        builder.button(text=f"🚪 {ch_str}", callback_data=f"leave:{ch['channel_id']}")

    builder.adjust(1)

    await message.answer(
        f"<b>💀 Мёртвые каналы ({len(dead)})</b> — нет постов >{config.DEAD_CHANNEL_DAYS} дней\n"
        f"Нажмите чтобы покинуть и заблокировать:",
        reply_markup=builder.as_markup(),
    )


@router.message(Command("winners"))
async def cmd_winners(message: types.Message):
    stats = await database.get_participation_stats()

    total = stats["total"]
    ended = stats["ended"]
    active = stats["active"]
    total_prize = analyzer.fmt_prize(stats["total_prize_rub"]) if stats["total_prize_rub"] > 0 else "—"

    lines = [
        "🏆 <b>УЧАСТИЕ В РОЗЫГРЫШАХ</b>",
        "─" * 22,
        "",
        f"📊 Всего участий: <b>{total}</b>",
        f"🟢 Активных: <b>{active}</b>  ·  ✅ Завершённых: <b>{ended}</b>",
        f"💰 Сумма призов: {total_prize}",
    ]

    if total > 0 and ended > 0:
        # Simple display — we don't have win tracking yet
        lines.append(f"\n📈 <b>Статистика:</b> {ended}/{total} завершено")

    recent = stats.get("recent", [])
    if recent:
        lines.append("")
        lines.append("<b>📋 Последние участия:</b>")
        for p in recent[:7]:
            ch = p.get("channel_title") or "?"
            prize = p.get("prize_text") or "—"
            rub = p.get("prize_amount_rub", 0) or 0
            tier = analyzer.prize_tier(rub)
            is_ended = p.get("is_ended", 0)
            status = "✅" if is_ended else "🟢"
            username = p.get("channel_username", "")
            msg_id = p.get("message_id", 0)
            if username and msg_id:
                lines.append(f'{status} {tier} <a href="https://t.me/{username}/{msg_id}"><b>{ch}</b></a> — {prize}')
            else:
                lines.append(f"{status} {tier} <b>{ch}</b> — {prize}")

    await message.answer("\n".join(lines), disable_web_page_preview=True)


@router.message(Command("cleanup"))
async def cmd_cleanup(message: types.Message):
    dead = await database.get_dead_channels(
        days=config.AUTO_CLEANUP_DAYS,
        max_errors=config.AUTO_CLEANUP_MAX_ERRORS,
    )
    if not dead:
        await message.answer("✅ Нет мёртвых каналов для очистки")
        return

    lines = [
        f"🧹 <b>МЁРТВЫЕ КАНАЛЫ  ·  {len(dead)}</b>",
        "─" * 22,
        "",
    ]
    for ch in dead[:15]:
        username = ch.get("username", "")
        title = ch.get("title", "?")
        errors = ch.get("error_count", 0)
        last_scan = analyzer.time_ago(ch.get("last_scanned_at", 0))
        name = f"@{username}" if username else title
        lines.append(f"💀 {name}  ·  ⚠️ {errors} ош.  ·  🔍 {last_scan}")

    if len(dead) > 15:
        lines.append(f"\n... и ещё {len(dead) - 15}")

    builder = InlineKeyboardBuilder()
    builder.button(text=f"🧹 Очистить {len(dead)} каналов", callback_data="cleanup_dead:confirm")
    builder.button(text="❌ Отмена", callback_data="noop")
    builder.adjust(1)

    await message.answer("\n".join(lines), reply_markup=builder.as_markup())


@router.message(Command("trends"))
async def cmd_trends(message: types.Message):
    args = message.text.split()
    days = 7
    if len(args) > 1:
        try:
            days = int(args[1].rstrip("d"))
        except ValueError:
            pass
    days = min(max(days, 1), 90)

    data = await database.get_trends_data(days)

    def mini_bar(values, width=10):
        """Text sparkline bar."""
        if not values:
            return ""
        mx = max(values) or 1
        return "".join("▇" if v / mx > 0.7 else "▅" if v / mx > 0.4 else "▂" if v > 0 else "·" for v in values)

    # Daily chart
    daily_counts = [d["count"] for d in data["daily"]]
    daily_chart = mini_bar(daily_counts)
    daily_labels = "  ".join(d["day"][-5:] for d in data["daily"][-5:]) if data["daily"] else ""

    # Type distribution
    total = data["total_count"] or 1
    type_lines = []
    for t, cnt in sorted(data["types"].items(), key=lambda x: -x[1]):
        emoji = analyzer.TYPE_EMOJI.get(t, "🏷")
        pct = cnt / total * 100
        bar_len = max(1, int(pct / 5))
        type_lines.append(f"{emoji} {t}: {'█' * bar_len} {cnt} ({pct:.0f}%)")

    # Score distribution
    sd = data["score_dist"]
    sd_total = max(1, sd["high"] + sd["medium"] + sd["low"] + sd["below"])

    lines = [
        f"📊 <b>ТРЕНДЫ  ·  {days}d</b>",
        "─" * 22,
        "",
        f"📈 Всего: <b>{data['total_count']}</b>  ·  Ср. score: <b>{data['avg_score']:.0f}</b>",
        f"💰 Ср. приз: <b>{analyzer.fmt_prize(data['avg_prize'])}</b>  ·  Сумма: <b>{analyzer.fmt_prize(data['total_prize'])}</b>",
    ]

    if daily_chart:
        lines.append(f"\n<b>📅 По дням:</b>")
        lines.append(f"<code>{daily_chart}</code>")
        if daily_labels:
            lines.append(f"<code>{daily_labels}</code>")

    if type_lines:
        lines.append(f"\n<b>🏷 По типам:</b>")
        lines.extend(type_lines)

    lines.append(f"\n<b>🎯 Score:</b>")
    lines.append(f"🟢 ≥70: {sd['high']}  ·  🟡 40-69: {sd['medium']}  ·  🟠 25-39: {sd['low']}  ·  🔴 &lt;25: {sd['below']}")

    # Top channels
    if data["top_channels"]:
        lines.append(f"\n<b>🏆 Топ каналы:</b>")
        for i, ch in enumerate(data["top_channels"][:5], 1):
            name = f"@{ch['username']}" if ch.get("username") else ch.get("title", "?")
            max_p = analyzer.fmt_prize(ch.get("max_prize") or 0) if ch.get("max_prize") else "—"
            lines.append(f"{i}. <b>{name}</b> — {ch['count']} роз. · макс {max_p}")

    # Top prizes
    if data["top_prizes"]:
        lines.append(f"\n<b>💎 Топ призы:</b>")
        for p in data["top_prizes"][:3]:
            prize = p.get("prize_text") or analyzer.fmt_prize(p.get("prize_rub", 0))
            ch = f"@{p['username']}" if p.get("username") else p.get("title", "?")
            tier = analyzer.prize_tier(p.get("prize_rub", 0))
            lines.append(f"{tier} {prize} — {ch}")

    builder = InlineKeyboardBuilder()
    for d in [3, 7, 14, 30]:
        marker = "·" if d == days else ""
        builder.button(text=f"{marker}{d}d{marker}", callback_data=f"cmd:trends:{d}")
    builder.adjust(4)

    await message.answer("\n".join(lines), reply_markup=builder.as_markup(), disable_web_page_preview=True)


@router.message(Command("subscribe"))
async def cmd_subscribe(message: types.Message):
    user_id = message.from_user.id
    sub = await database.get_subscription(user_id)

    if sub:
        # Show current subscription
        status = "🟢 Активна" if sub.get("is_active") else "🔴 Приостановлена"
        min_prize = sub.get("min_prize_rub", 0) or 0
        min_score = sub.get("min_score", 0) or 0
        types = sub.get("types", "") or "все"
        only_native = "да" if sub.get("only_native") else "нет"

        lines = [
            "🔔 <b>ВАША ПОДПИСКА</b>",
            "─" * 22,
            "",
            f"📊 Статус: {status}",
            f"💰 Мин. приз: <b>{analyzer.fmt_prize(min_prize)}</b>" if min_prize else "💰 Мин. приз: <b>любой</b>",
            f"🎯 Мин. score: <b>{min_score:.0f}</b>" if min_score else "🎯 Мин. score: <b>любой</b>",
            f"🏷 Типы: <b>{types}</b>",
            f"🎰 Только native: <b>{only_native}</b>",
        ]

        builder = InlineKeyboardBuilder()
        if sub.get("is_active"):
            builder.button(text="⏸ Приостановить", callback_data="sub:toggle")
        else:
            builder.button(text="▶ Возобновить", callback_data="sub:toggle")
        builder.button(text="💰 Мин. приз", callback_data="sub:noop")
        for val in [0, 5000, 10000, 50000]:
            label = "любой" if val == 0 else f"{val // 1000}k₽"
            builder.button(text=label, callback_data=f"sub:prize:{val}")
        builder.button(text="🎯 Мин. score", callback_data="sub:noop")
        for val in [0, 25, 40, 60]:
            label = "любой" if val == 0 else str(val)
            builder.button(text=label, callback_data=f"sub:score:{val}")
        native_label = "✅ Native only" if sub.get("only_native") else "❌ Native only"
        builder.button(text=native_label, callback_data="sub:native")
        builder.button(text="🗑 Удалить подписку", callback_data="sub:delete")
        builder.adjust(1, 1, 4, 1, 4, 1, 1)

        await message.answer("\n".join(lines), reply_markup=builder.as_markup())
    else:
        # Create default subscription
        await database.save_subscription(user_id)
        await message.answer(
            f"🔔 <b>Подписка создана!</b>\n{_SEP}\n\n"
            "Вы будете получать уведомления о новых розыгрышах.\n"
            "Используйте /subscribe чтобы настроить фильтры.",
        )


@router.message(Command("discover"))
async def cmd_discover(message: types.Message):
    if notifier._main_ref:
        notifier._main_ref.request_discover()
        await message.answer("🔍 Поиск новых каналов запущен!")
    else:
        await message.answer("❌ Ошибка: парсер не готов")


@router.message(Command("channel"))
async def cmd_channel(message: types.Message):
    username = message.text.partition(" ")[2].strip().lstrip("@")
    if not username:
        await message.answer("Используйте: /channel @username")
        return
    ch = await database.get_channel_by_username(username)
    if not ch:
        await message.answer(f"Канал @{username} не найден в базе")
        return

    analytics = await database.get_channel_analytics(ch["channel_id"])

    subs = analyzer.fmt_subs(ch.get("subscriber_count", 0))
    rep = ch.get("reputation_score", 50) or 50
    rep_bar = analyzer.score_bar(rep)
    valid = ch.get("valid_giveaways", 0) or 0
    spam = ch.get("spam_posts", 0) or 0
    errors = ch.get("error_count", 0) or 0
    last_scan = analyzer.time_ago(ch.get("last_scanned_at", 0))

    # Status badges
    badges = []
    if ch.get("is_joined"):
        badges.append("✅")
    if ch.get("is_whitelisted"):
        badges.append("⭐")
    if ch.get("is_blacklisted"):
        badges.append("🚫")
    badge_str = " ".join(badges) if badges else ""

    # Prize stats
    max_prize = analyzer.fmt_prize(analytics["max_prize_rub"]) if analytics["max_prize_rub"] > 0 else "—"
    avg_prize = analyzer.fmt_prize(analytics["avg_prize_rub"]) if analytics["avg_prize_rub"] > 0 else "—"
    total_prize = analyzer.fmt_prize(analytics["total_prize_rub"]) if analytics["total_prize_rub"] > 0 else "—"

    # Type breakdown
    type_parts = []
    for t, cnt in sorted(analytics.get("type_counts", {}).items(), key=lambda x: -x[1]):
        emoji = analyzer.TYPE_EMOJI.get(t, "🏷")
        type_parts.append(f"{emoji} {cnt}")

    lines = [
        f"📢 <b>@{username}</b>  {badge_str}",
        f"<b>{ch.get('title', '—')}</b>",
        "─" * 22,
        "",
        f"👥 {subs} подп.  ·  🔍 {last_scan}",
        f"<code>{rep_bar}</code>  Репутация: {rep:.0f}/100",
        "",
        f"<b>📊 Розыгрыши</b>",
        f"📦 Всего: <b>{analytics['total_giveaways']}</b>  ·  🟢 Активных: <b>{analytics['active_giveaways']}</b>",
        f"✅ Валидных: <b>{valid}</b>  ·  🚫 Спам: <b>{spam}</b>  ·  ⚠️ Ошибок: {errors}",
    ]

    if type_parts:
        lines.append(f"🏷 Типы: {' · '.join(type_parts)}")

    lines.append("")
    lines.append("<b>💰 Призы</b>")
    lines.append(f"🏆 Макс: {max_prize}  ·  📊 Средний: {avg_prize}")
    lines.append(f"💵 Сумма: {total_prize}  ·  📈 Ср. score: {analytics['avg_score']:.0f}")

    if analytics.get("participated"):
        lines.append(f"\n🙋 Вы участвовали в {analytics['participated']} розыгрышах")

    # Recent giveaways
    if analytics.get("recent"):
        lines.append("")
        lines.append("<b>📋 Последние:</b>")
        for g in analytics["recent"][:3]:
            prize = g.get("prize_text") or "—"
            ended = "✅" if g.get("is_ended") else "🟢"
            time_str = analyzer.time_ago(g.get("found_at", 0))
            lines.append(f"{ended} {prize}  ·  {time_str}")

    builder = InlineKeyboardBuilder()
    ch_id = ch["channel_id"]
    if ch.get("is_whitelisted"):
        builder.button(text="⭐ Убрать из WL", callback_data=f"whitelist:{ch_id}")
    else:
        builder.button(text="⭐ Whitelist", callback_data=f"whitelist:{ch_id}")
    if ch.get("is_blacklisted"):
        builder.button(text="🚫 Убрать из BL", callback_data=f"blacklist:{ch_id}")
    else:
        builder.button(text="🚫 Blacklist", callback_data=f"blacklist:{ch_id}")
    builder.button(text="🔇 Mute", callback_data=f"mute:{ch_id}")
    builder.adjust(2, 1)

    await message.answer("\n".join(lines), reply_markup=builder.as_markup())


@router.message(Command("help"))
async def cmd_help(message: types.Message):
    text = (
        f"❓ <b>СПРАВКА</b>\n{_SEP}\n"
        "\n"
        "<b>Навигация</b>\n"
        "Используй <code>/menu</code> или ☰ внизу.\n"
        "Все разделы — через inline-кнопки.\n"
        "\n"
        "<b>Быстрые команды</b>\n"
        "<code>/recent</code> — последние розыгрыши\n"
        "<code>/active</code> — активные\n"
        "<code>/top</code> — топ призов\n"
        "<code>/search запрос</code> — поиск\n"
        "<code>/channel @name</code> — статистика канала\n"
        "<code>/mute @name</code>  ·  <code>/unmute @name</code>\n"
        "<code>/leave @name</code> — покинуть канал\n"
        "<code>/stats 30d</code> — статистика за период\n"
        "<code>/export 7</code> — экспорт за N дней\n"
        "\n"
        "<b>На карточке розыгрыша</b>\n"
        "🎯 <b>Участвовать</b> — переход к розыгрышу\n"
        "🙋 <b>Я участвую</b> — бот отследит результат\n"
        "📊 <b>Канал</b> — статистика канала\n"
        "⭐ <b>В избранное</b>  ·  🔇 <b>Mute</b>  ·  🚫 <b>BL</b>\n"
        "\n"
        f"🔔 <i>Native — авто-участие при score ≥ {config.AUTO_PARTICIPATE_MIN_SCORE:.0f}</i>"
    )
    await message.answer(text, reply_markup=back_kb("main"))


@router.message(Command("health"))
async def cmd_health(message: types.Message):
    import os
    import psutil
    try:
        import main as _main
        h = _main.health_stats()
    except Exception:
        h = {}

    uptime_sec = time.time() - h.get("start_time", time.time())
    days = int(uptime_sec // 86400)
    hours = int((uptime_sec % 86400) // 3600)
    mins = int((uptime_sec % 3600) // 60)
    uptime_str = f"{days}d {hours}h {mins}m" if days else f"{hours}h {mins}m"

    # Process info
    proc = psutil.Process(os.getpid())
    mem_mb = proc.memory_info().rss / 1024 / 1024
    cpu_pct = proc.cpu_percent(interval=0.1)
    threads = proc.num_threads()

    # DB stats
    db = await database.get_db()
    total_gw = (await (await db.execute("SELECT COUNT(*) FROM giveaways")).fetchone())[0]
    active_gw = (await (await db.execute("SELECT COUNT(*) FROM giveaways WHERE is_ended = 0")).fetchone())[0]
    total_ch = (await (await db.execute("SELECT COUNT(*) FROM channels")).fetchone())[0]
    joined_ch = (await (await db.execute("SELECT COUNT(*) FROM channels WHERE is_joined = 1")).fetchone())[0]

    # Recent activity
    hour_ago = time.time() - 3600
    gw_last_hour = (await (await db.execute(
        "SELECT COUNT(*) FROM giveaways WHERE found_at > ?", (hour_ago,)
    )).fetchone())[0]
    day_ago = time.time() - 86400
    gw_last_day = (await (await db.execute(
        "SELECT COUNT(*) FROM giveaways WHERE found_at > ?", (day_ago,)
    )).fetchone())[0]

    # Error count from channels
    err_channels = (await (await db.execute(
        "SELECT COUNT(*) FROM channels WHERE error_count > 0"
    )).fetchone())[0]
    total_errors = (await (await db.execute(
        "SELECT SUM(error_count) FROM channels"
    )).fetchone())[0] or 0

    # DB file size
    db_size_mb = 0
    try:
        db_path = config.DB_PATH if hasattr(config, "DB_PATH") else "giveaways.db"
        db_size_mb = os.path.getsize(db_path) / 1024 / 1024
    except Exception:
        pass

    status = "🟢" if gw_last_hour > 0 or uptime_sec < 7200 else "🟡" if gw_last_day > 0 else "🔴"

    lines = [
        f"{status} <b>HEALTH CHECK</b>",
        "─" * 22,
        "",
        f"⏱ Uptime: <b>{uptime_str}</b>",
        f"💾 RAM: <b>{mem_mb:.0f} MB</b>  ·  CPU: <b>{cpu_pct:.1f}%</b>  ·  Threads: {threads}",
        f"📁 DB: <b>{db_size_mb:.1f} MB</b>",
        "",
        f"<b>📊 База</b>",
        f"📦 Розыгрышей: <b>{total_gw}</b>  ·  🟢 Активных: <b>{active_gw}</b>",
        f"📢 Каналов: <b>{total_ch}</b>  ·  Joined: <b>{joined_ch}</b>",
        "",
        f"<b>⚡ Активность</b>",
        f"🕐 За час: <b>{gw_last_hour}</b>  ·  📅 За день: <b>{gw_last_day}</b>",
        "",
        f"<b>⚠️ Ошибки</b>",
        f"Каналов с ошибками: {err_channels}  ·  Всего: {total_errors}",
    ]

    last_err = h.get("last_error", "")
    if last_err:
        lines.append(f"Последняя: <code>{last_err[:80]}</code>")

    await message.answer("\n".join(lines))


@router.message(lambda msg: msg.text in _BUTTON_MAP)
async def handle_keyboard_button(message: types.Message):
    """Route reply keyboard button presses to the corresponding command handler."""
    cmd_name = _BUTTON_MAP[message.text]
    if cmd_name == "menu":
        await show_menu(message, "main")
        return
    handler_map = {
        "status": cmd_status,
        "recent": cmd_recent,
        "top": cmd_top,
    }
    handler = handler_map.get(cmd_name)
    if handler:
        await handler(message)
