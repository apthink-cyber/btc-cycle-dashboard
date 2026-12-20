#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BTC 사이클 대시보드 — 데이터 수집·계산 파이프라인
=================================================
무료·공개(No-key 우선) 소스에서 실제 데이터를 받아 25개 지표를 계산하고
data.json / data.js 를 생성한다. 더미 수치는 절대 만들지 않는다.

사용법
------
    python3 update_data.py                  # 전체 갱신 (캐시 활용)
    python3 update_data.py --whale-days 60  # 고래 CVD 추가 수집 범위(일)
    python3 update_data.py --offline        # 네트워크 없이 캐시만으로 재계산

소스 요약
---------
* 가격/캔들      : Binance Data Vision(공개 일봉 zip) + Kraken 공개 OHLC + blockchain.info
* 김치프리미엄   : 빗썸 공개 API(BTC_KRW·USDT_KRW) + 바이낸스 data-api(BTCUSDT) + Frankfurter(ECB) USD/KRW
                   (최근 200일 빗썸 일봉, 그 이전 구간은 업비트 일봉으로 이어 그림)
* 공포·탐욕      : alternative.me API
* 해시레이트     : blockchain.info charts API
* 온체인(MVRV계) : CoinMetrics Community API(무키) — MVRV·MVRV Z·실현가격·NUPL
                   (실패하거나 BGeometrics가 더 최신일 때만 BGeometrics 폴백)
