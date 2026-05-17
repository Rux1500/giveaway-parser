"""Telegram bot callback query handlers"""

import logging
from types import SimpleNamespace

from aiogram import types, F
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
import database
import notifier
from notifier import router

log = logging.getLogger("notifier")


@router.callback_query(F.data.startswith("mute:"))
async def cb_mute(callback: types.CallbackQuery):
    channel_id = int(callback.data.split(":")[1])
    ch = await database.get_channel(channel_id)
    username = ch.get("username", "") if ch else ""
    title = ch.get("title", "") if ch else ""
    await database.mute_channel(channel_id, username=username, title=title)
    await database.update_channel_reputation(channel_id, "spam")
    await callback.answer("🔇 Канал заглушен", show_alert=True)
    try:
        text = callback.message.text or callback.message.caption or ""
        await callback.message.edit_text(f"{text}\n🔇 <i>Заглушен</i>", reply_markup=None)
    except Exception:
        pass


@router.callback_query(F.data == "ignore")
async def cb_ignore(callback: types.CallbackQuery):
    await callback.answer()
    try:
        text = callback.message.text or callback.message.caption or ""
        await callback.message.edit_text(text, reply_markup=None)
    except Exception:
        pass


@router.callback_query(F.data.startswith("nav:"))
async def cb_navigate(callback: types.CallbackQuery):
    """Navigate to a menu section by editing the current message."""
    section = callback.data.split(":", 1)[1] if ":" in callback.data else "main"
    await callback.answer()
    from bot_commands import show_menu
    await show_menu(callback.message, section, edit=True)


@router.callback_query(F.data.startswith("recent_filt:"))
async def cb_recent_filter(callback: types.CallbackQuery):
    """Handle filter button presses on /recent."""
    parts = callback.data.split(":")
    if len(parts) < 3:
        await callback.answer()
        return
    filt = parts[1]
    try:
        page = int(parts[2])
    except ValueError:
        page = 1
    await callback.answer()
    # Lazy import to avoid circular dependency
    from bot_commands import _send_recent_page
    await _send_recent_page(callback.message, page=page, filt=filt, edit=True)


@router.callback_query(F.data.startswith("chinfo:"))
async def cb_channel_info(callback: types.CallbackQuery):
    """Quick channel stats popup."""
    channel_id = int(callback.data.split(":")[1])
    ch = await database.get_channel(channel_id)
    if not ch:
        await callback.answer("⚠️ Канал не найден", show_alert=True)
        return

    analytics = await database.get_channel_analytics(channel_id)
    title = ch.get("title", "?")
    username = ch.get("username", "")
    subs = ch.get("subscriber_count", 0) or 0
    rep = ch.get("reputation_score", 50) or 50

    text_lines = [
        f"📢 {title}",
        f"@{username}" if username else "",
        f"👥 {subs:,} подписчиков",
        f"⭐ Репутация: {rep}/100",
        "",
        f"📦 Розыгрышей: {analytics.get('total_giveaways', 0)}",
        f"✅ Валидных: {analytics.get('valid_giveaways', 0)}",
        f"🚫 Спам: {analytics.get('spam_posts', 0)}",
    ]
    if analytics.get("avg_score"):
        text_lines.append(f"📈 Средний score: {analytics['avg_score']:.0f}")

    msg = "\n".join(line for line in text_lines if line)
    await callback.answer(msg, show_alert=True)


@router.callback_query(F.data.startswith("unmute:"))
async def cb_unmute(callback: types.CallbackQuery):
    channel_id = int(callback.data.split(":")[1])
    await database.unmute_channel(channel_id)
    await callback.answer("🔊 Канал разглушен", show_alert=True)
    await _refresh_muted_message(callback.message)


@router.callback_query(F.data.startswith("whitelist:"))
async def cb_whitelist(callback: types.CallbackQuery):
    channel_id = int(callback.data.split(":")[1])
    new_val = await database.toggle_whitelist(channel_id)
    status = "добавлен в whitelist" if new_val else "убран из whitelist"
    await callback.answer(f"{'✅' if new_val else '❌'} {status}", show_alert=True)
    await _refresh_whitelist_message(callback.message)


