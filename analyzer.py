"""Giveaway analysis: scoring, detection, prize extraction, classification"""

import re
import time
from difflib import SequenceMatcher

from telethon.tl.types import (
    MessageMediaGiveaway,
    KeyboardButtonUrl,
    KeyboardButtonWebView,
    KeyboardButtonSimpleWebView,
)

import config
import rates as rates_module


def stars_to_rub(stars_count):
    """Convert Telegram Stars to RUB using dynamic USD rate.
    1 Star ≈ $0.02 (Telegram pricing). Fallback 1.8₽ if no rate."""
    usd_rub = rates_module.get_rate("USD_RUB")
    return stars_count * 0.02 * usd_rub

GIVEAWAY_KEYWORDS = [
    "розыгрыш", "разыгрыв", "конкурс", "giveaway", "raffle",
    "раздач", "приз", "победит",
    "airdrop", "фридроп",
]

# Strict pre-filter: post MUST contain at least one of these (or be native
# MessageMediaGiveaway) — otherwise it's not a giveaway, drop immediately.
# Note: "приз" alone is too noisy ("призвание", "признание", "призрак").
# "победит" alone is noisy too ("победит на турнире").
STRICT_GIVEAWAY_KEYWORDS = [
    "розыгрыш", "розыгр", "разыгр",
    "giveaway", "конкурс",
    "раздач", "airdrop", "фридроп",
    "халяв", "выигра",  # "выиграй" / "выиграть" / "выиграл"
    "mystery box", "gift box",
]

CONFIRM_KEYWORDS = [
    "участ", "подписк", "подпиш", "winner", "win", "побед",
    "рандом", "random", "выбира", "select", "ton", "₽",
    "руб", "usdt", "usdc", "iphone", "ipad", "macbook",
    "ноутбук", "наушник", "ps5", "xbox", "крипто",
    "wallet", "nft", "token", "монет", "человек",
    "условия", "правила", "результат", "заверш",
    "подписчик", "репост", "коммент", "отмет", "friend", "share",
    "invite", "приглаш", "referral", "реферал",
    "premium", "премиум", "stars", "звезд", "gift", "подарок",
    "notcoin", "hamster", "блин", "blum",
]

SPAM_PHRASES = [
    "купон", "промокод", "скидк", "бонус на первый", "регистрируйся по ссылке",
    "реферальн", "заработай на", "партнерск", "торговля на бирже",
    "обучение трейдинг", "курс по трейдинг", "стейкинг", "фарминг",
    "депозит", "кэшбэк", "cashback", "торговый сигнал", "сигнал на",
    "покупай на", "заработок на крипто", "инвестици", "портфель",
    "млм", "сетев", "пирамид", "пассивный доход",
]

# Crypto signal / trading patterns — NOT giveaways (these have buttons but are trading alerts)
SIGNAL_SPAM = [
    "signal monitor", "buy signal", "kol wallet", "max pump",
    "total buy", "inflow", "pump.fun", "ca:", "contract address",
    "market cap", "mc:", "liquidity pool", "token launch",
    "presale", "fair launch", "raydium", "jupiter swap",
    "1st vibe", "2nd vibe", "3rd vibe",
    "burned lp", "renounced", "dev brought",
]

ENDED_KEYWORDS = [
    "итоги розыгрыш", "завершен", "окончан", "итоги конкурса",
    "победител", "results:", "ended", "finished", "winners:",
    "поздравля", "победил", "выиграл", "итоги",
]

URGENCY_KEYWORDS = [
    "остал", "час", "минут", "скоро заверш", "последн", "hurry",
    "last chance", "ending soon", "заверш", "конец",
]

CRYPTO_TICKERS = {
    "ton": "TON", "toncoin": "TON",
    "btc": "BTC", "bitcoin": "BTC",
    "eth": "ETH", "ethereum": "ETH",
    "usdt": "USDT", "tether": "USDT",
    "usdc": "USDC",
    "bnb": "BNB",
    "sol": "SOL", "solana": "SOL",
    "not": "NOT", "notcoin": "NOT",
    "doge": "DOGE", "dogecoin": "DOGE",
}

CRYPTO_RUB_MAP = {
    "TON": "TON_RUB",
    "BTC": "BTC_RUB",
    "ETH": "ETH_RUB",
    "USDT": "USD_RUB",
    "USDC": "USD_RUB",
    "BNB": "BNB_RUB",
    "SOL": "SOL_RUB",
    "NOT": "NOT_RUB",
    "DOGE": "DOGE_RUB",
}

