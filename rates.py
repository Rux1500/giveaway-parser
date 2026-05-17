"""Live exchange rates: CoinGecko primary, CBR fallback, DB cache"""

import asyncio
import logging
import time

import aiohttp
import database

log = logging.getLogger("rates")

_cache = {
    "TON_RUB": 350.0,
    "USD_RUB": 95.0,
    "BTC_RUB": 6500000.0,
    "ETH_RUB": 250000.0,
    "BNB_RUB": 55000.0,
    "SOL_RUB": 15000.0,
    "NOT_RUB": 0.5,
    "DOGE_RUB": 15.0,
}

_last_fetch = 0
CACHE_TTL = 1800


_DEFAULTS = dict(_cache)


def get_rate(pair):
    return _cache.get(pair, _DEFAULTS.get(pair, 95.0))


def get_all_rates():
    return dict(_cache)


async def load_cached_rates():
    global _cache
    try:
        db_rates = await database.load_rates()
        if db_rates:
            for pair, rate in db_rates.items():
                _cache[pair] = rate
            log.info(f"Loaded rates from cache: {db_rates}")
    except Exception as e:
        log.warning(f"Could not load cached rates: {e}")


async def fetch_rates():
    global _cache, _last_fetch
    now = time.time()
    if now - _last_fetch < 60:
        return

    success = await _fetch_coingecko()
    if not success:
        success = await _fetch_cbr()

    if success:
        _last_fetch = now
        for pair, rate in _cache.items():
            try:
                await database.save_rate(pair, rate)
            except Exception:
                pass
    else:
        log.warning("All rate sources failed, using cached values")


async def _fetch_coingecko():
    global _cache
    try:
        url = (
            "https://api.coingecko.com/api/v3/simple/price"
            "?ids=the-open-network,tether,bitcoin,ethereum,binancecoin,solana,notcoin,dogecoin"
            "&vs_currencies=rub"
        )
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    log.warning(f"CoinGecko API returned status {resp.status}")
                    return False
                data = await resp.json()

                mapping = {
                    "the-open-network": "TON_RUB",
                    "tether": "USD_RUB",
                    "bitcoin": "BTC_RUB",
                    "ethereum": "ETH_RUB",
                    "binancecoin": "BNB_RUB",
                    "solana": "SOL_RUB",
                    "notcoin": "NOT_RUB",
                    "dogecoin": "DOGE_RUB",
                }

                updated = 0
                for geo_id, rate_key in mapping.items():
                    val = data.get(geo_id, {}).get("rub")
                    if val:
                        _cache[rate_key] = float(val)
                        updated += 1

                log.info(f"CoinGecko: updated {updated} rates — TON={_cache['TON_RUB']:.1f}₽ USD={_cache['USD_RUB']:.1f}₽ BTC={_cache['BTC_RUB']:.0f}₽")
                return updated > 0
    except Exception as e:
        log.warning(f"CoinGecko fetch failed: {e}")
        return False


async def _fetch_cbr():
    global _cache
    try:
        url = "https://www.cbr-xml-daily.ru/daily_json.js"
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    return False
                data = await resp.json()

                usd = data.get("Valute", {}).get("USD", {}).get("Value")
                if usd:
                    _cache["USD_RUB"] = float(usd)
                    log.info(f"CBR fallback: USD={usd}₽")
                    return True
    except Exception as e:
        log.debug(f"CBR fetch failed: {e}")
        return False


async def rates_refresh_loop():
    import config
    await fetch_rates()
    interval = config.RATES_REFRESH_INTERVAL_MIN * 60
    while True:
        await asyncio.sleep(interval)
        await fetch_rates()