@router.callback_query(F.data.startswith("blacklist:"))
async def cb_blacklist(callback: types.CallbackQuery):
    channel_id = int(callback.data.split(":")[1])
    new_val = await database.toggle_blacklist(channel_id)
    status = "добавлен в blacklist" if new_val else "убран из blacklist"
    await callback.answer(f"{'🚫' if new_val else '✅'} {status}", show_alert=True)
    await _refresh_blacklist_message(callback.message)


@router.callback_query(F.data.startswith("leave:"))
async def cb_leave(callback: types.CallbackQuery):
    channel_id = int(callback.data.split(":")[1])
    ch = await database.get_channel(channel_id)
    title = ch.get("title", f"Канал {channel_id}") if ch else f"Канал {channel_id}"

    if notifier._main_ref and hasattr(notifier._main_ref, "client") and notifier._main_ref.client:
        try:
            from telethon.tl.functions.channels import LeaveChannelRequest
            await notifier._main_ref.client(LeaveChannelRequest(channel_id))
            await database.set_channel_joined(channel_id, False)
            await database.toggle_blacklist(channel_id)
            await callback.answer(f"🚪 Покинут: {title}", show_alert=True)
        except Exception as e:
            await callback.answer(f"Ошибка: {e}", show_alert=True)
    else:
        await callback.answer("⚠️ Клиент не подключен", show_alert=True)


@router.callback_query(F.data.startswith("participate:"))
async def cb_participate(callback: types.CallbackQuery):
    parts = callback.data.split(":")
    if len(parts) >= 3:
        giveaway_id = int(parts[1])
        channel_id = int(parts[2]) if len(parts) > 2 else 0
        message_id = int(parts[3]) if len(parts) > 3 else 0
        await database.mark_participating(giveaway_id, channel_id, message_id)
    await callback.answer("🙋 Отмечено: участвую!", show_alert=True)
    try:
        text = callback.message.text or callback.message.caption or ""
        await callback.message.edit_text(f"{text}\n🙋 <i>Участвую</i>", reply_markup=None)
    except Exception:
        pass


@router.callback_query(F.data.startswith("set:"))
async def cb_set(callback: types.CallbackQuery):
    parts = callback.data.split(":")
    if len(parts) == 3:
        key, value = parts[1], parts[2]
        await database.save_setting(key, value)
        if hasattr(config, key):
            try:
                setattr(config, key, type(getattr(config, key))(value))
            except (ValueError, TypeError):
                pass
        # Persist to .env
        try:
            config.save_to_env({key: value})
        except Exception:
            pass
        await callback.answer(f"✅ {key} = {value}", show_alert=True)
        await _refresh_settings_message(callback.message)


@router.callback_query(F.data.startswith("toggle_type:"))
async def cb_toggle_type(callback: types.CallbackQuery):
    gtype = callback.data.split(":")[1]
    current = list(config.ALLOWED_TYPES)
    if gtype in current:
        current.remove(gtype)
    else:
        current.append(gtype)
    config.ALLOWED_TYPES = current
    try:
        config.save_to_env({"ALLOWED_TYPES": ",".join(current)})
    except Exception:
        pass
    marker = "✅" if gtype in current else "❌"
    await callback.answer(f"{marker} {gtype}", show_alert=False)
    await _refresh_settings_message(callback.message)


@router.callback_query(F.data == "noop")
async def cb_noop(callback: types.CallbackQuery):
    await callback.answer()