PRIZE_PATTERNS = [
    re.compile(r"(\d[\d\s.,]*?)\s*(₽|руб|рублей|RUB|Р\b|р\b)", re.IGNORECASE),
    re.compile(r"(\d+\.?\d*)\s*(TON|ton|Ton|toncoin)", re.IGNORECASE),
    re.compile(r"\$\s*(\d[\d,]*(?:\.\d+)?)", re.IGNORECASE),
    re.compile(r"(\d[\d\s]*(?:\.\d+)?)\s*(USDT|usdt|USDC|usdc)", re.IGNORECASE),
    re.compile(r"(\d+\.?\d*)\s*(ETH|eth|ethereum)", re.IGNORECASE),
    re.compile(r"(\d+\.?\d*)\s*(BTC|btc|bitcoin)", re.IGNORECASE),
    re.compile(r"(\d+\.?\d*)\s*(BNB|bnb)", re.IGNORECASE),
    re.compile(r"(\d+\.?\d*)\s*(SOL|sol|solana)", re.IGNORECASE),
    re.compile(r"(\d+)\s*(iPhone|iPad|MacBook|PS5|Xbox|настол|компьютер|автомобил|машина|крипто|NFT|nft)", re.IGNORECASE),
    re.compile(r"(\d[\d\s]*(?:\.\d+)?)\s*(NOT|not|notcoin)", re.IGNORECASE),
    re.compile(r"(\d+)\s*(Stars|stars|звезд|⭐)", re.IGNORECASE),
    re.compile(r"⭐\s*(\d+)", re.IGNORECASE),  # ⭐500 format
    re.compile(r"(\d+)\s*(наушник|AirPods|airpods|галстук|watch|часы|Apple Watch)", re.IGNORECASE),
    re.compile(r"(\d+)\s*(ноутбук|laptop|MacBook|монитор|monitor|клавиатур|keyboard|мышь|mouse)", re.IGNORECASE),
    re.compile(r"(\d+)\s*(certif|сертифик|gift card|подарочн|ваучер|voucher)", re.IGNORECASE),
    re.compile(r"(\d+)\s*(кроссов|sneaker|Nike|Adidas|Mercurial|ботинок|обув)", re.IGNORECASE),
    re.compile(r"(\d+)\s*(путёв|тур|trip|travel|отдых|путешеств)", re.IGNORECASE),
    re.compile(r"(\d+)\s*(квартир|apartment|дом|house|участк)", re.IGNORECASE),
    re.compile(r"(\d+)\s*(мерч|merch|футболк|hoodie|худи|swag|набор|set)", re.IGNORECASE),
]

# Contextual patterns: "розыгрыш на 5000", "приз 10к", "за 50.000" (assumed RUB)
CONTEXT_PRIZE_PATTERNS = [
    re.compile(r"(?:розыгрыш|приз|выигрыш|призовой фонд|фонд|раздач|разыгрыв)\w*\s+(?:на|в|до|за|бонуск\w*)?\s*(\d[\d\s.,]*?)\s*(?:₽|руб|рублей|Р\b|р\b|$)", re.IGNORECASE),
    re.compile(r"(?:за|на сумму|сумм\w+)\s+(\d[\d\s.,]*?)\s*(?:₽|руб|рублей|Р\b|р\b)", re.IGNORECASE),
    re.compile(r"(\d[\d\s.,]*)\s*(?:₽|руб)(?:л\w*)?\b", re.IGNORECASE),
    # "10к", "50К" — shorthand for thousands
    re.compile(r"(\d+)[кКkK]\s*(?:₽|руб|рублей|Р\b|р\b|$)?", re.IGNORECASE),
    # "20.000Р" or "5 000 руб" — number with thousands separator + RU rub indicator
    re.compile(r"(\d{1,3}(?:[.\s]\d{3})+)\s*(?:₽|руб|рублей|Р\b|р\b)?", re.IGNORECASE),
]

# Estimated RUB values for non-crypto physical prizes
PHYSICAL_PRIZE_RUB = {
    "iphone": 80000, "ipad": 50000, "macbook": 120000,
    "ps5": 50000, "xbox": 45000, "настол": 20000, "компьютер": 80000,
    "nft": 0, "машина": 2000000, "автомобил": 2000000, "крипто": 0,
    "наушник": 25000, "airpods": 25000, "часы": 30000, "watch": 30000,
    "ноутбук": 70000, "laptop": 70000, "монитор": 40000, "monitor": 40000,
    "клавиатур": 15000, "мышь": 8000, "mouse": 8000,
    "кроссов": 15000, "sneaker": 15000,
    "квартир": 5000000, "apartment": 5000000, "участок": 500000,
    "путёвка": 100000, "trip": 100000, "путешеств": 100000,
    "мерч": 3000, "merch": 3000, "футболк": 2000, "hoodie": 4000, "худи": 4000,
    "premium": 167, "телеграм премиум": 167, "telegram premium": 167,
    "подписк": 500,
}

