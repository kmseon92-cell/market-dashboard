# redeploy nudge: 2026-09-06 전 리포트 GitHub raw 라이브 fetch (fedwatch 9/2 고정 사고)
import html
import json
import os
import re

import streamlit as st
import yfinance as yf
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import pandas as pd

st.set_page_config(page_title="범고래 프로젝트", page_icon="🐳", layout="wide")


def check_password():
    import hashlib
    secret = st.secrets.get("APP_PASSWORD", "")
    if not secret:
        return  # secret 미설정 시 통과
    token = hashlib.sha256(f"bumgorae:{secret}".encode()).hexdigest()[:24]

    # URL 쿼리 파라미터에 토큰 있으면 통과 (meta refresh에도 유지됨)
    if st.query_params.get("auth") == token:
        return

    def on_submit():
        if st.session_state.get("pw_input") == secret:
            st.query_params["auth"] = token
            st.query_params["view"] = "vision"  # 로그인 직후엔 비전보드부터 (아침 타자)
        else:
            st.session_state["pw_wrong"] = True

    st.markdown("### 🐳 범고래 프로젝트")
    st.text_input("비밀번호", type="password", on_change=on_submit, key="pw_input")
    if st.session_state.get("pw_wrong"):
        st.error("비밀번호가 틀렸어")
    st.stop()


check_password()


def select_view() -> str:
    """대시보드/비전보드 전환. ?view=vision 으로 바로 열 수 있다."""
    views = {"dashboard": "🐳 대시보드", "vision": "🎯 2027 비전보드"}
    start = 1 if st.query_params.get("view") == "vision" else 0
    view = st.radio("화면", list(views), index=start, format_func=views.get,
                    horizontal=True, label_visibility="collapsed", key="view_radio")
    if view == "vision":
        st.query_params["view"] = "vision"
    elif "view" in st.query_params:
        del st.query_params["view"]
    return view


if select_view() == "vision":
    import vision
    vision.render()
    st.stop()  # 아래 대시보드(시세·리포트)는 실행하지 않는다

REFRESH_SEC = 60

TICKERS = {
    "주요 지수": [
        {
            "코스피": "^KS11",
            "코스닥": "^KQ11",
            "니케이225": "^N225",
            "상해종합": "000001.SS",
            "대만 가권": "^TWII",
            "VKOSPI": "__VKOSPI__",
        },
    ],
    "선물 · 환율": [
        {
            "달러/엔": "JPY=X",
            "나스닥 선물": "NQ=F",
            "WTI 원유": "CL=F",
            "원/달러": "KRW=X",
            "달러 인덱스": "DX-Y.NYB",
        },
        {
            "미국 10년물 국채금리": "^TNX",
            "미국 30년물 국채금리": "^TYX",
            "Cleveland CPI Nowcast": "__CPI_NOWCAST__",
            "코스피 50일 이격도": "__KOSPI_DISPARITY__",
            "투자자예탁금": "__KR_MARKET_FUNDS__",
        },
    ],
}


NAVER_INDEX_MAP = {"^KS11": "KOSPI", "^KQ11": "KOSDAQ"}

# 심볼별 장 운영시간 (현지시각 HHMM, 휴장일 캘린더) — 지금 장이 닫혀있는지 판단용
# (tz, open_hhmm, close_hhmm, holiday_calendar_name or None)
MARKET_HOURS = {
    "^KS11": ("Asia/Seoul", 900, 1530, "KR"),
    "^KQ11": ("Asia/Seoul", 900, 1530, "KR"),
    "^N225": ("Asia/Tokyo", 900, 1530, "JP"),
    "000001.SS": ("Asia/Shanghai", 930, 1500, "CN"),
    "^TWII": ("Asia/Taipei", 900, 1330, "TW"),
}
# 24시간장 (CME 선물 / 글로벌 FX / 美국채금리): 평일 상시, 금 17:00~일 18:00 ET만 휴장.
# ^TNX/^TYX는 채권선물 기반이라 현금시장(8~17 ET) 밖에도 글로벌하게 거의 24h 움직임 → 24h장 취급.
MARKET_24H = {"NQ=F", "CL=F", "JPY=X", "KRW=X", "DX-Y.NYB", "^TNX", "^TYX"}


@st.cache_data(ttl=3600)
def _holiday_cal(name: str):
    import holidays
    return getattr(holidays, name)()


US_BONDS = {"^TNX", "^TYX"}


def _us_bond_holiday() -> bool:
    """美 국채 현물시장 휴장(SIFMA): 연방공휴일(콜럼버스데이·재향군인의날 포함) + NYSE 휴장일.
    주식은 열어도 채권은 닫는 날이 있다 — 2026-10-12 콜럼버스데이에 10년물이 금요일 종가인데
    '5분' 실시간 배지를 달고 떠서 Dave가 숫자 오류로 오인."""
    import holidays
    d = datetime.now(ZoneInfo("America/New_York")).date()
    return d in holidays.US() or d in holidays.NYSE()


def is_market_closed(symbol: str) -> bool | None:
    """지금 해당 시장이 닫혀있으면 True, 열려있으면 False, 판단 불가면 None."""
    try:
        if symbol in US_BONDS and _us_bond_holiday():
            return True
        if symbol in MARKET_24H:
            et = datetime.now(ZoneInfo("America/New_York"))
            wd, hm = et.weekday(), et.hour * 100 + et.minute
            return wd == 5 or (wd == 4 and hm >= 1700) or (wd == 6 and hm < 1800)
        cfg = MARKET_HOURS.get(symbol)
        if not cfg:
            return None
        tz, open_, close_, cal_name = cfg
        now = datetime.now(ZoneInfo(tz))
        if now.weekday() >= 5:
            return True
        if cal_name:
            try:
                if now.date() in _holiday_cal(cal_name):
                    return True
            except Exception:
                pass
        hm = now.hour * 100 + now.minute
        return not (open_ <= hm < close_)
    except Exception:
        return None


def _latest_session_date(symbol: str) -> str | None:
    """심볼의 '데이터가 존재해야 하는 가장 최근 거래일'을 거래소 현지 tz 기준
    'YYYY-MM-DD'로 반환. 오늘이 거래일이고 개장(open) 시각을 지났으면 오늘,
    아니면 직전 거래일. MARKET_HOURS에 없는 24시간장은 None(검증 제외)."""
    from datetime import timedelta
    cfg = MARKET_HOURS.get(symbol)
    if not cfg:
        return None
    tz, open_, _close, cal_name = cfg
    cal = None
    if cal_name:
        try:
            cal = _holiday_cal(cal_name)
        except Exception:
            cal = None

    def is_trading(day):
        if day.weekday() >= 5:
            return False
        if cal is not None and day in cal:
            return False
        return True

    now = datetime.now(ZoneInfo(tz))
    d = now.date()
    hm = now.hour * 100 + now.minute
    # 오늘 장이 아직 개장 전이거나 오늘이 휴장일이면 직전 거래일로
    if not (is_trading(d) and hm >= open_):
        d -= timedelta(days=1)
        while not is_trading(d):
            d -= timedelta(days=1)
    return d.strftime("%Y-%m-%d")

# 야후 심볼 → stooq 심볼
STOOQ_MAP = {
    "^N225": "^nkx",
    "000001.SS": "^shc",
    "^TWII": "^twse",
    "KRW=X": "usdkrw",
    "JPY=X": "usdjpy",
    "DX-Y.NYB": "dx.f",
}
# NQ=F/CL=F는 stooq nq.f/cl.f 심볼이 죽어(404) 제거. investing.com 프리페치로 대체.


def _fetch_naver_kr(code: str):
    import urllib.request, json
    url = f"https://polling.finance.naver.com/api/realtime?query=SERVICE_INDEX:{code}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.naver.com/"},
    )
    data = json.loads(urllib.request.urlopen(req, timeout=5).read().decode())
    d = data["result"]["areas"][0]["datas"][0]
    last = d["nv"] / 100
    change = abs(d["cv"]) / 100
    pct = abs(float(d["cr"]))
    # rf: 1=상한 2=상승 3=보합 4=하한 5=하락
    if str(d.get("rf")) in ("4", "5"):
        change = -change
        pct = -pct
    return {"price": last, "change": change, "pct": pct}


def _fetch_stooq(sym: str):
    import urllib.request
    url = f"https://stooq.com/q/l/?s={sym}&f=sd2t2ohlcvp&h&e=csv"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    text = urllib.request.urlopen(req, timeout=3).read().decode().strip()
    lines = text.splitlines()
    if len(lines) < 2:
        raise ValueError("no data")
    row = lines[1].split(",")
    # Symbol,Date,Time,Open,High,Low,Close,Volume,Prev
    if row[1] == "N/D":
        raise ValueError("N/D")
    last = float(row[6])
    prev = float(row[8])
    change = last - prev
    pct = (change / prev * 100) if prev else 0.0
    # stooq 무료 시세는 지연(선물/달러인덱스 등)
    return {"price": last, "change": change, "pct": pct, "as_of": row[1], "delayed": True}


def _fetch_stooq_fresh(symbol: str):
    """stooq를 1순위로 쓰되, stooq 일봉이 아직 직전 거래일 데이터에 머물러
    있으면(close=어제 종가) 어제 등락률이 오늘 것처럼 표시되는 버그를 막는다.
    as_of가 최신 거래 세션 날짜보다 오래되면 ValueError를 raise해 다음 소스로
    폴백시킨다. 24시간장(선물/FX)은 MARKET_HOURS에 없어 자동으로 검증 제외."""
    r = _fetch_stooq(STOOQ_MAP[symbol])
    expected = _latest_session_date(symbol)
    if expected and (r.get("as_of") or "") < expected:
        raise ValueError(f"stooq stale: as_of={r.get('as_of')} < {expected}")
    return r


def _fetch_yf(symbol: str):
    # .info는 Streamlit Cloud에서 자주 rate-limit. chart API(.history)가 더 안정.
    hist = yf.Ticker(symbol).history(period="2d", auto_adjust=False, timeout=4)
    if hist is None or len(hist) < 2:
        raise ValueError("yf history empty")
    last = float(hist["Close"].iloc[-1])
    prev = float(hist["Close"].iloc[-2])
    change = last - prev
    pct = (change / prev * 100) if prev else 0.0
    as_of = hist.index[-1].strftime("%Y-%m-%d")
    return {"price": last, "change": change, "pct": pct, "as_of": as_of}


def _fetch_yf_chart(symbol: str):
    """Yahoo Finance v8 chart API 직접 호출. yfinance 라이브러리 우회 (rate-limit 회피).
    주의 1: meta.chartPreviousClose는 어제 종가가 아니라 range 시작점 직전 값임.
    주의 2: 장중에 오늘 일봉이 아직 timestamp 배열에 없을 수 있음. 이때
    closes[-2]를 prev로 쓰면 그제 종가가 잡혀 등락폭·부호가 틀어진다.
    prev는 '마지막 세션 날짜(regularMarketTime 기준)보다 앞선 마지막 종가'로 계산.
    """
    import urllib.request, json as _json, urllib.parse
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?interval=1d&range=5d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    data = _json.loads(urllib.request.urlopen(req, timeout=4).read().decode())
    result = data.get("chart", {}).get("result")
    if not result:
        raise ValueError("yf chart: no result")
    r = result[0]
    meta = r.get("meta") or {}
    ts = r.get("timestamp") or []
    raw_closes = ((r.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
    market_tz = ZoneInfo(meta.get("exchangeTimezoneName") or "UTC")
    bars = [
        (datetime.fromtimestamp(t, market_tz).date(), float(c))
        for t, c in zip(ts, raw_closes)
        if c is not None
    ]
    if not bars:
        raise ValueError("yf chart: no closes")
    rmp = meta.get("regularMarketPrice")
    rmt = meta.get("regularMarketTime")
    last_date = (
        datetime.fromtimestamp(rmt, market_tz).date() if rmt else bars[-1][0]
    )
    last = float(rmp) if rmp is not None else bars[-1][1]
    prevs = [c for d, c in bars if d < last_date]
    if not prevs:
        raise ValueError("yf chart: no prev close")
    prev = prevs[-1]
    change = last - prev
    pct = (change / prev * 100) if prev else 0.0
    return {"price": last, "change": change, "pct": pct,
            "as_of": last_date.strftime("%Y-%m-%d")}


# 네이버 marketindex/exchange (KRW=X, JPY=X 등 환율 fallback)
NAVER_EXCHANGE_MAP = {
    "KRW=X": "FX_USDKRW",
    "JPY=X": "FX_USDJPY",
    "DX-Y.NYB": "FX_USDX",
}


def _fetch_naver_exchange(symbol: str):
    import urllib.request, json
    code = NAVER_EXCHANGE_MAP[symbol]
    url = f"https://api.stock.naver.com/marketindex/exchange/{code}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.naver.com/"})
    data = json.loads(urllib.request.urlopen(req, timeout=5).read().decode())
    info = data.get("exchangeInfo") or {}
    last = float(str(info["closePrice"]).replace(",", ""))
    change = float(str(info["fluctuations"]).replace(",", ""))
    pct = float(str(info["fluctuationsRatio"]).replace(",", ""))
    if info.get("fluctuationsType", {}).get("code") in ("4", "5"):  # 하한/하락
        change = -abs(change)
        pct = -abs(pct)
    return {"price": last, "change": change, "pct": pct}


# 네이버 세계지수 (m.stock.naver.com worldstock). Reuters RIC 코드 사용.
# Streamlit Cloud에서 yahoo는 rate-limit, stooq는 장중 전일 고착이 잦은데
# 네이버 API는 이 앱에서 코스피/환율로 이미 안정 동작 확인된 경로.
NAVER_WORLD_MAP = {
    "^N225": ".N225",
    "000001.SS": ".SSEC",
    "^TWII": ".TWII",
}


def _fetch_naver_world(symbol: str):
    import urllib.request, json
    code = NAVER_WORLD_MAP[symbol]
    url = f"https://api.stock.naver.com/index/{code}/basic"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://m.stock.naver.com/"},
    )
    info = json.loads(urllib.request.urlopen(req, timeout=5).read().decode())
    last = float(str(info["closePrice"]).replace(",", ""))
    raw_chg = info.get("compareToPreviousClosePrice", info.get("fluctuations"))
    change = float(str(raw_chg).replace(",", ""))
    pct = float(str(info["fluctuationsRatio"]).replace(",", ""))
    # 부호: 값 자체에 -가 붙어오기도 하고 code(1상한 2상승 3보합 4하한 5하락)로만
    # 구분되기도 함. code가 있으면 abs 후 code 기준으로 확정 (양쪽 다 안전).
    sign_code = (info.get("compareToPreviousPrice") or {}).get("code") or (
        info.get("fluctuationsType") or {}
    ).get("code")
    if sign_code in ("4", "5"):
        change, pct = -abs(change), -abs(pct)
    elif sign_code in ("1", "2"):
        change, pct = abs(change), abs(pct)
    # 네이버 해외지수는 실시간이 아니라 ~15~20분 지연 → 정직하게 지연 뱃지 표시.
    out = {"price": last, "change": change, "pct": pct,
           "delayed": True, "delay_label": "지연"}
    traded_at = str(info.get("localTradedAt") or "")
    if len(traded_at) >= 10:
        out["as_of"] = traded_at[:10]
    return out


def _fetch_twse_mis(symbol: str):
    """대만 가권 — 맥미니 us-futures/fetch.py가 TWSE MIS 공식 API(실시간)를 5분마다
    us_futures.json에 동봉. Streamlit Cloud(미국)에선 TWSE 직접 호출이 막혀서 프리페치 경유.
    naver/KIS/CNBC/야후는 전부 20분 지연이라 이게 1순위(2026-11-23 Dave)."""
    q = (_load_us_futures().get("quotes") or {}).get(symbol)
    if not q:
        raise ValueError("twse prefetch 없음")
    out = {"price": q["price"], "change": q["change"], "pct": q["pct"]}
    if q.get("as_of"):
        out["as_of"] = q["as_of"]
    fetched = q.get("fetched_at", "")
    if is_market_closed(symbol) is False and fetched:
        age = (datetime.now(ZoneInfo("Asia/Seoul")) - datetime.fromisoformat(fetched)).total_seconds()
        if age > 1200:  # 20분 넘게 멈췄으면 naver(20분 지연)보다 나을 게 없음 → 폴백
            raise ValueError(f"twse prefetch stale {int(age)}s")
        out["delayed"] = True
        out["delay_label"] = "5분"
    return out