@router.callback_query(F.data.startswith("cmd:"))
async def cb_command(callback: types.CallbackQuery):
    parts = callback.data.split(":")
    cmd = parts[1]
    cmd_args = parts[2] if len(parts) > 2 else ""
    await callback.answer()

    real_msg = callback.message
    text = f"/{cmd} {cmd_args}".strip() if cmd_args else f"/{cmd}"
    fake_message = SimpleNamespace(
        text=text,
        from_user=callback.from_user,
        chat=real_msg.chat,
        answer=real_msg.answer,
        edit_text=real_msg.edit_text,
        reply_markup=None,
    )

    # Import command handlers from bot_commands
    import bot_commands

    handlers = {
        "status": bot_commands.cmd_status,
        "stats": bot_commands.cmd_stats,
        "recent": bot_commands.cmd_recent,
        "top": bot_commands.cmd_top,
        "active": bot_commands.cmd_active,
        "expiring": bot_commands.cmd_expiring,
        "channels": bot_commands.cmd_channels,
        "settings": bot_commands.cmd_settings,
        "search_help": bot_commands.cmd_search_help,
        "pause": bot_commands.cmd_pause,
        "my_participations": bot_commands.cmd_my_participations,
        "dead_channels": bot_commands.cmd_dead_channels,
        "trends": bot_commands.cmd_trends,
        "help": bot_commands.cmd_help,
        "health": bot_commands.cmd_health,
        "scan": bot_commands.cmd_scan,
        "whitelist": bot_commands.cmd_whitelist,
        "blacklist": bot_commands.cmd_blacklist,
        "muted": bot_commands.cmd_muted,
        "cleanup": bot_commands.cmd_cleanup,
        "subscribe": bot_commands.cmd_subscribe,
    }
    handler = handlers.get(cmd)
    if handler:
        try:
            await handler(fake_message)
        except Exception as e:
            log.error(f"Callback command error: {e}")


@router.callback_query(F.data.startswith("page:"))
async def cb_page(callback: types.CallbackQuery):
    """Handle pagination for /recent, /active."""
    parts = callback.data.split(":")
    cmd = parts[1]  # "recent" or "active"
    page = int(parts[2]) if len(parts) > 2 else 1
    await callback.answer()

    import bot_commands

    real_msg = callback.message
    fake_message = SimpleNamespace(
        text=f"/{cmd} {page}",
        from_user=callback.from_user,
        chat=real_msg.chat,
        answer=real_msg.answer,
        edit_text=real_msg.edit_text,
        reply_markup=None,
    )

    page_handlers = {
        "recent": bot_commands._send_recent_page,
        "active": bot_commands._send_active_page,
    }
    handler = page_handlers.get(cmd)
    if handler:
        try:
            await handler(fake_message, page)
        except Exception as e:
            log.error(f"Page callback error: {e}")


@router.callback_query(F.data.startswith("chpage:"))
async def cb_chpage(callback: types.CallbackQuery):
    import analyzer

    page = int(callback.data.split(":")[1])
    per_page = 10
    offset = (page - 1) * per_page

    channels = await database.get_all_channels(limit=per_page, offset=offset)
    total = await database.get_channel_count()

    lines = [f"<b>📢 Каналы ({total})</b> — страница {page}\n"]
    for ch in channels:
        username = ch.get("username") or ""
        title = ch.get("title") or "Без названия"
        subs = ch.get("subscriber_count", 0) or 0
        subs_str = analyzer.fmt_subs(subs) if subs else "?"
        rep = ch.get("reputation_score", 50) or 50
        gw_count = ch.get("giveaway_count", 0) or 0
        is_wl = ch.get("is_whitelisted", 0)
        is_bl = ch.get("is_blacklisted", 0)

        badges = []
        if is_wl:
            badges.append("⭐")
        if is_bl:
            badges.append("🚫")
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
        await callback.message.edit_text(
            "\n".join(lines),
            reply_markup=builder.as_markup() if (page > 1 or page < total_pages) else None,
        )
    except Exception:
        pass
    await callback.answer()


async def _refresh_muted_message(message):
    channels = await database.get_muted_channels()
    if not channels:
        try:
            await message.edit_text("Нет заглушенных каналов", reply_markup=None)
        except Exception:
            pass
        return
    builder = InlineKeyboardBuilder()
    for ch in channels[:20]:
        title = ch.get("title") or f"Канал {ch['channel_id']}"
        builder.button(text=f"🔊 {title}", callback_data=f"unmute:{ch['channel_id']}")
    builder.adjust(1)
    try:
        await message.edit_text(
            f"<b>🔇 Заглушенные каналы ({len(channels)})</b>",
            reply_markup=builder.as_markup(),
        )
    except Exception:
        pass