* 온체인(공급)   : BGeometrics bitcoin-data.com 무료 플랜(시간당 10회·하루 15회 제한 → 캐시 필수)
* ETF 순유입     : farside.co.uk/bitcoin-etf-flow-all-data/
* 고래 CVD       : Binance Data Vision aggTrades(일별) — $1M~$10M 체결만 집계
* 매크로         : Nasdaq(SPY) / BLS CPI / NY Fed EFFR 공개 API
* 미 10년물 금리 : US Treasury 일별 국채 수익률 곡선 CSV(연도별, 1990~)
* 달러인덱스     : CNBC Chart API(.DXY, ICE U.S. Dollar Index) — 일별 3년 + 주별 15년 + 분기 1980~
"""

import argparse
import datetime as dt
import io
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "cache"
CACHE.mkdir(exist_ok=True)

KST = dt.timezone(dt.timedelta(hours=9))
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
OFFLINE = False
VERBOSE = True


def log(msg):
    if VERBOSE:
        print(f"[{dt.datetime.now(KST):%H:%M:%S}] {msg}", flush=True)


# ----------------------------------------------------------------------------
# HTTP + 캐시
# ----------------------------------------------------------------------------
def http_get(url, timeout=45, headers=None, retries=3, allow_404=False):
    hdr = {"User-Agent": UA, "Accept": "*/*"}
    if headers:
        hdr.update(headers)
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=hdr)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            body = b""
            try:
                body = e.read()[:400]
            except Exception:
                pass
            if e.code == 404 and allow_404:
                return None
            if e.code == 429:
                reset = e.headers.get("X-RateLimit-Reset-Hour") if e.headers else None
                hint = ""
                if reset:
                    hint = f" reset={dt.datetime.fromtimestamp(int(reset), KST):%H:%M}"
                raise RateLimited(f"HTTP 429 ({url.split('/')[2]}{hint}) {body[:160]!r}")
            last = f"HTTP {e.code} {body[:160]!r}"
            if e.code in (400, 401, 403, 451):
                break
        except Exception as e:  # timeout, DNS, ...
            last = f"{type(e).__name__}: {e}"
        time.sleep(2 + attempt * 3)
    raise RuntimeError(f"{last} :: {url}")


class RateLimited(RuntimeError):
    pass


def cache_file(name):
    return CACHE / name


def cache_write(name, data: bytes):
    p = cache_file(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(p)


def cache_age_hours(name):
    p = cache_file(name)
    if not p.exists():
        return None
    return (time.time() - p.stat().st_mtime) / 3600.0


def fetch_cached(name, url, ttl_hours=24, headers=None, allow_404=False, timeout=45, retries=3):
    """TTL 안이면 캐시 사용, 아니면 재수집. 실패 시 만료 캐시라도 사용."""
    age = cache_age_hours(name)
    if age is not None and (OFFLINE or age < ttl_hours):
        return cache_file(name).read_bytes(), "cache"
    if OFFLINE:
        if age is not None:
            return cache_file(name).read_bytes(), "cache-stale"
        raise RuntimeError(f"offline & no cache: {name}")
    try:
        data = http_get(url, headers=headers, allow_404=allow_404, timeout=timeout, retries=retries)
        if data is None:
            raise RuntimeError("404")
        cache_write(name, data)
        return data, "net"
    except Exception as e:
        if age is not None:
            log(f"  ! {name} 갱신 실패({e}) → 만료 캐시 사용 ({age:.1f}h 경과)")
            return cache_file(name).read_bytes(), "cache-stale"
        raise


def to_json(data):
    return json.loads(data.decode("utf-8"))


# ----------------------------------------------------------------------------
# 날짜 유틸
# ----------------------------------------------------------------------------
DAY_MS = 86_400_000


def day_ms(s):
    """'YYYY-MM-DD' → epoch ms (UTC 자정)"""
    return int(dt.datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp() * 1000)


def ms_to_day(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).strftime("%Y-%m-%d")


def ms_to_kst(ms):
    """epoch ms → 'MM-DD HH:MM' (KST)"""
    return dt.datetime.fromtimestamp(ms / 1000, KST).strftime("%m-%d %H:%M")


def month_range(start_ym, end_ym):
    """('2017-08','2026-11') → ['2017-08', ...]"""
    y, m = map(int, start_ym.split("-"))
    ey, em = map(int, end_ym.split("-"))
    out = []
    while (y, m) <= (ey, em):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


# ----------------------------------------------------------------------------
# 1) 가격 데이터 (일봉 OHLC)
# ----------------------------------------------------------------------------
def fetch_binance_daily(months_back=120):
    """Binance Data Vision 공개 일봉(zip). 2017-08 이후."""
    today = dt.datetime.now(dt.timezone.utc)
    end_ym = f"{today.year:04d}-{today.month:02d}"
    start = today - dt.timedelta(days=months_back * 31)
    start_ym = max(f"{start.year:04d}-{start.month:02d}", "2017-08")
    rows = {}
    for ym in month_range(start_ym, end_ym):
        name = f"klines/BTCUSDT-1d-{ym}.zip"
        url = f"https://data.binance.vision/data/spot/monthly/klines/BTCUSDT/1d/BTCUSDT-1d-{ym}.zip"
        try:
            data, src = fetch_cached(name, url, ttl_hours=(720 if ym != end_ym else 6), timeout=60)
        except Exception as e:
            log(f"  ! binance klines {ym} 실패: {e}")
            continue
        z = zipfile.ZipFile(io.BytesIO(data))
        for fn in z.namelist():
            txt = z.read(fn).decode("utf-8", "ignore")
            for line in txt.splitlines():
                parts = line.split(",")
                if len(parts) < 6 or not parts[0].isdigit():
                    continue
                raw_t = int(parts[0])
                if raw_t > 10 ** 15:      # 마이크로초
                    t = raw_t // 1_000_000
                elif raw_t > 10 ** 12:    # 밀리초
                    t = raw_t // 1000
                else:                      # 초
                    t = raw_t
                d = dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%d")
                rows[d] = {"o": float(parts[1]), "h": float(parts[2]), "l": float(parts[3]),
                           "c": float(parts[4]), "v": float(parts[5])}
    # 이번 달은 월간 아카이브가 아직 없음 → 최근 일별 파일로 보강
    for i in range(0, 12):
        day = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=i)).strftime("%Y-%m-%d")
        if day in rows:
            continue
        url = ("https://data.binance.vision/data/spot/daily/klines/BTCUSDT/1d/"
               f"BTCUSDT-1d-{day}.zip")
        try:
            data, src = fetch_cached(f"klines/daily/BTCUSDT-1d-{day}.zip", url, ttl_hours=6)
        except Exception:
            continue
        z = zipfile.ZipFile(io.BytesIO(data))
        for fn in z.namelist():
            for line in z.read(fn).decode("utf-8", "ignore").splitlines():
                parts = line.split(",")
                if len(parts) < 6 or not parts[0].isdigit():
                    continue
                rows[day] = {"o": float(parts[1]), "h": float(parts[2]), "l": float(parts[3]),
                             "c": float(parts[4]), "v": float(parts[5])}
    return rows


def fetch_kraken_weekly():
    """Kraken 공개 OHLC(주봉, 2013-09~). 일봉 이전 구간의 OHLC 보강용."""
    data, src = fetch_cached(
        "kraken_weekly.json",
        "https://api.kraken.com/0/public/OHLC?pair=XBTUSD&interval=10080",
        ttl_hours=6,
    )
    d = to_json(data)
    key = [k for k in d["result"] if k != "last"][0]
    out = []
    for r in d["result"][key]:
        out.append({"t": int(r[0]) * 1000, "o": float(r[1]), "h": float(r[2]),
                    "l": float(r[3]), "c": float(r[4])})
    return out


def fetch_bitstamp_daily():
    """Bitstamp 공개 OHLC API 일봉(2011-08~).

    TradingView 레이아웃 dW69uYea의 BITSTAMP:BTCUSD 1일봉과 같은 거래소 시세를
    쓰기 위한 수집기. 1회 요청당 1000봉이라 start/end를 옮겨 가며 나눠 받는다.
    """
    now = int(time.time())
    cur = 1313740800          # 2011-08-20 (Bitstamp BTC/USD 첫 봉 부근)
    end = now + 86400
    rows = {}
    pages = 0
    while cur < end and pages < 20:
        pages += 1
        url = ("https://www.bitstamp.net/api/v2/ohlc/btcusd/"
               f"?step=86400&limit=1000&start={cur}&end={cur + 1000 * 86400}")
        # 최근 구간은 6시간, 과거 확정 구간은 일주일 캐시
        ttl = 6 if cur + 1000 * 86400 > now else 24 * 7
        try:
            data, src = fetch_cached(f"bitstamp/ohlc-{cur}.json", url, ttl_hours=ttl, timeout=30)
        except Exception as e:
            log(f"  ! bitstamp ohlc {ms_to_day(cur * 1000)} 실패: {e}")
            cur += 1000 * 86400
            continue
        try:
            arr = ((to_json(data).get("data") or {}).get("ohlc")) or []
        except Exception:
            arr = []
        if not arr:
            cur += 1000 * 86400
            continue
        for r in arr:
            rows[int(r["timestamp"])] = {
                "t": int(r["timestamp"]) * 1000,
                "o": float(r["open"]), "h": float(r["high"]),
                "l": float(r["low"]), "c": float(r["close"]),
                "v": float(r["volume"]),
            }
        cur = int(arr[-1]["timestamp"]) + 86400
    return [rows[k] for k in sorted(rows)]


TF_STEPS = {"1m": 60, "15m": 900, "1h": 3600, "4h": 14400}
TF_LIMITS = {"1m": 240, "15m": 192, "1h": 220, "4h": 220}
OKX_BAR = {"1m": "1m", "15m": "15m", "1h": "1H", "4h": "4H"}


def fetch_bitstamp_tf(tf, limit=None):
    """Bitstamp 공개 OHLC API 분·시간봉 — 대표 차트의 1분·15분·1시간·4시간 구간용.

    워밍업까지 넣어 1분 240봉(4시간), 15분 192봉(48시간), 1시간 220봉(9일),
    4시간 220봉(37일)을 받는다. Bitstamp 는 브라우저 CORS 헤더를 주지 않으므로
    (그리고 수집 서버 IP 대역을 막는 경우가 있어) 이 값은 data.json 에 싣는
    첫 화면·오프라인용 시리즈이고, 화면에서는 브라우저에서 받을 수 있는
    거래소의 같은 주기 봉으로 최신을 맞춘다.
    """
    step = TF_STEPS[tf]
    lim = int(limit or TF_LIMITS[tf])
    url = f"https://www.bitstamp.net/api/v2/ohlc/btcusd/?step={step}&limit={lim}"
    data, src = fetch_cached(f"bitstamp/ohlc-{step}-{lim}.json", url, ttl_hours=1, timeout=25)
    arr = ((to_json(data).get("data") or {}).get("ohlc")) or []
    rows = []
    for r in arr:
        rows.append({"t": int(r["timestamp"]) * 1000,
                     "o": float(r["open"]), "h": float(r["high"]),
                     "l": float(r["low"]), "c": float(r["close"]),
                     "v": float(r.get("volume") or 0)})
    rows.sort(key=lambda p: p["t"])
    return rows


def fetch_okx_tf(tf, limit=None):
    """OKX BTC-USDT 분·시간봉(UTC 정렬, 최신 마지막) — Bitstamp 봉 대체용."""
    lim = int(limit or TF_LIMITS[tf])
    name = f"okx_{tf}_{lim}.json"
    url = ("https://www.okx.com/api/v5/market/candles"
           f"?instId=BTC-USDT&bar={OKX_BAR[tf]}&limit={lim}")
    data, src = fetch_cached(name, url, ttl_hours=1, timeout=25)
    j = to_json(data)
    rows = []
    for c in (j.get("data") or []):
        rows.append({"t": int(c[0]), "o": float(c[1]), "h": float(c[2]),
                     "l": float(c[3]), "c": float(c[4]), "v": float(c[5])})
    rows.sort(key=lambda p: p["t"])
    return rows


def weekly_from_daily(rows):
    """일봉 → 주봉(월요일 시작, 그 주 마지막 종가·거래량 합)."""
    out = {}
    for p in rows:
        d = dt.datetime.fromtimestamp(p["t"] / 1000, dt.timezone.utc).date()
        monday = d - dt.timedelta(days=d.weekday())
        k = monday.isoformat()
        cur = out.get(k)
        if cur is None:
            out[k] = {"t": day_ms(k), "o": p["o"], "h": p["h"], "l": p["l"],
                      "c": p["c"], "v": p["v"]}
        else:
            cur["h"] = max(cur["h"], p["h"])
            cur["l"] = min(cur["l"], p["l"])
            cur["c"] = p["c"]
            cur["v"] += p["v"]
    return [out[k] for k in sorted(out)]


def fetch_blockchain_price():
    """blockchain.info 시장가격(일별, 2010~) — 2017년 이전 종가 보강."""
    data, src = fetch_cached(
        "blockchain_market_price.json",
        "https://api.blockchain.info/charts/market-price?timespan=all&format=json&sampled=false",
        ttl_hours=12,
    )
    d = to_json(data)
    return [{"t": int(v["x"]) * 1000, "c": float(v["y"])} for v in d["values"] if v["y"]]


def build_candles(binance_daily, kraken_weekly, bc_price):
    """일봉/주봉/월봉 OHLC 를 소스별로 병합해 만든다."""
    # --- 일봉: binance(2017-08~) + kraken 주봉 보간(그 이전)
    daily = {}
    for d, v in binance_daily.items():
        daily[d] = {"o": v["o"], "h": v["h"], "l": v["l"], "c": v["c"], "v": v["v"]}
    bc = {ms_to_day(p["t"]): p["c"] for p in bc_price}
    # kraken 주봉 → 각 주 내부는 일봉이 없으므로 주 단위로만 보관
    weekly = {}
    for w in kraken_weekly:
        weekly[ms_to_day(w["t"])] = w
    first_binance = min(daily) if daily else "2017-08-17"

    # 일봉 확장(2013-09 ~ 2017-08): kraken 주봉을 주 시작일 기준으로 복제
    for wk, w in weekly.items():
        if wk >= first_binance:
            continue
        # 주 시작일부터 7일간(일봉 없음) → 주 단위 값만 넣지 않고 별도 보관
    # 일봉 이전 구간 종가 시계열(참고용)은 blockchain.info 사용
    return {
        "daily": daily,
        "weekly_kraken": weekly,
        "bc_close": bc,
        "first_binance": first_binance,
    }


def agg_weekly(daily):
    """일봉 dict → 주봉 리스트(월요일 시작 ISO 주)"""
    out = {}
    for d, v in sorted(daily.items()):
        dtobj = dt.date.fromisoformat(d)
        wk = (dtobj - dt.timedelta(days=dtobj.weekday())).isoformat()
        cur = out.get(wk)
        if cur is None:
            out[wk] = {"t": day_ms(wk), "o": v["o"], "h": v["h"], "l": v["l"], "c": v["c"], "v": v["v"]}
        else:
            cur["h"] = max(cur["h"], v["h"])
            cur["l"] = min(cur["l"], v["l"])
            cur["c"] = v["c"]
            cur["v"] += v["v"]
    return [out[k] for k in sorted(out)]


def agg_monthly(daily):
    out = {}
    for d, v in sorted(daily.items()):
        ym = d[:7]
        cur = out.get(ym)
        if cur is None:
            out[ym] = {"t": day_ms(ym + "-01"), "o": v["o"], "h": v["h"], "l": v["l"], "c": v["c"], "v": v["v"]}
        else:
            cur["h"] = max(cur["h"], v["h"])
            cur["l"] = min(cur["l"], v["l"])
            cur["c"] = v["c"]
            cur["v"] += v["v"]
    return [out[k] for k in sorted(out)]


def monthly_from_weekly(weekly, before="2017-08-01"):
    """kraken 주봉 → 월봉 (2017-08 이전 구간 보강)"""
    out = {}
    for w in weekly:
        d = ms_to_day(w["t"])
        if d >= before:
            continue
        ym = d[:7]
        cur = out.get(ym)
        if cur is None:
            out[ym] = {"t": day_ms(ym + "-01"), "o": w["o"], "h": w["h"], "l": w["l"], "c": w["c"], "v": 0}
        else:
            cur["h"] = max(cur["h"], w["h"])
            cur["l"] = min(cur["l"], w["l"])
            cur["c"] = w["c"]
    return out


def weekly_from_bc(bc_close, before="2013-09-01"):
    """blockchain.info 일별 종가 → 주봉(2013-09 이전 보강)"""
    out = {}
    for d, c in bc_close.items():
        if d >= before:
            continue
        dtobj = dt.date.fromisoformat(d)
        wk = (dtobj - dt.timedelta(days=dtobj.weekday())).isoformat()
        cur = out.get(wk)
        if cur is None:
            out[wk] = {"t": day_ms(wk), "o": c, "h": c, "l": c, "c": c, "v": 0}
        else:
            cur["h"] = max(cur["h"], c)
            cur["l"] = min(cur["l"], c)
            cur["c"] = c
    return [out[k] for k in sorted(out)]


# ----------------------------------------------------------------------------
# 2) 지표 계산 헬퍼
# ----------------------------------------------------------------------------
def sma(vals, n):
    out = [None] * len(vals)
    s = 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def ema(vals, n):
    out = [None] * len(vals)
    k = 2.0 / (n + 1)
    prev = None
    for i, v in enumerate(vals):
        if prev is None:
            if i >= n - 1:
                prev = sum(vals[i - n + 1:i + 1]) / n
                out[i] = prev
        else:
            prev = v * k + prev * (1 - k)
            out[i] = prev
    return out


def rsi(vals, n=14):
    out = [None] * len(vals)
    if len(vals) <= n:
        return out
    gains = 0.0
    losses = 0.0
    for i in range(1, n + 1):
        ch = vals[i] - vals[i - 1]
        gains += max(ch, 0.0)
        losses += max(-ch, 0.0)
    ag, al = gains / n, losses / n
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n + 1, len(vals)):
        ch = vals[i] - vals[i - 1]
        ag = (ag * (n - 1) + max(ch, 0.0)) / n
        al = (al * (n - 1) + max(-ch, 0.0)) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def stdev(vals, n):
    out = [None] * len(vals)
    for i in range(len(vals)):
        if i >= n - 1:
            w = vals[i - n + 1:i + 1]
            m = sum(w) / n
            out[i] = math.sqrt(sum((x - m) ** 2 for x in w) / n)
    return out


def macd(vals, fast=12, slow=26, sig=9):
    ef, es = ema(vals, fast), ema(vals, slow)
    line = [None if (ef[i] is None or es[i] is None) else ef[i] - es[i] for i in range(len(vals))]
    base = [x for x in line if x is not None]
    sg = ema(base, sig) if base else []
    signal = [None] * len(line)
    j = 0
    for i, v in enumerate(line):
        if v is None:
            continue
        if j < len(sg):
            signal[i] = sg[j]
        j += 1
    hist = [None if (line[i] is None or signal[i] is None) else line[i] - signal[i] for i in range(len(line))]
    return line, signal, hist


def linreg(xs, ys):
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((xs[i] - mx) * (ys[i] - my) for i in range(n))
    b = sxy / sxx if sxx else 0.0
    a = my - b * mx
    resid = [ys[i] - (a + b * xs[i]) for i in range(n)]
    sd = math.sqrt(sum(r * r for r in resid) / n)
    return a, b, sd


def r(v, nd=2):
    if v is None or (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
        return None
    return round(v, nd)


def last_nonnull(vals):
    for v in reversed(vals):
        if v is not None:
            return v
    return None


def series(idx, *cols, nd=2):
    """[(t, v1, v2 ...)] 형태로 압축"""
    out = []
    for i, t in enumerate(idx):
        row = [t] + [r(c[i], nd) for c in cols]
        if any(x is not None for x in row[1:]):
            out.append(row)
    return out


# ----------------------------------------------------------------------------
# 3) 외부 소스 fetcher
# ----------------------------------------------------------------------------
def fetch_upbit_daily(market, days=800):
    """Upbit 일봉 (200개/호출, to 파라미터로 페이징)"""
    name = f"upbit_{market.replace('-', '_')}_daily.json"
    age = cache_age_hours(name)
    if age is not None and (OFFLINE or age < 2):
        return to_json(cache_file(name).read_bytes())
    if OFFLINE and age is None:
        return []
    out = {}
    to = None
    pages = 0
    while pages * 200 < days + 200:
        url = f"https://api.upbit.com/v1/candles/days?market={market}&count=200"
        if to:
            url += f"&to={urllib.parse.quote(to)}"
        try:
            data = http_get(url, timeout=30)
        except Exception as e:
            log(f"  ! upbit {market}: {e}")
            break
        rows = to_json(data)
        if not rows:
            break
        for c in rows:
            d = c["candle_date_time_utc"][:10]
            out[d] = {"o": c["opening_price"], "h": c["high_price"], "l": c["low_price"],
                      "c": c["trade_price"], "v": c["candle_acc_trade_volume"]}
        to = (dt.date.fromisoformat(rows[-1]["candle_date_time_utc"][:10])
              - dt.timedelta(days=1)).strftime("%Y-%m-%d 00:00:00")
        pages += 1
        time.sleep(0.15)
        if len(out) >= days:
            break
    if out:
        cache_write(name, json.dumps(out, ensure_ascii=False).encode())
    elif age is not None:
        return to_json(cache_file(name).read_bytes())
    return out


def fetch_bithumb_daily():
    """빗썸 BTC_KRW 24시간 봉 (KST 일봉, 호출당 최대 200개)
       · 공개 캔들 API 는 최근 200일까지만 주므로 오래된 구간은 Upbit 일봉을 쓴다
       · 빗썸 봉 시각(t)은 '봉 마감 시각'(KST 00:00)이다"""
    name = "bithumb_btc_krw_daily.json"
    age = cache_age_hours(name)
    if age is not None and (OFFLINE or age < 2):
        return to_json(cache_file(name).read_bytes())
    if OFFLINE and age is None:
        return {}
    out = {}
    try:
        data = http_get("https://api.bithumb.com/public/candlestick/BTC_KRW/24h", timeout=30)
        d = to_json(data)
        for c in (d.get("data") or []):
            try:
                t = int(c[0])
                day = dt.datetime.fromtimestamp(t / 1000, KST).strftime("%Y-%m-%d")
                out[day] = {"o": float(c[1]), "c": float(c[2]),
                            "h": float(c[3]), "l": float(c[4]), "v": float(c[5])}
            except Exception:
                continue
    except Exception as e:
        log(f"  ! bithumb candles: {str(e)[:120]}")
    if out:
        cache_write(name, json.dumps(out).encode())
        log(f"  bithumb: {len(out)}일 {min(out)} ~ {max(out)}")
    elif age is not None:
        return to_json(cache_file(name).read_bytes())
    return out


def fetch_binance_klines_daily(days=1000, tz=None):
    """바이낸스 BTCUSDT 일봉 — data-api.binance.vision (api.binance.com 은 451 지역차단)
       tz=9 이면 KST 자정 기준 봉(빗썸 24h 봉과 같은 경계)"""
    name = f"binance_btcusdt_daily_{'kst' if tz == 9 else 'utc'}.json"
    age = cache_age_hours(name)
    if age is not None and (OFFLINE or age < 2):
        return to_json(cache_file(name).read_bytes())
    if OFFLINE and age is None:
        return {}
    out = {}
    url = ("https://data-api.binance.vision/api/v3/klines"
           f"?symbol=BTCUSDT&interval=1d&limit={min(int(days), 1000)}")
    if tz:
        url += f"&timeZone={tz}"
    zone = dt.timezone(dt.timedelta(hours=tz)) if tz else dt.timezone.utc
    try:
        rows = to_json(http_get(url, timeout=30))
        for k in (rows if isinstance(rows, list) else []):
            try:
                t = int(k[0])
                day = dt.datetime.fromtimestamp(t / 1000, zone).strftime("%Y-%m-%d")
                out[day] = {"o": float(k[1]), "c": float(k[4]),
                            "h": float(k[2]), "l": float(k[3]), "v": float(k[5])}
            except Exception:
                continue
    except Exception as e:
        log(f"  ! binance klines (tz={tz}): {str(e)[:120]}")
    if out:
        cache_write(name, json.dumps(out).encode())
        log(f"  binance(tz={tz or 'utc'}): {len(out)}일 {min(out)} ~ {max(out)}")
    elif age is not None:
        return to_json(cache_file(name).read_bytes())
    return out


def fetch_upbit_ticker(markets):
    data, _ = fetch_cached("upbit_ticker.json",
                           f"https://api.upbit.com/v1/ticker?markets={','.join(markets)}",
                           ttl_hours=0.02)
    out = {}
    for c in to_json(data):
        out[c["market"]] = {"price": c["trade_price"], "ts": c["trade_timestamp"]}
    return out


def fetch_bithumb_ticker():
    """빗썸 현재가 — 김치프리미엄 국내가 기준 (BTC_KRW, USDT_KRW 개별 호출)"""
    out = {}
    for cur in ("BTC", "USDT"):
        try:
            data, _ = fetch_cached(f"bithumb_ticker_{cur.lower()}.json",
                                   f"https://api.bithumb.com/public/ticker/{cur}_KRW",
                                   ttl_hours=0.02)
            d = to_json(data)
            if str(d.get("status")) != "0000":
                continue
            v = d.get("data") or {}
            if not v.get("closing_price"):
                continue
            out[cur] = {"price": float(v["closing_price"]),
                        "prev": float(v.get("prev_closing_price") or 0) or None,
                        "ts": int(v.get("date") or 0)}
        except Exception as e:
            log(f"  ! bithumb ticker {cur}: {str(e)[:100]}")
    return out


def fetch_binance_ticker():
    """바이낸스 현재가·24시간 통계 (data-api.binance.vision, CORS 허용)"""
    data, _ = fetch_cached("binance_ticker.json",
                           "https://data-api.binance.vision/api/v3/ticker/24hr?symbol=BTCUSDT",
                           ttl_hours=0.02)
    d = to_json(data)
    px = d.get("lastPrice")
    if not px:
        return None
    return {"price": float(px), "open24": float(d.get("openPrice") or 0) or None,
            "high24": float(d.get("highPrice") or 0) or None,
            "low24": float(d.get("lowPrice") or 0) or None,
            "chg24": float(d.get("priceChangePercent") or 0),
            "ts": int(d.get("closeTime") or 0)}


def fetch_okx_daily(days=800):
    """OKX BTC-USDT 일봉(UTC) — 바이낸스 API 지역차단(451) 대체"""
    name = "okx_btcusdt_daily.json"
    age = cache_age_hours(name)
    if age is not None and (OFFLINE or age < 2):
        return to_json(cache_file(name).read_bytes())
    if OFFLINE and age is None:
        return {}
    out = {}
    after = None
    for _ in range(int(days / 100) + 3):
        url = "https://www.okx.com/api/v5/market/history-candles?instId=BTC-USDT&bar=1Dutc&limit=100"
        if after:
            url += f"&after={after}"
        try:
            data = http_get(url, timeout=30)
        except Exception as e:
            log(f"  ! okx: {e}")
            break
        d = to_json(data)
        rows = d.get("data") or []
        if not rows:
            break
        for c in rows:
            t = int(c[0])
            day = dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).strftime("%Y-%m-%d")
            out[day] = {"o": float(c[1]), "h": float(c[2]), "l": float(c[3]),
                        "c": float(c[4]), "v": float(c[5])}
        after = rows[-1][0]
        time.sleep(0.15)
        if len(out) >= days:
            break
    if out:
        cache_write(name, json.dumps(out).encode())
    elif age is not None:
        return to_json(cache_file(name).read_bytes())
    return out


def fetch_fx(start="2020-01-01", end=None):
    """USD/KRW 일별 (Frankfurter = ECB 기준환율, 키 불필요)"""
    end = end or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    name = f"fx_usdkrw_{start}_{end}.json"
    data, _ = fetch_cached(name, f"https://api.frankfurter.app/{start}..{end}?from=USD&to=KRW",
                           ttl_hours=12)
    d = to_json(data)
    return {k: v["KRW"] for k, v in d.get("rates", {}).items()}


def fetch_fng():
    data, _ = fetch_cached("fng.json", "https://api.alternative.me/fng/?limit=0&format=json",
                           ttl_hours=6)
    d = to_json(data)
    out = []
    for row in d["data"]:
        out.append({"t": int(row["timestamp"]) * 1000, "v": int(row["value"]),
                    "cls": row["value_classification"]})
    out.sort(key=lambda x: x["t"])
    return out


def fetch_hashrate():
    data, _ = fetch_cached(
        "hashrate_5y.json",
        "https://api.blockchain.info/charts/hash-rate?timespan=5years&format=json&sampled=false",
        ttl_hours=12)
    d = to_json(data)
    vals = [{"t": int(v["x"]) * 1000, "y": float(v["y"])} for v in d["values"] if v["y"]]
    vals.sort(key=lambda x: x["t"])
    return vals


def fetch_bgeo(endpoint, ttl_hours=20):
    """BGeometrics 무료 온체인 API (시간당 10회 제한 → 캐시 우선, 실패 시 만료 캐시)"""
    name = f"bgeo_{endpoint}.json"
    return fetch_cached(name, f"https://bitcoin-data.com/v1/{endpoint}", ttl_hours=ttl_hours)


def bgeo_series(raw, prefer=None):
    """BGeometrics 응답 → [(ms, value)] : 날짜/타임스탬프 외 숫자 필드 자동 탐지"""
    rows = to_json(raw)
    if not isinstance(rows, list) or not rows:
        return [], None
    keys = [k for k in rows[-1].keys() if k not in ("d", "unixTs")]
    key = None
    if prefer:
        for k in keys:
            if prefer.lower() in k.lower():
                key = k
                break
    if key is None:
        for k in keys:
            if isinstance(rows[-1][k], (int, float)):
                key = k
                break
    out = []
    for row in rows:
        ts = row.get("unixTs")
        if ts is not None:
            try:
                ts = int(float(ts))
            except (TypeError, ValueError):
                ts = None
        if ts is None and row.get("d"):
            ts = int(dt.datetime.strptime(row["d"], "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp())
        v = row.get(key) if key else None
        if ts is None or v is None:
            continue
        try:
            out.append({"t": int(ts) * 1000, "v": float(v)})
        except (TypeError, ValueError):
            continue
    out.sort(key=lambda x: x["t"])
    return out, (keys, key)


# ---------------------------------------------------------------------------
# 온체인 MVRV 계열 — 주 소스 CoinMetrics Community API, 폴백 BGeometrics
# ---------------------------------------------------------------------------
CM_URL = ("https://community-api.coinmetrics.io/v4/timeseries/asset-metrics"
          "?assets=btc&metrics=CapMVRVCur,CapMrktCurUSD,PriceUSD"
          "&frequency=1d&start_time=2010-07-01&page_size=10000")
ONCHAIN_DISPLAY_FROM = "2015-01-01"   # 차트 표시 시작일(2010년 MVRV 146·Z 32 같은 극단값이 '전체'를 눌러서 자름)
ONCHAIN_KEYS = ("mvrv", "mvrv_z", "realized", "nupl")
# 폴백용 BGeometrics 엔드포인트/필드
ONCHAIN_BGEO = {"mvrv": ("mvrv", "mvrv"), "mvrv_z": ("mvrv-zscore", "z"),
                "realized": ("realized-price", "realizedPrice"), "nupl": ("nupl", "nupl")}
ONCHAIN_LABEL_BGEO = "BGeometrics bitcoin-data.com (폴백, 최근 4년)"


def coinmetrics_series(doc):
    """CoinMetrics asset-metrics 응답 → {mvrv, mvrv_z, realized, nupl} : [[ms, value], ...]

    CapRealUSD 는 유료(403)라 실현시총을 CapMrktCurUSD ÷ CapMVRVCur 로 유도한다.
      MVRV        = CapMVRVCur
      실현가격    = PriceUSD ÷ CapMVRVCur
      NUPL        = 1 − 1 ÷ CapMVRVCur
      MVRV Z      = (CapMrktCurUSD − 실현시총) ÷ σ(CapMrktCurUSD, 2010-07-18~누적 모집단 표준편차)
    Z-Score 의 σ 는 전체 이력으로 누적(Welford)하고, 화면용 시리즈는 2015-01-01 이후만 남긴다.
    """
    rows = (doc or {}).get("data") or []
    days = []
    for r in rows:
        try:
            mv = float(r["CapMVRVCur"])
            mc = float(r["CapMrktCurUSD"])
            px = float(r["PriceUSD"])
            ds = str(r["time"])[:10]
        except (KeyError, TypeError, ValueError):
            continue
        if mv > 0 and mc > 0 and px > 0:
            days.append((ds, mv, mc, px))
    days.sort()
    out = {k: [] for k in ONCHAIN_KEYS}
    if not days:
        return out, None, 0
    cut = day_ms(ONCHAIN_DISPLAY_FROM)
    n = 0
    mean = 0.0
    m2 = 0.0
    for ds, mv, mc, px in days:
        # 누적 모집단 표준편차(2010-07-18~ 그 날까지의 전 이력)
        n += 1
        delta = mc - mean
        mean += delta / n
        m2 += delta * (mc - mean)
        sd = (m2 / n) ** 0.5
        t = day_ms(ds)
        if t < cut:
            continue
        real_cap = mc / mv
        out["mvrv"].append([t, round(mv, 4)])
        out["mvrv_z"].append([t, round((mc - real_cap) / sd, 3) if sd else None])
        out["realized"].append([t, round(px / mv, 2)])
        out["nupl"].append([t, round(1 - 1 / mv, 4)])
    return out, days[-1][0], len(days)


def fetch_coinmetrics_onchain(ttl_hours=6):
    """CoinMetrics Community API(API 키 불필요) → 온체인 4지표 일별 시리즈.

    6시간 캐시. 실패하면 만료 캐시라도 사용(fetch_cached).
    CoinMetrics 일별 값은 각 일자가 다음 날 02:43~03:04 UTC(11:43~12:04 KST)에 확정되므로
    06:25 KST 자동 갱신에서는 보통 '전전일(UTC 전일)'이 최신이다.
    """
    raw, src = fetch_cached("cm_btc_mvrv.json", CM_URL, ttl_hours=ttl_hours, timeout=90)
    series, last, rows = coinmetrics_series(to_json(raw))
    if not series["mvrv"]:
        raise RuntimeError("CoinMetrics 응답에 유효한 일별 행이 없습니다")
    log(f"  coinmetrics: {rows:,}행 (2010~) · {src} · 최신 {last} · "
        f"표시 {ms_to_day(series['mvrv'][0][0])}~")
    return {"series": series, "last": last, "rows": rows, "src": src}


def _bgeo_cache_last():
    """BGeometrics 4개 캐시 파일의 최신 날짜 (네트워크 호출 없이 비교용)"""
    last = None
    for ep in ("mvrv", "mvrv-zscore", "realized-price", "nupl"):
        p = cache_file(f"bgeo_{ep}.json")
        if not p.exists():
            continue
        try:
            rows = json.loads(p.read_text())
            d = rows[-1].get("d") if rows else None
        except Exception:
            continue
        if d and (last is None or d > last):
            last = d
    return last


def cm_source_label(key):
    return {
        "mvrv": "CoinMetrics Community API — CapMVRVCur (시총 ÷ 실현시총, 일별)",
        "mvrv_z": "CoinMetrics Community API — 시총·실현시총 유도 ÷ 전체 이력(2010-07-18~) 시총 모집단 σ",
        "realized": "CoinMetrics Community API — PriceUSD ÷ CapMVRVCur + Binance 가격",
        "nupl": "CoinMetrics Community API — 1 − 1 ÷ CapMVRVCur",
    }[key]


def build_onchain(ctx, cm):
    """온체인 4지표를 ctx['onchain'] = {key: {pts, source, as_of}} 로 정리한다.

    주 소스 CoinMetrics. CoinMetrics 호출이 실패했거나, BGeometrics 쪽 최신 날짜가
    더 앞설 때만 BGeometrics 를 (4회 호출로) 확인해 실제로 더 최신이면 그것을 쓴다.
    """
    use_bgeo = cm is None
    if cm is not None:
        cached = _bgeo_cache_last()
        if cached and cached > cm["last"]:
            log(f"  bgeo 캐시 최신 {cached} > coinmetrics {cm['last']} → BGeometrics 최신 확인")
            live_last = None
            for key, (ep, _field) in ONCHAIN_BGEO.items():
                try:
                    raw, s = fetch_bgeo(ep)
                    ctx["bgeo_" + key] = (raw, s)
                    rows = to_json(raw) or []
                    d = rows[-1].get("d") if rows else None
                    if d:
                        live_last = d if (live_last is None or d > live_last) else live_last
                except Exception as e:
                    log(f"  ! bgeo {ep}: {e}")
                    ctx["bgeo_" + key] = (None, "fail")
            if live_last and live_last > cm["last"]:
                use_bgeo = True
                log(f"  → BGeometrics 폴백 사용 ({live_last})")

    onchain = {}
    if use_bgeo:
        for key, (ep, field) in ONCHAIN_BGEO.items():
            if ("bgeo_" + key) not in ctx:
                try:
                    raw, s = fetch_bgeo(ep)
                    ctx["bgeo_" + key] = (raw, s)
                except Exception as e:
                    log(f"  ! bgeo {ep}: {e}")
                    ctx["bgeo_" + key] = (None, "fail")
            pts, _, _ = _bgeo_pts(ctx, key, field)
            pts = pts or []
            onchain[key] = {"pts": pts, "source": ONCHAIN_LABEL_BGEO,
                            "as_of": ms_to_day(pts[-1][0]) if pts else None}
    else:
        for key in ONCHAIN_KEYS:
            pts = cm["series"][key]
            onchain[key] = {"pts": pts, "source": cm_source_label(key),
                            "as_of": ms_to_day(pts[-1][0]) if pts else None}
    return onchain


def fetch_etf_flows():
    data, _ = fetch_cached("farside_all.html", "https://farside.co.uk/bitcoin-etf-flow-all-data/",
                           ttl_hours=6, timeout=60)
    from lxml import html as LH
    doc = LH.fromstring(data)
    tables = doc.xpath("//table")
    out = []
    for t in tables:
        rows = t.xpath(".//tr")
        if len(rows) < 50:
            continue
        header = [" ".join(c.text_content().split()) for c in rows[0].xpath("./th|./td")]
        if "Total" not in header:
            continue
        ti = header.index("Total")
        for row in rows[1:]:
            cells = [" ".join(c.text_content().split()) for c in row.xpath("./th|./td")]
            if not cells or cells[0] in ("Total", "Average", "Maximum", "Minimum", ""):
                continue
            try:
                d = dt.datetime.strptime(cells[0], "%d %b %Y")
            except ValueError:
                continue
            if len(cells) <= ti:
                continue
            raw = cells[ti]
            if raw in ("-", ""):
                val = 0.0  # 당일 미집계 → 0 취급하지 않고 제외
                continue
            neg = raw.startswith("(")
            val = float(raw.strip("()").replace(",", ""))
            if neg:
                val = -val
            out.append({"t": int(d.replace(tzinfo=dt.timezone.utc).timestamp() * 1000),
                        "flow": val * 1e6, "total_by_fund": cells})
        break
    out.sort(key=lambda x: x["t"])
    return out


def _spy_from_cnbc():
    """SPY(ETF) 일별 종가 — CNBC 차트 API(최근 3년). 겹치는 구간 값은 Nasdaq SPY와 동일(검증 745일 diff 0.0).

    CNBC 는 최근 3년만 주므로, 그 이전 구간은 기존 nasdaq_SPY.json 캐시(2016~)로 이어 붙인다.
    """
    data, _ = fetch_cached(
        "cnbc_spy_6M.json", CNBC_CHART.format(rng="6M", sym="SPY"),
        ttl_hours=6, headers={"Accept": "application/json"}, timeout=20, retries=1)
    d = to_json(data)
    bars = ((d or {}).get("barData") or {}).get("priceBars") or []
    out = []
    for b in bars:
        try:
            ds = str(b["tradeTime"])[:8]
            t = int(dt.datetime.strptime(ds, "%Y%m%d")
                    .replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
            out.append({"t": t, "c": float(b["close"])})
        except Exception:
            continue
    out.sort(key=lambda x: x["t"])
    if out and cache_file("nasdaq_SPY.json").exists():
        try:
            nd = to_json(cache_file("nasdaq_SPY.json").read_bytes())
            first = out[0]["t"]
            old = []
            for row in nd["data"]["tradesTable"]["rows"]:
                try:
                    t = int(dt.datetime.strptime(row["date"], "%m/%d/%Y")
                            .replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
                    c = float(row["close"].replace(",", "").replace("$", ""))
                except Exception:
                    continue
                if t < first:
                    old.append({"t": t, "c": c})
            old.sort(key=lambda x: x["t"])
            out = old + out
        except Exception:
            pass
    return out


def fetch_sp500():
    """S&P 500: Yahoo(^GSPC) 우선, 실패 시 CNBC SPY(최근 3년)+Nasdaq SPY 캐시 이어붙이기, 그래도 실패 시 Nasdaq SPY"""
    try:
        data, _ = fetch_cached(
            "yahoo_gspc.json",
            "https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC?range=15y&interval=1d",
            ttl_hours=12, timeout=15, retries=1)
        d = to_json(data)
        res = d["chart"]["result"][0]
        ts = res["timestamp"]
        closes = res["indicators"]["quote"][0]["close"]
        out = [{"t": t * 1000, "c": c} for t, c in zip(ts, closes) if c]
        if out:
            return out, "yahoo ^GSPC"
    except Exception as e:
        log(f"  ! Yahoo ^GSPC 실패 → CNBC SPY 대체: {e}")
    try:
        out = _spy_from_cnbc()
        if out:
            return out, "CNBC SPY(ETF)"
    except Exception as e:
        log(f"  ! CNBC SPY 실패 → Nasdaq SPY 대체: {e}")
    data, _ = fetch_cached(
        "nasdaq_SPY.json",
        "https://api.nasdaq.com/api/quote/SPY/historical?assetclass=etf&fromdate=2016-01-01&todate="
        + dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d") + "&limit=9999",
        ttl_hours=12, headers={"Accept": "application/json, text/plain, */*"}, timeout=15, retries=1)
    d = to_json(data)
    rows = d["data"]["tradesTable"]["rows"]
    out = []
    for row in rows:
        dtobj = dt.datetime.strptime(row["date"], "%m/%d/%Y")
        out.append({"t": int(dtobj.replace(tzinfo=dt.timezone.utc).timestamp() * 1000),
                    "c": float(row["close"].replace(",", "").replace("$", ""))})
    out.sort(key=lambda x: x["t"])
    return out, "nasdaq SPY(ETF)"


def fetch_cpi():
    body = json.dumps({"seriesid": ["CUUR0000SA0"], "startyear": str(dt.datetime.now().year - 9),
                       "endyear": str(dt.datetime.now().year)}).encode()
    name = "bls_cpi.json"
    age = cache_age_hours(name)
    if age is not None and (OFFLINE or age < 24):
        d = to_json(cache_file(name).read_bytes())
    else:
        try:
            req = urllib.request.Request(
                "https://api.bls.gov/publicAPI/v2/timeseries/data/", data=body,
                headers={"Content-Type": "application/json", "User-Agent": UA})
            with urllib.request.urlopen(req, timeout=45) as r:
                data = r.read()
            d = to_json(data)
            if d.get("status") != "REQUEST_SUCCEEDED":
                raise RuntimeError(str(d.get("message"))[:120])
            cache_write(name, data)
        except Exception as e:
            if age is None:
                raise RuntimeError(f"BLS CPI 수집 실패: {e}")
            log(f"  ! BLS 실패({e}) → 캐시 사용")
            d = to_json(cache_file(name).read_bytes())
    series = d["Results"]["series"][0]["data"]
    vals = {}
    for row in series:
        if row["period"].startswith("M") and row["period"] != "M13":
            m = int(row["period"][1:])
            try:
                vals[(int(row["year"]), m)] = float(row["value"])
            except ValueError:
                continue
    out = []
    for (y, m), v in sorted(vals.items()):
        prev = vals.get((y - 1, m))
        if prev:
            t = int(dt.datetime(y, m, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)
            out.append({"t": t, "v": (v / prev - 1) * 100})
    return out


def fetch_effr():
    start = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=365 * 12)).strftime("%Y-%m-%d")
    end = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    data, _ = fetch_cached(
        "effr.json",
        f"https://markets.newyorkfed.org/api/rates/unsecured/effr/search.json?startDate={start}&endDate={end}",
        ttl_hours=6)
    d = to_json(data)
    rows = sorted(d["refRates"], key=lambda x: x["effectiveDate"])
    out = []
    for row in rows:
        t = int(dt.datetime.strptime(row["effectiveDate"], "%Y-%m-%d")
                .replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
        out.append({"t": t, "effr": row["percentRate"], "lo": row["targetRateFrom"],
                    "hi": row["targetRateTo"]})
    return out


def fetch_us10y(start_year=1990):
    """미국 재무부 일별 국채 수익률 곡선(연도별 CSV) → 10년물 par yield(%)

    home.treasury.gov 는 연도 단위 CSV 만 한 번에 받을 수 있어, 과거 연도는
    (내용이 바뀌지 않으므로) 30일 TTL, 올해 파일은 6시간 TTL 로 캐시합니다.
    """
    now_year = dt.datetime.now(dt.timezone.utc).year
    out = {}
    got_years = []
    for year in range(start_year, now_year + 1):
        url = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
               f"daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve"
               f"&field_tdr_date_value={year}&page&_format=csv")
        ttl = 6 if year >= now_year else 720
        try:
            data, _src = fetch_cached(f"treasury/us10y_{year}.csv", url,
                                      ttl_hours=ttl, timeout=40)
        except Exception as e:
            log(f"  ! treasury {year}: {e}")
            continue
        txt = data.decode("utf-8", "ignore")
        lines = [ln for ln in txt.splitlines() if ln.strip()]
        if not lines:
            log(f"  ! treasury {year}: 빈 응답")
            continue
        hdr = [h.strip().strip('"') for h in lines[0].split(",")]
        if "10 Yr" not in hdr:
            log(f"  ! treasury {year}: '10 Yr' 열 없음 ({hdr[:5]})")
            continue
        ci = hdr.index("10 Yr")
        n0 = len(out)
        for line in lines[1:]:
            parts = line.split(",")
            if len(parts) <= ci:
                continue
            ds = parts[0].strip().strip('"')
            raw = parts[ci].strip().strip('"')
            if not raw:
                continue
            try:
                t = int(dt.datetime.strptime(ds, "%m/%d/%Y")
                        .replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
                v = float(raw)
            except ValueError:
                continue
            out[t] = v
        if len(out) > n0:
            got_years.append(year)
        time.sleep(0.2)
    if got_years:
        log(f"  treasury 10Y: {len(out):,}거래일 "
            f"({dt.datetime.fromtimestamp(min(out) / 1000, dt.timezone.utc):%Y-%m-%d} ~ "
            f"{dt.datetime.fromtimestamp(max(out) / 1000, dt.timezone.utc):%Y-%m-%d})")
    return [{"t": t, "v": out[t]} for t in sorted(out)]


CNBC_CHART = "https://ts-api.cnbc.com/harmony/app/charts/{rng}.json?symbol={sym}&interval=1D"


def fetch_cnbc_daily(symbol, tag):
    """CNBC Chart API 일별 종가 (키 불필요) — 구간별로 해상도가 고정돼 있어 셋을 이어 붙인다.

    CNBC 는 6M=최근 3년 일별, 10Y=주별, ALL=분기 자료를 줍니다. Yahoo(429)·WSJ(401)·
    Nasdaq(심볼 없음)·Stooq(JS 챌린지)가 모두 막혀 CNBC 차트 API 를 씁니다.
    """
    sets = []
    bounds = {}
    sym_q = urllib.parse.quote(symbol, safe="")
    for rng in ("6M", "10Y", "ALL"):
        try:
            data, _src = fetch_cached(f"cnbc_{tag}_{rng}.json",
                                      CNBC_CHART.format(rng=rng, sym=sym_q),
                                      ttl_hours=6, headers={"Accept": "application/json"}, timeout=40)
            d = to_json(data)
            bars = ((d or {}).get("barData") or {}).get("priceBars") or []
        except Exception as e:
            log(f"  ! cnbc {tag} {rng}: {e}")
            continue
        pts = []
        prev_sig = None
        for b in bars:
            try:
                ds = str(b["tradeTime"])[:8]
                t = int(dt.datetime.strptime(ds, "%Y%m%d")
                        .replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
                sig = (b.get("open"), b.get("high"), b.get("low"), b.get("close"))
                # 일별 구간에는 주말 자리에 거래소가 끼워넣은 봉(금요일 값·일요일 재개장 봉)이 있다 → 버린다
                if rng == "6M" and (sig == prev_sig or
                                    dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).weekday() >= 5):
                    continue
                prev_sig = sig
                pts.append({"t": t, "c": float(b["close"])})
            except Exception:
                continue
        pts.sort(key=lambda p: p["t"])
        if not pts:
            continue
        bounds[rng] = (ms_to_day(pts[0]["t"]), ms_to_day(pts[-1]["t"]), len(pts))
        sets.append(pts)
    if not sets:
        return {"rows": [], "bounds": {}}
    # 세밀한 구간(6M) 우선으로 붙이고, 거친 구간은 그 시작일 이전만 남긴다
    merged = list(sets[0])
    for pts in sets[1:]:
        cutoff = merged[0]["t"]
        merged = [p for p in pts if p["t"] < cutoff] + merged
    # 같은 날짜 중복 제거(뒤=더 세밀한 쪽 우선)
    dedup = {}
    for p in merged:
        dedup[p["t"]] = p["c"]
    rows = [{"t": t, "c": dedup[t]} for t in sorted(dedup)]
    log(f"  CNBC {tag}: {len(rows):,}포인트 ({ms_to_day(rows[0]['t'])} ~ {ms_to_day(rows[-1]['t'])})")
    return {"rows": rows, "bounds": bounds}


def fetch_dxy():
    """ICE U.S. Dollar Index(DXY) 종가 — CNBC `.DXY`"""
    return fetch_cnbc_daily(".DXY", "dxy")


def fetch_gold():
    """금 현물 XAU/USD 종가 — CNBC `XAU=` (Gold / US Dollar Spot)"""
    return fetch_cnbc_daily("XAU=", "gold")


def fetch_whale_cvd(days=365):
    """Binance 공개 aggTrades(일별) → $1M~$10M 체결만 집계한 일별 순매수(CVD).
    하루치 파일만 받아 집계 후 cache/whale/ 에 저장(재실행 시 이어받기)."""
    outdir = CACHE / "whale"
    outdir.mkdir(exist_ok=True)
    today = dt.datetime.now(dt.timezone.utc).date()
    done = 0
    made = 0
    for i in range(days):
        day = today - dt.timedelta(days=1 + i)
        ds = day.isoformat()
        fp = outdir / f"{ds}.json"
        if fp.exists():
            done += 1
            continue
        url = (f"https://data.binance.vision/data/spot/daily/aggTrades/BTCUSDT/"
               f"BTCUSDT-aggTrades-{ds}.zip")
        try:
            data = http_get(url, timeout=180, retries=2)
        except Exception as e:
            log(f"  ! whale {ds}: {e}")
            continue
        buy = sell = 0.0
        n_big = 0
        n_all = 0
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            with z.open(z.namelist()[0]) as f:
                for line in io.TextIOWrapper(f, "utf-8"):
                    p = line.split(",")
                    if len(p) < 7:
                        continue
                    n_all += 1
                    notional = float(p[1]) * float(p[2])
                    if 1_000_000 <= notional <= 10_000_000:
                        n_big += 1
                        if p[6].strip() == "True":   # isBuyerMaker=True → taker sell
                            sell += notional
                        else:
                            buy += notional
        except Exception as e:
            log(f"  ! whale parse {ds}: {e}")
            continue
        rec = {"d": ds, "buy": round(buy, 2), "sell": round(sell, 2),
               "n_big": n_big, "n_all": n_all}
        fp.write_text(json.dumps(rec))
        made += 1
        log(f"  + whale {ds}: big={n_big:,} net={(buy - sell) / 1e6:,.2f}M")
    files = sorted(outdir.glob("*.json"))
    recs = [json.loads(p.read_text()) for p in files]
    return recs, made, done


# ----------------------------------------------------------------------------
# 4) 지표 계산
# ----------------------------------------------------------------------------
HALVINGS = ["2012-11-28", "2016-07-09", "2020-05-11", "2024-04-19"]


def build_context(whale_days):
    ctx = {}
    log("가격 데이터 수집 (Binance Data Vision 일봉)")
    binance_daily = fetch_binance_daily(months_back=120)
    log(f"  binance 일봉 {len(binance_daily)}일 ({min(binance_daily) if binance_daily else '-'} ~ "
        f"{max(binance_daily) if binance_daily else '-'})")
    log("Kraken 주봉 / blockchain.info 시세 수집")
    kraken_weekly = fetch_kraken_weekly()
    bc_price = fetch_blockchain_price()
    log(f"  kraken 주봉 {len(kraken_weekly)}개, blockchain.info {len(bc_price)}일")

    weekly_bin = agg_weekly(binance_daily)
    monthly_bin = agg_monthly(binance_daily)
    monthly_old = monthly_from_weekly(kraken_weekly, before="2017-08-01")
    weekly_old = [w for w in kraken_weekly if ms_to_day(w["t"]) < "2017-08-01"]
    weekly_bc = weekly_from_bc({ms_to_day(p["t"]): p["c"] for p in bc_price}, before="2013-09-01")

    ctx["weekly"] = weekly_bc + weekly_old + weekly_bin
    m = dict(monthly_old)
    # 2013-09 이전 월봉: blockchain.info 주봉에서 생성
    pre = {}
    for w in weekly_bc:
        ym = ms_to_day(w["t"])[:7]
        cur = pre.get(ym)
        if cur is None:
            pre[ym] = {"t": day_ms(ym + "-01"), "o": w["o"], "h": w["h"], "l": w["l"], "c": w["c"], "v": 0}
        else:
            cur["h"] = max(cur["h"], w["h"])
            cur["l"] = min(cur["l"], w["l"])
            cur["c"] = w["c"]
    for k, v in pre.items():
        m.setdefault(k, v)
    for mo in monthly_bin:
        m[ms_to_day(mo["t"])[:7]] = mo
    ctx["monthly"] = [m[k] for k in sorted(m)]

    # 일별 종가: binance 우선, 이전 구간 blockchain.info
    close = {d: v["c"] for d, v in binance_daily.items()}
    for p in bc_price:
        d = ms_to_day(p["t"])
        if d not in close:
            close[d] = p["c"]
    ctx["close_daily"] = dict(sorted(close.items()))
    ctx["binance_daily"] = binance_daily

    log("Bitstamp 일봉 수집 (TradingView BITSTAMP:BTCUSD 재현)")
    try:
        ctx["bitstamp"] = fetch_bitstamp_daily()
        bs = ctx["bitstamp"]
        log(f"  bitstamp 일봉 {len(bs)}일 ({ms_to_day(bs[0]['t']) if bs else '-'} ~ "
            f"{ms_to_day(bs[-1]['t']) if bs else '-'})")
    except Exception as e:
        log(f"  ! bitstamp: {e}")
        ctx["bitstamp"] = []

    log("Bitstamp / OKX 분·시간봉 수집 (대표 차트 1분·15분·1시간·4시간 구간)")
    ctx["tf"] = {}
    for tf in ("1m", "15m", "1h", "4h"):
        rows_tf, src_tf = [], ""
        try:
            rows_tf = fetch_bitstamp_tf(tf)
            src_tf = "bitstamp"
        except Exception as e:
            log(f"  ! bitstamp {tf}: {str(e)[:120]}")
        if not rows_tf:
            try:
                rows_tf = fetch_okx_tf(tf)
                src_tf = "okx"
            except Exception as e:
                log(f"  ! okx {tf}: {str(e)[:120]}")
                rows_tf, src_tf = [], ""
        ctx["tf"][tf] = {"rows": rows_tf, "src": src_tf}
        if rows_tf:
            log(f"  {tf}: {len(rows_tf)}봉 ({src_tf}) "
                f"{ms_to_kst(rows_tf[0]['t'])} ~ {ms_to_kst(rows_tf[-1]['t'])} KST")
        else:
            log(f"  {tf}: 봉 없음")

    log("빗썸 / 바이낸스 / 환율 수집 (김치프리미엄)")
    ctx["bithumb"] = fetch_bithumb_daily()
    ctx["binance_kst"] = fetch_binance_klines_daily(days=1000, tz=9)
    ctx["binance_utc"] = fetch_binance_klines_daily(days=1000, tz=None)
    ctx["upbit_btc"] = fetch_upbit_daily("KRW-BTC", days=800)
    ctx["upbit_usdt"] = fetch_upbit_daily("KRW-USDT", days=800)
    ctx["okx"] = fetch_okx_daily(days=800)
    try:
        ctx["ticker"] = fetch_bithumb_ticker()
    except Exception as e:
        log(f"  ! bithumb ticker: {e}")
        ctx["ticker"] = {}
    try:
        ctx["binance_tk"] = fetch_binance_ticker()
    except Exception as e:
        log(f"  ! binance ticker: {e}")
        ctx["binance_tk"] = None
    try:
        ctx["fx"] = fetch_fx("2020-01-01")
    except Exception as e:
        log(f"  ! fx: {e}")
        ctx["fx"] = {}

    log("공포·탐욕 지수 / 해시레이트 / ETF / 매크로 수집")
    ctx["fng"] = fetch_fng()
    ctx["hashrate"] = fetch_hashrate()
    ctx["etf"] = fetch_etf_flows()
    ctx["sp500"], ctx["sp500_src"] = fetch_sp500()
    ctx["cpi"] = fetch_cpi()
    ctx["effr"] = fetch_effr()
    log("미국 10년물 금리 / 달러인덱스 수집")
    ctx["us10y"] = fetch_us10y()
    ctx["dxy"] = fetch_dxy()
    ctx["gold"] = fetch_gold()

    log("온체인 지표 수집 — CoinMetrics Community API(주) / BGeometrics(폴백)")
    cm = None
    try:
        cm = fetch_coinmetrics_onchain()
    except Exception as e:
        log(f"  ! coinmetrics 실패 → BGeometrics 폴백: {e}")
    log("BGeometrics 온체인 지표 수집 — 공급·HODL·UTXO 5개 (하루 15회 한도)")
    for key, ep in [("pl", "profit-loss"), ("hodl", "hodl-waves-supply"),
                    ("utxoloss", "utxos-in-loss-pct"), ("sprofit", "supply-profit"),
                    ("sloss", "supply-loss")]:
        try:
            raw, src = fetch_bgeo(ep)
            ctx["bgeo_" + key] = (raw, src)
            log(f"  bgeo {ep}: {src}")
        except Exception as e:
            log(f"  ! bgeo {ep}: {e}")
            ctx["bgeo_" + key] = (None, "fail")
    ctx["onchain"] = build_onchain(ctx, cm)

    log(f"고래 CVD 수집 (최대 {whale_days}일, $1M~$10M 체결)")
    ctx["whale"], made, done = fetch_whale_cvd(whale_days)
    log(f"  whale: 신규 {made}일, 기존 {done}일 → 총 {len(ctx['whale'])}일")
    return ctx


def now_kst_str():
    n = dt.datetime.now(KST)
    return n.strftime("%Y-%m-%d %H:%M KST")


def ind_kimchi(ctx):
    """김치프리미엄 = 빗썸 BTC/KRW ÷ (바이낸스 BTC/USDT × USD/KRW) − 1
       · 최근 200일: 빗썸 24h 봉(KST 자정) × 바이낸스 KST 일봉 — 같은 경계로 맞춤
       · 그 이전  : 빗썸 공개 캔들은 200일까지만 제공 → 업비트 일봉(UTC) × 바이낸스 UTC 일봉
       · 환율     : Frankfurter(ECB) 일별 USD/KRW"""
    bith = ctx.get("bithumb") or {}
    bnk = ctx.get("binance_kst") or {}
    up = ctx.get("upbit_btc") or {}
    bnu = ctx.get("binance_utc") or {}
    okx = ctx.get("okx") or {}
    fx = ctx.get("fx") or {}

    pts = {}
    cut_day = min(bith) if bith else None
    for d in bith:                                     # 최근 200일 (빗썸 × 바이낸스 KST)
        if d in bnk and d in fx and bnk[d]["c"]:
            prem = (bith[d]["c"] / (bnk[d]["c"] * fx[d]) - 1) * 100
            pts[d] = r(prem, 3)
    for d in up:                                       # 그 이전 (업비트 × 바이낸스 UTC)
        if cut_day and d >= cut_day:
            continue
        if d not in fx:
            continue
        usd = bnu.get(d) or okx.get(d)
        if not usd or not usd["c"]:
            continue
        prem = (up[d]["c"] / (usd["c"] * fx[d]) - 1) * 100
        pts[d] = r(prem, 3)
    series_pts = [[day_ms(d), v] for d, v in sorted(pts.items())
                  if v is not None and day_ms(d) >= day_ms("2024-01-01")]

    # 현재값 — 빗썸 KRW 티커 ÷ (바이낸스 USDT 티커 × ECB 환율)
    tk = ctx.get("ticker", {}) or {}
    bnb = ctx.get("binance_tk") or {}
    bank_fx = sorted(fx.items())[-1] if fx else None
    bith_px = (tk.get("BTC") or {}).get("price")
    bnb_px = bnb.get("price")
    usdt_px = (tk.get("USDT") or {}).get("price")
    prem_now = None
    if bith_px and bnb_px and bank_fx:
        prem_now = (bith_px / (bnb_px * bank_fx[1]) - 1) * 100
    usdt_prem = ((usdt_px / bank_fx[1] - 1) * 100) if (usdt_px and bank_fx) else None
    last_ser = series_pts[-1][1] if series_pts else None
    shown = prem_now if prem_now is not None else last_ser
    if not bith_px and series_pts:
        bith_px = up.get(max(up))["c"] if up else None
    return {
        "id": 1, "key": "kimchi", "title": "BTC 김치프리미엄",
        "desc": "빗썸 BTC/KRW ÷ (바이낸스 BTC/USDT × USD/KRW) − 1",
        "status": "direct",
        "source": "빗썸 공개 API · 바이낸스(data-api.binance.vision) · Frankfurter(ECB) USD/KRW",
        "as_of": now_kst_str(),
        "badge": {"label": "프리미엄", "value": r(shown, 2), "unit": "%", "hint": "빗썸 ÷ 바이낸스 기준"},
        "stats": [
            {"label": "빗썸 BTC", "value": f"{bith_px:,.0f}원" if bith_px else "-"},
            {"label": "바이낸스 BTC", "value": f"${bnb_px:,.2f}" if bnb_px else "-"},
            {"label": "USD/KRW(기준 환율)", "value": f"{bank_fx[1]:,.2f}" if bank_fx else "-", "sub": bank_fx[0] if bank_fx else ""},
            {"label": "빗썸 USDT 프리미엄", "value": f"{usdt_prem:.2f}%" if usdt_prem is not None else "-"},
        ],
        "chart": {"unit": "%", "line": [{"name": "김치프리미엄(%)", "data": series_pts, "color": "#f7931a", "fill": True}],
                  "refs": [{"y": 0, "label": "0%"}], "zero": True},
        "note": ("실시간 값은 빗썸 BTC ÷ (바이낸스 BTC × 실시간 USD/KRW) 로 계산합니다. "
                 "과거 일봉은 최근 200일이 빗썸 24h 봉 × 바이낸스 일봉(KST 자정 기준), "
                 "그 이전 구간은 빗썸 공개 캔들 제공 한도(200일) 때문에 업비트 일봉 × 바이낸스 UTC 일봉으로 이어 그린 값입니다"
                 "(두 구간 차이는 보통 0.1~0.4%p). 환율은 ECB 기준 고시환율(주말·휴일 결측)입니다."),
    }


def ind_halfyear(ctx):
    m = ctx["monthly"]
    groups = {}
    for mo in m:
        y = ms_to_day(mo["t"])[:4]
        h = "H1" if int(ms_to_day(mo["t"])[5:7]) <= 6 else "H2"
        k = f"{y}{h}"
        cur = groups.get(k)
        if cur is None:
            groups[k] = {"k": k, "t": mo["t"], "o": mo["o"], "h": mo["h"], "l": mo["l"], "c": mo["c"]}
        else:
            cur["h"] = max(cur["h"], mo["h"])
            cur["l"] = min(cur["l"], mo["l"])
            cur["c"] = mo["c"]
    keys = sorted(groups)
    candles = [[groups[k]["t"], r(groups[k]["o"]), r(groups[k]["h"]), r(groups[k]["l"]), r(groups[k]["c"])]
               for k in keys]
    # 연속 상승/하락 (종가 > 시가 기준)
    streak = 0
    direction = None
    for k in reversed(keys):
        up = groups[k]["c"] >= groups[k]["o"]
        if direction is None:
            direction = up
            streak = 1
        elif up == direction:
            streak += 1
        else:
            break
    last = groups[keys[-1]]
    ret = (last["c"] / last["o"] - 1) * 100
    return {
        "id": 2, "key": "halfyear", "title": "BTC 6개월봉 (반기 OHLC)",
        "desc": "1월~6월 / 7월~12월 반기 캔들. 연속 상승·하락 반기 수를 표시",
        "status": "direct",
        "source": "Binance 일봉(2017-08~) + Kraken 주봉(2013-09~) + blockchain.info 종가(이전)",
        "as_of": now_kst_str(),
        "badge": {"label": f"{streak}반기 연속 {'상승' if direction else '하락'}",
                  "value": r(ret, 1), "unit": "%", "hint": "당해 반기 수익률"},
        "stats": [
            {"label": "현재 반기", "value": f"{keys[-1][:4]} {keys[-1][4:]}"},
            {"label": "시가 / 종가", "value": f"${last['o']:,.0f} → ${last['c']:,.0f}"},
            {"label": "연속 방향", "value": f"{streak}회 {'상승' if direction else '하락'}"},
        ],
        "chart": {"unit": "USD", "candles": candles, "log": False},
        "note": "2013-09 이전 구간은 일봉이 없어 월 종가 기준으로 OHLC를 근사했습니다.",
    }


def ind_monthly_rsi(ctx):
    m = ctx["monthly"]
    closes = [x["c"] for x in m]
    rs = rsi(closes, 14)
    idx = [x["t"] for x in m]
    line = series(idx, closes, rs)
    cur = line[-1] if line else [None, None, None]
    return {
        "id": 3, "key": "monthly_rsi", "title": "BTC 월봉 + RSI(14)",
        "desc": "월봉 종가와 월간 RSI(14)",
        "status": "direct",
        "source": "Binance/Kraken 월봉 종가로 직접 계산",
        "as_of": now_kst_str(),
        "badge": {"label": "월간 RSI", "value": r(cur[2], 1), "unit": "", "hint": f"종가 ${cur[1]:,.0f}" if cur[1] else ""},
        "stats": [{"label": "RSI 해석", "value": ("과매수" if (cur[2] or 0) >= 70 else "과매도" if (cur[2] or 0) <= 30 else "중립")}],
        "chart": {"unit": "USD", "log": True,
                  "line": [{"name": "월봉 종가", "data": [[p[0], p[1]] for p in line], "color": "#f7931a", "axis": "y"}],
                  "line2": [{"name": "RSI(14)", "data": [[p[0], p[2]] for p in line], "color": "#7aa2f7", "axis": "y2"}],
                  "refs2": [{"y": 70, "label": "70"}, {"y": 30, "label": "30"}]},
        "note": "",
    }


def ind_fng(ctx):
    f = ctx["fng"]
    vals = [x["v"] for x in f]
    cur = vals[-1]
    avg30 = sum(vals[-30:]) / min(30, len(vals))
    avg365 = sum(vals[-365:]) / min(365, len(vals))
    avgall = sum(vals) / len(vals)
    pts = [[x["t"], x["v"]] for x in f]
    pts = [p for p in pts if p[0] >= day_ms("2018-02-01")]
    return {
        "id": 4, "key": "fng", "title": "공포·탐욕 지수",
        "desc": "Alternative.me 크립토 공포·탐욕 지수 (0=극단적 공포, 100=극단적 탐욕)",
        "status": "direct", "source": "alternative.me API",
        "as_of": dt.datetime.fromtimestamp(f[-1]["t"] / 1000, KST).strftime("%Y-%m-%d %H:%M KST"),
        "badge": {"label": f[-1]["cls"], "value": cur, "unit": "", "hint": "0~100"},
        "stats": [{"label": "30일 평균", "value": f"{avg30:.1f}"},
                  {"label": "1년 평균", "value": f"{avg365:.1f}"},
                  {"label": "전체 평균", "value": f"{avgall:.1f}", "sub": f"{len(vals)}일"}],
        "chart": {"unit": "", "line": [{"name": "공포·탐욕", "data": pts, "color": "#26a69a", "fill": True}],
                  "refs": [{"y": 75, "label": "탐욕"}, {"y": 25, "label": "공포"}]},
        "note": "",
    }


def ind_monthly_bb(ctx):
    m = ctx["monthly"]
    closes = [x["c"] for x in m]
    N, K = 20, 2.0
    mid = sma(closes, N)
    sd = stdev(closes, N)
    up = [None if (mid[i] is None or sd[i] is None) else mid[i] + K * sd[i] for i in range(len(closes))]
    dn = [None if (mid[i] is None or sd[i] is None) else mid[i] - K * sd[i] for i in range(len(closes))]
    idx = [x["t"] for x in m]
    s = series(idx, closes, mid, up, dn)
    cur = s[-1]
    return {
        "id": 5, "key": "monthly_bb", "title": "BTC 월봉 + 커스텀 볼린저밴드",
        "desc": f"월봉 종가 기준 볼린저밴드 (기간 {N}, 승수 {K}σ). 대시보드에서 기간·승수 조절 가능",
        "status": "direct", "source": "월봉 종가로 직접 계산",
        "as_of": now_kst_str(),
        "badge": {"label": "상단 대비", "value": r((cur[1] / cur[3] - 1) * 100, 1) if cur[3] else None, "unit": "%",
                  "hint": "종가가 밴드 상단보다 아래면 음수"},
        "stats": [{"label": "종가", "value": f"${cur[1]:,.0f}"},
                  {"label": "중심선", "value": f"${cur[2]:,.0f}"},
                  {"label": "상단 / 하단", "value": f"${cur[3]:,.0f} / ${cur[4]:,.0f}"}],
        "chart": {"unit": "USD", "log": True,
                  "line": [{"name": "월봉 종가", "data": [[p[0], p[1]] for p in s], "color": "#f7931a"},
                           {"name": "중심선", "data": [[p[0], p[2]] for p in s], "color": "#9aa4b2", "dash": True},
                           {"name": "상단", "data": [[p[0], p[3]] for p in s], "color": "#ef5350", "dash": True},
                           {"name": "하단", "data": [[p[0], p[4]] for p in s], "color": "#42a5f5", "dash": True}],
                  "params": {"length": N, "mult": K}},
        "note": "",
    }


CYCLE_BOTTOMS = [
    ("2011-11-18", "2012-11-28"),
    ("2015-01-14", "2016-07-09"),
    ("2018-12-15", "2020-05-11"),
    ("2022-11-21", "2024-04-19"),
]
CYCLE_TOPS = ["2013-11-30", "2017-12-17", "2021-11-10", None]  # 마지막은 데이터에서 산출


def _close_on(close, d):
    """해당일 종가(없으면 가장 가까운 이전 영업일)"""
    keys = sorted(close)
    import bisect
    i = bisect.bisect_right(keys, d) - 1
    return close[keys[i]] if i >= 0 else None


def ind_cycles(ctx):
    close = ctx["close_daily"]
    today = dt.date.today()
    rows = []
    for i, (bottom, halving) in enumerate(CYCLE_BOTTOMS):
        top_date = CYCLE_TOPS[i]
        if top_date is None:
            seg = {k: v for k, v in close.items() if k >= halving}
            if not seg:
                continue
            top_date = max(seg, key=lambda k: seg[k])
            ongoing = True
        else:
            ongoing = False
        b_px = _close_on(close, bottom)
        t_px = _close_on(close, top_date)
        bd = dt.date.fromisoformat(bottom)
        td = dt.date.fromisoformat(top_date)
        nxt = CYCLE_BOTTOMS[i + 1][0] if i + 1 < len(CYCLE_BOTTOMS) else None
        t2b = (dt.date.fromisoformat(nxt) - td).days if nxt else None
        dd = None
        if ongoing:
            dd = (close[max(close)] / t_px - 1) * 100 if t_px else None
        rows.append({
            "cycle": f"{i + 1}사이클",
            "halving": halving,
            "bottom": {"date": bottom, "price": r(b_px)},
            "top": {"date": top_date, "price": r(t_px)},
            "bottom_to_top_days": (td - bd).days,
            "top_to_bottom_days": t2b,
            "gain_pct": r((t_px / b_px - 1) * 100) if (b_px and t_px) else None,
            "ongoing": ongoing,
            "current_drawdown_pct": r(dd),
        })
    cur_top = rows[-1]["top"]["price"] if rows else None
    cur_px = close[max(close)]
    dd_now = (cur_px / cur_top - 1) * 100 if cur_top else None
    days_since_half = (today - dt.date.fromisoformat(HALVINGS[-1])).days
    last_done = [x for x in rows if not x["ongoing"]]
    return {
        "id": 6, "key": "cycles", "title": "BTC 사이클 Bottom → Top 기간",
        "desc": "사이클별 저점→고점 소요일, 고점→다음 저점 소요일, 상승률 (공개된 저점·고점 일자 기준)",
        "status": "direct",
        "source": "사이클 저점·고점 일자(공개 기록) + Binance/Kraken 일별 종가로 가격 산출",
        "as_of": now_kst_str(),
        "badge": {"label": "이번 고점 대비", "value": r(dd_now, 1), "unit": "%",
                  "hint": f"고점 {rows[-1]['top']['date']} · ${cur_top:,.0f}" if cur_top else ""},
        "stats": [{"label": "반감기 경과", "value": f"{days_since_half}일", "sub": HALVINGS[-1]},
                  {"label": "직전 저점→고점", "value": f"{last_done[-1]['bottom_to_top_days']}일" if last_done else "-",
                   "sub": f"{last_done[-1]['bottom']['date']} → {last_done[-1]['top']['date']}" if last_done else ""},
                  {"label": "직전 상승률", "value": f"{last_done[-1]['gain_pct']:,.0f}%" if last_done else "-"}],
        "chart": {"type": "table", "rows": rows},
        "note": "저점·고점 일자는 널리 공개된 사이클 기준일이며, 가격은 해당일 종가입니다. "
                "마지막 사이클 고점은 보유 가격 데이터에서 최고 종가로 자동 산출(진행 중)입니다.",
    }


def ind_ma25_macd(ctx):
    w = ctx["weekly"]
    closes = [x["c"] for x in w]
    idx = [x["t"] for x in w]
    ma25 = sma(closes, 25)
    line, sig, hist = macd(closes)
    s = series(idx, closes, ma25, line, sig, hist, nd=3)
    cur = s[-1]
    return {
        "id": 7, "key": "ma25_macd", "title": "BTC 25주 이동평균 + MACD",
        "desc": "주봉 25주 단순이동평균과 MACD(12,26,9)",
        "status": "direct", "source": "Binance/Kraken 주봉으로 직접 계산",
        "as_of": now_kst_str(),
        "badge": {"label": "25주선 대비", "value": r((cur[1] / cur[2] - 1) * 100, 2) if cur[2] else None,
                  "unit": "%", "hint": "플러스 = 25주선 위"},
        "stats": [{"label": "주봉 종가", "value": f"${cur[1]:,.0f}"},
                  {"label": "25주선", "value": f"${cur[2]:,.0f}" if cur[2] else "-"},
                  {"label": "MACD 히스토그램", "value": f"{cur[5]:,.1f}" if cur[5] else "-"}],
        "chart": {"unit": "USD", "log": False,
                  "line": [{"name": "주봉 종가", "data": [[p[0], p[1]] for p in s], "color": "#f7931a"},
                           {"name": "25주 MA", "data": [[p[0], p[2]] for p in s], "color": "#7aa2f7"}],
                  "line2": [{"name": "MACD", "data": [[p[0], p[3]] for p in s], "color": "#26a69a"},
                            {"name": "Signal", "data": [[p[0], p[4]] for p in s], "color": "#ef5350"},
                            {"name": "Hist", "data": [[p[0], p[5]] for p in s], "type": "bar", "color": "#9aa4b2"}],
                  },
        "note": "",
    }


def ind_ma200_240(ctx):
    w = ctx["weekly"]
    closes = [x["c"] for x in w]
    idx = [x["t"] for x in w]
    ma200 = sma(closes, 200)
    ma240 = sma(closes, 240)
    rs = rsi(closes, 14)
    s = series(idx, closes, ma200, ma240, rs)
    cur = s[-1]
    return {
        "id": 8, "key": "ma200_240", "title": "BTC 200/240주 이동평균 + RSI",
        "desc": "장기 사이클 바닥 판단에 쓰이는 200주·240주 이동평균과 주봉 RSI",
        "status": "direct", "source": "Binance/Kraken 주봉으로 직접 계산",
        "as_of": now_kst_str(),
        "badge": {"label": "200주선 대비", "value": r((cur[1] / cur[2] - 1) * 100, 1) if cur[2] else None,
                  "unit": "%", "hint": "마이너스 = 200주선 아래(사이클 바닥권)"},
        "stats": [{"label": "200주선", "value": f"${cur[2]:,.0f}" if cur[2] else "-"},
                  {"label": "240주선", "value": f"${cur[3]:,.0f}" if cur[3] else "-"},
                  {"label": "주봉 RSI", "value": f"{cur[4]:.1f}" if cur[4] else "-"}],
        "chart": {"unit": "USD", "log": True,
                  "line": [{"name": "주봉 종가", "data": [[p[0], p[1]] for p in s], "color": "#f7931a"},
                           {"name": "200주 MA", "data": [[p[0], p[2]] for p in s], "color": "#42a5f5"},
                           {"name": "240주 MA", "data": [[p[0], p[3]] for p in s], "color": "#ab47bc"}],
                  "line2": [{"name": "RSI(14)", "data": [[p[0], p[4]] for p in s], "color": "#26a69a"}],
                  "refs2": [{"y": 70, "label": "70"}, {"y": 30, "label": "30"}]},
        "note": "",
    }


def ind_hashribbons(ctx):
    hr = ctx["hashrate"]
    ys = [x["y"] for x in hr]
    idx = [x["t"] for x in hr]
    s30 = sma(ys, 30)
    s60 = sma(ys, 60)
    pts = []
    for i, t in enumerate(idx):
        if s30[i] is None or s60[i] is None:
            continue
        pts.append([t, s30[i] / 1e6, s60[i] / 1e6])
    # 크로스 신호
    cross = None
    state = None
    for i in range(1, len(idx)):
        if s30[i] is None or s60[i] is None or s30[i - 1] is None or s60[i - 1] is None:
            continue
        if s30[i - 1] <= s60[i - 1] and s30[i] > s60[i]:
            cross = {"date": ms_to_day(idx[i]), "type": "BUY"}
        elif s30[i - 1] >= s60[i - 1] and s30[i] < s60[i]:
            cross = {"date": ms_to_day(idx[i]), "type": "SELL"}
    if s30[-1] and s60[-1]:
        state = "매수 신호 유지" if s30[-1] > s60[-1] else "조정 국면"
        cur_ratio = (s30[-1] / s60[-1] - 1) * 100 if (s30[-1] and s60[-1]) else None
    return {
        "id": 9, "key": "hashribbons", "title": "BTC 해시리본 (Hash Ribbons)",
        "desc": "해시레이트 30일·60일 이동평균 교차로 채굴자 항복(BUY) 신호 판독",
        "status": "direct", "source": "blockchain.info 해시레이트(일별, 최근 5년)",
        "as_of": now_kst_str(),
        "badge": {"label": "현재", "value": state, "unit": "", "hint": f"30일/60일 비율 {cur_ratio:+.1f}%" if cur_ratio else ""},
        "stats": [{"label": "최근 신호", "value": f"{cross['type']} · {cross['date']}" if cross else "-"},
                  {"label": "30일 해시레이트", "value": f"{s30[-1]/1e6:,.1f} EH/s" if s30[-1] else "-"},
                  {"label": "60일 해시레이트", "value": f"{s60[-1]/1e6:,.1f} EH/s" if s60[-1] else "-"}],
        "chart": {"unit": "EH/s", "log": False,
                  "line": [{"name": "30일 MA", "data": [[p[0], p[1]] for p in pts], "color": "#26a69a"},
                           {"name": "60일 MA", "data": [[p[0], p[2]] for p in pts], "color": "#ef5350"}]},
        "note": "30일선이 60일선을 상향 돌파하면 매수 신호로 봅니다(최근 5년 구간만 표시).",
    }


GENESIS = dt.date(2009, 1, 3)


def rainbow_fit(ctx):
    """로그-로그 회귀 + 잔차 표준편차 밴드 (뉴 레인보우 근사)"""
    close = ctx["close_daily"]
    xs, ys, dates = [], [], []
    for d, c in close.items():
        if c <= 0:
            continue
        days = (dt.date.fromisoformat(d) - GENESIS).days
        if days <= 0:
            continue
        xs.append(math.log10(days))
        ys.append(math.log10(c))
        dates.append(d)
    a, b, sd = linreg(xs, ys)
    return a, b, sd, dates, xs, ys


def ind_rainbow(ctx):
    a, b, sd, dates, xs, ys = rainbow_fit(ctx)
    ks = [-2.0, -1.5, -1.0, -0.5, 0.0, 0.5, 1.0, 1.5, 2.0, 2.5]
    names = ["최하단", "저평가", "바닥권", "축적", "적정", "회복", "과열", "고평가", "버블", "최상단"]
    close = ctx["close_daily"]
    # 주 1회 다운샘플
    pts = []
    seen_week = set()
    for d in sorted(close):
        if close[d] <= 0:
            continue
        dtobj = dt.date.fromisoformat(d)
        wk = dtobj.isocalendar()[:2]
        days = (dtobj - GENESIS).days
        x = math.log10(days)
        bands = [10 ** (a + b * x + k * sd) for k in ks]
        if wk in seen_week and d != max(close):
            continue
        seen_week.add(wk)
        pts.append([day_ms(d), r(close[d], 2)] + [r(v, 2) if v < 10 else r(v, 0) for v in bands])
    cur_price = close[max(close)]
    cur_days = (dt.date.fromisoformat(max(close)) - GENESIS).days
    cur_x = math.log10(cur_days)
    pos = None
    for i, k in enumerate(ks):
        band_val = 10 ** (a + b * cur_x + k * sd)
        if cur_price <= band_val:
            pos = names[i] if k >= 0 else names[i]
            break
    if pos is None:
        pos = names[-1]
    fair = 10 ** (a + b * cur_x)
    return {
        "id": 10, "key": "rainbow", "title": "BTC New Rainbow 차트",
        "desc": "제네시스 이후 경과일 대비 로그 회귀선과 ±표준편차 밴드 (뉴 레인보우 근사)",
        "status": "proxy",
        "source": "자체 계산: log10(가격) ~ log10(경과일) 회귀, 잔차 σ 밴드",
        "as_of": now_kst_str(),
        "badge": {"label": pos, "value": r((cur_price / fair - 1) * 100, 1), "unit": "%",
                  "hint": "회귀 적정가 대비"},
        "stats": [{"label": "회귀 적정가", "value": f"${fair:,.0f}"},
                  {"label": "회귀식", "value": f"log10(P)={a:.3f}+{b:.3f}·log10(일)", "sub": f"σ={sd:.3f}"},
                  {"label": "가격 위치", "value": pos}],
        "chart": {"unit": "USD", "log": True,
                  "bands": [{"name": names[i], "data": [[p[0], p[i + 2]] for p in pts]} for i in range(len(ks))],
                  "band_ks": ks, "band_names": names,
                  "line": [{"name": "BTC 가격", "data": [[p[0], p[1]] for p in pts], "color": "#ffffff", "width": 2.2}]},
        "note": "Crypto Dan의 New Rainbow는 고유 피팅 상수를 쓰므로 값이 완전히 일치하지 않습니다. "
                "여기서는 공개 가격으로 같은 방식(로그 회귀 + σ 밴드)을 재현했습니다.",
    }


def ind_valuation_2026(ctx):
    a, b, sd, _, _, _ = rainbow_fit(ctx)
    ks = [-2.0, -1.0, 0.0, 1.0, 2.0]
    names = ["극저평가", "저평가", "적정", "고평가", "극고평가"]
    pts = []
    d = dt.date(2026, 1, 1)
    end = dt.date(2027, 12, 31)
    while d <= end:
        days = (d - GENESIS).days
        x = math.log10(days)
        bands = [10 ** (a + b * x + k * sd) for k in ks]
        pts.append([day_ms(d.isoformat())] + [r(v, 2) if v < 10 else r(v, 0) for v in bands])
        # 다음 달 1일
        d = dt.date(d.year + (1 if d.month == 12 else 0), 1 if d.month == 12 else d.month + 1, 1)
    actual = [[day_ms(k), r(v, 2)] for k, v in ctx["close_daily"].items() if k >= "2026-01-01"]
    cur_price = ctx["close_daily"][max(ctx["close_daily"])]
    cur_days = (dt.date.fromisoformat(max(ctx["close_daily"])) - GENESIS).days
    fair_now = 10 ** (a + b * math.log10(cur_days))
    fair_end = 10 ** (a + b * math.log10((dt.date(2027, 12, 31) - GENESIS).days))
    return {
        "id": 12, "key": "valuations", "title": "BTC 가격대 밸류에이션 밴드 (2026~)",
        "desc": "로그 회귀 기반 밴드를 2026~2027년으로 연장. 현재가가 어느 밴드에 있는지 확인",
        "status": "proxy",
        "source": "자체 계산: 로그 회귀 + σ 밴드 (2026-01~2027-12 투영)",
        "as_of": now_kst_str(),
        "badge": {"label": "적정가 대비", "value": r((cur_price / fair_now - 1) * 100, 1), "unit": "%",
                  "hint": f"2026년 적정 ${fair_now:,.0f}"},
        "stats": [{"label": "2026년 적정가", "value": f"${fair_now:,.0f}"},
                  {"label": "2027년말 적정가", "value": f"${fair_end:,.0f}"},
                  {"label": "현재가", "value": f"${cur_price:,.0f}"}],
        "chart": {"unit": "USD", "log": True,
                  "bands": [{"name": names[i], "data": [[p[0], p[i + 1]] for p in pts]} for i in range(len(ks))],
                  "band_ks": ks, "band_names": names,
                  "line": [{"name": "BTC 실제", "data": actual, "color": "#ffffff", "width": 2.5}]},
        "note": "밴드는 회귀 추세선 ±1σ·2σ이며 투자 권유가 아닙니다.",
    }


def _bgeo_ind(ctx, key, endpoint_title, ident, prefer, colors, extra=None, status="direct"):
    raw, src = ctx.get("bgeo_" + prefer["ctx"], (None, "fail"))
    if not raw:
        return {"id": ident, "key": prefer["key"], "title": endpoint_title, "desc": prefer["desc"],
                "status": "missing", "source": "BGeometrics bitcoin-data.com (미응답)",
                "as_of": now_kst_str(), "badge": {"label": "데이터 없음", "value": None, "unit": ""},
                "stats": [], "chart": {"unit": "", "line": []},
                "note": "무료 API 시간당 10회 제한 또는 일시 장애로 이번 갱신에서 수집하지 못했습니다. "
                        "다음 실행에서 자동 재시도됩니다."}
    ser, meta = bgeo_series(raw, prefer.get("field"))
    pts = [[p["t"], r(p["v"], 4)] for p in ser]
    cur = pts[-1] if pts else [None, None]
    return {
        "id": ident, "key": prefer["key"], "title": endpoint_title, "desc": prefer["desc"],
        "status": status, "source": prefer["source"], "as_of": ms_to_day(cur[0]) if cur[0] else "-",
        "badge": prefer["badge"](cur[1]) | {"label": prefer["badge_label"]},
        "stats": prefer["stats"](cur[1], len(pts)),
        "chart": {"unit": prefer.get("unit", ""), "log": prefer.get("log", False),
                  "line": [{"name": prefer["series_name"], "data": pts, "color": colors,
                            "fill": prefer.get("fill", False)}],
                  "refs": prefer.get("refs", [])},
        "note": prefer.get("note", ""),
    }


def _bgeo_pts(ctx, key, prefer_field=None):
    raw, src = ctx.get("bgeo_" + key, (None, "fail"))
    if not raw:
        return None, src, None
    ser, meta = bgeo_series(raw, prefer_field)
    return [[p["t"], p["v"]] for p in ser], src, meta


def _onchain(ctx, key):
    """ctx['onchain'] 에서 온체인 지표의 (시리즈, 소스 표기) 를 가져온다."""
    slot = (ctx.get("onchain") or {}).get(key) or {}
    return slot.get("pts") or [], slot.get("source") or ""


def _missing(ident, key, title, desc, source):
    return {"id": ident, "key": key, "title": title, "desc": desc, "status": "missing",
            "source": source, "as_of": now_kst_str(),
            "badge": {"label": "데이터 없음", "value": None, "unit": ""},
            "stats": [], "chart": {"unit": "", "line": []},
            "note": "온체인 소스(CoinMetrics·BGeometrics) 응답이 없어 이번 갱신에서 수집하지 못했습니다. "
                    "다음 실행에서 자동으로 재시도됩니다."}


def ind_mvrv(ctx):
    pts, source = _onchain(ctx, "mvrv")
    if not pts:
        return _missing(13, "mvrv", "BTC MVRV", "시가총액 ÷ 실현시가총액 — 사이클 고·저점 판독",
                        "CoinMetrics Community API (미응답)")
    s = [[p[0], r(p[1], 4)] for p in pts]
    cur = s[-1][1]
    return {
        "id": 13, "key": "mvrv", "title": "BTC MVRV",
        "desc": "시가총액 ÷ 실현시가총액. 1 아래는 역사적 바닥권, 3.5 위는 과열권",
        "status": "direct", "source": source,
        "as_of": ms_to_day(s[-1][0]),
        "badge": {"label": "MVRV", "value": r(cur, 3), "unit": "", "hint": _mvrv_zone(cur)},
        "stats": [{"label": "구간", "value": _mvrv_zone(cur)},
                  {"label": f"{ms_to_day(s[0][0])[:4]}년 이후 최고", "value": f"{max(p[1] for p in s):.2f}"},
                  {"label": f"{ms_to_day(s[0][0])[:4]}년 이후 최저", "value": f"{min(p[1] for p in s):.2f}"}],
        "chart": {"unit": "", "log": False, "line": [{"name": "MVRV", "data": s, "color": "#ab47bc", "fill": True}],
                  "refs": [{"y": 1, "label": "1.0"}, {"y": 3.5, "label": "3.5"}]},
        "note": "CoinMetrics CapMVRVCur. 실현시총은 시총 ÷ MVRV 로 유도했습니다.",
    }


def _mvrv_zone(v):
    if v is None:
        return "-"
    if v < 1:
        return "바닥권"
    if v < 2:
        return "저평가"
    if v < 3:
        return "상승 중"
    if v < 3.5:
        return "과열"
    return "극단 과열"


def ind_mvrv_z(ctx):
    pts, source = _onchain(ctx, "mvrv_z")
    if not pts:
        return _missing(14, "mvrv_z", "BTC MVRV Z-Score", "MVRV를 시총 표준편차로 표준화한 지표",
                        "CoinMetrics Community API (미응답)")
    s = [[p[0], r(p[1], 3)] for p in pts]
    cur = s[-1][1]
    return {
        "id": 14, "key": "mvrv_z", "title": "BTC MVRV Z-Score",
        "desc": "MVRV를 시가총액 표준편차로 나눈 값. 7 이상 극단 과열, 0 이하 바닥권",
        "status": "direct", "source": source,
        "as_of": ms_to_day(s[-1][0]),
        "badge": {"label": "Z-Score", "value": r(cur, 2), "unit": "",
                  "hint": "과열" if cur >= 7 else "바닥권" if cur <= 0 else "중립"},
        "stats": [{"label": f"{ms_to_day(s[0][0])[:4]}년 이후 최고", "value": f"{max(p[1] for p in s):.2f}"},
                  {"label": f"{ms_to_day(s[0][0])[:4]}년 이후 최저", "value": f"{min(p[1] for p in s):.2f}"}],
        "chart": {"unit": "", "log": False, "line": [{"name": "MVRV Z", "data": s, "color": "#ec407a", "fill": True}],
                  "refs": [{"y": 0, "label": "0"}, {"y": 7, "label": "7"}]},
        "note": "σ는 2010-07-18부터 전체 시총 이력의 모집단 표준편차(누적), 차트는 2015년 이후만 표시합니다.",
    }


def ind_realized(ctx):
    pts, source = _onchain(ctx, "realized")
    if not pts:
        return _missing(15, "realized", "BTC 실현가격", "온체인 실현가격과 시장가격 비교",
                        "CoinMetrics Community API (미응답)")
    dm = {ms_to_day(p[0]): p[1] for p in pts}
    close = {k: v for k, v in ctx["close_daily"].items() if k >= min(dm)}
    s = []
    for d in sorted(dm):
        px = close.get(d)
        s.append([day_ms(d), r(dm[d], 0), r(px, 0) if px else None])
    cur = s[-1]
    ratio = (cur[2] / cur[1] - 1) * 100 if cur[2] else None
    return {
        "id": 15, "key": "realized", "title": "BTC 실현가격 (Realized Price)",
        "desc": "전체 보유자의 평균 취득원가. 시장가가 실현가격 아래면 대부분 손실 구간",
        "status": "direct", "source": source,
        "as_of": ms_to_day(cur[0]),
        "badge": {"label": "시장가 / 실현가격", "value": r(ratio, 1), "unit": "%",
                  "hint": "시장가가 실현가격 위" if (ratio or 0) > 0 else "시장가가 실현가격 아래"},
        "stats": [{"label": "실현가격", "value": f"${cur[1]:,.0f}"},
                  {"label": "시장가", "value": f"${cur[2]:,.0f}" if cur[2] else "-"}],
        "chart": {"unit": "USD", "log": True,
                  "line": [{"name": "실현가격", "data": [[p[0], p[1]] for p in s], "color": "#42a5f5"},
                           {"name": "시장가", "data": [[p[0], p[2]] for p in s], "color": "#f7931a"}]},
        "note": "",
    }


def ind_addr_loss(ctx):
    pts, src, meta = _bgeo_pts(ctx, "utxoloss")
    if not pts:
        return _missing(16, "addr_loss", "BTC 손실 주소 (대체: 손실 UTXO 비율)",
                        "손실 상태인 UTXO 비율 (%)", "BGeometrics bitcoin-data.com")
    s = [[p[0], r(p[1], 3)] for p in pts if p[1] is not None and 0 <= p[1] <= 100]
    if not s:
        return _missing(16, "addr_loss", "BTC 손실 주소 (대체: 손실 UTXO 비율)",
                        "손실 상태인 UTXO 비율 (%)", "BGeometrics bitcoin-data.com")
    cur = s[-1][1]
    return {
        "id": 16, "key": "addr_loss", "title": "BTC 손실 주소 (손실 UTXO 비율)",
        "desc": "손실 상태 UTXO 비율(%). 전체 주소 기준 지표의 공개 대체값",
        "status": "proxy",
        "source": "BGeometrics utxos-in-loss-pct (주소 대신 UTXO 기준)",
        "as_of": ms_to_day(s[-1][0]),
        "badge": {"label": "손실 UTXO", "value": r(cur, 2), "unit": "%", "hint": "높을수록 항복 구간"},
        "stats": [{"label": "4년 최고", "value": f"{max(p[1] for p in s):.1f}%"},
                  {"label": "4년 최저", "value": f"{min(p[1] for p in s):.1f}%"}],
        "chart": {"unit": "%", "log": False, "line": [{"name": "손실 UTXO 비율", "data": s, "color": "#ef5350", "fill": True}],
                  "refs": []},
        "note": "무료 공개 소스에 '주소(Addresses) in Loss' 원자료가 없어 UTXO 기준 비율로 대체했습니다. "
                "방향성은 동일하지만 절대 수준은 다릅니다.",
    }


def ind_supply_pl(ctx):
    prof, _, _ = _bgeo_pts(ctx, "sprofit")
    loss, _, _ = _bgeo_pts(ctx, "sloss")
    if not prof or not loss:
        return _missing(17, "supply_pl", "BTC 공급 대비 이익/손실 (%)",
                        "공급 중 이익 구간 비율", "BGeometrics bitcoin-data.com")
    pm = {p[0]: p[1] for p in prof}
    lm = {p[0]: p[1] for p in loss}
    s = []
    for t in sorted(set(pm) & set(lm)):
        tot = pm[t] + lm[t]
        if tot <= 0:
            continue
        s.append([t, r(pm[t] / tot * 100, 2)])
    if not s:
        return _missing(17, "supply_pl", "BTC 공급 대비 이익/손실 (%)",
                        "공급 중 이익 구간 비율", "BGeometrics bitcoin-data.com")
    cur = s[-1][1]
    return {
        "id": 17, "key": "supply_pl", "title": "BTC 공급 대비 이익/손실 (%)",
        "desc": "유통 공급 중 이익 상태로 평가되는 비율(%). 나머지는 손실 구간",
        "status": "direct",
        "source": "BGeometrics supply-profit · supply-loss (BTC 수량을 합계로 나눠 % 산출)",
        "as_of": ms_to_day(s[-1][0]),
        "badge": {"label": "이익 구간", "value": r(cur, 2), "unit": "%",
                  "hint": f"손실 {100 - cur:.1f}%" if cur is not None else ""},
        "stats": [{"label": "이익 %", "value": f"{cur:.1f}%"},
                  {"label": "손실 %", "value": f"{100 - cur:.1f}%"},
                  {"label": "구간 최고", "value": f"{max(p[1] for p in s):.1f}%"}],
        "chart": {"unit": "%", "log": False,
                  "line": [{"name": "이익 공급 비율", "data": s, "color": "#26a69a", "fill": True}],
                  "refs": [{"y": 50, "label": "50%"}]},
        "note": "BGeometrics의 profit-loss 필드는 단위가 일정하지 않아, 이익·손실 공급 BTC 수량을 직접 나눠 계산했습니다.",
    }


def ind_nupl(ctx):
    pts, source = _onchain(ctx, "nupl")
    if not pts:
        return _missing(18, "nupl", "BTC NUPL", "순미실현손익 / 시가총액", "CoinMetrics Community API (미응답)")
    s = [[p[0], r(p[1], 4)] for p in pts]
    cur = s[-1][1]
    zone = ("항복" if cur < 0 else "희망" if cur < 0.25 else "낙관" if cur < 0.5 else
            "믿음" if cur < 0.75 else "탐욕")
    return {
        "id": 18, "key": "nupl", "title": "BTC NUPL (순미실현손익)",
        "desc": "순미실현손익 ÷ 시가총액. 0 아래 항복, 0.75 위 탐욕",
        "status": "direct", "source": source,
        "as_of": ms_to_day(s[-1][0]),
        "badge": {"label": f"NUPL · {zone}", "value": r(cur, 3), "unit": "", "hint": ""},
        "stats": [{"label": "구간", "value": zone},
                  {"label": f"{ms_to_day(s[0][0])[:4]}년 이후 최고", "value": f"{max(p[1] for p in s):.3f}"}],
        "chart": {"unit": "", "log": False, "line": [{"name": "NUPL", "data": s, "color": "#ffca28", "fill": True}],
                  "refs": [{"y": 0, "label": "0"}, {"y": 0.75, "label": "0.75"}]},
        "note": "",
    }


def ind_hodl(ctx):
    raw, src = ctx.get("bgeo_hodl", (None, "fail"))
    if not raw:
        return _missing(19, "hodl", "BTC HODL Waves (1주~1개월)", "UTXO 나이 밴드별 공급 비중",
                        "BGeometrics bitcoin-data.com")
    rows = to_json(raw)
    if not rows:
        return _missing(19, "hodl", "BTC HODL Waves (1주~1개월)", "UTXO 나이 밴드별 공급 비중",
                        "BGeometrics bitcoin-data.com")
    age_keys = [k for k in rows[-1] if k.startswith("age_")]
    target = None
    for k in age_keys:
        kl = k.lower()
        if "1w" in kl and ("1m" in kl or "4w" in kl):
            target = k
            break
    if target is None:
        target = "age_1w_1m" if "age_1w_1m" in age_keys else (age_keys[0] if age_keys else None)
    s = []
    for row in rows:
        try:
            ts = int(float(row.get("unixTs")))
        except (TypeError, ValueError):
            continue
        tot = 0.0
        for k in age_keys:
            try:
                tot += float(row[k])
            except (TypeError, ValueError):
                pass
        if tot <= 0:
            continue
        try:
            band = float(row[target])
        except (TypeError, ValueError):
            continue
        s.append([ts * 1000, round(band / tot * 100, 3)])
    s.sort(key=lambda x: x[0])
    if not s:
        return _missing(19, "hodl", "BTC HODL Waves (1주~1개월)", "UTXO 나이 밴드별 공급 비중",
                        "BGeometrics bitcoin-data.com")
    cur = s[-1][1]
    label = "1주~1개월"
    return {
        "id": 19, "key": "hodl", "title": "BTC HODL Waves (1주~1개월)",
        "desc": "UTXO 보유 기간 1주~1개월 밴드가 전체 공급에서 차지하는 비중(%). 단기 보유 물량의 비중",
        "status": "direct",
        "source": f"BGeometrics hodl-waves-supply ({target}) → 전체 나이밴드 합계로 나눠 % 산출",
        "as_of": ms_to_day(s[-1][0]),
        "badge": {"label": f"{label} 비중", "value": r(cur, 2), "unit": "%", "hint": "단기 보유 물량"},
        "stats": [{"label": "밴드", "value": target},
                  {"label": "구간 최고", "value": f"{max(p[1] for p in s):.2f}%"},
                  {"label": "구간 최저", "value": f"{min(p[1] for p in s):.2f}%"}],
        "chart": {"unit": "%", "log": False,
                  "line": [{"name": "1주~1개월 비중", "data": s, "color": "#29b6f6", "fill": True}],
                  "refs": []},
        "note": "BGeometrics 원본은 밴드별 BTC 수량이며, 여기서는 밴드 합계 대비 비율(%)로 환산했습니다(최근 4년).",
    }


def ind_etf(ctx):
    rows = ctx["etf"]
    if not rows:
        return _missing(20, "etf", "BTC 현물 ETF 순유입", "미국 현물 ETF 일별 순유입 합계", "Farside Investors")
    s = []
    cum = 0.0
    for row in rows:
        cum += row["flow"]
        s.append([row["t"], r(row["flow"] / 1e6, 1), r(cum / 1e6, 1)])
    last = s[-1]
    d7 = sum(p[1] for p in s[-5:]) if len(s) >= 5 else sum(p[1] for p in s)
    d30 = sum(p[1] for p in s[-23:])
    return {
        "id": 20, "key": "etf", "title": "BTC 현물 ETF 순유입",
        "desc": "미국 현물 ETF 전체 일별 순유입(백만 달러)과 누적 순유입",
        "status": "direct", "source": "Farside Investors (farside.co.uk/bitcoin-etf-flow-all-data)",
        "as_of": ms_to_day(last[0]),
        "badge": {"label": "최근 5거래일", "value": r(d7, 1), "unit": "M$",
                  "hint": "순유입" if d7 >= 0 else "순유출"},
        "stats": [{"label": "최근 23거래일", "value": f"{d30:,.1f}M$"},
                  {"label": "누적 순유입", "value": f"{cum/1e6:,.0f}M$"},
                  {"label": "당일", "value": f"{last[1]:,.1f}M$"}],
        "chart": {"unit": "M$", "log": False,
                  "line": [{"name": "일별 순유입", "data": [[p[0], p[1]] for p in s], "type": "bar",
                            "color": "#26a69a", "width": 1}],
                  "line2": [{"name": "누적 순유입", "data": [[p[0], p[2]] for p in s], "color": "#f7931a",
                             "fill": True}],
                  "zero": True},
        "note": "Farside 표는 백만 달러 단위이며, 미집계일('-')은 제외했습니다.",
    }


def ind_whale(ctx):
    recs = sorted(ctx["whale"], key=lambda x: x["d"])
    if not recs:
        return _missing(21, "whale", "고래 현물 CVD ($1M~$10M)",
                        "바이낸스 BTCUSDT 체결 중 100만~1000만 달러 체결의 순매수 누적",
                        "Binance Data Vision aggTrades")
    s = []
    cum = 0.0
    for rec in recs:
        net = rec["buy"] - rec["sell"]
        cum += net
        s.append([day_ms(rec["d"]), r(net / 1e6, 2), r(cum / 1e6, 1), rec["n_big"]])
    cur = s[-1]
    n_days = len(s)
    d7 = sum(p[1] for p in s[-7:])
    return {
        "id": 21, "key": "whale", "title": "고래 현물 CVD ($1M~$10M)",
        "desc": "바이낸스 BTCUSDT aggTrades 중 체결금액 100만~1000만 달러 구간의 일별 순매수(테이커 매수−매도)와 누적 CVD",
        "status": "partial",
        "source": f"Binance Data Vision aggTrades 일별 원본 (수집 {n_days}일: {ms_to_day(s[0][0])} ~ {ms_to_day(cur[0])})",
        "as_of": ms_to_day(cur[0]),
        "badge": {"label": f"최근 7일 순매수", "value": r(d7, 1), "unit": "M$",
                  "hint": "고래 순매수" if d7 >= 0 else "고래 순매도"},
        "stats": [{"label": "누적 CVD", "value": f"{cur[2]:,.1f}M$"},
                  {"label": "당일 순매수", "value": f"{cur[1]:,.1f}M$"},
                  {"label": "당일 대형 체결", "value": f"{int(cur[3]):,}건"}],
        "chart": {"unit": "M$", "log": False,
                  "line": [{"name": "일별 순매수", "data": [[p[0], p[1]] for p in s], "type": "bar",
                            "color": "#42a5f5", "width": 1}],
                  "line2": [{"name": "누적 CVD", "data": [[p[0], p[2]] for p in s], "color": "#ffca28",
                             "fill": True}],
                  "zero": True},
        "note": "체결 1건이 100만~1000만 달러인 주문만 집계했습니다(Binance 정의 기준, '고래' 기준에 따라 값이 달라짐). "
                f"전체 기간(2021-01~)은 원본 데이터가 수십 GB라 기본 {n_days}일 구간만 수집하며, "
                "`--whale-days` 로 늘릴 수 있습니다(캐시 누적).",
    }


def ind_macro(ctx):
    # BTC 월말 종가
    btc = [[x["t"], r(x["c"], 0)] for x in ctx["monthly"] if ms_to_day(x["t"]) >= "2015-01-01"]
    # S&P 500 월말
    spx = ctx["sp500"]
    spx_m = {}
    for p in spx:
        d = ms_to_day(p["t"])
        spx_m[d[:7]] = {"t": day_ms(d[:7] + "-01"), "c": p["c"]}
    spx_pts = [[v["t"], r(v["c"], 1)] for k, v in sorted(spx_m.items())]
    cpi = [[p["t"], r(p["v"], 2)] for p in ctx["cpi"]]
    ff = [[p["t"], p["hi"]] for p in ctx["effr"] if p["hi"] is not None]
    cur_spx = spx_pts[-1][1] if spx_pts else None
    cur_cpi = cpi[-1][1] if cpi else None
    cur_ff = ff[-1][1] if ff else None
    return {
        "id": 22, "key": "macro", "title": "미국 매크로 (BTC·S&P500·CPI·기준금리)",
        "desc": "BTC 월말 종가, S&P 500, CPI 전년동월비, 연준 기준금리 상단",
        "status": "direct",
        "source": f"BTC: Binance / S&P500: {ctx.get('sp500_src')} / CPI: BLS / 금리: NY Fed EFFR",
        "as_of": now_kst_str(),
        "badge": {"label": "CPI YoY", "value": cur_cpi, "unit": "%", "hint": f"기준금리 상단 {cur_ff}%" if cur_ff else ""},
        "stats": [{"label": "S&P500 (SPY 기준)", "value": f"{cur_spx:,.2f}" if cur_spx else "-",
                   "sub": ctx.get("sp500_src", "")},
                  {"label": "기준금리 상단", "value": f"{cur_ff}%" if cur_ff else "-",
                   "sub": ff[-1][0] and ms_to_day(ff[-1][0])},
                  {"label": "CPI YoY", "value": f"{cur_cpi}%" if cur_cpi else "-",
                   "sub": cpi[-1][0] and ms_to_day(cpi[-1][0])[:7]}],
        "chart": {"unit": "", "charts": [
            {"title": "BTC 월말 종가 (USD)", "log": True, "line": [{"name": "BTC", "data": btc, "color": "#f7931a"}]},
            {"title": f"S&P 500 ({ctx.get('sp500_src')})", "log": False, "line": [{"name": "S&P500", "data": spx_pts, "color": "#42a5f5"}]},
            {"title": "CPI 전년동월비 (%)", "log": False, "line": [{"name": "CPI YoY", "data": cpi, "color": "#ef5350"}],
             "refs": [{"y": 2, "label": "2% 목표"}]},
            {"title": "연준 기준금리 상단 (%)", "log": False, "line": [{"name": "기준금리", "data": ff, "color": "#26a69a", "step": True}]},
        ]},
        "note": "FRED는 이 환경에서 접속이 차단되어 CPI는 BLS, 금리는 NY Fed, S&P500은 Nasdaq(SPY) 자료를 사용했습니다. "
                "SPY는 S&P500 지수의 1/10 수준 ETF 가격입니다.",
    }


def _value_days_ago(s, days):
    """s: [[t, v], ...] 오름차순. days일 전(그 이전 마지막 거래일) 값."""
    if not s:
        return None
    target = s[-1][0] - days * DAY_MS
    prev = None
    for p in s:
        if p[0] <= target:
            prev = p
        else:
            break
    return prev


def ind_us10y(ctx):
    rows = ctx.get("us10y") or []
    if not rows:
        return _missing(23, "us10y", "미국 10년물 국채금리",
                        "미국 재무부 일별 국채 수익률 곡선의 10년물 수익률(%)",
                        "US Treasury Daily Treasury Par Yield Curve")
    s = [[p["t"], r(p["v"], 3)] for p in rows]
    cur = s[-1]
    prev = s[-2] if len(s) > 1 else None
    bp = r((cur[1] - prev[1]) * 100, 1) if prev else None
    m1 = _value_days_ago(s, 30)
    y1 = _value_days_ago(s, 365)
    avg_all = r(sum(p[1] for p in s) / len(s), 2)
    ymax = max(s, key=lambda p: p[1])
    stats = [
        {"label": "전일 대비", "value": (f"{bp:+.1f}bp" if bp is not None else "-"),
         "sub": ms_to_day(prev[0]) if prev else ""},
        {"label": "한 달 전", "value": f"{m1[1]:.2f}%" if m1 else "-",
         "sub": ms_to_day(m1[0]) if m1 else ""},
        {"label": "1년 전", "value": f"{y1[1]:.2f}%" if y1 else "-",
         "sub": ms_to_day(y1[0]) if y1 else ""},
        {"label": "수집기간 최고", "value": f"{ymax[1]:.2f}%", "sub": ms_to_day(ymax[0])},
    ]
    return {
        "id": 23, "key": "us10y", "title": "미국 10년물 국채금리",
        "desc": "미국 재무부가 매 영업일 고시하는 10년물 국채 수익률(par yield). 위험자산 할인율과 유동성 환경의 기준",
        "status": "direct",
        "source": "US Treasury — Daily Treasury Par Yield Curve Rates (home.treasury.gov, 연도별 CSV 원문)",
        "as_of": ms_to_day(cur[0]),
        "badge": {"label": "미국 10년물", "value": r(cur[1], 2), "unit": "%",
                  "hint": (f"전일 대비 {bp:+.1f}bp" if bp is not None else "전일 값 없음")},
        "stats": stats,
        "chart": {"unit": "%", "log": False,
                  "line": [{"name": "미국 10년물", "data": s, "color": "#ffca28"}],
                  "refs": [{"y": 4.0, "label": "4.0%"}],
                  "zero": False},
        "note": "재무부 고시치(par yield)를 그대로 씩니다. 주말·공휴일 고시는 없고, "
                f"수집 구간은 1990-01-02~{ms_to_day(cur[0])}({len(s):,}영업일)입니다. "
                "전일 대비(bp)는 직전 영업일과의 차이입니다.",
    }


def _asset_price_ind(cfg, d):
    """CNBC 일별 종가 시계열을 카드 구조로 변환 (달러인덱스·금 공통)."""
    rows = (d or {}).get("rows") or []
    if not rows:
        return _missing(cfg["id"], cfg["key"], cfg["title"], cfg["desc"], cfg["source"])
    nd = cfg.get("decimals", 2)
    s = [[p["t"], r(p["c"], nd)] for p in rows]
    cur = s[-1]
    prev = s[-2] if len(s) > 1 else None
    chg = r(cur[1] - prev[1], nd) if prev else None
    pct = r((cur[1] / prev[1] - 1) * 100, 2) if prev and prev[1] else None
    m1 = _value_days_ago(s, 30)
    y1 = _value_days_ago(s, 365)
    win = [p for p in s if p[0] >= cur[0] - 365 * DAY_MS]
    hi = max(win, key=lambda p: p[1]) if win else None
    lo = min(win, key=lambda p: p[1]) if win else None
    bounds = (d or {}).get("bounds") or {}
    gran = []
    for rng, label in (("6M", "일별"), ("10Y", "주별"), ("ALL", "분기")):
        if rng in bounds:
            gran.append(f"{label} {bounds[rng][0]}~{bounds[rng][1]}")
    vfmt = "{:,." + str(nd) + "f}"
    chg_s = f"{chg:+,.{nd}f}" if chg is not None else "-"
    stats = [
        {"label": "전일 대비",
         "value": chg_s,
         "sub": (f"{pct:+.2f}% · {ms_to_day(prev[0])}" if pct is not None else "")},
        {"label": "한 달 전", "value": vfmt.format(m1[1]) if m1 else "-",
         "sub": ms_to_day(m1[0]) if m1 else ""},
        {"label": "1년 전", "value": vfmt.format(y1[1]) if y1 else "-",
         "sub": ms_to_day(y1[0]) if y1 else ""},
        {"label": "52주 최고 / 최저",
         "value": (f"{vfmt.format(hi[1])} / {vfmt.format(lo[1])}" if hi and lo else "-"),
         "sub": (f"{ms_to_day(hi[0])} / {ms_to_day(lo[0])}" if hi and lo else "")},
    ]
    return {
        "id": cfg["id"], "key": cfg["key"], "title": cfg["title"], "desc": cfg["desc"],
        "status": "direct", "source": cfg["source"], "as_of": ms_to_day(cur[0]),
        "badge": {"label": cfg["badge"], "value": r(cur[1], nd), "unit": cfg.get("unit", ""),
                  "hint": (f"전일 대비 {chg_s} ({pct:+.2f}%)"
                           if chg is not None else "전일 값 없음")},
        "stats": stats,
        "chart": {"unit": cfg.get("unit", ""), "log": False,
                  "line": [{"name": cfg["badge"], "data": s, "color": cfg["color"]}],
                  "refs": [], "zero": False},
        "note": cfg["note"].format(gran=(" / ".join(gran)) or "-"),
    }


def ind_dxy(ctx):
    return _asset_price_ind({
        "id": 24, "key": "dxy", "title": "달러인덱스 (DXY)", "badge": "달러인덱스",
        "desc": "유로·엔·파운드 등 6개 통화 대비 달러 가치(ICE U.S. Dollar Index). 달러 강세는 위험자산에 역풍",
        "source": "CNBC Chart API — .DXY (ICE U.S. Dollar Index, NYB 거래소 고시)",
        "color": "#7e57c2", "decimals": 2, "unit": "",
        "note": "ICE 가 산출하는 달러인덱스(DXY) 현물지수 값입니다(무역가중 달러지수 DTWEXBGS 와는 다릅니다). "
                "CNBC 차트 API 가 구간별로 해상도를 고정해 주기 때문에 {gran} 구간을 이어 붙였습니다 — "
                "최근 3년은 일별, 그 이전은 주별, 1980~2011년은 분기입니다. "
                "값 자체는 원지수 고시치이고, 스무딩·보간은 하지 않았습니다.",
    }, ctx.get("dxy") or {})


def ind_gold(ctx):
    return _asset_price_ind({
        "id": 25, "key": "gold", "title": "금 (XAU/USD 현물)", "badge": "금 XAU/USD",
        "desc": "온스당 금 현물가(달러). 실질금리·달러와 반대로 움직이며 위험·인플레 헤지 수요를 보여줍니다",
        "source": "CNBC Chart API — XAU= (Gold / US Dollar Spot)",
        "color": "#ffd54f", "decimals": 2, "unit": "",
        "note": "ICE·LBMA 계열 금 현물(XAU/USD) 고시치를 쓰며, COMEX 금 선물(@GC.1)과는 콘탱고·롤 때문에 값이 조금 다릅니다. "
                "CNBC 차트 API 가 구간별로 해상도를 고정해 주기 때문에 {gran} 구간을 이어 붙였습니다 — "
                "최근 3년은 일별, 그 이전은 주별, 1999-10~2011년은 분기입니다.",
    }, ctx.get("gold") or {})


def ind_tv_bitstamp(ctx):
    """TradingView 레이아웃 dW69uYea(BITSTAMP:BTCUSD 1일봉) 재현용 카드.

    지표는 화면에서 직접 확인한 세 가지다.
      · EMA(8, close)                — 일봉 종가 지수이동평균
      · Bull Market Support Band · W — 주봉 20SMA·21EMA(직전 완료 주 기준) 밴드
      · Volume(BTC) + Volume MA(20)  — 거래량과 20일 평균
    밴드를 만들 때 이번 주(미완성) 봉을 빼야 TradingView 표시값과 같아진다.
    """
    rows = ctx.get("bitstamp") or []
    if len(rows) < 40:
        return _missing(26, "tv_bitstamp", "BTC 일봉 (Bitstamp BTCUSD)",
                        "비트스탬프 BTC/USD일봉·EMA8·주봉 Bull Market Support Band·거래량",
                        "Bitstamp 공개 OHLC API")
    candles = [[p["t"], r(p["o"], 2), r(p["h"], 2), r(p["l"], 2), r(p["c"], 2), r(p["v"], 2)]
               for p in rows]
    tf_meta = {}
    candles_tf = {}
    for tf in ("1m", "15m", "1h", "4h"):
        info = (ctx.get("tf") or {}).get(tf) or {}
        rows_tf = info.get("rows") or []
        candles_tf[tf] = [[p["t"], r(p["o"], 2), r(p["h"], 2), r(p["l"], 2), r(p["c"], 2), r(p["v"], 2)]
                          for p in rows_tf]
        src_tf = info.get("src") or ""
        tf_meta[tf] = {"src": src_tf,
                       "src_label": {"bitstamp": "Bitstamp BTC/USD", "okx": "OKX BTC/USDT"}.get(src_tf, ""),
                       "as_of_kst": (ms_to_kst(candles_tf[tf][-1][0]) if candles_tf[tf] else ""),
                       "step_min": TF_STEPS[tf] // 60}
    wk_rows = weekly_from_daily(rows)
    weeklies = [[p["t"], r(p["o"], 2), r(p["h"], 2), r(p["l"], 2), r(p["c"], 2), r(p["v"], 2)]
                for p in wk_rows]
    closes = [p["c"] for p in rows]
    vols = [p["v"] for p in rows]

    e8 = ema(closes, 8)
    vma = sma(vols, 20)

    # 주봉 종가(월요일 시작, 그 주 마지막 종가) → 직전 완료 주까지만 밴드에 사용
    weeks = {}
    for p in rows:
        d = dt.datetime.fromtimestamp(p["t"] / 1000, dt.timezone.utc).date()
        monday = d - dt.timedelta(days=d.weekday())
        weeks[monday.isoformat()] = p["c"]
    wkeys = sorted(weeks)
    wc = [weeks[k] for k in wkeys]
    this_week = (dt.datetime.fromtimestamp(rows[-1]["t"] / 1000, dt.timezone.utc).date()
                 - dt.timedelta(days=dt.datetime.fromtimestamp(rows[-1]["t"] / 1000,
                                                               dt.timezone.utc).weekday())).isoformat()
    if wkeys and wkeys[-1] == this_week:
        wc_done = wc[:-1]
    else:
        wc_done = wc
    w_sma20 = sma(wc_done, 20)
    w_ema21 = ema(wc_done, 21)
    band_hi = w_sma20[-1] if w_sma20 else None
    band_lo = w_ema21[-1] if w_ema21 else None

    last = candles[-1]
    prev = candles[-2] if len(candles) > 1 else None
    chg = r(last[4] - prev[4], 2) if prev else None
    pct = r((last[4] / prev[4] - 1) * 100, 2) if prev and prev[4] else None
    e8_last = e8[-1]
    pos = None
    if band_hi and band_lo:
        if last[4] > band_hi:
            pos = "밴드 위"
        elif last[4] < band_lo:
            pos = "밴드 아래"
        else:
            pos = "밴드 안"

    def money(v):
        return f"${v:,.0f}" if v is not None else "-"

    stats = [
        {"label": "시가 / 종가", "value": f"{money(last[1])} → {money(last[4])}",
         "sub": ms_to_day(last[0])},
        {"label": "당일 고가 / 저가", "value": f"{money(last[2])} / {money(last[3])}",
         "sub": "UTC 일봉"},
        {"label": "EMA 8", "value": money(e8_last),
         "sub": (f"현재가 대비 {(last[4] / e8_last - 1) * 100:+.2f}%" if e8_last else "")},
        {"label": "BMSB 상단 / 하단",
         "value": (f"{money(band_hi)} / {money(band_lo)}" if band_hi and band_lo else "-"),
         "sub": (f"주봉 20SMA / 21EMA · 현재 {pos}" if pos else "주봉 20SMA / 21EMA")},
        {"label": "거래량 (BTC)", "value": f"{last[5]:,.0f}",
         "sub": (f"20일 평균 {vma[-1]:,.0f}" if vma and vma[-1] else "")},
    ]
    return {
        "id": 26, "key": "tv_bitstamp", "num": "TOP",
        "title": "BTC · Bitstamp BTC/USD",
        "desc": "TradingView 위젯(BITSTAMP:BTCUSD) 실시간 차트 — 위 컨트롤 아래줄 '봉 단위 (BTC 대표)' 7종(1분봉·15분봉·1시간봉·4시간봉·1일봉·주봉·달봉)으로 위젯 interval 을 바꾸고, 아래에 Bitstamp 체결 스트림 실시간 캔들 + 고저점 캘아웃",
        "status": "direct",
        "source": "TradingView Advanced Chart 위젯(BITSTAMP:BTCUSD) + Bitstamp 공개 OHLC API (api/v2/ohlc/btcusd, 일봉 UTC) + Bitstamp 체결 스트림(WebSocket)",
        "as_of": ms_to_day(last[0]),
        "badge": {"label": "BTC/USD · Bitstamp", "value": last[4], "unit": "",
                  "hint": (f"전일 대비 {chg:+,.2f} ({pct:+.2f}%)" if chg is not None else "전일 값 없음")},
        "stats": stats,
        "chart": {"type": "tv", "unit": "USD", "log": False, "candles": candles,
                  "candles_tf": candles_tf, "tf_meta": tf_meta,
                  "weekly": weeklies},
        "note": ("대표 카드는 실제 TradingView Advanced Chart 위젯(BITSTAMP:BTCUSD)을 임베드했고, "
                 "위 컨트롤 아래줄의 '봉 단위 (BTC 대표)' 바(1분봉·15분봉·1시간봉·4시간봉·1일봉·주봉·달봉)가 위젯 interval(1·15·60·240·D·W·M)을 바꿉니다. "
                 f"위젯은 TradingView 자체 실시간 데이터로 움직이고, 그 아래 캔버스는 Bitstamp 1일봉 {len(candles):,}개"
                 f"({ms_to_day(candles[0][0])}~{ms_to_day(last[0])})와 분·시간봉·주봉·달봉을 같은 봉으로 그린 "
                 "우리 계산 차트입니다(EMA(8), 주봉 Bull Market Support Band 20SMA·21EMA, 고저점 캘아웃). "
                 "화면의 분·시간봉은 열 때와 1분마다 브라우저에서 받을 수 있는 거래소(Kraken·Coinbase·OKX)의 같은 주기 봉으로 최신을 맞추고, "
                 "가격·마지막 봉·고저점 %는 Bitstamp 체결 스트림으로 초 단위 갱신됩니다. "
                 "레이아웃에 사용자가 직접 그려 둔 수평선(빨강 $73,794 등)은 지표가 아니라 그림이라 싣지 않았습니다."),
    }


def build_kpi(inds, ctx_price):
    byk = {i["key"]: i for i in inds}

    def g(k):
        return byk.get(k, {})

    kpi = []
    usd = ctx_price.get("usd")
    krw = ctx_price.get("krw")
    kpi.append({"label": "BTC 현재가",
                "value": (f"${usd:,.0f}" if usd else "-"),
                "sub": (f"{krw:,.0f}원 · {ctx_price.get('asof','')}" if krw else ctx_price.get("asof", "")),
                "tone": "neutral"})
    for key, label in [("us10y", "미국 10년물"), ("dxy", "달러인덱스"), ("gold", "금 XAU/USD"),
                       ("etf", "ETF 최근 5거래일"), ("whale", "고래 7일 순매수"),
                       ("mvrv_z", "MVRV Z"), ("nupl", "NUPL"),
                       ("ma200_240", "200주선 대비"), ("hashribbons", "해시리본"),
                       ("kimchi", "김치프리미엄"), ("fng", "공포·탐욕")]:
        ind = g(key)
        b = ind.get("badge", {})
        val = b.get("value")
        unit = b.get("unit") or ""
        if isinstance(val, (int, float)):
            if key in ("kimchi", "ma200_240", "etf", "whale"):
                vs = f"{val:+,.2f}{unit}"
            elif key == "fng":
                vs = f"{val:.0f}"
            elif key == "mvrv_z":
                vs = f"{val:.2f}"
            elif key == "nupl":
                vs = f"{val:.3f}"
            elif key == "us10y":
                vs = f"{val:.2f}%"
            elif key == "dxy":
                vs = f"{val:,.2f}"
            elif key == "gold":
                vs = f"${val:,.0f}"
            else:
                vs = f"{val}{unit}"
        else:
            vs = str(val) if val is not None else "-"
        tone = "neutral"
        if key in ("kimchi", "ma200_240", "etf", "whale") and isinstance(val, (int, float)):
            tone = "up" if val >= 0 else "down"
        kpi.append({"label": label, "value": vs, "sub": b.get("hint", ""), "tone": tone})
    return kpi


SOURCES = [
    {"name": "Bitstamp 공개 OHLC API", "url": "https://www.bitstamp.net/api/v2/ohlc/btcusd/", "role": "BITSTAMP:BTCUSD 일봉(2011-08~)·분/시봉(1분·15분·1시간·4시간, 대표 차트 봉 단위 구간)", "status": "사용"},
    {"name": "Bitstamp WebSocket (live_trades_btcusd)", "url": "wss://ws.bitstamp.net", "role": "BTC/USD 실시간 체결 스트림 — 대표 차트·현재가의 끊김 없는 실시간 갱신", "status": "사용"},
    {"name": "Binance Data Vision (일봉 klines)", "url": "https://data.binance.vision/", "role": "BTC 가격·캔들·고래 CVD", "status": "사용"},
    {"name": "Kraken 공개 OHLC", "url": "https://api.kraken.com/0/public/OHLC", "role": "2013~2017 주봉 OHLC 보강", "status": "사용"},
    {"name": "blockchain.info Charts API", "url": "https://api.blockchain.info/charts/", "role": "2010~2017 종가, 해시레이트", "status": "사용"},
    {"name": "빗썸 공개 API", "url": "https://api.bithumb.com/public/ticker/BTC_KRW", "role": "BTC/KRW 현재가·24h 봉(김치프리미엄 국내가 기준, 일별 + 브라우저 실시간 티커)", "status": "사용"},
    {"name": "바이낸스 Data API", "url": "https://data-api.binance.vision/api/v3/ticker/24hr?symbol=BTCUSDT", "role": "BTC/USDT 현재가·24h 통계·일봉(KST/UTC) — 김치프리미엄 해외가 기준(브라우저 CORS 확인)", "status": "사용"},
    {"name": "Upbit 공개 API", "url": "https://api.upbit.com/", "role": "김치프리미엄 과거 구간(최근 200일 이전) BTC/KRW 일봉 — 빗썸 캔들 200일 한계 보완", "status": "사용"},
    {"name": "OKX 공개 API", "url": "https://www.okx.com/api/v5/market/history-candles", "role": "BTC/USDT (바이낸스 현물 API 지역차단 451 대체) + 실시간 티커(브라우저 CORS 확인)", "status": "사용"},
    {"name": "open.er-api.com / currency-api", "url": "https://open.er-api.com/v6/latest/USD", "role": "브라우저용 USD/KRW 환율(일 1회 고시) — 김치프리미엄 실시간 계산(실패 시 data.json ECB 환율)", "status": "사용"},
    {"name": "Kraken 공개 Ticker", "url": "https://api.kraken.com/0/public/Ticker?pair=XBTUSD", "role": "BTC/USD 실시간 1차 백업(브라우저 CORS 확인)", "status": "사용"},
    {"name": "Coinbase Spot API", "url": "https://api.coinbase.com/v2/prices/BTC-USD/spot", "role": "BTC/USD 실시간 2차 백업(브라우저 CORS 확인)", "status": "사용"},
    {"name": "Frankfurter (ECB)", "url": "https://api.frankfurter.app/", "role": "USD/KRW 일별 환율", "status": "사용"},
    {"name": "alternative.me", "url": "https://api.alternative.me/fng/", "role": "공포·탐욕 지수", "status": "사용"},
    {"name": "BGeometrics bitcoin-data.com", "url": "https://bitcoin-data.com/", "role": "공급·HODL Waves·UTXO 손실·이익/손실 공급 (MVRV 계열은 폴백)", "status": "사용(10회/시간·15회/일)"},
    {"name": "Farside Investors", "url": "https://farside.co.uk/bitcoin-etf-flow-all-data/", "role": "현물 ETF 순유입", "status": "사용"},
    {"name": "Nasdaq API (SPY)", "url": "https://api.nasdaq.com/", "role": "S&P500 대체(ETF)", "status": "사용"},
    {"name": "Yahoo Finance (^GSPC)", "url": "https://query1.finance.yahoo.com/", "role": "S&P500 원지수", "status": "HTTP 429 → Nasdaq SPY 대체"},
    {"name": "BLS API", "url": "https://api.bls.gov/", "role": "미국 CPI", "status": "사용"},
    {"name": "NY Fed Markets API", "url": "https://markets.newyorkfed.org/", "role": "EFFR·기준금리", "status": "사용"},
    {"name": "US Treasury — Daily Treasury Par Yield Curve", "url": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve", "role": "미국 10년물 국채금리(연도별 CSV)", "status": "사용"},
    {"name": "CNBC Chart API (.DXY)", "url": "https://ts-api.cnbc.com/harmony/app/charts/6M.json?symbol=.DXY&interval=1D", "role": "달러인덱스(ICE U.S. Dollar Index)", "status": "사용"},
    {"name": "CNBC Chart API (XAU=)", "url": "https://ts-api.cnbc.com/harmony/app/charts/6M.json?symbol=XAU%3D&interval=1D", "role": "금 현물 XAU/USD", "status": "사용"},
    {"name": "Stooq (dx.f)", "url": "https://stooq.com/q/d/l/?s=dx.f&i=d", "role": "달러선물", "status": "JS 챌린지(브라우저 검증) 필요 → 미사용"},
    {"name": "Yahoo Finance (DX-Y.NYB)", "url": "https://query2.finance.yahoo.com/", "role": "달러인덱스", "status": "HTTP 429 → CNBC 대체"},
    {"name": "WSJ / Nasdaq (DXY)", "url": "https://www.wsj.com/market-data/quotes/index/DXY", "role": "달러인덱스", "status": "WSJ 401(DataDome) · Nasdaq 심볼 없음 → 미사용"},
    {"name": "FRED", "url": "https://fred.stlouisfed.org/", "role": "거시 지표", "status": "접속 차단(타임아웃) → 대체 소스 사용"},
    {"name": "Binance 현물 REST API", "url": "https://api.binance.com/", "role": "BTCUSDT 시세", "status": "지역차단(HTTP 451) → OKX·Binance Data Vision 대체"},
    {"name": "CoinMetrics Community API", "url": "https://community-api.coinmetrics.io/", "role": "MVRV·MVRV Z-Score·실현가격·NUPL 주 소스 (CapMVRVCur·CapMrktCurUSD·PriceUSD, 무키)", "status": "사용"},
    {"name": "CoinGecko API", "url": "https://api.coingecko.com/", "role": "가격", "status": "키 요구(401) → 미사용"},
]


# 카드별 가이드 — 무슨 지표·언제 보나·고점/저점 영역.
# index.html 의 GUIDES 와 같은 내용을 data.json 에도 실어, 매일 06:25 자동 갱신이
# 설명·기준선을 덮어쓰지 않게 한다(프론트는 ind.guide 가 없을 때만 자체 사전을 쓴다).
GUIDE = {
    "kimchi": {"use": "국내 수급이 해외보다 과열인지(프리미엄), 투매인지(역프)를 볼 때.",
               "hot": "+5~8% 이상 — 국내 과열, 단기 고점이 자주 나온 구간",
               "cold": "0% 이하(역프) — 한국 투매·바닥권 신호", "zone": {"hot": 5, "cold": 0}},
    "halfyear": {"use": "반기 단위 큰 흐름과 연속 상승/하락 횟수로 사이클 위치를 볼 때.",
                 "hot": "반기 수익률 +80% 이상 · 3반기 연속 상승",
                 "cold": "반기 -25% 이하 · 연속 하락", "zone": {"hot": 80, "cold": -25}},
    "monthly_rsi": {"use": "월봉 RSI로 과매수·과매도를 판단할 때. 사이클 고점·저점 판별에 가장 기본.",
                    "hot": "RSI 70~85+ (과매수)", "cold": "RSI 35 이하 (과매도·바닥권)",
                    "zone": {"hot": 70, "cold": 35}},
    "fng": {"use": "군중 심리가 극단으로 쏠렸는지 역발상으로 볼 때.",
            "hot": "75~90+ (탐욕·극단 탐욕)", "cold": "20 이하 (공포·극단 공포)",
            "zone": {"hot": 75, "cold": 20}},
    "monthly_bb": {"use": "월봉 종가가 통계적 상·하단(±2σ)을 벗어났는지 볼 때.",
                   "hot": "상단(+2σ) 터치·돌파", "cold": "하단(-2σ) 근접·이탈(상단 대비 -45% 이하)",
                   "zone": {"hot": 0, "cold": -45}},
    "cycles": {"use": "역대 사이클의 저점→고점 기간·상승률과 이번 고점 대비 낙폭을 볼 때.",
               "hot": "이번 고점 대비 -8% 이내 (신고가권)", "cold": "고점 대비 -70~-85% (역대 저점 낙폭)",
               "zone": {"hot": -8, "cold": -72}},
    "ma25_macd": {"use": "25주선 위/아래와 MACD 방향으로 중기 추세 전환을 볼 때.",
                  "hot": "25주선 +40% 이상 & MACD 고점 후 축소", "cold": "25주선 -20% 이하 & MACD 바닥 반전",
                  "zone": {"hot": 40, "cold": -20}},
    "ma200_240": {"use": "200·240주선(장기 바닥선)과의 거리로 사이클 바닥을 볼 때.",
                  "hot": "200주선 +150% 이상 (과열)", "cold": "200주선 이하(0% 이하) — 역대 바닥권",
                  "zone": {"hot": 150, "cold": 0}},
    "hashribbons": {"use": "채굴자 항복(해시레이트 급감 후 회복) 신호를 볼 때.",
                    "hot": "해시율 신고가 후 상승 둔화 · 채굴자 분산 국면",
                    "cold": "해시리본 BUY(30일<60일 후 회복) = 항복 통과"},
    "rainbow": {"use": "로그 회귀 밴드에서 가격이 어느 밴드(최하단~버블)에 있는지 볼 때.",
                "hot": "과열~버블 밴드 (적정가 +100% 이상)", "cold": "최하단~저평가 밴드 (적정가 -50% 이하)",
                "zone": {"hot": 100, "cold": -50}},
    "monthly_rsi_85": {"use": "월간 RSI 85/45 기준선으로 사이클 고점·저점을 볼 때.",
                       "hot": "RSI 85+ (역대 고점 신호)", "cold": "RSI 45 이하 (사이클 저점권)",
                       "zone": {"hot": 85, "cold": 45}},
    "valuations": {"use": "2026~2027 적정가 밴드 대비 현재가가 어디쯤인지 볼 때.",
                   "hot": "적정가 +100% 이상 (고평가 밴드)", "cold": "적정가 -50% 이하 (극저평가 밴드)",
                   "zone": {"hot": 100, "cold": -50}},
    "mvrv": {"use": "시총이 실현원가 대비 얼마나 부풀었는지. 사이클 고저 판단의 기본 지표.",
             "hot": "MVRV 3.0~3.7+ (과열·분산)", "cold": "MVRV 1.0 이하 (실현가격 아래·바닥)",
             "zone": {"hot": 3.0, "cold": 1.0}},
    "mvrv_z": {"use": "MVRV를 표준편차로 정규화해 과열·침체 강도를 볼 때.",
               "hot": "6.0~7.0+ (역대 고점)", "cold": "0 이하 (바닥권)",
               "zone": {"hot": 6.0, "cold": 0}},
    "realized": {"use": "전체 보유자 평균 취득원가(실현가격) 위/아래로 손익 구간을 볼 때.",
                 "hot": "실현가격 +200% 이상 (3배)", "cold": "실현가격 이하 (0% 이하)",
                 "zone": {"hot": 200, "cold": 0}},
    "addr_loss": {"use": "손실 상태 주소 비율로 투매·항복 정도를 볼 때.",
                  "hot": "0~5% (거의 전원 이익 = 과열)", "cold": "55% 이상 (항복 구간)",
                  "zone": {"hot": 6, "cold": 55, "dir": "lowhot"}},
    "supply_pl": {"use": "이익 구간 공급 비율로 시장 전체의 평가손익 상태를 볼 때.",
                  "hot": "이익 공급 90% 이상", "cold": "이익 공급 50% 이하 (손실 우위)",
                  "zone": {"hot": 90, "cold": 50}},
    "nupl": {"use": "시장 전체 미실현손익으로 심리 단계(항복~탐욕)를 볼 때.",
             "hot": "0.75+ (탐욕·행복감)", "cold": "0 이하 (항복)",
             "zone": {"hot": 0.75, "cold": 0}},
    "hodl": {"use": "1주~1개월 단기 보유 비중으로 단기 투기 열기를 볼 때.",
             "hot": "12% 이상 (단기 물량 급증)", "cold": "3% 이하 (단기 물량 소진)",
             "zone": {"hot": 12, "cold": 3}},
    "etf": {"use": "미국 현물 ETF 자금 유입/유출로 기관 수요를 볼 때.",
            "hot": "주간 +30억$ 이상 순유입", "cold": "주간 -20억$ 이상 순유출",
            "zone": {"hot": 3000, "cold": -2000}},
    "whale": {"use": "100만~1000만$ 대형 체결의 순매수/순매도로 고래 수급을 볼 때.",
              "hot": "고래 순매도 전환 (-3억$ 이하)", "cold": "고래 순매수 전환 (+3억$ 이상)",
              "zone": {"hot": -300, "cold": 300, "dir": "lowhot"}},
    "macro": {"use": "BTC·S&P·CPI·기준금리로 유동성 환경(위험선호)을 볼 때.",
              "hot": "CPI 재가속 · 금리 인상/고금리 장기화",
              "cold": "금리 인하 · CPI 둔화 (유동성 확대)"},
    "us10y": {"use": "미 10년물 금리로 할인율·위험자산 압박을 볼 때.",
              "hot": "5.0% 이상 (위험자산 압박)", "cold": "3.5% 이하 · 하락 전환 (우호적)",
              "zone": {"hot": 5.0, "cold": 3.5}},
    "dxy": {"use": "달러 강세/약세로 BTC에 역풍인지 순풍인지 볼 때.",
            "hot": "105~110+ (강달러 = 역풍)", "cold": "95 이하 (약달러 = 순풍)",
            "zone": {"hot": 105, "cold": 95}},
    "gold": {"use": "금 수요로 위험회피·대체자산 선호를 볼 때.",
             "hot": "신고가권 (52주 고점 -5% 이내) · 과열",
             "cold": "52주 저점 근처 · 고점 대비 -20% 조정",
             "zone": {"hot": 4800, "cold": 3650}},
    "tv_bitstamp": {"use": "BTC 원차트에서 EMA8·BMSB(20주 SMA/21주 EMA)와의 위치로 추세를 볼 때.",
                    "hot": "BMSB 상단 위 이탈 후 재진입 · RSI 과매수",
                    "cold": "주봉 종가 BMSB 하단 이탈 (약세장 신호)"},
}


# 화면 배치 순서 (index.html GROUPS 와 동일). 카드 번호는 이 순서대로 #1~#26.
DISPLAY_ORDER = [26, 23, 24, 25, 22, 20, 15, 13, 14, 18, 17, 16, 21,
                 8, 9, 4, 1, 7, 11, 3, 5, 2, 6, 19, 10, 12]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--whale-days", type=int, default=365)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--skip-heavy", action="store_true", help="고래 CVD 등 대용량 수집 건너뛰기")
    ap.add_argument("--stage", choices=["whale"], help="해당 수집 단계만 실행 (whale: 고래 CVD만)")
    args = ap.parse_args()
    global OFFLINE
    OFFLINE = args.offline
    t0 = time.time()
    if args.stage == "whale":
        recs, made, done = fetch_whale_cvd(args.whale_days)
        log(f"whale 수집: 신규 {made}일, 기존 {done}일 → 총 {len(recs)}일")
        return
    ctx = build_context(0 if args.skip_heavy else args.whale_days)
    log("지표 계산")
    builders = [ind_kimchi, ind_halfyear, ind_monthly_rsi, ind_fng, ind_monthly_bb, ind_cycles,
                ind_ma25_macd, ind_ma200_240, ind_hashribbons, ind_rainbow, ind_monthly_rsi,
                ind_valuation_2026, ind_mvrv, ind_mvrv_z, ind_realized, ind_addr_loss,
                ind_supply_pl, ind_nupl, ind_hodl, ind_etf, ind_whale, ind_macro,
                ind_us10y, ind_dxy, ind_gold, ind_tv_bitstamp]
    inds = []
    for i, fn in enumerate(builders):
        try:
            ind = fn(ctx)
            # 11번(월간 RSI 45/85) 은 3번 데이터 재사용
            if i == 10:
                ind = dict(ind)
                ind.update({"id": 11, "key": "monthly_rsi_85", "title": "BTC 월간 RSI (45/85 기준선)",
                            "desc": "월간 RSI를 45·85 기준선과 함께 표시. 기간 필터로 사이클 구간만 볼 수 있습니다",
                            "chart": dict(ind["chart"], refs2=[{"y": 85, "label": "85 과열"}, {"y": 45, "label": "45 중립"}]),
                            "note": "RSI가 85 이상이면 사이클 고점권, 45 아래로 내려오면 상승 추세 이탈 신호로 해석합니다."})
            inds.append(ind)
        except Exception as e:
            log(f"  ! {fn.__name__} 실패: {type(e).__name__}: {e}")
            import traceback
            traceback.print_exc()
    inds.sort(key=lambda x: x["id"])
    # 카드 번호는 화면 순서 기준 #1~#26
    num_by_id = {iid: n for n, iid in enumerate(DISPLAY_ORDER, 1)}
    for ind in inds:
        ind["num"] = num_by_id.get(ind["id"], ind["id"])
    # 카드 메타(설명·참고 포인트·고점/저점 영역)를 데이터에 함께 실어 매일 갱신에도 유지
    for ind in inds:
        if ind.get("key") in GUIDE:
            ind["guide"] = GUIDE[ind["key"]]
    bith_now = (ctx.get("ticker", {}).get("BTC") or {}).get("price")
    ctx_price = {"usd": ctx["close_daily"][max(ctx["close_daily"])], "krw": bith_now,
                 "asof": max(ctx["close_daily"])}
    kpi = build_kpi(inds, ctx_price)
    missing = [i["title"] for i in inds if i["status"] in ("missing", "partial")]
    payload = {
        "meta": {
            "title": "BTC 사이클 대시보드",
            "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "generated_at_kst": now_kst_str(),
            "price_asof": max(ctx["close_daily"]),
            "price": ctx["close_daily"][max(ctx["close_daily"])],
            # 프론트 실시간 갱신이 김치프리미엄을 계산할 때 쓰는 고정 기준(은행 환율) — 과거 시계열과 동일 기준
            "fx_usdkrw": (sorted(ctx["fx"].items())[-1][1] if ctx.get("fx") else None),
            "fx_asof": (sorted(ctx["fx"].items())[-1][0] if ctx.get("fx") else None),
            "fx_source": "Frankfurter (ECB 기준환율)",
            "indicator_count": len(inds),
            "warnings": missing,
            "elapsed_sec": round(time.time() - t0, 1),
        },
        "kpi": kpi,
        "indicators": inds,
        "sources": SOURCES,
    }
    txt = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    (ROOT / "data.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    (ROOT / "data.js").write_text("window.DASHBOARD_DATA = " + txt + ";\n", encoding="utf-8")
    log(f"완료: {len(inds)}개 지표, data.json/data.js 생성 ({len(txt)/1024:.0f}KB, "
        f"{time.time()-t0:.0f}초)")


if __name__ == "__main__":
    main()