# Telegram Gifts (collectibles) — approximate floor prices in TON
# Update periodically from https://fragment.com or Tonnel marketplace
GIFT_PRIZES_TON = {
    # Premium tier (rare)
    "plush pepe": 200, "плюшевая лягушка": 200, "плюшевый пепе": 200,
    "durov's cap": 250, "кепка дурова": 250,
    "astral shard": 100, "астральный осколок": 100,
    "loot bag": 90, "мешок добычи": 90,
    "neko helmet": 80, "шлем неко": 80,
    "ion gem": 70, "ионный самоцвет": 70,
    "diamond ring": 60, "бриллиантовое кольцо": 60,
    "scared cat": 50, "испуганный кот": 50,
    "magic potion": 45, "волшебное зелье": 45,
    "swiss watch": 50, "швейцарские часы": 50,
    "перцовый баллончик": 40, "pepper spray": 40,
    # Mid tier
    "bonded ring": 25, "обручальное кольцо": 25,
    "heroic helmet": 15, "геройский шлем": 15,
    "vintage cigar": 12, "винтажная сигара": 12,
    "skull flower": 10, "цветок-череп": 10,
    "kissed frog": 10, "поцелованная лягушка": 10,
    "joyful bundle": 10,
    "hex pot": 10, "горшок ведьмы": 10,
    "love potion": 10, "любовное зелье": 10,
    "trapped heart": 8, "пойманное сердце": 8,
    "mini oscar": 8, "мини оскар": 8,
    "berry box": 7, "ягодная коробка": 7,
    "homemade cake": 7, "домашний торт": 7,
    "winter wreath": 6, "зимний венок": 6,
    "evil eye": 6, "злой глаз": 6,
    "perfume bottle": 6, "флакон духов": 6,
    # Common tier
    "santa hat": 5, "шапка санты": 5,
    "snow mittens": 4, "снежные варежки": 4,
    "voodoo doll": 4, "кукла вуду": 4,
    "sleigh bell": 3, "колокольчик саней": 3,
    "lol pop": 3, "лол поп": 3, "леденец": 3,
    "ginger cookie": 2, "имбирное печенье": 2,
    "snake box": 2, "коробка змея": 2,
    "snow globe": 2, "снежный шар": 2,
    "plush jacket": 2, "плюшевая куртка": 2,
    "spy agaric": 2, "шпион мухомор": 2,
    "monochrome torch": 1.5, "монохром факел": 1.5, "монохромный факел": 1.5,
    "candy cane": 1.5, "леденцовая трость": 1.5,
    "jelly bunny": 1.5, "желейный кролик": 1.5,
    "easter egg": 1.5, "пасхальное яйцо": 1.5,
    "crystal ball": 1, "хрустальный шар": 1,
    "cookie heart": 1, "сердечное печенье": 1,
    "jingle bells": 1, "бубенцы": 1,
    "party sparkler": 1, "бенгальский огонь": 1,
    "toy bear": 1, "плюшевый медведь": 1,
    "desk calendar": 1, "настольный календарь": 1,
    "восковая роза": 1, "wax rose": 1,
    "сноубол": 1, "snowball": 1,
    # Generic gift mentions
    "telegram gift": 5, "tg gift": 5, "тг подарок": 5,
    "коллекционный подарок": 5, "collectible gift": 5,
    "gifts": 3, "подарки": 3, "gift": 3, "подарок": 3,
}


