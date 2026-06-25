#!/usr/bin/env python3
import argparse
import json
import mimetypes
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from typing import Any, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo


DEFAULT_CONFIG = "stock_watch_config.json"
DEFAULT_STRATEGY_DIR = "strategies"
EASTMONEY_FIELDS = ",".join(
    [
        "f43",
        "f44",
        "f45",
        "f46",
        "f47",
        "f48",
        "f57",
        "f58",
        "f59",
        "f60",
        "f86",
        "f168",
        "f169",
        "f170",
    ]
)


@dataclass(frozen=True)
class Quote:
    symbol: str
    name: str
    price: Decimal
    previous_close: Decimal
    open_price: Optional[Decimal]
    high: Optional[Decimal]
    low: Optional[Decimal]
    volume: Optional[int]
    amount: Optional[Decimal]
    change: Decimal
    change_percent: Decimal
    turnover_rate: Optional[Decimal]
    quote_time: str
    source: str


@dataclass(frozen=True)
class Candle:
    day: str
    open_price: Decimal
    close: Decimal
    high: Decimal
    low: Decimal
    volume: int


@dataclass(frozen=True)
class IntradayPoint:
    time: str
    open_price: Decimal
    close: Decimal
    high: Decimal
    low: Decimal
    volume: int
    amount: Optional[Decimal]
    average_price: Optional[Decimal]


@dataclass(frozen=True)
class TechnicalSnapshot:
    latest_day: str
    current_ma: Dict[int, Decimal]
    previous_ma: Dict[int, Decimal]
    ma_direction: Dict[int, str]
    current_volume: Optional[int]
    average_volume: Optional[Decimal]
    volume_ratio: Optional[Decimal]
    source: str


def load_config(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fp:
        config = json.load(fp)

    if not config.get("symbol"):
        raise ValueError("config.symbol is required")
    return config


def normalize_symbol(symbol: str) -> str:
    raw = symbol.strip().lower()
    if raw.startswith(("sh", "sz")):
        return raw
    if raw.startswith(("600", "601", "603", "605", "688", "689", "900")):
        return f"sh{raw}"
    return f"sz{raw}"


def to_decimal(value: Any) -> Optional[Decimal]:
    if value in (None, "", "-"):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def configured_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def scaled_decimal(value: Any, decimals: int = 2) -> Optional[Decimal]:
    number = to_decimal(value)
    if number is None:
        return None
    return number / (Decimal(10) ** decimals)


def eastmoney_secid(symbol: str) -> str:
    normalized = normalize_symbol(symbol)
    market = "1" if normalized.startswith("sh") else "0"
    return f"{market}.{normalized[2:]}"


def fetch_url(url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 2) -> bytes:
    request = urllib.request.Request(
        url,
        headers=headers
        or {
            "User-Agent": "Mozilla/5.0 stock-watch/1.0",
            "Referer": "https://quote.eastmoney.com/",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def fetch_eastmoney_quote(symbol: str) -> Quote:
    secid = eastmoney_secid(symbol)
    url = (
        "https://push2.eastmoney.com/api/qt/stock/get"
        f"?secid={secid}&fields={EASTMONEY_FIELDS}"
    )
    payload = json.loads(fetch_url(url).decode("utf-8"))
    data = payload.get("data") or {}
    if not data or data.get("f43") in (None, "-"):
        raise ValueError(f"Eastmoney returned no usable quote for {symbol}")

    decimals = int(data.get("f59") or 2)
    price = scaled_decimal(data.get("f43"), decimals)
    previous_close = scaled_decimal(data.get("f60"), decimals)
    if price is None or previous_close is None or previous_close == 0:
        raise ValueError(f"Eastmoney quote is missing price fields for {symbol}")

    change = scaled_decimal(data.get("f169"), decimals) or (price - previous_close)
    change_percent = scaled_decimal(data.get("f170"), 2)
    if change_percent is None:
        change_percent = (price - previous_close) / previous_close * Decimal(100)

    quote_time = str(data.get("f86") or "")
    if quote_time and quote_time.isdigit():
        quote_time = datetime.fromtimestamp(int(quote_time)).strftime("%Y-%m-%d %H:%M:%S")
    else:
        quote_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    return Quote(
        symbol=normalize_symbol(symbol),
        name=str(data.get("f58") or symbol),
        price=price,
        previous_close=previous_close,
        open_price=scaled_decimal(data.get("f46"), decimals),
        high=scaled_decimal(data.get("f44"), decimals),
        low=scaled_decimal(data.get("f45"), decimals),
        volume=int(data["f47"]) if str(data.get("f47", "")).isdigit() else None,
        amount=to_decimal(data.get("f48")),
        change=change,
        change_percent=change_percent,
        turnover_rate=scaled_decimal(data.get("f168"), 2),
        quote_time=quote_time,
        source="eastmoney",
    )


def fetch_sina_quote(symbol: str) -> Quote:
    normalized = normalize_symbol(symbol)
    url = f"https://hq.sinajs.cn/list={normalized}"
    raw = fetch_url(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 stock-watch/1.0",
            "Referer": "https://finance.sina.com.cn/",
        },
    ).decode("gb18030", errors="replace")
    if '="' not in raw:
        raise ValueError(f"Sina returned an unexpected response for {symbol}")
    fields = raw.split('="', 1)[1].rsplit('"', 1)[0].split(",")
    if len(fields) < 32 or not fields[0]:
        raise ValueError(f"Sina returned no usable quote for {symbol}")

    price = to_decimal(fields[3])
    previous_close = to_decimal(fields[2])
    if price is None or previous_close is None or previous_close == 0:
        raise ValueError(f"Sina quote is missing price fields for {symbol}")

    change = price - previous_close
    change_percent = change / previous_close * Decimal(100)
    quote_date = fields[30] if len(fields) > 30 else ""
    quote_clock = fields[31] if len(fields) > 31 else ""

    return Quote(
        symbol=normalized,
        name=fields[0],
        price=price,
        previous_close=previous_close,
        open_price=to_decimal(fields[1]),
        high=to_decimal(fields[4]),
        low=to_decimal(fields[5]),
        volume=int(fields[8]) if fields[8].isdigit() else None,
        amount=to_decimal(fields[9]),
        change=change,
        change_percent=change_percent,
        turnover_rate=None,
        quote_time=f"{quote_date} {quote_clock}".strip(),
        source="sina",
    )


def fetch_tencent_quote(symbol: str) -> Quote:
    normalized = normalize_symbol(symbol)
    url = f"https://qt.gtimg.cn/q={normalized}"
    raw = fetch_url(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 stock-watch/1.0",
            "Referer": "https://gu.qq.com/",
        },
    ).decode("gb18030", errors="replace")
    if '="' not in raw:
        raise ValueError(f"Tencent returned an unexpected response for {symbol}")
    fields = raw.split('="', 1)[1].rsplit('"', 1)[0].split("~")
    if len(fields) < 35 or not fields[1]:
        raise ValueError(f"Tencent returned no usable quote for {symbol}")

    price = to_decimal(fields[3])
    previous_close = to_decimal(fields[4])
    if price is None or previous_close is None or previous_close == 0:
        raise ValueError(f"Tencent quote is missing price fields for {symbol}")

    change = to_decimal(fields[31]) or (price - previous_close)
    change_percent = to_decimal(fields[32])
    if change_percent is None:
        change_percent = (price - previous_close) / previous_close * Decimal(100)

    quote_time = fields[30]
    if len(quote_time) == 14 and quote_time.isdigit():
        quote_time = datetime.strptime(quote_time, "%Y%m%d%H%M%S").strftime("%Y-%m-%d %H:%M:%S")

    return Quote(
        symbol=normalized,
        name=fields[1],
        price=price,
        previous_close=previous_close,
        open_price=to_decimal(fields[5]),
        high=to_decimal(fields[33]),
        low=to_decimal(fields[34]),
        volume=int(fields[36]) if len(fields) > 36 and fields[36].isdigit() else None,
        amount=to_decimal(fields[37]) if len(fields) > 37 else None,
        change=change,
        change_percent=change_percent,
        turnover_rate=to_decimal(fields[38]) if len(fields) > 38 else None,
        quote_time=quote_time,
        source="tencent",
    )


def fetch_quote(symbol: str) -> Quote:
    errors = []
    for fetcher in (fetch_eastmoney_quote, fetch_tencent_quote, fetch_sina_quote):
        try:
            return fetcher(symbol)
        except Exception as exc:  # Keep the fallback path visible in the final error.
            errors.append(f"{fetcher.__name__}: {exc}")
    raise RuntimeError("; ".join(errors))


def fetch_tencent_daily_candles(symbol: str, limit: int = 80) -> List[Candle]:
    normalized = normalize_symbol(symbol)
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={normalized},day,,,{limit},"
    payload = json.loads(
        fetch_url(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 stock-watch/1.0",
                "Referer": "https://gu.qq.com/",
            },
        ).decode("utf-8")
    )
    stock_data = (payload.get("data") or {}).get(normalized) or {}
    rows = stock_data.get("day") or stock_data.get("qfqday") or []
    candles: List[Candle] = []

    for row in rows:
        if len(row) < 6:
            continue
        open_price = to_decimal(row[1])
        close = to_decimal(row[2])
        high = to_decimal(row[3])
        low = to_decimal(row[4])
        volume = to_decimal(row[5])
        if None in (open_price, close, high, low, volume):
            continue
        candles.append(
            Candle(
                day=str(row[0]),
                open_price=open_price,
                close=close,
                high=high,
                low=low,
                volume=int(volume),
            )
        )

    if not candles:
        raise ValueError(f"Tencent returned no daily candles for {symbol}")
    return candles


def fetch_eastmoney_daily_candles(symbol: str, limit: int = 80) -> List[Candle]:
    secid = eastmoney_secid(symbol)
    url = (
        "https://push2his.eastmoney.com/api/qt/stock/kline/get"
        f"?secid={secid}&klt=101&fqt=0&beg=0&end=20500101&lmt={limit}"
        "&fields1=f1,f2,f3,f4,f5,f6"
        "&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"
    )
    payload = json.loads(
        fetch_url(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 stock-watch/1.0",
                "Accept": "application/json, text/plain, */*",
                "Referer": "https://quote.eastmoney.com/",
            },
            timeout=4,
        ).decode("utf-8")
    )
    rows = ((payload.get("data") or {}).get("klines") or [])[-limit:]
    candles: List[Candle] = []

    for row in rows:
        fields = str(row).split(",")
        if len(fields) < 6:
            continue
        open_price = to_decimal(fields[1])
        close = to_decimal(fields[2])
        high = to_decimal(fields[3])
        low = to_decimal(fields[4])
        volume = to_decimal(fields[5])
        if None in (open_price, close, high, low, volume):
            continue
        candles.append(
            Candle(
                day=str(fields[0]),
                open_price=open_price,
                close=close,
                high=high,
                low=low,
                volume=int(volume),
            )
        )

    if not candles:
        raise ValueError(f"Eastmoney returned no daily candles for {symbol}")
    return candles


def fetch_daily_candles(symbol: str, limit: int = 80) -> List[Candle]:
    errors = []
    for fetcher in (fetch_tencent_daily_candles, fetch_eastmoney_daily_candles):
        try:
            return fetcher(symbol, limit)
        except Exception as exc:
            errors.append(f"{fetcher.__name__}: {exc}")
    raise RuntimeError("; ".join(errors))


def fetch_eastmoney_intraday_points(symbol: str, days: int = 1) -> List[IntradayPoint]:
    secid = eastmoney_secid(symbol)
    url = (
        "https://push2his.eastmoney.com/api/qt/stock/trends2/get"
        f"?secid={secid}"
        "&fields1=f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11"
        "&fields2=f51,f52,f53,f54,f55,f56,f57,f58"
        f"&ndays={days}&iscr=0&iscca=0"
    )
    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 stock-watch/1.0",
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://quote.eastmoney.com/",
        "Connection": "close",
    }
    last_error: Optional[Exception] = None
    raw = b""
    for attempt in range(2):
        try:
            raw = fetch_url(url, headers=headers, timeout=4)
            break
        except Exception as exc:
            last_error = exc
            if attempt < 1:
                time.sleep(0.4)
    else:
        raise RuntimeError(str(last_error) if last_error else "intraday request failed")

    payload = json.loads(raw.decode("utf-8"))
    data = payload.get("data") or {}
    rows = data.get("trends") or []
    points: List[IntradayPoint] = []

    for row in rows:
        fields = str(row).split(",")
        if len(fields) < 8:
            continue
        open_price = to_decimal(fields[1])
        close = to_decimal(fields[2])
        high = to_decimal(fields[3])
        low = to_decimal(fields[4])
        volume = to_decimal(fields[5])
        amount = to_decimal(fields[6])
        average_price = to_decimal(fields[7])
        if None in (open_price, close, high, low, volume):
            continue
        points.append(
            IntradayPoint(
                time=str(fields[0]),
                open_price=open_price,
                close=close,
                high=high,
                low=low,
                volume=int(volume),
                amount=amount,
                average_price=average_price,
            )
        )

    if not points:
        raise ValueError(f"Eastmoney returned no intraday points for {symbol}")
    return points


def fetch_tencent_intraday_points(symbol: str) -> List[IntradayPoint]:
    normalized = normalize_symbol(symbol)
    url = f"https://web.ifzq.gtimg.cn/appstock/app/minute/query?code={normalized}"
    payload = json.loads(
        fetch_url(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 stock-watch/1.0",
                "Accept": "application/json, text/plain, */*",
                "Referer": "https://gu.qq.com/",
            },
            timeout=4,
        ).decode("utf-8")
    )
    stock_data = ((payload.get("data") or {}).get(normalized) or {}).get("data") or {}
    rows = stock_data.get("data") or []
    date_raw = str(stock_data.get("date") or "")
    if len(date_raw) == 8 and date_raw.isdigit():
        day = f"{date_raw[:4]}-{date_raw[4:6]}-{date_raw[6:8]}"
    else:
        day = datetime.now().strftime("%Y-%m-%d")

    points: List[IntradayPoint] = []
    previous_volume = Decimal("0")
    previous_amount = Decimal("0")
    for row in rows:
        fields = str(row).split()
        if len(fields) < 4:
            continue
        raw_time = fields[0]
        if len(raw_time) != 4 or not raw_time.isdigit():
            continue
        price = to_decimal(fields[1])
        cumulative_volume = to_decimal(fields[2])
        cumulative_amount = to_decimal(fields[3])
        if price is None or cumulative_volume is None:
            continue
        average_price = None
        if cumulative_amount is not None and cumulative_volume > 0:
            average_price = cumulative_amount / (cumulative_volume * Decimal(100))
        minute_volume = max(cumulative_volume - previous_volume, Decimal("0"))
        minute_amount = None
        if cumulative_amount is not None:
            minute_amount = max(cumulative_amount - previous_amount, Decimal("0"))
            previous_amount = cumulative_amount
        previous_volume = cumulative_volume
        points.append(
            IntradayPoint(
                time=f"{day} {raw_time[:2]}:{raw_time[2:]}",
                open_price=price,
                close=price,
                high=price,
                low=price,
                volume=int(minute_volume),
                amount=minute_amount,
                average_price=average_price,
            )
        )

    if not points:
        raise ValueError(f"Tencent returned no intraday points for {symbol}")
    return points


def fetch_sina_intraday_points(symbol: str) -> List[IntradayPoint]:
    normalized = normalize_symbol(symbol)
    url = (
        "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
        f"CN_MarketData.getKLineData?symbol={normalized}&scale=1&ma=no&datalen=242"
    )
    raw = fetch_url(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 stock-watch/1.0",
            "Accept": "application/json,text/plain,*/*",
            "Referer": "https://finance.sina.com.cn/",
        },
        timeout=4,
    ).decode("utf-8", errors="replace").strip()
    if not raw:
        raise ValueError(f"Sina returned no intraday response for {symbol}")
    if not raw.startswith("["):
        start = raw.find("[")
        end = raw.rfind("]")
        if start >= 0 and end > start:
            raw = raw[start : end + 1]
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise ValueError(f"Sina returned an unexpected intraday payload for {symbol}")

    points: List[IntradayPoint] = []
    cumulative_amount = Decimal("0")
    cumulative_volume = Decimal("0")
    for row in rows:
        if not isinstance(row, dict):
            continue
        close = to_decimal(row.get("close"))
        open_price = to_decimal(row.get("open")) or close
        high = to_decimal(row.get("high")) or close
        low = to_decimal(row.get("low")) or close
        volume = to_decimal(row.get("volume")) or Decimal("0")
        if None in (open_price, close, high, low):
            continue
        amount = close * volume
        cumulative_amount += amount
        cumulative_volume += volume
        average_price = cumulative_amount / cumulative_volume if cumulative_volume > 0 else close
        raw_day = str(row.get("day") or "").strip()
        if len(raw_day) >= 16:
            point_time = raw_day[:16]
        else:
            point_time = f"{shanghai_now().strftime('%Y-%m-%d')} 09:30"
        points.append(
            IntradayPoint(
                time=point_time,
                open_price=open_price,
                close=close,
                high=high,
                low=low,
                volume=int(volume),
                amount=amount,
                average_price=average_price,
            )
        )

    if not points:
        raise ValueError(f"Sina returned no usable intraday points for {symbol}")
    return points


def fetch_intraday_points(symbol: str) -> List[IntradayPoint]:
    errors = []
    for fetcher in (fetch_eastmoney_intraday_points, fetch_tencent_intraday_points, fetch_sina_intraday_points):
        try:
            return fetcher(symbol)
        except Exception as exc:
            errors.append(f"{fetcher.__name__}: {exc}")
    raise RuntimeError("; ".join(errors))


def yahoo_symbol(symbol: str) -> str:
    normalized = normalize_symbol(symbol)
    suffix = "SS" if normalized.startswith("sh") else "SZ"
    return f"{normalized[2:]}.{suffix}"


def in_cn_trading_minutes(moment: datetime) -> bool:
    hour = moment.hour
    minute = moment.minute
    morning = (hour == 9 and minute >= 30) or hour == 10 or (hour == 11 and minute <= 30)
    afternoon = hour == 13 or hour == 14 or (hour == 15 and minute == 0)
    return morning or afternoon


def fetch_yahoo_intraday_points(symbol: str, start_day: str, end_day: str) -> List[IntradayPoint]:
    timezone = ZoneInfo("Asia/Shanghai")
    start_dt = datetime.strptime(start_day, "%Y-%m-%d").replace(tzinfo=timezone)
    end_dt = (datetime.strptime(end_day, "%Y-%m-%d") + timedelta(days=1)).replace(tzinfo=timezone)
    period1 = int(start_dt.timestamp())
    period2 = int(end_dt.timestamp())
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        f"{urllib.parse.quote(yahoo_symbol(symbol))}"
        f"?period1={period1}&period2={period2}&interval=1m&includePrePost=false"
    )
    payload = json.loads(
        fetch_url(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 stock-watch/1.0",
                "Accept": "application/json,text/plain,*/*",
                "Referer": "https://finance.yahoo.com/",
            },
            timeout=5,
        ).decode("utf-8")
    )
    chart = payload.get("chart") or {}
    if chart.get("error"):
        raise ValueError(f"Yahoo chart error: {chart['error']}")
    result = (chart.get("result") or [])
    if not result:
        raise ValueError(f"Yahoo returned no intraday result for {symbol}")

    timestamps = result[0].get("timestamp") or []
    quote_data = ((result[0].get("indicators") or {}).get("quote") or [{}])[0]
    opens = quote_data.get("open") or []
    closes = quote_data.get("close") or []
    highs = quote_data.get("high") or []
    lows = quote_data.get("low") or []
    volumes = quote_data.get("volume") or []
    points: List[IntradayPoint] = []
    cumulative_amount_by_day: Dict[str, Decimal] = {}
    cumulative_volume_by_day: Dict[str, Decimal] = {}

    for index, timestamp in enumerate(timestamps):
        moment = datetime.fromtimestamp(int(timestamp), timezone)
        if not in_cn_trading_minutes(moment):
            continue
        close = to_decimal(closes[index] if index < len(closes) else None)
        if close is None:
            continue
        open_price = to_decimal(opens[index] if index < len(opens) else None) or close
        high = to_decimal(highs[index] if index < len(highs) else None) or max(open_price, close)
        low = to_decimal(lows[index] if index < len(lows) else None) or min(open_price, close)
        volume_shares = to_decimal(volumes[index] if index < len(volumes) else None) or Decimal("0")
        volume_hands = max(int(volume_shares / Decimal("100")), 0)
        amount = close * Decimal(volume_hands) * Decimal("100")
        day = moment.strftime("%Y-%m-%d")
        cumulative_amount_by_day[day] = cumulative_amount_by_day.get(day, Decimal("0")) + amount
        cumulative_volume_by_day[day] = cumulative_volume_by_day.get(day, Decimal("0")) + Decimal(volume_hands)
        average_price = None
        if cumulative_volume_by_day[day] > 0:
            average_price = cumulative_amount_by_day[day] / (cumulative_volume_by_day[day] * Decimal("100"))
        points.append(
            IntradayPoint(
                time=moment.strftime("%Y-%m-%d %H:%M"),
                open_price=open_price,
                close=close,
                high=high,
                low=low,
                volume=volume_hands,
                amount=amount,
                average_price=average_price,
            )
        )

    if not points:
        raise ValueError(f"Yahoo returned no usable intraday points for {symbol}")
    return points