async def _refresh_whitelist_message(message):
    channels = await database.get_whitelisted()
    if not channels:
        try:
            await message.edit_text("Нет каналов в whitelist", reply_markup=None)
        except Exception:
            pass
        return
    builder = InlineKeyboardBuilder()
    for ch in channels[:20]:
        title = ch.get("title") or f"Канал {ch['channel_id']}"
        builder.button(text=f"❌ {title}", callback_data=f"whitelist:{ch['channel_id']}")
    builder.adjust(1)
    try:
        await message.edit_text(
            f"<b>⭐ Whitelist каналы ({len(channels)})</b>",
            reply_markup=builder.as_markup(),
        )
    except Exception:
        pass


async def _refresh_blacklist_message(message):
    channels = await database.get_blacklisted()
    if not channels:
        try:
            await message.edit_text("Нет каналов в blacklist", reply_markup=None)
        except Exception:
            pass
        return
    builder = InlineKeyboardBuilder()
    for ch in channels[:20]:
        title = ch.get("title") or f"Канал {ch['channel_id']}"
        builder.button(text=f"✅ {title}", callback_data=f"blacklist:{ch['channel_id']}")
    builder.adjust(1)
    try:
        await message.edit_text(
            f"<b>🚫 Blacklist каналы ({len(channels)})</b>",
            reply_markup=builder.as_markup(),
        )
    except Exception:
        pass


@router.callback_query(F.data.startswith("sub:"))
async def cb_subscription(callback: types.CallbackQuery):
    parts = callback.data.split(":")
    action = parts[1]
    user_id = callback.from_user.id

    if action == "toggle":
        result = await database.toggle_subscription(user_id)
        if result is None:
            await callback.answer("❌ Подписка не найдена", show_alert=True)
            return
        label = "🟢 Активирована" if result else "🔴 Приостановлена"
        await callback.answer(label, show_alert=False)
    elif action == "prize" and len(parts) > 2:
        val = float(parts[2])
        sub = await database.get_subscription(user_id)
        if sub:
            await database.save_subscription(
                user_id, min_prize_rub=val,
                min_score=sub.get("min_score", 0),
                types=sub.get("types", ""),
                only_native=sub.get("only_native", 0),
            )
        label = "любой" if val == 0 else f"{val:.0f}₽"
        await callback.answer(f"💰 Мин. приз: {label}", show_alert=False)
    elif action == "score" and len(parts) > 2:
        val = float(parts[2])
        sub = await database.get_subscription(user_id)
        if sub:
            await database.save_subscription(
                user_id, min_prize_rub=sub.get("min_prize_rub", 0),
                min_score=val,
                types=sub.get("types", ""),
                only_native=sub.get("only_native", 0),
            )
        label = "любой" if val == 0 else str(int(val))
        await callback.answer(f"🎯 Мин. score: {label}", show_alert=False)
    elif action == "native":
        sub = await database.get_subscription(user_id)
        if sub:
            new_val = 0 if sub.get("only_native") else 1
            await database.save_subscription(
                user_id, min_prize_rub=sub.get("min_prize_rub", 0),
                min_score=sub.get("min_score", 0),
                types=sub.get("types", ""),
                only_native=new_val,
            )
            label = "✅ Только native" if new_val else "❌ Все типы"
            await callback.answer(label, show_alert=False)
    elif action == "delete":
        db = await database.get_db()
        await db.execute("DELETE FROM subscriptions WHERE user_id = ?", (user_id,))
        await db.commit()
        try:
            await callback.message.edit_text("🗑 Подписка удалена", reply_markup=None)
        except Exception:
            pass
        await callback.answer("🗑 Удалено", show_alert=False)
        return
    elif action == "noop":
        await callback.answer()
        return

    # Refresh /subscribe view
    import bot_commands
    fake_message = SimpleNamespace(
        text="/subscribe",
        from_user=callback.from_user,
        chat=callback.message.chat,
        answer=callback.message.answer,
        edit_text=callback.message.edit_text,
        reply_markup=None,
    )
    try:
        await bot_commands.cmd_subscribe(fake_message)
    except Exception:
        pass