def extract_prize(text, media=None):
    best = 0
    best_text = ""

    if media is not None:
        if isinstance(media, MessageMediaGiveaway):
            desc = getattr(media, "prize_description", None) or ""
            quantity = getattr(media, "quantity", 1) or 1
            months = getattr(media, "months", 0) or 0
            stars = getattr(media, "stars", 0) or 0

            parts = []
            if desc:
                parts.append(desc)
            if months:
                rub = quantity * months * 167
                parts.append(f"{quantity} × {months} мес Premium")
                if rub > best:
                    best = rub
                    best_text = " ".join(parts)
            if stars:
                rub = stars_to_rub(stars)
                parts.append(f"{stars} Stars")
                if rub > best:
                    best = rub
                    best_text = " ".join(parts)
            if desc and not months and not stars:
                rub, ptext = _extract_prize_from_text(desc)
                if rub > best:
                    best = rub
                    best_text = ptext or desc
            if best > 0:
                return best, best_text

    rub, ptext = _extract_prize_from_text(text)
    if rub > 0:
        return rub, ptext

    # Fallback: detect physical prize names with word boundaries
    text_lower = (text or "").lower()
    # Require giveaway context for fallback to avoid false positives
    has_giveaway_context = any(kw in text_lower for kw in [
        "разыгр", "розыгр", "приз", "конкурс", "giveaway", "раздач", "раздаём",
        "раздаю", "раздаем", "выигр", "победит", "получит", "winner", "выйграй",
        "забирай", "нужно сделать", "условия:", "конкурсе", "подарок ждёт",
    ])
    if not has_giveaway_context:
        return 0, ""

    # Telegram Gifts detection (sorted by value, longest name first to prefer specific matches)
    ton_rate = rates_module.get_rate("TON_RUB") or 100
    matched_gifts = []
    for gift_name, gift_ton in sorted(GIFT_PRIZES_TON.items(), key=lambda x: (-len(x[0]), -x[1])):
        pattern = r"\b" + re.escape(gift_name) + r"\b"
        if re.search(pattern, text_lower):
            matched_gifts.append((gift_name, gift_ton))
    if matched_gifts:
        # Take the highest-value specific gift (skip generic "gift"/"подарок" if specific found)
        specific = [g for g in matched_gifts if g[0] not in ("gift", "gifts", "подарок", "подарки")]
        chosen = specific[0] if specific else matched_gifts[0]
        gift_name, gift_ton = chosen
        rub = gift_ton * ton_rate
        # Try to detect quantity: "5 факелов", "10 подарков"
        qty_match = re.search(r"(\d{1,3})\s*(?:" + re.escape(gift_name) + r"|шт|штук)", text_lower)
        if qty_match:
            try:
                qty = int(qty_match.group(1))
                if 1 <= qty <= 100:
                    rub *= qty
                    return rub, f"{qty} × {gift_name} (~{gift_ton}TON)"
            except (ValueError, IndexError):
                pass
        return rub, f"{gift_name} (~{gift_ton}TON)"

    for prize_key, prize_rub in sorted(PHYSICAL_PRIZE_RUB.items(), key=lambda x: -x[1]):
        if prize_rub <= 0:
            continue
        # Use word boundary to avoid "дом" matching "доме", "тур" matching "турнир"
        pattern = r"\b" + re.escape(prize_key) + r"\w{0,5}\b"
        m = re.search(pattern, text_lower)
        if m:
            idx = m.start()
            start = max(0, idx - 20)
            end = min(len(text), m.end() + 20)
            snippet = text[start:end].strip()
            snippet = re.sub(r"\s+", " ", snippet).strip()
            return prize_rub, snippet

    return 0, ""


def _extract_prize_from_text(text):
    best = 0
    best_text = ""

    for pat in PRIZE_PATTERNS:
        for m in pat.finditer(text):
            raw = m.group(1).strip().replace(" ", "")
            # Handle "20.000" (RU thousands separator) vs "20.5" (decimal)
            # If multiple dots, or a single dot followed by exactly 3 digits → thousands
            if raw.count(".") >= 1:
                parts = raw.split(".")
                # Last part is 3 digits and all others are 1-3 digits → thousands separator
                if len(parts[-1]) == 3 and all(1 <= len(p) <= 3 for p in parts):
                    raw = "".join(parts)
            raw = raw.replace(",", "")
            try:
                val = float(raw)
            except ValueError:
                continue
            match_str = m.group(0).lower()

            if any(c in match_str for c in ["₽", "руб", "rub", "р", "Р"]):
                # Require minimum reasonable RUB amount to avoid noise
                if val < 100:
                    continue
                rub = val
            elif "star" in match_str or "⭐" in match_str or "звезд" in match_str:
                rub = stars_to_rub(val)
            else:
                # Check crypto first
                crypto_key = None
                for key, ticker in CRYPTO_TICKERS.items():
                    if key in match_str:
                        crypto_key = ticker
                        break
                if crypto_key and crypto_key in CRYPTO_RUB_MAP:
                    rate_key = CRYPTO_RUB_MAP[crypto_key]
                    rate = rates_module.get_rate(rate_key)
                    rub = val * rate
                elif "$" in match_str:
                    rub = val * rates_module.get_rate("USD_RUB")
                else:
                    # Check physical prizes
                    physical_val = 0
                    for prize_key, prize_rub in PHYSICAL_PRIZE_RUB.items():
                        if prize_key in match_str:
                            physical_val = prize_rub
                            break
                    rub = val * physical_val if physical_val > 0 else 0

            if rub > best:
                best = rub
                best_text = m.group(0).strip()

    # Contextual patterns — "розыгрыш на 5000", "приз 10к" (assumed RUB)
    if best == 0:
        for pat in CONTEXT_PRIZE_PATTERNS:
            for m in pat.finditer(text):
                raw = m.group(1).replace(" ", "").replace(",", "").replace(".", "")
                try:
                    val = float(raw)
                except ValueError:
                    continue
                # "10к" pattern multiplier
                match_str = m.group(0).lower()
                if any(c in match_str for c in ["к", "k"]) and val < 10000:
                    val *= 1000
                rub = val
                if rub >= 100 and rub > best:
                    best = rub
                    best_text = m.group(0).strip()

    return best, best_text