def group_intraday_points_by_day(points: List[IntradayPoint]) -> Dict[str, List[IntradayPoint]]:
    grouped: Dict[str, List[IntradayPoint]] = {}
    for point in points:
        grouped.setdefault(point.time[:10], []).append(point)
    return grouped


def recent_trade_days(candles: List[Candle], limit: int = 5) -> List[str]:
    return [candle.day for candle in candles[-limit:]]


def candle_for_day(candles: List[Candle], trade_day: str) -> Optional[Candle]:
    for candle in candles:
        if candle.day == trade_day:
            return candle
    return None


def candles_through_day(candles: List[Candle], trade_day: str) -> List[Candle]:
    filtered = [candle for candle in candles if candle.day <= trade_day]
    return filtered or candles


def previous_candle_for_day(candles: List[Candle], trade_day: str) -> Optional[Candle]:
    previous = None
    for candle in candles:
        if candle.day == trade_day:
            return previous
        previous = candle
    return None


def quote_for_trade_day(current_quote: Quote, candles: List[Candle], trade_day: str) -> Quote:
    current_day = quote_day(current_quote)
    if trade_day == current_day:
        return current_quote
    candle = candle_for_day(candles, trade_day)
    if candle is None:
        return current_quote
    previous_candle = previous_candle_for_day(candles, trade_day)
    previous_close = previous_candle.close if previous_candle else candle.open_price
    change = candle.close - previous_close
    change_percent = change / previous_close * Decimal(100) if previous_close > 0 else Decimal("0")
    return Quote(
        symbol=current_quote.symbol,
        name=current_quote.name,
        price=candle.close,
        previous_close=previous_close,
        open_price=candle.open_price,
        high=candle.high,
        low=candle.low,
        volume=candle.volume,
        amount=None,
        change=change,
        change_percent=change_percent,
        turnover_rate=None,
        quote_time=f"{trade_day} 15:00:00",
        source="tencent_daily",
    )


def append_daily_close_point(points: List[IntradayPoint], quote: Quote) -> List[IntradayPoint]:
    if not points:
        return points
    close_time = f"{points[-1].time[:10]} 15:00"
    if points[-1].time == close_time:
        return points
    latest = points[-1]
    return points + [
        IntradayPoint(
            time=close_time,
            open_price=quote.price,
            close=quote.price,
            high=max(quote.price, latest.close),
            low=min(quote.price, latest.close),
            volume=0,
            amount=Decimal("0"),
            average_price=latest.average_price,
        )
    ]


def clock_minutes(clock: str) -> Optional[int]:
    if len(clock) < 5 or clock[2] != ":":
        return None
    try:
        hour = int(clock[:2])
        minute = int(clock[3:5])
    except ValueError:
        return None
    return hour * 60 + minute


def current_intraday_fallback_end_clock(
    selected_day: str,
    current_day: str,
    now: Optional[datetime] = None,
) -> Optional[str]:
    current = now or shanghai_now()
    if selected_day != current_day or selected_day != current.strftime("%Y-%m-%d"):
        return None
    close_time = current.replace(hour=15, minute=0, second=0, microsecond=0)
    if current >= close_time:
        return None
    open_time = current.replace(hour=9, minute=30, second=0, microsecond=0)
    if current < open_time:
        return "09:30"
    return current.strftime("%H:%M")


def should_append_daily_close_point(
    selected_day: str,
    current_day: str,
    now: Optional[datetime] = None,
) -> bool:
    current = now or shanghai_now()
    if selected_day != current_day:
        return True
    if selected_day != current.strftime("%Y-%m-%d"):
        return True
    close_time = current.replace(hour=15, minute=0, second=0, microsecond=0)
    return current >= close_time


def quote_day(quote: Quote) -> str:
    if len(quote.quote_time) >= 10 and quote.quote_time[4] == "-" and quote.quote_time[7] == "-":
        return quote.quote_time[:10]
    return datetime.now().strftime("%Y-%m-%d")


def average(values: List[Decimal]) -> Optional[Decimal]:
    if not values:
        return None
    return sum(values) / Decimal(len(values))


def moving_average(values: List[Decimal], period: int) -> Optional[Decimal]:
    if period <= 0 or len(values) < period:
        return None
    return average(values[-period:])


def configured_ints(values: Iterable[Any]) -> List[int]:
    result = []
    for value in values:
        try:
            converted = int(value)
        except (TypeError, ValueError):
            continue
        if converted > 0:
            result.append(converted)
    return result


def configured_pairs(values: Iterable[Any]) -> List[List[int]]:
    pairs = []
    for value in values:
        if not isinstance(value, list) or len(value) != 2:
            continue
        try:
            first = int(value[0])
            second = int(value[1])
        except (TypeError, ValueError):
            continue
        if first > 0 and second > 0 and first != second:
            pairs.append([first, second])
    return pairs


def technical_enabled(config: Dict[str, Any]) -> bool:
    return bool((config.get("technical") or {}).get("enabled"))


def build_technical_snapshot(
    config: Dict[str, Any],
    quote: Quote,
    candles: Optional[List[Candle]] = None,
) -> Optional[TechnicalSnapshot]:
    technical = config.get("technical") or {}
    if not technical.get("enabled"):
        return None

    ma_periods = configured_ints(technical.get("ma_periods") or [5, 10, 20])
    volume_avg_period = int(technical.get("volume_avg_period") or 5)
    history_days = max(int(technical.get("history_days") or 80), max(ma_periods or [20]) + 5, volume_avg_period + 5)
    if candles is None:
        candles = fetch_daily_candles(config["symbol"], history_days)

    current_day = quote_day(quote)
    if candles and candles[-1].day == current_day:
        previous_candles = candles[:-1]
        current_candle = candles[-1]
    else:
        previous_candles = candles
        current_candle = None

    previous_closes = [candle.close for candle in previous_candles]
    current_closes = previous_closes + [quote.price]
    previous_ma: Dict[int, Decimal] = {}
    current_ma: Dict[int, Decimal] = {}
    ma_direction: Dict[int, str] = {}

    for period in ma_periods:
        previous_value = moving_average(previous_closes, period)
        current_value = moving_average(current_closes, period)
        if previous_value is not None:
            previous_ma[period] = previous_value
        if current_value is not None:
            current_ma[period] = current_value
        if previous_value is not None and current_value is not None:
            if current_value > previous_value:
                ma_direction[period] = "上行"
            elif current_value < previous_value:
                ma_direction[period] = "下行"
            else:
                ma_direction[period] = "走平"

    current_volume = current_candle.volume if current_candle else quote.volume
    previous_volumes = [Decimal(candle.volume) for candle in previous_candles[-volume_avg_period:]]
    average_volume = average(previous_volumes)
    volume_ratio = None
    if current_volume is not None and average_volume is not None and average_volume > 0:
        volume_ratio = Decimal(current_volume) / average_volume

    return TechnicalSnapshot(
        latest_day=current_day,
        current_ma=current_ma,
        previous_ma=previous_ma,
        ma_direction=ma_direction,
        current_volume=current_volume,
        average_volume=average_volume,
        volume_ratio=volume_ratio,
        source="tencent_daily",
    )


def quantize(value: Any, places: str = "0.01") -> Decimal:
    number = to_decimal(value)
    if number is None:
        raise ValueError(f"cannot quantize non-numeric value: {value!r}")
    return number.quantize(Decimal(places))


def format_percent(value: Any) -> str:
    if value is None:
        return "--"
    return f"{quantize(value)}%"


def format_ratio(value: Any) -> str:
    if value is None:
        return "--"
    return f"{quantize(value)}x"


def format_volume(value: Optional[int | Decimal]) -> str:
    if value is None:
        return "--"
    number = Decimal(value)
    if number >= Decimal("10000"):
        return f"{quantize(number / Decimal('10000'))}万手"
    return f"{int(number)}手"


def format_ma(snapshot: Optional[TechnicalSnapshot]) -> str:
    if snapshot is None or not snapshot.current_ma:
        return "--"
    parts = []
    for period in sorted(snapshot.current_ma):
        value = snapshot.current_ma[period]
        direction = snapshot.ma_direction.get(period)
        suffix = f"/{direction}" if direction else ""
        parts.append(f"MA{period} {quantize(value)}{suffix}")
    return " ".join(parts)


def format_technical_lines(snapshot: Optional[TechnicalSnapshot]) -> str:
    if snapshot is None:
        return "技术指标: --"
    return "\n".join(
        [
            f"均线: {format_ma(snapshot)}",
            f"成交量: {format_volume(snapshot.current_volume)}",
            f"近均量: {format_volume(snapshot.average_volume)}",
            f"量比: {format_ratio(snapshot.volume_ratio)}",
        ]
    )


def format_quote(quote: Quote) -> str:
    return (
        f"{quote.name}({quote.symbol}) "
        f"现价 {quantize(quote.price)} "
        f"涨跌 {quantize(quote.change)} "
        f"涨跌幅 {quantize(quote.change_percent)}% "
        f"换手 {format_percent(quote.turnover_rate)} "
        f"昨收 {quantize(quote.previous_close)} "
        f"时间 {quote.quote_time} "
        f"来源 {quote.source}"
    )


def format_quote_lines(quote: Quote) -> str:
    return "\n".join(
        [
            f"名称: {quote.name}({quote.symbol})",
            f"现价: {quantize(quote.price)}",
            f"涨跌: {quantize(quote.change)}",
            f"涨跌幅: {quantize(quote.change_percent)}%",
            f"换手率: {format_percent(quote.turnover_rate)}",
            f"昨收: {quantize(quote.previous_close)}",
            f"时间: {quote.quote_time}",
            f"来源: {quote.source}",
        ]
    )


def decimal_json(value: Any, places: str = "0.01") -> Optional[str]:
    if value is None:
        return None
    return str(quantize(value, places))


def quote_to_payload(quote: Quote) -> Dict[str, Any]:
    return {
        "symbol": quote.symbol,
        "name": quote.name,
        "price": decimal_json(quote.price),
        "previous_close": decimal_json(quote.previous_close),
        "open_price": decimal_json(quote.open_price),
        "high": decimal_json(quote.high),
        "low": decimal_json(quote.low),
        "volume": quote.volume,
        "amount": str(quote.amount) if quote.amount is not None else None,
        "change": decimal_json(quote.change),
        "change_percent": decimal_json(quote.change_percent),
        "turnover_rate": decimal_json(quote.turnover_rate),
        "quote_time": quote.quote_time,
        "source": quote.source,
    }


def technical_to_payload(snapshot: Optional[TechnicalSnapshot]) -> Optional[Dict[str, Any]]:
    if snapshot is None:
        return None
    return {
        "latest_day": snapshot.latest_day,
        "ma": {str(period): decimal_json(value) for period, value in snapshot.current_ma.items()},
        "ma_direction": snapshot.ma_direction,
        "current_volume": snapshot.current_volume,
        "average_volume": decimal_json(snapshot.average_volume),
        "volume_ratio": decimal_json(snapshot.volume_ratio),
        "source": snapshot.source,
    }


def daily_one_way_downtrend(quote: Quote, snapshot: Optional[TechnicalSnapshot]) -> bool:
    if snapshot is None:
        return False
    ma5 = snapshot.current_ma.get(5)
    ma10 = snapshot.current_ma.get(10)
    if ma5 is None or ma10 is None:
        return False
    below_short_ma = quote.price < ma5 and quote.price < ma10
    negative_day = quote.change < 0 or quote.price < quote.previous_close
    tracked_directions = [
        snapshot.ma_direction[period]
        for period in (5, 10, 20)
        if period in snapshot.ma_direction
    ]
    short_ma_down = len(tracked_directions) >= 2 and all(
        direction == "下行" for direction in tracked_directions
    )
    return below_short_ma and negative_day and short_ma_down


def downtrend_defense_enabled(settings: Dict[str, Any]) -> bool:
    return configured_bool(settings.get("downtrend_defense"), True)


def daily_downtrend_guard_active(
    quote: Quote,
    snapshot: Optional[TechnicalSnapshot],
    settings: Dict[str, Any],
) -> bool:
    return downtrend_defense_enabled(settings) and daily_one_way_downtrend(quote, snapshot)


def downtrend_blocks_cash_buy(settings: Dict[str, Any]) -> bool:
    return configured_bool(settings.get("downtrend_disable_cash_buy"), True)


def downtrend_buyback_ratio(settings: Dict[str, Any]) -> Decimal:
    ratio = to_decimal(settings.get("downtrend_buyback_ratio"))
    if ratio is None:
        ratio = Decimal("0.5")
    if ratio > 1:
        ratio = ratio / Decimal("100")
    return min(max(ratio, Decimal("0")), Decimal("1"))


def downtrend_limited_buyback_shares(
    shares: int,
    lot_size: int,
    settings: Dict[str, Any],
) -> int:
    if shares <= 0:
        return 0
    ratio = downtrend_buyback_ratio(settings)
    return min(shares, round_to_lot(Decimal(shares) * ratio, lot_size))


def merge_quote_into_candles(candles: List[Candle], quote: Quote) -> List[Candle]:
    current_day = quote_day(quote)
    open_price = quote.open_price or quote.price
    high = max(value for value in [quote.high, quote.price] if value is not None)
    low = min(value for value in [quote.low, quote.price] if value is not None)
    volume = quote.volume or 0

    if candles and candles[-1].day == current_day:
        latest = candles[-1]
        merged = candles[:-1]
        merged.append(
            Candle(
                day=latest.day,
                open_price=quote.open_price or latest.open_price,
                close=quote.price,
                high=max(latest.high, high),
                low=min(latest.low, low),
                volume=quote.volume or latest.volume,
            )
        )
        return merged

    return candles + [
        Candle(
            day=current_day,
            open_price=open_price,
            close=quote.price,
            high=high,
            low=low,
            volume=volume,
        )
    ]


def add_price_level(
    levels: Dict[str, Dict[str, Any]],
    label: str,
    price: Optional[Decimal],
    current_price: Decimal,
    side: str,
) -> None:
    if price is None or price <= 0:
        return
    if side == "support" and price > current_price:
        return
    if side == "resistance" and price < current_price:
        return

    rounded = quantize(price)
    key = str(rounded)
    if key not in levels:
        levels[key] = {"price": rounded, "labels": []}
    if label not in levels[key]["labels"]:
        levels[key]["labels"].append(label)


def has_similar_level(levels: Dict[str, Dict[str, Any]], price: Decimal, tolerance: Decimal = Decimal("0.012")) -> bool:
    for item in levels.values():
        existing = item["price"]
        if existing > 0 and abs(existing - price) / existing <= tolerance:
            return True
    return False


def add_swing_levels(
    levels: Dict[str, Dict[str, Any]],
    candles: List[Candle],
    current_price: Decimal,
    side: str,
    limit: int = 5,
) -> None:
    if len(candles) < 5:
        return

    swings: List[Decimal] = []
    recent = candles[-70:]
    for index in range(1, len(recent) - 1):
        previous_candle = recent[index - 1]
        candle = recent[index]
        next_candle = recent[index + 1]
        if side == "support":
            price = candle.low
            if price <= previous_candle.low and price <= next_candle.low and price <= current_price:
                swings.append(price)
        else:
            price = candle.high
            if price >= previous_candle.high and price >= next_candle.high and price >= current_price:
                swings.append(price)

    swings = sorted(set(swings), reverse=side == "support")
    added = 0
    for price in swings:
        if has_similar_level(levels, price):
            continue
        add_price_level(levels, "日线拐点", price, current_price, side)
        added += 1
        if added >= limit:
            break


def finalize_levels(
    levels: Dict[str, Dict[str, Any]],
    current_price: Decimal,
    side: str,
    limit: int = 5,
) -> List[Dict[str, Any]]:
    reverse = side == "support"
    ordered = sorted(levels.values(), key=lambda item: item["price"], reverse=reverse)
    result = []
    for item in ordered[:limit]:
        price = item["price"]
        distance = abs(price - current_price) / current_price * Decimal(100)
        result.append(
            {
                "label": " / ".join(item["labels"]),
                "price": decimal_json(price),
                "distance_percent": decimal_json(distance),
            }
        )
    return result


def parsed_decimal(value: Optional[str]) -> Optional[Decimal]:
    if value is None:
        return None
    return to_decimal(value)