@router.callback_query(F.data.startswith("banbot:"))
async def cb_banbot(callback: types.CallbackQuery):
    """Add the giveaway's action bot to the banned list."""
    try:
        row_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("⚠️ Неверный формат", show_alert=True)
        return

    gv = await database.get_giveaway_by_id(row_id)
    if not gv:
        await callback.answer("⚠️ Розыгрыш не найден", show_alert=True)
        return

    bot_username = (gv.get("bot_username") or "").lstrip("@")
    if not bot_username:
        await callback.answer("⚠️ Бот не определён", show_alert=True)
        return

    added = await database.add_banned_bot(bot_username, reason="manual via giveaway card")
    if added:
        log.info("[banbot] added @%s by user_id=%s", bot_username, callback.from_user.id)
        await callback.answer(f"🚫 @{bot_username} добавлен в бан-лист", show_alert=True)
    else:
        await callback.answer(f"ℹ️ @{bot_username} уже в бан-листе", show_alert=False)


@router.callback_query(F.data == "cleanup_dead:confirm")
async def cb_cleanup_dead(callback: types.CallbackQuery):
    log.info("[cleanup] confirm pressed by user_id=%s", callback.from_user.id)
    await callback.answer("🧹 Очищаю...", show_alert=False)

    cleaned = await database.cleanup_dead_channels(
        days=config.AUTO_CLEANUP_DAYS,
        max_errors=config.AUTO_CLEANUP_MAX_ERRORS,
    )
    log.info("[cleanup] cleanup_dead_channels returned %d channels", len(cleaned))

    if not cleaned:
        try:
            await callback.message.edit_text("Нечего очищать", reply_markup=None)
        except Exception:
            pass
        return

    # Real LeaveChannel via Telethon client
    client = None
    if notifier._main_ref and hasattr(notifier._main_ref, "client"):
        client = notifier._main_ref.client

    if not client:
        try:
            await callback.message.edit_text(
                f"⚠️ Клиент не подключен\n"
                f"БД: {len(cleaned)} помечены blacklist, но без LeaveChannel",
                reply_markup=None,
            )
        except Exception:
            pass
        return

    import asyncio as _asyncio
    from telethon.tl.functions.channels import LeaveChannelRequest
    from telethon.errors import FloodWaitError

    left = 0
    failed = 0
    total = len(cleaned)

    for i, ch in enumerate(cleaned, 1):
        try:
            await client(LeaveChannelRequest(ch["channel_id"]))
            left += 1
        except FloodWaitError as e:
            await _asyncio.sleep(min(e.seconds, 60))
        except Exception:
            failed += 1
        # Progress every 5 channels
        if i % 5 == 0 or i == total:
            try:
                await callback.message.edit_text(
                    f"🧹 <b>Отписываюсь...</b>\n"
                    f"{'─' * 22}\n"
                    f"Прогресс: <b>{i}/{total}</b>\n"
                    f"🚪 Отписан: {left}  ·  ⚠️ Ошибок: {failed}",
                    reply_markup=None,
                )
            except Exception:
                pass
        await _asyncio.sleep(0.5)

    try:
        await callback.message.edit_text(
            f"🧹 <b>Очистка завершена</b>\n"
            f"{'─' * 22}\n\n"
            f"� Реально отписан: <b>{left}</b>\n"
            f"🚫 Помечен blacklist: <b>{total}</b>\n"
            f"⚠️ Не удалось: {failed}",
            reply_markup=None,
        )
    except Exception:
        pass


async def _refresh_settings_message(message):
    import bot_commands
    await bot_commands.cmd_settings_impl(message)