TYPE_LABELS = {
    "native": "Telegram-розыгрыш",
    "webapp": "Mini App",
    "bot": "Бот",
    "channel": "Канал",
    "text": "Пост",
}

TYPE_SCORE = {
    "native": 10,
    "webapp": 7,
    "bot": 5,
    "channel": 3,
    "text": 0,
}

TYPE_EMOJI = {
    "native": "🎁",
    "webapp": "📱",
    "bot": "🤖",
    "channel": "📢",
    "text": "📝",
}


def classify_post(msg):
    if isinstance(getattr(msg, "media", None), MessageMediaGiveaway):
        return "native"

    reply_markup = getattr(msg, "reply_markup", None)
    if reply_markup:
        for row in getattr(reply_markup, "rows", []):
            for button in getattr(row, "buttons", [row]):
                if isinstance(button, (KeyboardButtonWebView, KeyboardButtonSimpleWebView)):
                    return "webapp"
                if isinstance(button, KeyboardButtonUrl):
                    url = getattr(button, "url", "")
                    if "startapp=" in url or "start=" in url:
                        return "bot"
                    # Direct Link Mini App: t.me/SomeBot/AppName — recognise as webapp
                    m = re.match(r"https?://t\.me/([A-Za-z0-9_]+)/[A-Za-z0-9_]+", url)
                    if m and m.group(1).lower().endswith("bot"):
                        return "webapp"
                    return "channel"
    return "text"


def extract_link(msg):
    reply_markup = getattr(msg, "reply_markup", None)
    if reply_markup:
        for row in getattr(reply_markup, "rows", []):
            for button in getattr(row, "buttons", [row]):
                if isinstance(button, (KeyboardButtonUrl, KeyboardButtonWebView, KeyboardButtonSimpleWebView)):
                    return getattr(button, "url", "")

    text = msg.text or ""
    m = re.search(r"(https?://t\.me/\S+)", text)
    if m:
        return m.group(1)
    return ""


def extract_bot_username(msg):
    """Extract bot username from inline button URL.

    Recognises:
      1. t.me/<user>?start[app]=...
      2. t.me/<user>/<App>?start[app]=...   (Direct Link Mini App with start)
      3. t.me/<user>/<App>                  (Direct Link Mini App; user must end with 'bot')
      4. t.me/<user>                        (bare; user must end with 'bot')
      5. WebView buttons with t.me URL      (rare)
    Cases 1 and 2 are definitive (only bots support start/startapp).
    """
    reply_markup = getattr(msg, "reply_markup", None)
    if not reply_markup:
        return None
    for row in getattr(reply_markup, "rows", []):
        for button in getattr(row, "buttons", [row]):
            url = getattr(button, "url", "") or ""
            if not url:
                continue
            # Cases 1 + 2: any t.me/<user>(/path)? + ?start[app]= → bot (definitive)
            m = re.match(r"https?://t\.me/([A-Za-z0-9_]+)(?:/[^?]+)?\?start(?:app)?=", url)
            if m:
                return m.group(1)
            # Case 3: t.me/<user>/<AppName> without start — bot only if username ends with 'bot'
            m = re.match(r"https?://t\.me/([A-Za-z0-9_]+)/[A-Za-z0-9_]+", url)
            if m and m.group(1).lower().endswith("bot"):
                return m.group(1)
            # Case 4: bare t.me/<user>
            m = re.match(r"https?://t\.me/([A-Za-z0-9_]+)/?$", url)
            if m and m.group(1).lower().endswith("bot"):
                return m.group(1)
            # Case 5: WebView button with t.me URL (rare)
            if isinstance(button, (KeyboardButtonWebView, KeyboardButtonSimpleWebView)):
                m2 = re.match(r"https?://t\.me/([A-Za-z0-9_]+)", url)
                if m2 and m2.group(1).lower().endswith("bot"):
                    return m2.group(1)
    return None