# 미국 채권 cash 시장이 닫혀있으면 yfinance는 직전 종가에 고착됨 → 실시간 futures 기반 implied yield는 CNBC/investing.com에서만
CNBC_YIELD_TAG = {"^TNX": "US10Y", "^TYX": "US30Y"}
INVESTING_URL = {
    "^TNX": "https://www.investing.com/rates-bonds/u.s.-10-year-bond-yield",
    "^TYX": "https://www.investing.com/rates-bonds/u.s.-30-year-bond-yield",
}


def _fetch_cnbc_yield(symbol: str):
    import urllib.request, re
    tag = CNBC_YIELD_TAG[symbol]
    url = f"https://www.cnbc.com/quotes/{tag}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    text = urllib.request.urlopen(req, timeout=4).read().decode(errors="ignore")
    m_last = re.search(r'QuoteStrip-lastPrice"?[^>]*>([0-9.]+)', text)
    m_up = re.search(r'QuoteStrip-changeUp[^<]*<[^>]+>[\s\S]{0,200}?<span>([+\-0-9.]+)', text)
    m_dn = re.search(r'QuoteStrip-changeDown[^<]*<[^>]+>[\s\S]{0,200}?<span>([+\-0-9.]+)', text)
    m_prev = re.search(r'Yield Prev Close</span><span[^>]*>([0-9.]+)', text)
    if not m_last:
        raise ValueError("cnbc: last not found")
    last = float(m_last.group(1))
    if m_up:
        change = abs(float(m_up.group(1)))
    elif m_dn:
        change = -abs(float(m_dn.group(1)))
    else:
        change = 0.0
    prev = float(m_prev.group(1)) if m_prev else (last - change)
    pct = (change / prev * 100) if prev else 0.0
    return {"price": last, "change": change, "pct": pct}


def _fetch_investing(symbol: str):
    import urllib.request, re
    url = INVESTING_URL[symbol]
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.investing.com/",
    })
    text = urllib.request.urlopen(req, timeout=4).read().decode(errors="ignore")
    m_last = re.search(r'data-test="instrument-price-last"[^>]*>([0-9,.]+)', text)
    m_chg = re.search(r'data-test="instrument-price-change"[^>]*>([+\-0-9,.]+)', text)
    m_pct = re.search(r'data-test="instrument-price-change-percent"[^>]*>\(?([+\-0-9.]+)', text)
    if not m_last:
        raise ValueError("investing.com: last not found")
    last = float(m_last.group(1).replace(",", ""))
    change = float(m_chg.group(1).replace(",", "")) if m_chg else 0.0
    pct = float(m_pct.group(1)) if m_pct else 0.0
    return {"price": last, "change": change, "pct": pct}


# Streamlit Cloud에서 yfinance rate-limit 자주 걸리는 달러인덱스는 stooq 우선 (지연 시세).
# 지수는 KIS, 원/달러·달러/엔은 naver/KIS, 나스닥선물·WTI는 investing 프리페치를 먼저 탐.
STOOQ_FIRST = {
    "DX-Y.NYB",
}

# investing.com을 맥미니가 미리 긁어 reports/us_futures.json으로 공급하는 심볼.
# (Streamlit Cloud IP는 investing.com 차단 → 직접 호출 불가) fetcher: us-futures/fetch.py
PREFETCH_FUTURES = {"NQ=F", "CL=F", "JPY=X", "^TNX", "^TYX", "DX-Y.NYB"}
# 이 중 'CME 선물'은 yahoo 폴백이 야간장 prev종가 버그로 등락 부호가 뒤집힌다.
# (NQ=F가 실제 -0.2%인데 +1%로 표시되던 사고) 따라서 프리페치가 못 들어오면
# 틀린 yahoo 값을 보여주느니 fail-closed로 '—'(데이터 없음) 처리한다. 사용자 정책.
# JPY=X(KIS/naver 실시간)·^TNX/^TYX(yahoo 수용 가능)는 정상 폴백 유지.
FUTURES_PREFETCH_ONLY = {"NQ=F", "CL=F"}

# Streamlit Cloud는 git push마다 즉시 리부트하지 않아 컨테이너 디스크의 reports/가
# 마지막 배포 시점에 묶인다. 데이터 전용 커밋은 재배포를 아예 안 걸기도 해서
# fedwatch가 9/2에 나흘간 고정되는 무소음 stale이 났다(2026-09-06). 그래서
# 모든 리포트 파일은 디스크 대신 GitHub raw에서 라이브로 읽는다. 실패 시 디스크 폴백.
RAW_REPORT_BASE = ("https://raw.githubusercontent.com/kmseon92-cell/"
                   "market-dashboard/main/reports/")


@st.cache_data(ttl=300, show_spinner=False)
def _report_text(filename: str):
    """reports/<filename>을 GitHub raw 우선으로 읽는다. 둘 다 실패하면 None."""
    import urllib.request
    try:
        req = urllib.request.Request(RAW_REPORT_BASE + filename,
                                     headers={"User-Agent": "Mozilla/5.0"})
        return urllib.request.urlopen(req, timeout=5).read().decode("utf-8")
    except Exception:
        pass
    p = os.path.join(os.path.dirname(__file__), "reports", filename)
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return f.read()


@st.cache_data(ttl=15)
def _load_us_futures() -> dict:
    # CNBC 직접 조회 실패 시 폴백(5분 페처). raw.githubusercontent는 max-age=300 CDN 캐시라 그냥 읽으면
    # 최대 5분 묵는다 → ?t= 캐시버스터 필수(2026-10-12 나스닥선물 6분+ 지연 사고).
    import time
    import urllib.request
    try:
        req = urllib.request.Request(RAW_REPORT_BASE + f"us_futures.json?t={int(time.time()) // 15}",
                                     headers={"User-Agent": "Mozilla/5.0"})
        return json.loads(urllib.request.urlopen(req, timeout=5).read().decode())
    except Exception:
        p = os.path.join(os.path.dirname(__file__), "reports", "us_futures.json")
        with open(p, encoding="utf-8") as f:
            return json.load(f)


# CNBC restQuote를 대시보드가 직접 읽는다(30초 캐시). 맥미니 5분 프리페치 → GitHub →
# 60초 캐시를 거치면 최대 6분 묵은 값이라 나스닥선물이 CNBC 화면과 10~20pt 어긋났다
# (2026-10-12 Dave "숫자 틀림" 지적). 실패하면 프리페치 JSON으로 폴백.
CNBC_LIVE_SYMS = {"NQ=F": "@ND.1", "CL=F": "@CL.1", "JPY=X": "JPY=", "^TNX": "US10Y",
                  "^TYX": "US30Y", "DX-Y.NYB": ".DXY"}


