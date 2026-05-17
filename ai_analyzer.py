"""AI-powered giveaway analysis. Supports two backends:
  - Gemini Flash (Google AI Studio, 15 RPM free)
  - Groq (Llama 3.1 8B / 3.3 70B, 30 RPM, 14400/day free)

Choose via env: AI_PROVIDER=groq|gemini (default: groq if GROQ_API_KEY set, else gemini)
"""

import asyncio
import json
import logging
import time
import aiohttp

import config

log = logging.getLogger("ai")

# Rate limiting (per provider). Both have ~30 RPM, but we throttle conservatively.
_last_call = 0
_MIN_INTERVAL = 2.5  # ~24 RPM — safe for Groq (30 RPM) and Gemini (15 RPM with extra slack)

GEMINI_MODEL = "gemini-2.0-flash"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"

# Groq uses OpenAI-compatible chat completions API
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = "llama-3.1-8b-instant"  # 14400 RPD on free tier — fits our load

SYSTEM_PROMPT = """Ты анализируешь посты из Telegram-каналов с розыгрышами.

Извлеки из текста поста:
1. prize_text — краткое описание приза (напр. "iPhone 16 Pro Max", "5000₽", "3 мес Premium")
2. prize_rub — примерная стоимость в рублях (число). Если не можешь оценить — 0
3. end_date — дата окончания в формате "YYYY-MM-DD HH:MM" или null если не указана
4. legitimacy — оценка от 0 до 100 насколько розыгрыш реален (100 = точно реальный)
5. scam_reasons — список причин подозрений (пустой если всё ок)
6. summary — описание розыгрыша в 1 строку (до 80 символов)
7. giveaway_type — тип: "native" / "bot" / "channel" / "link" / "unknown"

Контекст:
- Канал: {channel_title} (@{channel_username}), подписчиков: {subs}
- Репутация канала: {reputation}/100

Отвечай ТОЛЬКО валидным JSON без markdown-обёртки."""

USER_PROMPT = """Текст поста:
{text}

Кнопки: {buttons}"""


def _select_provider():
    """Decide which AI backend to use based on env config + available keys."""
    provider = (getattr(config, "AI_PROVIDER", "") or "").strip().lower()
    groq_key = (getattr(config, "GROQ_API_KEY", "") or "").strip()
    gemini_key = (getattr(config, "GEMINI_API_KEY", "") or "").strip()

    if provider == "groq" and groq_key:
        return "groq", groq_key
    if provider == "gemini" and gemini_key:
        return "gemini", gemini_key
    # Auto-select: prefer Groq if key present, else Gemini
    if groq_key:
        return "groq", groq_key
    if gemini_key:
        return "gemini", gemini_key
    return None, None


async def _call_groq(api_key, system, user_msg, channel_title):
    """Call Groq's OpenAI-compatible chat completions endpoint."""
    payload = {
        "model": getattr(config, "GROQ_MODEL", GROQ_MODEL),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user_msg},
        ],
        "temperature": 0.1,
        "max_tokens": 512,
        "response_format": {"type": "json_object"},
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "User-Agent": "giveaway-parser/1.0",
    }
    raw_text = ""
    try:
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(GROQ_URL, json=payload, headers=headers) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    log.warning(f"Groq API error {resp.status}: {body[:200]}")
                    return None
                data = await resp.json()
        choices = data.get("choices") or []
        if not choices:
            return None
        raw_text = (choices[0].get("message") or {}).get("content", "") or ""
        return json.loads(raw_text)
    except json.JSONDecodeError as e:
        log.warning(f"Groq JSON parse error: {e}, raw: {raw_text[:200]}")
        return None
    except asyncio.TimeoutError:
        log.warning("Groq API timeout")
        return None
    except Exception as e:
        log.warning(f"Groq API error: {e}")
        return None