MONTH_NAMES = {
    "январ": 1, "феврал": 2, "март": 3, "апрел": 4, "мая": 5, "май": 5,
    "июн": 6, "июл": 7, "август": 8, "сентябр": 9, "октябр": 10,
    "ноябр": 11, "декабр": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def extract_end_date(msg):
    media = getattr(msg, "media", None)
    if isinstance(media, MessageMediaGiveaway):
        until_date = getattr(media, "until_date", None)
        if until_date:
            if hasattr(until_date, 'timestamp'):
                return until_date.timestamp()
            if isinstance(until_date, (int, float)):
                return until_date

    text = msg.text or ""

    # "через N часов/минут/дней"
    delta_match = re.search(
        r"через\s+(\d{1,3})\s*(час|мин|дн|день|дня|дней|суток|недел)",
        text, re.IGNORECASE,
    )
    if delta_match:
        try:
            val = int(delta_match.group(1))
            unit = delta_match.group(2).lower()
            if "мин" in unit:
                return time.time() + val * 60
            elif "час" in unit:
                return time.time() + val * 3600
            elif "недел" in unit:
                return time.time() + val * 86400 * 7
            else:  # дн/день/дня/дней/суток
                return time.time() + val * 86400
        except (ValueError, IndexError):
            pass

    # "N hours/час"
    hours_match = re.search(r"(\d{1,2})\s*(hours?|час)", text, re.IGNORECASE)
    if hours_match:
        try:
            return time.time() + int(hours_match.group(1)) * 3600
        except (ValueError, IndexError):
            pass

    # "завтра в 20:00"
    tomorrow_match = re.search(r"завтра\s*(?:в\s*)?(\d{1,2})[:\.](\d{2})", text, re.IGNORECASE)
    if tomorrow_match:
        try:
            from datetime import datetime, timedelta
            now = datetime.now()
            target = (now + timedelta(days=1)).replace(
                hour=int(tomorrow_match.group(1)),
                minute=int(tomorrow_match.group(2)),
                second=0, microsecond=0,
            )
            return target.timestamp()
        except (ValueError, IndexError):
            pass

    # DD.MM or DD/MM format — "28.04", "28/04", "28.04.2025"
    dot_date = re.search(r"(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?", text)
    if dot_date:
        try:
            from datetime import datetime
            day = int(dot_date.group(1))
            month = int(dot_date.group(2))
            year = int(dot_date.group(3)) if dot_date.group(3) else datetime.now().year
            if year < 100:
                year += 2000
            if 1 <= day <= 31 and 1 <= month <= 12:
                target = datetime(year, month, day, 23, 59, 59)
                if target.timestamp() < time.time():
                    target = datetime(year + 1, month, day, 23, 59, 59)
                return target.timestamp()
        except (ValueError, IndexError):
            pass

    # "15 мая", "25 апреля", "June 10"
    date_match = re.search(
        r"(\d{1,2})\s+([а-яёa-z]{3,})",
        text, re.IGNORECASE,
    )
    if date_match:
        try:
            day = int(date_match.group(1))
            month_str = date_match.group(2).lower()
            month = None
            for prefix, m in MONTH_NAMES.items():
                if month_str.startswith(prefix):
                    month = m
                    break
            if month and 1 <= day <= 31:
                from datetime import datetime
                now = datetime.now()
                year = now.year
                target = datetime(year, month, day, 23, 59, 59)
                if target.timestamp() < time.time():
                    target = datetime(year + 1, month, day, 23, 59, 59)
                return target.timestamp()
        except (ValueError, IndexError):
            pass

    return None


def extract_participants_count(msg):
    media = getattr(msg, "media", None)
    if isinstance(media, MessageMediaGiveaway):
        channels = getattr(media, "channels", [])
        return len(channels) if channels else 0

    text = msg.text or ""
    m = re.search(r"(\d+)\s*(канал|подпис|участн|человек)", text, re.IGNORECASE)
    if m:
        return int(m.group(1))
    return 0


def is_similar_text(text1, text2, threshold=0.85):
    if not text1 or not text2:
        return False
    if text1 == text2:
        return True
    return SequenceMatcher(None, text1[:300], text2[:300]).ratio() >= threshold


def score_giveaway(msg, text, channel_info):
    meta = {
        "is_ended": False,
        "is_spam": False,
        "is_native": False,
        "native_quantity": 0,
        "native_prize_desc": "",
        "native_months": 0,
        "native_stars": 0,
        "end_date": None,
        "participants_count": 0,
        "urgency": False,
    }
    score = 0.0
    text_lower = (text or "").lower()
    media = getattr(msg, "media", None)
    is_native_media = isinstance(media, MessageMediaGiveaway)

    # ── HARD PRE-FILTER ──
    # 1. Empty/very short non-media posts are never giveaways.
    if not is_native_media and len(text_lower.strip()) < 25:
        return -100, {**meta, "is_spam": True}

    # 2. Post must contain at least one definitive giveaway marker, OR be a
    #    native MessageMediaGiveaway, OR come from a whitelisted channel.
    has_strict_kw = any(kw in text_lower for kw in STRICT_GIVEAWAY_KEYWORDS)
    if not has_strict_kw and not is_native_media and not channel_info.get("is_whitelisted"):
        return -100, {**meta, "is_spam": True}

    for kw in ENDED_KEYWORDS:
        if kw in text_lower:
            return -100, {**meta, "is_ended": True}

    if channel_info.get("is_blacklisted"):
        return -100, meta

    if channel_info.get("is_muted"):
        return -100, meta

    if is_native_media:
        score += 40
        meta["is_native"] = True
        meta["native_quantity"] = getattr(media, "quantity", 1) or 1
        meta["native_prize_desc"] = getattr(media, "prize_description", "") or ""
        meta["native_months"] = getattr(media, "months", 0) or 0
        meta["native_stars"] = getattr(media, "stars", 0) or 0

    if channel_info.get("is_whitelisted"):
        score += 30

    if any(kw in text_lower for kw in GIVEAWAY_KEYWORDS):
        score += 15

    confirm_count = sum(1 for kw in CONFIRM_KEYWORDS if kw in text_lower)
    score += min(confirm_count, 3) * 8

    prize_rub, prize_text = extract_prize(text, media)
    meta["prize_rub"] = prize_rub
    meta["prize_text"] = prize_text
    if prize_rub > 0:
        score += 5
        if prize_rub >= config.MIN_PRIZE_RUB:
            score += 5
        if prize_rub >= config.MIN_PRIZE_RUB * 5:
            score += 5
        if prize_rub >= config.MIN_PRIZE_RUB * 20:
            score += 5

    reply_markup = getattr(msg, "reply_markup", None)
    if reply_markup and hasattr(reply_markup, "rows") and reply_markup.rows:
        score += 5
        button_count = sum(len(getattr(row, "buttons", [])) for row in reply_markup.rows)
        if button_count > 1:
            score += 3

    gtype = classify_post(msg)
    meta["gtype"] = gtype

    if config.REQUIRE_BUTTON and gtype == "text":
        return -100, {**meta, "is_spam": True}

    score += TYPE_SCORE.get(gtype, 0)

    # Penalty: bot/webapp giveaway with no clear prize in text
    # These are usually low-quality bot promos where prize is hidden inside the bot
    if gtype in ("bot", "webapp") and prize_rub == 0 and not meta.get("is_native"):
        score -= 15

    subs = channel_info.get("subscriber_count", 0) or 0
    if subs >= 50000:
        score += 20
    elif subs >= 10000:
        score += 15
    elif subs >= 5000:
        score += 10
    elif subs >= 1000:
        score += 5

    rep = channel_info.get("reputation_score", 50) or 50
    valid_gw = channel_info.get("valid_giveaways", 0) or 0
    spam_posts = channel_info.get("spam_posts", 0) or 0

    # Reputation: scale -10..+15 based on 0..100 score
    score += (rep - 50) * 0.3

    # History bonus: channels with proven track record
    if valid_gw >= 10:
        score += 10
    elif valid_gw >= 5:
        score += 5
    elif valid_gw >= 2:
        score += 2

    # Spam penalty: channels with many spam posts
    if spam_posts >= 5:
        score -= 15
    elif spam_posts >= 3:
        score -= 8

    if any(phrase in text_lower for phrase in SPAM_PHRASES):
        score -= 30
        meta["is_spam"] = True

    if any(phrase in text_lower for phrase in SIGNAL_SPAM):
        return -100, {**meta, "is_spam": True}

    end_date = extract_end_date(msg)
    meta["end_date"] = end_date
    meta["participants_count"] = extract_participants_count(msg)

    if any(kw in text_lower for kw in URGENCY_KEYWORDS):
        score += 5
        meta["urgency"] = True

    forward_count = getattr(getattr(msg, "forward", None), "count", 0)
    if forward_count > 0:
        score += min(forward_count, 10)

    views = getattr(msg, "views", 0) or 0
    if views > 0:
        if views >= 100000:
            score += 5
        elif views >= 10000:
            score += 3

    # Anti-scam checks
    scam_flags = detect_scam(msg, text, channel_info)
    if scam_flags:
        meta["scam_flags"] = scam_flags
        penalty = len(scam_flags) * 10
        score -= penalty

    return score, meta


# ── Anti-scam patterns ──

SCAM_PRIZE_PATTERNS = [
    r"\b(\d{1,3})\s*000\s*000\s*₽",  # Unrealistic 1 000 000₽+
    r"\b(\d+)\s*миллион",
    r"iphone\s*\d+\s*pro\s*max.*?бесплатно",
]

REPOST_INDICATORS = [
    "переслано из", "forwarded from", "репост",
]


def detect_scam(msg, text, channel_info):
    """Detect potential scam/fake giveaway patterns. Returns list of flags."""
    flags = []
    text_lower = (text or "").lower()

    # 1. Unrealistic prizes from small/new channels
    subs = channel_info.get("subscriber_count", 0) or 0
    rep = channel_info.get("reputation_score", 50) or 50
    valid = channel_info.get("valid_giveaways", 0) or 0

    for pat in SCAM_PRIZE_PATTERNS:
        if re.search(pat, text_lower, re.IGNORECASE):
            if subs < 5000 or (valid == 0 and rep < 40):
                flags.append("unrealistic_prize")
                break

    # 2. Repost channel detection — forwarded giveaways
    fwd = getattr(msg, "fwd_from", None)
    if fwd and getattr(fwd, "from_id", None):
        if subs < 2000 and valid == 0:
            flags.append("repost_channel")

    # 3. Too many emojis (common in scam posts)
    import unicodedata
    emoji_count = sum(1 for c in text if unicodedata.category(c) == "So")
    if emoji_count > 15 and subs < 3000:
        flags.append("emoji_spam")

    # 4. Suspicious urgency + low reputation
    urgency_words = ["срочно", "только сейчас", "последний шанс", "осталось мало"]
    if any(w in text_lower for w in urgency_words) and rep < 30:
        flags.append("fake_urgency")

    # 5. Channel age + prize ratio — new channel with huge prize
    discovered = channel_info.get("discovered_at", 0) or 0
    if discovered:
        import time as _time
        age_hours = (_time.time() - discovered) / 3600
        if age_hours < 24 and valid == 0:
            flags.append("new_channel")

    return flags


def time_ago(ts):
    if ts <= 0:
        return "?"
    diff = time.time() - ts
    if diff < 60:
        return "только что"
    if diff < 3600:
        return f"{int(diff / 60)} мин назад"
    if diff < 86400:
        return f"{int(diff / 3600)} ч назад"
    return f"{int(diff / 86400)} дн назад"


def time_until(ts):
    if ts <= 0:
        return ""
    diff = ts - time.time()
    if diff <= 0:
        return "завершён"
    from datetime import datetime
    dt = datetime.fromtimestamp(ts)
    date_str = dt.strftime("%d.%m в %H:%M")
    if diff < 3600:
        return f"через {int(diff / 60)} мин ({date_str})"
    if diff < 86400:
        h = int(diff / 3600)
        return f"через {h} ч ({date_str})"
    d = int(diff / 86400)
    return f"через {d} дн ({date_str})"


def fmt_subs(n):
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)