@st.cache_data(ttl=30, show_spinner=False)
def _cnbc_live() -> dict:
    import urllib.parse
    import urllib.request
    url = ("https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol"
           f"?symbols={urllib.parse.quote('|'.join(CNBC_LIVE_SYMS.values()), safe='')}"
           "&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        items = json.loads(urllib.request.urlopen(req, timeout=5).read())["FormattedQuoteResult"]["FormattedQuote"]
    except Exception:
        return {}
    num = lambda v: float(str(v).replace(",", "").replace("%", "").replace("+", ""))
    rev = {v: k for k, v in CNBC_LIVE_SYMS.items()}
    out = {}
    for q in items if isinstance(items, list) else [items]:
        ysym = rev.get(q.get("symbol"))
        if not ysym:
            continue
        try:
            price = num(q["last"])
        except Exception:
            continue
        sign = -1.0 if q.get("changetype") == "DOWN" else 1.0
        try:
            chg, pct = sign * abs(num(q.get("change", 0))), sign * abs(num(q.get("change_pct", 0)))
        except ValueError:
            chg = pct = 0.0  # 보합이면 "UNCH"
        out[ysym] = {"price": price, "change": chg, "pct": pct}
    return out


def _fetch_prefetched(symbol: str):
    """reports/us_futures.json(맥미니가 investing.com에서 5분마다 갱신)에서 읽기.
    investing.com 프리페치는 이 심볼들의 '정식' 소스다. yahoo 폴백은 선물 야간장에
    오늘 일봉이 아직 없어 라이브가를 그제 종가와 비교하는 prev종가 버그가 있어
    등락 '부호'까지 틀어진다(NQ=F가 대표 사례, 실제 -0.2%인데 +1%로 표시).
    따라서 갱신이 다소 늦더라도(특히 Streamlit Cloud 재배포 지연으로 fetched_at이
    실제보다 오래돼 보일 때) 프리페치 값을 버리지 않고 '지연' 배지만 키운다.
    파일/심볼이 아예 없을 때만 raise해서 폴백시킨다."""
    data = _load_us_futures()
    live = _cnbc_live().get(symbol)
    q = live or (data.get("quotes") or {}).get(symbol)
    if not q:
        raise ValueError(f"prefetch: {symbol} 없음")
    out = {"price": q["price"], "change": q["change"], "pct": q["pct"],
           "delayed": True, "delay_label": "5분"}
    # 엔캐리 청산 워닝(3개월 고점比 -3% 엔 강세) — us-futures/fetch.py가 계산해 동봉
    if symbol == "JPY=X" and data.get("jpy_carry"):
        out["carry"] = data["jpy_carry"]
    if live:
        out["delayed"] = False  # CNBC 직접(30초 캐시) — 지연 배지 없음
        out["as_of"] = datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d")
        return out
    fetched = data.get("fetched_at", "")
    if len(fetched) >= 10:
        out["as_of"] = fetched[:10]
    # 갱신 경과시간으로 배지 라벨만 조정(폴백 안 함). 틀린 yahoo 값으로 떨어지느니
    # 조금 늦은 정확한 investing 값을 '○○분 전'으로 정직하게 보여준다.
    if is_market_closed(symbol) is False and fetched:
        try:
            age = (datetime.now(ZoneInfo("Asia/Seoul"))
                   - datetime.fromisoformat(fetched)).total_seconds()
        except Exception:
            age = None
        if age is not None and age > 900:
            out["delay_label"] = f"{int(age // 60)}분 전"
        # 5분 주기인데 30분(=6주기) 넘게 멈추면 프리페처 장애(네트워크/푸시)다.
        # 5분 지연과 똑같은 인디고 배지로 조용히 보여주면 멈춘 값으로 매매하는 사고가
        # 난다(2026-07-10 360분 stale). frozen 플래그로 빨간 '멈춤' 배지를 띄운다.
        if age is not None and age > 1800:
            out["frozen"] = True
            out["frozen_label"] = f"⚠ {int(age // 60)}분째 멈춤"
    return out


# ── 한국투자증권(KIS) 해외지수 ──────────────────────────────────────────
# stooq 아시아 지수는 지연/종가고착이 잦아 KIS 해외지수 시세로 대체.
# 단, KIS 무료 해외시세는 실시간이 아니라 지연(약 15~20분) → delayed 플래그로 카드에 "지연" 표시.
# 코드 출처: frgn_code.mst (해외주식지수정보 마스터)
KIS_INDEX_MAP = {
    "^N225": "JP#NI225",   # 일본 니케이225
    "^TWII": "TW#WT",      # 대만 가권
    "000001.SS": "SHANG",  # 중국 상해종합
}
# 네이버가 안 주는 환율(달러/엔)만 KIS로. 원/달러는 네이버가 실시간이라 네이버 우선.
KIS_FX_MAP = {
    "JPY=X": "FX@JPY",     # 엔/달러 (USD/JPY)
}
KIS_BASE = "https://openapi.koreainvestment.com:9443"


def _kis_creds():
    """KIS 앱키/시크릿. Streamlit Cloud는 st.secrets, 로컬은 리포 루트의 .env 사용."""
    key = secret = ""
    try:
        key = st.secrets.get("KIS_APP_KEY", "")
        secret = st.secrets.get("KIS_APP_SECRET", "")
    except Exception:
        pass
    key = key or os.environ.get("KIS_APP_KEY", "")
    secret = secret or os.environ.get("KIS_APP_SECRET", "")
    if not (key and secret):
        d = os.path.dirname(os.path.abspath(__file__))
        for _ in range(4):
            envp = os.path.join(d, ".env")
            if os.path.exists(envp):
                for line in open(envp, encoding="utf-8"):
                    line = line.strip()
                    if line.startswith("KIS_APP_KEY=") and not key:
                        key = line.split("=", 1)[1].strip().strip('"').strip("'")
                    elif line.startswith("KIS_APP_SECRET=") and not secret:
                        secret = line.split("=", 1)[1].strip().strip('"').strip("'")
                break
            d = os.path.dirname(d)
    return key, secret


@st.cache_data(ttl=43200)  # 토큰 24h 유효 → 12h마다 재발급
def _kis_token(key: str, secret: str) -> str:
    import urllib.request
    body = json.dumps({"grant_type": "client_credentials",
                       "appkey": key, "appsecret": secret}).encode()
    req = urllib.request.Request(KIS_BASE + "/oauth2/tokenP", data=body,
                                 headers={"content-type": "application/json"})
    data = json.loads(urllib.request.urlopen(req, timeout=10).read().decode())
    return data["access_token"]


def _kis_chart(div: str, code: str):
    """KIS 해외 기간별시세(일봉) 공통. div: N=지수, X=환율. output1에 현재가/전일대비/등락률."""
    import urllib.request, urllib.parse, time as _time
    key, secret = _kis_creds()
    if not (key and secret):
        raise ValueError("KIS creds 없음")
    tok = _kis_token(key, secret)
    end = datetime.now(ZoneInfo("Asia/Seoul"))
    params = {
        "FID_COND_MRKT_DIV_CODE": div,
        "FID_INPUT_ISCD": code,
        "FID_INPUT_DATE_1": (end - timedelta(days=10)).strftime("%Y%m%d"),
        "FID_INPUT_DATE_2": end.strftime("%Y%m%d"),
        "FID_PERIOD_DIV_CODE": "D",
    }
    url = (KIS_BASE + "/uapi/overseas-price/v1/quotations/inquire-daily-chartprice?"
           + urllib.parse.urlencode(params))
    headers = {"authorization": f"Bearer {tok}", "appkey": key,
               "appsecret": secret, "tr_id": "FHKST03030100", "custtype": "P"}
    last_err = None
    for _ in range(3):
        try:
            r = json.loads(urllib.request.urlopen(
                urllib.request.Request(url, headers=headers), timeout=6).read().decode())
            break
        except urllib.error.HTTPError as e:
            last_err = e          # EGW00201(초당 거래건수 초과) 등 → 잠깐 쉬고 재시도
            _time.sleep(0.6)
    else:
        raise last_err or ValueError("KIS 요청 실패")
    o = r.get("output1") or {}
    price = float(o.get("ovrs_nmix_prpr") or 0)
    if not price:
        raise ValueError(f"KIS 빈 응답: {r.get('msg1', '')}")
    rows = r.get("output2") or []
    bsop = rows[0].get("stck_bsop_date", "") if rows else ""
    as_of = f"{bsop[:4]}-{bsop[4:6]}-{bsop[6:]}" if len(bsop) == 8 else ""
    return {
        "price": price,
        "change": float(o.get("ovrs_nmix_prdy_vrss") or 0),
        "pct": float(o.get("prdy_ctrt") or 0),
        "as_of": as_of,
        "delayed": True,   # KIS 무료 해외시세는 지연(약 15~20분)
    }


def _fetch_kis_index(symbol: str):
    return _kis_chart("N", KIS_INDEX_MAP[symbol])


def _fetch_kis_fx(symbol: str):
    return _kis_chart("X", KIS_FX_MAP[symbol])


@st.cache_data(ttl=30)
def fetch_quote(symbol: str):
    errs: list[str] = []

    def try_(name, fn):
        try:
            return fn()
        except Exception as e:
            errs.append(f"{name}:{e}")
            return None

    if symbol in NAVER_INDEX_MAP:
        r = try_("naver_kr", lambda: _fetch_naver_kr(NAVER_INDEX_MAP[symbol]))
        if r: return r
    if symbol in CNBC_YIELD_TAG:
        # 국채금리: investing 프리페치(맥미니) 우선, 끊기면 cnbc → investing 직접.
        r = (try_("prefetch", lambda: _fetch_prefetched(symbol))
             or try_("cnbc", lambda: _fetch_cnbc_yield(symbol))
             or try_("investing", lambda: _fetch_investing(symbol)))
        return r or {"error": " / ".join(errs)}

    # 소스 우선순위: 실시간(naver/KIS지수) → KIS환율(지연) → stooq → yahoo.
    # 지수(니케이/대만/상해)는 KIS, 원/달러는 naver 실시간, 달러/엔은 naver 미제공이라 KIS(지연).
    # yfinance .info / .history는 Streamlit Cloud rate-limit 빈번 → query1.finance.yahoo.com 직접 호출이 더 안정.
    sources = []
    # 나스닥선물·WTI·달러엔: investing 프리페치(맥미니 5분 갱신)를 1순위, yahoo는 폴백.
    if symbol in PREFETCH_FUTURES:
        sources.append(("prefetch", lambda: _fetch_prefetched(symbol)))
    # CME 선물(NQ/CL)은 yahoo 폴백이 부호까지 틀려서 폴백 금지 → 프리페치만.
    # 프리페치 실패 시 아래 소스를 안 붙여 error로 떨어뜨려 '—'(데이터 없음) 표시.
    if symbol in FUTURES_PREFETCH_ONLY:
        for name, fn in sources:
            r = try_(name, fn)
            if r:
                return r
        return {"error": " / ".join(errs) or "prefetch unavailable"}
    # 대만은 TWSE MIS 실시간 1순위. 지수(니케이/대만/상해): naver 월드인덱스(~15~20분 지연) 1순위, KIS(지연) 폴백. 둘 다 지연이라 카드에 '지연' 뱃지.
    if symbol == "^TWII":
        sources.append(("twse", lambda: _fetch_twse_mis(symbol)))
    if symbol in NAVER_WORLD_MAP:
        sources.append(("naver_world", lambda: _fetch_naver_world(symbol)))
    if symbol in KIS_INDEX_MAP:
        sources.append(("kis", lambda: _fetch_kis_index(symbol)))
    # 환율: 원/달러는 naver 실시간, 달러/엔은 naver 미제공(409)이라 KIS(지연).
    if symbol in NAVER_EXCHANGE_MAP:
        sources.append(("naver_fx", lambda: _fetch_naver_exchange(symbol)))
    if symbol in KIS_FX_MAP:
        sources.append(("kis_fx", lambda: _fetch_kis_fx(symbol)))
    if symbol in STOOQ_FIRST and symbol in STOOQ_MAP:
        sources.append(("stooq", lambda: _fetch_stooq_fresh(symbol)))
    # yahoo(yf_chart/yfinance) 폴백 제거: 장중 오늘 일봉이 없을 때 prev종가를
    # 잘못 잡아 등락 '부호'가 뒤집힌다(코스피·니케이·WTI·금리·NQ 전부 야후만 +/-가
    # 거꾸로였음, 2026-06 점검 확인). 모든 심볼이 야후 외 신뢰 소스(naver/KIS/
    # investing/stooq-가드)를 최소 1개 가지므로, 야후로 떨어지느니 fail-closed('—').
    if symbol in STOOQ_MAP and not (symbol in STOOQ_FIRST):
        sources.append(("stooq", lambda: _fetch_stooq_fresh(symbol)))

    # 신선도 검증: 어떤 소스든 as_of가 최신 거래 세션보다 오래되면(stale) 건너뛰고
    # 더 신선한 소스를 우선 시도. 모두 stale이면 그나마 최신을 last-resort로 반환.
    # (as_of 없는 소스 또는 24시간장(expected=None)은 검증 없이 즉시 채택.)
    expected = _latest_session_date(symbol)
    stale_fallback = None
    for name, fn in sources:
        r = try_(name, fn)
        if not r:
            continue
        as_of = r.get("as_of")
        if expected and as_of and as_of < expected:
            errs.append(f"{name}:stale({as_of}<{expected})")
            if stale_fallback is None or as_of > (stale_fallback.get("as_of") or ""):
                stale_fallback = r
            continue
        return r
    if stale_fallback:
        # 어제 데이터를 오늘 것처럼 보이게 하지 않도록 표식 (카드에 배지 표시)
        stale_fallback["stale"] = True
        return stale_fallback
    return {"error": " / ".join(errs)}


def format_price(symbol: str, price: float) -> str:
    if symbol in ("^TNX", "^TYX"):
        return f"{price:,.3f}%"
    if symbol in ("KRW=X",):
        return f"{price:,.2f}"
    if symbol in ("DX-Y.NYB", "CL=F"):
        return f"{price:,.2f}"
    return f"{price:,.2f}"


st.markdown(
    """
    <style>
    @keyframes bumgorae-pulse {
      0%, 100% { transform: scale(1); box-shadow: 0 2px 10px rgba(220,38,38,0.5); }
      50% { transform: scale(1.04); box-shadow: 0 4px 18px rgba(220,38,38,0.85); }
    }
    </style>
    """,
    unsafe_allow_html=True,
)

title_col, clock_col = st.columns([3, 2], vertical_alignment="center")
title_col.title("🐳 범고래 프로젝트")
with clock_col:
    # 실시간 시계(KST) — 브라우저 JS로 돌려 서버 rerun 없음 (2026-12-28 Dave 요청)
    st.html(
        """
        <div id="bumg-clock" style="text-align:right;font-size:1.25rem;font-weight:700;
             font-variant-numeric:tabular-nums;min-height:1.6em;"></div>
        <script>
        (() => {
          const tick = () => {
            const el = document.getElementById("bumg-clock");
            if (!el) return;
            const p = Object.fromEntries(new Intl.DateTimeFormat("ko-KR", {
              timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit",
              weekday: "short", hour: "2-digit", minute: "2-digit", second: "2-digit",
              hourCycle: "h23",
            }).formatToParts(new Date()).map(x => [x.type, x.value]));
            el.textContent = `${p.year}.${p.month}.${p.day} (${p.weekday}) ` +
                             `${p.hour}:${p.minute}:${p.second}`;
          };
          clearInterval(window.__bumgClock);
          tick();
          window.__bumgClock = setInterval(tick, 1000);
        })();
        </script>
        """,
        unsafe_allow_javascript=True,
    )

# ── 코스피 9000 매도 목표 배너 (2026-09-10 Dave 지시) ──────────────────────
KOSPI_SELL_TARGET = 9000
# 배너 상시 문구 (2026-10-11 Dave 지시)
# 2026-12-08 Dave 지시: 돌격 D-day·"성장률의 델타값" 제거 → 매도신호 문구로 교체
MOTTO_HTML = ('<span style="font-weight:800;color:#dc2626;font-size:1.6rem;line-height:1.2;">'
              '매도신호 - 물가가 오르는데 10년물 금리가 하락할 때</span>')

def _size_style_regime_html() -> str:
    """직전 5거래일 사이즈(대/중/소)·스타일(성장/가치) 장세 — kr-size-style/fetch.py 공급 (2026-10-11 Dave 요청).
    이긴 쪽(5일 수익률 1등)을 크게. 사이즈 비중=5일 거래대금 비중(괄호=직전 20일 대비 %p), 스타일 비중=상대성과 환산."""
    try:
        d = json.loads(_report_text("kr_size_style.json") or "")
    except Exception:
        return ""

    def _ret(v):
        c = "#dc2626" if v > 0 else "#2563eb" if v < 0 else "#444"
        return f'<span style="color:{c};">{v:+.1f}%</span>'

    def _chip(name, body, win):
        if win:
            return (f'<span style="display:inline-block;margin-right:12px;">'
                    f'<b style="font-size:1.55rem;color:#dc2626;">{name}</b> {body}</span>')
        return f'<span style="display:inline-block;margin-right:12px;color:#666;font-size:0.9rem;">{name} {body}</span>'

    sw = set(d.get("size_winners", []))
    size_html = "".join(
        _chip(s["name"], f'<span style="font-size:0.95rem;">{s["tv_share"]:.0f}% '
                         f'<span style="color:#888;font-size:0.8rem;">({s["tv_share_chg"]:+.1f}%p)</span> '
                         f'{_ret(s["ret5"])}</span>', s["name"] in sw)
        for s in d.get("size", []))
    tw = set(d.get("style_winners", []))
    style_html = "".join(
        _chip(s["name"], f'<span style="font-size:0.95rem;">{s["share"]}% {_ret(s["ret5"])}</span>', s["name"] in tw)
        for s in d.get("style", []))
    w0, w1 = (x[5:].replace("-", "/") for x in d.get("window", ["", ""]))
    return (
        f'<div style="margin-top:8px;padding-top:8px;border-top:1px dashed #fca5a5;color:#000;line-height:1.9;">'
        f'<div style="font-size:0.85rem;color:#555;">📊 직전 5거래일({w0}~{w1}) — 지금은 '
        f'<b style="font-size:1.25rem;color:#dc2626;white-space:nowrap;">{d.get("size_verdict", "?")} 시장</b> · '
        f'<b style="font-size:1.25rem;color:#dc2626;white-space:nowrap;">{d.get("style_verdict", "?")} 우위</b></div>'
        f'<div><span style="font-size:0.8rem;color:#888;margin-right:6px;">사이즈 · 거래대금비중</span>{size_html}</div>'
        f'<div><span style="font-size:0.8rem;color:#888;margin-right:6px;">스타일 · 성과비중</span>{style_html}</div>'
        f'</div>'
    )


def render_kospi_sell_target_banner():
    q = fetch_quote("^KS11")
    price = q.get("price") if isinstance(q, dict) else None
    regime = _size_style_regime_html()
    if price and price >= KOSPI_SELL_TARGET:
        st.markdown(
            f'<div style="padding:12px 16px;margin:4px 0 12px 0;border-radius:12px;'
            f'background:#dc2626;color:#fff;font-size:1.15rem;font-weight:800;'
            f'animation:bumgorae-pulse 1.2s ease-in-out infinite;">'
            f'🚨 코스피 {price:,.0f} — 매도 목표 {KOSPI_SELL_TARGET:,} 도달! 팔아라!</div>',
            unsafe_allow_html=True,
        )
        st.markdown(f'<div style="padding:8px 14px 9px;margin:-4px 0 12px 0;border:1.5px solid #dc2626;'
                    f'border-radius:12px;background:#fef2f2;">{MOTTO_HTML}{regime}</div>', unsafe_allow_html=True)
        return
    if price:
        remain = (KOSPI_SELL_TARGET / price - 1) * 100
        detail = f'현재 {price:,.2f} · 남은 상승폭 <b style="color:#dc2626;">+{remain:.1f}%</b>'
    else:
        detail = "현재가 조회 실패 — 목표만 표시"
    st.markdown(
        f'<div style="padding:9px 14px;margin:4px 0 12px 0;border:1.5px solid #dc2626;border-radius:12px;'
        f'background:#fef2f2;font-size:0.98rem;color:#000;">'
        f'<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">'
        f'<span style="font-weight:800;color:#dc2626;">🎯 코스피 {KOSPI_SELL_TARGET:,} 도달 시 매도</span>'
        f'<span style="color:#444;">{detail}</span>'
        f'<span style="margin-left:auto;margin-right:15%;">{MOTTO_HTML}</span></div>{regime}</div>',
        unsafe_allow_html=True,
    )

render_kospi_sell_target_banner()

@st.cache_data(ttl=3600)
def fetch_yf_ytd(symbols: tuple) -> dict:
    """yfinance 심볼 리스트 → {symbol: [(o,h,l,c), ...]} (YTD 일봉 OHLC, 배치)"""
    if not symbols:
        return {}
    from datetime import date
    start = f"{date.today().year}-01-01"
    result: dict[str, list[tuple[float, float, float, float]]] = {}
    try:
        df = yf.download(
            list(symbols), start=start, progress=False,
            auto_adjust=True, threads=True, group_by="ticker",
        )
    except Exception:
        return result
    if df is None or df.empty:
        return result
    for s in symbols:
        try:
            if isinstance(df.columns, pd.MultiIndex):
                if s not in df.columns.get_level_values(0):
                    continue
                sub = df[s][["Open", "High", "Low", "Close"]].dropna()
            else:
                sub = df[["Open", "High", "Low", "Close"]].dropna()
            if len(sub) >= 2:
                result[s] = [
                    (float(o), float(h), float(l), float(c))
                    for o, h, l, c in sub.itertuples(index=False, name=None)
                ]
        except Exception:
            continue
    return result


def make_mini_candlestick(ohlc: list[tuple[float, float, float, float]]) -> str:
    """카드용 소형 YTD 캔들차트 (차트만 반환, YTD% 라벨 없음)"""
    if not ohlc or len(ohlc) < 2:
        return ""
    w, h, pad = 78, 44, 2
    lows = [x[2] for x in ohlc]
    highs = [x[1] for x in ohlc]
    lo, hi = min(lows), max(highs)
    rng = (hi - lo) or 1.0
    n = len(ohlc)
    slot = (w - 2 * pad) / n
    body_w = max(1.0, slot * 0.7)

    def y(v: float) -> float:
        return h - pad - (h - 2 * pad) * (v - lo) / rng

    parts = []
    for i, (o, hv, lv, c) in enumerate(ohlc):
        cx = pad + slot * (i + 0.5)
        up = c >= o
        color = "#ef4444" if up else "#3b82f6"
        parts.append(
            f'<line x1="{cx:.1f}" y1="{y(hv):.1f}" x2="{cx:.1f}" y2="{y(lv):.1f}" '
            f'stroke="{color}" stroke-width="0.6"/>'
        )
        top = y(max(o, c))
        bot = y(min(o, c))
        bh = max(0.8, bot - top)
        parts.append(
            f'<rect x="{cx - body_w / 2:.1f}" y="{top:.1f}" '
            f'width="{body_w:.1f}" height="{bh:.1f}" fill="{color}"/>'
        )
    return (
        f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        f'style="display:block;">{"".join(parts)}</svg>'
    )


def render_card(
    name: str,
    symbol: str,
    q: dict | None,
    ytd: list | None = None,
    price_first: bool = False,
):
    if not q or "error" in (q or {}):
        st.markdown(
            f"""
            <div style="padding:8px 14px;border:1px solid #2a2a2a;border-radius:10px;
                        min-height:150px;box-sizing:border-box;display:flex;
                        flex-direction:column;justify-content:center;">
              <div style="font-size:1.05rem;font-weight:700;color:#aaa;">{name}</div>
              <div style="font-size:1.8rem;font-weight:700;color:#888;">—</div>
              <div style="font-size:0.85rem;color:#888;">데이터 없음</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        return
    pct = q["pct"]
    change = q["change"]
    color = "#ef4444" if pct > 0 else ("#3b82f6" if pct < 0 else "#9ca3af")
    arrow = "▲" if pct > 0 else ("▼" if pct < 0 else "■")

    price_val = q.get("price", 0)
    carry = q.get("carry") or {}
    danger = symbol == "^TNX" and price_val >= 5.0
    # 코스피 9000 = 매도 목표 도달 (2026-09-10 Dave 지시): WTI식 빨간 강조 + 매도 배너
    kospi_sell = symbol == "^KS11" and price_val >= KOSPI_SELL_TARGET
    # 엔케리 청산 시그널: 달러/엔이 하루 -2%+ 급락 + 156 미만이면 빨간 "경고"
    jpy_crash = symbol == "JPY=X" and pct <= -2.0 and price_val < 156
    # 엔캐리 청산 워닝: 3개월 고점 대비 -3% 엔 강세 (2024.8.5 급락 때 12영업일 선행)
    jpy_carry_warn = symbol == "JPY=X" and bool(carry.get("warning"))
    warn = (
        (symbol == "JPY=X" and price_val >= 155)
        or (symbol == "^TNX" and price_val >= 4.5)
        or (symbol == "^TYX" and price_val >= 5.0)
        or (symbol == "CL=F" and price_val >= 100)
    ) and not danger and not jpy_crash and not jpy_carry_warn
    # 10년물 금리·WTI는 상시 주시 대상 → warn(노란 배경)이어도 새빨간 굵은 테두리 유지
    red_frame = (
        "border:4px solid #ff0000;"
        "box-shadow:0 0 12px rgba(255,0,0,0.55), inset 0 0 6px rgba(255,0,0,0.15);"
    )
    always_red = symbol in ("^TNX", "CL=F")
    if danger or jpy_crash or jpy_carry_warn or kospi_sell:
        card_bg = "background:#fee2e2;"
        border = red_frame if (always_red or kospi_sell) else "border:2px solid #dc2626;"
    elif warn:
        card_bg = "background:#fef08a;"
        border = red_frame if always_red else "border:2px solid #eab308;"
    else:
        card_bg = ""
        border = red_frame if always_red else "border:1px solid #2a2a2a;"
    # 경고 배지는 카드 폭(1/5 컬럼)에 한 줄로 들어가게 컴팩트하게 — 예전 2rem·자간 6px은
    # '엔캐 리 -3.3%'처럼 쪼개지고 카드가 두 배로 늘어나 선물·환율 그리드가 깨졌다(2026-10-12)
    def _badge(label: str) -> str:
        return (
            '<div class="bumgorae-danger" style="margin-top:6px;padding:3px 8px;'
            'background:#dc2626;color:#fff;font-size:0.95rem;font-weight:900;'
            'letter-spacing:0;text-align:center;border-radius:6px;white-space:nowrap;'
            'overflow:hidden;text-overflow:ellipsis;'
            'box-shadow:0 2px 8px rgba(220,38,38,0.45);'
            f'animation:bumgorae-pulse 1.2s ease-in-out infinite;">{label}</div>'
        )
    if kospi_sell:
        danger_html = _badge("매도해!!!!")
    elif danger:
        danger_html = _badge("돔황챠")
    elif jpy_crash or jpy_carry_warn:
        label = "⚠ 경고"
        if jpy_carry_warn and not jpy_crash:
            label = f"엔캐리 {carry.get('drop_pct', 0):+.1f}%"
        danger_html = _badge(label)
    else:
        danger_html = ""
    # 엔캐리 경고선은 별도 줄 대신 등락폭 줄에 인라인(카드 높이 유지)
    carry_inline = ""
    if symbol == "JPY=X" and carry:
        carry_inline = (f'<span style="color:#666;font-weight:400;"> · 엔캐리선 '
                        f'{carry.get("warn_level", 0):,.1f}</span>')

    chart_html = ""
    if ytd:
        first_close = ytd[0][3]
        last_close = ytd[-1][3]
        ytd_pct = (last_close / first_close - 1) * 100
        ytd_color = "#ef4444" if ytd_pct >= 0 else "#3b82f6"
        chart_html = (
            f'<div style="flex-shrink:0;text-align:right;">'
            f'{make_mini_candlestick(ytd)}'
            f'<div style="font-size:0.75rem;color:{ytd_color};font-weight:600;'
            f'margin-top:2px;">YTD {ytd_pct:+.1f}%</div>'
            f'</div>'
        )

    price_str = format_price(symbol, q["price"])

    # 지금 장이 닫혀있으면 "장 마감" 배지 (운영시간 + 휴장일 기반). as_of 있으면 날짜 병기.
    # 장중인데 모든 소스가 전일 데이터뿐이면(stale) "전일 종가" 배지로 정직하게 표기.
    closed = is_market_closed(symbol)
    stale_badge = ""
    if q.get("frozen") and closed is False:
        # 프리페처가 30분+ 멈춤 → 이 값은 과거 시점. 빨간 배지로 매매 오용 차단.
        label = q.get("frozen_label") or "⚠ 멈춤"
        stale_badge = (
            f'<span style="flex-shrink:0;display:inline-block;font-size:0.7rem;font-weight:700;'
            f'color:#fff;background:#dc2626;border:1px solid #b91c1c;'
            f'padding:1px 6px;border-radius:4px;margin-left:6px;vertical-align:middle;">{label}</span>'
        )
    elif closed or q.get("stale"):
        as_of = q.get("as_of") or ""
        base = "장 마감" if closed else "전일 종가"
        label = f"{base} · {as_of[5:]}" if as_of else base  # MM-DD
        if symbol in US_BONDS and closed and _us_bond_holiday():
            label = "美채권 휴장 · 직전 종가"  # as_of는 수집일이라 표기 안 함
        stale_badge = (
            f'<span style="flex-shrink:0;display:inline-block;font-size:0.7rem;font-weight:600;'
            f'color:#92400e;background:#fef3c7;border:1px solid #fcd34d;'
            f'padding:1px 6px;border-radius:4px;margin-left:6px;vertical-align:middle;">{label}</span>'
        )
    # 장 열려있는데 지연 시세(KIS/stooq)면 배지. 장 마감 땐 종가이므로 생략.
    # delay_label이 있으면 그걸 사용(프리페치는 "5분"), 없으면 기본 "지연".
    elif q.get("delayed") and closed is False:
        label = q.get("delay_label") or "지연"
        stale_badge = (
            f'<span style="flex-shrink:0;display:inline-block;font-size:0.7rem;font-weight:600;'
            f'color:#3730a3;background:#e0e7ff;border:1px solid #a5b4fc;'
            f'padding:1px 6px;border-radius:4px;margin-left:6px;vertical-align:middle;">{label}</span>'
        )

    # 나스닥 선물은 가격보다 % 변동률이 더 의미있어서 예외처리
    if symbol == "NQ=F":
        price_first = False

    name_div = (
        f'<div style="display:flex;align-items:center;margin-bottom:2px;">'
        f'<span style="font-size:1.0rem;font-weight:700;color:#000;min-width:0;'
        f'white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">{name}</span>'
        f'{stale_badge}'
        f'</div>'
    )
    if price_first:
        body_html = (
            f'{name_div}'
            f'<div style="font-size:2.0rem;font-weight:800;line-height:1.1;color:#000;white-space:nowrap;">{price_str}</div>'
            f'<div style="font-size:1.5rem;font-weight:700;color:{color};margin-top:4px;white-space:nowrap;">{arrow} {pct:+.2f}%</div>'
            f'<div style="font-size:0.85rem;color:{color};white-space:nowrap;">{change:+,.2f}{carry_inline}</div>'
            f'{danger_html}'
        )
    else:
        body_html = (
            f'{name_div}'
            f'<div style="font-size:1.8rem;font-weight:800;line-height:1.1;color:{color};white-space:nowrap;">{arrow} {pct:+.2f}%</div>'
            f'<div style="font-size:0.8rem;color:{color};white-space:nowrap;">{change:+,.2f}{carry_inline}</div>'
            f'<div style="font-size:1.1rem;font-weight:600;color:#000;margin-top:2px;white-space:nowrap;">{price_str}</div>'
            f'{danger_html}'
        )

    html = (
        f'<div style="padding:8px 14px;{border}border-radius:10px;{card_bg}'
        f'min-height:150px;box-sizing:border-box;'
        f'display:flex;align-items:center;gap:10px;">'
        f'<div style="flex:1;min-width:0;">{body_html}</div>'
        f'{chart_html}'
        f'</div>'
    )
    st.markdown(html, unsafe_allow_html=True)


@st.cache_data(ttl=30)
def fetch_all_quotes(symbols: tuple) -> dict:
    """모든 심볼을 병렬로 fetch (개별 fetch_quote에도 캐시 있어 hot path는 즉시)"""
    # Streamlit Cloud(파이썬 3.14) 컨테이너 스레드 한도 때문에 ThreadPoolExecutor가
    # 스레드를 못 띄우고 죽음(RuntimeError: can't start new thread). 개별 fetch_quote에
    # ttl=30 캐시가 있어 warm path는 즉시라 병렬 없이 순차로 처리.
    real_syms = tuple(s for s in symbols if not s.startswith("__"))
    return {s: fetch_quote(s) for s in real_syms}


@st.cache_data(ttl=300)
def fetch_cpi_nowcast() -> dict:
    """reports/cpi_nowcast.json 로드 — 맥미니 fetcher가 일간 업데이트."""
    text = _report_text("cpi_nowcast.json")
    if text is None:
        return {"error": "cpi_nowcast.json 없음"}
    try:
        return json.loads(text)
    except Exception as e:
        return {"error": str(e)}


def _ref_period_to_kr(ref: str) -> str:
    mp = {"Jan": "1월", "Feb": "2월", "Mar": "3월", "Apr": "4월", "May": "5월",
          "Jun": "6월", "Jul": "7월", "Aug": "8월", "Sep": "9월",
          "Oct": "10월", "Nov": "11월", "Dec": "12월"}
    return mp.get(ref, ref)


def _stale_badge(fetched_at: str, warn_hours: float = 26.0) -> str:
    """JSON의 fetched_at이 오래됐으면 경고 배지.

    Streamlit Cloud가 데이터 파일만 바뀐 커밋을 늦게/안 당겨가는 경우가 있어
    화면이 조용히 과거 값을 보여준다(2026-08-11 CPI 컨센 건). 카드 스스로
    자기 데이터 나이를 드러내게 해서 무소음 stale을 눈으로 잡는다.
    """
    if not fetched_at:
        return ""
    try:
        t = datetime.fromisoformat(fetched_at)
    except ValueError:
        return ""
    hours = (datetime.now() - t).total_seconds() / 3600
    if hours < warn_hours:
        return ""
    label = f"{hours / 24:.0f}일 전" if hours >= 48 else f"{hours:.0f}시간 전"
    return (
        f'<span style="display:inline-block;font-size:0.68rem;font-weight:700;'
        f'color:#fff;background:#b45309;padding:1px 5px;border-radius:4px;'
        f'margin-left:6px;vertical-align:middle;">데이터 {label}</span>'
    )


def render_cpi_nowcast_card():
    data = fetch_cpi_nowcast()
    if "error" in data:
        st.markdown(
            f'<div style="padding:8px 14px;border:1px solid #2a2a2a;border-radius:10px;'
            f'min-height:150px;box-sizing:border-box;display:flex;'
            f'flex-direction:column;justify-content:center;">'
            f'<div style="font-size:1.05rem;font-weight:700;color:#aaa;">Cleveland CPI Nowcast</div>'
            f'<div style="font-size:1.5rem;font-weight:700;color:#888;">—</div>'
            f'<div style="font-size:0.75rem;color:#888;">{data["error"]}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )
        return

    cle = data.get("cleveland", {}).get("next_target", {}) or {}
    cons = (data.get("consensus", {}).get("cpi") or {}).get("next_release") or {}
    nowcast = cle.get("cpi_yoy")
    core_nowcast = cle.get("core_yoy")
    consensus = cons.get("forecast")
    previous = cons.get("previous")
    ref_period = cons.get("reference_period") or ""
    occ = cons.get("occurrence_time") or ""
    release_md = occ[5:10].replace("-", "/") if occ else ""
    period_kr = _ref_period_to_kr(ref_period)
    # investing next_release가 아직 없으면(컨센서스 미게시) Cleveland 타깃월로 월 라벨 보강
    if not period_kr:
        sub = cle.get("subcaption") or ""  # 'YYYY-M'
        if "-" in sub:
            mm = sub.split("-", 1)[1]
            if mm.isdigit():
                period_kr = f"{int(mm)}월"

    # 색: nowcast가 이전치보다 높으면 빨강(인플레↑), 낮으면 파랑
    if nowcast is not None and previous is not None:
        color = "#ef4444" if nowcast > previous else ("#3b82f6" if nowcast < previous else "#9ca3af")
        arrow = "▲" if nowcast > previous else ("▼" if nowcast < previous else "■")
    else:
        color = "#000"
        arrow = ""

    nowcast_str = f"{nowcast:.2f}%" if nowcast is not None else "—"
    cons_str = f"{consensus:.1f}%" if consensus is not None else "—"
    prev_str = f"{previous:.1f}%" if previous is not None else "—"
    core_str = f"{core_nowcast:.2f}%" if core_nowcast is not None else "—"

    # m/m 컨센서스(ForexFactory 피드에만 있음) — 있으면 하단에 병기
    cons_mom = cons.get("forecast_mom")
    mom_str = f" · 컨센 m/m {cons_mom:+.1f}%" if cons_mom is not None else ""

    # 컨센서스 vs nowcast 차이 — 둘 다 있을 때 surprise 가능성 표시
    surprise_html = ""
    if nowcast is not None and consensus is not None:
        diff = nowcast - consensus
        if abs(diff) >= 0.15:
            tag_color = "#dc2626" if diff > 0 else "#2563eb"
            surprise_html = (
                f'<span style="display:inline-block;font-size:0.7rem;font-weight:700;'
                f'color:#fff;background:{tag_color};padding:1px 6px;border-radius:4px;'
                f'margin-left:6px;vertical-align:middle;">서프 {diff:+.2f}pp</span>'
            )

    html = (
        f'<div style="padding:8px 14px;border:1px solid #2a2a2a;border-radius:10px;'
        f'min-height:150px;box-sizing:border-box;display:flex;'
        f'flex-direction:column;justify-content:center;">'
        f'<div style="font-size:1.05rem;font-weight:700;color:#000;margin-bottom:2px;">'
        f'Cleveland CPI Nowcast{surprise_html}{_stale_badge(data.get("fetched_at", ""))}</div>'
        f'<div style="font-size:2.1rem;font-weight:800;line-height:1.1;color:{color};">'
        f'{arrow} {nowcast_str}</div>'
        f'<div style="font-size:1.15rem;color:#111;margin-top:5px;font-weight:600;">'
        f'컨센서스 <b style="font-size:1.35rem;color:#000;">{cons_str}</b>'
        f'<span style="font-size:0.9rem;color:#6b7280;font-weight:500;"> · 이전 {prev_str}</span></div>'
        f'<div style="font-size:0.78rem;color:#6b7280;margin-top:2px;">'
        f'{release_md} 발표 · {period_kr} · Core {core_str}{mom_str}</div>'
        f'</div>'
    )
    st.markdown(html, unsafe_allow_html=True)


@st.cache_data(ttl=300)
def fetch_kospi_disparity() -> dict:
    """reports/kospi_disparity.json 로드 — 맥미니 fetcher가 일간 업데이트."""
    text = _report_text("kospi_disparity.json")
    if text is None:
        return {"error": "kospi_disparity.json 없음"}
    try:
        return json.loads(text)
    except Exception as e:
        return {"error": str(e)}


def _sparkline_svg(values: list[float], w: int = 180, h: int = 20,
                   stroke: str = "#3b82f6") -> str:
    if not values or len(values) < 2:
        return ""
    lo, hi = min(values), max(values)
    rng = hi - lo if hi > lo else 1.0
    n = len(values)
    pts = []
    for i, v in enumerate(values):
        x = i * w / (n - 1)
        y = h - (v - lo) / rng * h
        pts.append(f"{x:.1f},{y:.1f}")
    # 100 라인 (이격도 기준선)
    base_y = h - (100 - lo) / rng * h if lo <= 100 <= hi else None
    base_line = (
        f'<line x1="0" y1="{base_y:.1f}" x2="{w}" y2="{base_y:.1f}" '
        f'stroke="#d1d5db" stroke-width="1" stroke-dasharray="2,2"/>'
        if base_y is not None else ""
    )
    return (
        f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        f'xmlns="http://www.w3.org/2000/svg" style="display:block;">'
        f'{base_line}'
        f'<polyline fill="none" stroke="{stroke}" stroke-width="1.6" '
        f'points="{" ".join(pts)}"/></svg>'
    )


def render_kospi_disparity_card():
    data = fetch_kospi_disparity()
    if "error" in data:
        st.markdown(
            f'<div style="padding:8px 14px;border:1px solid #2a2a2a;border-radius:10px;'
            f'min-height:150px;box-sizing:border-box;display:flex;'
            f'flex-direction:column;justify-content:center;">'
            f'<div style="font-size:1.05rem;font-weight:700;color:#aaa;">코스피 50일 이격도</div>'
            f'<div style="font-size:1.5rem;font-weight:700;color:#888;">—</div>'
            f'<div style="font-size:0.75rem;color:#888;">{data["error"]}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )
        return

    disp = data.get("disparity")
    change = data.get("change")
    close = data.get("close")
    ma50 = data.get("ma50")
    as_of = data.get("as_of") or ""
    stats = data.get("stats_1y") or {}
    history = data.get("history") or []

    # 임계값: 125↑ 돔황챠(빨강 배경), 120↑ 노란 형광펜, 그 외 톤 차이만
    color, label, disp_bg, disp_fg, panic = "#000", "", "transparent", None, False
    if disp is not None:
        if disp >= 125:
            color = "#dc2626"
            label = "돔황챠"
            disp_bg = "#dc2626"
            disp_fg = "#fff"
            panic = True
        elif disp >= 120:
            color = "#b45309"
            label = "과열"
            disp_bg = "#fde047"  # 형광펜 노랑
            disp_fg = "#000"
        elif disp >= 105:
            color, label = "#f97316", "단기 과열"
        elif disp >= 95:
            color, label = "#374151", "중립"
        elif disp >= 90:
            color, label = "#2563eb", "단기 침체"
        else:
            color, label = "#1d4ed8", "침체"

    arrow, ch_color = "", "#6b7280"
    if change is not None:
        if change > 0:
            arrow, ch_color = "▲", "#dc2626"
        elif change < 0:
            arrow, ch_color = "▼", "#2563eb"
        else:
            arrow = "■"

    disp_str = f"{disp:.2f}" if disp is not None else "—"
    ch_str = f"{change:+.2f}" if change is not None else ""
    close_str = f"{close:,.2f}" if close is not None else "—"
    ma_str = f"{ma50:,.2f}" if ma50 is not None else "—"
    as_of_md = as_of[5:].replace("-", "/") if as_of else ""

    # 돔황챠일 땐 라벨 앞에 🚨 + shake 애니메이션, 형광펜일 땐 그냥 라벨만
    label_text = f"🚨 {label}" if panic else label
    label_html = (
        f'<span style="display:inline-block;font-size:0.75rem;font-weight:800;'
        f'color:#fff;background:{color};padding:1px 7px;border-radius:4px;'
        f'margin-left:6px;vertical-align:middle;'
        f'{"animation:bumgshake 0.5s infinite;" if panic else ""}">{label_text}</span>'
    ) if label else ""

    # 숫자 자체에 형광펜/돔황챠 배경
    if disp_bg != "transparent":
        disp_inner = (
            f'<span style="background:{disp_bg};color:{disp_fg};'
            f'padding:0 8px;border-radius:4px;">{disp_str}</span>'
        )
    else:
        disp_inner = disp_str

    panic_keyframes = (
        '<style>@keyframes bumgshake{0%,100%{transform:translateX(0)}'
        '25%{transform:translateX(-2px)}75%{transform:translateX(2px)}}</style>'
        if panic else ""
    )

    spark = _sparkline_svg([h["disparity"] for h in history], stroke=color)

    stats_line = ""
    if stats:
        stats_line = (
            f'1Y <b style="color:#dc2626;">{stats.get("max", 0):.0f}</b>/'
            f'<b style="color:#2563eb;">{stats.get("min", 0):.0f}</b>·'
            f'평균 {stats.get("avg", 0):.0f}'
        )

    html = (
        f'{panic_keyframes}'
        f'<div style="padding:8px 14px;border:{"2px solid #dc2626" if panic else "1px solid #2a2a2a"};'
        f'border-radius:10px;min-height:150px;box-sizing:border-box;display:flex;'
        f'flex-direction:column;justify-content:center;">'
        f'<div style="font-size:1.05rem;font-weight:700;color:#000;margin-bottom:2px;">'
        f'코스피 50일 이격도{label_html}</div>'
        f'<div style="font-size:2.1rem;font-weight:800;line-height:1.1;color:{color};">'
        f'{disp_inner}'
        f'<span style="font-size:1rem;color:{ch_color};font-weight:600;margin-left:8px;">'
        f'{arrow} {ch_str}</span></div>'
        f'<div style="margin-top:2px;">{spark}</div>'
        f'<div style="font-size:0.75rem;color:#374151;margin-top:2px;font-weight:600;">'
        f'종가 {close_str} · MA50 {ma_str}</div>'
        f'<div style="font-size:0.7rem;color:#6b7280;margin-top:0;line-height:1.3;">'
        f'{stats_line} · {as_of_md}</div>'
        f'</div>'
    )
    st.markdown(html, unsafe_allow_html=True)


def fetch_vkospi() -> dict:
    """reports/vkospi.json 로드 — 맥미니 vkospi/fetch.py(KRX OpenAPI, T+1)가 갱신."""
    text = _report_text("vkospi.json")
    if text is None:
        return {"error": "vkospi.json 없음"}
    try:
        return json.loads(text)
    except Exception as e:
        return {"error": str(e)}


def render_vkospi_card():
    """VKOSPI 카드 — 35 이하 노란 형광펜, 29 이하 빨강 (2026-11-17 Dave 지정)."""
    data = fetch_vkospi()
    if "error" in data:
        st.markdown(
            f'<div style="padding:8px 14px;border:1px solid #2a2a2a;border-radius:10px;'
            f'min-height:150px;box-sizing:border-box;display:flex;'
            f'flex-direction:column;justify-content:center;">'
            f'<div style="font-size:1.05rem;font-weight:700;color:#aaa;">VKOSPI</div>'
            f'<div style="font-size:1.5rem;font-weight:700;color:#888;">—</div>'
            f'<div style="font-size:0.75rem;color:#888;">{data["error"]}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )
        return

    v = data.get("close")
    change = data.get("change")
    pct = data.get("pct")
    th = data.get("thresholds") or {}
    y_th, r_th = th.get("yellow", 35), th.get("red", 29)
    stats = data.get("stats_1y") or {}
    as_of = data.get("as_of") or ""

    color, label, bg, fg, red = "#000", "", "transparent", None, False
    if v is not None:
        if v <= r_th:
            color, label, bg, fg, red = "#dc2626", f"{r_th} 이하", "#dc2626", "#fff", True
        elif v <= y_th:
            color, label, bg, fg = "#b45309", f"{y_th} 이하", "#fde047", "#000"

    arrow, ch_color = "", "#6b7280"
    if change is not None:
        if change > 0:
            arrow, ch_color = "▲", "#dc2626"
        elif change < 0:
            arrow, ch_color = "▼", "#2563eb"
        else:
            arrow = "■"

    v_str = f"{v:.2f}" if v is not None else "—"
    ch_str = (f"{change:+.2f}" if change is not None else "") + (f" ({pct:+.2f}%)" if pct is not None else "")
    v_inner = (f'<span style="background:{bg};color:{fg};padding:0 8px;border-radius:4px;">{v_str}</span>'
               if bg != "transparent" else v_str)
    label_html = (
        f'<span style="display:inline-block;font-size:0.75rem;font-weight:800;'
        f'color:{"#fff" if red else "#000"};background:{bg};padding:1px 7px;border-radius:4px;'
        f'margin-left:6px;vertical-align:middle;">{label}</span>'
    ) if label else ""
    spark = _sparkline_svg([h["close"] for h in (data.get("spark") or [])],
                           stroke=color if color != "#000" else "#6b7280")
    stats_line = (
        f'1Y <b style="color:#dc2626;">{stats.get("max", 0):.0f}</b>/'
        f'<b style="color:#2563eb;">{stats.get("min", 0):.0f}</b>·평균 {stats.get("avg", 0):.0f}'
    ) if stats else ""
    as_of_md = as_of[5:].replace("-", "/") if as_of else ""
    html = (
        f'<div style="padding:8px 14px;border:{"2px solid #dc2626" if red else "1px solid #2a2a2a"};'
        f'border-radius:10px;min-height:150px;box-sizing:border-box;display:flex;'
        f'flex-direction:column;justify-content:center;">'
        f'<div style="font-size:1.05rem;font-weight:700;color:#000;margin-bottom:2px;">'
        f'VKOSPI{label_html}{_stale_badge(data.get("fetched_at", ""), warn_hours=96)}</div>'
        f'<div style="font-size:2.1rem;font-weight:800;line-height:1.1;color:{color};">{v_inner}</div>'
        f'<div style="font-size:0.85rem;color:{ch_color};font-weight:600;">{arrow} {ch_str}</div>'
        f'<div style="margin-top:2px;">{spark}</div>'
        f'<div style="font-size:0.7rem;color:#6b7280;margin-top:0;line-height:1.3;">'
        f'{stats_line} · KRX {as_of_md} 종가 · 노랑≤{y_th} 빨강≤{r_th}</div>'
        f'</div>'
    )
    st.markdown(html, unsafe_allow_html=True)


def fetch_kr_market_funds() -> dict:
    """reports/kr_market_funds.json 로드 — 맥미니 fetcher가 아침(08:40/10:30) 업데이트."""
    text = _report_text("kr_market_funds.json")
    if text is None:
        return {"error": "kr_market_funds.json 없음"}
    try:
        return json.loads(text)
    except Exception as e:
        return {"error": str(e)}


def render_kr_market_funds_card():
    data = fetch_kr_market_funds()
    if "error" in data:
        st.markdown(
            f'<div style="padding:8px 14px;border:1px solid #2a2a2a;border-radius:10px;'
            f'min-height:150px;box-sizing:border-box;display:flex;'
            f'flex-direction:column;justify-content:center;">'
            f'<div style="font-size:1.05rem;font-weight:700;color:#aaa;">투자자예탁금</div>'
            f'<div style="font-size:1.5rem;font-weight:700;color:#888;">—</div>'
            f'<div style="font-size:0.75rem;color:#888;">{data["error"]}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )
        return

    sig = data.get("signal") or {}
    history = data.get("history") or []
    as_of = data.get("as_of") or ""
    deposit = sig.get("deposit")  # 억원
    delta = sig.get("deposit_delta")
    credit = sig.get("credit")
    credit_drop = sig.get("credit_drop_pct")
    uncl = sig.get("uncl")
    status = sig.get("status") or "neutral"

    # 저점신호 상태별 색/라벨 (bottom=매수신호, outflow=이탈 지속)
    palette = {
        "bottom": ("#16a34a", "저점신호"),
        "climax": ("#ea580c", "🔔 클라이맥스"),
        "wait": ("#2563eb", "3/4 충족"),
        "turn1": ("#16a34a", "전환 1일차"),
        "shallow": ("#ca8a04", "얕은 신호"),
        "turn": ("#ca8a04", "플러스 전환"),
        "purge": ("#f97316", "청산 진행"),
        "outflow": ("#dc2626", "자금 이탈"),
        "neutral": ("#374151", "중립"),
    }
    color, label = palette.get(status, palette["neutral"])
    if status == "outflow" and sig.get("down_streak") is not None:
        label = f"이탈 {sig['down_streak'] + 1}일째"

    dep_str = f"{deposit / 1e4:,.1f}조" if deposit is not None else "—"
    arrow, ch_color = "", "#6b7280"
    if delta is not None:
        if delta > 0:
            arrow, ch_color = "▲", "#dc2626"
        elif delta < 0:
            arrow, ch_color = "▼", "#2563eb"
        else:
            arrow = "■"
    ch_str = f"{delta / 1e4:+.1f}조" if delta is not None else ""

    label_html = (
        f'<span style="display:inline-block;font-size:0.75rem;font-weight:800;'
        f'color:#fff;background:{color};padding:1px 7px;border-radius:4px;'
        f'margin-left:6px;vertical-align:middle;">{label}</span>'
    )

    spark = _sparkline_svg(
        [h["deposit"] for h in history if h.get("deposit")], stroke=color)

    sub1 = ""
    if credit is not None:
        drop_s = f" ({credit_drop:+.1f}%)" if credit_drop is not None else ""
        sub1 = f'신용융자 {credit / 1e4:,.1f}조{drop_s}'
    if uncl is not None:
        sub1 += f'{" · " if sub1 else ""}미수 {uncl / 1e4:,.2f}조'
    if sig.get("bandae") is not None:
        # 클라이맥스 상태 마커: held=바닥후보 유효 / broken=함정형
        cx = sig.get("climax")
        cx_s = {"held": " ✓홀드", "broken": " ✗깨짐", "today": " 🔔", "pending": " ?"}.get(cx, "")
        if sig.get("bandae_record_60d"):
            cx_s = " 🔴신기록" + cx_s
        sub1 += f'{" · " if sub1 else ""}반대 {sig["bandae"]:,.0f}억{cx_s}'

    as_of_md = as_of[5:].replace("-", "/") if as_of else ""

    # 신선도: 금투협 T+1 기준 직전 영업일(주말만 고려) 데이터면 🟢 최신.
    # KR 휴장일은 미반영이라 연휴 직후엔 하루쯤 🟡로 보일 수 있음.
    fresh_html = ""
    try:
        as_dt = datetime.strptime(as_of, "%Y-%m-%d").date()
        today = datetime.now(ZoneInfo("Asia/Seoul")).date()
        lag, d = -1, as_dt
        while d < today:
            d += timedelta(days=1)
            if d.weekday() < 5:
                lag += 1
        fetched = (data.get("fetched_at") or "")[5:16].replace("-", "/").replace("T", " ")
        if lag <= 0:
            fresh_html = f'<span style="color:#16a34a;font-weight:700;">🟢 최신</span> · 갱신 {fetched}'
        elif lag == 1:
            fresh_html = f'<span style="color:#ca8a04;font-weight:700;">🟡 1영업일 지연</span> · 갱신 {fetched}'
        else:
            fresh_html = f'<span style="color:#dc2626;font-weight:700;">🔴 {lag}영업일 지연</span> · 갱신 {fetched}'
    except Exception:
        pass

    html = (
        f'<div style="padding:8px 14px;border:1px solid #2a2a2a;'
        f'border-radius:10px;min-height:150px;box-sizing:border-box;display:flex;'
        f'flex-direction:column;justify-content:center;">'
        f'<div style="font-size:1.05rem;font-weight:700;color:#000;margin-bottom:2px;">'
        f'투자자예탁금{label_html}</div>'
        f'<div style="font-size:2.1rem;font-weight:800;line-height:1.1;color:{color};">'
        f'{dep_str}'
        f'<span style="font-size:1rem;color:{ch_color};font-weight:600;margin-left:8px;">'
        f'{arrow} {ch_str}</span></div>'
        f'<div style="margin-top:2px;">{spark}</div>'
        f'<div style="font-size:0.75rem;color:#374151;margin-top:2px;font-weight:600;">'
        f'{sub1}</div>'
        f'<div style="font-size:0.7rem;color:#6b7280;margin-top:0;line-height:1.3;">'
        f'금투협 기준 {as_of_md} · {fresh_html}</div>'
        f'</div>'
    )
    st.markdown(html, unsafe_allow_html=True)


@st.fragment(run_every=f"{REFRESH_SEC}s")
def render_quotes():
    all_symbols = tuple(
        sym for rows in TICKERS.values() for row in rows for sym in row.values()
    )
    quotes = fetch_all_quotes(all_symbols)
    ytd_map = fetch_yf_ytd(all_symbols)
    for group, rows in TICKERS.items():
        st.markdown(f"<h5 style='margin:10px 0 6px 0;color:#000;'>{group}</h5>", unsafe_allow_html=True)
        max_cols = max(len(row) for row in rows)
        price_first = group != "주요 지수"
        for row in rows:
            cols = st.columns(max_cols)
            for col, (name, symbol) in zip(cols, row.items()):
                with col:
                    if symbol == "__CPI_NOWCAST__":
                        render_cpi_nowcast_card()
                    elif symbol == "__KOSPI_DISPARITY__":
                        render_kospi_disparity_card()
                    elif symbol == "__KR_MARKET_FUNDS__":
                        render_kr_market_funds_card()
                    elif symbol == "__VKOSPI__":
                        render_vkospi_card()
                    else:
                        render_card(
                            name, symbol, quotes.get(symbol), ytd_map.get(symbol),
                            price_first=price_first,
                        )
    st.caption(f"마지막 업데이트: {datetime.now().strftime('%H:%M:%S')} · {REFRESH_SEC}초마다 자동 갱신")

render_quotes()

st.divider()

@st.cache_data(ttl=60)
def fetch_kr_pcts(codes: tuple) -> dict:
    """한국 종목코드 리스트 → {code: pct} (네이버 실시간)"""
    if not codes:
        return {}
    import urllib.request, json
    try:
        q = ",".join(codes)
        url = f"https://polling.finance.naver.com/api/realtime?query=SERVICE_ITEM:{q}"
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.naver.com/"},
        )
        raw = urllib.request.urlopen(req, timeout=5).read().decode("euc-kr", "ignore")
        data = json.loads(raw)
        out = {}
        for d in data["result"]["areas"][0]["datas"]:
            pct = abs(float(d.get("cr", 0)))
            if str(d.get("rf")) in ("4", "5"):
                pct = -pct
            out[d["cd"]] = pct
        return out
    except Exception:
        return {}


def _live_pct_span(pct) -> str:
    if pct is None:
        return ""
    color = "#ef4444" if pct > 0 else ("#3b82f6" if pct < 0 else "#888")
    return f' <span style="color:{color};font-weight:700;">{pct:+.2f}%</span>'


def _name_live(name_html: str, pct) -> str:
    """종목명 + 실시간 등락률, -5% 이하 급락이면 형광펜"""
    out = name_html + _live_pct_span(pct)
    if pct is not None and pct <= -5:
        out = f'<span style="background:#fff176;padding:1px 4px;border-radius:3px;">{out}</span>'
    return out


def render_kr_pullback() -> None:
    """신고가 대비 -15% 이내 (시총 5000억↑) — kr-market-close가 15:40 발행. 섹터 블록을 4단 분배."""
    text = _report_text("kr_pullback15.md")
    if text is None:
        st.caption("_아직 업데이트 안 됨_")
        return
    body = re.sub(r"^<!--.*?-->\s*", "", text, flags=re.DOTALL)
    head = re.search(r"📅[^\n]*", body)
    if head:
        st.caption(re.sub(r"</?b>", "", head.group(0)))
    blocks = re.findall(r"(<b>〈[^〉]+〉[^\n]*</b>\n.*?)(?=\n<b>〈|\n총 |\Z)", body, flags=re.DOTALL)
    if not blocks:
        st.caption("조건에 맞는 종목 없음" if "없습니다" in body else "_데이터 파싱 실패_")
        return
    total = re.search(r"총 \d+종목", body)
    if total:
        st.caption(total.group(0))
    pcts = fetch_kr_pcts(tuple(sorted(set(re.findall(r"\((\d{6})\)", body)))))
    blocks = [re.sub(r"(<b>[^<]+</b>)\s*\((\d{6})\)",
                     lambda mm: _name_live(mm.group(1), pcts.get(mm.group(2))), b)
              for b in blocks]
    cols = st.columns(4)
    loads = [0] * 4
    for b in blocks:  # 줄 수 기준으로 가장 짧은 단에 채워 높이 균형
        i = loads.index(min(loads))
        loads[i] += b.count("\n") + 2
        with cols[i]:
            b = re.sub(r"\s*\(\d{6}\)", "", b.strip())
            st.markdown(
                f'<div style="border:1px solid #2a2a2a;border-radius:10px;padding:12px;'
                f'margin-bottom:10px;font-size:0.9rem;line-height:1.6;color:#000;">'
                f'{b.replace(chr(10), "<br>")}</div>',
                unsafe_allow_html=True,
            )


def render_kr_new_high_list() -> None:
    """국내 52주 신고가 — kr_market_close.md에서 섹터별 종목명만 뽑아 한 카드로 (일일 리포트 카드는 그대로)"""
    text = _report_text("kr_market_close.md")
    if text is None:
        st.caption("_아직 업데이트 안 됨_")
        return
    m = re.search(r"📈\s*<b>52주 신고가[^\n]*\n(.*?)(?=\n🚀|\n총 |\Z)", text, flags=re.DOTALL)
    dm = re.search(r"📅\s*([\d-]+)", text)
    if dm:
        st.caption(dm.group(1))
    if not m:
        st.caption("신고가 종목 없음")
        return
    pcts = fetch_kr_pcts(tuple(sorted(set(re.findall(r"\((\d{6})\)", m.group(1))))))
    lines = []
    for sec, items in re.findall(r"<b>〈([^〉]+)〉</b>\n(.*?)(?=\n<b>〈|\Z)", m.group(1), flags=re.DOTALL):
        names = re.findall(r"<b>([^<]+)</b>\s*\((\d{6})\)", items)
        if names:
            lines.append(f"<b>〈{sec}〉</b> " + ", ".join(_name_live(n, pcts.get(c)) for n, c in names))
    st.markdown(
        f'<div style="border:1px solid #2a2a2a;border-radius:10px;padding:12px;'
        f'font-size:0.92rem;line-height:1.7;color:#000;">{"<br>".join(lines)}</div>',
        unsafe_allow_html=True,
    )


def render_kr_op_accel() -> None:
    """영업이익 가속 TOP20 — kr-market-close/op_accel.py가 발행. 섹터별 종목명만 (신고가 카드와 같은 형식)"""
    text = _report_text("kr_op_accel.md")
    if text is None:
        st.caption("_아직 업데이트 안 됨_")
        return
    dm = re.search(r"📅\s*([^\n]+)", text)
    if dm:
        st.caption(html.unescape(dm.group(1)))
    pcts = fetch_kr_pcts(tuple(sorted(set(re.findall(r"\((\d{6})\)", text)))))
    lines = []
    for sec, items in re.findall(r"<b>〈([^〉]+)〉</b>\n(.*?)(?=\n<b>〈|\n총 |\Z)", text, flags=re.DOTALL):
        names = re.findall(r"<b>([^<]+)</b>\s*\((\d{6})\)", items)
        if names:
            lines.append(f"<b>〈{sec}〉</b> " + ", ".join(_name_live(n, pcts.get(c)) for n, c in names))
    if not lines:
        st.caption("조건에 맞는 종목 없음")
        return
    st.markdown(
        f'<div style="border:1px solid #2a2a2a;border-radius:10px;padding:12px;'
        f'font-size:0.92rem;line-height:1.7;color:#000;">{"<br>".join(lines)}</div>',
        unsafe_allow_html=True,
    )


st.subheader("📉 신고가 대비 -15% 이내 (시총 5000억↑)")
render_kr_pullback()
st.markdown("##### 📈 국내 52주 신고가")
render_kr_new_high_list()
_acc = re.search(r"\[중요\] ([^<]+)</b>", _report_text("kr_op_accel.md") or "")
st.markdown(f"##### ‼️ {_acc.group(1) if _acc else '영업이익 가속 TOP20 (시총 5000억↑)'}")
render_kr_op_accel()


def render_cpi_yoy_chart() -> None:
    """미국 CPI YoY(헤드라인·근원) 2024~ — cpi_nowcast.json의 history(FRED 원계열, 발표치 기준)."""
    import altair as alt
    text = _report_text("cpi_nowcast.json")
    hist = (json.loads(text).get("history") if text else None) or []
    if not hist:
        st.caption("_아직 업데이트 안 됨_")
        return
    rows = []
    for h in hist:
        for key, name in (("cpi_yoy", "헤드라인"), ("core_yoy", "근원")):
            rows.append({"월": pd.Timestamp(h["month"] + "-01"), "구분": name, "YoY": h.get(key),
                         "비고": "추정(전년 기준월 보간)" if h.get("est") else "발표치"})
    # null(25.10 셧다운 취소분)은 빼서 선을 이어 그린다 — null을 남기면 선이 끊겨
    # 26.10(전년 기준월 없음)까지 비었을 때 최신 26.11이 외딴 점으로만 찍혔다(2026-12-14)
    df = pd.DataFrame(rows).dropna(subset=["YoY"])
    color = alt.Color("구분:N", scale=alt.Scale(domain=["헤드라인", "근원"], range=["#c8434f", "#3d6fb6"]),
                      legend=alt.Legend(orient="top-left", title=None))
    base = alt.Chart(df).encode(
        x=alt.X("월:T", title=None, axis=alt.Axis(format="%y.%-m", tickCount="month", labelAngle=0)),
        y=alt.Y("YoY:Q", title="YoY (%)", scale=alt.Scale(zero=False)),
        color=color,
    )
    tip = [alt.Tooltip("월:T", format="%Y.%-m"), "구분:N", alt.Tooltip("YoY:Q", format=".1f"), "비고:N"]
    lines = base.mark_line(strokeWidth=2.4).encode(tooltip=tip)
    pts = base.mark_point(size=30, filled=True, strokeWidth=1.8).encode(
        tooltip=tip, shape=alt.value("circle"),
        stroke=alt.Stroke("구분:N", scale=alt.Scale(domain=["헤드라인", "근원"], range=["#c8434f", "#3d6fb6"]),
                          legend=None),
        fill=alt.condition(alt.datum["비고"] == "발표치",
                          alt.Fill("구분:N", scale=alt.Scale(domain=["헤드라인", "근원"], range=["#c8434f", "#3d6fb6"]),
                                   legend=None), alt.value("white")),
        opacity=alt.value(1))
    last = df.sort_values("월").groupby("구분").tail(1)
    labels = alt.Chart(last).mark_text(align="left", dx=6, fontSize=13, fontWeight="bold").encode(
        x="월:T", y="YoY:Q", text=alt.Text("YoY:Q", format=".1f"), color=color)
    target = alt.Chart(pd.DataFrame({"y": [2.0]})).mark_rule(strokeDash=[4, 4], color="#6b7280").encode(y="y:Q")
    st.altair_chart((target + lines + pts + labels).properties(height=320), width="stretch")
    lm = hist[-1]["month"]
    st.caption(f"출처: FRED CPIAUCNS·CPILFENS(원계열, 발표치 YoY 기준) · 최신 {lm} · 점선=연준 목표 2% · "
               "25.10월분 셧다운 통계 취소(건너뜀) · 빈 점=26.10 추정(전년 기준월 없음 → 25.9·25.11 지수 보간)")


def render_ism_chart() -> None:
    """미국 ISM 제조업 PMI·신규주문 2024~ — ism_pmi.json(cpi-nowcast 잡이 나스닥 캘린더에서 수집)."""
    import altair as alt
    text = _report_text("ism_pmi.json")
    hist = (json.loads(text).get("history") if text else None) or []
    if not hist:
        st.caption("_아직 업데이트 안 됨_")
        return
    rows = []
    for h in hist:
        for key, name in (("pmi", "PMI"), ("new_orders", "신규주문")):
            rows.append({"월": pd.Timestamp(h["month"] + "-01"), "구분": name, "지수": h.get(key)})
    df = pd.DataFrame(rows)
    color = alt.Color("구분:N", scale=alt.Scale(domain=["PMI", "신규주문"], range=["#2b2f36", "#e08a2c"]),
                      legend=alt.Legend(orient="top-left", title=None))
    base = alt.Chart(df).encode(
        x=alt.X("월:T", title=None, axis=alt.Axis(format="%y.%-m", tickCount="month", labelAngle=0)),
        y=alt.Y("지수:Q", title="지수", scale=alt.Scale(zero=False)),
        color=color,
    )
    lines = base.mark_line(strokeWidth=2.4, point=alt.OverlayMarkDef(size=18)).encode(
        tooltip=[alt.Tooltip("월:T", format="%Y.%-m"), "구분:N", alt.Tooltip("지수:Q", format=".1f")])
    last = df.dropna().sort_values("월").groupby("구분").tail(1)
    labels = alt.Chart(last).mark_text(align="left", dx=6, fontSize=13, fontWeight="bold").encode(
        x="월:T", y="지수:Q", text=alt.Text("지수:Q", format=".1f"), color=color)
    rule = alt.Chart(pd.DataFrame({"y": [50.0]})).mark_rule(strokeDash=[4, 4], color="#6b7280").encode(y="y:Q")
    # 58~60 형광펜 밴드 (Dave 지정 관심 구간)
    band = alt.Chart(pd.DataFrame({"y": [58.0], "y2": [60.0]})).mark_rect(color="#fff200", opacity=0.45).encode(
        y="y:Q", y2="y2:Q")
    st.altair_chart((band + rule + lines + labels).properties(height=320), width="stretch")
    lh = hist[-1]
    st.caption(f"출처: ISM(나스닥 경제캘린더, 발표 당시 값) · 최신 {lh['month']} · 가격지수 {lh.get('prices')} · 점선=50(확장/위축) · 노란 띠=58~60")


cpi_col, ism_col = st.columns(2)
with cpi_col:
    st.markdown("##### 🇺🇸 미국 CPI YoY")
    render_cpi_yoy_chart()
with ism_col:
    st.markdown("##### 🏭 미국 ISM 제조업")
    render_ism_chart()
st.divider()

# 미국증시 마감시황 한 줄 (us_market_close.md에서 추출)
def extract_us_summary() -> str:
    text = _report_text("us_market_close.md")
    if text is None:
        return ""
    # ━━━ 다음 줄이 요약
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if "━" in line and i + 1 < len(lines):
            return lines[i + 1].strip()
    return ""

us_summary = extract_us_summary()
if us_summary:
    import re as _re
    def _color_pct(m):
        val = m.group(0)
        color = "#ef4444" if val.startswith("+") else "#3b82f6"
        return f'<span style="color:{color};font-weight:700;">{val}</span>'
    colored_summary = _re.sub(r'[+\-]\d+\.\d+%', _color_pct, us_summary)
    st.markdown("<h5 style='margin:10px 0 6px 0;color:#000;'>🇺🇸 미국증시 마감시황</h5>", unsafe_allow_html=True)
    st.markdown(
        f'<div style="padding:10px 14px;border:1px solid #2a2a2a;border-radius:10px;'
        f'font-size:1.0rem;color:#000;font-weight:500;">{colored_summary}</div>',
        unsafe_allow_html=True,
    )
    st.divider()


# 🌐 글로벌 시가총액 TOP30 — 맥미니 global-mcap/fetch.py가 매일 07:10/16:20 발행
GLOBAL_MCAP_KR = {
    "AAPL": "애플", "GOOG": "알파벳(구글)", "MSFT": "마이크로소프트", "NVDA": "엔비디아", "AMZN": "아마존",
    "SPCX": "스페이스X", "ANT": "앤트로픽", "AVGO": "브로드컴", "META": "메타", "TSM": "TSMC",
    "2222.SR": "사우디 아람코", "TSLA": "테슬라", "BRK-B": "버크셔 해서웨이", "LLY": "일라이 릴리",
    "WMT": "월마트", "005930.KS": "삼성전자", "MU": "마이크론", "V": "비자", "JPM": "JP모건", "AMD": "AMD",
    "XOM": "엑슨모빌", "000660.KS": "SK하이닉스", "JNJ": "존슨앤드존슨", "MA": "마스터카드", "CSCO": "시스코",
    "ASML": "ASML", "ABBV": "애브비", "PLTR": "팔란티어", "COST": "코스트코", "601939.SS": "중국건설은행",
    "TCEHY": "텐센트", "PANW": "팔로알토", "CVX": "셰브론", "PG": "P&G", "KO": "코카콜라",
    "601288.SS": "중국농업은행", "688825.SS": "CXMT", "RO.SW": "로슈", "ORCL": "오라클",
    "NFLX": "넷플릭스", "HD": "홈디포", "BAC": "뱅크오브아메리카", "1398.HK": "중국공상은행",
    "BABA": "알리바바", "INTC": "인텔",
}


def render_global_mcap() -> None:
    text = _report_text("global_mcap.json")
    if text is None:
        st.caption("_아직 업데이트 안 됨_")
        return
    d = json.loads(text)
    fx = d.get("usdkrw")

    def _row(r: dict) -> str:
        kr = r["symbol"].endswith((".KS", ".KQ"))
        pct = r.get("pct")
        color = "#888" if not pct else ("#ef4444" if pct > 0 else "#3b82f6")
        won = f"{r['mcap_usd'] * fx / 1e12:,.0f}조" if fx else "—"
        name = html.escape(GLOBAL_MCAP_KR.get(r["symbol"], r["name"]))
        return (
            f'<tr style="border-top:1px solid #eee;{"background:#fff9c4;" if kr else ""}">'
            f'<td style="padding:5px 6px;text-align:right;color:#666;">{r["rank"]}</td>'
            f'<td style="padding:5px 6px;font-weight:700;">{r["flag"]} {name}</td>'
            f'<td style="padding:5px 6px;text-align:right;white-space:nowrap;">${r["mcap_usd"] / 1e12:.2f}T</td>'
            f'<td style="padding:5px 6px;text-align:right;white-space:nowrap;">{won}</td>'
            f'<td style="padding:5px 6px;text-align:right;color:{color};font-weight:700;">'
            f'{"—" if pct is None else f"{pct:+.2f}%"}</td></tr>'
        )

    head = "".join(
        f'<th style="padding:5px 6px;text-align:{a};">{t}</th>'
        for t, a in (("#", "right"), ("기업", "left"), ("시총", "right"), ("원화", "right"), ("등락", "right"))
    )
    rows = d["rows"]
    for i, col in enumerate(st.columns(3)):
        with col:
            st.markdown(
                '<div style="border:1px solid #2a2a2a;border-radius:10px;padding:8px;margin-bottom:10px;'
                'background:#fff;overflow-x:auto;"><table style="width:100%;border-collapse:collapse;'
                f'font-size:0.9rem;color:#000;"><thead><tr style="background:#f3f4f6;">{head}</tr></thead>'
                f'<tbody>{"".join(_row(r) for r in rows[i * 10:i * 10 + 10])}</tbody></table></div>',
                unsafe_allow_html=True,
            )
    fx_txt = f" · 원/달러 {fx:,.1f}" if fx else ""
    st.markdown(
        f'<div style="font-size:0.8rem;color:#666;">{d["fetched_at"][:16].replace("T", " ")} 기준{fx_txt}'
        f' · 등락은 각 시장 최근 거래일 · 삼성전자는 우선주 포함 · 출처 companiesmarketcap'
        f'{_stale_badge(d["fetched_at"])}</div>',
        unsafe_allow_html=True,
    )


st.subheader("🌐 글로벌 시가총액 TOP 30")
render_global_mcap()
st.divider()

# 🏦 CME FedWatch — 12개월 FOMC 금리 경로
# Streamlit Cloud의 IP에서 investing.com이 차단되므로 맥미니에서 미리 fetch한
# reports/fedwatch.json을 읽기. fetcher는 ~/Projects/bumgorae/fedwatch/fetch.py.


@st.cache_data(ttl=300)
def fetch_fedwatch() -> dict:
    """reports/fedwatch.json 로드. 맥미니 fetcher가 주기적으로 업데이트."""
    text = _report_text("fedwatch.json")
    if text is None:
        return {"meetings": [], "updated": "", "baseline_rate": None,
                "error": "fedwatch.json 없음 (맥미니 fetcher 첫 실행 대기)"}
    try:
        return json.loads(text)
    except Exception as e:
        return {"meetings": [], "updated": "", "baseline_rate": None,
                "error": f"{type(e).__name__}: {e}"}


def _rate_low(rng: str) -> float:
    return float(rng.split("-")[0].strip())


def render_fedwatch() -> None:
    data = fetch_fedwatch()
    meetings = data.get("meetings", [])
    if not meetings:
        err = data.get("error", "")
        st.caption(f"_FedWatch 데이터 fetch 실패{(' · ' + err) if err else ''}_")
        return

    baseline = data.get("baseline_rate")
    base_low = _rate_low(baseline) if baseline else None
    updated = data.get("updated", "")
    st.caption(
        f"기준 금리: {baseline}% · {('업데이트 ' + updated + ' · ') if updated else ''}"
        f"출처: CME 30일 Fed Funds 선물 (CNBC 시세 + NY연준 EFFR 자체 계산)"
    )

    # 다음 회의 강조 카드
    nxt = meetings[0]
    top_rng, top_pct = max(nxt["probs"], key=lambda x: x[1])
    direction, color = "동결", "#9ca3af"
    if base_low is not None:
        diff = _rate_low(top_rng) - base_low
        if diff > 0.01:
            direction = f"인상({int(round(diff * 100))}bp)"
            color = "#ef4444"
        elif diff < -0.01:
            direction = f"인하({int(round(abs(diff) * 100))}bp)"
            color = "#3b82f6"
    # 모든 시나리오를 인하/동결/인상 누적
    cut_p = sum(p for r, p in nxt["probs"] if base_low is not None and _rate_low(r) < base_low - 0.01)
    hold_p = sum(p for r, p in nxt["probs"] if base_low is not None and abs(_rate_low(r) - base_low) <= 0.01)
    hike_p = sum(p for r, p in nxt["probs"] if base_low is not None and _rate_low(r) > base_low + 0.01)
    st.markdown(
        f'<div style="padding:14px 18px;border:2px solid {color};border-radius:10px;'
        f'background:#fef9c3;margin-bottom:14px;color:#000;">'
        f'<div style="font-size:0.85rem;color:#444;">다음 FOMC</div>'
        f'<div style="font-size:1.5rem;font-weight:800;">{nxt["date"]}</div>'
        f'<div style="font-size:1.0rem;margin-top:6px;">'
        f'유력 시나리오: <b>{top_rng}%</b> · '
        f'<span style="color:{color};font-weight:800;">{direction} {top_pct:.1f}%</span>'
        f'</div>'
        f'<div style="font-size:0.95rem;margin-top:6px;color:#222;">'
        f'<span style="color:#3b82f6;font-weight:700;">인하 {cut_p:.1f}%</span> · '
        f'<span style="color:#666;font-weight:700;">동결 {hold_p:.1f}%</span> · '
        f'<span style="color:#ef4444;font-weight:700;">인상 {hike_p:.1f}%</span>'
        f'</div></div>',
        unsafe_allow_html=True,
    )

    # 12개월 경로 표
    def _cell(pct: float, color: str) -> str:
        if pct < 0.5:
            return '<td style="text-align:center;color:#bbb;padding:5px 8px;">-</td>'
        return (
            f'<td style="text-align:center;color:{color};font-weight:700;'
            f'padding:5px 8px;">{pct:.1f}%</td>'
        )

    rows_html = []
    for m in meetings:
        probs = m["probs"]
        cut = sum(p for r, p in probs if base_low is not None and _rate_low(r) < base_low - 0.01)
        hold = sum(p for r, p in probs if base_low is not None and abs(_rate_low(r) - base_low) <= 0.01)
        hike = sum(p for r, p in probs if base_low is not None and _rate_low(r) > base_low + 0.01)
        top_r, top_p = max(probs, key=lambda x: x[1])
        fp = f"{m['future_price']:.3f}" if m["future_price"] is not None else "-"
        rows_html.append(
            f'<tr>'
            f'<td style="font-weight:600;color:#000;padding:5px 8px;white-space:nowrap;">{m["date"]}</td>'
            f'<td style="text-align:center;color:#555;padding:5px 8px;">{fp}</td>'
            f'{_cell(cut, "#3b82f6")}'
            f'{_cell(hold, "#666")}'
            f'{_cell(hike, "#ef4444")}'
            f'<td style="color:#000;padding:5px 8px;white-space:nowrap;">'
            f'{top_r}% <span style="color:#888;font-size:0.85rem;">({top_p:.0f}%)</span></td>'
            f'</tr>'
        )
    table_html = (
        f'<table style="width:100%;border-collapse:collapse;font-size:0.92rem;">'
        f'<thead><tr style="background:#f3f4f6;color:#000;">'
        f'<th style="padding:6px 8px;text-align:left;">FOMC</th>'
        f'<th style="padding:6px 8px;">Future</th>'
        f'<th style="padding:6px 8px;color:#3b82f6;">인하</th>'
        f'<th style="padding:6px 8px;color:#666;">동결</th>'
        f'<th style="padding:6px 8px;color:#ef4444;">인상</th>'
        f'<th style="padding:6px 8px;text-align:left;">유력 시나리오</th>'
        f'</tr></thead>'
        f'<tbody>{"".join(rows_html)}</tbody></table>'
    )
    st.markdown(
        f'<div style="border:1px solid #2a2a2a;border-radius:10px;padding:14px;'
        f'background:#fff;overflow-x:auto;">{table_html}</div>',
        unsafe_allow_html=True,
    )


st.subheader("🏦 Fed 금리 경로 (CME FedWatch)")
render_fedwatch()
st.divider()

# 📅 실적 캘린더 — ETF 리더스 위, 영업일 5일치 가로 분할
def render_earnings_md(filename: str) -> None:
    text = _report_text(filename)
    if text is None:
        st.caption("_아직 업데이트 안 됨_")
        return

    body = re.sub(r"^<!--.*?-->\s*", "", text, flags=re.DOTALL)
    body = re.sub(r"^📅[^\n]*\n", "", body)
    m = re.search(r"^기준:[^\n]*", body, flags=re.MULTILINE)
    as_of = m.group(0) if m else ""
    body = re.sub(r"^기준:[^\n]*\n", "", body)
    body = re.sub(r"^━+\n", "", body)

    if as_of:
        st.caption(as_of)

    # 날짜 블록 앞에 "📛"-prefixed 특수 섹션 (예: 지난 판단일 미해제) 추출
    special_re = re.compile(
        r"<b>(📛[^<\n]+)</b>\n(.*?)(?=\n<b>(?:\d{2}/\d{2}|📛)|\Z)",
        re.DOTALL,
    )
    specials = [(mm.group(1), mm.group(2).strip()) for mm in special_re.finditer(body)]
    for header, content in specials:
        rendered = content.replace("\n", "<br>")
        st.markdown(
            f'<div style="border:1px solid #b22;border-radius:10px;padding:12px;'
            f'background:#fff5f5;font-size:0.88rem;line-height:1.55;color:#000;'
            f'margin-bottom:10px;"><b>{header}</b><br>{rendered}</div>',
            unsafe_allow_html=True,
        )

    block_re = re.compile(
        r"<b>(\d{2}/\d{2}\s*\([월화수목금토일]\)\s*·\s*\d+(?:종목|건))</b>\n(.*?)(?=\n<b>\d{2}/\d{2}|\Z)",
        re.DOTALL,
    )
    blocks = [(mm.group(1), mm.group(2).strip()) for mm in block_re.finditer(body)]
    if not blocks:
        if not specials:
            st.caption("_데이터 파싱 실패_")
        return

    cols = st.columns(len(blocks))
    for col, (header, content) in zip(cols, blocks):
        with col:
            st.markdown(f"#### {header}")
            rendered = content.replace("\n", "<br>")
            st.markdown(
                f'<div style="border:1px solid #2a2a2a;border-radius:10px;padding:12px;'
                f'font-size:0.88rem;line-height:1.55;color:#000;'
                f'max-height:480px;overflow-y:auto;">'
                f'{rendered}</div>',
                unsafe_allow_html=True,
            )


def _yf_suffix(market: str) -> str:
    return ".KQ" if market == "코스닥" else ".KS"


@st.cache_data(ttl=20, show_spinner=False)
def _fetch_live_prices(tickers: tuple[str, ...]) -> dict[str, float]:
    """네이버 금융 polling API로 한국 종목 실시간 가격 fetch (20초 cache).
    yfinance는 한국 시장 stale data 자주 발생 → 네이버가 closePriceRaw로 정확.
    """
    import urllib.request, json

    if not tickers:
        return {}

    def _one(t: str):
        code = t.split(".")[0]
        try:
            req = urllib.request.Request(
                f"https://polling.finance.naver.com/api/realtime/domestic/stock/{code}",
                headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.naver.com/"},
            )
            data = json.loads(urllib.request.urlopen(req, timeout=5).read().decode())
            d = data["datas"][0]
            return t, float(d["closePriceRaw"])
        except Exception:
            return t, None

    # Streamlit Cloud(py3.14) 스레드 한도 회피 — 순차 처리(각 함수에 cache 있음)
    out: dict[str, float] = {}
    for t, v in map(_one, tickers):
        if v is not None:
            out[t] = v
    return out


@st.fragment(run_every=f"{REFRESH_SEC}s")
def render_kr_market_alert() -> None:
    text = _report_text("kr_market_alert.json")
    if text is None:
        st.caption("_아직 업데이트 안 됨_")
        return
    payload = json.loads(text)
    records = payload.get("alerts", [])
    fetched_at = payload.get("fetched_at", "")
    if not records:
        st.caption("_지정 종목 없음_")
        return

    # 종목별 ticker 만들고 실시간 현재가 일괄 fetch
    tickers = tuple(sorted({
        f'{r["stock_code"]}{_yf_suffix(r.get("market", ""))}'
        for r in records if r.get("stock_code")
    }))
    live_prices = _fetch_live_prices(tickers)
    from datetime import timedelta as _td_alert
    live_at_kst = (datetime.utcnow() + _td_alert(hours=9)).strftime("%H:%M:%S KST")
    st.caption(
        f"임계가 산출: {fetched_at[:16].replace('T', ' ')} · "
        f"현재가 실시간({live_at_kst}, {REFRESH_SEC}초마다 자동 갱신) · 출처: KRX KIND + 네이버 금융"
    )

    # 실시간 가격으로 is_at_risk 재계산
    for r in records:
        code = r.get("stock_code")
        if not code:
            r["live_price"] = None
            r["live_at_risk"] = r.get("is_at_risk")
            continue
        t = f"{code}{_yf_suffix(r.get('market', ''))}"
        live = live_prices.get(t)
        r["live_price"] = live
        thr = r.get("threshold_price")
        if live and thr:
            r["live_at_risk"] = live >= thr
        else:
            r["live_at_risk"] = r.get("is_at_risk")

    today = datetime.now().date()
    type_emoji = {"투자주의": "🟡", "투자경고": "🟠", "투자위험": "🔴"}

    def _render_item(r: dict, jd_str: str = "") -> str:
        emoji = type_emoji.get(r.get("alert_type"), "🟠")
        name = r.get("stock_name", "")
        code = r.get("stock_code") or "------"
        thr = r.get("threshold_price")
        cur = r.get("live_price") or r.get("current_price")
        risk = r.get("live_at_risk")
        bd = r.get("threshold_breakdown") or {}
        binding = bd.get("binding", "")
        bd_tag = f' <i>[{binding}]</i>' if binding else ""

        if r.get("alert_type") == "투자주의":
            body = f"현재 {cur:,.0f}원 · 1영업일 후 자동해제" if cur else "1영업일 후 자동해제"
        elif thr and cur:
            risk_tag = "⚠️미해제" if risk else "✅해제가능"
            body = f"해제임계 {thr:,.0f}원 / 현재 {cur:,.0f}원 {risk_tag}{bd_tag}"
        else:
            body = f"가격 N/A ({r.get('price_error') or '실시간 수집 실패'})"
        prefix = f"[{jd_str} 판단] " if jd_str else ""
        return f"{emoji} <b>{name}</b> ({code}) {prefix}{body}"

    # 지난 판단일 미해제
    past = []
    for r in records:
        try:
            jd = datetime.strptime(r["judgment_date"], "%Y-%m-%d").date()
        except Exception:
            continue
        if jd < today and r.get("alert_type") != "투자주의":
            past.append((jd, r))
    if past:
        past.sort(key=lambda t: (not bool(t[1].get("live_at_risk")), -t[0].toordinal()))
        lines = [_render_item(r, jd.strftime("%m/%d")) for jd, r in past]
        st.markdown(
            f'<div style="border:1px solid #b22;border-radius:10px;padding:12px;'
            f'background:#fff5f5;font-size:0.88rem;line-height:1.55;color:#000;'
            f'margin-bottom:10px;"><b>📛 지난 판단일 미해제 · {len(past)}건</b><br>'
            + "<br>".join(lines) + "</div>",
            unsafe_allow_html=True,
        )

    # 향후 5영업일 캘린더 (주말만 skip — 휴장일 캘린더는 fetcher가 채워주는 데이터로 충분)
    from datetime import timedelta as _td
    days: list = []
    d = today
    while len(days) < 5:
        if d.weekday() < 5:
            days.append(d)
        d += _td(days=1)

    by_day: dict = {d: [] for d in days}
    for r in records:
        try:
            jd = datetime.strptime(r["judgment_date"], "%Y-%m-%d").date()
        except Exception:
            continue
        if jd in by_day:
            by_day[jd].append(r)

    weekday_kr = ["월", "화", "수", "목", "금", "토", "일"]
    cols = st.columns(len(days))
    for col, d in zip(cols, days):
        items = by_day[d]
        items.sort(key=lambda r: (
            not bool(r.get("live_at_risk")),
            r.get("alert_type", ""),
            r.get("stock_code") or "",
        ))
        header = f"{d.strftime('%m/%d')} ({weekday_kr[d.weekday()]}) · {len(items)}건"
        with col:
            st.markdown(f"#### {header}")
            body_html = (
                "<br>".join(_render_item(r) for r in items)
                if items else "<i>해당 종목 없음</i>"
            )
            st.markdown(
                f'<div style="border:1px solid #2a2a2a;border-radius:10px;padding:12px;'
                f'font-size:0.88rem;line-height:1.55;color:#000;'
                f'max-height:480px;overflow-y:auto;">{body_html}</div>',
                unsafe_allow_html=True,
            )


st.subheader("🚨 시장경보 종목 해제 판단 캘린더")
render_kr_market_alert()
st.divider()

st.subheader("📅 한국 실적 캘린더")
render_earnings_md("kr_earnings_calendar.md")
st.divider()

st.subheader("📅 미국 실적 캘린더")
render_earnings_md("earnings_calendar.md")
st.divider()

st.subheader("📈 미국 경제지표 캘린더")
render_earnings_md("us_econ_calendar.md")
st.divider()

# 🌍 ETF 리더스 — 미국증시 마감시황 아래, 전체 너비, 섹션 가로 분할
st.subheader("🌍 ETF 리더스 — 주도 국가·섹터")


def render_etf_leaders() -> None:
    text = _report_text("etf_leaders.md")
    if text is None:
        st.caption("_아직 업데이트 안 됨_")
        return

    body = re.sub(r"^<!--.*?-->\s*", "", text, flags=re.DOTALL)
    body = re.sub(r"^🌍[^\n]*\n", "", body)
    m = re.search(r"📅[^\n]*", body)
    as_of = m.group(0) if m else ""
    body = re.sub(r"^📅[^\n]*\n", "", body)
    body = re.sub(r"^━+\n", "", body)

    lines = body.split("\n")
    summary_lines: list[str] = []
    i = 0
    while i < len(lines) and lines[i].strip():
        summary_lines.append(lines[i])
        i += 1
    rest = "\n".join(lines[i:]).lstrip("\n")

    if as_of:
        st.caption(as_of)
    if summary_lines:
        st.markdown(
            f'<div style="padding:10px 14px;border:1px solid #2a2a2a;border-radius:10px;'
            f'font-size:1.0rem;color:#000;line-height:1.8;margin-bottom:14px;">'
            + "<br>".join(summary_lines)
            + "</div>",
            unsafe_allow_html=True,
        )

    section_re = re.compile(
        r"<b>(🌐[^<]+|🇺🇸[^<]+|🇰🇷[^<]+)</b>\n(.*?)(?=\n<b>(?:🌐|🇺🇸|🇰🇷)|\Z)",
        re.DOTALL,
    )
    sections = [(mm.group(1).strip(), mm.group(2).strip()) for mm in section_re.finditer(rest)]
    if not sections:
        return

    cols = st.columns(len(sections))
    for col, (title, content) in zip(cols, sections):
        with col:
            st.markdown(f"#### {title}")
            rendered = content.replace("\n", "<br>")
            st.markdown(
                f'<div style="border:1px solid #2a2a2a;border-radius:10px;padding:14px;'
                f'font-size:0.95rem;line-height:1.7;color:#000;">'
                f'{rendered}</div>',
                unsafe_allow_html=True,
            )


render_etf_leaders()
st.divider()

# 일일 리포트 (3단)
st.subheader("📰 일일 리포트")
REPORT_FILES = [
    ("🇰🇷 국내증시 마감시황", "kr_market_close.md"),
    ("🐳 범고래 패턴 스크리닝", "bumgorae.md"),
    ("🇺🇸 미국증시 마감시황", "us_market_close.md"),
]

def load_report(fname: str) -> str:
    text = _report_text(fname)
    return text if text is not None else "_아직 업데이트 안 됨_"


KR_LINE_RE = re.compile(r'<b>([^<]+)</b>\s*\((\d{6})\)')
US_LINE_RE = re.compile(r'<b>([A-Z]{1,5})</b>\s+[A-Z]')
US_FULL_LINE_RE = re.compile(r'(<b>([A-Z]{1,5})</b>\s+[A-Z][^\n]*)')


@st.cache_data(ttl=300)
def fetch_kr_today_ohlc(codes: tuple) -> dict:
    """오늘 한국 종목 OHLC (네이버 차트 API) - yfinance 당일 미반영 보강용"""
    if not codes:
        return {}
    from datetime import date
    import urllib.request
    import json as _json

    today = date.today().strftime("%Y%m%d")
    start_dt, end_dt = f"{today}0000", f"{today}2359"

    def _fetch(code: str):
        url = (
            f"https://api.stock.naver.com/chart/domestic/item/{code}/day"
            f"?startDateTime={start_dt}&endDateTime={end_dt}"
        )
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            raw = urllib.request.urlopen(req, timeout=3).read()
            data = _json.loads(raw)
            if not data:
                return code, None
            row = data[-1]
            if str(row.get("localDate")) != today:
                return code, None
            return code, (
                float(row["openPrice"]),
                float(row["highPrice"]),
                float(row["lowPrice"]),
                float(row["closePrice"]),
            )
        except Exception:
            return code, None

    # Streamlit Cloud(py3.14) 스레드 한도 회피 — 순차 처리
    out: dict[str, tuple[float, float, float, float]] = {}
    for code, ohlc in map(_fetch, codes):
        if ohlc:
            out[code] = ohlc
    return out


@st.cache_data(ttl=600)
def fetch_kr_ytd(codes: tuple) -> dict:
    """한국 종목코드 리스트 → {code: [(o,h,l,c), ...]} (yfinance YTD + 네이버 당일 보강)"""
    if not codes:
        return {}
    from datetime import date
    start = f"{date.today().year}-01-01"
    today_str = date.today().strftime("%Y%m%d")
    result: dict[str, list[tuple[float, float, float, float]]] = {}
    last_date: dict[str, str] = {}

    def _batch(suffix: str, targets: list[str]) -> None:
        if not targets:
            return
        symbols = [f"{c}.{suffix}" for c in targets]
        try:
            df = yf.download(
                symbols, start=start, progress=False,
                auto_adjust=True, threads=True, group_by="ticker",
            )
        except Exception:
            return
        if df is None or df.empty:
            return
        for c in targets:
            sym = f"{c}.{suffix}"
            try:
                if isinstance(df.columns, pd.MultiIndex):
                    if sym not in df.columns.get_level_values(0):
                        continue
                    sub = df[sym][["Open", "High", "Low", "Close"]].dropna()
                else:
                    sub = df[["Open", "High", "Low", "Close"]].dropna()
                if len(sub) >= 2:
                    result[c] = [
                        (float(o), float(h), float(l), float(cl))
                        for o, h, l, cl in sub.itertuples(index=False, name=None)
                    ]
                    last_date[c] = sub.index[-1].strftime("%Y%m%d")
            except Exception:
                continue

    _batch("KS", list(codes))
    _batch("KQ", [c for c in codes if c not in result])

    # yfinance 당일 미반영 종목은 네이버 API로 오늘 봉 append
    missing = tuple(c for c in result if last_date.get(c) != today_str)
    if missing:
        today_data = fetch_kr_today_ohlc(missing)
        for c, ohlc in today_data.items():
            result[c].append(ohlc)

    return result


def make_candlestick(ohlc: list[tuple[float, float, float, float]]) -> str:
    """OHLC 리스트 → 인라인 SVG 캔들차트 (한국식: 양봉=빨강/음봉=파랑)"""
    if not ohlc or len(ohlc) < 2:
        return ""
    w, h, pad = 280, 90, 3
    lows = [x[2] for x in ohlc]
    highs = [x[1] for x in ohlc]
    lo, hi = min(lows), max(highs)
    rng = (hi - lo) or 1.0
    n = len(ohlc)
    slot = (w - 2 * pad) / n
    body_w = max(1.2, slot * 0.7)

    def y(v: float) -> float:
        return h - pad - (h - 2 * pad) * (v - lo) / rng

    first_close = ohlc[0][3]
    last_close = ohlc[-1][3]
    ytd_pct = (last_close / first_close - 1) * 100
    ytd_color = "#ef4444" if ytd_pct >= 0 else "#3b82f6"

    parts = []
    for i, (o, hv, lv, c) in enumerate(ohlc):
        cx = pad + slot * (i + 0.5)
        up = c >= o
        color = "#ef4444" if up else "#3b82f6"
        # 심지
        parts.append(
            f'<line x1="{cx:.1f}" y1="{y(hv):.1f}" x2="{cx:.1f}" y2="{y(lv):.1f}" '
            f'stroke="{color}" stroke-width="0.7"/>'
        )
        # 몸통
        top = y(max(o, c))
        bot = y(min(o, c))
        bh = max(1.0, bot - top)
        parts.append(
            f'<rect x="{cx - body_w / 2:.1f}" y="{top:.1f}" '
            f'width="{body_w:.1f}" height="{bh:.1f}" fill="{color}"/>'
        )
    svg = "".join(parts)
    return (
        f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        f'style="vertical-align:middle;">{svg}</svg>'
        f'<span style="font-size:0.75rem;color:{ytd_color};font-weight:600;'
        f'margin-left:3px;">YTD {ytd_pct:+.1f}%</span>'
    )


@st.cache_data(ttl=3600)
def fetch_us_ytd(tickers: tuple) -> dict:
    """미국 티커 리스트 → {ticker: [(o,h,l,c), ...]} (yfinance YTD 일봉 OHLC, 배치)"""
    if not tickers:
        return {}
    from datetime import date
    start = f"{date.today().year}-01-01"
    result: dict[str, list[tuple[float, float, float, float]]] = {}
    try:
        df = yf.download(
            list(tickers), start=start, progress=False,
            auto_adjust=True, threads=True, group_by="ticker",
        )
    except Exception:
        return result
    if df is None or df.empty:
        return result
    for t in tickers:
        try:
            if isinstance(df.columns, pd.MultiIndex):
                if t not in df.columns.get_level_values(0):
                    continue
                sub = df[t][["Open", "High", "Low", "Close"]].dropna()
            else:
                sub = df[["Open", "High", "Low", "Close"]].dropna()
            if len(sub) >= 2:
                result[t] = [
                    (float(o), float(h), float(l), float(c))
                    for o, h, l, c in sub.itertuples(index=False, name=None)
                ]
        except Exception:
            continue
    return result


@st.cache_data(ttl=60)
def fetch_us_pcts(tickers: tuple) -> dict:
    """미국 티커 리스트 → {ticker: pct} (Stooq)"""
    if not tickers:
        return {}
    import urllib.request
    out = {}
    syms = ",".join(t.lower() + ".us" for t in tickers)
    url = f"https://stooq.com/q/l/?s={syms}&f=sd2t2ohlcvp&h&e=csv"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        text = urllib.request.urlopen(req, timeout=5).read().decode().strip()
        lines = text.splitlines()[1:]
        for line in lines:
            row = line.split(",")
            if len(row) < 9 or row[1] == "N/D":
                continue
            try:
                last = float(row[6])
                prev = float(row[8])
                if prev:
                    sym = row[0].replace(".US", "").upper()
                    out[sym] = (last / prev - 1) * 100
            except ValueError:
                continue
    except Exception:
        pass
    return out


KR_SIDEWAYS_BLOCK_RE = re.compile(
    r'<b>[^<]+</b>\s*\((\d{6})\)(.*?)(?=<b>[^<]+</b>\s*\(\d{6}\)|\Z)',
    re.DOTALL,
)
KR_SIDEWAYS_DAYS_RE = re.compile(r'횡보[:：]\s*(\d+)\s*일')


def parse_kr_sideways(content: str) -> dict[str, int]:
    """범고래 리포트의 '횡보: N일' 파싱 → {code: days}"""
    out: dict[str, int] = {}
    for m in KR_SIDEWAYS_BLOCK_RE.finditer(content):
        code, block = m.group(1), m.group(2)
        dm = KR_SIDEWAYS_DAYS_RE.search(block)
        if dm:
            out[code] = int(dm.group(1))
    return out


def annotate_kr(content: str) -> str:
    """한국 종목: 종목명 | 실시간수익률 | 횡보일수 | YTD 캔들차트 + 신규 형광펜"""
    pairs = list(set(KR_LINE_RE.findall(content)))
    if not pairs:
        return content
    codes = tuple({code for _, code in pairs})
    code_to_pct = fetch_kr_pcts(codes)
    code_to_ytd = fetch_kr_ytd(codes)
    code_to_sideways = parse_kr_sideways(content)

    def repl(m):
        name, code = m.group(1), m.group(2)
        out = m.group(0)
        if code in code_to_pct:
            pct = code_to_pct[code]
            color = "#ef4444" if pct > 0 else ("#3b82f6" if pct < 0 else "#888")
            out += f' <span style="color:{color};font-weight:700;">실시간 {pct:+.2f}%</span>'
        if code in code_to_sideways:
            out += (
                f' <span style="color:#555;font-weight:600;'
                f'background:#eef2ff;padding:1px 6px;border-radius:4px;'
                f'font-size:0.85rem;">횡보 {code_to_sideways[code]}일</span>'
            )
        if code in code_to_ytd:
            out += "<br>" + make_candlestick(code_to_ytd[code])
        return out

    content = KR_LINE_RE.sub(repl, content)
    # 종목코드 (000000) 제거
    content = re.sub(r'\s*\(\d{6}\)', '', content)
    # 🟡 신규 종목 → 노란 형광펜 배경
    content = re.sub(
        r'🟡\s*<b>',
        '<span style="background:#fff176;padding:1px 4px;border-radius:3px;">🆕</span> <b>',
        content
    )
    return content


def annotate_us(content: str) -> str:
    """미국 종목: 종목명 줄 | 실시간수익률 → 다음 줄에 YTD 캔들차트"""
    tickers = list({m.group(2) for m in US_FULL_LINE_RE.finditer(content)})
    if not tickers:
        return content
    pcts = fetch_us_pcts(tuple(tickers))
    ohlc = fetch_us_ytd(tuple(tickers))

    def repl(m):
        full_line, ticker = m.group(1), m.group(2)
        out = full_line
        if ticker in pcts:
            pct = pcts[ticker]
            color = "#ef4444" if pct > 0 else ("#3b82f6" if pct < 0 else "#888")
            out += f' <span style="color:{color};font-weight:700;">실시간 {pct:+.2f}%</span>'
        if ticker in ohlc:
            out += "<br>" + make_candlestick(ohlc[ticker])
        return out

    return US_FULL_LINE_RE.sub(repl, content)


NEW_HIGH_RE = re.compile(
    r'📈\s*<b>52주 신고가[^\n]*\n.*?(?=\n🚀|\n총 |\Z)', re.DOTALL,
)
REPORT_DATE_RE = re.compile(r'📅\s*([\d-]+)')


def split_new_high(content: str) -> tuple[str, str]:
    """마감시황 리포트 → (52주 신고가 섹션, 나머지). 섹션 없으면 ('', 원문)"""
    m = NEW_HIGH_RE.search(content)
    if not m:
        return "", content
    rest = content[:m.start()] + content[m.end():]
    return m.group(0).strip(), re.sub(r'\n{3,}', '\n\n', rest)


def annotate_report(content: str, kind: str) -> str:
    """kind: kr(한국 종목 주석) / us(미국 종목 주석)"""
    if kind == "kr":
        # 종목 간 한 줄 띄우기 (차트 때문에 조밀해 보여서)
        content = re.sub(r'\n(\s*<b>[^<]+</b>\s*\(\d{6}\))', r'\n\n\1', content)
        return annotate_kr(content)
    content = re.sub(r'\n(\s*<b>[A-Z]{1,5}</b>\s+[A-Z])', r'\n\n\1', content)
    return annotate_us(content)


def render_report_card(content: str) -> None:
    # 텔레그램 HTML(<b>) 그대로 렌더, 줄바꿈은 <br>로 변환
    rendered = content.replace("\n", "<br>")
    st.markdown(
        f'<div style="border:1px solid #2a2a2a;border-radius:10px;padding:14px;'
        f'font-size:1.05rem;line-height:1.7;color:#000;">'
        f'{rendered}</div>',
        unsafe_allow_html=True,
    )


reports = {fname: load_report(fname) for _, fname in REPORT_FILES}
kr_high, reports["kr_market_close.md"] = split_new_high(reports["kr_market_close.md"])
us_high, reports["us_market_close.md"] = split_new_high(reports["us_market_close.md"])


def _new_high_part(flag: str, src: str, section: str, kind: str) -> str:
    """신고가 카드의 국가별 블록: 헤더(국기+리포트 날짜) + 종목"""
    dm = REPORT_DATE_RE.search(_report_text(src) or "")
    date = f" ({dm.group(1)})" if dm else ""
    if not section:
        return f"{flag} <b>52주 신고가</b>{date}\n신고가 종목 없음"
    head, _, body = section.partition("\n")
    return f"{flag} {head.replace('📈', '').strip()}{date}\n" + annotate_report(body, kind)


report_cols = st.columns(4)
for col, (title, fname) in zip(report_cols, REPORT_FILES):
    with col:
        st.markdown(f"#### {title}")
        kind = "us" if "us_market_close" in fname else "kr"
        render_report_card(annotate_report(reports[fname], kind))
with report_cols[3]:
    # 52주 신고가 — 국내/미국 마감시황 리포트에서 분리해 한 카드로
    st.markdown("#### 📈 52주 신고가")
    render_report_card(
        _new_high_part("🇰🇷", "kr_market_close.md", kr_high, "kr")
        + "\n━━━━━━━━━━━━━━━\n"
        + _new_high_part("🇺🇸", "us_market_close.md", us_high, "us")
    )

st.divider()


st.caption("데이터: Yahoo Finance · 지연 시세일 수 있음")