def market_phase(quote: Quote) -> str:
    try:
        quote_time = datetime.strptime(quote.quote_time, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return "未知时段"

    clock = quote_time.time()
    if clock.hour > 15 or (clock.hour == 15 and clock.minute >= 0):
        return "收盘后"
    if (clock.hour == 9 and clock.minute >= 30) or 10 <= clock.hour < 15:
        return "盘中"
    return "非交易时段"


def build_close_analysis(
    quote: Quote,
    technical_snapshot: Optional[TechnicalSnapshot],
    candles: List[Candle],
) -> Dict[str, Any]:
    merged_candles = merge_quote_into_candles(candles, quote)
    supports: Dict[str, Dict[str, Any]] = {}
    resistances: Dict[str, Dict[str, Any]] = {}

    add_price_level(supports, "昨收", quote.previous_close, quote.price, "support")
    add_price_level(resistances, "昨收", quote.previous_close, quote.price, "resistance")
    add_price_level(supports, "日内低点", quote.low, quote.price, "support")
    add_price_level(resistances, "日内高点", quote.high, quote.price, "resistance")

    for period in (5, 10, 20, 30):
        if len(merged_candles) < period:
            continue
        window = merged_candles[-period:]
        add_price_level(
            supports,
            f"{period}日低点",
            min(candle.low for candle in window),
            quote.price,
            "support",
        )
        add_price_level(
            resistances,
            f"{period}日高点",
            max(candle.high for candle in window),
            quote.price,
            "resistance",
        )

    if technical_snapshot is not None:
        for period, value in technical_snapshot.current_ma.items():
            label = f"MA{period}"
            side = "support" if value <= quote.price else "resistance"
            add_price_level(supports if side == "support" else resistances, label, value, quote.price, side)

    add_swing_levels(supports, merged_candles, quote.price, "support")
    add_swing_levels(resistances, merged_candles, quote.price, "resistance")

    support_levels = finalize_levels(supports, quote.price, "support")
    resistance_levels = finalize_levels(resistances, quote.price, "resistance")
    nearest_support = parsed_decimal(support_levels[0]["price"]) if support_levels else None
    nearest_resistance = parsed_decimal(resistance_levels[0]["price"]) if resistance_levels else None

    ma5 = technical_snapshot.current_ma.get(5) if technical_snapshot else None
    ma10 = technical_snapshot.current_ma.get(10) if technical_snapshot else None
    ma20 = technical_snapshot.current_ma.get(20) if technical_snapshot else None
    volume_ratio = technical_snapshot.volume_ratio if technical_snapshot else None

    risk_flags = []
    strength_flags = []
    if ma20 is not None and quote.price < ma20:
        risk_flags.append("现价在 MA20 下方")
    if ma10 is not None and quote.price < ma10:
        risk_flags.append("现价在 MA10 下方")
    if quote.change_percent <= Decimal("-3"):
        risk_flags.append("跌幅超过 3%")
    if volume_ratio is not None and volume_ratio >= Decimal("1.5") and quote.change < 0:
        risk_flags.append("放量下跌")
    if daily_one_way_downtrend(quote, technical_snapshot):
        risk_flags.append("日线单边下跌")

    if ma5 is not None and quote.price > ma5:
        strength_flags.append("现价站上 MA5")
    if ma5 is not None and ma10 is not None and ma5 >= ma10:
        strength_flags.append("MA5 未弱于 MA10")
    if volume_ratio is not None and volume_ratio >= Decimal("1.2") and quote.change > 0:
        strength_flags.append("上涨伴随量能")

    near_support = nearest_support is not None and quote.price <= nearest_support * Decimal("1.012")
    if len(risk_flags) >= 3:
        posture = "风险偏高"
        action = "优先控制仓位；若反抽不能收回 MA10，适合减仓或执行止损纪律。"
    elif len(risk_flags) >= 2:
        posture = "弱势观察"
        action = "不建议无条件硬扛；跌破最近承接位后减仓，收回 MA10 再重新评估。"
    elif near_support:
        posture = "承接位附近"
        action = "先看最近承接位是否有效；缩量止跌可以观察，放量跌破则降低仓位。"
    elif len(strength_flags) >= 2:
        posture = "持有观察"
        action = "短线结构尚可；未跌破 MA5/最近承接位前，不需要因为日内波动一次性抛售。"
    else:
        posture = "中性震荡"
        action = "用最近承接位做防守线，上方压力位附近再看量能决定是否减仓。"

    defense_line = nearest_support or ma20 or quote.previous_close
    take_profit_line = nearest_resistance
    return {
        "phase": market_phase(quote),
        "posture": posture,
        "action": action,
        "defense_line": decimal_json(defense_line),
        "take_profit_line": decimal_json(take_profit_line),
        "support_levels": support_levels,
        "resistance_levels": resistance_levels,
        "risk_flags": risk_flags,
        "strength_flags": strength_flags,
        "notes": [
            "承接和压力来自日线拐点、日内高低点和均线，持仓成本在做 T 模块单独测算。",
            "承接位有效的观察条件是跌到附近后不再放量下破，并能重新收回短均线。",
            "这只是规则化监控，不构成投资建议，也不会自动交易。",
        ],
    }


def configured_position(config: Dict[str, Any]) -> Dict[str, Any]:
    position = config.get("position") or {}
    cost_price = to_decimal(position.get("cost_price"))
    try:
        shares = int(position.get("shares") or 0)
    except (TypeError, ValueError):
        shares = 0
    return {"cost_price": cost_price, "shares": max(shares, 0), "settings": position}


def t_trade_fee_settings(config: Dict[str, Any]) -> Dict[str, Decimal]:
    settings = ((config.get("position") or {}).get("t_trade") or {})
    fee_settings = settings.get("fees") if isinstance(settings.get("fees"), dict) else {}

    def configured_decimal(name: str, default: str) -> Decimal:
        value = fee_settings.get(name, settings.get(name))
        parsed = to_decimal(value)
        return parsed if parsed is not None else Decimal(default)

    return {
        "commission_rate": configured_decimal("commission_rate", "0"),
        "min_commission": configured_decimal("min_commission", "0"),
        "stamp_tax_rate": configured_decimal("stamp_tax_rate", "0.0005"),
        "transfer_fee_rate": configured_decimal("transfer_fee_rate", "0.00001"),
    }


def side_commission(amount: Decimal, fee_settings: Dict[str, Decimal]) -> Decimal:
    if amount <= 0:
        return Decimal("0")
    rate = fee_settings["commission_rate"]
    minimum = fee_settings["min_commission"]
    commission = amount * rate
    if minimum > 0:
        commission = max(commission, minimum)
    return commission


def matched_t_profit_after_fees(
    config: Dict[str, Any],
    sell_cash: Decimal,
    sell_shares: int,
    buy_cash: Decimal,
    buy_shares: int,
) -> Dict[str, Any]:
    matched_shares = min(sell_shares, buy_shares)
    if matched_shares <= 0 or sell_shares <= 0 or buy_shares <= 0:
        return {
            "matched_shares": 0,
            "sell_cash": Decimal("0"),
            "buy_cash": Decimal("0"),
            "gross_profit": Decimal("0"),
            "fees": Decimal("0"),
            "net_profit": Decimal("0"),
            "commission": Decimal("0"),
            "stamp_tax": Decimal("0"),
            "transfer_fee": Decimal("0"),
        }

    matched_decimal = Decimal(matched_shares)
    matched_sell_cash = sell_cash / Decimal(sell_shares) * matched_decimal
    matched_buy_cash = buy_cash / Decimal(buy_shares) * matched_decimal
    fee_settings = t_trade_fee_settings(config)
    commission = (
        side_commission(matched_sell_cash, fee_settings)
        + side_commission(matched_buy_cash, fee_settings)
    )
    stamp_tax = matched_sell_cash * fee_settings["stamp_tax_rate"]
    transfer_fee = Decimal("0")
    if str(config.get("symbol") or "").lower().startswith("sh"):
        transfer_fee = (matched_sell_cash + matched_buy_cash) * fee_settings["transfer_fee_rate"]
    fees = commission + stamp_tax + transfer_fee
    gross_profit = matched_sell_cash - matched_buy_cash
    return {
        "matched_shares": matched_shares,
        "sell_cash": matched_sell_cash,
        "buy_cash": matched_buy_cash,
        "gross_profit": gross_profit,
        "fees": fees,
        "net_profit": gross_profit - fees,
        "commission": commission,
        "stamp_tax": stamp_tax,
        "transfer_fee": transfer_fee,
    }


def round_to_lot(shares: Decimal, lot_size: int) -> int:
    if lot_size <= 0:
        lot_size = 100
    rounded = int(shares) // lot_size * lot_size
    return max(rounded, 0)


def build_position_analysis(
    config: Dict[str, Any],
    quote: Quote,
    manual_summary: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    position = configured_position(config)
    cost_price = position["cost_price"]
    shares = position["shares"]
    if cost_price is None or cost_price <= 0 or shares <= 0:
        return None

    share_count = Decimal(shares)
    cost_value = cost_price * share_count
    market_value = quote.price * share_count
    pnl = market_value - cost_value
    pnl_percent = pnl / cost_value * Decimal(100)
    rebound_to_cost = (cost_price - quote.price) / quote.price * Decimal(100)
    t_trade_settings = position["settings"].get("t_trade") or {}
    available_cash = to_decimal(t_trade_settings.get("available_cash")) or Decimal("0")
    net_cash_flow = to_decimal((manual_summary or {}).get("net_cash_flow")) or Decimal("0")
    actual_cash = available_cash + net_cash_flow
    actual_shares = shares
    actual_market_value = market_value
    actual_cost_value = cost_value
    actual_cost_price = cost_price
    actual_pnl = pnl
    actual_pnl_percent = pnl_percent
    if manual_summary:
        try:
            actual_shares = int(manual_summary.get("actual_holding_shares") or shares)
        except (TypeError, ValueError):
            actual_shares = shares
        actual_market_value = to_decimal(manual_summary.get("actual_market_value")) or actual_market_value
        actual_cost_value = to_decimal(manual_summary.get("actual_cost_value")) or actual_cost_value
        actual_cost_price = to_decimal(manual_summary.get("actual_cost_price")) or actual_cost_price
        actual_pnl = to_decimal(manual_summary.get("actual_pnl")) or actual_pnl
        actual_pnl_percent = to_decimal(manual_summary.get("actual_pnl_percent")) or actual_pnl_percent
    total_assets = actual_market_value + actual_cash

    return {
        "trade_day": quote_day(quote),
        "cost_price": decimal_json(cost_price, "0.001"),
        "shares": shares,
        "cost_value": decimal_json(cost_value),
        "market_value": decimal_json(market_value),
        "pnl": decimal_json(pnl),
        "pnl_percent": decimal_json(pnl_percent),
        "rebound_to_cost_percent": decimal_json(max(rebound_to_cost, Decimal("0"))),
        "available_cash": decimal_json(available_cash),
        "actual_cash": decimal_json(actual_cash),
        "cash_change": decimal_json(net_cash_flow),
        "actual_shares": actual_shares,
        "actual_cost_price": decimal_json(actual_cost_price, "0.001"),
        "actual_cost_value": decimal_json(actual_cost_value),
        "actual_market_value": decimal_json(actual_market_value),
        "actual_pnl": decimal_json(actual_pnl),
        "actual_pnl_percent": decimal_json(actual_pnl_percent),
        "total_assets": decimal_json(total_assets),
    }


def level_price(levels: List[Dict[str, Any]], index: int, fallback: Decimal) -> Decimal:
    if len(levels) > index:
        parsed = parsed_decimal(levels[index].get("price"))
        if parsed is not None:
            return parsed
    return fallback


def price_zone(center: Decimal, lower_pct: str, upper_pct: str) -> Dict[str, str]:
    lower = center * (Decimal("1") - Decimal(lower_pct))
    upper = center * (Decimal("1") + Decimal(upper_pct))
    return {"low": decimal_json(lower), "high": decimal_json(upper)}


def estimate_cost_after_t(
    cost_price: Decimal,
    holding_shares: int,
    t_shares: int,
    buy_price: Decimal,
    sell_price: Decimal,
) -> Dict[str, Any]:
    gross_profit = max(sell_price - buy_price, Decimal("0")) * Decimal(t_shares)
    reduction_per_share = gross_profit / Decimal(holding_shares) if holding_shares > 0 else Decimal("0")
    new_cost = cost_price - reduction_per_share
    return {
        "gross_profit": decimal_json(gross_profit),
        "cost_reduction_per_share": decimal_json(reduction_per_share, "0.001"),
        "estimated_cost_price": decimal_json(new_cost, "0.001"),
        "assumption": "未扣交易费用和滑点",
    }


def next_market_day(day: str) -> str:
    try:
        current = datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        current = shanghai_now().replace(tzinfo=None)
    current = current + timedelta(days=1)
    while current.weekday() >= 5:
        current = current + timedelta(days=1)
    return current.strftime("%Y-%m-%d")


def t_trade_share_count(position: Dict[str, Any], weak: bool) -> int:
    holding_shares = position["shares"]
    settings = position["settings"].get("t_trade") or {}
    lot_size = int(settings.get("lot_size") or 100)
    core_shares = t_trade_core_shares(position)
    if core_shares is not None:
        return max_t_trade_shares(position)
    weak_ratio = to_decimal(settings.get("weak_ratio")) or Decimal("0.15")
    normal_ratio = to_decimal(settings.get("normal_ratio")) or Decimal("0.25")
    max_shares = int(settings.get("max_shares") or holding_shares)
    ratio = weak_ratio if weak else normal_ratio
    t_shares = round_to_lot(Decimal(holding_shares) * ratio, lot_size)
    if max_shares > 0:
        t_shares = min(t_shares, round_to_lot(Decimal(max_shares), lot_size))
    return min(t_shares, round_to_lot(Decimal(holding_shares), lot_size))


def t_trade_core_shares(position: Dict[str, Any]) -> Optional[int]:
    holding_shares = position["shares"]
    settings = position["settings"].get("t_trade") or {}
    lot_size = int(settings.get("lot_size") or 100)
    raw = settings.get("core_shares", settings.get("reserve_shares", settings.get("base_shares")))
    if raw in (None, ""):
        return None
    try:
        core_shares = int(raw)
    except (TypeError, ValueError):
        return None
    core_shares = max(0, min(core_shares, holding_shares))
    return round_to_lot(Decimal(core_shares), lot_size)


def t_trade_no_net_add(settings: Dict[str, Any]) -> bool:
    value = settings.get("no_net_add", settings.get("disable_net_add", False))
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def max_t_trade_shares(position: Dict[str, Any]) -> int:
    holding_shares = position["shares"]
    settings = position["settings"].get("t_trade") or {}
    lot_size = int(settings.get("lot_size") or 100)
    core_shares = t_trade_core_shares(position)
    if core_shares is not None:
        tradeable_limit = round_to_lot(Decimal(max(holding_shares - core_shares, 0)), lot_size)
        try:
            max_shares = int(settings.get("max_shares") or tradeable_limit)
        except (TypeError, ValueError):
            max_shares = tradeable_limit
        configured_limit = round_to_lot(Decimal(max_shares), lot_size) if max_shares > 0 else tradeable_limit
        return min(tradeable_limit, configured_limit)
    max_ratio = to_decimal(settings.get("max_position_ratio")) or Decimal("0.333")
    ratio_limit = round_to_lot(Decimal(holding_shares) * max_ratio, lot_size)
    try:
        max_shares = int(settings.get("max_shares") or ratio_limit or holding_shares)
    except (TypeError, ValueError):
        max_shares = ratio_limit or holding_shares
    configured_limit = round_to_lot(Decimal(max_shares), lot_size) if max_shares > 0 else ratio_limit
    limits = [round_to_lot(Decimal(holding_shares), lot_size)]
    if ratio_limit > 0:
        limits.append(ratio_limit)
    if configured_limit > 0:
        limits.append(configured_limit)
    return min(limits)


def cash_t_trade_shares(available_cash: Decimal, buy_price: Decimal, lot_size: int, cash_usage_ratio: Decimal) -> int:
    if available_cash <= 0 or buy_price <= 0:
        return 0
    usable_cash = available_cash * cash_usage_ratio
    return round_to_lot(usable_cash / buy_price, lot_size)


def t_trade_cash_target(settings: Dict[str, Any]) -> Decimal:
    for key in ("target_closing_cash", "cash_target", "cash_floor"):
        value = to_decimal(settings.get(key))
        if value is not None and value >= 0:
            return value
    return Decimal("5000")


def cash_excess_for_t(available_cash: Decimal, cash_target: Decimal) -> Decimal:
    return max(available_cash - cash_target, Decimal("0"))


def target_safe_cash_buy_shares(
    available_cash: Decimal,
    cash_target: Decimal,
    buy_price: Decimal,
    lot_size: int,
    cash_usage_ratio: Decimal,
) -> int:
    return cash_t_trade_shares(cash_excess_for_t(available_cash, cash_target), buy_price, lot_size, cash_usage_ratio)


def buyback_shares_for_cash_target(
    cash_after_sell: Decimal,
    cash_target: Decimal,
    buy_price: Decimal,
    desired_shares: int,
    lot_size: int,
) -> int:
    if desired_shares <= 0:
        return 0
    if buy_price <= 0:
        return desired_shares
    max_buy_cash = max(cash_after_sell - cash_target, Decimal("0"))
    return min(desired_shares, round_to_lot(max_buy_cash / buy_price, lot_size))


def closing_cash_gap(projected_cash: Decimal, cash_target: Decimal) -> Decimal:
    return projected_cash - cash_target


def build_t_trade_plan(
    config: Dict[str, Any],
    quote: Quote,
    technical_snapshot: Optional[TechnicalSnapshot],
    analysis: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    position = configured_position(config)
    cost_price = position["cost_price"]
    holding_shares = position["shares"]
    settings = position["settings"].get("t_trade") or {}
    if cost_price is None or cost_price <= 0 or holding_shares <= 0:
        return None

    mode = str(settings.get("mode") or "buy_first").strip().lower()
    hybrid_mode = mode in ("hybrid", "mixed", "cash_plus_reverse")
    one_way_downtrend = daily_downtrend_guard_active(quote, technical_snapshot, settings)
    sell_first = mode in ("sell_first", "reverse", "no_cash", "cashless") or hybrid_mode or one_way_downtrend
    posture = str(analysis.get("posture") or "")
    is_weak = "弱" in posture or "风险" in posture or one_way_downtrend
    base_t_shares = t_trade_share_count(position, is_weak)
    lot_size = int(settings.get("lot_size") or 100)
    available_cash = to_decimal(settings.get("available_cash")) or Decimal("0")
    cash_usage_ratio = to_decimal(settings.get("cash_usage_ratio")) or Decimal("0.98")
    cash_target = t_trade_cash_target(settings)
    cash_excess = cash_excess_for_t(available_cash, cash_target)
    core_shares = t_trade_core_shares(position)
    max_dynamic_shares = max_t_trade_shares(position)

    supports = analysis.get("support_levels") or []
    resistances = analysis.get("resistance_levels") or []
    first_support = level_price(supports, 0, quote.price * Decimal("0.985"))
    second_support = level_price(supports, 1, first_support * Decimal("0.97"))
    first_resistance = level_price(resistances, 0, quote.price * Decimal("1.025"))
    second_resistance = level_price(resistances, 1, first_resistance * Decimal("1.03"))
    ma5 = technical_snapshot.current_ma.get(5) if technical_snapshot else None
    ma10 = technical_snapshot.current_ma.get(10) if technical_snapshot else None

    buy_center = min(first_support, quote.price * Decimal("0.992"))
    buy_zone = price_zone(buy_center, "0.004", "0.012")
    stop_line = first_support * Decimal("0.985")
    sell_center = first_resistance
    sell_zone = price_zone(sell_center, "0.004", "0.008")
    strong_sell = second_resistance
    if ma5 is not None and ma5 > first_resistance:
        strong_sell = min(strong_sell, ma5)

    cash_buy_shares = min(
        target_safe_cash_buy_shares(available_cash, cash_target, buy_center, lot_size, cash_usage_ratio),
        max_dynamic_shares,
    )
    if one_way_downtrend and downtrend_blocks_cash_buy(settings):
        cash_buy_shares = 0
    quarter_shares = round_to_lot(Decimal(holding_shares) * Decimal("0.25"), lot_size)
    reverse_t_shares = max(base_t_shares, quarter_shares if is_weak else base_t_shares)
    reverse_t_shares = min(reverse_t_shares, max_dynamic_shares)
    aggressive_t_shares = max_dynamic_shares
    reverse_buyback_shares = buyback_shares_for_cash_target(
        available_cash + sell_center * Decimal(reverse_t_shares),
        cash_target,
        buy_center,
        max_dynamic_shares,
        lot_size,
    )
    aggressive_buyback_shares = buyback_shares_for_cash_target(
        available_cash + sell_center * Decimal(aggressive_t_shares),
        cash_target,
        buy_center,
        aggressive_t_shares,
        lot_size,
    )
    if one_way_downtrend:
        reverse_buyback_shares = downtrend_limited_buyback_shares(reverse_buyback_shares, lot_size, settings)
        aggressive_buyback_shares = downtrend_limited_buyback_shares(aggressive_buyback_shares, lot_size, settings)
    t_shares = reverse_t_shares if sell_first else cash_buy_shares or base_t_shares
    paired_t_shares = reverse_buyback_shares if sell_first else t_shares
    estimated = estimate_cost_after_t(cost_price, holding_shares, paired_t_shares, buy_center, sell_center)
    cash_needed = buy_center * Decimal(reverse_buyback_shares if sell_first else t_shares)
    cash_released = sell_center * Decimal(t_shares)
    projected_cash_after_cash_t = available_cash - buy_center * Decimal(cash_buy_shares)
    projected_cash_after_reverse_t = (
        available_cash
        + sell_center * Decimal(reverse_t_shares)
        - buy_center * Decimal(reverse_buyback_shares)
    )
    spread_percent = (sell_center - buy_center) / buy_center * Decimal(100) if buy_center > 0 else Decimal("0")
    cash_t_profit = max(sell_center - buy_center, Decimal("0")) * Decimal(cash_buy_shares)
    cash_t_cost = buy_center * Decimal(cash_buy_shares)
    cash_t_sell_value = sell_center * Decimal(cash_buy_shares)
    reverse_t_profit = max(sell_center - buy_center, Decimal("0")) * Decimal(reverse_buyback_shares)
    aggressive_t_profit = max(sell_center - buy_center, Decimal("0")) * Decimal(aggressive_buyback_shares)
    daily_bias_parts = []
    if ma5 is not None and quote.price < ma5:
        daily_bias_parts.append("现价低于 MA5")
    if ma10 is not None and quote.price < ma10:
        daily_bias_parts.append("现价低于 MA10")
    if technical_snapshot and all(direction == "下行" for direction in technical_snapshot.ma_direction.values()):
        daily_bias_parts.append("短中均线同步下行")
    if one_way_downtrend:
        daily_bias_parts.append("日线单边下跌防守")
    if not daily_bias_parts:
        daily_bias_parts.append("日线未出现明显单边弱势")

    if hybrid_mode:
        if one_way_downtrend:
            style = (
                f"单边下跌防守T，保留{core_shares}股底仓不动，"
                f"{max_dynamic_shares}股只等反抽做倒T"
                if core_shares is not None
                else "单边下跌防守T，只等反抽做倒T"
            )
        elif core_shares is not None:
            style = f"保留{core_shares}股底仓不动，{max_dynamic_shares}股做T，收盘现金目标约{decimal_json(cash_target, '1')}元"
        else:
            style = f"正反T按分时先后切换，收盘现金目标约{decimal_json(cash_target, '1')}元"
        primary_action = "先涨反T，先跌只观察" if one_way_downtrend else "先跌正T，先涨反T"
        if one_way_downtrend:
            buyback_percent = decimal_json(downtrend_buyback_ratio(settings) * Decimal(100), "1")
            sell_trigger = (
                f"若先反抽到 {decimal_json(first_resistance)} 附近但量能跟不上，"
                f"先卖出约 {reverse_t_shares} 股；回落后最多先买回 {reverse_buyback_shares} 股"
                f"（防守比例 {buyback_percent}%），剩余等收回 MA5/MA10 再评估"
            )
            buy_trigger = (
                f"若先回落到 {decimal_json(first_support)} 附近，单边下跌防守不做现金正T、"
                "不新增仓位；只有先卖出后，才按卖出资金和防守比例分批买回"
            )
            second_buy_trigger = "B2 只作为先卖后的第二批买回观察；放量下破时保留现金，不补第二笔"
            failure_rule = f"跌破 {decimal_json(stop_line)} 且放量时停止现金买入和买回；卖出后若放量站稳 {decimal_json(strong_sell)} 上方，不追高买回"
        else:
            sell_trigger = (
                f"若先反抽到 {decimal_json(first_resistance)} 附近但量能跟不上，"
                f"先卖出约 {reverse_t_shares} 股；回落后计划买回约 {reverse_buyback_shares} 股，"
                f"尽量让收盘现金不低于 {decimal_json(cash_target, '1')} 元"
            )
            buy_trigger = (
                f"若先回落到 {decimal_json(first_support)} 附近且不放量跌破，"
                f"先用超过 {decimal_json(cash_target, '1')} 元的现金余量买约 {cash_buy_shares} 股；"
                f"若在 B 区内明显远离均线后开始转涨，也可提前先买；若已先卖，则按卖出资金和现金目标分批买回"
            )
            second_buy_trigger = "若继续回落到第二承接区，优先用卖出资金分批买回；买回后仍保留约5000元现金，不为凑股数追高"
            failure_rule = f"跌破 {decimal_json(stop_line)} 且放量时停止现金买入；卖出后若放量站稳 {decimal_json(strong_sell)} 上方，不追高买回"
        funding_label = "可用现金"
        funding_value = available_cash
        sequence_rules = (
            [
                f"核心底仓 {core_shares} 股不动，最多动用 {max_dynamic_shares} 股做T。",
                "日线单边下跌时，先跌只观察，不用现金做正T。",
                f"只有先反抽到压力区卖出后，回落才最多买回 {reverse_buyback_shares} 股。",
                "B/B2 买回必须缩量止跌；放量下破承接区时保留现金。",
                "未重新收回 MA5/MA10 前，不把卖出资金一次性打满买回。",
            ]
            if one_way_downtrend
            else [
                f"核心底仓 {core_shares} 股不动，最多动用 {max_dynamic_shares} 股做T。",
                f"先跌到承接区且缩量止跌，先用超过 {decimal_json(cash_target, '1')} 元现金目标的余量做正T。",
                "若在 B 区内明显远离均线后开始转涨，可不等完整量价确认先买一笔。",
                "先涨到压力区但量能跟不上，才用可T仓反T；反T用推荐仓位，不默认打满三分之一仓。",
                "现金T和反T按分时先后切换，同一天可以在买后卖、卖后再买，但仍以收盘现金目标为底线。",
            ]
        )
    elif sell_first:
        style = "单边下跌防守倒T" if one_way_downtrend else "无现金倒T" if is_weak else "先卖后买倒T"
        primary_action = "先涨反T，先跌等待" if one_way_downtrend else "先卖后买"
        sell_trigger = (
            f"反抽到 {decimal_json(first_resistance)} 附近但量能跟不上，先卖出 T 仓；"
            f"回落后最多先买回 {reverse_buyback_shares} 股，剩余等趋势修复"
            if one_way_downtrend
            else f"反抽到 {decimal_json(first_resistance)} 附近但量能跟不上，先卖出 T 仓，等回落再买回同等股数"
        )
        buy_trigger = (
            f"卖出后回落到 {decimal_json(first_support)} 附近不放量跌破，最多先买回 {reverse_buyback_shares} 股；"
            "先跌未卖时不新增仓位"
            if one_way_downtrend
            else f"卖出后回落到 {decimal_json(first_support)} 附近不放量跌破，再买回同等 T 仓"
        )
        second_buy_trigger = (
            "若继续回落到第二承接区，只在缩量止跌时买回剩余计划；放量下破先保留现金"
            if one_way_downtrend
            else "若继续回落到第二承接区，只有缩量止跌才分批买回；放量下破先保留现金"
        )
        failure_rule = (
            f"跌破 {decimal_json(stop_line)} 且放量时停止买回；卖出后若放量站稳 {decimal_json(strong_sell)} 上方，不追高买回"
            if one_way_downtrend
            else f"卖出后若放量站稳 {decimal_json(strong_sell)} 上方，不追高买回；先接受少量降仓，等待下一次回落"
        )
        funding_label = "预计释放资金"
        funding_value = cash_released
        sequence_rules = (
            [
                "日线单边下跌时，即使配置为先买后卖，也临时切为防守倒T。",
                "第一步只等反抽到压力区，不在下跌途中新增仓位。",
                f"卖出后最多先买回 {reverse_buyback_shares} 股，放量下破承接区时保留现金。",
            ]
            if one_way_downtrend
            else [
                "没有现金时只能做倒 T：先卖已有底仓，再用卖出资金买回。",
                "第一步不要在弱势低位卖，优先等反抽到压力区。",
                "卖出后如果没有回落，不要为了凑回股数追高买回。",
            ]
        )
    else:
        style = "弱势低吸高抛" if is_weak else "区间做T"
        primary_action = "先买后卖"
        sell_trigger = f"反抽到 {decimal_json(first_resistance)} 附近量能跟不上，先卖出同等 T 仓"
        buy_trigger = (
            f"靠近 {decimal_json(first_support)} 不放量跌破，且分时能重新站回低吸区上沿再考虑 T 仓；"
            f"若在 B 区内明显远离均线后开始转涨，也可以先买一笔"
        )
        second_buy_trigger = "只有第一承接失守后快速缩量止跌才看，放量下破不补第二笔"
        failure_rule = f"跌破 {decimal_json(stop_line)} 后 T 仓止损或停止加仓，避免把做 T 变成补仓"
        funding_label = "预计所需现金"
        funding_value = cash_needed
        sequence_rules = [
            "先买后卖只用 T 仓，底仓不在低位恐慌卖出。",
            "当天买入后必须有反抽到卖区才完成 T；不到卖区不强行操作。",
            "低吸失败时优先退出 T 仓，不能继续扩大仓位。",
        ]

    return {
        "strategy_scope": "next_session",
        "strategy_date": next_market_day(quote_day(quote)),
        "title": "次日做 T 计划",
        "mode": "hybrid" if hybrid_mode else "sell_first" if sell_first else "buy_first",
        "primary_action": primary_action,
        "style": style,
        "daily_bias": "，".join(daily_bias_parts),
        "available_cash": decimal_json(available_cash),
        "cash_target": decimal_json(cash_target),
        "cash_excess": decimal_json(cash_excess),
        "core_shares": core_shares,
        "tradeable_shares": max_dynamic_shares,
        "no_net_add": one_way_downtrend,
        "downtrend_defense": one_way_downtrend,
        "downtrend_buyback_ratio_percent": (
            decimal_json(downtrend_buyback_ratio(settings) * Decimal(100), "1")
            if one_way_downtrend
            else None
        ),
        "cash_usage_ratio_percent": decimal_json(cash_usage_ratio * Decimal(100)),
        "base_t_shares": base_t_shares,
        "cash_buy_shares": cash_buy_shares,
        "cash_buy_cost": decimal_json(cash_t_cost),
        "cash_sell_value": decimal_json(cash_t_sell_value),
        "cash_t_profit": decimal_json(cash_t_profit),
        "reverse_t_shares": reverse_t_shares,
        "reverse_buyback_shares": reverse_buyback_shares,
        "aggressive_t_shares": aggressive_t_shares,
        "aggressive_buyback_shares": aggressive_buyback_shares,
        "reverse_t_profit": decimal_json(reverse_t_profit),
        "aggressive_t_profit": decimal_json(aggressive_t_profit),
        "max_t_shares": max_dynamic_shares,
        "max_position_ratio_percent": decimal_json(Decimal(aggressive_t_shares) / Decimal(holding_shares) * Decimal(100)),
        "t_shares": t_shares,
        "t_ratio_percent": decimal_json(Decimal(t_shares) / Decimal(holding_shares) * Decimal(100)),
        "cash_needed": decimal_json(cash_needed),
        "cash_released": decimal_json(cash_released),
        "funding_label": funding_label,
        "funding_value": decimal_json(funding_value),
        "projected_cash_after_cash_t": decimal_json(projected_cash_after_cash_t),
        "projected_cash_after_reverse_t": decimal_json(projected_cash_after_reverse_t),
        "cash_target_gap_after_cash_t": decimal_json(closing_cash_gap(projected_cash_after_cash_t, cash_target)),
        "cash_target_gap_after_reverse_t": decimal_json(closing_cash_gap(projected_cash_after_reverse_t, cash_target)),
        "buy_zone": buy_zone,
        "buy_trigger": buy_trigger,
        "second_buy_zone": price_zone(second_support, "0.006", "0.010"),
        "second_buy_trigger": second_buy_trigger,
        "sell_zone": sell_zone,
        "sell_trigger": sell_trigger,
        "strong_sell_zone": price_zone(strong_sell, "0.003", "0.008"),
        "strong_sell_trigger": "若放量收回第一压力，再看第二压力或 MA5，不能追高加仓",
        "stop_line": decimal_json(stop_line),
        "failure_rule": failure_rule,
        "spread_percent": decimal_json(spread_percent),
        "estimated_after_t": estimated,
        "rules": sequence_rules,
    }


def zone_bounds(zone: Optional[Dict[str, Any]]) -> Optional[Dict[str, Decimal]]:
    if not zone:
        return None
    low = to_decimal(zone.get("low"))
    high = to_decimal(zone.get("high"))
    if low is None or high is None:
        return None
    return {"low": min(low, high), "high": max(low, high)}


def zone_midpoint(zone: Dict[str, Decimal]) -> Decimal:
    return (zone["low"] + zone["high"]) / Decimal("2")


def separate_buy_sell_zones(
    sell_zone: Dict[str, str],
    buy_zone: Dict[str, str],
    min_gap: Decimal = Decimal("0.01"),
) -> Tuple[Dict[str, str], Dict[str, str], bool]:
    sell_bounds = zone_bounds(sell_zone)
    buy_bounds = zone_bounds(buy_zone)
    if sell_bounds is None or buy_bounds is None:
        return sell_zone, buy_zone, False
    if sell_bounds["low"] > buy_bounds["high"]:
        return sell_zone, buy_zone, False

    adjusted_buy_high = sell_bounds["low"] - min_gap
    adjusted_buy_low = buy_bounds["low"]
    if adjusted_buy_high < adjusted_buy_low:
        adjusted_buy_low = max(Decimal("0.01"), adjusted_buy_high - min_gap)
    return sell_zone, bounded_price_zone(adjusted_buy_low, adjusted_buy_high), True


def intraday_execution_price(kind: str, point: IntradayPoint, zone: Dict[str, Decimal]) -> Decimal:
    if kind == "sell":
        return min(max(point.close, zone["low"]), point.high)
    return max(min(point.close, zone["high"]), point.low)


def price_in_zone(price: Decimal, zone: Dict[str, Decimal]) -> bool:
    return zone["low"] <= price <= zone["high"]


def chart_zone_payload(kind: str, label: str, zone: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    bounds = zone_bounds(zone)
    if bounds is None:
        return None
    return {
        "type": kind,
        "label": label,
        "low": decimal_json(bounds["low"]),
        "high": decimal_json(bounds["high"]),
    }


def intraday_point_to_payload(point: IntradayPoint) -> Dict[str, Any]:
    return {
        "time": point.time,
        "open": decimal_json(point.open_price),
        "close": decimal_json(point.close),
        "high": decimal_json(point.high),
        "low": decimal_json(point.low),
        "volume": point.volume,
        "amount": decimal_json(point.amount),
        "average_price": decimal_json(point.average_price),
    }


def build_daily_chart(
    config: Dict[str, Any],
    candles: List[Candle],
    quote: Quote,
    analysis: Dict[str, Any],
) -> Dict[str, Any]:
    merged_candles = merge_quote_into_candles(candles, quote)
    technical = config.get("technical") or {}
    ma_periods = configured_ints(technical.get("ma_periods") or [5, 10, 20])
    if not ma_periods:
        ma_periods = [5, 10, 20]

    closes: List[Decimal] = []
    points = []
    previous_close: Optional[Decimal] = None
    for candle in merged_candles:
        closes.append(candle.close)
        change = candle.close - previous_close if previous_close is not None else Decimal("0")
        change_percent = change / previous_close * Decimal(100) if previous_close is not None and previous_close > 0 else Decimal("0")
        ma_values = {}
        for period in ma_periods:
            ma_value = moving_average(closes, period)
            if ma_value is not None:
                ma_values[str(period)] = decimal_json(ma_value)
        points.append(
            {
                "day": candle.day,
                "open": decimal_json(candle.open_price),
                "close": decimal_json(candle.close),
                "high": decimal_json(candle.high),
                "low": decimal_json(candle.low),
                "volume": candle.volume,
                "change": decimal_json(change),
                "change_percent": decimal_json(change_percent),
                "ma": ma_values,
            }
        )
        previous_close = candle.close

    max_points = min(max(web_history_days(config), 90), 160)
    visible_points = points[-max_points:]
    levels = []
    for level in analysis.get("support_levels") or []:
        levels.append({"type": "support", "label": level.get("label"), "price": level.get("price")})
    for level in analysis.get("resistance_levels") or []:
        levels.append({"type": "resistance", "label": level.get("label"), "price": level.get("price")})

    return {
        "points": visible_points,
        "selected_day": quote_day(quote),
        "ma_periods": [str(period) for period in ma_periods],
        "levels": levels,
        "source": "tencent_daily",
        "hint": "日线图显示最近K线、成交量、均线以及当前策略使用的承接/压力位；切回分时可查看当日B/S触达。",
    }


def point_touches_zone(point: IntradayPoint, zone: Dict[str, Decimal]) -> bool:
    return point.low <= zone["high"] and point.high >= zone["low"]


def find_zone_touch_index(
    points: List[IntradayPoint],
    zone: Dict[str, Decimal],
    start_index: int = 0,
    reverse: bool = True,
) -> Optional[int]:
    if not points:
        return None
    start_index = max(0, min(start_index, len(points) - 1))
    indexes = range(len(points) - 1, start_index - 1, -1) if reverse else range(start_index, len(points))
    for index in indexes:
        if point_touches_zone(points[index], zone):
            return index
    return None


def find_zone_touch(
    points: List[IntradayPoint],
    zone: Dict[str, Decimal],
    start_index: int = 0,
    reverse: bool = True,
) -> Optional[IntradayPoint]:
    index = find_zone_touch_index(points, zone, start_index=start_index, reverse=reverse)
    if index is None:
        return None
    return points[index]


def volume_profile(points: List[IntradayPoint], index: int, window: int = 20) -> Dict[str, Any]:
    if index < 0 or index >= len(points):
        return {
            "window": window,
            "volume": None,
            "average_volume": None,
            "ratio": None,
            "state": "无量能数据",
        }
    point = points[index]
    start = max(0, index - window)
    baseline = average([Decimal(item.volume) for item in points[start:index] if item.volume > 0])
    ratio = None
    state = "量能基准不足"
    if baseline is not None and baseline > 0:
        ratio = Decimal(point.volume) / baseline
        if ratio >= Decimal("2"):
            state = "明显放量"
        elif ratio >= Decimal("1.25"):
            state = "温和放量"
        elif ratio <= Decimal("0.70"):
            state = "缩量"
        else:
            state = "平量"
    return {
        "window": window,
        "volume": point.volume,
        "average_volume": decimal_json(baseline),
        "ratio": decimal_json(ratio),
        "state": state,
    }


def volume_confirms_signal(kind: str, profile: Dict[str, Any]) -> bool:
    ratio = to_decimal(profile.get("ratio"))
    if ratio is None:
        return True
    if kind == "sell":
        return ratio >= Decimal("1.20")
    return ratio <= Decimal("1.50")


def find_volume_aware_touch_index(
    points: List[IntradayPoint],
    zone: Dict[str, Decimal],
    kind: str,
    start_index: int = 0,
    window: int = 20,
) -> Optional[int]:
    first_touch = None
    for index in range(max(0, start_index), len(points)):
        if not point_touches_zone(points[index], zone):
            continue
        if first_touch is None:
            first_touch = index
        profile = volume_profile(points, index, window=window)
        if volume_confirms_signal(kind, profile):
            return index
    return first_touch


def find_rebound_buy_index(
    points: List[IntradayPoint],
    zone: Dict[str, Decimal],
    start_index: int = 0,
    distance_ratio: Decimal = Decimal("0.012"),
) -> Optional[int]:
    if not points:
        return None
    for index in range(max(0, start_index), len(points)):
        point = points[index]
        if not point_touches_zone(point, zone):
            continue
        if point.average_price is None or point.average_price <= 0:
            continue
        prev_point = points[index - 1] if index > 0 else None
        turning_up = prev_point is not None and point.close > prev_point.close and point.close >= point.open_price
        far_below_avg = point.close <= point.average_price * (Decimal("1") - distance_ratio)
        if turning_up and far_below_avg:
            return index
    return None


def bounded_price_zone(low: Decimal, high: Decimal) -> Dict[str, str]:
    return {"low": decimal_json(min(low, high)), "high": decimal_json(max(low, high))}


def intraday_strategy_signal(
    kind: str,
    label: str,
    points: List[IntradayPoint],
    index: Optional[int],
    point: Optional[IntradayPoint],
    zone: Dict[str, str],
    description: str,
) -> Optional[Dict[str, Any]]:
    bounds = zone_bounds(zone)
    if bounds is None or point is None:
        return None
    profile = volume_profile(points, index if index is not None else -1)
    volume_confirmed = volume_confirms_signal(kind, profile)
    status = "量价确认" if volume_confirmed else "价格触达"
    price = intraday_execution_price(kind, point, bounds)
    return {
        "type": kind,
        "label": label,
        "time": point.time,
        "price": decimal_json(price),
        "low": decimal_json(bounds["low"]),
        "high": decimal_json(bounds["high"]),
        "active": False,
        "touched": True,
        "status": status,
        "volume_confirmed": volume_confirmed,
        "volume": profile.get("volume"),
        "volume_average": profile.get("average_volume"),
        "volume_ratio": profile.get("ratio"),
        "volume_state": profile.get("state"),
        "description": f"{description}；量能 {profile.get('state')}",
    }
    return None


def intraday_signal_payload(
    kind: str,
    label: str,
    points: List[IntradayPoint],
    zone: Optional[Dict[str, Any]],
    quote: Quote,
    description: str,
) -> Optional[Dict[str, Any]]:
    bounds = zone_bounds(zone)
    if bounds is None:
        return None
    latest = points[-1] if points else None
    touched = find_zone_touch(points, bounds)
    marker = touched or latest
    if marker is None:
        return None

    latest_in_zone = price_in_zone(quote.price, bounds)
    touched_zone = touched is not None
    price = marker.close if touched_zone else zone_midpoint(bounds)
    return {
        "type": kind,
        "label": label,
        "time": marker.time,
        "price": decimal_json(price),
        "low": decimal_json(bounds["low"]),
        "high": decimal_json(bounds["high"]),
        "active": latest_in_zone,
        "touched": touched_zone,
        "status": "触发区" if latest_in_zone else "已触达" if touched_zone else "计划",
        "description": description,
    }


def build_today_reverse_t_strategy(
    config: Dict[str, Any],
    points: List[IntradayPoint],
    quote: Quote,
    manual_summary: Optional[Dict[str, Any]] = None,
    locked_zones: Optional[Dict[str, Any]] = None,
    technical_snapshot: Optional[TechnicalSnapshot] = None,
) -> Optional[Dict[str, Any]]:
    position = configured_position(config)
    cost_price = position["cost_price"]
    holding_shares = position["shares"]
    if cost_price is None or cost_price <= 0 or holding_shares <= 0 or not points:
        return None

    latest = points[-1]
    closes = [point.close for point in points]
    high_candidates = [point.high for point in points] + [point.close for point in points]
    low_candidates = [point.low for point in points] + [point.close for point in points]
    if quote.high is not None:
        high_candidates.append(quote.high)
    if quote.low is not None:
        low_candidates.append(quote.low)
    day_high = max(high_candidates)
    day_low = min(low_candidates)
    average_price = latest.average_price or average(closes) or quote.price
    settings = position["settings"].get("t_trade") or {}
    one_way_downtrend = daily_downtrend_guard_active(quote, technical_snapshot, settings)
    weak_intraday = quote.change < 0 or quote.price < quote.previous_close or quote.price < average_price or one_way_downtrend
    lot_size = int(settings.get("lot_size") or 100)
    mode = str(settings.get("mode") or "sell_first").strip().lower()
    hybrid_mode = mode in ("hybrid", "mixed", "cash_plus_reverse")
    base_t_shares = t_trade_share_count(position, weak_intraday)
    max_dynamic_shares = max_t_trade_shares(position)
    available_cash = to_decimal(settings.get("available_cash")) or Decimal("0")
    cash_usage_ratio = to_decimal(settings.get("cash_usage_ratio")) or Decimal("0.98")
    cash_target = t_trade_cash_target(settings)
    cash_excess = cash_excess_for_t(available_cash, cash_target)
    core_shares = t_trade_core_shares(position)

    sell_low = max(quote.previous_close * Decimal("0.995"), day_high * Decimal("0.985"))
    sell_high = max(day_high * Decimal("1.003"), sell_low * Decimal("1.002"))
    buy_low = max(day_low * Decimal("1.006"), average_price * Decimal("0.992"))
    buy_high = min(quote.previous_close * Decimal("0.986"), average_price * Decimal("1.010"), quote.price * Decimal("1.006"))
    if buy_high <= buy_low:
        buy_high = buy_low * Decimal("1.008")
    second_buy_low = day_low * Decimal("0.996")
    second_buy_high = max(day_low * Decimal("1.012"), second_buy_low * Decimal("1.006"))

    sell_zone = bounded_price_zone(sell_low, sell_high)
    buy_zone = bounded_price_zone(buy_low, buy_high)
    second_buy_zone = bounded_price_zone(second_buy_low, second_buy_high)
    strong_sell_zone = bounded_price_zone(sell_high, sell_high * Decimal("1.012"))
    stop_line = second_buy_low * Decimal("0.992")
    zones_locked = False
    zones_adjusted = False
    if locked_zones:
        for key, fallback in (
            ("sell_zone", sell_zone),
            ("buy_zone", buy_zone),
            ("second_buy_zone", second_buy_zone),
            ("strong_sell_zone", strong_sell_zone),
        ):
            bounds = zone_bounds(locked_zones.get(key))
            if bounds is None:
                continue
            zones_locked = True
            locked_value = bounded_price_zone(bounds["low"], bounds["high"])
            if key == "sell_zone":
                sell_zone = locked_value
            elif key == "buy_zone":
                buy_zone = locked_value
            elif key == "second_buy_zone":
                second_buy_zone = locked_value
            elif key == "strong_sell_zone":
                strong_sell_zone = locked_value
        locked_stop = to_decimal(locked_zones.get("stop_line"))
        if locked_stop is not None:
            zones_locked = True
            stop_line = locked_stop
    sell_zone, buy_zone, zones_adjusted = separate_buy_sell_zones(sell_zone, buy_zone)
    sell_bounds = zone_bounds(sell_zone)
    buy_bounds = zone_bounds(buy_zone)
    second_buy_bounds = zone_bounds(second_buy_zone)

    volume_window = 20
    first_sell_index = find_volume_aware_touch_index(points, sell_bounds, "sell", window=volume_window) if sell_bounds else None
    first_rebound_buy_index = find_rebound_buy_index(points, buy_bounds, distance_ratio=Decimal("0.012")) if buy_bounds else None
    first_buy_index = (
        first_rebound_buy_index
        if first_rebound_buy_index is not None
        else find_volume_aware_touch_index(points, buy_bounds, "buy", window=volume_window)
        if buy_bounds
        else None
    )
    buy_index = None
    second_buy_index = None
    buy_reference = zone_midpoint(buy_bounds) if buy_bounds else quote.price
    cash_buy_shares = min(
        target_safe_cash_buy_shares(available_cash, cash_target, buy_reference, lot_size, cash_usage_ratio),
        max_dynamic_shares,
    )
    if one_way_downtrend and downtrend_blocks_cash_buy(settings):
        cash_buy_shares = 0
    sell_index = first_sell_index
    cash_first = (
        hybrid_mode
        and cash_buy_shares > 0
        and first_buy_index is not None
        and (first_sell_index is None or first_buy_index < first_sell_index)
    )
    quarter_shares = round_to_lot(Decimal(holding_shares) * Decimal("0.25"), lot_size)
    reverse_t_shares = min(
        max(base_t_shares, quarter_shares if weak_intraday else base_t_shares),
        max_dynamic_shares,
    ) if hybrid_mode else base_t_shares
    t_shares = cash_buy_shares if cash_first else reverse_t_shares
    if t_shares <= 0:
        return None

    if cash_first:
        buy_index = first_buy_index
        sell_index = (
            find_volume_aware_touch_index(points, sell_bounds, "sell", start_index=buy_index + 1, window=volume_window)
            if sell_bounds and buy_index is not None
            else None
        )
    elif sell_index is not None:
        buy_index = (
            find_volume_aware_touch_index(points, buy_bounds, "buy", start_index=sell_index + 1, window=volume_window)
            if buy_bounds
            else None
        )
        second_buy_index = (
            find_volume_aware_touch_index(points, second_buy_bounds, "buy", start_index=sell_index + 1, window=volume_window)
            if second_buy_bounds
            else None
        )

    sell_point = points[sell_index] if sell_index is not None else None
    buy_point = points[buy_index] if buy_index is not None else None
    second_buy_point = points[second_buy_index] if second_buy_index is not None else None

    if cash_first:
        signal_specs = (
            intraday_strategy_signal(
                "buy",
                "B",
                points,
                buy_index,
                buy_point,
                buy_zone,
                "先触达承接区，用可用现金先买；B 区内若远离均线后开始转涨，可提前买入",
            ),
            intraday_strategy_signal("sell", "S", points, sell_index, sell_point, sell_zone, "现金买入后冲高触达卖出区"),
        )
    else:
        signal_specs = (
            intraday_strategy_signal("sell", "S", points, sell_index, sell_point, sell_zone, "先触达压力区，按可T仓位先卖"),
            intraday_strategy_signal("buy", "B", points, buy_index, buy_point, buy_zone, "卖出后回落触达买回区"),
            intraday_strategy_signal("buy", "B2", points, second_buy_index, second_buy_point, second_buy_zone, "继续回落触达补买区"),
        )
    signals = [
        signal
        for signal in signal_specs
        if signal is not None
    ]

    sell_price = (
        intraday_execution_price("sell", sell_point, sell_bounds)
        if sell_point and sell_bounds
        else zone_midpoint(sell_bounds)
        if sell_bounds
        else quote.price
    )
    buyback_reference = (
        intraday_execution_price("buy", buy_point, buy_bounds)
        if buy_point and buy_bounds
        else intraday_execution_price("buy", second_buy_point, second_buy_bounds)
        if second_buy_point and second_buy_bounds
        else zone_midpoint(buy_bounds)
        if buy_bounds
        else quote.price
    )
    planned_buyback_shares = t_shares
    if one_way_downtrend and not cash_first:
        planned_buyback_shares = downtrend_limited_buyback_shares(planned_buyback_shares, lot_size, settings)
    if not cash_first and sell_point:
        planned_buyback_shares = buyback_shares_for_cash_target(
            available_cash + sell_price * Decimal(t_shares),
            cash_target,
            buyback_reference,
            max_dynamic_shares if hybrid_mode else t_shares,
            lot_size,
        )
        if one_way_downtrend:
            planned_buyback_shares = downtrend_limited_buyback_shares(planned_buyback_shares, lot_size, settings)
    buy_allocations = []
    if cash_first and buy_point:
        buy_allocations.append(("B1", buy_point, cash_buy_shares))
    elif buy_point and second_buy_point:
        first_shares = round_to_lot(Decimal(planned_buyback_shares) * Decimal("0.5"), lot_size)
        if first_shares <= 0:
            first_shares = min(planned_buyback_shares, lot_size)
        second_shares = planned_buyback_shares - first_shares
        if first_shares > 0:
            buy_allocations.append(("B1", buy_point, first_shares))
        if second_shares > 0:
            buy_allocations.append(("B2", second_buy_point, second_shares))
    elif buy_point:
        if planned_buyback_shares > 0:
            buy_allocations.append(("B1", buy_point, planned_buyback_shares))
    elif second_buy_point:
        if planned_buyback_shares > 0:
            buy_allocations.append(("B2", second_buy_point, planned_buyback_shares))

    def buy_allocation_price(label: str, point: IntradayPoint) -> Decimal:
        bounds = second_buy_bounds if label == "B2" else buy_bounds
        if bounds is None:
            return point.close
        return intraday_execution_price("buy", point, bounds)

    if buy_allocations:
        buy_cash = sum(buy_allocation_price(label, point) * Decimal(shares) for label, point, shares in buy_allocations)
        buy_price = buy_cash / Decimal(sum(shares for _label, _point, shares in buy_allocations))
    else:
        buy_cash = None
        buy_price = zone_midpoint(buy_bounds) if buy_bounds else quote.price
    estimated_t_shares = t_shares if cash_first else planned_buyback_shares
    estimated = estimate_cost_after_t(cost_price, holding_shares, estimated_t_shares, buy_price, sell_price)
    cash_released = Decimal("0")
    cash_needed = buy_cash if buy_cash is not None else Decimal("0")
    spread_percent = (sell_price - buy_price) / buy_price * Decimal(100) if buy_price > 0 else Decimal("0")
    stock_change_amount = quote.change * Decimal(holding_shares)
    trades = []
    if cash_first:
        for label, point, shares in buy_allocations:
            price = buy_allocation_price(label, point)
            trades.append(
                {
                    "side": "buy",
                    "label": label,
                    "shares": shares,
                    "price": decimal_json(price),
                    "time": point.time,
                    "amount": decimal_json(price * Decimal(shares)),
                }
            )
        if sell_point and buy_allocations:
            sell_shares = sum(shares for _label, _point, shares in buy_allocations)
            trades.append(
                {
                    "side": "sell",
                    "label": "S",
                    "shares": sell_shares,
                    "price": decimal_json(sell_price),
                    "time": sell_point.time,
                    "amount": decimal_json(sell_price * Decimal(sell_shares)),
                }
            )
    elif sell_point:
        trades.append(
            {
                "side": "sell",
                "label": "S",
                "shares": t_shares,
                "price": decimal_json(sell_price),
                "time": sell_point.time,
                "amount": decimal_json(sell_price * Decimal(t_shares)),
            }
        )
        for label, point, shares in buy_allocations:
            price = buy_allocation_price(label, point)
            trades.append(
                {
                    "side": "buy",
                    "label": label,
                    "shares": shares,
                    "price": decimal_json(price),
                    "time": point.time,
                    "amount": decimal_json(price * Decimal(shares)),
                }
            )
    trades = sorted(trades, key=lambda trade: trade.get("time") or "")
    sell_shares = sum(int(trade.get("shares") or 0) for trade in trades if trade.get("side") == "sell")
    buy_shares = sum(int(trade.get("shares") or 0) for trade in trades if trade.get("side") == "buy")
    sell_cash = sum((to_decimal(trade.get("amount")) or Decimal("0")) for trade in trades if trade.get("side") == "sell")
    buy_cash_total = sum((to_decimal(trade.get("amount")) or Decimal("0")) for trade in trades if trade.get("side") == "buy")
    cash_released = sell_cash
    cash_needed = buy_cash_total
    net_share_change = buy_shares - sell_shares
    ending_shares = holding_shares + net_share_change
    net_cash_flow = sell_cash - buy_cash_total
    projected_closing_cash = available_cash + net_cash_flow
    cash_target_gap = closing_cash_gap(projected_closing_cash, cash_target)
    t_profit_breakdown = matched_t_profit_after_fees(config, sell_cash, sell_shares, buy_cash_total, buy_shares)
    realized_profit = t_profit_breakdown["net_profit"]
    floating_t_profit = realized_profit
    floating_t_profit_status = "未形成完整T收益"
    floating_t_profit_basis = ""
    if t_profit_breakdown["matched_shares"] > 0:
        floating_t_profit_status = t_profit_status if "t_profit_status" in locals() else "已完成配对收益测算"
        floating_t_profit_basis = "matched"
    elif cash_first and buy_allocations:
        floating_shares = sum(shares for _label, _point, shares in buy_allocations)
        floating_t_profit = (quote.price - buy_price) * Decimal(floating_shares)
        floating_t_profit_status = "推荐B后按当前价浮动测算，未等S配对"
        floating_t_profit_basis = "buy_to_current"
    elif sell_point and sell_shares > 0:
        floating_t_profit = (sell_price - quote.price) * Decimal(sell_shares)
        floating_t_profit_status = "推荐S后按当前价浮动测算，未等B配对"
        floating_t_profit_basis = "sell_to_current"
    current_position_value = quote.price * Decimal(ending_shares)
    previous_close_position_value = quote.previous_close * Decimal(holding_shares)
    daily_profit = current_position_value - previous_close_position_value + sell_cash - buy_cash_total
    for signal in signals:
        target_label = "B1" if signal.get("label") == "B" else signal.get("label")
        signal_trade = next((trade for trade in trades if trade.get("label") == target_label), None)
        signal["action"] = "卖出" if signal.get("type") == "sell" else "买入" if cash_first else "买回"
        if signal_trade:
            signal["trade_label"] = signal_trade.get("label")
            signal["trade_shares"] = signal_trade.get("shares")
            signal["trade_price"] = signal_trade.get("price")
            signal["trade_amount"] = signal_trade.get("amount")
    if cash_first and buy_allocations and sell_point:
        status = "所选日期按现金先买后卖完成"
        completion = "complete"
    elif cash_first and buy_allocations:
        status = "所选日期先触达现金买点，尚未触达卖出区"
        completion = "buy_only"
    elif sell_point and buy_allocations:
        status = "所选日期按分时先涨反T完成" if hybrid_mode else "所选日期已出现先卖后买窗口"
        completion = "complete"
    elif sell_point:
        status = "所选日期只触达先卖区，未回到买回区"
        completion = "sell_only"
    else:
        status = "所选日期未触达理想先卖区"
        completion = "not_triggered"
    if one_way_downtrend:
        status = f"单边下跌防守：{status}"
    t_profit_status = (
        "已完成现金先买后卖测算"
        if cash_first and completion == "complete"
        else "已完成分时反T测算"
        if hybrid_mode and completion == "complete"
        else "已完成先卖后买测算"
        if completion == "complete"
        else "未形成完整T收益"
    )
    if completion != "complete" and floating_t_profit_basis:
        t_profit_status = floating_t_profit_status
    strategy_title = "分时正反T策略" if hybrid_mode else "分时反T策略"
    if hybrid_mode and core_shares is not None:
        primary_action = "保留底仓，先涨反T、先跌观察" if one_way_downtrend else "保留底仓，先跌正T、先涨反T"
    else:
        primary_action = (
            "先涨反T，先跌观察"
            if one_way_downtrend
            else "先跌正T，先涨反T"
            if hybrid_mode
            else "先卖后买"
        )
    mode_value = "hybrid" if hybrid_mode else "sell_first"
    funding_label = "净现金流" if hybrid_mode else "先卖预计释放资金"
    funding_value = net_cash_flow if hybrid_mode else cash_released
    cash_target_label = decimal_json(cash_target, "1")

    return {
        "strategy_scope": "today_intraday",
        "strategy_date": latest.time[:10],
        "title": strategy_title,
        "source": "intraday_replay",
        "mode": mode_value,
        "primary_action": primary_action,
        "style": status,
        "completion": completion,
        "daily_bias": (
            f"分时高 {decimal_json(day_high)}，低 {decimal_json(day_low)}，"
            f"均价 {decimal_json(average_price)}；"
            + ("B/S价位已锁定，不随实时分时高低点移动；" if zones_locked else "")
            + ("B/S重叠已按最小价差分离；" if zones_adjusted else "")
            + ("日线单边下跌防守；" if one_way_downtrend else "")
            + (
                f"按{core_shares}股底仓不动、{max_dynamic_shares}股T仓回放"
                if hybrid_mode and core_shares is not None
                else f"按正反T先后触达和{cash_target_label}元现金目标回放"
                if hybrid_mode
                else "按价格区间和分钟量能回放生成"
            )
        ),
        "available_cash": decimal_json(available_cash),
        "zones_locked": zones_locked,
        "locked_zone_source": locked_zones.get("source") if locked_zones else None,
        "zones_adjusted": zones_adjusted,
        "cash_target": decimal_json(cash_target),
        "cash_excess": decimal_json(cash_excess),
        "core_shares": core_shares,
        "tradeable_shares": max_dynamic_shares,
        "no_net_add": one_way_downtrend,
        "downtrend_defense": one_way_downtrend,
        "downtrend_buyback_ratio_percent": (
            decimal_json(downtrend_buyback_ratio(settings) * Decimal(100), "1")
            if one_way_downtrend
            else None
        ),
        "cash_buy_shares": cash_buy_shares,
        "base_t_shares": base_t_shares,
        "reverse_t_shares": reverse_t_shares,
        "reverse_buyback_shares": planned_buyback_shares if not cash_first else 0,
        "max_t_shares": max_dynamic_shares,
        "trade_sequence": "buy_first" if cash_first else "sell_first",
        "t_shares": t_shares,
        "t_ratio_percent": decimal_json(Decimal(t_shares) / Decimal(holding_shares) * Decimal(100)),
        "cash_needed": decimal_json(cash_needed),
        "cash_released": decimal_json(cash_released),
        "funding_label": funding_label,
        "funding_value": decimal_json(funding_value),
        "projected_closing_cash": decimal_json(projected_closing_cash),
        "cash_target_gap": decimal_json(cash_target_gap),
        "buy_zone": buy_zone,
        "buy_trigger": (
            f"日线单边下跌防守：先触达 B 区不做现金正T；只有先卖后才按防守比例买回，最多 {planned_buyback_shares} 股。"
            if one_way_downtrend and hybrid_mode
            else f"日线单边下跌防守：只有先卖后再回落到 B 区，且量能不继续放大下杀，最多买回 {planned_buyback_shares} 股。"
            if one_way_downtrend
            else
            f"若先触达 B 区，仅使用超过 {decimal_json(cash_target, '1')} 元现金目标的余量，最多先买 {cash_buy_shares} 股；若已先卖，则按卖出资金和现金目标分批买回。"
            if hybrid_mode
            else "只有先卖后再回落到 B 区，且量能不继续放大下杀，才视为买回窗口。"
        ),
        "second_buy_zone": second_buy_zone,
        "second_buy_trigger": (
            "B2 只作为先卖后的第二批买回观察；放量下破时保留现金，不补第二笔。"
            if one_way_downtrend
            else
            "B2 只用于先卖后的买回分批；现金先买路径也可以继续观察第二次回落，但买回股数仍受现金目标约束。"
            if hybrid_mode
            else "B2 只作为继续回落后的补买观察区，放量跌破时先保留卖出资金。"
        ),
        "sell_zone": sell_zone,
        "sell_trigger": (
            f"若先触达 S 区，按推荐仓位先卖 {reverse_t_shares} 股；回落后最多买回 {planned_buyback_shares} 股，剩余等趋势修复。"
            if one_way_downtrend
            else
            f"若先触达 S 区，按推荐仓位先卖 {reverse_t_shares} 股；回落后最多买回 {planned_buyback_shares} 股，尽量保留约 {decimal_json(cash_target, '1')} 元现金。"
            if hybrid_mode
            else "分时冲高到 S 区先卖 T 仓，避免在弱势低位直接砍底仓。"
        ),
        "strong_sell_zone": strong_sell_zone,
        "strong_sell_trigger": "卖出后若放量站稳 S 区上沿，不追高买回，等待下一次回落。",
        "stop_line": decimal_json(stop_line),
        "failure_rule": (
            "日线单边下跌防守；先跌不新增仓位，卖后买回必须缩量止跌，放量跌破 B/B2 时保留现金。"
            if one_way_downtrend
            else
            "今日B/S价位锁定；先买后不到 S 不强卖；先卖后不到 B 不追高买回。未配对部分按股数变动和现金目标统计。"
            if hybrid_mode
            else "今日B/S价位锁定；先卖后没有回落时不追高买回；买回后跌破 B2 下沿且放量，停止继续加仓。"
        ),
        "spread_percent": decimal_json(spread_percent),
        "estimated_after_t": estimated,
        "execution_summary": {
            "sell_trades": 1 if sell_point else 0,
            "buy_trades": len(buy_allocations),
            "sell_shares": sell_shares,
            "buy_shares": buy_shares,
            "sell_price": decimal_json(sell_price) if sell_point else None,
            "buy_price": decimal_json(buy_price) if buy_allocations else None,
            "sell_time": sell_point.time if sell_point else None,
            "buy_time": buy_allocations[-1][1].time if buy_allocations else None,
            "t_shares": t_shares,
            "base_t_shares": base_t_shares,
            "cash_buy_shares": cash_buy_shares,
            "max_t_shares": max_dynamic_shares,
            "trade_sequence": "buy_first" if cash_first else "sell_first",
            "core_shares": core_shares,
            "tradeable_shares": max_dynamic_shares,
            "no_net_add": one_way_downtrend,
            "downtrend_defense": one_way_downtrend,
            "cash_target": decimal_json(cash_target),
            "projected_closing_cash": decimal_json(projected_closing_cash),
            "cash_target_gap": decimal_json(cash_target_gap),
            "cash_released": decimal_json(cash_released) if sell_point else None,
            "cash_used": decimal_json(cash_needed) if buy_allocations else None,
            "today_sell_cash": decimal_json(sell_cash),
            "today_buy_cash": decimal_json(buy_cash_total),
            "net_cash_flow": decimal_json(net_cash_flow),
            "net_share_change": net_share_change,
            "ending_shares": ending_shares,
            "t_profit": decimal_json(floating_t_profit),
            "t_profit_status": t_profit_status,
            "realized_t_profit": decimal_json(realized_profit),
            "floating_t_profit": decimal_json(floating_t_profit),
            "floating_t_profit_basis": floating_t_profit_basis,
            "floating_reference_price": decimal_json(quote.price),
            "stock_change": decimal_json(quote.change),
            "stock_change_percent": decimal_json(quote.change_percent),
            "position_today_change": decimal_json(daily_profit),
            "current_position_value": decimal_json(current_position_value),
            "previous_close_position_value": decimal_json(previous_close_position_value),
            "gross_t_profit": decimal_json(t_profit_breakdown["gross_profit"]),
            "t_fees": decimal_json(t_profit_breakdown["fees"]),
            "t_commission": decimal_json(t_profit_breakdown["commission"]),
            "t_stamp_tax": decimal_json(t_profit_breakdown["stamp_tax"]),
            "t_transfer_fee": decimal_json(t_profit_breakdown["transfer_fee"]),
            "matched_t_shares": t_profit_breakdown["matched_shares"],
            "stock_position_today_change": decimal_json(stock_change_amount),
            "holding_shares": holding_shares,
            "trades": trades,
        },
        "signals": signals,
        "volume_rules": [
            "S 先卖优先选择价格触达卖区且分钟量能 >= 近20分钟均量 1.2 倍的冲高点。",
            "B/B2 买回优先选择价格触达买区且分钟量能 <= 近20分钟均量 1.5 倍的回落点。",
            "日线单边下跌时，B 区只作为卖后买回观察，不作为现金先买信号。"
            if one_way_downtrend
            else "B 区内若明显远离分时均线并开始转涨，可提前作为正 T 先买信号。",
            "开盘早段量能基准不足时不直接否决信号，但会在图上标注量能状态。",
        ],
        "rules": [
            f"日线单边下跌防守：核心底仓 {core_shares} 股不动，最多动用 {max_dynamic_shares} 股只等反抽做倒T；先跌不现金买。"
            if one_way_downtrend and hybrid_mode and core_shares is not None
            else f"日线单边下跌防守：先跌不新增仓位，只等反抽做倒T。"
            if one_way_downtrend
            else f"核心底仓 {core_shares} 股不动，最多动用 {max_dynamic_shares} 股做T；先跌先买、先涨先卖按分时切换。"
            if hybrid_mode and core_shares is not None
            else f"先触达 B 区：只使用超过 {decimal_json(cash_target, '1')} 元现金目标的余量做正T，后续触达 S 区卖出同等股数。"
            if hybrid_mode
            else "分时图只画所选日期的反T回放信号，不再套用次日计划。",
            f"先触达 S 区：按可T仓先卖，后续触达 B/B2 最多买回 {planned_buyback_shares} 股；未缩量止跌不买回。"
            if one_way_downtrend
            else "先触达 S 区：按可T仓先卖，后续触达 B/B2 分批买回；买回股数会按现金目标自动缩放。"
            if hybrid_mode
            else "先触达 S 区：按推荐T仓先卖，后续触达 B/B2 分批买回；若现金低于目标，买回股数会自动减少。"
            if hybrid_mode
            else "无现金时反T顺序固定为先卖后买，卖出资金没有回落窗口就暂不买回。",
            "防守模式下不做现金正T；卖出资金不一次性打满买回，等待 MA5/MA10 修复。"
            if one_way_downtrend
            else "同一天只按分时先触达的一条路径推演，不把正T和反T同时打满。"
            if hybrid_mode
            else "未完成买卖配对时，只统计股数变动和现金变动，不强制补回。",
            "B/S 是规则化区间和触达记录，不代表自动交易或投资建议。",
        ],
    }


def build_intraday_volume_monitor(points: List[IntradayPoint], window: int = 20, ratio_alert: Decimal = Decimal("2")) -> Dict[str, Any]:
    if not points:
        return {
            "window": window,
            "latest_volume": None,
            "average_volume": None,
            "latest_ratio": None,
            "max_volume": None,
            "threshold_ratio": decimal_json(ratio_alert),
            "alerts": [],
        }

    alerts = []
    volumes = [Decimal(point.volume) for point in points]
    for index, point in enumerate(points):
        if index == 0:
            continue
        start = max(0, index - window)
        baseline_values = volumes[start:index]
        baseline = average(baseline_values)
        if baseline is None or baseline <= 0:
            continue
        ratio = Decimal(point.volume) / baseline
        if ratio >= ratio_alert:
            alerts.append(
                {
                    "time": point.time,
                    "volume": point.volume,
                    "ratio": decimal_json(ratio),
                    "price": decimal_json(point.close),
                }
            )

    latest = points[-1]
    latest_baseline_values = volumes[max(0, len(volumes) - window - 1) : max(0, len(volumes) - 1)]
    latest_average = average(latest_baseline_values)
    latest_ratio = None
    if latest_average is not None and latest_average > 0:
        latest_ratio = Decimal(latest.volume) / latest_average

    return {
        "window": window,
        "latest_volume": latest.volume,
        "average_volume": decimal_json(latest_average),
        "latest_ratio": decimal_json(latest_ratio),
        "max_volume": max(point.volume for point in points),
        "threshold_ratio": decimal_json(ratio_alert),
        "alerts": alerts[-8:],
    }


def shanghai_now() -> datetime:
    return datetime.now(ZoneInfo("Asia/Shanghai"))


def next_auto_refresh_start(now: Optional[datetime] = None) -> str:
    current = now or shanghai_now()
    start = current.replace(hour=9, minute=20, second=0, microsecond=0)
    if current >= start:
        start = start + timedelta(days=1)
    return start.isoformat(timespec="seconds")


def build_intraday_chart(
    points: List[IntradayPoint],
    quote: Quote,
    strategy: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    zones = []
    signals = []
    if strategy:
        strategy_signals = strategy.get("signals") or []
        touched_labels = {str(signal.get("label") or "") for signal in strategy_signals if signal.get("touched")}
        zone_specs = [
            ("sell", "S 区", strategy.get("sell_zone"), "S" in touched_labels),
            ("buy", "B 区", strategy.get("buy_zone"), True),
            ("buy", "B2 区", strategy.get("second_buy_zone"), True),
        ]
        for kind, label, zone, visible in zone_specs:
            if not visible:
                continue
            item = chart_zone_payload(kind, label, zone)
            if item is not None:
                zones.append(item)

        if strategy_signals:
            signals.extend(strategy_signals)

    now = shanghai_now()
    start_today = now.replace(hour=9, minute=20, second=0, microsecond=0)
    end_today = now.replace(hour=15, minute=5, second=0, microsecond=0)
    return {
        "points": [intraday_point_to_payload(point) for point in points],
        "zones": zones,
        "signals": signals,
        "volume_monitor": build_intraday_volume_monitor(points),
        "mode": strategy.get("mode") if strategy else None,
        "strategy_scope": strategy.get("strategy_scope") if strategy else None,
        "strategy_date": strategy.get("strategy_date") if strategy else None,
        "strategy_title": strategy.get("title") if strategy else None,
        "trade_day": points[-1].time[:10] if points else quote_day(quote),
        "auto_refresh_start": start_today.isoformat(timespec="seconds"),
        "next_auto_refresh_start": next_auto_refresh_start(now),
        "auto_refresh_enabled": start_today <= now <= end_today,
        "hint": "当前分时图显示所选日期的量价正反T回放策略；次日计划单独保存在下方卡片和每日策略文件里。",
    }


def send_console(message: str) -> None:
    print(message, flush=True)


def send_webhook(config: Dict[str, Any], event: Dict[str, Any]) -> None:
    url = (config.get("notify") or {}).get("webhook_url")
    if not url:
        return

    headers = {"Content-Type": "application/json"}
    headers.update((config.get("notify") or {}).get("webhook_headers") or {})
    body = json.dumps(event, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=8) as response:
        response.read()


def send_bark(
    config: Dict[str, Any],
    title: str,
    quote: Quote,
    detail: str,
    technical_snapshot: Optional[TechnicalSnapshot] = None,
) -> None:
    bark = (config.get("notify") or {}).get("bark") or {}
    if not bark.get("enabled"):
        return

    device_key = str(bark.get("device_key") or "").strip()
    if not device_key:
        raise ValueError("notify.bark.device_key is required when Bark is enabled")

    server_url = str(bark.get("server_url") or "https://api.day.app").strip().rstrip("/")
    if not server_url:
        server_url = "https://api.day.app"

    body_parts = [detail, format_quote_lines(quote)]
    if technical_snapshot is not None:
        body_parts.append(format_technical_lines(technical_snapshot))

    payload = {
        "device_key": device_key,
        "title": f"{quote.name} {title}",
        "subtitle": f"{quote.symbol} {quote.quote_time}",
        "body": "\n".join(body_parts),
    }

    for field in (
        "group",
        "level",
        "sound",
        "icon",
        "url",
        "badge",
        "call",
        "autoCopy",
        "copy",
        "isArchive",
        "ttl",
        "action",
    ):
        value = bark.get(field)
        if value not in (None, ""):
            payload[field] = value

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        f"{server_url}/push",
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=8) as response:
        response.read()


def bark_base_config(config: Dict[str, Any]) -> Optional[Dict[str, str]]:
    bark = (config.get("notify") or {}).get("bark") or {}
    if not bark.get("enabled"):
        return None

    device_key = str(bark.get("device_key") or "").strip()
    if not device_key:
        raise ValueError("notify.bark.device_key is required when Bark is enabled")

    server_url = str(bark.get("server_url") or "https://api.day.app").strip().rstrip("/")
    if not server_url:
        server_url = "https://api.day.app"
    return {"server_url": server_url, "device_key": device_key}


def send_bark_path_message(config: Dict[str, Any], title: str, body: str) -> None:
    bark_config = bark_base_config(config)
    if bark_config is None:
        return

    bark = (config.get("notify") or {}).get("bark") or {}
    encoded_key = urllib.parse.quote(bark_config["device_key"], safe="")
    encoded_title = urllib.parse.quote(title, safe="")
    encoded_body = urllib.parse.quote(body, safe="")
    url = f"{bark_config['server_url']}/{encoded_key}/{encoded_title}/{encoded_body}"

    query = {}
    for field in ("group", "level", "sound", "icon", "url", "badge", "copy", "isArchive"):
        value = bark.get(field)
        if value not in (None, ""):
            query[field] = str(value)
    if query:
        url = f"{url}?{urllib.parse.urlencode(query)}"

    request = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(request, timeout=8) as response:
        response.read()


def technical_event(snapshot: Optional[TechnicalSnapshot]) -> Optional[Dict[str, Any]]:
    if snapshot is None:
        return None
    return {
        "latest_day": snapshot.latest_day,
        "ma": {str(period): str(value) for period, value in snapshot.current_ma.items()},
        "ma_direction": {str(period): value for period, value in snapshot.ma_direction.items()},
        "current_volume": snapshot.current_volume,
        "average_volume": str(snapshot.average_volume) if snapshot.average_volume is not None else None,
        "volume_ratio": str(snapshot.volume_ratio) if snapshot.volume_ratio is not None else None,
        "source": snapshot.source,
    }


def notify(
    config: Dict[str, Any],
    title: str,
    quote: Quote,
    detail: str,
    technical_snapshot: Optional[TechnicalSnapshot] = None,
) -> None:
    technical_summary = ""
    if technical_snapshot is not None:
        technical_summary = f" | {format_ma(technical_snapshot)} 量比 {format_ratio(technical_snapshot.volume_ratio)}"
    message = (
        f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] "
        f"{title}: {detail} | {format_quote(quote)}{technical_summary}"
    )
    if (config.get("notify") or {}).get("console", True):
        send_console(message)

    event = {
        "title": title,
        "detail": detail,
        "quote": {
            "symbol": quote.symbol,
            "name": quote.name,
            "price": str(quote.price),
            "previous_close": str(quote.previous_close),
            "change": str(quote.change),
            "change_percent": str(quote.change_percent),
            "turnover_rate": str(quote.turnover_rate) if quote.turnover_rate is not None else None,
            "quote_time": quote.quote_time,
            "source": quote.source,
        },
        "technical": technical_event(technical_snapshot),
        "sent_at": datetime.now().isoformat(timespec="seconds"),
    }
    try:
        send_webhook(config, event)
    except Exception as exc:
        send_console(f"[WARN] webhook failed: {exc}")

    try:
        send_bark(config, title, quote, detail, technical_snapshot)
    except Exception as exc:
        send_console(f"[WARN] bark failed: {exc}")


def notification_state_path(config: Dict[str, Any]) -> Path:
    return json_store_path(config, "notify_state.json")


def signal_trade_for_label(strategy: Dict[str, Any], label: str) -> Optional[Dict[str, Any]]:
    summary = strategy.get("execution_summary") or {}
    trades = summary.get("trades") or []
    target = "B1" if label == "B" else label
    for trade in trades:
        if trade.get("label") == target:
            return trade
    return None


def format_strategy_signal_bark_body(quote: Quote, strategy: Dict[str, Any], signal: Dict[str, Any], trade: Optional[Dict[str, Any]]) -> str:
    summary = strategy.get("execution_summary") or {}
    action = str(signal.get("action") or ("卖出" if signal.get("type") == "sell" else "买回"))
    shares = signal.get("trade_shares") or (trade or {}).get("shares") or strategy.get("t_shares") or "--"
    trade_price = signal.get("trade_price") or (trade or {}).get("price") or signal.get("price") or "--"
    trade_amount = signal.get("trade_amount") or (trade or {}).get("amount") or "--"
    ratio = signal.get("volume_ratio") or "--"
    ratio_text = f"{ratio}x" if ratio != "--" else "--"
    lines = [
        f"{quote.name} {quote.symbol}",
        f"{signal.get('label')} {action}提示：{shares}股 @ {trade_price}",
        f"时间：{signal.get('time') or '--'}",
        f"价格区间：{signal.get('low') or '--'} - {signal.get('high') or '--'}",
        f"成交金额测算：{trade_amount}",
        f"状态：{signal.get('status') or '--'}；量能：{signal.get('volume_state') or '--'}；量比：{ratio_text}",
        f"分钟量：{format_volume(signal.get('volume'))}；近20分钟均量：{format_volume(to_decimal(signal.get('volume_average')))}",
        f"策略收益测算：{summary.get('t_profit') or '--'}；{summary.get('t_profit_status') or '--'}",
        f"说明：{signal.get('description') or '--'}",
        "仅提醒，不自动交易。",
    ]
    return "\n".join(lines)


def notify_strategy_signals(config: Dict[str, Any], quote: Quote, strategy: Optional[Dict[str, Any]]) -> List[str]:
    if not strategy:
        return []
    bark = (config.get("notify") or {}).get("bark") or {}
    if not bark.get("enabled"):
        return []

    path = notification_state_path(config)
    state = read_json_store(path, {"sent": []})
    sent = set(state.get("sent") or [])
    sent_now = []
    for signal in strategy.get("signals") or []:
        if not signal.get("touched"):
            continue
        label = str(signal.get("label") or "")
        key = ":".join(
            [
                "strategy_signal",
                quote.symbol,
                str(strategy.get("strategy_date") or ""),
                label,
            ]
        )
        trade = signal_trade_for_label(strategy, str(signal.get("label") or ""))
        try:
            trade_shares = int(signal.get("trade_shares") or (trade or {}).get("shares") or 0)
        except (TypeError, ValueError):
            trade_shares = 0
        if trade_shares <= 0:
            continue
        legacy_prefix = f"{key}:"
        if key in sent or any(item.startswith(legacy_prefix) for item in sent):
            continue
        action = str(signal.get("action") or ("卖出" if signal.get("type") == "sell" else "买回"))
        title = f"{quote.name} 分时{signal.get('label')}点{action}"
        detail = format_strategy_signal_bark_body(quote, strategy, signal, trade)
        send_bark_path_message(config, title, detail)
        sent.add(key)
        sent_now.append(key)
    if sent_now:
        state["sent"] = sorted(sent)[-500:]
        write_json_store(path, state)
    return sent_now


def web_history_days(config: Dict[str, Any]) -> int:
    technical = config.get("technical") or {}
    ma_periods = configured_ints(technical.get("ma_periods") or [5, 10, 20])
    volume_avg_period = int(technical.get("volume_avg_period") or 5)
    configured_days = int(technical.get("history_days") or 80)
    return max(90, configured_days, max(ma_periods or [20]) + 5, volume_avg_period + 5)


def strategy_directory(config: Dict[str, Any]) -> Path:
    configured = Path(str(config.get("strategy_dir") or DEFAULT_STRATEGY_DIR))
    if configured.is_absolute():
        return configured
    return Path(__file__).resolve().parent / configured


def persist_strategy_snapshot(
    config: Dict[str, Any],
    trade_day: str,
    payload: Dict[str, Any],
) -> str:
    directory = strategy_directory(config)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{trade_day}.json"
    temporary_path = path.with_suffix(".tmp")
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    temporary_path.write_text(body + "\n", encoding="utf-8")
    temporary_path.replace(path)
    return str(path)


def json_store_path(config: Dict[str, Any], filename: str) -> Path:
    directory = strategy_directory(config)
    directory.mkdir(parents=True, exist_ok=True)
    return directory / filename


def read_json_store(path: Path, fallback: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return fallback
    except Exception:
        return fallback


def write_json_store(path: Path, payload: Any) -> None:
    temporary_path = path.with_suffix(".tmp")
    temporary_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary_path.replace(path)


def strategy_snapshot_paths(config: Dict[str, Any], preferred_day: Optional[str] = None) -> List[Path]:
    directory = strategy_directory(config)
    try:
        paths = [
            path
            for path in directory.glob("*.json")
            if path.is_file() and is_trade_day_string(path.stem)
        ]
    except Exception:
        return []

    paths = sorted(paths, key=lambda item: item.stem, reverse=True)
    if preferred_day:
        preferred = directory / f"{preferred_day}.json"
        paths = [preferred] + [path for path in paths if path != preferred]
    return paths


def is_trade_day_string(value: str) -> bool:
    try:
        datetime.strptime(value, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def strategy_snapshot_payloads(
    config: Dict[str, Any],
    preferred_day: Optional[str] = None,
) -> List[Tuple[Path, Dict[str, Any]]]:
    payloads: List[Tuple[Path, Dict[str, Any]]] = []
    for path in strategy_snapshot_paths(config, preferred_day):
        payload = read_json_store(path, {})
        if isinstance(payload, dict):
            payloads.append((path, payload))
    return payloads


def normalize_payload_quote_time(value: Any) -> str:
    raw = str(value or "").strip().replace("T", " ")
    if len(raw) >= 19 and raw[4] == "-" and raw[7] == "-":
        return raw[:19]
    if len(raw) >= 16 and raw[4] == "-" and raw[7] == "-":
        return f"{raw[:16]}:00"
    return shanghai_now().strftime("%Y-%m-%d %H:%M:%S")


def quote_from_strategy_payload(config: Dict[str, Any], payload: Dict[str, Any]) -> Optional[Quote]:
    quote_payload = payload.get("quote") or {}
    if not isinstance(quote_payload, dict):
        return None

    price = to_decimal(quote_payload.get("price"))
    if price is None or price <= 0:
        return None
    previous_close = to_decimal(quote_payload.get("previous_close")) or price
    if previous_close <= 0:
        previous_close = price
    change = to_decimal(quote_payload.get("change")) or (price - previous_close)
    change_percent = to_decimal(quote_payload.get("change_percent"))
    if change_percent is None:
        change_percent = change / previous_close * Decimal(100) if previous_close > 0 else Decimal("0")

    open_price = to_decimal(quote_payload.get("open_price")) or price
    high = to_decimal(quote_payload.get("high")) or max(open_price, price)
    low = to_decimal(quote_payload.get("low")) or min(open_price, price)
    source = str(quote_payload.get("source") or "strategy")
    if not source.endswith("_snapshot"):
        source = f"{source}_snapshot"

    volume = quote_payload.get("volume")
    try:
        volume_value = int(volume) if volume not in (None, "") else None
    except (TypeError, ValueError):
        volume_value = None

    return Quote(
        symbol=normalize_symbol(str(quote_payload.get("symbol") or config["symbol"])),
        name=str(quote_payload.get("name") or config.get("name") or config["symbol"]),
        price=price,
        previous_close=previous_close,
        open_price=open_price,
        high=high,
        low=low,
        volume=volume_value,
        amount=to_decimal(quote_payload.get("amount")),
        change=change,
        change_percent=change_percent,
        turnover_rate=to_decimal(quote_payload.get("turnover_rate")),
        quote_time=normalize_payload_quote_time(quote_payload.get("quote_time") or payload.get("generated_at")),
        source=source,
    )


def quote_to_candle(quote: Quote) -> Candle:
    open_price = quote.open_price or quote.price
    high = max(value for value in (quote.high, open_price, quote.price) if value is not None)
    low = min(value for value in (quote.low, open_price, quote.price) if value is not None)
    return Candle(
        day=quote_day(quote),
        open_price=open_price,
        close=quote.price,
        high=high,
        low=low,
        volume=quote.volume or 0,
    )


def candles_from_strategy_payload(payload: Dict[str, Any]) -> List[Candle]:
    chart = payload.get("daily_chart") or {}
    rows = chart.get("points") if isinstance(chart, dict) else None
    if not isinstance(rows, list):
        return []

    candles: List[Candle] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        day = str(row.get("day") or "")
        open_price = to_decimal(row.get("open"))
        close = to_decimal(row.get("close"))
        high = to_decimal(row.get("high"))
        low = to_decimal(row.get("low"))
        volume = to_decimal(row.get("volume")) or Decimal("0")
        if not is_trade_day_string(day) or None in (open_price, close, high, low):
            continue
        candles.append(
            Candle(
                day=day,
                open_price=open_price,
                close=close,
                high=high,
                low=low,
                volume=int(volume),
            )
        )
    return candles


def intraday_points_from_strategy_payload(payload: Dict[str, Any]) -> List[IntradayPoint]:
    chart = payload.get("intraday_chart") or {}
    rows = chart.get("points") if isinstance(chart, dict) else None
    if not isinstance(rows, list):
        return []

    points: List[IntradayPoint] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        point_time = str(row.get("time") or "").strip()
        open_price = to_decimal(row.get("open"))
        close = to_decimal(row.get("close"))
        high = to_decimal(row.get("high"))
        low = to_decimal(row.get("low"))
        volume = to_decimal(row.get("volume")) or Decimal("0")
        if len(point_time) < 16 or None in (open_price, close, high, low):
            continue
        points.append(
            IntradayPoint(
                time=point_time[:16],
                open_price=open_price,
                close=close,
                high=high,
                low=low,
                volume=int(volume),
                amount=to_decimal(row.get("amount")),
                average_price=to_decimal(row.get("average_price")),
            )
        )
    return points


def fallback_intraday_history_by_day(config: Dict[str, Any]) -> Dict[str, List[IntradayPoint]]:
    grouped: Dict[str, List[IntradayPoint]] = {}
    for _path, payload in reversed(strategy_snapshot_payloads(config)):
        for point in intraday_points_from_strategy_payload(payload):
            grouped.setdefault(point.time[:10], []).append(point)
    if grouped:
        for day in grouped:
            grouped[day] = sorted(grouped[day], key=lambda point: point.time)
    return grouped


def locked_today_strategy_zones(config: Dict[str, Any], trade_day: str) -> Optional[Dict[str, Any]]:
    for path, payload in strategy_snapshot_payloads(config, trade_day):
        if path.stem != trade_day:
            continue
        strategy = payload.get("today_strategy") if isinstance(payload, dict) else None
        if not isinstance(strategy, dict):
            continue
        if str(strategy.get("strategy_date") or trade_day) != trade_day:
            continue

        locked: Dict[str, Any] = {}
        for key in ("buy_zone", "second_buy_zone", "sell_zone", "strong_sell_zone"):
            bounds = zone_bounds(strategy.get(key))
            if bounds is not None:
                locked[key] = bounded_price_zone(bounds["low"], bounds["high"])
        stop_line = to_decimal(strategy.get("stop_line"))
        if stop_line is not None:
            locked["stop_line"] = decimal_json(stop_line)
        if locked:
            locked["source"] = f"{path.name}:{payload.get('generated_at') or 'unknown'}"
            return locked
    return None


def fallback_intraday_points_from_ohlc(
    quote: Quote,
    candle: Optional[Candle],
    end_clock: Optional[str] = None,
) -> List[IntradayPoint]:
    day = quote_day(quote)
    open_price = candle.open_price if candle else quote.open_price or quote.previous_close or quote.price
    close = candle.close if candle and candle.day != quote_day(quote) else quote.price
    high = candle.high if candle else quote.high or max(open_price, close)
    low = candle.low if candle else quote.low or min(open_price, close)
    high = max(high, open_price, close)
    low = min(low, open_price, close)
    total_volume = candle.volume if candle else quote.volume or 0
    minute_volume = max(int(total_volume / 4), 0)
    if close >= open_price:
        path = [
            ("09:30", open_price),
            ("10:30", low),
            ("13:30", high),
            ("15:00", close),
        ]
    else:
        path = [
            ("09:30", open_price),
            ("10:30", high),
            ("13:30", low),
            ("15:00", close),
        ]
    if end_clock:
        end_minutes = clock_minutes(end_clock)
        if end_minutes is not None:
            capped_path = [
                (clock, price)
                for clock, price in path
                if (clock_minutes(clock) or 0) <= end_minutes
            ]
            if not capped_path:
                capped_path = [("09:30", open_price)]
            if capped_path[-1][0] != end_clock:
                capped_path.append((end_clock, quote.price))
            path = capped_path

    points: List[IntradayPoint] = []
    cumulative = Decimal("0")
    for index, (clock, price) in enumerate(path, start=1):
        cumulative += price
        average_price = cumulative / Decimal(index)
        points.append(
            IntradayPoint(
                time=f"{day} {clock}",
                open_price=price,
                close=price,
                high=price,
                low=price,
                volume=minute_volume,
                amount=price * Decimal(minute_volume),
                average_price=average_price,
            )
        )
    return points


def fallback_quote_from_snapshots(
    config: Dict[str, Any],
    preferred_day: Optional[str],
    errors: List[str],
) -> Optional[Quote]:
    for path, payload in strategy_snapshot_payloads(config, preferred_day):
        quote = quote_from_strategy_payload(config, payload)
        if quote is not None:
            errors.append(f"using fallback quote from {path.name}")
            return quote
    return None


def fallback_quote_from_config(config: Dict[str, Any], errors: List[str]) -> Quote:
    position = configured_position(config)
    price = position["cost_price"] if position["cost_price"] is not None and position["cost_price"] > 0 else Decimal("1")
    errors.append("using config fallback quote; live quote and saved snapshots are unavailable")
    return Quote(
        symbol=normalize_symbol(config["symbol"]),
        name=str(config.get("name") or config["symbol"]),
        price=price,
        previous_close=price,
        open_price=price,
        high=price,
        low=price,
        volume=None,
        amount=None,
        change=Decimal("0"),
        change_percent=Decimal("0"),
        turnover_rate=None,
        quote_time=shanghai_now().strftime("%Y-%m-%d %H:%M:%S"),
        source="config_fallback",
    )


def fallback_quote(
    config: Dict[str, Any],
    preferred_day: Optional[str],
    errors: List[str],
) -> Quote:
    return fallback_quote_from_snapshots(config, preferred_day, errors) or fallback_quote_from_config(config, errors)


def fallback_candles_from_snapshots(config: Dict[str, Any], errors: List[str]) -> List[Candle]:
    candles_by_day: Dict[str, Candle] = {}
    for _path, payload in reversed(strategy_snapshot_payloads(config)):
        for candle in candles_from_strategy_payload(payload):
            candles_by_day[candle.day] = candle
        quote = quote_from_strategy_payload(config, payload)
        if quote is not None:
            candles_by_day[quote_day(quote)] = quote_to_candle(quote)

    candles = [candles_by_day[day] for day in sorted(candles_by_day)]
    if candles:
        errors.append("using fallback daily candles from saved strategy snapshots")
    return candles


def quote_is_fallback(quote: Quote) -> bool:
    return quote.source.endswith("_snapshot") or quote.source.endswith("_fallback")


def manual_trades_path(config: Dict[str, Any]) -> Path:
    return json_store_path(config, "manual_trades.json")


def normalize_trade_time(trade_day: str, value: Any) -> str:
    raw = str(value or "").strip().replace("T", " ")
    if len(raw) == 5 and raw[2] == ":":
        return f"{trade_day} {raw}"
    if len(raw) >= 16 and raw[4] == "-" and raw[7] == "-":
        return raw[:16]
    return f"{trade_day} 09:30"


def sanitize_manual_trade(trade_day: str, data: Dict[str, Any]) -> Dict[str, Any]:
    side = str(data.get("side") or "").strip().lower()
    if side not in ("sell", "buy"):
        raise ValueError("side must be sell or buy")
    price = to_decimal(data.get("price"))
    if price is None or price <= 0:
        raise ValueError("price must be positive")
    try:
        shares = int(data.get("shares") or 0)
    except (TypeError, ValueError):
        shares = 0
    if shares <= 0:
        raise ValueError("shares must be positive")
    trade_time = normalize_trade_time(trade_day, data.get("time"))
    if not trade_time.startswith(trade_day):
        raise ValueError("trade time must be in selected trade day")
    return {
        "id": str(data.get("id") or uuid.uuid4().hex),
        "side": side,
        "label": str(data.get("label") or ("实卖" if side == "sell" else "实买")),
        "time": trade_time,
        "price": decimal_json(price),
        "shares": shares,
        "amount": decimal_json(price * Decimal(shares)),
        "note": str(data.get("note") or ""),
    }


def load_manual_trade_store(config: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    payload = read_json_store(manual_trades_path(config), {})
    return payload if isinstance(payload, dict) else {}


def save_manual_trade_store(config: Dict[str, Any], payload: Dict[str, List[Dict[str, Any]]]) -> None:
    write_json_store(manual_trades_path(config), payload)


def load_manual_trades(config: Dict[str, Any], trade_day: str) -> List[Dict[str, Any]]:
    store = load_manual_trade_store(config)
    trades = store.get(trade_day) or []
    return sorted([trade for trade in trades if isinstance(trade, dict)], key=lambda item: item.get("time") or "")


def add_manual_trade(config: Dict[str, Any], trade_day: str, data: Dict[str, Any]) -> Dict[str, Any]:
    store = load_manual_trade_store(config)
    trade = sanitize_manual_trade(trade_day, data)
    trades = [item for item in store.get(trade_day, []) if isinstance(item, dict)]
    trades.append(trade)
    store[trade_day] = sorted(trades, key=lambda item: item.get("time") or "")
    save_manual_trade_store(config, store)
    return trade


def delete_manual_trade(config: Dict[str, Any], trade_day: str, trade_id: str) -> None:
    store = load_manual_trade_store(config)
    trades = [item for item in store.get(trade_day, []) if isinstance(item, dict) and item.get("id") != trade_id]
    store[trade_day] = trades
    save_manual_trade_store(config, store)


def update_manual_trade(config: Dict[str, Any], trade_day: str, trade_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    store = load_manual_trade_store(config)
    trades = [item for item in store.get(trade_day, []) if isinstance(item, dict)]
    updated_trade: Optional[Dict[str, Any]] = None
    next_trades = []
    for trade in trades:
        if trade.get("id") != trade_id:
            next_trades.append(trade)
            continue
        merged = {**trade, **data, "id": trade_id}
        updated_trade = sanitize_manual_trade(trade_day, merged)
        next_trades.append(updated_trade)
    if updated_trade is None:
        raise ValueError("manual trade not found")
    store[trade_day] = sorted(next_trades, key=lambda item: item.get("time") or "")
    save_manual_trade_store(config, store)
    return updated_trade


def build_manual_trade_summary(
    config: Dict[str, Any],
    quote: Quote,
    trades: List[Dict[str, Any]],
) -> Dict[str, Any]:
    position = configured_position(config)
    holding_shares = position["shares"]
    open_sells: List[Dict[str, Any]] = []
    matched = []
    realized_profit = Decimal("0")
    sell_shares = 0
    buy_shares = 0
    sell_cash = Decimal("0")
    buy_cash = Decimal("0")
    unmatched_buy_shares = 0

    for trade in sorted(trades, key=lambda item: item.get("time") or ""):
        price = to_decimal(trade.get("price")) or Decimal("0")
        shares = int(trade.get("shares") or 0)
        if shares <= 0 or price <= 0:
            continue
        if trade.get("side") == "sell":
            sell_shares += shares
            sell_cash += price * Decimal(shares)
            open_sells.append({"shares": shares, "price": price, "time": trade.get("time"), "id": trade.get("id")})
            continue

        buy_shares += shares
        buy_cash += price * Decimal(shares)
        remaining = shares
        while remaining > 0 and open_sells:
            lot = open_sells[0]
            matched_shares = min(remaining, int(lot["shares"]))
            profit = (lot["price"] - price) * Decimal(matched_shares)
            realized_profit += profit
            matched.append(
                {
                    "shares": matched_shares,
                    "sell_price": decimal_json(lot["price"]),
                    "buy_price": decimal_json(price),
                    "profit": decimal_json(profit),
                    "sell_time": lot.get("time"),
                    "buy_time": trade.get("time"),
                }
            )
            lot["shares"] = int(lot["shares"]) - matched_shares
            remaining -= matched_shares
            if int(lot["shares"]) <= 0:
                open_sells.pop(0)
        unmatched_buy_shares += remaining

    unmatched_sell_shares = sum(int(lot["shares"]) for lot in open_sells)
    net_share_change = buy_shares - sell_shares
    actual_holding_shares = holding_shares + net_share_change
    net_cash_flow = sell_cash - buy_cash
    manual_t_breakdown = matched_t_profit_after_fees(config, sell_cash, sell_shares, buy_cash, buy_shares)
    realized_profit = manual_t_breakdown["net_profit"]
    actual_market_value = quote.price * Decimal(actual_holding_shares)
    cost_price = position["cost_price"] or Decimal("0")
    actual_cost_value = cost_price * Decimal(holding_shares) + buy_cash - sell_cash
    actual_cost_price = actual_cost_value / Decimal(actual_holding_shares) if actual_holding_shares > 0 else None
    actual_pnl = actual_market_value - actual_cost_value
    actual_pnl_percent = actual_pnl / actual_cost_value * Decimal(100) if actual_cost_value > 0 else None
    position_day_change = quote.change * Decimal(holding_shares)
    previous_close_position_value = quote.previous_close * Decimal(holding_shares)
    day_actual_profit = actual_market_value - previous_close_position_value + sell_cash - buy_cash
    average_sell_price = sell_cash / Decimal(sell_shares) if sell_shares > 0 else None
    average_buy_price = buy_cash / Decimal(buy_shares) if buy_shares > 0 else None
    return {
        "sell_shares": sell_shares,
        "buy_shares": buy_shares,
        "sell_cash": decimal_json(sell_cash),
        "buy_cash": decimal_json(buy_cash),
        "average_sell_price": decimal_json(average_sell_price),
        "average_buy_price": decimal_json(average_buy_price),
        "net_share_change": net_share_change,
        "actual_holding_shares": actual_holding_shares,
        "actual_market_value": decimal_json(actual_market_value),
        "actual_cost_value": decimal_json(actual_cost_value),
        "actual_cost_price": decimal_json(actual_cost_price, "0.001"),
        "actual_pnl": decimal_json(actual_pnl),
        "actual_pnl_percent": decimal_json(actual_pnl_percent),
        "net_cash_flow": decimal_json(net_cash_flow),
        "realized_t_profit": decimal_json(realized_profit),
        "gross_t_profit": decimal_json(manual_t_breakdown["gross_profit"]),
        "t_fees": decimal_json(manual_t_breakdown["fees"]),
        "t_commission": decimal_json(manual_t_breakdown["commission"]),
        "t_stamp_tax": decimal_json(manual_t_breakdown["stamp_tax"]),
        "t_transfer_fee": decimal_json(manual_t_breakdown["transfer_fee"]),
        "matched_t_shares": manual_t_breakdown["matched_shares"],
        "matched_trades": matched,
        "unmatched_sell_shares": unmatched_sell_shares,
        "unmatched_buy_shares": unmatched_buy_shares,
        "position_day_change": decimal_json(position_day_change),
        "day_actual_profit": decimal_json(day_actual_profit),
        "previous_close_position_value": decimal_json(previous_close_position_value),
        "holding_shares": holding_shares,
        "assumption": "当天实际盈亏=(当前价格*当前数量)-(昨日收盘价*昨日收盘数量)+当日卖出成交额-当日买入成交额，未扣滑点",
    }


def build_intraday_history_by_day(
    config: Dict[str, Any],
    trade_days: List[str],
    errors: List[str],
) -> Dict[str, List[IntradayPoint]]:
    if not trade_days:
        return {}
    try:
        points = fetch_yahoo_intraday_points(config["symbol"], trade_days[0], trade_days[-1])
        return group_intraday_points_by_day(points)
    except Exception as exc:
        errors.append(f"historical intraday failed: {exc}")
        return {}


def build_available_intraday_days(
    trade_days: List[str],
    selected_day: str,
    history_by_day: Dict[str, List[IntradayPoint]],
    current_day: str,
    current_points: List[IntradayPoint],
) -> List[Dict[str, Any]]:
    result = []
    for day in trade_days:
        has_points = bool(history_by_day.get(day)) or (day == current_day and bool(current_points))
        result.append(
            {
                "date": day,
                "label": day[5:],
                "has_points": has_points,
                "selected": day == selected_day,
            }
        )
    return result


def default_web_trade_day(trade_days: List[str], current_day: str, now: Optional[datetime] = None) -> str:
    if not trade_days:
        return current_day
    current = now or shanghai_now()
    today = current.strftime("%Y-%m-%d")
    cutoff = current.replace(hour=9, minute=15, second=0, microsecond=0)
    if current < cutoff and current_day == today:
        previous_days = [day for day in trade_days if day < current_day]
        if previous_days:
            return previous_days[-1]
    return current_day


def build_web_snapshot(config: Dict[str, Any], selected_trade_day: Optional[str] = None) -> Dict[str, Any]:
    errors = []
    try:
        current_quote = fetch_quote(config["symbol"])
    except Exception as exc:
        errors.append(f"quote failed: {exc}")
        current_quote = fallback_quote(config, selected_trade_day, errors)
    quote_degraded = quote_is_fallback(current_quote)

    candles: List[Candle] = []
    if quote_degraded:
        candles = fallback_candles_from_snapshots(config, errors)
    else:
        try:
            candles = fetch_daily_candles(config["symbol"], web_history_days(config))
        except Exception as exc:
            errors.append(f"daily candles failed: {exc}")
            candles = fallback_candles_from_snapshots(config, errors)

    intraday_points: List[IntradayPoint] = []
    if quote_degraded:
        errors.append("live intraday fetch skipped because quote is unavailable")
    else:
        try:
            intraday_points = fetch_intraday_points(config["symbol"])
        except Exception as exc:
            errors.append(f"intraday points failed: {exc}")

    trade_days = recent_trade_days(candles, 5)
    current_day = intraday_points[-1].time[:10] if intraday_points else quote_day(current_quote)
    if current_day not in trade_days:
        trade_days.append(current_day)
        trade_days = sorted(set(trade_days))
    default_trade_day = default_web_trade_day(trade_days, current_day)
    selected_day = selected_trade_day if selected_trade_day in trade_days else default_trade_day
    fallback_history_by_day = fallback_intraday_history_by_day(config)
    history_by_day = {} if quote_degraded else build_intraday_history_by_day(config, trade_days, errors)
    for day, points in fallback_history_by_day.items():
        history_by_day.setdefault(day, points)
    if current_day and intraday_points:
        history_by_day[current_day] = intraday_points
    selected_points = history_by_day.get(selected_day) or []
    selected_quote = quote_for_trade_day(current_quote, candles, selected_day)
    manual_trades = load_manual_trades(config, selected_day)
    manual_trade_summary = build_manual_trade_summary(config, selected_quote, manual_trades)
    locked_zones = locked_today_strategy_zones(config, selected_day)
    intraday_source = "live" if current_day and selected_day == current_day and bool(intraday_points) else "history"
    if selected_day in fallback_history_by_day and history_by_day.get(selected_day) == fallback_history_by_day[selected_day]:
        intraday_source = "snapshot"
        errors.append(f"using fallback intraday points from saved strategy snapshot for {selected_day}")
    if not selected_points:
        selected_candle = candle_for_day(candles, selected_day) or quote_to_candle(selected_quote)
        selected_points = fallback_intraday_points_from_ohlc(
            selected_quote,
            selected_candle,
            current_intraday_fallback_end_clock(selected_day, current_day),
        )
        history_by_day[selected_day] = selected_points
        intraday_source = "ohlc_fallback"
        errors.append(f"using OHLC fallback intraday line for {selected_day}")
    if should_append_daily_close_point(selected_day, current_day):
        selected_points = append_daily_close_point(selected_points, selected_quote)
    analysis_candles = candles_through_day(candles, selected_day)

    technical_snapshot = None
    if technical_enabled(config):
        try:
            technical_snapshot = build_technical_snapshot(config, selected_quote, analysis_candles or None)
        except Exception as exc:
            errors.append(f"technical snapshot failed: {exc}")

    if selected_trade_day and selected_trade_day not in trade_days:
        errors.append(f"selected trade day is not in recent week: {selected_trade_day}")
    if not selected_points:
        errors.append(f"intraday points unavailable for {selected_day}")

    analysis = build_close_analysis(selected_quote, technical_snapshot, analysis_candles)
    t_plan = build_t_trade_plan(config, selected_quote, technical_snapshot, analysis)
    today_strategy = (
        None
        if intraday_source == "ohlc_fallback"
        else build_today_reverse_t_strategy(
            config,
            selected_points,
            selected_quote,
            manual_trade_summary,
            locked_zones,
            technical_snapshot,
        )
    )
    intraday_chart = build_intraday_chart(selected_points, selected_quote, today_strategy)
    intraday_chart["data_source"] = intraday_source
    if intraday_source == "ohlc_fallback":
        intraday_chart["hint"] = "当前分时接口不可用，蓝线由所选日日K开高低收生成，只用于防止图表空白，不作为真实逐分钟成交回放。"
    elif intraday_source == "snapshot":
        intraday_chart["hint"] = "当前分时接口不可用，分时线来自本地已保存策略快照。"
    daily_chart = build_daily_chart(config, analysis_candles, selected_quote, analysis)
    intraday_chart["is_history"] = selected_day != current_day
    intraday_chart["manual_trades"] = manual_trades
    degraded = quote_degraded
    payload = {
        "status": "ok",
        "data_status": "degraded" if degraded else "live",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "config": {
            "symbol": config["symbol"],
            "name": config.get("name") or current_quote.name,
            "poll_interval_seconds": config.get("poll_interval_seconds"),
        },
        "quote": quote_to_payload(selected_quote),
        "technical": technical_to_payload(technical_snapshot),
        "analysis": analysis,
        "position": build_position_analysis(config, selected_quote, manual_trade_summary),
        "today_strategy": today_strategy,
        "execution_summary": today_strategy.get("execution_summary") if today_strategy else None,
        "manual_trades": manual_trades,
        "manual_trade_summary": manual_trade_summary,
        "t_plan": t_plan,
        "intraday_chart": intraday_chart,
        "daily_chart": daily_chart,
        "available_intraday_days": build_available_intraday_days(
            trade_days,
            selected_day,
            history_by_day,
            current_day,
            intraday_points,
        ),
        "errors": errors,
    }
    if selected_day == current_day and today_strategy and not degraded:
        try:
            payload["bark_notifications"] = notify_strategy_signals(config, selected_quote, today_strategy)
        except Exception as exc:
            errors.append(f"bark strategy signal failed: {exc}")
    elif degraded:
        errors.append("live quote unavailable; strategy notification and snapshot write skipped")
    strategy_day = (
        today_strategy.get("strategy_date")
        if today_strategy
        else intraday_chart.get("trade_day")
        or quote_day(selected_quote)
    )
    if not degraded:
        try:
            strategy_file = persist_strategy_snapshot(
                config,
                str(strategy_day),
                {
                    "generated_at": payload["generated_at"],
                    "symbol": selected_quote.symbol,
                    "name": selected_quote.name,
                    "quote": payload["quote"],
                    "today_strategy": today_strategy,
                    "execution_summary": payload["execution_summary"],
                    "manual_trades": manual_trades,
                    "manual_trade_summary": manual_trade_summary,
                    "next_day_plan": t_plan,
                    "daily_chart": daily_chart,
                    "intraday_chart": {
                        "trade_day": intraday_chart.get("trade_day"),
                        "strategy_scope": intraday_chart.get("strategy_scope"),
                        "strategy_date": intraday_chart.get("strategy_date"),
                        "points": intraday_chart.get("points"),
                        "zones": intraday_chart.get("zones"),
                        "signals": intraday_chart.get("signals"),
                        "manual_trades": intraday_chart.get("manual_trades"),
                        "volume_monitor": intraday_chart.get("volume_monitor"),
                        "data_source": intraday_chart.get("data_source"),
                    },
                },
            )
            payload["strategy_file"] = strategy_file
        except Exception as exc:
            errors.append(f"strategy file failed: {exc}")
    return payload


class SnapshotCache:
    def __init__(self, config: Dict[str, Any], ttl_seconds: int = 12) -> None:
        self.config = config
        self.ttl_seconds = ttl_seconds
        self.lock = Lock()
        self.payload: Optional[Dict[str, Any]] = None
        self.updated_at = 0.0

    def get(self, force: bool = False) -> Dict[str, Any]:
        now = time.time()
        with self.lock:
            if not force and self.payload is not None and now - self.updated_at < self.ttl_seconds:
                return self.payload

        payload = build_web_snapshot(self.config)
        with self.lock:
            self.payload = payload
            self.updated_at = time.time()
        return payload


def make_stock_http_handler(config: Dict[str, Any], cache: SnapshotCache) -> type[BaseHTTPRequestHandler]:
    class StockHttpHandler(BaseHTTPRequestHandler):
        server_version = "StockWatchHTTP/1.0"

        def log_message(self, format: str, *args: Any) -> None:
            send_console(f"[WEB] {self.address_string()} {format % args}")

        def send_bytes(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, status: int, payload: Dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_bytes(status, body, "application/json; charset=utf-8")

        def read_json_body(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def frontend_root(self) -> Path:
            app_dir = Path(__file__).resolve().parent
            dist_dir = app_dir / "dist"
            if (dist_dir / "index.html").exists():
                return dist_dir
            return app_dir

        def serve_index(self) -> None:
            index_path = self.frontend_root() / "index.html"
            self.send_bytes(200, index_path.read_bytes(), "text/html; charset=utf-8")

        def serve_frontend_asset(self, parsed_path: str) -> bool:
            root = self.frontend_root()
            if root.name != "dist":
                return False
            relative_path = urllib.parse.unquote(parsed_path).lstrip("/")
            if not relative_path:
                return False
            asset_path = (root / relative_path).resolve()
            try:
                asset_path.relative_to(root)
            except ValueError:
                return False
            if not asset_path.is_file():
                return False
            content_type = mimetypes.guess_type(asset_path.name)[0] or "application/octet-stream"
            if content_type.startswith("text/") or content_type in ("application/javascript", "application/json"):
                content_type = f"{content_type}; charset=utf-8"
            self.send_bytes(200, asset_path.read_bytes(), content_type)
            return True

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path in ("/", "/index.html"):
                self.serve_index()
                return
            if self.serve_frontend_asset(parsed.path):
                return
            if parsed.path == "/healthz":
                self.send_json(200, {"status": "ok", "symbol": config["symbol"]})
                return
            if parsed.path == "/api/snapshot":
                query = urllib.parse.parse_qs(parsed.query)
                force = query.get("force") == ["1"]
                selected_trade_day = (query.get("trade_day") or query.get("date") or [None])[0]
                try:
                    if selected_trade_day:
                        self.send_json(200, build_web_snapshot(config, selected_trade_day=selected_trade_day))
                    else:
                        self.send_json(200, cache.get(force=force))
                except Exception as exc:
                    self.send_json(
                        502,
                        {
                            "status": "error",
                            "message": str(exc),
                            "generated_at": datetime.now().isoformat(timespec="seconds"),
                        },
                    )
                return
            self.send_json(404, {"status": "not_found"})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/api/manual-trades":
                self.send_json(404, {"status": "not_found"})
                return
            try:
                body = self.read_json_body()
                trade_day = str(body.get("trade_day") or "").strip()
                if not trade_day:
                    raise ValueError("trade_day is required")
                action = str(body.get("action") or "add").strip().lower()
                if action == "delete":
                    trade_id = str(body.get("id") or "").strip()
                    if not trade_id:
                        raise ValueError("id is required")
                    delete_manual_trade(config, trade_day, trade_id)
                elif action == "update":
                    trade_id = str(body.get("id") or "").strip()
                    if not trade_id:
                        raise ValueError("id is required")
                    update_manual_trade(config, trade_day, trade_id, body)
                else:
                    add_manual_trade(config, trade_day, body)
                with cache.lock:
                    cache.payload = None
                    cache.updated_at = 0.0
                self.send_json(200, build_web_snapshot(config, selected_trade_day=trade_day))
            except Exception as exc:
                self.send_json(
                    400,
                    {
                        "status": "error",
                        "message": str(exc),
                        "generated_at": datetime.now().isoformat(timespec="seconds"),
                    },
                )

    return StockHttpHandler


def create_web_server(config: Dict[str, Any], host: str, port: int) -> ThreadingHTTPServer:
    cache = SnapshotCache(config)
    return ThreadingHTTPServer((host, port), make_stock_http_handler(config, cache))


def web_urls(host: str, port: int) -> str:
    primary = f"http://{host}:{port}/"
    if host == "0.0.0.0":
        return f"{primary} 本机访问 http://127.0.0.1:{port}/"
    return primary


def run_web_server(config: Dict[str, Any], host: str, port: int) -> None:
    server = create_web_server(config, host, port)
    send_console(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] 网页监听: {web_urls(host, port)}")
    try:
        server.serve_forever()
    finally:
        server.server_close()


def cooldown_key(kind: str, key: Any) -> str:
    return f"{kind}:{key}"


def should_emit(last_sent: Dict[str, float], key: str, cooldown_seconds: int) -> bool:
    now = time.time()
    previous = last_sent.get(key, 0)
    if now - previous < cooldown_seconds:
        return False
    last_sent[key] = now
    return True


def crossed_level(current: Decimal, previous: Optional[Decimal], level: Decimal) -> bool:
    if previous is None:
        return abs(current) >= abs(level) and (current >= level if level > 0 else current <= level)
    if level > 0:
        return previous < level <= current
    return previous > level >= current


def configured_levels(values: Iterable[Any]) -> Iterable[Decimal]:
    for value in values:
        converted = to_decimal(value)
        if converted is not None:
            yield converted


def evaluate_technical_rules(
    config: Dict[str, Any],
    quote: Quote,
    previous_quote: Optional[Quote],
    last_sent: Dict[str, float],
    technical_snapshot: Optional[TechnicalSnapshot],
) -> None:
    if technical_snapshot is None:
        return

    technical = config.get("technical") or {}
    cooldown_seconds = int(config.get("cooldown_seconds") or 300)
    previous_price = previous_quote.price if previous_quote else quote.previous_close
    price_cross_periods = configured_ints(
        technical.get("price_cross_ma_periods") or technical.get("ma_periods") or [5, 10, 20]
    )

    for period in price_cross_periods:
        previous_ma = technical_snapshot.previous_ma.get(period)
        current_ma = technical_snapshot.current_ma.get(period)
        if previous_ma is None or current_ma is None:
            continue

        direction = technical_snapshot.ma_direction.get(period, "")
        common = (
            f"现价 {quantize(quote.price)}，MA{period} {quantize(current_ma)}"
            f"{'/' + direction if direction else ''}，量比 {format_ratio(technical_snapshot.volume_ratio)}"
        )
        if previous_price <= previous_ma and quote.price > current_ma:
            key = cooldown_key("technical_price_cross_up", period)
            if should_emit(last_sent, key, cooldown_seconds):
                notify(config, "技术买点提示", quote, f"价格上穿 MA{period}；{common}", technical_snapshot)
        elif previous_price >= previous_ma and quote.price < current_ma:
            key = cooldown_key("technical_price_cross_down", period)
            if should_emit(last_sent, key, cooldown_seconds):
                notify(config, "技术卖点提示", quote, f"价格下穿 MA{period}；{common}", technical_snapshot)

    ma_cross_pairs = configured_pairs(technical.get("ma_cross_pairs") or [[5, 10]])
    for fast, slow in ma_cross_pairs:
        previous_fast = technical_snapshot.previous_ma.get(fast)
        previous_slow = technical_snapshot.previous_ma.get(slow)
        current_fast = technical_snapshot.current_ma.get(fast)
        current_slow = technical_snapshot.current_ma.get(slow)
        if None in (previous_fast, previous_slow, current_fast, current_slow):
            continue

        common = (
            f"MA{fast} {quantize(current_fast)}，MA{slow} {quantize(current_slow)}，"
            f"量比 {format_ratio(technical_snapshot.volume_ratio)}"
        )
        if previous_fast <= previous_slow and current_fast > current_slow:
            key = cooldown_key("technical_ma_cross_up", f"{fast}_{slow}")
            if should_emit(last_sent, key, cooldown_seconds):
                notify(config, "均线买点提示", quote, f"MA{fast} 上穿 MA{slow}；{common}", technical_snapshot)
        elif previous_fast >= previous_slow and current_fast < current_slow:
            key = cooldown_key("technical_ma_cross_down", f"{fast}_{slow}")
            if should_emit(last_sent, key, cooldown_seconds):
                notify(config, "均线卖点提示", quote, f"MA{fast} 下穿 MA{slow}；{common}", technical_snapshot)

    volume_ratio_alert = to_decimal(technical.get("volume_ratio_alert")) or Decimal("1.5")
    if technical_snapshot.volume_ratio is not None and technical_snapshot.volume_ratio >= volume_ratio_alert:
        key = cooldown_key("technical_volume_ratio", volume_ratio_alert)
        if should_emit(last_sent, key, cooldown_seconds):
            notify(
                config,
                "成交量放大提示",
                quote,
                (
                    f"当前成交量 {format_volume(technical_snapshot.current_volume)}，"
                    f"近均量 {format_volume(technical_snapshot.average_volume)}，"
                    f"量比 {format_ratio(technical_snapshot.volume_ratio)} >= {volume_ratio_alert}"
                ),
                technical_snapshot,
            )


def evaluate_rules(
    config: Dict[str, Any],
    quote: Quote,
    previous_quote: Optional[Quote],
    last_sent: Dict[str, float],
    technical_snapshot: Optional[TechnicalSnapshot] = None,
) -> None:
    rules = config.get("rules") or {}
    cooldown_seconds = int(config.get("cooldown_seconds") or 300)

    price_above = to_decimal(rules.get("price_above"))
    if price_above is not None and quote.price >= price_above:
        key = cooldown_key("price_above", price_above)
        if should_emit(last_sent, key, cooldown_seconds):
            notify(config, "价格上穿提醒", quote, f"当前价 {quote.price} >= {price_above}", technical_snapshot)

    price_below = to_decimal(rules.get("price_below"))
    if price_below is not None and quote.price <= price_below:
        key = cooldown_key("price_below", price_below)
        if should_emit(last_sent, key, cooldown_seconds):
            notify(config, "价格下穿提醒", quote, f"当前价 {quote.price} <= {price_below}", technical_snapshot)

    previous_change_percent = previous_quote.change_percent if previous_quote else None
    for level in configured_levels(rules.get("change_percent_levels") or []):
        if crossed_level(quote.change_percent, previous_change_percent, level):
            key = cooldown_key("change_percent_level", level)
            if should_emit(last_sent, key, cooldown_seconds):
                notify(config, "涨跌幅触线提醒", quote, f"涨跌幅触达 {level}%", technical_snapshot)

    tick_move_percent = to_decimal(rules.get("tick_move_percent"))
    if tick_move_percent is not None and previous_quote and previous_quote.price:
        move_percent = (quote.price - previous_quote.price) / previous_quote.price * Decimal(100)
        if abs(move_percent) >= tick_move_percent:
            direction = "上涨" if move_percent > 0 else "下跌"
            key = cooldown_key("tick_move_percent", direction)
            if should_emit(last_sent, key, cooldown_seconds):
                notify(
                    config,
                    "短线异动提醒",
                    quote,
                    f"较上次采样{direction} {quantize(abs(move_percent))}%",
                    technical_snapshot,
                )

    evaluate_technical_rules(config, quote, previous_quote, last_sent, technical_snapshot)


def run_once(config: Dict[str, Any]) -> Quote:
    quote = fetch_quote(config["symbol"])
    technical_snapshot = None
    if technical_enabled(config):
        try:
            technical_snapshot = build_technical_snapshot(config, quote)
        except Exception as exc:
            send_console(f"[WARN] technical snapshot failed: {exc}")
    notify(config, "行情快照", quote, "单次查询", technical_snapshot)
    return quote


def run_loop(config: Dict[str, Any]) -> None:
    stopped = False

    def handle_signal(_signum: int, _frame: Any) -> None:
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    previous_quote: Optional[Quote] = None
    last_sent: Dict[str, float] = {}
    last_snapshot = 0.0
    interval = int(config.get("poll_interval_seconds") or 30)
    snapshot_interval = int(config.get("snapshot_interval_seconds") or 300)

    send_console(
        f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] "
        f"监听启动: {config.get('name') or config['symbol']}({config['symbol']}) 仅提醒，不执行买卖"
    )

    while not stopped:
        try:
            quote = fetch_quote(config["symbol"])
            technical_snapshot = None
            if technical_enabled(config):
                try:
                    technical_snapshot = build_technical_snapshot(config, quote)
                except Exception as exc:
                    send_console(f"[WARN] technical snapshot failed: {exc}")

            evaluate_rules(config, quote, previous_quote, last_sent, technical_snapshot)
            now = time.time()
            if now - last_snapshot >= snapshot_interval:
                notify(config, "行情快照", quote, "定时快照", technical_snapshot)
                last_snapshot = now
            previous_quote = quote
        except Exception as exc:
            print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] [ERROR] {exc}", file=sys.stderr, flush=True)

        for _ in range(interval):
            if stopped:
                break
            time.sleep(1)

    print("监听已停止", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="A-share quote watcher with alert-only rules.")
    parser.add_argument("-c", "--config", default=DEFAULT_CONFIG, help=f"config path, default: {DEFAULT_CONFIG}")
    parser.add_argument("--once", action="store_true", help="fetch one quote and exit")
    parser.add_argument("--web", action="store_true", help="start the web dashboard and keep the alert loop running")
    parser.add_argument("--web-only", action="store_true", help="start only the web dashboard without sending alerts")
    parser.add_argument("--host", default="0.0.0.0", help="web listen host, default: 0.0.0.0")
    parser.add_argument("--port", type=int, default=11008, help="web listen port, default: 11008")
    args = parser.parse_args()

    try:
        config = load_config(args.config)
        config["symbol"] = normalize_symbol(config["symbol"])
        if args.once:
            run_once(config)
        elif args.web_only:
            run_web_server(config, args.host, args.port)
        elif args.web:
            server = create_web_server(config, args.host, args.port)
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            send_console(
                f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] "
                f"网页监听: {web_urls(args.host, args.port)}"
            )
            try:
                run_loop(config)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)
        else:
            run_loop(config)
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"stock-watch failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