def score_bar(score, max_score=100):
    """Visual score bar: ▰▰▰▰▱▱▱▱▱▱"""
    filled = max(0, min(10, int(score / max_score * 10)))
    return "▰" * filled + "▱" * (10 - filled)


def prize_tier(rub):
    """Return tier emoji based on prize value."""
    if rub >= 50000:
        return "💎"
    if rub >= 10000:
        return "🔥"
    if rub >= 5000:
        return "⭐"
    if rub >= 1000:
        return "🟢"
    if rub > 0:
        return "🔹"
    return "➖"


def progress_bar(value, total, width=10):
    """Text progress bar: ████░░░░░░ 42%"""
    if total <= 0:
        return "░" * width + " 0%"
    ratio = min(1.0, value / total)
    filled = int(ratio * width)
    pct = int(ratio * 100)
    return "█" * filled + "░" * (width - filled) + f" {pct}%"


def mini_bar(values, width=20):
    """Sparkline-style horizontal bar chart for distribution."""
    if not values:
        return ""
    mx = max(values) or 1
    return "".join("▇" if v / mx > 0.75 else "▅" if v / mx > 0.5 else "▃" if v / mx > 0.25 else "▁" for v in values)


def fmt_prize(rub):
    if rub >= 1_000_000:
        return f"{rub / 1_000_000:.1f}M₽"
    if rub >= 1_000:
        return f"{rub / 1_000:.1f}K₽"
    if rub > 0:
        return f"{int(rub)}₽"
    return ""