async def _call_gemini(api_key, system, user_msg, channel_title):
    """Call Gemini Flash generateContent endpoint."""
    url = GEMINI_URL.format(model=GEMINI_MODEL, key=api_key)
    payload = {
        "contents": [
            {"parts": [{"text": system + "\n\n" + user_msg}]}
        ],
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": 512,
            "responseMimeType": "application/json",
        },
    }
    raw_text = ""
    try:
        timeout = aiohttp.ClientTimeout(total=15)
        hdrs = {"User-Agent": "giveaway-parser/1.0"}
        async with aiohttp.ClientSession(timeout=timeout, headers=hdrs) as session:
            async with session.post(url, json=payload) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    log.warning(f"Gemini API error {resp.status}: {body[:200]}")
                    return None
                data = await resp.json()
        candidates = data.get("candidates", [])
        if not candidates:
            return None
        parts = candidates[0].get("content", {}).get("parts", [])
        if not parts:
            return None
        raw_text = parts[0].get("text", "")
        return json.loads(raw_text)
    except json.JSONDecodeError as e:
        log.warning(f"Gemini JSON parse error: {e}, raw: {raw_text[:200]}")
        return None
    except asyncio.TimeoutError:
        log.warning("Gemini API timeout")
        return None
    except Exception as e:
        log.warning(f"Gemini API error: {e}")
        return None


async def analyze_giveaway(text, channel_info, buttons_text=""):
    """Analyze giveaway post via configured AI backend. Returns dict or None on failure."""
    provider, api_key = _select_provider()
    if not provider:
        return None

    global _last_call
    now = time.time()
    wait = _MIN_INTERVAL - (now - _last_call)
    if wait > 0:
        await asyncio.sleep(wait)
    _last_call = time.time()

    channel_title = channel_info.get("title", "?")
    channel_username = channel_info.get("username", "")
    subs = channel_info.get("subscriber_count", 0) or 0
    reputation = channel_info.get("reputation_score", 50) or 50

    system = SYSTEM_PROMPT.format(
        channel_title=channel_title,
        channel_username=channel_username,
        subs=subs,
        reputation=reputation,
    )
    user_msg = USER_PROMPT.format(
        text=text[:2000],
        buttons=buttons_text[:500] if buttons_text else "нет",
    )

    if provider == "groq":
        result = await _call_groq(api_key, system, user_msg, channel_title)
    else:
        result = await _call_gemini(api_key, system, user_msg, channel_title)

    if result:
        log.info(
            f"AI[{provider}]: {channel_title} — {result.get('summary', '?')[:60]} "
            f"prize={result.get('prize_rub', 0)}₽ legit={result.get('legitimacy', '?')}"
        )
    return result


def merge_ai_result(meta, ai_result):
    """Merge AI analysis into existing meta dict. AI overrides only missing/zero values."""
    if not ai_result:
        return meta

    # Prize: AI overrides only if regex found nothing
    if meta.get("prize_rub", 0) == 0 and ai_result.get("prize_rub", 0) > 0:
        meta["prize_rub"] = ai_result["prize_rub"]
    if not meta.get("prize_text") and ai_result.get("prize_text"):
        meta["prize_text"] = ai_result["prize_text"]

    # End date: AI overrides only if not already set
    if not meta.get("end_date") and ai_result.get("end_date"):
        try:
            from datetime import datetime
            dt = datetime.strptime(ai_result["end_date"], "%Y-%m-%d %H:%M")
            meta["end_date"] = dt.timestamp()
        except (ValueError, TypeError):
            pass

    # Legitimacy: add as score modifier
    legit = ai_result.get("legitimacy", 50)
    if legit < 20:
        meta.setdefault("scam_flags", []).append("ai_scam_detected")
        meta["ai_penalty"] = -20
    elif legit < 40:
        meta.setdefault("scam_flags", []).append("ai_suspicious")
        meta["ai_penalty"] = -10

    # Scam reasons from AI
    ai_reasons = ai_result.get("scam_reasons", [])
    if ai_reasons:
        existing = meta.setdefault("scam_flags", [])
        for r in ai_reasons[:3]:
            tag = f"ai:{r[:30]}"
            if tag not in existing:
                existing.append(tag)

    # Summary
    if ai_result.get("summary"):
        meta["ai_summary"] = ai_result["summary"]

    return meta
