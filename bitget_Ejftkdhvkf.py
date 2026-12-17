# -*- coding: utf-8 -*-
# =========================================================
#  비트겟 떨사오팔 봇 — 수강생 배포용
# =========================================================
#  ※ 이 파일은 배포 버전입니다. (선생님 운영 서버본 기준)
#  ※ 시세·지표는 LS증권에서 읽고, 주문은 비트겟 USDT 무기한선물로 나갑니다.
#     그래서 LS 앱키와 비트겟 API 키가 ★둘 다★ 필요합니다.
#
#  [ 서버에 올릴 파일 ]
#   /var/autobot/bitget_Ejftkdhvkf/ 에 아래를 함께 올리세요.
#     - 비트겟떨사오팔_배포용.py   ← 이 파일
#     - LS공통모듈 폴더 안의 모든 .py
#         · LS_Common_new.py
#         · LS_API_Helper_US_new.py
#         · LS_API_Helper_KR_new.py
#         · telegram_alert.py
#         · bitget_keys.py
#
#  [ 사용 전 반드시 확인 ]
#   1) bitget_keys.py 를 열어 본인 비트겟 API 키를 넣으세요.
#      비워 두면 봇이 시작 즉시 멈춥니다(주문 안 나감). 발급 방법은 그 파일에 있습니다.
#         chmod 600 /var/autobot/bitget_Ejftkdhvkf/bitget_keys.py
#   2) telegram_alert.py 를 열어 본인 TOKEN / CHAT_ID 를 넣으세요.
#   3) myLS_StockInfo.yaml 에 본인의 LS 앱키·앱시크릿을 넣고
#      ★홈 디렉터리(/home/ec2-user)★ 에 두세요.
#      공통모듈이 ./myLS_StockInfo.yaml 상대경로로 읽기 때문에
#      반드시 홈에서 실행해야 합니다.
#         cd ~ && python3 -u /var/autobot/bitget_Ejftkdhvkf/비트겟떨사오팔_배포용.py
#      크론탭도 홈에서 돌아야 조건이 같습니다.
#   4) LS 계좌 모드가 SetChangeMode("REAL") 로 되어 있습니다.
#      본인 yaml 의 키 접두사(REAL_APP_KEY 등)와 맞추거나 바꾸세요.
#   5) 투자금은 배포본 기본값으로 낮춰 두었습니다.
#      → INITIAL_INVEST_USDT = 10 USDT (SOXL 최소주문 5의 2배)
#      ※ 비트겟 최소 주문금액은 5 USDT 입니다. 그 아래로 낮추면 주문이 거부됩니다.
#   6) 매매기록 엑셀 경로: /var/autobot/bitget_Ejftkdhvkf/비트겟떨사오팔_매매기록.xlsx
#   7) 거래 종목: SOXL
#
#  [ 이 봇의 기록 방식 ]
#   - 주문 접수 후 실제 체결가/체결수량을 조회해 엑셀에 기록합니다.
#   - 지정가가 제한시간 안에 체결되지 않으면 주문을 취소하고 알립니다.
#   - 매수·매도가 되지 않은 경우에도 그 사유(조건 미충족 내역)를 텔레그램으로 보냅니다.
#
#  [ 면책 ]
#   레버리지 선물 거래는 원금 전액 손실이 가능합니다.
#   투자 판단과 그 결과에 대한 책임은 사용자 본인에게 있습니다.
#   반드시 소액으로 충분히 검증한 뒤 사용하세요.
# =========================================================
import time
from datetime import datetime, timezone, timedelta
import pandas as pd
import pprint
import os
import json
import tempfile

import telegram_alert

# ✅ 데이터 조회/주문 모두 LS 사용
import LS_Common_new as LsCommon
import LS_API_Helper_US_new as LsiUS

# =========================
# ✅ Bitget 선물 주문 인프라 (신호=LS / 주문=Bitget / 엑셀=실체결값)
# =========================
import ccxt
from zoneinfo import ZoneInfo

# --- 시간 기준: 한국시간(KST) 및 미국동부시간(US_EASTERN, 썸머타임 자동 반영) ---
KST = ZoneInfo("Asia/Seoul")
US_EASTERN = ZoneInfo("America/New_York")
DAILY_CHECK_ET_HOUR = 15    # 미국 정규장 마감(16:00 ET) 4분 전 시각(시)
DAILY_CHECK_ET_MINUTE = 56  # 미국 정규장 마감(16:00 ET) 4분 전 시각(분)

# --- 미국 정규장 마감 시각 하이브리드 판별 (pandas_market_calendars + 표준 라이브러리 폴백 + 일일 파일 캐시) ---
US_EARLY_CLOSE_OVERRIDES = {}  # 돌발 임시 조기폐장 수동 지정 예: {"2026-12-31": (13, 0)}
_US_CLOSE_CACHE_PATH = os.path.join(tempfile.gettempdir(), "us_market_close_cache.json")
_US_CLOSE_MEM_CACHE = {}


def _get_us_market_close_et_rule(target_date):
    """표준 라이브러리 기반 NYSE 정례 조기폐장(13:00 ET) 폴백 규칙."""
    wd = target_date.weekday()
    if wd >= 5:
        return None
    ds = target_date.isoformat()
    if ds in US_EARLY_CLOSE_OVERRIDES:
        return tuple(US_EARLY_CLOSE_OVERRIDES[ds])
    # 1) 독립기념일 전날 (7/3 평일 월~목), 2) 블랙 프라이데이 (11월 넷째 주 금요일), 3) 크리스마스 이브 (12/24 평일 월~목)
    if (
        (target_date.month == 7 and target_date.day == 3 and wd < 4)
        or (target_date.month == 11 and wd == 4 and 23 <= target_date.day <= 29)
        or (target_date.month == 12 and target_date.day == 24 and wd < 4)
    ):
        return (13, 0)
    return (16, 0)


def get_us_market_close_et(target_date=None):
    """미국 정규장 마감 시각(ET (hour, minute)) 반환. 휴장일/주말은 None."""
    if target_date is None:
        target_date = datetime.now(US_EASTERN).date()
    elif isinstance(target_date, datetime):
        target_date = target_date.date()
    if target_date.weekday() >= 5:
        return None

    ds = target_date.isoformat()
    if ds in US_EARLY_CLOSE_OVERRIDES:
        return tuple(US_EARLY_CLOSE_OVERRIDES[ds])
    if ds in _US_CLOSE_MEM_CACHE:
        val = _US_CLOSE_MEM_CACHE[ds]
        return tuple(val) if val is not None else None

    file_cache = {}
    try:
        if os.path.exists(_US_CLOSE_CACHE_PATH):
            with open(_US_CLOSE_CACHE_PATH, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    file_cache = loaded
            if ds in file_cache and isinstance(file_cache[ds], dict) and "close" in file_cache[ds]:
                val = file_cache[ds]["close"]
                res = tuple(val) if val is not None else None
                _US_CLOSE_MEM_CACHE[ds] = res
                return res
    except Exception:
        file_cache = {}

    try:
        import pandas_market_calendars as mcal
        nyse = mcal.get_calendar("NYSE")
        sched = nyse.schedule(start_date=ds, end_date=ds)
        if sched.empty:
            result = None
        else:
            close_dt = sched.iloc[0]["market_close"].tz_convert(US_EASTERN)
            result = (int(close_dt.hour), int(close_dt.minute))
        source = "pmc"
    except Exception:
        result = _get_us_market_close_et_rule(target_date)
        source = "rule"

    _US_CLOSE_MEM_CACHE[ds] = result
    try:
        file_cache[ds] = {"close": list(result) if result is not None else None, "source": source}
        if len(file_cache) > 30:
            for old_k in sorted(file_cache.keys())[:-30]:
                file_cache.pop(old_k, None)
        with open(_US_CLOSE_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(file_cache, f)
    except Exception:
        pass
    return result


def get_daily_check_et_hour(now_et=None):
    """당일 미국 정규장 마감 4분 전 기준 시각(시, 정규장 15 / 조기폐장 12) 반환. 휴장일은 None."""
    if now_et is None:
        now_et = datetime.now(US_EASTERN)
    close_et = get_us_market_close_et(now_et.date())
    return (close_et[0] - 1) if close_et is not None else None

# [구글 시트 연동 로거 추가]
from sheets_logger import SheetsLogger
sheet_logger = SheetsLogger(
    # webhook_url / auth_token 은 환경변수 GSHEET_WEBHOOK_URL / GSHEET_AUTH_TOKEN 에서 읽습니다 (소스에 하드코딩 금지)
    strategy_name="떨사오팔",
    exchange="Bitget"
)

# --- 비트겟 API (본인 키로 교체) ---

#   키는 서버의 /var/autobot/bitget_Ejftkdhvkf/bitget_keys.py 에서 읽는다.
#   Grid_Bitget.py / 비트겟V3.py 가 쓰는 것과 동일한 키이며, 같은 계정을 쓴다.
#   ★ 저장소·배포본에는 키를 두지 않는다. bitget_keys.py 는 서버 전용(600).
#     이 파일이 없으면 아래 플레이스홀더가 남아 검증 함수가
#     "설정되지 않았습니다" 로 즉시 걸러낸다.
try:
    from bitget_keys import BITGET_API_KEY, BITGET_SECRET, BITGET_PASSPHRASE
except ImportError:
    BITGET_API_KEY = "여기에_API_KEY"
    BITGET_SECRET = "여기에_SECRET"
    BITGET_PASSPHRASE = "여기에_PASSPHRASE"
BITGET_API_KEY = BITGET_API_KEY.strip()
BITGET_SECRET = BITGET_SECRET.strip()
BITGET_PASSPHRASE = BITGET_PASSPHRASE.strip()

# --- 심볼 (SOXL 선물) ---
BITGET_SYMBOL_CANDIDATES = ["SOXL/USDT:USDT", "SOXLUSDT"]

# --- 선물/지정가 파라미터 ---
MARGIN_MODE = "cross"
POSITION_SIDE = "long"
USE_LIMIT_ORDER = True
BUY_LIMIT_PRICE_MULTIPLIER = 1.008
SELL_LIMIT_PRICE_MULTIPLIER = 0.992
ORDER_WAIT_SEC = 2
ORDER_CHECK_COUNT = 5

# --- 실체결 회수 파라미터 ---
FILL_FETCH_RETRIES = 5
FILL_FETCH_DELAY = 0.5

def validate_api_strings():
    for name, value in {"API_KEY": BITGET_API_KEY, "SECRET": BITGET_SECRET, "PASSPHRASE": BITGET_PASSPHRASE}.items():
        if not value or "여기에" in value:
            raise RuntimeError(f"비트겟 {name} 가 설정되지 않았습니다. 본인 키로 교체하세요.")

def create_exchange():
    validate_api_strings()
    exchange = ccxt.bitget({
        "apiKey": BITGET_API_KEY,
        "secret": BITGET_SECRET,
        "password": BITGET_PASSPHRASE,
        "enableRateLimit": True,
        "options": {"defaultType": "swap"},
    })
    exchange.load_markets()
    return exchange

def resolve_symbol(exchange):
    for s in BITGET_SYMBOL_CANDIDATES:
        if s in exchange.markets:
            return s
    raise RuntimeError(f"Bitget에서 SOXL 선물 심볼을 찾지 못했습니다. 후보: {BITGET_SYMBOL_CANDIDATES}")

def get_current_futures_price(exchange, symbol) -> float:
    ticker = exchange.fetch_ticker(symbol)
    last = ticker.get("last")
    if last is None:
        raise RuntimeError("비트겟 현재가 조회 실패")
    return float(last)

def get_available_usdt(exchange) -> float:
    """비트겟 선물(swap) 계좌의 가용 USDT 잔고 조회"""
    try:
        bal = exchange.fetch_balance(params={"type": "swap"})
        free_usdt = None
        if isinstance(bal, dict):
            if "USDT" in bal and isinstance(bal["USDT"], dict):
                free_usdt = bal["USDT"].get("free")
            if free_usdt is None and "free" in bal and isinstance(bal["free"], dict):
                free_usdt = bal["free"].get("USDT")
        if free_usdt is not None:
            return float(free_usdt)
        return 0.0
    except Exception as e:
        print(f"[가용잔고 조회 경고] {e}")
        return -1.0  # 잔고 조회 실패 시 -1 반환 (주문 단계 예외처리로 위임)

def usdt_to_amount(exchange, symbol, usdt_amount, price):
    market = exchange.market(symbol)
    raw_amount = float(usdt_amount) / float(price)
    amount = float(exchange.amount_to_precision(symbol, raw_amount))
    min_amt = None
    try:
        min_amt = market.get("limits", {}).get("amount", {}).get("min")
    except Exception:
        pass
    if min_amt is not None and amount < float(min_amt):
        raise RuntimeError(f"주문수량이 최소수량보다 작습니다. 계산수량={amount}, 최소수량={min_amt}")
    if amount <= 0:
        raise RuntimeError("주문수량이 0 이하입니다.")
    return amount

def safe_amount_to_precision(exchange, symbol, raw_amount) -> float:
    """
    거래소 수량 정밀도로 안전하게 변환.
    raw_amount <= 0 이거나 최소 수량 정밀도(precision.amount) 미만으로
    ccxt.InvalidOrder 등이 발생하면 예외 대신 0.0을 반환합니다.
    """
    try:
        val = float(raw_amount)
    except (TypeError, ValueError):
        return 0.0
    if val <= 0:
        return 0.0
    try:
        amt = float(exchange.amount_to_precision(symbol, val))
        return amt if amt > 0 else 0.0
    except (ccxt.InvalidOrder, ValueError, TypeError):
        return 0.0

def _safe_dummy_amount(exchange, symbol, usdt_amount, price):
    """더미 매수 가상 수량 산출 (최소주문 수량 미달 시에도 정밀도 폴백으로 안전 기록)."""
    try:
        return float(usdt_to_amount(exchange, symbol, usdt_amount, price))
    except Exception:
        raw_amount = (float(usdt_amount) / float(price)) if float(price) > 0 else 0.0
        if raw_amount <= 0:
            return 0.0001
        try:
            amt = float(exchange.amount_to_precision(symbol, raw_amount))
            if amt > 0:
                return amt
        except Exception:
            pass
        return max(0.0001, round(raw_amount, 4))

def split_stage1_sell_quantity(exchange, symbol, total_qty, current_price, ratio=0.5):
    """
    1단계 목표가 통과 시 보유 수량을 ratio(기본 50%)만큼 분할 익절하기 위해
    1차 매도 수량(part1_qty)과 2단계 잔여 수량(rem_qty)을 거래소 정밀도에 맞게 계산합니다.
    최소 주문 수량(min_amt) 또는 최소 주문 금액(5 USDT) 미만이어서 분할이 불가능한 경우
    (0.0, float(total_qty), False)를 반환합니다.
    """
    try:
        market = exchange.market(symbol)
        min_amt = market.get("limits", {}).get("amount", {}).get("min")
        min_cost = market.get("limits", {}).get("cost", {}).get("min") or 5.0
    except Exception:
        min_amt = None
        min_cost = 5.0

    total_qty_f = float(total_qty)
    raw_part1 = total_qty_f * float(ratio)
    part1_qty = safe_amount_to_precision(exchange, symbol, raw_part1)
    rem_qty = safe_amount_to_precision(exchange, symbol, max(0.0, total_qty_f - part1_qty))

    if part1_qty <= 0 or rem_qty <= 0:
        return 0.0, total_qty_f, False
    if min_amt is not None and (part1_qty < float(min_amt) or rem_qty < float(min_amt)):
        return 0.0, total_qty_f, False
    if float(current_price) > 0:
        if (part1_qty * float(current_price) < float(min_cost)) or (rem_qty * float(current_price) < float(min_cost)):
            return 0.0, total_qty_f, False

    return part1_qty, rem_qty, True

def price_to_precision(exchange, symbol, price):
    return float(exchange.price_to_precision(symbol, price))

def get_limit_buy_price(exchange, symbol):
    current_price = get_current_futures_price(exchange, symbol)
    return price_to_precision(exchange, symbol, current_price * BUY_LIMIT_PRICE_MULTIPLIER)

def get_limit_sell_price(exchange, symbol):
    current_price = get_current_futures_price(exchange, symbol)
    return price_to_precision(exchange, symbol, current_price * SELL_LIMIT_PRICE_MULTIPLIER)

def fetch_order_status_safe(exchange, order_id, symbol):
    try:
        return exchange.fetch_order(order_id, symbol)
    except Exception as e:
        print(f"[주문조회 실패] {e}")
        return None

def wait_order_filled(exchange, order_id, symbol, max_check_count=ORDER_CHECK_COUNT, wait_sec=ORDER_WAIT_SEC):
    last_info = None
    for i in range(max_check_count):
        order_info = fetch_order_status_safe(exchange, order_id, symbol)
        last_info = order_info
        if order_info:
            status = str(order_info.get("status", "")).lower()
            filled = float(order_info.get("filled") or 0)
            amount = float(order_info.get("amount") or 0)
            print(f"[주문체결확인 {i+1}/{max_check_count}] status={status}, filled={filled}, amount={amount}")
            if status in ("closed", "filled"):
                return True, order_info
            if amount > 0 and filled >= amount:
                return True, order_info
        time.sleep(wait_sec)
    return False, last_info

def cancel_order_safe(exchange, order_id, symbol):
    try:
        result = exchange.cancel_order(order_id, symbol)
        print("[미체결 주문 취소]", result)
        return result
    except Exception as e:
        print(f"[주문취소 실패] {e}")
        return None

def place_open_long(exchange, symbol, amount):
    params = {"reduceOnly": False, "marginMode": MARGIN_MODE, "posSide": POSITION_SIDE}
    if USE_LIMIT_ORDER:
        price = get_limit_buy_price(exchange, symbol)
        order = exchange.create_limit_buy_order(symbol, amount, price, params=params)
        return order, price
    order = exchange.create_market_buy_order(symbol, amount, params=params)
    return order, None

def place_close_long(exchange, symbol, amount):
    params = {"reduceOnly": True, "marginMode": MARGIN_MODE, "posSide": POSITION_SIDE}
    if USE_LIMIT_ORDER:
        price = get_limit_sell_price(exchange, symbol)
        order = exchange.create_limit_sell_order(symbol, amount, price, params=params)
        return order, price
    order = exchange.create_market_sell_order(symbol, amount, params=params)
    return order, None

def place_open_short(exchange, symbol, amount):
    params = {"reduceOnly": False, "marginMode": MARGIN_MODE, "posSide": SHORT_POSITION_SIDE}
    if USE_LIMIT_ORDER:
        price = get_limit_sell_price(exchange, symbol)
        order = exchange.create_limit_sell_order(symbol, amount, price, params=params)
        return order, price
    order = exchange.create_market_sell_order(symbol, amount, params=params)
    return order, None

def place_close_short(exchange, symbol, amount):
    params = {"reduceOnly": True, "marginMode": MARGIN_MODE, "posSide": SHORT_POSITION_SIDE}
    if USE_LIMIT_ORDER:
        price = get_limit_buy_price(exchange, symbol)
        order = exchange.create_limit_buy_order(symbol, amount, price, params=params)
        return order, price
    order = exchange.create_market_buy_order(symbol, amount, params=params)
    return order, None

def 체결가_조회(exchange, symbol, order_result, fallback_price, fallback_qty):
    """비트겟 주문의 실제 평균체결가/체결수량/체결금액 회수 (없으면 fetch_order 재시도 → fallback)."""
    if order_result:
        try:
            avg = order_result.get("average")
            filled = order_result.get("filled", 0) or 0
            cost = order_result.get("cost", 0) or 0
            if avg and float(avg) > 0 and float(filled) > 0:
                avg_f = float(avg); filled_f = float(filled)
                cost_f = float(cost) if cost else avg_f * filled_f
                return avg_f, filled_f, cost_f
        except Exception as e:
            print(f"[체결가 즉시 추출 실패] {e}")
    order_id = None
    try:
        if order_result:
            order_id = order_result.get("id")
    except Exception:
        pass
    if order_id:
        for attempt in range(1, FILL_FETCH_RETRIES + 1):
            try:
                time.sleep(FILL_FETCH_DELAY)
                fetched = exchange.fetch_order(order_id, symbol)
                if fetched:
                    avg = fetched.get("average")
                    filled = fetched.get("filled", 0) or 0
                    cost = fetched.get("cost", 0) or 0
                    if avg and float(avg) > 0 and float(filled) > 0:
                        avg_f = float(avg); filled_f = float(filled)
                        cost_f = float(cost) if cost else avg_f * filled_f
                        return avg_f, filled_f, cost_f
            except Exception as e:
                if attempt == FILL_FETCH_RETRIES:
                    print(f"[fetch_order 최종 실패 {attempt}/{FILL_FETCH_RETRIES}] {e}")
    print(f"⚠️ 체결가 조회 실패 → fallback 사용 (가격={fallback_price}, 수량={fallback_qty})")
    return float(fallback_price), float(fallback_qty), float(fallback_price) * float(fallback_qty)

def get_trend_ma_status(exchange, symbol):
    """
    비트겟 무기한선물 TREND_TIMEFRAME봉 기준
    직전 '완성봉(index -2)'의 종가가 TREND_MA_PERIOD MA 대비 노이즈 방지 버퍼(TREND_MA_BUFFER_PCT) 아래로 꺾였는지 판정.
    반환: (is_broken, prev_close, ma_val)
    """
    try:
        min_candles = TREND_MA_PERIOD + 2
        ohlcv = exchange.fetch_ohlcv(symbol, timeframe=TREND_TIMEFRAME, limit=TREND_OHLCV_LIMIT)
        if not ohlcv or len(ohlcv) < min_candles:
            print(f"[{TREND_TIMEFRAME} {TREND_MA_PERIOD}MA] 데이터 부족 ({len(ohlcv) if ohlcv else 0}개 수신, 최소 {min_candles}개 필요)")
            return False, 0.0, 0.0

        df_candle = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df_candle["close"] = pd.to_numeric(df_candle["close"], errors="coerce")

        # index -1 은 현재 실시간 진행 중인 미완성 캔들이므로 직전 완성봉(index -2) 기준 판정
        # 직전 완성봉 포함 최근 TREND_MA_PERIOD개 완성봉 구간
        completed_n = df_candle["close"].iloc[-(TREND_MA_PERIOD + 1):-1]
        ma_val = float(completed_n.mean())
        prev_close = float(df_candle["close"].iloc[-2])

        # 낮 시간대(미국 정규장 외) 횡보 노이즈로 인한 오작동 매도 방지를 위해 소폭 하단 버퍼 적용
        buf_pct = float(TREND_MA_BUFFER_PCT)
        buf_ratio = (buf_pct / 100.0) if buf_pct >= 0.05 else max(0.0, buf_pct)
        ma_break_line = ma_val * (1.0 - buf_ratio)

        is_broken = prev_close < ma_break_line
        print(
            f"[{TREND_TIMEFRAME} {TREND_MA_PERIOD}MA 분석] 직전완성봉 종가={prev_close:.4f}, "
            f"{TREND_MA_PERIOD}MA={ma_val:.4f}, 이탈기준선(-{buf_ratio*100:.2f}%)={ma_break_line:.4f}, 꺾임(이탈)={is_broken}"
        )
        return is_broken, prev_close, ma_val
    except Exception as e:
        print(f"[{TREND_TIMEFRAME} {TREND_MA_PERIOD}MA 조회 에러] {e}")
        return False, 0.0, 0.0


def _norm_emergency_buffer_ratio(val) -> float:
    """실시간 급락 비상 탈출 버퍼를 0.0~1.0 비율로 정규화 (0 이하 비활성, 0.5 이상은 %로 간주)."""
    try:
        v = float(val or 0.0)
    except Exception:
        return 0.0
    if v <= 0.0:
        return 0.0
    return (v / 100.0) if v >= 0.5 else v


def evaluate_intrabar_ma_emergency(current_price, ma_val):
    """
    1h 완성봉 마감 전 실시간 현재가가 TREND_MA_PERIOD MA 대비
    실시간 급락 비상 버퍼(TREND_MA_INTRABAR_EMERGENCY_PCT) 아래로 이탈했는지 판정.
    반환: (is_emergency, emergency_cut_price, emergency_ratio)
    """
    ratio = _norm_emergency_buffer_ratio(TREND_MA_INTRABAR_EMERGENCY_PCT)
    try:
        curr_f = float(current_price or 0.0)
        ma_f = float(ma_val or 0.0)
    except Exception:
        return False, 0.0, ratio
    if ratio <= 0.0 or ma_f <= 0.0 or curr_f <= 0.0:
        return False, 0.0, ratio
    cut_price = ma_f * (1.0 - ratio)
    return (curr_f < cut_price), cut_price, ratio


def evaluate_short_ma_break(current_price, prev_1h_close, ma_val):
    """
    숏(오사떨팔) 2단계 하락 추세추종에서 1h 5MA 상향 돌파(하락 추세 꺾임) 및 실시간 급등 비상을 판정.
    반환: (is_broken_up, is_emergency_up, ma_up_cut, emergency_up_cut, emergency_ratio)
    """
    try:
        buf_pct = float(TREND_MA_BUFFER_PCT)
        buf_ratio = (buf_pct / 100.0) if buf_pct >= 0.05 else max(0.0, buf_pct)
    except Exception:
        buf_ratio = 0.004
    emergency_ratio = _norm_emergency_buffer_ratio(TREND_MA_INTRABAR_EMERGENCY_PCT)
    try:
        curr_f = float(current_price or 0.0)
        prev_f = float(prev_1h_close or 0.0)
        ma_f = float(ma_val or 0.0)
    except Exception:
        return False, False, 0.0, 0.0, emergency_ratio
    if ma_f <= 0.0:
        return False, False, 0.0, 0.0, emergency_ratio
    ma_up_cut = ma_f * (1.0 + buf_ratio)
    is_broken_up = bool(prev_f > 0.0 and prev_f > ma_up_cut)
    emergency_up_cut = (ma_f * (1.0 + emergency_ratio)) if emergency_ratio > 0.0 else 0.0
    is_emergency_up = bool(emergency_up_cut > 0.0 and curr_f > 0.0 and curr_f > emergency_up_cut)
    return is_broken_up, is_emergency_up, ma_up_cut, emergency_up_cut, emergency_ratio


def extract_daily_ma_alignment(ohlcv, current_price=None, fast_period=None, slow_period=None) -> dict:
    """
    일봉 OHLCV 기준 단기/중기 이동평균선(기본 20MA / 50MA) 및 완전 역배열(현재가 < 20MA < 50MA) 판정.
    """
    f_p = int(fast_period if fast_period is not None else SHORT_BEAR_FAST_MA)
    s_p = int(slow_period if slow_period is not None else SHORT_BEAR_SLOW_MA)
    ma_fast = 0.0
    ma_slow = 0.0
    ref_price = 0.0
    try:
        if current_price is not None and float(current_price) > 0:
            ref_price = float(current_price)
    except Exception:
        ref_price = 0.0

    try:
        if ohlcv is not None and isinstance(ohlcv, pd.DataFrame) and len(ohlcv) > 0 and "close" in ohlcv.columns:
            closes = pd.to_numeric(ohlcv["close"], errors="coerce").dropna()
            closes = closes[closes > 0]
            if len(closes) > 0:
                if ref_price <= 0.0:
                    ref_price = float(closes.iloc[-1])
                if len(closes) >= f_p:
                    ma_fast = float(closes.tail(f_p).mean())
                if len(closes) >= s_p:
                    ma_slow = float(closes.tail(s_p).mean())
    except Exception as e:
        print(f"[일봉 MA 역배열 조회 경고] {e}")

    is_bear_aligned = bool(ma_fast > 0.0 and ma_slow > 0.0 and ref_price > 0.0 and (ref_price < ma_fast < ma_slow))
    return {
        "ma_fast": ma_fast,
        "ma_slow": ma_slow,
        "ref_price": ref_price,
        "is_bear_aligned": is_bear_aligned,
    }
# ===== Bitget 인프라 끝 =====

from openpyxl import load_workbook
from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.chart.axis import ChartLines
from openpyxl.chart.text import RichText
from openpyxl.drawing.text import RichTextProperties, Paragraph, ParagraphProperties, CharacterProperties
from openpyxl.styles import Alignment, Font
from openpyxl.utils.dataframe import dataframe_to_rows

# ✅ 모드 설정
LsCommon.SetChangeMode("REAL")    # LS 주문/데이터용

# =========================
# ✅ 모든 텔레그램 메시지 앞에 '비트겟_떨사오팔' 표식 (기존 LS 떨사오팔봇과 구분)
# =========================
_original_send = telegram_alert.SendMessage
def _prefixed_send(msg):
    return _original_send(f"🤖 [비트겟_떨사오팔]\n{msg}")
telegram_alert.SendMessage = _prefixed_send

# 통합 기록 파일 이름
FILENAME = "/var/autobot/bitget_Ejftkdhvkf/비트겟떨사오팔_매매기록.xlsx"
# PC에서 테스트할 때는 아래를 사용하세요
# FILENAME = "./비트겟떨사오팔_매매기록.xlsx"

# 차수별 2단계 상태 파일 이름
ROUND_STATE_FILE = os.path.join(os.path.dirname(FILENAME), "bitget_round_state.json") if os.path.dirname(FILENAME) else "./bitget_round_state.json"

# =========================
# ✅ 차수별 2단계 상태 관리 (JSON 기반 + 엑셀 동기화)
# =========================
def load_round_state():
    if not os.path.exists(ROUND_STATE_FILE):
        return {}
    try:
        with open(ROUND_STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[상태파일 로드 실패] {e}")
        return {}

def save_round_state(state):
    try:
        d = os.path.dirname(ROUND_STATE_FILE)
        if d and not os.path.exists(d):
            os.makedirs(d, exist_ok=True)
        with open(ROUND_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[상태파일 저장 실패] {e}")

def _safe_nonneg_float(val, default=0.0):
    try:
        if val is None or pd.isna(val):
            return float(default)
        v = float(val)
        return v if v > 0 else float(default)
    except Exception:
        return float(default)

def _to_bool_safe(val):
    if isinstance(val, bool):
        return val
    if val is None:
        return False
    try:
        if pd.isna(val):
            return False
    except Exception:
        pass
    if isinstance(val, (int, float)):
        return bool(int(val))
    s = str(val).strip().lower()
    if s in ("true", "t", "1", "y", "yes"):
        return True
    return False

def get_offset_pool(stock_code) -> float:
    state = load_round_state()
    return _safe_nonneg_float(state.get(stock_code, {}).get("offset_pool_usdt", 0.0), 0.0)

def add_offset_pool(stock_code, amount_usdt) -> float:
    add_val = max(0.0, float(amount_usdt or 0.0))
    state = load_round_state()
    stock_dict = state.setdefault(stock_code, {})
    cur_pool = _safe_nonneg_float(stock_dict.get("offset_pool_usdt", 0.0), 0.0)
    new_pool = round(cur_pool + add_val, 6)
    stock_dict["offset_pool_usdt"] = new_pool
    stock_dict.setdefault("offset_total_used_usdt", 0.0)
    save_round_state(state)
    return new_pool

def consume_offset_pool(stock_code, needed_usdt):
    need_val = max(0.0, float(needed_usdt or 0.0))
    state = load_round_state()
    stock_dict = state.setdefault(stock_code, {})
    cur_pool = _safe_nonneg_float(stock_dict.get("offset_pool_usdt", 0.0), 0.0)
    used = min(cur_pool, need_val)
    new_pool = round(max(0.0, cur_pool - used), 6)
    stock_dict["offset_pool_usdt"] = new_pool
    prev_total_used = _safe_nonneg_float(stock_dict.get("offset_total_used_usdt", 0.0), 0.0)
    stock_dict["offset_total_used_usdt"] = round(prev_total_used + used, 6)
    save_round_state(state)
    return round(used, 6), new_pool

def _clean_dummy_reason(val) -> str:
    if val is None:
        return ""
    try:
        if pd.isna(val):
            return ""
    except Exception:
        pass
    s = str(val).strip()
    if s.lower() in ("", "nan", "none", "nat"):
        return ""
    return s

def _norm_position_side(val) -> str:
    """엑셀 '포지션' 컬럼 값을 'LONG' 또는 'SHORT'로 정규화합니다. (누락/빈값/기타 -> 'LONG')"""
    if val is None:
        return "LONG"
    try:
        if pd.isna(val):
            return "LONG"
    except Exception:
        pass
    s = str(val).strip().upper()
    if s == "SHORT":
        return "SHORT"
    return "LONG"

def add_short_contributed_pool(stock_code, amount_usdt) -> float:
    add_val = max(0.0, float(amount_usdt or 0.0))
    state = load_round_state()
    stock_dict = state.setdefault(stock_code, {})
    cur_val = _safe_nonneg_float(stock_dict.get("short_contributed_pool_usdt", 0.0), 0.0)
    new_val = round(cur_val + add_val, 6)
    stock_dict["short_contributed_pool_usdt"] = new_val
    save_round_state(state)
    return new_val

def get_short_surge_dummy_max_streak() -> int:
    """연속 급등 더미 숏 최대 횟수를 반환합니다. (0 이하 설정 시 0 = 무제한 모드)"""
    try:
        val = int(SHORT_SURGE_MAX_STREAK or 0)
    except Exception:
        val = 0
    return val if val > 0 else 0

def format_short_surge_streak(streak, max_streak=None, compact=True) -> str:
    s = max(0, int(streak or 0))
    m = get_short_surge_dummy_max_streak() if max_streak is None else (int(max_streak) if int(max_streak or 0) > 0 else 0)
    if m <= 0:
        return f"{s}/∞" if compact else f"{s}회 진행 중 (무제한 모드)"
    return f"{s}/{m}" if compact else f"{s}/{m} 진행 중"

def _is_short_surge_dummy_reason(reason) -> bool:
    """더미사유가 전략적 급등 더미('급등더미...')인지 판정합니다."""
    return _clean_dummy_reason(reason).startswith("급등더미")

def _is_active_short_surge_dummy_round(r_info) -> bool:
    if not isinstance(r_info, dict):
        return False
    return (
        bool(r_info.get("is_dummy", False))
        and _is_short_surge_dummy_reason(r_info.get("dummy_reason", ""))
        and bool(r_info.get("surge_cycle_active", False))
    )

def count_active_short_surge_cycle_rounds(short_rounds_dict) -> int:
    if not isinstance(short_rounds_dict, dict):
        return 0
    return sum(1 for r in short_rounds_dict.values() if _is_active_short_surge_dummy_round(r))

def _infer_short_surge_dummy_streak_from_df(short_data) -> int:
    if short_data is None or short_data.empty or "더미사유" not in short_data.columns:
        return 0
    streak = 0
    max_s = get_short_surge_dummy_max_streak()
    for _, row in short_data.iloc[::-1].iterrows():
        is_dum = _to_bool_safe(row.get("더미여부", False))
        d_reason = _clean_dummy_reason(row.get("더미사유", ""))
        if not (is_dum and d_reason.startswith("급등더미")):
            break
        if pd.notna(row.get("매도가", None)):
            continue
        streak += 1
        if max_s > 0 and streak >= max_s:
            break
    return min(max_s, streak) if max_s > 0 else max(0, streak)

def get_short_surge_dummy_streak(stock_code) -> int:
    state = load_round_state()
    raw = state.get(stock_code, {}).get("short_surge_dummy_streak", 0)
    try:
        val = int(raw or 0)
    except Exception:
        val = 0
    max_s = get_short_surge_dummy_max_streak()
    if max_s > 0:
        return max(0, min(max_s, val))
    return max(0, val)

def set_short_surge_dummy_streak(stock_code, streak, reason="") -> int:
    max_s = get_short_surge_dummy_max_streak()
    raw_val = max(0, int(streak or 0))
    new_val = min(max_s, raw_val) if max_s > 0 else raw_val
    state = load_round_state()
    stock_dict = state.setdefault(stock_code, {})
    stock_dict["short_surge_dummy_streak"] = new_val
    stock_dict["short_surge_dummy_updated_at"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
    if reason:
        stock_dict["short_surge_dummy_last_note"] = str(reason)
    save_round_state(state)
    return new_val

def decrement_short_surge_dummy_streak(stock_code, count=1, reason="") -> int:
    cur = get_short_surge_dummy_streak(stock_code)
    new_val = max(0, cur - max(1, int(count or 1)))
    return set_short_surge_dummy_streak(stock_code, new_val, reason=reason)

def reset_short_surge_dummy_cycle(stock_code, reason="") -> int:
    state = load_round_state()
    stock_dict = state.setdefault(stock_code, {})
    try:
        prev_val = int(stock_dict.get("short_surge_dummy_streak", 0) or 0)
    except Exception:
        prev_val = 0
    deactivated = 0
    for r in (stock_dict.get("short_rounds", {}) or {}).values():
        if isinstance(r, dict):
            if r.get("surge_cycle_active"):
                deactivated += 1
            r["surge_cycle_active"] = False
    stock_dict["short_surge_dummy_streak"] = 0
    if prev_val != 0 or deactivated > 0:
        stock_dict["short_surge_dummy_updated_at"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
        if reason:
            stock_dict["short_surge_dummy_last_note"] = str(reason)
        print(f"[급등더미 사이클 초기화] {stock_code}: {prev_val} -> 0 (활성 해제 {deactivated}개)" + (f" ({reason})" if reason else ""))
    save_round_state(state)
    return 0

def get_crash_dummy_max_streak() -> int:
    """연속 급락 더미 최대 횟수를 반환합니다. (0 이하 설정 시 0 = 무제한 모드)"""
    try:
        val = int(CRASH_DUMMY_MAX_STREAK or 0)
    except Exception:
        val = 0
    return val if val > 0 else 0


def format_crash_streak(streak, max_streak=None, compact=True) -> str:
    """급락 더미 진행 상태를 '1/∞', '1/2' 또는 '1회(무제한)' 형식으로 포맷합니다."""
    s = max(0, int(streak or 0))
    m = get_crash_dummy_max_streak() if max_streak is None else (int(max_streak) if int(max_streak or 0) > 0 else 0)
    if m <= 0:
        return f"{s}/∞" if compact else f"{s}회 진행 중 (무제한 모드)"
    return f"{s}/{m}" if compact else f"{s}/{m} 진행 중"


def _is_crash_dummy_reason(reason) -> bool:
    """더미사유가 전략적 급락 더미('급락더미...')인지 판정합니다."""
    return _clean_dummy_reason(reason).startswith("급락더미")


def _is_active_crash_dummy_round(r_info) -> bool:
    """현재 급락 사이클에 소속된(아직 매도 조건을 충족하지 않은) 급락 더미 차수인지 판정합니다."""
    if not isinstance(r_info, dict):
        return False
    return (
        bool(r_info.get("is_dummy", False))
        and _is_crash_dummy_reason(r_info.get("dummy_reason", ""))
        and bool(r_info.get("crash_cycle_active", False))
    )


def count_active_crash_cycle_rounds(rounds_dict) -> int:
    if not isinstance(rounds_dict, dict):
        return 0
    return sum(1 for r in rounds_dict.values() if _is_active_crash_dummy_round(r))


def _infer_crash_dummy_streak_from_df(stock_data) -> int:
    """
    상태 JSON이 유실된 경우 엑셀 매매기록에서 급락 더미 카운터를 역추적합니다. (최후 수단)
    - 엑셀 행은 추가 순서(시간순)로 저장되므로 역순 순회
    - 실매수 또는 잔고부족 더미 행 = 직전 급락 사이클 종료 경계 → 중단
    - 미매도 급락더미 행만 +1, 매도 완료된 급락더미는 개별 차감 완료로 보고 건너뜀
    ※ 엑셀에는 1차 분할익절 이력이 없으므로 Stage 2 진행 중인 급락더미도 미매도로 집계될 수 있음 (한계)
    """
    if stock_data is None or stock_data.empty or "더미사유" not in stock_data.columns:
        return 0

    streak = 0
    max_s = get_crash_dummy_max_streak()
    for _, row in stock_data.iloc[::-1].iterrows():
        is_dum = _to_bool_safe(row.get("더미여부", False))
        d_reason = _clean_dummy_reason(row.get("더미사유", ""))
        if not (is_dum and d_reason.startswith("급락더미")):
            break
        if pd.notna(row.get("매도가", None)):
            continue
        streak += 1
        if max_s > 0 and streak >= max_s:
            break
    return min(max_s, streak) if max_s > 0 else max(0, streak)

def get_crash_dummy_streak(stock_code) -> int:
    state = load_round_state()
    raw = state.get(stock_code, {}).get("crash_dummy_streak", 0)
    try:
        val = int(raw or 0)
    except Exception:
        val = 0
    max_s = get_crash_dummy_max_streak()
    if max_s > 0:
        return max(0, min(max_s, val))
    return max(0, val)

def set_crash_dummy_streak(stock_code, streak, reason="") -> int:
    max_s = get_crash_dummy_max_streak()
    raw_val = max(0, int(streak or 0))
    new_val = min(max_s, raw_val) if max_s > 0 else raw_val
    state = load_round_state()
    stock_dict = state.setdefault(stock_code, {})
    stock_dict.setdefault("offset_pool_usdt", 0.0)
    stock_dict.setdefault("offset_total_used_usdt", 0.0)
    prev_val = 0
    try:
        prev_val = int(stock_dict.get("crash_dummy_streak", 0) or 0)
    except Exception:
        prev_val = 0
    stock_dict["crash_dummy_streak"] = new_val
    stock_dict["crash_dummy_updated_at"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
    if reason:
        stock_dict["crash_dummy_last_note"] = str(reason)
    save_round_state(state)
    if prev_val != new_val:
        prev_lbl = format_crash_streak(prev_val, max_s, compact=True)
        new_lbl = format_crash_streak(new_val, max_s, compact=True)
        print(f"[급락더미 카운터] {stock_code}: {prev_lbl} -> {new_lbl}" + (f" ({reason})" if reason else ""))
    return new_val

def decrement_crash_dummy_streak(stock_code, count=1, reason="") -> int:
    """활성 급락 더미가 최초 매도 조건을 충족했을 때 카운터를 count회 차감합니다."""
    cur = get_crash_dummy_streak(stock_code)
    new_val = max(0, cur - max(1, int(count or 1)))
    return set_crash_dummy_streak(stock_code, new_val, reason=reason)

def reset_crash_dummy_cycle(stock_code, reason="") -> int:
    """실매수 체결 등으로 급락 사이클을 종료: 카운터 0 + 모든 차수 crash_cycle_active=False (1회 저장)."""
    state = load_round_state()
    stock_dict = state.setdefault(stock_code, {})
    stock_dict.setdefault("offset_pool_usdt", 0.0)
    stock_dict.setdefault("offset_total_used_usdt", 0.0)
    try:
        prev_val = int(stock_dict.get("crash_dummy_streak", 0) or 0)
    except Exception:
        prev_val = 0
    deactivated = 0
    for r in (stock_dict.get("rounds", {}) or {}).values():
        if isinstance(r, dict):
            if r.get("crash_cycle_active"):
                deactivated += 1
            r["crash_cycle_active"] = False
    stock_dict["crash_dummy_streak"] = 0
    if prev_val != 0 or deactivated > 0:
        stock_dict["crash_dummy_updated_at"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
        if reason:
            stock_dict["crash_dummy_last_note"] = str(reason)
        max_s = get_crash_dummy_max_streak()
        print(
            f"[급락더미 사이클 초기화] {stock_code}: {format_crash_streak(prev_val, max_s, compact=True)} -> "
            f"{format_crash_streak(0, max_s, compact=True)} (활성 해제 {deactivated}개)" + (f" ({reason})" if reason else "")
        )
    save_round_state(state)
    return 0

def sync_round_state_from_excel(df, stock_code):
    """
    상태 파일이 비어있거나 특정 차수가 누락된 경우,
    엑셀 매매기록의 미매도 차수들을 읽어 자동으로 상태를 복원/동기화(Self-healing).
    이미 stage=2 로 승격된 차수, 구제 적립금(offset_pool_usdt), 부분 상계, 구제 모드 및 급락 더미 카운터를 유실 없이 보존합니다.
    """
    state = load_round_state()
    stock_dict = state.setdefault(stock_code, {})
    stock_dict["offset_pool_usdt"] = _safe_nonneg_float(stock_dict.get("offset_pool_usdt", 0.0), 0.0)
    stock_dict["offset_total_used_usdt"] = _safe_nonneg_float(stock_dict.get("offset_total_used_usdt", 0.0), 0.0)
    stock_dict.setdefault("short_switch_active", False)
    stock_dict["short_contributed_pool_usdt"] = _safe_nonneg_float(stock_dict.get("short_contributed_pool_usdt", 0.0), 0.0)
    has_saved_streak = ("crash_dummy_streak" in stock_dict and stock_dict.get("crash_dummy_streak") is not None)
    has_saved_short_streak = ("short_surge_dummy_streak" in stock_dict and stock_dict.get("short_surge_dummy_streak") is not None)
    rounds = stock_dict.setdefault("rounds", {})
    short_rounds = stock_dict.setdefault("short_rounds", {})

    if df is not None and not df.empty and "종목" in df.columns:
        if "포지션" not in df.columns:
            df["포지션"] = "LONG"
        else:
            df["포지션"] = df["포지션"].apply(_norm_position_side)

        stock_all = df[df["종목"] == stock_code]
        stock_data = stock_all[stock_all["포지션"] == "LONG"]
        short_data = stock_all[stock_all["포지션"] == "SHORT"]

        max_s = get_crash_dummy_max_streak()
        if has_saved_streak:
            try:
                cur_val = max(0, int(stock_dict.get("crash_dummy_streak", 0) or 0))
                stock_dict["crash_dummy_streak"] = min(max_s, cur_val) if max_s > 0 else cur_val
            except Exception:
                stock_dict["crash_dummy_streak"] = 0
        else:
            stock_dict["crash_dummy_streak"] = _infer_crash_dummy_streak_from_df(stock_data)

        # 1. 미매도 LONG 행(매도가가 없는 행)만 추출하여 매수가 기준 내림차순 정렬 및 1~N차 빈칸 없이 앞당김 정렬
        active_rows = stock_data[stock_data["매도가"].isna()].copy()
        excel_updated = False
        prev_rounds = dict(rounds)
        new_rounds = {}
        used_prev_keys = set()

        if not active_rows.empty:
            active_rows["_buy_price_num"] = pd.to_numeric(active_rows["매수가"], errors="coerce").fillna(0.0)
            active_rows["_orig_idx"] = active_rows.index
            active_rows = active_rows.sort_values(by=["_buy_price_num", "_orig_idx"], ascending=[False, True])

            for seq_idx, (idx, row) in enumerate(active_rows.iterrows(), start=1):
                old_r_num = int(row["차수"]) if pd.notna(row["차수"]) else seq_idx
                new_r_num = seq_idx
                if old_r_num != new_r_num:
                    df.loc[idx, "차수"] = new_r_num
                    excel_updated = True

                r_key = str(new_r_num)
                buy_price = float(row["매수가"])
                qty = float(row["수량"])
                target_price = buy_price * (1.0 + SELL_PROFIT_PCT)
                is_dummy = _to_bool_safe(row.get("더미여부", False))

                raw_date = row.get("날짜", None)
                if isinstance(raw_date, pd.Timestamp):
                    buy_date_str = raw_date.strftime("%Y-%m-%d")
                elif raw_date is not None and not pd.isna(raw_date):
                    s_dt = str(raw_date).strip()
                    buy_date_str = "" if s_dt.lower() in ("nat", "nan", "none", "") else s_dt[:10]
                else:
                    buy_date_str = ""

                excel_offset_qty = 0.0 if is_dummy else _safe_nonneg_float(row.get("구제상계수량", 0.0), 0.0)
                excel_offset_proceeds = 0.0 if is_dummy else _safe_nonneg_float(row.get("구제상계금액", 0.0), 0.0)
                excel_dummy_reason = _clean_dummy_reason(row.get("더미사유", "")) if is_dummy else ""

                # 기존 차수 상태를 (매수가, 수량, 더미여부) 기준으로 매칭하여 보존
                matched_prev = None
                old_key = str(old_r_num)
                if old_key in prev_rounds and old_key not in used_prev_keys:
                    p_info = prev_rounds[old_key]
                    p_init_qty = float(p_info.get("initial_quantity", p_info.get("quantity", 0.0)) or 0.0)
                    p_rem_qty = float(p_info.get("quantity", 0.0) or 0.0)
                    p_is_dummy = bool(p_info.get("is_dummy", False))
                    if p_is_dummy == is_dummy and abs(float(p_info.get("buy_price", 0.0)) - buy_price) < 0.05 and (abs(p_init_qty - qty) < 0.02 or abs(p_rem_qty - qty) < 0.02):
                        matched_prev = p_info
                        used_prev_keys.add(old_key)
                if matched_prev is None:
                    for pk, p_info in prev_rounds.items():
                        if pk in used_prev_keys:
                            continue
                        p_init_qty = float(p_info.get("initial_quantity", p_info.get("quantity", 0.0)) or 0.0)
                        p_rem_qty = float(p_info.get("quantity", 0.0) or 0.0)
                        p_is_dummy = bool(p_info.get("is_dummy", False))
                        if p_is_dummy == is_dummy and abs(float(p_info.get("buy_price", 0.0)) - buy_price) < 0.05 and (abs(p_init_qty - qty) < 0.02 or abs(p_rem_qty - qty) < 0.02):
                            matched_prev = p_info
                            used_prev_keys.add(pk)
                            break

                if matched_prev is not None:
                    prev_stage = int(matched_prev.get("stage", 1))
                    init_qty = float(matched_prev.get("initial_quantity", qty) or qty)
                    prev_part1_qty = float(matched_prev.get("part1_sold_qty", 0.0) or 0.0)
                    if is_dummy:
                        prev_offset_qty = 0.0
                        prev_offset_proceeds = 0.0
                        prev_pool_saved_ratio = 0.0
                        prev_offset_used = 0.0
                        prev_offset_cnt = 0
                        calc_rem = round(max(0.0, init_qty - prev_part1_qty), 8)
                        if prev_part1_qty > 0:
                            effective_qty = float(matched_prev.get("quantity", calc_rem)) if matched_prev.get("quantity") is not None else calc_rem
                        else:
                            effective_qty = qty
                    else:
                        json_offset_qty = float(matched_prev.get("offset_sold_qty", 0.0) or 0.0)
                        prev_offset_qty = max(json_offset_qty, excel_offset_qty)
                        prev_offset_proceeds = max(float(matched_prev.get("offset_sold_proceeds", 0.0) or 0.0), excel_offset_proceeds)
                        prev_pool_saved_ratio = float(matched_prev.get("part1_pool_saved_ratio", 0.0) or 0.0)
                        prev_offset_used = float(matched_prev.get("offset_used_usdt", 0.0) or 0.0)
                        prev_offset_cnt = int(matched_prev.get("offset_count", 0) or 0)
                        calc_rem = round(max(0.0, init_qty - prev_part1_qty - prev_offset_qty), 8)
                        if prev_part1_qty > 0 or prev_offset_qty > 0:
                            if matched_prev.get("quantity") is not None and excel_offset_qty <= json_offset_qty + 1e-8:
                                effective_qty = float(matched_prev.get("quantity", calc_rem))
                            else:
                                effective_qty = calc_rem
                        else:
                            effective_qty = qty

                    prev_rescue_stage2 = bool(matched_prev.get("rescue_stage2", False))
                    prev_target = float(matched_prev.get("target_price", target_price) or target_price)
                    prev_pres = float(matched_prev.get("preservation_line", prev_target) or prev_target)

                    new_rounds[r_key] = {
                        "stage": prev_stage,
                        "is_dummy": is_dummy,
                        "dummy_reason": (excel_dummy_reason or _clean_dummy_reason(matched_prev.get("dummy_reason", ""))) if is_dummy else "",
                        "buy_date": buy_date_str or str(matched_prev.get("buy_date", "") or ""),
                        "buy_price": buy_price,
                        "initial_quantity": init_qty,
                        "quantity": effective_qty,
                        "part1_sold_qty": prev_part1_qty,
                        "part1_sold_price": matched_prev.get("part1_sold_price", None),
                        "part1_sold_pct": matched_prev.get("part1_sold_pct", None),
                        "part1_sold_at": matched_prev.get("part1_sold_at", None),
                        "part1_pool_saved_ratio": prev_pool_saved_ratio,
                        "target_price": prev_target if prev_rescue_stage2 else target_price,
                        "preservation_line": prev_pres,
                        "stage2_entered_at": matched_prev.get("stage2_entered_at", None),
                        "rescue_mode": bool(matched_prev.get("rescue_mode", False)),
                        "deep_loss_seen": bool(matched_prev.get("deep_loss_seen", False)),
                        "rescue_stage2": prev_rescue_stage2,
                        "offset_sold_qty": prev_offset_qty,
                        "offset_sold_proceeds": prev_offset_proceeds,
                        "offset_used_usdt": prev_offset_used,
                        "offset_count": prev_offset_cnt,
                        "crash_cycle_active": (
                            (bool(matched_prev.get("crash_cycle_active")) if "crash_cycle_active" in matched_prev else None)
                            if (is_dummy and _is_crash_dummy_reason(excel_dummy_reason or matched_prev.get("dummy_reason", "")))
                            else False
                        ),
                    }
                else:
                    rem_qty = qty if is_dummy else round(max(0.0, qty - excel_offset_qty), 8)
                    init_rescue = False
                    if buy_date_str and not ENABLE_HARD_TIMECUT:
                        try:
                            b_d = datetime.strptime(buy_date_str, "%Y-%m-%d").date()
                            held_d = (datetime.now(KST).date() - b_d).days
                            if held_d > MAX_HOLD_DAYS_NORMAL:
                                init_rescue = True
                        except Exception:
                            pass
                    new_rounds[r_key] = {
                        "stage": 1,
                        "is_dummy": is_dummy,
                        "dummy_reason": excel_dummy_reason if is_dummy else "",
                        "buy_date": buy_date_str,
                        "buy_price": buy_price,
                        "initial_quantity": qty,
                        "quantity": rem_qty,
                        "part1_sold_qty": 0.0,
                        "part1_sold_price": None,
                        "part1_sold_pct": None,
                        "part1_sold_at": None,
                        "part1_pool_saved_ratio": 0.0,
                        "target_price": target_price,
                        "preservation_line": target_price,
                        "stage2_entered_at": None,
                        "rescue_mode": init_rescue,
                        "deep_loss_seen": False,
                        "rescue_stage2": False,
                        "offset_sold_qty": 0.0 if is_dummy else excel_offset_qty,
                        "offset_sold_proceeds": 0.0 if is_dummy else excel_offset_proceeds,
                        "offset_used_usdt": 0.0,
                        "offset_count": 0 if is_dummy else (1 if excel_offset_qty > 0 else 0),
                        "crash_cycle_active": (None if (is_dummy and _is_crash_dummy_reason(excel_dummy_reason)) else False),
                    }

        # 급락더미 사이클 플래그 구버전 이관: 키가 없던(None) 급락더미는 현재 카운터만큼 최근 차수에만 활성 부여
        pending_keys = [k for k, r in new_rounds.items() if r.get("crash_cycle_active") is None]
        if pending_keys:
            try:
                cur_streak = max(0, int(stock_dict.get("crash_dummy_streak", 0) or 0))
            except Exception:
                cur_streak = 0
            already_active = sum(1 for r in new_rounds.values() if r.get("crash_cycle_active") is True)
            need = max(0, cur_streak - already_active)
            candidates = [
                k for k in pending_keys
                if int(new_rounds[k].get("stage", 1)) == 1 and float(new_rounds[k].get("part1_sold_qty", 0.0) or 0.0) <= 0
            ]
            candidates.sort(key=lambda k: float(new_rounds[k].get("buy_price", 0.0) or 0.0))
            candidates.sort(key=lambda k: str(new_rounds[k].get("buy_date", "") or ""), reverse=True)
            chosen = set(candidates[:need])
            for k in pending_keys:
                new_rounds[k]["crash_cycle_active"] = (k in chosen)
            print(f"[급락더미 사이클 이관] {stock_code}: 플래그 미존재 {len(pending_keys)}개 중 {len(chosen)}개 활성 부여 (카운터 {cur_streak})")

        # 불변식 자가 보정: streak == min(max, 활성 급락더미 차수 수)
        active_n = count_active_crash_cycle_rounds(new_rounds)
        expected_streak = min(max_s, active_n) if max_s > 0 else active_n
        try:
            saved_streak = int(stock_dict.get("crash_dummy_streak", 0) or 0)
        except Exception:
            saved_streak = 0
        if saved_streak != expected_streak:
            stock_dict["crash_dummy_streak"] = expected_streak
            stock_dict["crash_dummy_updated_at"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
            stock_dict["crash_dummy_last_note"] = f"활성 급락더미 {active_n}개 기준 카운터 자가 보정 ({saved_streak} -> {expected_streak})"
            print(f"[급락더미 카운터 자가보정] {stock_code}: {saved_streak} -> {expected_streak} (활성 급락더미 {active_n}개)")

        stock_dict["rounds"] = new_rounds

        # 2. 미청산 SHORT 행만 독립 추출하여 진입가(매수가) 기준 오름차순 정렬 및 1~M차 앞당김 동기화
        max_short_s = get_short_surge_dummy_max_streak()
        if has_saved_short_streak:
            try:
                cur_sv = max(0, int(stock_dict.get("short_surge_dummy_streak", 0) or 0))
                stock_dict["short_surge_dummy_streak"] = min(max_short_s, cur_sv) if max_short_s > 0 else cur_sv
            except Exception:
                stock_dict["short_surge_dummy_streak"] = 0
        else:
            stock_dict["short_surge_dummy_streak"] = _infer_short_surge_dummy_streak_from_df(short_data)

        active_short_rows = short_data[short_data["매도가"].isna()].copy()
        prev_short_rounds = dict(short_rounds)
        new_short_rounds = {}
        used_prev_short_keys = set()

        if not active_short_rows.empty:
            active_short_rows["_buy_price_num"] = pd.to_numeric(active_short_rows["매수가"], errors="coerce").fillna(0.0)
            active_short_rows["_orig_idx"] = active_short_rows.index
            active_short_rows = active_short_rows.sort_values(by=["_buy_price_num", "_orig_idx"], ascending=[True, True])

            for seq_idx, (idx, row) in enumerate(active_short_rows.iterrows(), start=1):
                old_r_num = int(row["차수"]) if pd.notna(row["차수"]) else seq_idx
                new_r_num = seq_idx
                if old_r_num != new_r_num:
                    df.loc[idx, "차수"] = new_r_num
                    excel_updated = True

                r_key = str(new_r_num)
                entry_price = float(row["매수가"])
                qty = float(row["수량"])
                short_target_price = entry_price * (1.0 - SHORT_SELL_PROFIT_PCT)
                short_sl_price = (entry_price * (1.0 + SHORT_HARD_STOP_LOSS_PCT)) if SHORT_HARD_STOP_LOSS_PCT > 0 else 0.0
                is_dummy = _to_bool_safe(row.get("더미여부", False))
                excel_dummy_reason = _clean_dummy_reason(row.get("더미사유", "")) if is_dummy else ""

                raw_date = row.get("날짜", None)
                if isinstance(raw_date, pd.Timestamp):
                    buy_date_str = raw_date.strftime("%Y-%m-%d")
                elif raw_date is not None and not pd.isna(raw_date):
                    s_dt = str(raw_date).strip()
                    buy_date_str = "" if s_dt.lower() in ("nat", "nan", "none", "") else s_dt[:10]
                else:
                    buy_date_str = ""

                matched_prev = None
                old_key = str(old_r_num)
                if old_key in prev_short_rounds and old_key not in used_prev_short_keys:
                    p_info = prev_short_rounds[old_key]
                    p_init_qty = float(p_info.get("initial_quantity", p_info.get("quantity", 0.0)) or 0.0)
                    p_rem_qty = float(p_info.get("quantity", 0.0) or 0.0)
                    p_is_dummy = bool(p_info.get("is_dummy", False))
                    if p_is_dummy == is_dummy and abs(float(p_info.get("buy_price", 0.0)) - entry_price) < 0.05 and (abs(p_init_qty - qty) < 0.02 or abs(p_rem_qty - qty) < 0.02):
                        matched_prev = p_info
                        used_prev_short_keys.add(old_key)
                if matched_prev is None:
                    for pk, p_info in prev_short_rounds.items():
                        if pk in used_prev_short_keys:
                            continue
                        p_init_qty = float(p_info.get("initial_quantity", p_info.get("quantity", 0.0)) or 0.0)
                        p_rem_qty = float(p_info.get("quantity", 0.0) or 0.0)
                        p_is_dummy = bool(p_info.get("is_dummy", False))
                        if p_is_dummy == is_dummy and abs(float(p_info.get("buy_price", 0.0)) - entry_price) < 0.05 and (abs(p_init_qty - qty) < 0.02 or abs(p_rem_qty - qty) < 0.02):
                            matched_prev = p_info
                            used_prev_short_keys.add(pk)
                            break

                if matched_prev is not None:
                    prev_stage = int(matched_prev.get("stage", 1))
                    init_qty = float(matched_prev.get("initial_quantity", qty) or qty)
                    prev_part1_qty = float(matched_prev.get("part1_sold_qty", 0.0) or 0.0)
                    calc_rem = round(max(0.0, init_qty - prev_part1_qty), 8)
                    if prev_part1_qty > 0:
                        effective_qty = float(matched_prev.get("quantity", calc_rem)) if matched_prev.get("quantity") is not None else calc_rem
                    else:
                        effective_qty = qty
                    prev_pres = float(matched_prev.get("preservation_line", short_target_price) or short_target_price)
                    new_short_rounds[r_key] = {
                        "side": "SHORT",
                        "stage": prev_stage,
                        "is_dummy": is_dummy,
                        "dummy_reason": (excel_dummy_reason or _clean_dummy_reason(matched_prev.get("dummy_reason", ""))) if is_dummy else "",
                        "buy_date": buy_date_str or str(matched_prev.get("buy_date", "") or ""),
                        "buy_price": entry_price,
                        "initial_quantity": init_qty,
                        "quantity": effective_qty,
                        "part1_sold_qty": prev_part1_qty,
                        "part1_sold_price": matched_prev.get("part1_sold_price", None),
                        "part1_sold_pct": matched_prev.get("part1_sold_pct", None),
                        "part1_sold_at": matched_prev.get("part1_sold_at", None),
                        "part1_pool_saved_ratio": float(matched_prev.get("part1_pool_saved_ratio", 0.0) or 0.0),
                        "target_price": short_target_price,
                        "preservation_line": prev_pres,
                        "stop_loss_price": short_sl_price,
                        "stage2_entered_at": matched_prev.get("stage2_entered_at", None),
                        "surge_cycle_active": (
                            (bool(matched_prev.get("surge_cycle_active")) if "surge_cycle_active" in matched_prev else False)
                            if (is_dummy and _is_short_surge_dummy_reason(excel_dummy_reason or matched_prev.get("dummy_reason", "")))
                            else False
                        ),
                    }
                else:
                    new_short_rounds[r_key] = {
                        "side": "SHORT",
                        "stage": 1,
                        "is_dummy": is_dummy,
                        "dummy_reason": excel_dummy_reason if is_dummy else "",
                        "buy_date": buy_date_str,
                        "buy_price": entry_price,
                        "initial_quantity": qty,
                        "quantity": qty,
                        "part1_sold_qty": 0.0,
                        "part1_sold_price": None,
                        "part1_sold_pct": None,
                        "part1_sold_at": None,
                        "part1_pool_saved_ratio": 0.0,
                        "target_price": short_target_price,
                        "preservation_line": short_target_price,
                        "stop_loss_price": short_sl_price,
                        "stage2_entered_at": None,
                        "surge_cycle_active": False,
                    }

        active_short_surge_n = count_active_short_surge_cycle_rounds(new_short_rounds)
        expected_short_streak = min(max_short_s, active_short_surge_n) if max_short_s > 0 else active_short_surge_n
        try:
            saved_short_streak = int(stock_dict.get("short_surge_dummy_streak", 0) or 0)
        except Exception:
            saved_short_streak = 0
        if saved_short_streak != expected_short_streak:
            stock_dict["short_surge_dummy_streak"] = expected_short_streak
            stock_dict["short_surge_dummy_updated_at"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
            stock_dict["short_surge_dummy_last_note"] = f"활성 급등더미 {active_short_surge_n}개 기준 카운터 자가 보정 ({saved_short_streak} -> {expected_short_streak})"

        stock_dict["short_rounds"] = new_short_rounds

        if excel_updated:
            try:
                매매기록저장(df)
            except Exception as e:
                print(f"[차수 정렬 엑셀 자동 보정 저장 실패] {e}")
    else:
        stock_dict.setdefault("crash_dummy_streak", 0)
        stock_dict.setdefault("short_surge_dummy_streak", 0)
        stock_dict.setdefault("short_rounds", {})

    save_round_state(state)
    return state

def update_round_stage(
    stock_code,
    round_number,
    stage,
    preservation_line=None,
    target_price=None,
    buy_price=None,
    quantity=None,
    initial_quantity=None,
    part1_sold_qty=None,
    part1_sold_price=None,
    part1_sold_pct=None,
    part1_sold_at=None,
    buy_date=None,
    part1_pool_saved_ratio=None,
    rescue_mode=None,
    deep_loss_seen=None,
    rescue_stage2=None,
    offset_sold_qty=None,
    offset_sold_proceeds=None,
    offset_used_usdt=None,
    offset_count=None,
    is_dummy=None,
    dummy_reason=None,
    crash_cycle_active=None,
):
    state = load_round_state()
    stock_dict = state.setdefault(stock_code, {})
    stock_dict.setdefault("offset_pool_usdt", 0.0)
    stock_dict.setdefault("offset_total_used_usdt", 0.0)
    stock_dict.setdefault("crash_dummy_streak", 0)
    rounds = stock_dict.setdefault("rounds", {})
    r_key = str(int(round_number))
    r_info = rounds.setdefault(r_key, {})

    r_info["stage"] = int(stage)
    if preservation_line is not None:
        r_info["preservation_line"] = float(preservation_line)
    if target_price is not None:
        r_info["target_price"] = float(target_price)
    if buy_price is not None:
        r_info["buy_price"] = float(buy_price)
    if quantity is not None:
        r_info["quantity"] = float(quantity)
    if initial_quantity is not None:
        r_info["initial_quantity"] = float(initial_quantity)
    if part1_sold_qty is not None:
        r_info["part1_sold_qty"] = float(part1_sold_qty)
    if part1_sold_price is not None:
        r_info["part1_sold_price"] = float(part1_sold_price)
    if part1_sold_pct is not None:
        r_info["part1_sold_pct"] = float(part1_sold_pct)
    if part1_sold_at is not None:
        r_info["part1_sold_at"] = str(part1_sold_at)
    if buy_date is not None:
        r_info["buy_date"] = str(buy_date)
    if part1_pool_saved_ratio is not None:
        r_info["part1_pool_saved_ratio"] = float(part1_pool_saved_ratio)
    if rescue_mode is not None:
        r_info["rescue_mode"] = bool(rescue_mode)
    if deep_loss_seen is not None:
        r_info["deep_loss_seen"] = bool(deep_loss_seen)
    if rescue_stage2 is not None:
        r_info["rescue_stage2"] = bool(rescue_stage2)
    if offset_sold_qty is not None:
        r_info["offset_sold_qty"] = float(offset_sold_qty)
    if offset_sold_proceeds is not None:
        r_info["offset_sold_proceeds"] = float(offset_sold_proceeds)
    if offset_used_usdt is not None:
        r_info["offset_used_usdt"] = float(offset_used_usdt)
    if offset_count is not None:
        r_info["offset_count"] = int(offset_count)
    if is_dummy is not None:
        r_info["is_dummy"] = bool(is_dummy)
    if dummy_reason is not None:
        r_info["dummy_reason"] = _clean_dummy_reason(dummy_reason)
    if crash_cycle_active is not None:
        r_info["crash_cycle_active"] = bool(crash_cycle_active)
    if stage == 2 and not r_info.get("stage2_entered_at"):
        r_info["stage2_entered_at"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")

    save_round_state(state)
    return r_info

def remove_round_from_state(stock_code, round_number):
    state = load_round_state()
    r_key = str(int(round_number))
    if stock_code in state and "rounds" in state[stock_code]:
        if r_key in state[stock_code]["rounds"]:
            del state[stock_code]["rounds"][r_key]
            save_round_state(state)

def has_active_stage2_rounds(stock_code):
    """엑셀 및 상태 파일을 동기화한 뒤, 현재 2단계(stage == 2)에 진입한 미매도 차수가 1개 이상 존재하는지 확인합니다."""
    df = 매매기록불러오기()
    state = sync_round_state_from_excel(df, stock_code)
    rounds_dict = state.get(stock_code, {}).get("rounds", {})
    return any(int(r.get("stage", 1)) == 2 for r in rounds_dict.values())


def update_short_round_stage(
    stock_code,
    round_number,
    stage,
    preservation_line=None,
    target_price=None,
    stop_loss_price=None,
    buy_price=None,
    quantity=None,
    initial_quantity=None,
    part1_sold_qty=None,
    part1_sold_price=None,
    part1_sold_pct=None,
    part1_sold_at=None,
    buy_date=None,
    part1_pool_saved_ratio=None,
    is_dummy=None,
    dummy_reason=None,
    surge_cycle_active=None,
):
    state = load_round_state()
    stock_dict = state.setdefault(stock_code, {})
    stock_dict.setdefault("offset_pool_usdt", 0.0)
    stock_dict.setdefault("offset_total_used_usdt", 0.0)
    stock_dict.setdefault("short_surge_dummy_streak", 0)
    short_rounds = stock_dict.setdefault("short_rounds", {})
    r_key = str(int(round_number))
    r_info = short_rounds.setdefault(r_key, {})

    r_info["side"] = "SHORT"
    r_info["stage"] = int(stage)
    if preservation_line is not None:
        r_info["preservation_line"] = float(preservation_line)
    if target_price is not None:
        r_info["target_price"] = float(target_price)
    if stop_loss_price is not None:
        r_info["stop_loss_price"] = float(stop_loss_price)
    if buy_price is not None:
        r_info["buy_price"] = float(buy_price)
    if quantity is not None:
        r_info["quantity"] = float(quantity)
    if initial_quantity is not None:
        r_info["initial_quantity"] = float(initial_quantity)
    if part1_sold_qty is not None:
        r_info["part1_sold_qty"] = float(part1_sold_qty)
    if part1_sold_price is not None:
        r_info["part1_sold_price"] = float(part1_sold_price)
    if part1_sold_pct is not None:
        r_info["part1_sold_pct"] = float(part1_sold_pct)
    if part1_sold_at is not None:
        r_info["part1_sold_at"] = str(part1_sold_at)
    if buy_date is not None:
        r_info["buy_date"] = str(buy_date)
    if part1_pool_saved_ratio is not None:
        r_info["part1_pool_saved_ratio"] = float(part1_pool_saved_ratio)
    if is_dummy is not None:
        r_info["is_dummy"] = bool(is_dummy)
    if dummy_reason is not None:
        r_info["dummy_reason"] = _clean_dummy_reason(dummy_reason)
    if surge_cycle_active is not None:
        r_info["surge_cycle_active"] = bool(surge_cycle_active)
    if stage == 2 and not r_info.get("stage2_entered_at"):
        r_info["stage2_entered_at"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")

    save_round_state(state)
    return r_info


def remove_short_round_from_state(stock_code, round_number):
    state = load_round_state()
    r_key = str(int(round_number))
    if stock_code in state and "short_rounds" in state[stock_code]:
        if r_key in state[stock_code]["short_rounds"]:
            del state[stock_code]["short_rounds"][r_key]
            save_round_state(state)


def has_active_intraday_watch_targets(stock_code):
    """
    일반 5분 크론탭 턴에 실시간 시세 감시가 필요한지 판정합니다.
    1) 롱 stage == 2 차수 존재
    2) (ENABLE_SHORT_STRATEGY=True 시) 숏 stage == 2 차수 존재
    3) (ENABLE_SHORT_STRATEGY=True & SHORT_HARD_STOP_LOSS_PCT > 0 시) 미청산 숏(급등더미 제외) 존재 → 장중 -15% 비상 하드손절 감시
    """
    df = 매매기록불러오기()
    state = sync_round_state_from_excel(df, stock_code)
    stock_state = state.get(stock_code, {})
    long_rounds = stock_state.get("rounds", {})
    if any(int(r.get("stage", 1)) == 2 for r in long_rounds.values()):
        return True
    if ENABLE_SHORT_STRATEGY:
        short_rounds = stock_state.get("short_rounds", {})
        if any(int(r.get("stage", 1)) == 2 for r in short_rounds.values()):
            return True
        if float(SHORT_HARD_STOP_LOSS_PCT or 0.0) > 0.0:
            for r in short_rounds.values():
                is_surge_dum = bool(r.get("is_dummy", False)) and _is_short_surge_dummy_reason(r.get("dummy_reason", ""))
                if not is_surge_dum and float(r.get("quantity", 0.0) or 0.0) > 0.0:
                    return True
    return False


# =========================
# ✅ 최초 투자금 (USDT) — 종목별 첫 매수 기준금액. 여기서만 수정하세요.
#   - 전 차수 풀가동 유닛(20분할): 롱 15차(일반10+1.5배5 = 17.5유닛) + 숏 4차×0.5배(2.0유닛) = 19.5유닛
#   - 전용 배정 시드별 권장 INITIAL_INVEST_USDT (원금 ÷ 20):
#       ·  1,000 USDT →  50 USDT (숏 1회  25.0 USDT)
#       ·  1,500 USDT →  75 USDT (숏 1회  37.5 USDT)
#       ·  2,000 USDT → 100 USDT (숏 1회  50.0 USDT)
#       ·  3,000 USDT → 150 USDT (숏 1회  75.0 USDT, 기본값)
#       · 10,000 USDT → 500 USDT (숏 1회 250.0 USDT)
# =========================
INITIAL_INVEST_USDT = 150

# =========================
# ✅ 시장 무시 실행 토글
#   - True  : 미국장 개장 여부를 무시하고 무조건 실행 (장 마감/휴장에도 매수·매도 로직 실행)
#             → 비트겟은 24시간 거래되므로, 미국장과 무관하게 돌리고 싶을 때 사용
#   - False : 기존 동작. 미국장(LS 기준)이 열렸을 때만 실행, 닫혔으면 알림만 보내고 스킵
# =========================
IGNORE_MARKET_OPEN = True

# =========================
# ✅ 전략 설정
# =========================
BUY_DROP_PCT = 0.015
BUY_DAILY_DIRECTION_FILTER = True       # V3 동일: 전일 종가 대비 하락(daily_change < 0%) 필수 필터 (갭상승 후 음봉 차단)
BUY_PREV_CLOSE_DROP_PCT = 0.030         # V3 동일: 전일 종가 대비 -3.0% 이하 하락 시 매수 허용 (0 이하 설정 시 비활성)
SELL_PROFIT_PCT = 0.025

MAX_HOLD_DAYS_NORMAL = 40
MAX_HOLD_DAYS_HIGH_DROP = 40  # 일반/대폭락 매수 모두 40일(41일차 구제 모드 전환) 기준으로 통일

# =========================
# ✅ 보유일별 목표 수익률 하향(B 전략) & 구제 적립금 상계(D 전략) 설정
# =========================
ENABLE_HARD_TIMECUT = False             # False: 기계적 강제 손절 폐지 -> 41일차(held_days > 40)부터 구제 모드 전환
STEPDOWN_BREAKEVEN_START_DAYS = 26       # 26~40일: 본전 탈출 구간 시작 경과일 (0~25일은 기존 +2.5% 적용)
STEPDOWN_BREAKEVEN_PCT = 0.002           # 26~40일 본전 탈출 목표(+0.2%) 및 구제 2단계 본전 래칫 잠금선
ENABLE_OFFSET_RESCUE = True             # D 전략: 하위 차수 익절 수익 적립 및 구제 상계 청산 활성화
RESCUE_REBOUND_TRIGGER_PCT = -0.10      # 41일~ 깊은 손실 차수의 반등 추세추종(stage=2) 진입 및 초기 보존선 (-10.0%)
OFFSET_PROFIT_SAVE_RATIO = 1.0          # 구제 대기 차수 보유 시 하위 익절 순수익 중 적립금 적립 비율 (1.0 = 100%)
MIN_OFFSET_ORDER_USDT = 10.0            # 부분 상계 주문 1회 최소 실행 금액 (비트겟 최소 5 USDT 대비 2배 안전마진)
MIN_REMAINING_DUST_USDT = 6.0           # 부분 상계 후 최소 잔여 평가금액 (자투리 미청산 방지)

# =========================
# ✅ 선물 계좌 보호용 매수 브레이크 설정 (급락 더미는 브레이크 카운트에서 제외)
# =========================
MAX_ACTIVE_ROUNDS = 15                  # 최대 동시 보유 허용 차수 (실매수 + 잔고부족 더미 기준, 초과 시 신규 매수 보류)
HEAVY_HOLD_ROUND_THRESHOLD = 10         # 다차수 과부하 기준 (실매수 + 잔고부족 더미 10개 이상 보유 시 매수 기준 강화)
HEAVY_HOLD_BUY_DROP_PCT = 0.030         # 다차수 과부하 구간 시가 대비 하락 매수 기준 (-3.0%)
HEAVY_HOLD_PREV_CLOSE_BUY_DROP_PCT = 0.045  # 다차수 과부하 구간 전일 종가 대비 하락 매수 기준 (-4.5%)

# =========================
# ✅ 급락률 트리거 기반 전략적 더미 매수 설정 (방안 A - 방식 2: 당일 즉시 판정)
#   - ENABLE_CRASH_DUMMY_BUY = True  : 급락 발생 시 전략적 더미 매수 적용 (기본값)
#                                      (다음 신호 당일 급락 지속 시 추가 더미, 일반 하락 진정 시 즉시 실매수 전환)
#   - CRASH_DUMMY_MAX_STREAK = 0     : 0 이하 설정 시 무제한 방어(진정될 때까지 계속 더미), 양수 N 설정 시 최대 N회 제한
#   - ENABLE_CRASH_DUMMY_BUY = False : 전략적 급락 더미 매수 비활성화 (기존 매수 동작과 100% 동일)
# =========================
ENABLE_CRASH_DUMMY_BUY = True           # ★ 사용자 설정 토글 (True: 사용 / False: 미사용)
CRASH_DUMMY_MAX_STREAK = 2              # 연속 급락 시 전략적 더미 최대 횟수 (0 이하: 무제한, 양수 N: 최대 N회 후 실매수)
CRASH_OPEN_DROP_PCT = 0.060             # 급락 기준 ①: 당일 시가 대비 -6.0% 이상 하락 (0 이하 설정 시 비활성)
CRASH_PREV_CLOSE_DROP_PCT = 0.080       # 급락 기준 ②: 전일 종가 대비 -8.0% 이상 하락 (갭하락 포착용, 0 이하 설정 시 비활성)
CRASH_DUMMY_SKIP_ON_HIGH_DROP = False   # True 시 40일 고점대비 -40% 대폭락 구간에서는 급락 더미 생략 후 즉시 실매수
CRASH_DUMMY_SKIP_STAGE2 = True          # True 시 급락 더미는 1차 조건 충족 시 2단계 트레일링 생략 후 즉시 100% 가상 전량 청산

# 고점 계산 기간 (2026-08-06: LS떨사오팔봇과 통일, 백테스팅 최적값)
LOOKBACK_DAYS = 40

HIGH_DROP_THRESHOLD = 0.40   # 고점대비 하락 판정 (2026-08-06: 0.35 → 0.40)
HIGH_DROP_INVEST_MULTIPLIER = 1.5   # 하락시 매수 증액 배수 (2026-08-06: 2.0 → 1.5)
HIGH_DROP_ADJ_WEIGHT = 1.5          # 하락시 복리 조정 가중치 (2026-08-06: 2.0 → 1.5)
ADJ_DIVISOR = 20.0                  # ★ 복리 조정률 분모 현실화 (기존 7.0 → 20.0: 20분할 계좌 성장률과 1:1 동기화)

SELL_FEE_RATE = 0.0006  # 0.06%

# =========================
# ✅ 2단계 추세추종 및 1차 분할익절 설정
# =========================
TREND_TIMEFRAME = "1h"               # 추세 판정 캔들 시간프레임 (SOXL 변동성 대응: "4h" → "1h" 적용)
TREND_MA_PERIOD = 5                  # 이동평균선 기간 (예: 5 → 5MA, 10 → 10MA)
TREND_OHLCV_LIMIT = 10               # 추세 판정용 OHLCV 조회 캔들 수
TREND_MA_BUFFER_PCT = 0.004          # ★ 낮 시간대(장외 횡보) 1h 5MA 노이즈 방지용 버퍼 (0.004 = 0.4%: 직전 완성봉 종가 < 5MA × 0.996 일 때 이탈 판정)
TREND_MA_INTRABAR_EMERGENCY_PCT = 0.018  # ★ 1h 완성봉 마감 전 실시간 급락 비상 탈출 버퍼 (0.018 = 1.8%: 현재가 < 5MA × 0.982 시 즉시 매도, 0 이하 비활성)
PRESERVATION_LINE_MULTIPLIER = 0.998  # 보존선 방어 매도 계수 (현재가 ≤ 보존선 × 이 값이면 매도)
STAGE1_PARTIAL_SELL_PCT = 50         # ★ 1차 목표가 통과 시 즉시 분할익절할 비율(%) — 여기서 자유롭게 조정하세요!
                                     #   (예: 50 → 50% 익절 후 50% 2단계, 30 → 30% 익절 후 70% 2단계, 0 → 분할 없이 100% 2단계, 100 → 100% 즉시 전량 익절)
                                     #   ※ 50(백분율) 또는 0.50(비율) 모두 자동 인식합니다.
STAGE2_BRIEFING_INTERVAL_HOURS = 0   # 2단계 진입 차수 보유 시 정기 브리핑 발송 간격 (시간 단위, 0 이하 설정 시 비활성화 → 새벽 일일 점검 1회만 발송)

# =========================
# ✅ 조건부 오사떨팔 (Short) 양방향 확장 설정 (7~13차 가동범위 + 적극적 구제 부스터형 + 3대 자금 관리)
# =========================
ENABLE_SHORT_STRATEGY = True                # ★ 양방향 오사떨팔(Short) 마스터 토글 (False 시 기존 롱 단독 동작)
SHORT_POSITION_SIDE = "short"               # Bitget Hedge Mode 숏 포지션 방향

# 1) 히스테리시스 스위치 & 롱 차수 가동 범위 (시작 7차 ~ 상한 13차)
SHORT_SWITCH_ON_LONG_ROUNDS = 7             # ★ 시작 차수: 롱 브레이크 차수(실매수+잔고더미) >= 7개일 때 스위치 ON
SHORT_SWITCH_MAX_LONG_ROUNDS = 13           # ★ 최대 가동 상한: 롱 브레이크 차수 > 13개(14~15차 극단 바닥 구간) 도달 시 신규 숏 하드 차단 (0 이하 비활성)
SHORT_SWITCH_ON_UNDERWATER_ROUNDS = 3       # 보조 조건 ②: 진입가 대비 -12% 이하 깊은 물림 실매수 롱 >= 3개일 때 스위치 ON (단, 롱 브레이크 <= 13차 이내에서만 가동; 0 이하 비활성)
SHORT_SWITCH_UNDERWATER_DROP_PCT = 0.12     # 깊은 물림 판정 낙폭 기준 (-12.0%)
SHORT_SWITCH_ON_RESCUE_WAITING = True       # 보조 조건 ③: 41일+ 구제 모드(rescue_mode) 실매수 롱 >= 1개일 때 스위치 ON (단, 롱 브레이크 <= 13차 이내에서만 가동)
SHORT_SWITCH_OFF_LONG_ROUNDS = 4            # 꺼짐 기준: 보조 조건 ②·③이 모두 해소되고 롱 브레이크 차수 <= 4개 이하로 줄면 스위치 OFF

# 2) 하락 추세(역배열 레짐) 필수 필터
SHORT_REQUIRE_BEAR_MA_ALIGNMENT = True      # True: 현재가 < 일봉 20MA < 일봉 50MA 완전 역배열일 때만 신규 숏 진입 허용
SHORT_BEAR_FAST_MA = 20                     # 단기 추세 이평선 (일봉 20MA)
SHORT_BEAR_SLOW_MA = 50                     # 중기 추세 이평선 (일봉 50MA)

# 3) 오사 (Short 진입) 기준 & 차수/자금 보호 설정
SHORT_DAILY_DIRECTION_FILTER = True         # 전일 종가 대비 상승(daily_change > 0%) 필수 필터 (갭하락 후 양봉 오진입 차단)
SHORT_BUY_RISE_PCT = 0.030                  # 당일 시가 대비 +3.0% 이상 상승 시 숏 진입
SHORT_PREV_CLOSE_RISE_PCT = 0.045           # 전일 종가 대비 +4.5% 이상 상승 시 숏 진입 (시가 조건과 OR)
SHORT_MAX_ACTIVE_ROUNDS = 4                 # 최대 동시 보유 허용 숏 차수 (실숏 + 잔고부족 더미 숏 기준, 전략적 급등 더미는 4회 상한에서 제외)
SHORT_INVEST_RATIO = 0.5                    # ★ 자금해법 ①: 롱 기본 투자금 대비 숏 1회 진입 배수 (0.5 = 절반 금액, 4차수 합산 2.0유닛)
SHORT_RESERVE_LONG_UNITS = 2.0              # ★ 자금해법 ③: 롱 바닥 매수 보호용 최소 예비금 (가용잔고 >= 숏주문액 + 롱기본금×2.0 일 때만 실숏 실행, 0 이하 비활성)

# 4) 급등률 트리거 기반 전략적 더미 숏 (적극적 구제 부스터형 기본 채택: False / 보수형 전환 시 True)
ENABLE_SHORT_SURGE_DUMMY = False            # ★ 적극적 구제 부스터형 기본값(False: 하락장 장대양봉 반등도 즉시 실숏 타격 / True 설정 시 2회 더미 회피)
SHORT_SURGE_MAX_STREAK = 2                  # ENABLE_SHORT_SURGE_DUMMY=True 시 연속 급등 최대 2회 더미 방어 (0 이하 무제한)
SHORT_SURGE_OPEN_RISE_PCT = 0.060           # 급등 기준 ①: 당일 시가 대비 +6.0% 이상 급등
SHORT_SURGE_PREV_CLOSE_RISE_PCT = 0.080     # 급등 기준 ②: 전일 종가 대비 +8.0% 이상 급등
SHORT_SURGE_DUMMY_SKIP_STAGE2 = True        # 급등 더미는 1차 목표 도달 시 2단계 생략 즉시 100% 가상 청산

# 5) 떨팔 (Short 익절) & V자 반등 대비 2중 손절 안전벨트
SHORT_SELL_PROFIT_PCT = 0.035               # 0~13일 정상 구간 1차 익절 목표 (-3.5% 하락: 진입가 × 0.965)
SHORT_STEPDOWN_BREAKEVEN_START_DAYS = 14    # 14~20일 본전 탈출 구간 시작 경과일
SHORT_STEPDOWN_BREAKEVEN_PCT = 0.002        # 본전 탈출 목표 (-0.2% 하락: 진입가 × 0.998)
SHORT_MAX_HOLD_DAYS = 20                    # 20일 도달 시 장기 보유 방지 타임컷 청산 (무손절 구제모드 미적용)
SHORT_HARD_STOP_LOSS_PCT = 0.15             # ★ V자 반등 방어 ①: 진입가 대비 +15.0% 역행(손실 -15%) 시 5분 감시 즉시 손절
SHORT_REGIME_EXIT_MA_MULT = 1.02            # ★ V자 반등 방어 ②: 일일 점검 시 현재가 >= 일봉 20MA × 1.02 돌파 시 추세전환 일괄 청산
SHORT_PRESERVATION_LINE_MULTIPLIER = 1.002  # 숏 2단계 보존선 반등 방어 계수 (현재가 >= 보존선 × 1.002 시 방어 청산)

# 6) 구제 적립금(offset_pool_usdt) 연동 및 복리 격리
SHORT_PROFIT_TO_OFFSET_RATIO = 1.0          # 물린 롱(구제 대기 또는 -12% 이하) 존재 시 숏 순수익의 구제 적립금 적립 비율 (100%)
SHORT_LOSS_COVER_FROM_OFFSET_POOL = True    # 숏 손절 발생 시 기존 적립된 offset_pool_usdt 잔액에서 우선 상계 기록
SHORT_AFFECT_NEXT_INVEST = False            # 숏 손익의 투자금 시트(다음투자금) 복리 반영 여부 (False 권장: 롱 복리 엔진 보호)

def get_stage1_partial_sell_config():
    """
    STAGE1_PARTIAL_SELL_PCT 설정값을 읽어 (비율 0.0~1.0, 1차익절_%문자열, 잔여_%문자열, 1차익절_%수치)를 반환합니다.
    예: STAGE1_PARTIAL_SELL_PCT = 50 (또는 0.5) -> (0.5, "50%", "50%", 50.0)
    """
    raw = float(STAGE1_PARTIAL_SELL_PCT)
    ratio = (raw / 100.0) if raw > 1.0 else raw
    ratio = max(0.0, min(1.0, ratio))
    pct_val = round(ratio * 100.0, 1)
    rem_val = round(100.0 - pct_val, 1)
    pct_str = f"{int(pct_val)}%" if pct_val.is_integer() else f"{pct_val:.1f}%"
    rem_str = f"{int(rem_val)}%" if rem_val.is_integer() else f"{rem_val:.1f}%"
    return ratio, pct_str, rem_str, pct_val

def get_round_target_profile(held_days, max_hold_days=MAX_HOLD_DAYS_NORMAL):
    """
    보유 경과일(held_days)에 따른 목표 수익률 및 매도 단계 프로필을 반환합니다.
    반환: (target_pct, allow_stage2, is_rescue_mode, phase_label)
      - 0 ~ 25일 : 정상(+2.5%), allow_stage2=True, is_rescue_mode=False
      - 26 ~ 40일: 본전구간(+0.2%), allow_stage2=False, is_rescue_mode=False
      - 41일 ~   : 구제모드, allow_stage2=False, is_rescue_mode=True
    """
    d = max(0, int(held_days))
    m_days = max(int(STEPDOWN_BREAKEVEN_START_DAYS), int(max_hold_days))
    if d < int(STEPDOWN_BREAKEVEN_START_DAYS):
        return float(SELL_PROFIT_PCT), True, False, f"정상(+{SELL_PROFIT_PCT*100:.1f}%)"
    if d <= m_days:
        return float(STEPDOWN_BREAKEVEN_PCT), False, False, f"본전구간(+{STEPDOWN_BREAKEVEN_PCT*100:.1f}%)"
    return float(STEPDOWN_BREAKEVEN_PCT), False, True, "구제모드"

# =========================
# ✅ 데이터 재시도 설정
# =========================
DATA_RETRY_COUNT = 5
DATA_RETRY_SLEEP_SEC = 4

# =========================
# ✅ 전략 전체 재실행 설정
# =========================
STRATEGY_RETRY_INTERVAL_SEC = 60
STRATEGY_RETRY_MAX_WAIT_SEC = 1800


# =========================
# ✅ 데이터 조회 재시도 래퍼
#    "LS 데이터"만 재시도 처리
# =========================
def _값이_비정상(v):
    try:
        if v is None:
            return True
        if isinstance(v, str):
            s = v.strip().lower()
            if s in ("", "none", "nan", "nat"):
                return True
        if pd.isna(v):
            return True
        fv = float(v)
        if fv <= 0:
            return True
        return False
    except Exception:
        return True


def _최근_close_유효한지(ohlcv):
    try:
        if ohlcv is None or len(ohlcv) == 0:
            return False
        if "close" not in ohlcv.columns:
            return False

        recent_close = ohlcv["close"].tail(30)
        recent_close = pd.to_numeric(recent_close, errors="coerce").dropna()
        recent_close = recent_close[recent_close > 0]

        return len(recent_close) > 0
    except Exception:
        return False


def _장체크용_ohlcv_유효성체크(ohlcv):
    try:
        if ohlcv is None:
            return False, "OHLCV가 None"
        if not isinstance(ohlcv, pd.DataFrame):
            return False, f"OHLCV 타입 이상: {type(ohlcv)}"
        if len(ohlcv) == 0:
            return False, "OHLCV가 비어 있음"

        if "open" not in ohlcv.columns:
            return False, "OHLCV에 open 컬럼이 없음"
        if "close" not in ohlcv.columns:
            return False, "OHLCV에 close 컬럼이 없음"

        last_open = pd.to_numeric(pd.Series([ohlcv["open"].iloc[-1]]), errors="coerce").iloc[0]
        last_close = pd.to_numeric(pd.Series([ohlcv["close"].iloc[-1]]), errors="coerce").iloc[0]

        if _값이_비정상(last_open):
            return False, f"시가 비정상값: {last_open}"
        if _값이_비정상(last_close):
            return False, f"종가 비정상값: {last_close}"

        return True, "OK"
    except Exception as e:
        return False, str(e)


# ✅ 원본 LS 데이터 함수 백업
_원본_GetCurrentPrice = LsiUS.GetCurrentPrice
_원본_GetOhlcv = LsiUS.GetOhlcv


def _get_yf_current_price(stock_code):
    """야후 차트 API를 직접 호출하여 최신 가격(regularMarketPrice 또는 직전 종가)을 반환합니다."""
    try:
        import requests
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{stock_code}"
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        res = requests.get(url, headers=headers, params={"range": "1d", "interval": "1m"}, timeout=10)
        if res.status_code == 200:
            result = res.json().get("chart", {}).get("result", [])
            if result:
                meta = result[0].get("meta", {})
                price = meta.get("regularMarketPrice") or meta.get("chartPreviousClose") or meta.get("previousClose")
                if price and not _값이_비정상(price):
                    return float(price)
                quotes = result[0].get("indicators", {}).get("quote", [{}])[0].get("close", [])
                valid_closes = [c for c in quotes if c is not None and not _값이_비정상(c)]
                if valid_closes:
                    return float(valid_closes[-1])
    except Exception as e:
        print(f"[야후 현재가 폴백 조회 오류] {e}")
    return None


def _GetCurrentPrice_with_retry(stock_code, *args, **kwargs):
    last_err = None

    for attempt in range(1, DATA_RETRY_COUNT + 1):
        try:
            current_price = _원본_GetCurrentPrice(stock_code, *args, **kwargs)

            if not _값이_비정상(current_price):
                return float(current_price)

            last_err = f"현재가 비정상값: {current_price}"

        except Exception as e:
            last_err = str(e)

        print(f"[LS 현재가 재시도 {attempt}/{DATA_RETRY_COUNT}] {stock_code} - {last_err}")
        time.sleep(DATA_RETRY_SLEEP_SEC)

    # ✅ LS 시세 조회 실패 시 (주말/휴장/LS API 일시 장애 대응) 야후 직접 HTTP 폴백
    yf_price = _get_yf_current_price(stock_code)
    if yf_price is not None:
        print(f"[시세소스] {stock_code} 현재가 ← 야후 직접HTTP 폴백 (LS 응답 없음 대응): {yf_price}")
        return float(yf_price)

    msg = (
        f"⚠️ LS 데이터 조회 실패\n"
        f"🔹 종목: {stock_code}\n"
        f"🔹 항목: 현재가\n"
        f"🔹 재시도: {DATA_RETRY_COUNT}회\n"
        f"🔹 마지막 오류/값: {last_err}\n"
        f"💡 LS 및 야후 가격 데이터가 불안정하여 이번 실행을 중단합니다."
    )
    telegram_alert.SendMessage(msg)
    raise RuntimeError(f"{stock_code} LS 현재가 조회 실패: {last_err}")


def _GetOhlcv_with_retry(*args, **kwargs):
    market = args[0] if len(args) > 0 else kwargs.get("market", "UNKNOWN")
    stock_code = args[1] if len(args) > 1 else kwargs.get("stock_code", "UNKNOWN")
    limit = args[2] if len(args) > 2 else kwargs.get("limit", None)
    last_err = None

    for attempt in range(1, DATA_RETRY_COUNT + 1):
        try:
            # 전략용 조회는 yfinance 우선(실패 시 LS 폴백).
            # LS 는 장중 당일 시가가 확정 전이라 최대 0.41% 어긋난다(2026-08 실측).
            # 장체크·프로브용 소량 조회(limit<=10)는 LS 기존 경로를 그대로 쓴다.
            _kw = dict(kwargs)
            if not (limit is not None and int(limit) <= 10):
                _kw.setdefault("source", "yf_auto")
            ohlcv = _원본_GetOhlcv(*args, **_kw)

            if (
                str(market).upper() == "US"
                and str(stock_code).upper() == "AAPL"
                and limit is not None
                and int(limit) <= 10
            ):
                is_valid, reason = _장체크용_ohlcv_유효성체크(ohlcv)
                if is_valid:
                    return ohlcv
                last_err = reason

            else:
                if ohlcv is None:
                    last_err = "OHLCV가 None"
                elif not isinstance(ohlcv, pd.DataFrame):
                    last_err = f"OHLCV 타입 이상: {type(ohlcv)}"
                elif len(ohlcv) == 0:
                    last_err = "OHLCV가 비어 있음"
                elif "open" not in ohlcv.columns:
                    last_err = "OHLCV에 open 컬럼이 없음"
                elif "close" not in ohlcv.columns:
                    last_err = "OHLCV에 close 컬럼이 없음"
                else:
                    last_open = ohlcv["open"].iloc[-1]

                    if _값이_비정상(last_open):
                        last_err = f"시가 비정상값: {last_open}"
                    elif not _최근_close_유효한지(ohlcv):
                        last_err = "최근 30개 close 데이터가 유효하지 않음"
                    else:
                        return ohlcv

        except Exception as e:
            last_err = str(e)

        print(f"[LS OHLCV 재시도 {attempt}/{DATA_RETRY_COUNT}] {market} {stock_code} - {last_err}")
        time.sleep(DATA_RETRY_SLEEP_SEC)

    msg = (
        f"⚠️ LS 데이터 조회 실패\n"
        f"🔹 종목: {stock_code}\n"
        f"🔹 항목: OHLCV(시가/open, 종가/close)\n"
        f"🔹 재시도: {DATA_RETRY_COUNT}회\n"
        f"🔹 마지막 오류/값: {last_err}\n"
        f"💡 LS 시가/과거 고점 계산이 불가능하여 이번 실행을 중단합니다."
    )
    telegram_alert.SendMessage(msg)
    raise RuntimeError(f"{stock_code} LS OHLCV 조회 실패: {last_err}")


# ✅ LS 데이터 함수만 재시도 버전으로 교체
LsiUS.GetCurrentPrice = _GetCurrentPrice_with_retry
LsCommon.GetOhlcv = _GetOhlcv_with_retry


# =========================
# ✅ 투자금 시트 관리
# =========================
INVEST_SHEET_NAME = "투자금"

def 투자금시트_초기화_및_불러오기(stock_code, default_invest_money):
    default_invest_money = int(default_invest_money)

    if not os.path.exists(FILENAME):
        wb = Workbook()

        ws_trade = wb.active
        ws_trade.title = "매매기록"
        ws_trade.append(["차수", "날짜", "종목", "매수가", "수량", "고점대비하락조건", "매도가", "매도일", "매도수량", "더미여부"])

        ws = wb.create_sheet(INVEST_SHEET_NAME)
        ws.append(["종목", "투자금", "업데이트일", "마지막수익률(%)", "조정률(%)", "다음투자금"])
        ws.append([stock_code, int(default_invest_money), datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"), "", "", int(default_invest_money)])

        wb.save(FILENAME)
        return int(default_invest_money)

    wb = load_workbook(FILENAME)

    if INVEST_SHEET_NAME not in wb.sheetnames:
        ws = wb.create_sheet(INVEST_SHEET_NAME)
        ws.append(["종목", "투자금", "업데이트일", "마지막수익률(%)", "조정률(%)", "다음투자금"])
        ws.append([stock_code, int(default_invest_money), datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"), "", "", int(default_invest_money)])
        wb.save(FILENAME)
        return int(default_invest_money)

    ws = wb[INVEST_SHEET_NAME]

    stock_row = None
    for r in range(2, ws.max_row + 1):
        v = ws.cell(row=r, column=1).value
        if v == stock_code:
            stock_row = r
            break

    if stock_row is None:
        ws.append([stock_code, int(default_invest_money), datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"), "", "", int(default_invest_money)])
        wb.save(FILENAME)
        return int(default_invest_money)

    invest_val = ws.cell(row=stock_row, column=2).value
    try:
        invest_val = int(float(invest_val))
    except Exception:
        invest_val = int(default_invest_money)
        ws.cell(row=stock_row, column=2, value=int(invest_val))
        ws.cell(row=stock_row, column=3, value=datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"))
        ws.cell(row=stock_row, column=6, value=int(invest_val))
        wb.save(FILENAME)

    return int(invest_val)


def 투자금시트_업데이트(stock_code, new_invest_money, last_profit_pct, adj_pct):
    new_invest_money = int(new_invest_money)

    wb = load_workbook(FILENAME)
    if INVEST_SHEET_NAME not in wb.sheetnames:
        ws = wb.create_sheet(INVEST_SHEET_NAME)
        ws.append(["종목", "투자금", "업데이트일", "마지막수익률(%)", "조정률(%)", "다음투자금"])
    ws = wb[INVEST_SHEET_NAME]

    stock_row = None
    for r in range(2, ws.max_row + 1):
        v = ws.cell(row=r, column=1).value
        if v == stock_code:
            stock_row = r
            break

    if stock_row is None:
        ws.append([stock_code, int(new_invest_money), datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"), float(last_profit_pct), float(adj_pct), int(new_invest_money)])
    else:
        ws.cell(row=stock_row, column=2, value=int(new_invest_money))
        ws.cell(row=stock_row, column=3, value=datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"))
        ws.cell(row=stock_row, column=4, value=float(last_profit_pct))
        ws.cell(row=stock_row, column=5, value=float(adj_pct))
        ws.cell(row=stock_row, column=6, value=int(new_invest_money))

    wb.save(FILENAME)


# =========================
# ✅ 매매 기록 로드/저장
# =========================
def 매매기록불러오기():
    try:
        wb = load_workbook(FILENAME, read_only=True)
        has_trade_sheet = "매매기록" in wb.sheetnames
        wb.close()
        if has_trade_sheet:
            df = pd.read_excel(FILENAME, engine="openpyxl", sheet_name="매매기록")
        else:
            df = pd.read_excel(FILENAME, engine="openpyxl", sheet_name=0)

        if "매도일" in df.columns:
            df["매도일"] = df["매도일"].astype(str)
        if "날짜" in df.columns:
            df["날짜"] = pd.to_datetime(df["날짜"], errors="coerce").dt.strftime("%Y-%m-%d")

        if "고점대비하락조건" in df.columns:
            df["고점대비하락조건"] = df["고점대비하락조건"].apply(_to_bool_safe)
        if "더미여부" in df.columns:
            df["더미여부"] = df["더미여부"].apply(_to_bool_safe)
        if "더미사유" in df.columns:
            df["더미사유"] = df["더미사유"].apply(_clean_dummy_reason)
        if "포지션" not in df.columns:
            df["포지션"] = "LONG"
        else:
            df["포지션"] = df["포지션"].apply(_norm_position_side)

    except FileNotFoundError:
        print("매매 기록 파일이 없습니다.")
        df = pd.DataFrame(columns=["차수", "날짜", "종목", "포지션", "매수가", "수량", "고점대비하락조건", "매도가", "매도일", "매도수량", "더미여부", "더미사유"])
    except Exception:
        df = pd.DataFrame(columns=["차수", "날짜", "종목", "포지션", "매수가", "수량", "고점대비하락조건", "매도가", "매도일", "매도수량", "더미여부", "더미사유"])
    return df


def 매매기록저장(df):
    if "매도일" in df.columns:
        df["매도일"] = df["매도일"].astype(str)
    if "더미여부" in df.columns:
        df["더미여부"] = df["더미여부"].apply(_to_bool_safe)
    if "더미사유" in df.columns:
        df["더미사유"] = df["더미사유"].apply(_clean_dummy_reason)
    if "포지션" not in df.columns:
        df["포지션"] = "LONG"
    else:
        df["포지션"] = df["포지션"].apply(_norm_position_side)

    if os.path.exists(FILENAME):
        wb = load_workbook(FILENAME)
        trade_sheet_name = "매매기록"
        if trade_sheet_name not in wb.sheetnames:
            wb.create_sheet(trade_sheet_name, 0)
            wb.save(FILENAME)

        with pd.ExcelWriter(FILENAME, engine="openpyxl", mode="a", if_sheet_exists="replace") as writer:
            df.to_excel(writer, index=False, sheet_name=trade_sheet_name)
    else:
        wb = Workbook()
        ws_trade = wb.active
        ws_trade.title = "매매기록"
        ws_trade.append(["차수", "날짜", "종목", "매수가", "수량", "고점대비하락조건", "매도가", "매도일", "매도수량", "더미여부"])
        wb.save(FILENAME)

        with pd.ExcelWriter(FILENAME, engine="openpyxl", mode="a", if_sheet_exists="replace") as writer:
            df.to_excel(writer, index=False, sheet_name="매매기록")

    try:
        손익차트시트_갱신(df)
    except Exception as e:
        print(f"손익차트 시트 갱신 실패: {e}")


# =========================
# ✅ 손익차트 시트 (날짜별 일일/누적 실현손익)
# =========================
PNL_SHEET_NAME = "손익차트"


def _실현손익_시리즈(df):
    """매도 완료 건만 골라 매도일 기준 실현손익(USDT)을 계산한다 (더미 건 제외)."""
    if df is None or df.empty:
        return pd.DataFrame(columns=["매도일", "실현손익"])

    closed = df.copy()
    if "매도가" not in closed.columns:
        return pd.DataFrame(columns=["매도일", "실현손익"])

    closed = closed[pd.notna(closed["매도가"])].copy()
    if "더미여부" in closed.columns:
        closed = closed[~closed["더미여부"].apply(_to_bool_safe)].copy()
    if closed.empty:
        return pd.DataFrame(columns=["매도일", "실현손익"])

    buy = pd.to_numeric(closed.get("매수가"), errors="coerce")
    sell_qty = pd.to_numeric(closed.get("매도수량"), errors="coerce")
    if sell_qty.isna().all() and "수량" in closed.columns:
        sell_qty = pd.to_numeric(closed["수량"], errors="coerce")

    if "순매도가(수수료반영)" in closed.columns:
        net_sell = pd.to_numeric(closed["순매도가(수수료반영)"], errors="coerce")
    else:
        net_sell = pd.Series(float("nan"), index=closed.index)

    side_s = closed["포지션"].apply(_norm_position_side) if "포지션" in closed.columns else pd.Series("LONG", index=closed.index)
    is_short_s = (side_s == "SHORT")

    missing_net = net_sell.isna()
    if missing_net.any():
        raw_sell = pd.to_numeric(closed["매도가"], errors="coerce")
        fallback_net = raw_sell.where(~is_short_s, raw_sell * (1.0 + SELL_FEE_RATE))
        fallback_net = fallback_net.where(is_short_s, raw_sell * (1.0 - SELL_FEE_RATE))
        net_sell = net_sell.where(~missing_net, fallback_net)

    long_pnl = (net_sell - buy) * sell_qty
    short_pnl = (buy - net_sell) * sell_qty
    closed["실현손익"] = long_pnl.where(~is_short_s, short_pnl)
    closed["매도일"] = pd.to_datetime(closed["매도일"], errors="coerce")
    closed = closed[closed["매도일"].notna() & closed["실현손익"].notna()]
    return closed[["매도일", "실현손익"]]


def 손익차트시트_갱신(df=None):
    """매매기록 기반 날짜별 일일/누적 실현손익 시트·차트를 갱신한다.
    일일 실현손익이 0인 날짜는 표·그래프에서 제외한다.
    """
    if df is None:
        df = 매매기록불러오기()

    pnl_rows = _실현손익_시리즈(df)
    open_cnt = 0
    if df is not None and not df.empty and "매도가" in df.columns:
        open_mask = pd.isna(df["매도가"])
        if "더미여부" in df.columns:
            open_mask = open_mask & (~df["더미여부"].apply(_to_bool_safe))
        open_cnt = int(open_mask.sum())

    col_daily = "일일 실현손익(USDT)"
    col_cum = "누적 실현손익(USDT)"

    if pnl_rows.empty:
        daily = pd.DataFrame(columns=["기간", col_daily, col_cum])
        total_pnl = 0.0
    else:
        daily_sum = pnl_rows.groupby(pnl_rows["매도일"].dt.normalize())["실현손익"].sum().sort_index()
        # 일일 손익 0인 날은 기간·그래프에서 제외
        daily_sum = daily_sum[daily_sum.abs() > 1e-12]
        daily = pd.DataFrame({
            "기간": daily_sum.index.strftime("%Y-%m-%d"),
            col_daily: daily_sum.values,
            col_cum: daily_sum.cumsum().values,
        })
        total_pnl = float(daily_sum.sum()) if len(daily_sum) else 0.0

    if os.path.exists(FILENAME):
        wb = load_workbook(FILENAME)
    else:
        wb = Workbook()
        wb.active.title = "매매기록"

    if PNL_SHEET_NAME in wb.sheetnames:
        del wb[PNL_SHEET_NAME]
    ws = wb.create_sheet(PNL_SHEET_NAME)

    ws["A1"] = "실현 손익 추이"
    ws["A1"].font = Font(bold=True, size=14, color="595959")
    ws["A2"] = "지금까지 누적 실현손익(USDT)"
    ws["B2"] = round(total_pnl, 4)
    ws["B2"].font = Font(bold=True, size=14, color="C00000")
    ws["B2"].number_format = "0.00"
    ws["A3"] = "청산 완료 건수"
    ws["B3"] = int(len(pnl_rows))
    ws["A4"] = "미청산(보유) 건수"
    ws["B4"] = open_cnt
    ws["A5"] = "기준시각(KST)"
    ws["B5"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")

    start_row = 7
    for r_idx, row in enumerate(dataframe_to_rows(daily, index=False, header=True), start=start_row):
        for c_idx, value in enumerate(row, start=1):
            cell = ws.cell(row=r_idx, column=c_idx, value=value)
            if r_idx == start_row:
                cell.font = Font(bold=True)
                cell.alignment = Alignment(horizontal="center")
            elif c_idx >= 2 and isinstance(value, (int, float)):
                cell.number_format = "0.00"

    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 22
    ws.column_dimensions["C"].width = 22

    data_rows = len(daily)
    if data_rows > 0:
        cats = Reference(ws, min_col=1, min_row=start_row + 1, max_row=start_row + data_rows)
        data_daily = Reference(ws, min_col=2, min_row=start_row, max_row=start_row + data_rows)
        data_cum = Reference(ws, min_col=3, min_row=start_row, max_row=start_row + data_rows)

        bar = BarChart()
        bar.type = "col"
        bar.grouping = "clustered"
        bar.title = "실현 손익 추이 (단위: USDT)"
        bar.style = 10
        bar.width = 16
        bar.height = 12

        # X축 (세로 텍스트 회전으로 날짜 겹침 방지)
        bar.x_axis.delete = False
        bar.x_axis.axPos = "b"
        bar.x_axis.tickLblPos = "nextTo"
        bar.x_axis.majorTickMark = "out"
        bar.x_axis.txPr = RichText(
            bodyPr=RichTextProperties(
                anchor="ctr",
                anchorCtr="1",
                rot="-5400000",  # -90도 세로 회전
                spcFirstLastPara="1",
                vertOverflow="ellipsis",
                wrap="square",
            ),
            p=[Paragraph(pPr=ParagraphProperties(defRPr=CharacterProperties()), endParaRPr=CharacterProperties())],
        )

        # Y축 (손익 금액 눈금 정보 명확히 표시)
        bar.y_axis.delete = False
        bar.y_axis.axPos = "l"
        bar.y_axis.tickLblPos = "nextTo"
        bar.y_axis.majorTickMark = "out"
        bar.y_axis.number_format = "#,##0"
        bar.y_axis.majorGridlines = ChartLines()

        bar.add_data(data_daily, titles_from_data=True)
        bar.set_categories(cats)
        bar.shape = 4
        bar.gapWidth = 80
        bar.legend.position = "r"

        if bar.series:
            bar.series[0].graphicalProperties.solidFill = "5B9BD5"

        line = LineChart()
        line.add_data(data_cum, titles_from_data=True)
        line.set_categories(cats)
        if line.series:
            s = line.series[0]
            s.graphicalProperties.line.solidFill = "C00000"
            s.graphicalProperties.line.width = 25000  # EMU
            s.marker.symbol = "circle"
            s.marker.size = 5

        bar += line
        ws.add_chart(bar, "E2")

    wb.save(FILENAME)
    return total_pnl, open_cnt


# =========================
# ✅ 전략 공통 함수
# =========================
def 과거_고점찾기(stock_code, ohlcv=None):
    if ohlcv is None:
        ohlcv = LsCommon.GetOhlcv("US", stock_code)
    if len(ohlcv) >= LOOKBACK_DAYS:
        recent_ohlcv = ohlcv[-LOOKBACK_DAYS:]
    else:
        recent_ohlcv = ohlcv
    highest_price = recent_ohlcv["close"].max()
    return highest_price


def count_active_round_breakdown(active_rows) -> dict:
    """
    미매도 보유 차수를 실매수 / 잔고부족 더미 / 급락 더미로 분류합니다.
    - 전략적 급락 더미(더미여부=True & 더미사유가 '급락더미'로 시작)는 브레이크 카운트에서 제외합니다.
    - brake_cnt = real_cnt + funds_dummy_cnt
    """
    if active_rows is None or active_rows.empty:
        return {
            "total_cnt": 0,
            "real_cnt": 0,
            "dummy_cnt": 0,
            "funds_dummy_cnt": 0,
            "crash_dummy_cnt": 0,
            "brake_cnt": 0,
        }

    total_cnt = len(active_rows)
    has_dummy_col = "더미여부" in active_rows.columns
    has_reason_col = "더미사유" in active_rows.columns

    real_cnt = 0
    funds_dummy_cnt = 0
    crash_dummy_cnt = 0

    for _, row in active_rows.iterrows():
        is_dum = _to_bool_safe(row.get("더미여부", False)) if has_dummy_col else False
        if not is_dum:
            real_cnt += 1
        else:
            d_reason = _clean_dummy_reason(row.get("더미사유", "")) if has_reason_col else ""
            if d_reason.startswith("급락더미"):
                crash_dummy_cnt += 1
            else:
                funds_dummy_cnt += 1

    return {
        "total_cnt": total_cnt,
        "real_cnt": real_cnt,
        "dummy_cnt": funds_dummy_cnt + crash_dummy_cnt,
        "funds_dummy_cnt": funds_dummy_cnt,
        "crash_dummy_cnt": crash_dummy_cnt,
        "brake_cnt": real_cnt + funds_dummy_cnt,
    }


def 가능다음차수(stock_data):
    """
    빈 차수 없이 1~N차 앞당김 + 맨 뒤 차수 추가 방식(LONG 전용):
    - 브레이크 카운트(실매수 + 잔고부족 더미, 급락 더미 제외)가 MAX_ACTIVE_ROUNDS 미만이면
      전체 미매도 차수 + 1(total_cnt + 1)을 반환하여 차수 번호 중복을 방지합니다.
    """
    if stock_data is None or stock_data.empty:
        return 1
    if "포지션" in stock_data.columns:
        stock_data = stock_data[stock_data["포지션"].apply(_norm_position_side) == "LONG"]
    if stock_data.empty:
        return 1
    active_rows = stock_data[stock_data["매도가"].isna()]
    breakdown = count_active_round_breakdown(active_rows)
    if breakdown["brake_cnt"] < MAX_ACTIVE_ROUNDS:
        return breakdown["total_cnt"] + 1
    return None


def count_active_short_round_breakdown(active_short_rows) -> dict:
    """
    미청산 숏(SHORT) 보유 차수를 실숏 / 잔고부족 더미 / 급등 더미로 분류합니다.
    - 전략적 급등 더미(더미여부=True & 더미사유가 '급등더미'로 시작)는 4회 상한(brake_cnt)에서 제외합니다.
    - brake_cnt = real_cnt + funds_dummy_cnt
    """
    if active_short_rows is None or active_short_rows.empty:
        return {
            "total_cnt": 0,
            "real_cnt": 0,
            "dummy_cnt": 0,
            "funds_dummy_cnt": 0,
            "surge_dummy_cnt": 0,
            "brake_cnt": 0,
        }

    total_cnt = len(active_short_rows)
    has_dummy_col = "더미여부" in active_short_rows.columns
    has_reason_col = "더미사유" in active_short_rows.columns

    real_cnt = 0
    funds_dummy_cnt = 0
    surge_dummy_cnt = 0

    for _, row in active_short_rows.iterrows():
        is_dum = _to_bool_safe(row.get("더미여부", False)) if has_dummy_col else False
        if not is_dum:
            real_cnt += 1
        else:
            d_reason = _clean_dummy_reason(row.get("더미사유", "")) if has_reason_col else ""
            if d_reason.startswith("급등더미"):
                surge_dummy_cnt += 1
            else:
                funds_dummy_cnt += 1

    return {
        "total_cnt": total_cnt,
        "real_cnt": real_cnt,
        "dummy_cnt": funds_dummy_cnt + surge_dummy_cnt,
        "funds_dummy_cnt": funds_dummy_cnt,
        "surge_dummy_cnt": surge_dummy_cnt,
        "brake_cnt": real_cnt + funds_dummy_cnt,
    }


def 가능다음숏차수(stock_data, allow_overflow=False):
    """
    숏(SHORT) 포지션 다음 차수 산출:
    - 브레이크 카운트(실숏 + 잔고부족 더미, 전략적 급등 더미 제외) < SHORT_MAX_ACTIVE_ROUNDS(4) 이면 total_cnt + 1 반환
    - 급등 더미가 보유 중이어도 실숏 4회 진입을 잠식하지 않으며, total_cnt + 1로 차수 충돌을 방지합니다.
    """
    if stock_data is None or stock_data.empty:
        return 1
    if "포지션" in stock_data.columns:
        stock_data = stock_data[stock_data["포지션"].apply(_norm_position_side) == "SHORT"]
    else:
        return 1
    if stock_data.empty:
        return 1
    active_rows = stock_data[stock_data["매도가"].isna()]
    breakdown = count_active_short_round_breakdown(active_rows)
    if breakdown["brake_cnt"] < SHORT_MAX_ACTIVE_ROUNDS or allow_overflow:
        return breakdown["total_cnt"] + 1
    return None


def _norm_pct_ratio(val) -> float:
    try:
        v = float(val or 0.0)
    except Exception:
        return 0.0
    if v <= 0:
        return 0.0
    return (v / 100.0) if v >= 1.0 else v


def extract_prev_close_safe(ohlcv, now_et=None):
    """
    OHLCV에서 당일 진행 봉(iloc[-1])과 직전 확정 거래일 종가(iloc[-2])를 안전하게 구분하여 전일 종가를 반환합니다.
    """
    try:
        if ohlcv is None or not isinstance(ohlcv, pd.DataFrame) or len(ohlcv) == 0 or "close" not in ohlcv.columns:
            return None
        last_bar_date = None
        try:
            raw_idx = ohlcv.index[-1]
            if isinstance(raw_idx, pd.Timestamp):
                last_bar_date = raw_idx.date()
            else:
                s_idx = str(raw_idx).strip()[:10]
                if len(s_idx) == 10 and s_idx[4] == "-" and s_idx[7] == "-":
                    last_bar_date = datetime.strptime(s_idx, "%Y-%m-%d").date()
        except Exception:
            last_bar_date = None

        if now_et is None:
            now_et = datetime.now(US_EASTERN)
        today_et = now_et.date() if isinstance(now_et, datetime) else now_et

        # 평일 장중인데 마지막 봉 날짜가 오늘(ET)보다 이전이면 아직 당일 봉이 생성되기 전이므로 iloc[-1]이 전일 종가
        if last_bar_date is not None and today_et.weekday() < 5 and last_bar_date < today_et:
            cand = ohlcv["close"].iloc[-1]
        elif len(ohlcv) >= 2:
            cand = ohlcv["close"].iloc[-2]
        else:
            return None

        if not _값이_비정상(cand):
            return float(cand)
    except Exception as e:
        print(f"[전일 종가 추출 경고] {e}")
    return None


def evaluate_crash_trigger(open_price, current_price, prev_close=None):
    """
    당일 시가 대비 급락률(CRASH_OPEN_DROP_PCT) OR 전일 종가 대비 급락률(CRASH_PREV_CLOSE_DROP_PCT)을 즉시 판정합니다.
    반환: (is_crash, reason_str, open_drop_pct, prev_drop_pct)
    """
    open_f = float(open_price) if (open_price is not None and not _값이_비정상(open_price)) else 0.0
    curr_f = float(current_price) if (current_price is not None and not _값이_비정상(current_price)) else 0.0
    prev_f = float(prev_close) if (prev_close is not None and not _값이_비정상(prev_close)) else 0.0

    open_drop_ratio = ((open_f - curr_f) / open_f) if open_f > 0 else 0.0
    prev_drop_ratio = ((prev_f - curr_f) / prev_f) if prev_f > 0 else 0.0

    open_thr = _norm_pct_ratio(CRASH_OPEN_DROP_PCT)
    prev_thr = _norm_pct_ratio(CRASH_PREV_CLOSE_DROP_PCT)

    hit_open = (open_thr > 0.0 and open_f > 0.0 and open_drop_ratio >= open_thr)
    hit_prev = (prev_thr > 0.0 and prev_f > 0.0 and prev_drop_ratio >= prev_thr)
    is_crash = bool(hit_open or hit_prev)

    open_drop_pct = open_drop_ratio * 100.0
    prev_drop_pct = (prev_drop_ratio * 100.0) if prev_f > 0 else None

    if hit_open and hit_prev:
        reason_str = (
            f"당일 시가대비 -{open_drop_pct:.2f}%(기준 -{open_thr*100:.1f}%) & "
            f"전일종가({prev_f:.2f})대비 -{prev_drop_pct:.2f}%(기준 -{prev_thr*100:.1f}%) 급락"
        )
    elif hit_open:
        reason_str = f"당일 시가대비 -{open_drop_pct:.2f}% 급락 (기준 -{open_thr*100:.1f}%)"
    elif hit_prev:
        reason_str = f"전일종가({prev_f:.2f}) 대비 -{prev_drop_pct:.2f}% 급락 (기준 -{prev_thr*100:.1f}%)"
    else:
        prev_part = f", 전일비 {-prev_drop_pct:+.2f}%" if prev_drop_pct is not None else ""
        reason_str = f"급락 기준 미달 (시가대비 {-open_drop_pct:+.2f}%{prev_part})"

    return is_crash, reason_str, open_drop_pct, prev_drop_pct


def evaluate_buy_condition(
    open_price,
    current_price,
    prev_close=None,
    open_drop_pct=BUY_DROP_PCT,
    prev_close_drop_pct=BUY_PREV_CLOSE_DROP_PCT,
    direction_filter=BUY_DAILY_DIRECTION_FILTER,
) -> dict:
    """
    V3 전략(StrategyALong.check_entry_signal)과 동일한 1차 매수 조건 판정기:
    1) (direction_filter=True & prev_close 유효 시 필수) 전일 종가 대비 하락(현재가 < 전일 종가)
    2) OR 조건:
       - 조건 ①: 당일 음봉 <= -open_drop_pct (현재가 <= 시가 × (1 - open_drop_pct))
       - 조건 ②: 전일 종가 대비 <= -prev_close_drop_pct (현재가 <= 전일 종가 × (1 - prev_close_drop_pct))
    """
    open_f = float(open_price) if (open_price is not None and not _값이_비정상(open_price)) else 0.0
    curr_f = float(current_price) if (current_price is not None and not _값이_비정상(current_price)) else 0.0
    prev_f = float(prev_close) if (prev_close is not None and not _값이_비정상(prev_close)) else 0.0

    open_thr = _norm_pct_ratio(open_drop_pct)
    prev_thr = _norm_pct_ratio(prev_close_drop_pct)

    open_target = (open_f * (1.0 - open_thr)) if (open_f > 0.0 and open_thr > 0.0) else (open_f if open_f > 0.0 else None)
    prev_close_target = (prev_f * (1.0 - prev_thr)) if (prev_f > 0.0 and prev_thr > 0.0) else None

    open_change_pct = (((curr_f - open_f) / open_f) * 100.0) if (open_f > 0.0 and curr_f > 0.0) else 0.0
    daily_change_pct = (((curr_f - prev_f) / prev_f) * 100.0) if (prev_f > 0.0 and curr_f > 0.0) else None

    hit_open = bool(open_f > 0.0 and curr_f > 0.0 and curr_f <= open_f * (1.0 - open_thr))
    hit_prev_close = bool(prev_f > 0.0 and curr_f > 0.0 and prev_thr > 0.0 and curr_f <= prev_f * (1.0 - prev_thr))

    blocked_by_direction = bool(direction_filter and prev_f > 0.0 and curr_f >= prev_f)

    if blocked_by_direction:
        is_met = False
    else:
        is_met = bool(hit_open or hit_prev_close)

    formula_parts = [f"현재가 ≤ 시가×{(1.0 - open_thr):.3f}"]
    if prev_thr > 0.0:
        formula_parts.append(f"전일종가×{(1.0 - prev_thr):.3f}")
    or_expr = " OR ".join(formula_parts)
    if direction_filter and prev_f > 0.0:
        condition_formula = f"전일비 < 0% & ({or_expr})"
    else:
        condition_formula = or_expr

    if blocked_by_direction:
        ignored_note = f", 당일음봉 {open_change_pct:+.2f}% 무시" if hit_open else ""
        reason_summary = f"전일비 상승/보합으로 매수 차단(전일비 {daily_change_pct:+.2f}% >= 0.0%{ignored_note})"
    elif is_met:
        if hit_open and hit_prev_close:
            reason_summary = (
                f"당일 음봉({open_change_pct:+.2f}% ≤ -{open_thr*100:.1f}%) & "
                f"전일비 급락({daily_change_pct:+.2f}% ≤ -{prev_thr*100:.1f}%) 동시 충족"
            )
        elif hit_open:
            daily_note = f", 전일비 {daily_change_pct:+.2f}%" if daily_change_pct is not None else ""
            reason_summary = f"당일 음봉 충족({open_change_pct:+.2f}% ≤ -{open_thr*100:.1f}%{daily_note})"
        else:
            reason_summary = f"전일비 하락 충족({daily_change_pct:+.2f}% ≤ -{prev_thr*100:.1f}%, 시가대비 {open_change_pct:+.2f}%)"
    else:
        if daily_change_pct is not None and prev_thr > 0.0:
            reason_summary = (
                f"당일 음봉 미달({open_change_pct:+.2f}% > -{open_thr*100:.1f}%) & "
                f"전일비 하락 미달({daily_change_pct:+.2f}% > -{prev_thr*100:.1f}%)"
            )
        else:
            reason_summary = f"당일 음봉 미달({open_change_pct:+.2f}% > -{open_thr*100:.1f}%)"

    return {
        "is_met": is_met,
        "blocked_by_direction": blocked_by_direction,
        "hit_open": hit_open,
        "hit_prev_close": hit_prev_close,
        "open_target": open_target,
        "prev_close_target": prev_close_target,
        "open_change_pct": open_change_pct,
        "daily_change_pct": daily_change_pct,
        "condition_formula": condition_formula,
        "reason_summary": reason_summary,
    }


def evaluate_short_surge_trigger(open_price, current_price, prev_close=None):
    """
    당일 시가 대비 급등률(SHORT_SURGE_OPEN_RISE_PCT) OR 전일 종가 대비 급등률(SHORT_SURGE_PREV_CLOSE_RISE_PCT)을 판정합니다.
    반환: (is_surge, reason_str, open_rise_pct, prev_rise_pct)
    """
    open_f = float(open_price) if (open_price is not None and not _값이_비정상(open_price)) else 0.0
    curr_f = float(current_price) if (current_price is not None and not _값이_비정상(current_price)) else 0.0
    prev_f = float(prev_close) if (prev_close is not None and not _값이_비정상(prev_close)) else 0.0

    open_rise_ratio = ((curr_f - open_f) / open_f) if open_f > 0 else 0.0
    prev_rise_ratio = ((curr_f - prev_f) / prev_f) if prev_f > 0 else 0.0

    open_thr = _norm_pct_ratio(SHORT_SURGE_OPEN_RISE_PCT)
    prev_thr = _norm_pct_ratio(SHORT_SURGE_PREV_CLOSE_RISE_PCT)

    hit_open = (open_thr > 0.0 and open_f > 0.0 and open_rise_ratio >= open_thr)
    hit_prev = (prev_thr > 0.0 and prev_f > 0.0 and prev_rise_ratio >= prev_thr)
    is_surge = bool(hit_open or hit_prev)

    open_rise_pct = open_rise_ratio * 100.0
    prev_rise_pct = (prev_rise_ratio * 100.0) if prev_f > 0 else None

    if hit_open and hit_prev:
        reason_str = (
            f"당일 시가대비 +{open_rise_pct:.2f}%(기준 +{open_thr*100:.1f}%) & "
            f"전일종가({prev_f:.2f})대비 +{prev_rise_pct:.2f}%(기준 +{prev_thr*100:.1f}%) 급등"
        )
    elif hit_open:
        reason_str = f"당일 시가대비 +{open_rise_pct:.2f}% 급등 (기준 +{open_thr*100:.1f}%)"
    elif hit_prev:
        reason_str = f"전일종가({prev_f:.2f}) 대비 +{prev_rise_pct:.2f}% 급등 (기준 +{prev_thr*100:.1f}%)"
    else:
        prev_part = f", 전일비 {prev_rise_pct:+.2f}%" if prev_rise_pct is not None else ""
        reason_str = f"급등 기준 미달 (시가대비 {open_rise_pct:+.2f}%{prev_part})"

    return is_surge, reason_str, open_rise_pct, prev_rise_pct


def evaluate_short_entry_condition(
    open_price,
    current_price,
    prev_close=None,
    open_rise_pct=None,
    prev_close_rise_pct=None,
    direction_filter=None,
) -> dict:
    """
    오사(Short 진입) 1차 조건 판정기:
    1) (direction_filter=True & prev_close 유효 시 필수) 전일 종가 대비 상승(현재가 > 전일 종가)
    2) OR 조건:
       - 조건 ①: 당일 양봉 >= +open_rise_pct (현재가 >= 시가 × (1 + open_rise_pct))
       - 조건 ②: 전일 종가 대비 >= +prev_close_rise_pct (현재가 >= 전일 종가 × (1 + prev_close_rise_pct))
    """
    o_pct = SHORT_BUY_RISE_PCT if open_rise_pct is None else open_rise_pct
    p_pct = SHORT_PREV_CLOSE_RISE_PCT if prev_close_rise_pct is None else prev_close_rise_pct
    d_filt = SHORT_DAILY_DIRECTION_FILTER if direction_filter is None else direction_filter

    open_f = float(open_price) if (open_price is not None and not _값이_비정상(open_price)) else 0.0
    curr_f = float(current_price) if (current_price is not None and not _값이_비정상(current_price)) else 0.0
    prev_f = float(prev_close) if (prev_close is not None and not _값이_비정상(prev_close)) else 0.0

    open_thr = _norm_pct_ratio(o_pct)
    prev_thr = _norm_pct_ratio(p_pct)

    open_target = (open_f * (1.0 + open_thr)) if (open_f > 0.0 and open_thr > 0.0) else (open_f if open_f > 0.0 else None)
    prev_close_target = (prev_f * (1.0 + prev_thr)) if (prev_f > 0.0 and prev_thr > 0.0) else None

    open_change_pct = (((curr_f - open_f) / open_f) * 100.0) if (open_f > 0.0 and curr_f > 0.0) else 0.0
    daily_change_pct = (((curr_f - prev_f) / prev_f) * 100.0) if (prev_f > 0.0 and curr_f > 0.0) else None

    hit_open = bool(open_f > 0.0 and curr_f > 0.0 and curr_f >= open_f * (1.0 + open_thr))
    hit_prev_close = bool(prev_f > 0.0 and curr_f > 0.0 and prev_thr > 0.0 and curr_f >= prev_f * (1.0 + prev_thr))

    blocked_by_direction = bool(d_filt and prev_f > 0.0 and curr_f <= prev_f)
    is_met = False if blocked_by_direction else bool(hit_open or hit_prev_close)

    formula_parts = [f"현재가 ≥ 시가×{(1.0 + open_thr):.3f}"]
    if prev_thr > 0.0:
        formula_parts.append(f"전일종가×{(1.0 + prev_thr):.3f}")
    or_expr = " OR ".join(formula_parts)
    condition_formula = f"전일비 > 0% & ({or_expr})" if (d_filt and prev_f > 0.0) else or_expr

    if blocked_by_direction:
        ignored_note = f", 당일양봉 {open_change_pct:+.2f}% 무시" if hit_open else ""
        reason_summary = f"전일비 하락/보합으로 숏 진입 차단(전일비 {daily_change_pct:+.2f}% <= 0.0%{ignored_note})"
    elif is_met:
        if hit_open and hit_prev_close:
            reason_summary = (
                f"당일 양봉({open_change_pct:+.2f}% ≥ +{open_thr*100:.1f}%) & "
                f"전일비 급등({daily_change_pct:+.2f}% ≥ +{prev_thr*100:.1f}%) 동시 충족"
            )
        elif hit_open:
            daily_note = f", 전일비 {daily_change_pct:+.2f}%" if daily_change_pct is not None else ""
            reason_summary = f"당일 양봉 충족({open_change_pct:+.2f}% ≥ +{open_thr*100:.1f}%{daily_note})"
        else:
            reason_summary = f"전일비 상승 충족({daily_change_pct:+.2f}% ≥ +{prev_thr*100:.1f}%, 시가대비 {open_change_pct:+.2f}%)"
    else:
        if daily_change_pct is not None and prev_thr > 0.0:
            reason_summary = (
                f"당일 양봉 미달({open_change_pct:+.2f}% < +{open_thr*100:.1f}%) & "
                f"전일비 상승 미달({daily_change_pct:+.2f}% < +{prev_thr*100:.1f}%)"
            )
        else:
            reason_summary = f"당일 양봉 미달({open_change_pct:+.2f}% < +{open_thr*100:.1f}%)"

    return {
        "is_met": is_met,
        "blocked_by_direction": blocked_by_direction,
        "hit_open": hit_open,
        "hit_prev_close": hit_prev_close,
        "open_target": open_target,
        "prev_close_target": prev_close_target,
        "open_change_pct": open_change_pct,
        "daily_change_pct": daily_change_pct,
        "condition_formula": condition_formula,
        "reason_summary": reason_summary,
    }


def get_short_target_profile(held_days):
    """
    숏(오사떨팔) 보유 경과일(held_days)에 따른 목표 수익률 및 청산 단계 프로필을 반환합니다.
    반환: (target_pct, allow_stage2, is_timecut, phase_label)
    """
    d = max(0, int(held_days))
    max_days = max(int(SHORT_STEPDOWN_BREAKEVEN_START_DAYS), int(SHORT_MAX_HOLD_DAYS))
    if d < int(SHORT_STEPDOWN_BREAKEVEN_START_DAYS):
        return float(SHORT_SELL_PROFIT_PCT), True, False, f"정상(-{SHORT_SELL_PROFIT_PCT*100:.1f}%)"
    if int(SHORT_MAX_HOLD_DAYS) > 0 and d >= max_days:
        return float(SHORT_STEPDOWN_BREAKEVEN_PCT), False, True, f"타임컷({max_days}일)"
    return float(SHORT_STEPDOWN_BREAKEVEN_PCT), False, False, f"본전구간(-{SHORT_STEPDOWN_BREAKEVEN_PCT*100:.1f}%)"


def _has_long_rescue_or_underwater(long_rounds_map, current_price=0.0) -> bool:
    """실매수 롱 중 구제 모드(41일+) 또는 -12% 이하 깊은 물림 차수가 1개 이상 존재하는지 확인합니다."""
    drop_thr = max(0.0, float(SHORT_SWITCH_UNDERWATER_DROP_PCT or 0.0))
    curr_f = float(current_price or 0.0)
    for rv in (long_rounds_map or {}).values():
        if bool(rv.get("is_dummy", False)):
            continue
        if float(rv.get("quantity", 0.0) or 0.0) <= 0.0:
            continue
        if bool(rv.get("rescue_mode", False)):
            return True
        b_p = float(rv.get("buy_price", 0.0) or 0.0)
        if curr_f > 0.0 and b_p > 0.0 and drop_thr > 0.0 and curr_f <= b_p * (1.0 - drop_thr):
            return True
    return False


def _count_long_underwater_and_rescue(long_rounds_map, current_price=0.0):
    """실매수 롱 차수 중 깊은 물림(-12% 이하) 개수와 구제 모드(41일+) 존재 여부를 반환합니다."""
    drop_thr = max(0.0, float(SHORT_SWITCH_UNDERWATER_DROP_PCT or 0.0))
    curr_f = float(current_price or 0.0)
    underwater_cnt = 0
    has_rescue = False
    for rv in (long_rounds_map or {}).values():
        if bool(rv.get("is_dummy", False)):
            continue
        if float(rv.get("quantity", 0.0) or 0.0) <= 0.0:
            continue
        if bool(rv.get("rescue_mode", False)):
            has_rescue = True
        b_p = float(rv.get("buy_price", 0.0) or 0.0)
        if curr_f > 0.0 and b_p > 0.0 and drop_thr > 0.0 and curr_f <= b_p * (1.0 - drop_thr):
            underwater_cnt += 1
    return underwater_cnt, has_rescue


def evaluate_and_update_short_switch(stock_code, long_brake_cnt, underwater_cnt, has_rescue_waiting):
    """
    오사떨팔 가동 범위(7~13차) 및 히스테리시스 스위치 상태를 평가·저장합니다.
    반환: (can_enter_short_window, switch_active, is_over_max_cap, reason_str)
    """
    state = load_round_state()
    stock_dict = state.setdefault(stock_code, {})
    cur_active = bool(stock_dict.get("short_switch_active", False))

    max_cap = int(SHORT_SWITCH_MAX_LONG_ROUNDS or 0)
    is_over_max_cap = bool(max_cap > 0 and int(long_brake_cnt) > max_cap)

    on_rounds = int(SHORT_SWITCH_ON_LONG_ROUNDS or 0)
    off_rounds = int(SHORT_SWITCH_OFF_LONG_ROUNDS or 0)
    uw_thr = int(SHORT_SWITCH_ON_UNDERWATER_ROUNDS or 0)

    cond_rounds_on = bool(on_rounds > 0 and int(long_brake_cnt) >= on_rounds)
    cond_uw_on = bool(uw_thr > 0 and int(underwater_cnt) >= uw_thr)
    cond_rescue_on = bool(SHORT_SWITCH_ON_RESCUE_WAITING and has_rescue_waiting)

    new_active = cur_active
    reason_str = ""

    if is_over_max_cap:
        reason_str = (
            f"롱 보유 차수 상한 구간 도달(브레이크 {long_brake_cnt}차 > 최대 가동 {max_cap}차 "
            f"→ 극단 바닥 V자 반등 방어 및 롱 매수 재원 보호를 위해 신규 숏 차단)"
        )
    elif not cur_active:
        triggers = []
        if cond_rounds_on:
            triggers.append(f"롱 브레이크 {long_brake_cnt}차 ≥ {on_rounds}차")
        if cond_uw_on:
            triggers.append(f"깊은 물림 {underwater_cnt}개 ≥ {uw_thr}개")
        if cond_rescue_on:
            triggers.append("구제모드 롱 대기 존재")
        if triggers:
            new_active = True
            reason_str = "스위치 ON (" + " & ".join(triggers) + ")"
        else:
            reason_str = f"스위치 OFF 유지 (롱 브레이크 {long_brake_cnt}/{on_rounds}차, 물림 {underwater_cnt}개, 구제대기 {'있음' if has_rescue_waiting else '없음'})"
    else:
        uw_cleared = (uw_thr <= 0) or (int(underwater_cnt) == 0)
        rescue_cleared = (not SHORT_SWITCH_ON_RESCUE_WAITING) or (not has_rescue_waiting)
        if int(long_brake_cnt) <= off_rounds and uw_cleared and rescue_cleared:
            new_active = False
            reason_str = f"스위치 OFF 전환 (롱 브레이크 {long_brake_cnt}차 ≤ {off_rounds}차 & 물림·구제 해소)"
        else:
            reason_str = f"스위치 ON 유지 (롱 브레이크 {long_brake_cnt}차, 물림 {underwater_cnt}개, 구제대기 {'있음' if has_rescue_waiting else '없음'})"

    stock_dict["short_switch_active"] = bool(new_active)
    stock_dict["short_switch_max_cap_blocked"] = bool(is_over_max_cap)
    stock_dict["short_switch_reason"] = reason_str
    stock_dict["short_switch_updated_at"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
    save_round_state(state)

    can_enter_short_window = bool(new_active and (not is_over_max_cap))
    return can_enter_short_window, new_active, is_over_max_cap, reason_str


# =========================
def _has_rescue_waiting(rounds_map, exclude_rounds=None):
    """구제 대기 상태(rescue_mode=True, stage=1, 잔여수량>0, 실매수 한정)인 차수가 존재하는지 확인합니다."""
    excl = set()
    for er in (exclude_rounds or ()):
        try:
            excl.add(int(er))
        except Exception:
            excl.add(er)
    for rk, rv in (rounds_map or {}).items():
        try:
            rn = int(rk)
        except Exception:
            rn = rk
        if rn in excl:
            continue
        if bool(rv.get("is_dummy", False)):
            continue
        if bool(rv.get("rescue_mode", False)) and int(rv.get("stage", 1)) == 1:
            if float(rv.get("quantity", 0.0) or 0.0) > 0:
                return True
    return False


def execute_offset_rescue(exchange, symbol, stock_code, df, current_price, current_invest_money):
    """
    D 전략(트랙 B): 구제 적립금(offset_pool_usdt)을 사용하여
    구제 대기(rescue_mode=True, stage=1) 차수를 오래된 순(동률 시 고가 순)으로
    최소 주문금액(MIN_OFFSET_ORDER_USDT) 및 잔여 더스트(MIN_REMAINING_DUST_USDT)를 지켜가며
    부분 또는 전량 상계 청산합니다.
    """
    if not ENABLE_OFFSET_RESCUE or df is None or df.empty:
        return []

    try:
        market = exchange.market(symbol)
        min_amt = market.get("limits", {}).get("amount", {}).get("min")
        min_amt_f = float(min_amt) if min_amt is not None else 0.0
        min_cost = market.get("limits", {}).get("cost", {}).get("min")
        min_cost_f = max(5.0, float(min_cost)) if min_cost is not None else 5.0
    except Exception:
        min_amt_f = 0.0
        min_cost_f = 5.0

    min_order_usdt = max(min_cost_f, float(MIN_OFFSET_ORDER_USDT))
    min_dust_usdt = max(min_cost_f, float(MIN_REMAINING_DUST_USDT))
    offset_events = []

    for _ in range(20):
        pool_usdt = get_offset_pool(stock_code)
        if pool_usdt <= 0.01:
            break

        state = sync_round_state_from_excel(df, stock_code)
        rounds_dict = state.get(stock_code, {}).get("rounds", {})
        stock_data = df[(df["종목"] == stock_code) & (df["포지션"].apply(_norm_position_side) == "LONG")]
        active_rows = stock_data[stock_data["매도가"].isna()]
        if active_rows.empty:
            break

        candidates = []
        for idx, row in active_rows.iterrows():
            r_num = int(row["차수"])
            r_key = str(r_num)
            r_info = rounds_dict.get(r_key, {})
            if _to_bool_safe(row.get("더미여부", False)) or bool(r_info.get("is_dummy", False)):
                continue
            if not bool(r_info.get("rescue_mode", False)):
                continue
            if int(r_info.get("stage", 1)) != 1:
                continue
            rem_qty = float(r_info.get("quantity", row["수량"]) or 0.0)
            if rem_qty <= 0:
                continue
            try:
                b_date = (
                    row["날짜"].date()
                    if isinstance(row["날짜"], pd.Timestamp)
                    else datetime.strptime(str(row["날짜"])[:10], "%Y-%m-%d").date()
                )
            except Exception:
                b_date = datetime.now(KST).date()
            b_price = float(row["매수가"])
            candidates.append((b_date, -b_price, idx, r_num, b_price, rem_qty, r_info))

        if not candidates:
            break

        # 집중 소각 원칙: 매수일 가장 오래된 순 -> 매수가 가장 높은 최상단 차수 우선
        candidates.sort(key=lambda x: (x[0], x[1]))
        b_date, _, idx, r_num, buy_price_f, rem_qty, r_info = candidates[0]

        loss_per_share = buy_price_f - (float(current_price) * (1.0 - SELL_FEE_RATE))
        if loss_per_share <= 0:
            sell_qty = safe_amount_to_precision(exchange, symbol, rem_qty)
            if sell_qty <= 0 or (min_amt_f > 0 and sell_qty < min_amt_f) or (sell_qty * float(current_price) < min_cost_f):
                print(f"[구제 상계 대기] {stock_code} {r_num}차 최소 주문수량/금액 미달 (수량={sell_qty})")
                break
            is_full_close = True
        else:
            raw_offset_qty = pool_usdt / loss_per_share
            if raw_offset_qty >= rem_qty - 1e-8:
                sell_qty = safe_amount_to_precision(exchange, symbol, rem_qty)
                if sell_qty <= 0 or (min_amt_f > 0 and sell_qty < min_amt_f) or (sell_qty * float(current_price) < min_cost_f):
                    print(f"[구제 전량 상계 불가] {stock_code} {r_num}차 최소주문 조건 미달 (수량={sell_qty}, 금액={sell_qty * float(current_price):.2f})")
                    break
                is_full_close = True
            else:
                part_qty = safe_amount_to_precision(exchange, symbol, raw_offset_qty)
                if part_qty * loss_per_share > pool_usdt + 1e-6 and part_qty > 0:
                    fit_ratio = (pool_usdt / (part_qty * loss_per_share)) * 0.995
                    part_qty = safe_amount_to_precision(exchange, symbol, part_qty * fit_ratio)

                after_rem = round(max(0.0, rem_qty - part_qty), 8)
                if after_rem > 0 and (
                    after_rem * float(current_price) < min_dust_usdt
                    or (min_amt_f > 0 and after_rem < min_amt_f)
                ):
                    safe_target_rem = max(
                        min_dust_usdt / float(current_price) if float(current_price) > 0 else 0.0,
                        min_amt_f,
                    )
                    max_safe_part = max(0.0, rem_qty - safe_target_rem)
                    part_qty = safe_amount_to_precision(exchange, symbol, max_safe_part)
                    if part_qty > 0 and (rem_qty - part_qty) * float(current_price) < min_dust_usdt - 1e-6:
                        part_qty = safe_amount_to_precision(exchange, symbol, max_safe_part * 0.98)

                if (
                    part_qty <= 0
                    or (min_amt_f > 0 and part_qty < min_amt_f)
                    or (part_qty * float(current_price) < min_order_usdt)
                ):
                    print(
                        f"[구제 상계 대기] {stock_code} {r_num}차 적립금=${pool_usdt:.2f} -> "
                        f"가능상계={part_qty}주(약 ${part_qty * float(current_price):.2f} < 최소 ${min_order_usdt:.2f})"
                    )
                    break

                sell_qty = part_qty
                is_full_close = False

        order, order_price = place_close_long(exchange, symbol, sell_qty)
        print(f"[구제 상계 매도주문 ({r_num}차, {'전량' if is_full_close else '부분'})]", order)

        fallback_sell = float(order_price) if order_price is not None else float(current_price)
        order_id = order.get("id") if isinstance(order, dict) else None
        if order_id:
            filled_ok, _ = wait_order_filled(exchange, order_id, symbol)
            if not filled_ok and USE_LIMIT_ORDER:
                cancel_order_safe(exchange, order_id, symbol)
                telegram_alert.SendMessage(f"⚠️ 떨사오팔(Bitget) {stock_code} {r_num}차 구제 상계 지정가 미체결 → 취소")
                break

        real_price, real_qty, _ = 체결가_조회(exchange, symbol, order, fallback_sell, sell_qty)
        real_price_f = float(real_price)
        real_qty_f = float(real_qty)

        actual_loss = max(0.0, (buy_price_f - real_price_f * (1.0 - SELL_FEE_RATE)) * real_qty_f)
        used_pool, remain_pool = consume_offset_pool(stock_code, actual_loss)

        raw_left = max(0.0, rem_qty - real_qty_f)
        if raw_left <= 1e-8:
            new_rem_qty = 0.0
        else:
            new_rem_qty = safe_amount_to_precision(exchange, symbol, raw_left)
        if new_rem_qty <= 0 or (min_amt_f > 0 and new_rem_qty < min_amt_f):
            is_full_close = True
            new_rem_qty = 0.0

        prev_off_qty = float(r_info.get("offset_sold_qty", 0.0) or 0.0)
        prev_off_proceeds = float(r_info.get("offset_sold_proceeds", 0.0) or 0.0)
        prev_off_used = float(r_info.get("offset_used_usdt", 0.0) or 0.0)
        prev_off_cnt = int(r_info.get("offset_count", 0) or 0)

        new_off_qty = round(prev_off_qty + real_qty_f, 8)
        new_off_proceeds = round(prev_off_proceeds + (real_price_f * real_qty_f), 8)
        new_off_used = round(prev_off_used + used_pool, 6)
        new_off_cnt = prev_off_cnt + 1

        init_qty = float(r_info.get("initial_quantity", df.at[idx, "수량"]) or df.at[idx, "수량"])
        part1_qty_done = float(r_info.get("part1_sold_qty", 0.0) or 0.0)
        part1_price_done = r_info.get("part1_sold_price", None)
        part1_proceeds = (
            float(part1_price_done) * part1_qty_done
            if (part1_qty_done > 0 and part1_price_done is not None)
            else 0.0
        )

        fee_usdt = real_price_f * real_qty_f * SELL_FEE_RATE
        this_net = real_price_f * (1.0 - SELL_FEE_RATE)
        this_pnl = (this_net - buy_price_f) * real_qty_f
        this_pct = ((this_net / buy_price_f) - 1.0) * 100.0 if buy_price_f > 0 else 0.0

        if not is_full_close:
            df.at[idx, "구제상계수량"] = new_off_qty
            df.at[idx, "구제상계금액"] = new_off_proceeds

            update_round_stage(
                stock_code,
                r_num,
                stage=1,
                buy_price=buy_price_f,
                quantity=new_rem_qty,
                initial_quantity=init_qty,
                rescue_mode=True,
                deep_loss_seen=bool(r_info.get("deep_loss_seen", False)),
                rescue_stage2=False,
                offset_sold_qty=new_off_qty,
                offset_sold_proceeds=new_off_proceeds,
                offset_used_usdt=new_off_used,
                offset_count=new_off_cnt,
            )

            msg = (
                f"🛟 [구제 부분 상계 청산] {stock_code} {r_num}차 소각 진행\n"
                f"🔹 금회 상계: {real_qty_f}주 @ {real_price_f:.4f} (손실 {this_pct:+.2f}%)\n"
                f"🏦 적립금 보전: ${used_pool:.2f} USDT 차감 (잔여 적립금: ${remain_pool:.2f} USDT)\n"
                f"📊 차수 잔여 수량: {new_rem_qty}주 / 최초 {init_qty}주 (누적 상계 {new_off_qty}주)\n"
                f"📅 매수일: {b_date} | 매수가: {buy_price_f:.2f}"
            )
            telegram_alert.SendMessage(msg)

            sheet_logger.log_trade(
                action="SELL",
                symbol=symbol,
                level=f"{r_num}차(구제부분)",
                price=real_price_f,
                amount=real_qty_f,
                fee=fee_usdt,
                pnl=this_pnl,
                pnl_pct=this_pct,
                event="OFFSET_TRIM_PARTIAL",
                side="LONG",
                close_all=False,
                note=f"구제 적립금 부분 상계 (보전 ${used_pool:.2f}, 잔여 {new_rem_qty}주)",
            )
            offset_events.append((r_num, real_qty_f, real_price_f, False))
            break
        else:
            total_sold_qty = round(part1_qty_done + new_off_qty, 8)
            total_proceeds = part1_proceeds + new_off_proceeds
            avg_sell_price = (total_proceeds / total_sold_qty) if total_sold_qty > 0 else real_price_f
            net_sell = avg_sell_price * (1.0 - SELL_FEE_RATE)
            profit_pct = ((net_sell / buy_price_f) - 1.0) * 100.0 if buy_price_f > 0 else 0.0

            df.at[idx, "구제상계수량"] = new_off_qty
            df.at[idx, "구제상계금액"] = new_off_proceeds
            df.at[idx, "매도가"] = avg_sell_price
            df.at[idx, "매도일"] = datetime.now(KST).strftime("%Y-%m-%d")
            df.at[idx, "매도수량"] = total_sold_qty
            df.at[idx, "수수료율(매도)"] = 0.06
            df.at[idx, "순매도가(수수료반영)"] = net_sell
            df.at[idx, "수익률(%)"] = profit_pct
            df.at[idx, "조정률(수익률/7)(%)"] = 0.0
            df.at[idx, "다음투자금"] = current_invest_money

            remove_round_from_state(stock_code, r_num)
            sync_round_state_from_excel(df, stock_code)

            msg = (
                f"🛟 [구제 전량 상계 완결] {stock_code} {r_num}차 소각 완료!\n"
                f"🔹 최종 상계: {real_qty_f}주 @ {real_price_f:.4f} (합산 평균매도가 {avg_sell_price:.4f})\n"
                f"🏦 적립금 보전: 금회 ${used_pool:.2f} / 누적 ${new_off_used:.2f} USDT (잔여 적립금: ${remain_pool:.2f} USDT)\n"
                f"📊 총 청산 수량: {total_sold_qty}주 ({new_off_cnt}회 상계 완결)\n"
                f"📅 매수일: {b_date} | 매수가: {buy_price_f:.2f} | 합산수익률: {profit_pct:+.2f}%\n"
                f"💡 적립금으로 손실이 상쇄되어 다음 투자금({current_invest_money} USDT)은 감액되지 않았습니다."
            )
            telegram_alert.SendMessage(msg)

            sheet_logger.log_trade(
                action="SELL",
                symbol=symbol,
                level=f"{r_num}차(구제완결)",
                price=real_price_f,
                amount=real_qty_f,
                fee=fee_usdt,
                pnl=this_pnl,
                pnl_pct=this_pct,
                event="OFFSET_TRIM_FULL",
                side="LONG",
                close_all=True,
                note=f"구제 적립금 전량 상계 완결 (보전 ${used_pool:.2f}, 합산수익률 {profit_pct:+.2f}%)",
            )
            offset_events.append((r_num, real_qty_f, real_price_f, True))

    if offset_events:
        매매기록저장(df)

    return offset_events


# =========================
# ✅ 매도 체크 (보유일별 목표하향 + 2단계 추세추종 + D전략 구제상계)
#    데이터=LS / 주문=Bitget 선물
# =========================
def 매도체크(exchange, symbol, stock_code, default_invest_money, ohlcv=None, is_daily_buy_turn=False):
    df = 매매기록불러오기()

    # 상태 파일 동기화 (기존 엑셀 미매도건 자동 복원 및 차수 앞당김)
    state = sync_round_state_from_excel(df, stock_code)
    stock_data = df[(df["종목"] == stock_code) & (df["포지션"].apply(_norm_position_side) == "LONG")]

    # ✅ 매도 감시 현재가는 Bitget 실시간 선물 시세 사용
    # (LS증권은 한국 장외 시간대 전산 리셋 시 전일 종가로 초기화되는 왜곡이 발생하여
    #  24시간 크론탭 기반 매도 감시에서 잘못된 청산을 유발할 수 있음.
    #  Bitget 선물은 24/7 연속 실시간 시세를 제공하므로 장외 시간대에도 안전함.)
    current_price = get_current_futures_price(exchange, symbol)
    today = datetime.now(KST).date()
    sell_orders = []
    partial_sell_events = []

    current_invest_money = 투자금시트_초기화_및_불러오기(stock_code, default_invest_money)
    highest_price_30d = 과거_고점찾기(stock_code, ohlcv)

    # 대시보드 STATE_SYNC 및 2단계(추세추종) 판정을 위해 1h 5MA 지표 조회 (보유 0개여도 조회)
    rounds_dict = state.get(stock_code, {}).get("rounds", {})
    is_ma5_broken, prev_close_4h, ma5_4h = get_trend_ma_status(exchange, symbol)
    is_ma5_emergency, ma5_emergency_cut, ma5_emergency_ratio = evaluate_intrabar_ma_emergency(current_price, ma5_4h)
    if is_ma5_emergency:
        print(
            f"[{TREND_TIMEFRAME} {TREND_MA_PERIOD}MA 실시간 비상탈출 감지] "
            f"현재가={current_price:.4f} < 비상기준선(-{ma5_emergency_ratio*100:.2f}%)={ma5_emergency_cut:.4f} "
            f"(원본 {TREND_MA_PERIOD}MA={ma5_4h:.4f})"
        )

    # 0) 미매도 차수별 deep_loss_seen / rescue_mode 선행 동기화
    for _, pre_row in stock_data.iterrows():
        if pd.notna(pre_row.get("매도가", None)):
            continue
        try:
            pre_buy_date = (
                pre_row["날짜"].date()
                if isinstance(pre_row["날짜"], pd.Timestamp)
                else datetime.strptime(str(pre_row["날짜"])[:10], "%Y-%m-%d").date()
            )
        except Exception:
            continue
        pre_buy_price = float(pre_row["매수가"])
        pre_r_num = int(pre_row["차수"])
        pre_r_key = str(pre_r_num)
        pre_r_info = rounds_dict.get(pre_r_key, {})
        pre_stage = int(pre_r_info.get("stage", 1))
        pre_held_days = (today - pre_buy_date).days
        pre_max_hold = MAX_HOLD_DAYS_HIGH_DROP if bool(pre_row["고점대비하락조건"]) else MAX_HOLD_DAYS_NORMAL

        cur_deep = bool(pre_r_info.get("deep_loss_seen", False))
        cur_rescue = bool(pre_r_info.get("rescue_mode", False))
        pre_is_dummy = _to_bool_safe(pre_row.get("더미여부", False)) or bool(pre_r_info.get("is_dummy", False))
        new_deep = cur_deep or (pre_buy_price > 0 and current_price <= pre_buy_price * (1.0 + RESCUE_REBOUND_TRIGGER_PCT))
        new_rescue = cur_rescue or ((not ENABLE_HARD_TIMECUT) and pre_stage == 1 and pre_held_days > pre_max_hold)

        if new_deep != cur_deep or new_rescue != cur_rescue:
            rounds_dict[pre_r_key] = update_round_stage(
                stock_code,
                pre_r_num,
                stage=pre_stage,
                deep_loss_seen=new_deep,
                rescue_mode=new_rescue,
                is_dummy=pre_is_dummy,
            )

    for index, row in stock_data.iterrows():
        if pd.notna(row.get("매도가", None)):
            continue

        try:
            if isinstance(row["날짜"], pd.Timestamp):
                buy_date = row["날짜"].date()
            else:
                buy_date = datetime.strptime(str(row["날짜"])[:10], "%Y-%m-%d").date()
        except ValueError:
            print(f"날짜 형식 오류: {row['날짜']}")
            continue

        buy_price = float(row["매수가"])
        excel_quantity = float(row["수량"])
        round_number = int(row["차수"])
        target_price = buy_price * (1.0 + SELL_PROFIT_PCT)
        max_hold_days = MAX_HOLD_DAYS_HIGH_DROP if row["고점대비하락조건"] else MAX_HOLD_DAYS_NORMAL
        held_days = (today - buy_date).days

        r_key = str(round_number)
        r_info = rounds_dict.get(r_key, {})
        is_dummy = _to_bool_safe(row.get("더미여부", False)) or bool(r_info.get("is_dummy", False))
        dummy_reason = _clean_dummy_reason(row.get("더미사유", "")) or _clean_dummy_reason(r_info.get("dummy_reason", ""))
        is_crash_dummy = bool(is_dummy and _is_crash_dummy_reason(dummy_reason))
        skip_stage2_for_crash = bool(CRASH_DUMMY_SKIP_STAGE2 and is_crash_dummy)
        current_stage = int(r_info.get("stage", 1))
        preservation_line = float(r_info.get("preservation_line", target_price))
        initial_quantity = float(r_info.get("initial_quantity", excel_quantity) or excel_quantity)
        part1_sold_qty = float(r_info.get("part1_sold_qty", 0.0) or 0.0)
        offset_sold_qty = 0.0 if is_dummy else float(r_info.get("offset_sold_qty", 0.0) or 0.0)
        if part1_sold_qty > 0 or offset_sold_qty > 0:
            calc_rem = max(0.0, initial_quantity - part1_sold_qty - offset_sold_qty)
            quantity = float(r_info.get("quantity", calc_rem) or calc_rem)
        else:
            quantity = excel_quantity
        if quantity <= 0:
            continue

        deep_loss_seen = bool(r_info.get("deep_loss_seen", False))
        rescue_stage2 = bool(r_info.get("rescue_stage2", False))
        dummy_tag = "[더미] " if is_dummy else ""

        # 1) 강제 타임컷 체크 (ENABLE_HARD_TIMECUT=True 일 때만 동작; False 면 구제 모드로 전환)
        if ENABLE_HARD_TIMECUT and is_daily_buy_turn and held_days >= max_hold_days:
            print(f"{stock_code} {round_number}차 {dummy_tag}떨사오팔 강제 매도 - {max_hold_days}일 경과")
            sell_orders.append((index, quantity, current_price * 0.98, f"보유기간 경과({max_hold_days}일)", buy_price, buy_date, round_number, "HARD_TIMECUT", is_dummy))

            msg = (
                f"{'👻⚠️ [더미] ' if is_dummy else '⚠️ '}떨사오팔 일반 전략 {stock_code} {round_number}차{'(더미)' if is_dummy else ''} 강제 매도 알림\n"
                f"🔹 사유: 보유기간 경과({max_hold_days}일)\n"
                f"📅 매수일: {buy_date} | 오늘: {today}\n"
                f"📊 매도 대상 수량: {quantity}주\n"
            )
            telegram_alert.SendMessage(msg)
            continue

        # 2) 1단계: 보유일별 동적 목표가 / 구제 반등 추세추종 감시 (일일 매수 점검 전 하루 1번만 확인)
        if current_stage == 1:
            if is_daily_buy_turn:
                target_pct, allow_stage2, is_rescue_phase, phase_label = get_round_target_profile(held_days, max_hold_days)

                # [구간 3] 41일차 이상 구제 모드 (트랙 A: 방식 ② 반등 추세추종)
                if is_rescue_phase and not ENABLE_HARD_TIMECUT:
                    be_price = buy_price * (1.0 + STEPDOWN_BREAKEVEN_PCT)
                    if deep_loss_seen:
                        rebound_price = buy_price * (1.0 + RESCUE_REBOUND_TRIGGER_PCT)
                        if current_price >= rebound_price:
                            if skip_stage2_for_crash or is_ma5_broken or is_ma5_emergency:
                                if skip_stage2_for_crash:
                                    reason_str = f"급락더미 구제 반등선({RESCUE_REBOUND_TRIGGER_PCT*100:+.1f}%) 도달 (2단계 트레일링 생략 즉시 전량 청산)"
                                elif is_ma5_broken:
                                    reason_str = (
                                        f"구제 반등선({RESCUE_REBOUND_TRIGGER_PCT*100:+.1f}%) 도달 + "
                                        f"{TREND_TIMEFRAME} {TREND_MA_PERIOD}MA 하회 전량 청산(완성봉 {prev_close_4h:.2f} < {TREND_MA_PERIOD}MA {ma5_4h:.2f})"
                                    )
                                else:
                                    reason_str = (
                                        f"구제 반등선({RESCUE_REBOUND_TRIGGER_PCT*100:+.1f}%) 도달 + "
                                        f"{TREND_TIMEFRAME} {TREND_MA_PERIOD}MA 실시간 비상선(-{ma5_emergency_ratio*100:.2f}%) 하회 전량 청산(현재가 {current_price:.2f} < 비상선 {ma5_emergency_cut:.2f})"
                                    )
                                print(f"{stock_code} {round_number}차 {dummy_tag}{reason_str} -> 100% 반등 청산!")
                                sell_orders.append((index, quantity, current_price * 0.98, reason_str, buy_price, buy_date, round_number, "RESCUE_REBOUND", is_dummy))
                            else:
                                init_pres = be_price if current_price >= be_price else rebound_price
                                updated_info = update_round_stage(
                                    stock_code,
                                    round_number,
                                    stage=2,
                                    preservation_line=init_pres,
                                    target_price=init_pres,
                                    buy_price=buy_price,
                                    quantity=quantity,
                                    initial_quantity=initial_quantity,
                                    rescue_mode=True,
                                    deep_loss_seen=True,
                                    rescue_stage2=True,
                                    is_dummy=is_dummy,
                                )
                                rounds_dict[r_key] = updated_info
                                cur_loss_pct = ((current_price / buy_price) - 1.0) * 100.0 if buy_price > 0 else 0.0
                                pres_pct = ((init_pres / buy_price) - 1.0) * 100.0 if buy_price > 0 else 0.0
                                print(f"{stock_code} {round_number}차 {dummy_tag}구제 반등선({rebound_price:.2f}) 회복 -> 100% 구제 2단계 승격(보존선 {init_pres:.2f})")
                                header_txt = (
                                    f"👻🛟 [더미 구제 반등 추세추종 승격] {stock_code} {round_number}차(더미) 2단계 진입"
                                    if is_dummy
                                    else f"🛟 [구제 반등 추세추종 승격] {stock_code} {round_number}차 2단계 진입"
                                )
                                dummy_foot = "\n👻 실제 주문·실제 자금 미반영(가상 추세추종 감시)" if is_dummy else ""
                                msg = (
                                    f"{header_txt}\n"
                                    f"🔹 반등 조건: {RESCUE_REBOUND_TRIGGER_PCT*100:+.1f}% 선({rebound_price:.2f}) 회복 & {TREND_TIMEFRAME} {TREND_MA_PERIOD}MA 상승 유지\n"
                                    f"📉 매수가: {buy_price:.2f} | 💲 현재가: {current_price:.2f} ({cur_loss_pct:+.2f}%)\n"
                                    f"🛡️ 초기 최저보존선: {init_pres:.2f} ({pres_pct:+.1f}%)\n"
                                    f"📊 잔여 물량(100%): {quantity}주 → 5분 간격 추세추종 감시 시작\n"
                                    f"💡 본전(+{STEPDOWN_BREAKEVEN_PCT*100:.1f}%, {be_price:.2f}) 돌파 시 보존선이 본전선으로 자동 상향 잠금됩니다.{dummy_foot}"
                                )
                                telegram_alert.SendMessage(msg)
                        else:
                            print(f"{stock_code} {round_number}차 {dummy_tag}구제 대기 중(보유 {held_days}일): 현재가 {current_price:.2f} < 반등선 {rebound_price:.2f}")
                    else:
                        if current_price >= be_price:
                            reason_str = f"구제 본전탈출선(+{STEPDOWN_BREAKEVEN_PCT*100:.1f}%) 도달(얕은 손실 보유 {held_days}일)"
                            print(f"{stock_code} {round_number}차 {dummy_tag}{reason_str} -> 100% 자력 탈출!")
                            sell_orders.append((index, quantity, current_price * 0.98, reason_str, buy_price, buy_date, round_number, "NORMAL", is_dummy))
                        else:
                            print(f"{stock_code} {round_number}차 {dummy_tag}구제 얕은손실 대기(보유 {held_days}일): 현재가 {current_price:.2f} < 본전선 {be_price:.2f}")
                    continue

                # [구간 1·2] 0 ~ 40일 동적 목표가 평가
                dynamic_target_price = buy_price * (1.0 + target_pct)
                if current_price >= dynamic_target_price:
                    # [구간 2] 26 ~ 40일 본전 탈출 구간: 2단계/분할 없이 100% 즉시 탈출
                    if not allow_stage2:
                        reason_str = f"본전 탈출 구간 목표 도달(보유 {held_days}일, +{target_pct*100:.1f}%)"
                        print(f"{stock_code} {round_number}차 {dummy_tag}{reason_str} -> 100% 전량 즉시 탈출!")
                        sell_orders.append((index, quantity, current_price * 0.98, reason_str, buy_price, buy_date, round_number, "NORMAL", is_dummy))
                        continue

                    # [구간 1] 0 ~ 25일 정상 수익 추구 구간 (+2.5%)
                    part1_ratio, part1_pct_str, rem_pct_str, part1_pct_val = get_stage1_partial_sell_config()

                    # [방식 1] 급락 더미 2단계 생략 설정이거나, 1단계 통과 시점에 이미 1h 5MA가 꺾여 있거나(is_ma5_broken/is_ma5_emergency),
                    # STAGE1_PARTIAL_SELL_PCT가 100%로 설정된 경우 즉시 100% 전량 익절
                    if skip_stage2_for_crash or is_ma5_broken or is_ma5_emergency or part1_ratio >= 1.0:
                        if skip_stage2_for_crash:
                            reason_str = f"급락더미 1차 목표가 도달 (+{target_pct*100:.1f}%, 2단계 트레일링 생략 즉시 전량 청산)"
                        elif is_ma5_broken:
                            reason_str = f"1차 목표가 도달 + {TREND_TIMEFRAME} {TREND_MA_PERIOD}MA 하회 전량 익절(완성봉 {prev_close_4h:.2f} < {TREND_MA_PERIOD}MA {ma5_4h:.2f})"
                        elif is_ma5_emergency:
                            reason_str = f"1차 목표가 도달 + {TREND_TIMEFRAME} {TREND_MA_PERIOD}MA 실시간 비상선(-{ma5_emergency_ratio*100:.2f}%) 하회 전량 익절(현재가 {current_price:.2f} < 비상선 {ma5_emergency_cut:.2f})"
                        else:
                            reason_str = f"1차 목표가 도달 ({part1_pct_str} 전량 익절 설정)"
                        print(f"{stock_code} {round_number}차 {dummy_tag}{reason_str} -> 100% 전량 즉시 익절!")
                        sell_orders.append((
                            index,
                            quantity,
                            current_price * 0.98,
                            reason_str,
                            buy_price,
                            buy_date,
                            round_number,
                            "NORMAL",
                            is_dummy,
                        ))
                        continue

                    # 1h 5MA 상승 추세가 살아있는 경우: 설정 비율(STAGE1_PARTIAL_SELL_PCT)만큼 즉시 분할익절 + 나머지는 최저보존선(1차 목표가) 기준으로 2단계 승격
                    part1_qty, rem_qty, can_split = (
                        split_stage1_sell_quantity(exchange, symbol, quantity, current_price, ratio=part1_ratio)
                        if part1_ratio > 0.0
                        else (0.0, float(quantity), False)
                    )
                    if can_split:
                        if is_dummy:
                            real_part1_price = float(current_price)
                            real_part1_qty = float(part1_qty)
                        else:
                            p_order, p_order_price = place_close_long(exchange, symbol, part1_qty)
                            print(f"[1단계 {part1_pct_str} 분할매도 주문 ({round_number}차)]", p_order)

                            fallback_part1 = float(p_order_price) if p_order_price is not None else float(current_price)
                            p_order_id = p_order.get("id") if isinstance(p_order, dict) else None
                            if p_order_id:
                                p_filled_ok, _ = wait_order_filled(exchange, p_order_id, symbol)
                                if not p_filled_ok and USE_LIMIT_ORDER:
                                    cancel_order_safe(exchange, p_order_id, symbol)
                                    telegram_alert.SendMessage(
                                        f"⚠️ 떨사오팔(Bitget) {stock_code} {round_number}차 1단계 {part1_pct_str} 분할매도 지정가 미체결 → 취소"
                                    )
                                    continue

                            real_part1_price, real_part1_qty, _ = 체결가_조회(
                                exchange, symbol, p_order, fallback_part1, part1_qty
                            )

                        rem_qty = safe_amount_to_precision(exchange, symbol, max(0.0, float(quantity) - float(real_part1_qty)))
                        now_kst_str = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")

                        part1_net_sell = float(real_part1_price) * (1.0 - SELL_FEE_RATE)
                        part1_profit_pct = ((part1_net_sell / buy_price) - 1.0) * 100.0 if buy_price > 0 else 0.0
                        part1_pnl = (part1_net_sell - buy_price) * float(real_part1_qty)
                        part1_fee = float(real_part1_price) * float(real_part1_qty) * SELL_FEE_RATE

                        part1_saved_ratio = 0.0
                        part1_saved_usdt = 0.0
                        part1_pool_note = "\n👻 실제 주문 없음 (더미 가상 분할익절 / 실제 자금 미반영)" if is_dummy else ""
                        if (not is_dummy) and ENABLE_OFFSET_RESCUE and part1_pnl > 0 and _has_rescue_waiting(rounds_dict, exclude_rounds={round_number}):
                            part1_saved_ratio = max(0.0, min(1.0, float(OFFSET_PROFIT_SAVE_RATIO)))
                            part1_saved_usdt = part1_pnl * part1_saved_ratio
                            if part1_saved_usdt > 0:
                                new_pool = add_offset_pool(stock_code, part1_saved_usdt)
                                part1_pool_note = f"\n🏦 구제 적립금 반영: +${part1_saved_usdt:.2f} USDT (누적 ${new_pool:.2f} USDT)"

                        was_active_crash = _is_active_crash_dummy_round(r_info)
                        updated_info = update_round_stage(
                            stock_code,
                            round_number,
                            stage=2,
                            preservation_line=target_price,
                            target_price=target_price,
                            buy_price=buy_price,
                            quantity=rem_qty,
                            initial_quantity=initial_quantity,
                            part1_sold_qty=real_part1_qty,
                            part1_sold_price=real_part1_price,
                            part1_sold_pct=part1_pct_val,
                            part1_sold_at=now_kst_str,
                            part1_pool_saved_ratio=part1_saved_ratio,
                            is_dummy=is_dummy,
                            crash_cycle_active=(False if was_active_crash else None),
                        )
                        rounds_dict[r_key] = updated_info
                        partial_sell_events.append((round_number, real_part1_qty, real_part1_price, rem_qty))
                        if was_active_crash:
                            _prev_s = get_crash_dummy_streak(stock_code)
                            _new_s = decrement_crash_dummy_streak(stock_code, 1, reason=f"{round_number}차 급락더미 1차 분할익절")
                            part1_pool_note += f"\n🛡️ 급락더미 카운터: {format_crash_streak(_prev_s)} → {format_crash_streak(_new_s)}"

                        print(
                            f"{stock_code} {round_number}차 {dummy_tag}1차 목표가 돌파 -> {part1_pct_str}({real_part1_qty}주 @ {real_part1_price:.4f}) {'가상 ' if is_dummy else ''}분할익절 완료 & 잔여 {rem_pct_str}({rem_qty}주) 2단계(추세추종) 승격!"
                        )
                        p1_header = (
                            f"👻🎯 [더미 1차 목표가 돌파 & {part1_pct_str} 가상 분할익절] {stock_code} {round_number}차(더미) 2단계 승격"
                            if is_dummy
                            else f"🎯 [1차 목표가 돌파 & {part1_pct_str} 분할익절] {stock_code} {round_number}차 2단계 승격"
                        )
                        if is_dummy:
                            part1_pool_note += f"\n👻 가상 손익(참고): {part1_pnl:+.4f} USDT"
                        msg = (
                            f"{p1_header}\n"
                            f"🔹 1차 {'가상 ' if is_dummy else ''}익절({part1_pct_str}): {real_part1_qty}주 체결 (체결가 {real_part1_price:.4f} / 수익률 {part1_profit_pct:+.2f}%)\n"
                            f"🔹 잔여 물량({rem_pct_str}): {rem_qty}주 → [2단계 추세 추종 모드 진입]\n"
                            f"📉 매수가: {buy_price:.2f} | 📈 1차 목표가: {target_price:.2f} (+{SELL_PROFIT_PCT*100:.1f}%)\n"
                            f"💲 현재가: {current_price:.2f} | 📊 {TREND_TIMEFRAME} {TREND_MA_PERIOD}MA: {ma5_4h:.2f}\n"
                            f"🛡️ 잔여 {rem_pct_str} 최저보존선: {target_price:.2f} (1차 목표 매도가)\n"
                            f"💡 잔여 {rem_pct_str}는 {TREND_TIMEFRAME}봉 {TREND_MA_PERIOD}MA 꺾임"
                            + (f"(완성봉 이탈 / 실시간 비상 -{ma5_emergency_ratio*100:.1f}%)" if ma5_emergency_ratio > 0 else "")
                            + f" 시 초과 익절 또는 보존선 하향 터치({PRESERVATION_LINE_MULTIPLIER}) 시 즉시 방어 매도합니다."
                            f"{part1_pool_note}"
                        )
                        telegram_alert.SendMessage(msg)

                        sheet_logger.log_trade(
                            action="SELL",
                            symbol=symbol,
                            level=f"더미 {round_number}차(1/2)" if is_dummy else f"{round_number}차(1/2)",
                            price=real_part1_price,
                            amount=real_part1_qty,
                            fee=0.0 if is_dummy else part1_fee,
                            pnl=0.0 if is_dummy else part1_pnl,
                            pnl_pct=part1_profit_pct,
                            event="SELL_DUMMY" if is_dummy else "SELL",
                            side="LONG",
                            is_dummy=is_dummy,
                            close_all=False,
                            note=(
                                f"[더미 가상분할익절] 1단계 목표가 돌파 {part1_pct_str} (잔여 {rem_qty}주 2단계 승격, 보존선 {target_price:.2f})"
                                f" | 가상참고 {part1_profit_pct:+.2f}% ({part1_pnl:+.4f} USDT)"
                                if is_dummy
                                else f"1단계 목표가 돌파 {part1_pct_str} 분할익절 (잔여 {rem_qty}주 2단계 승격, 보존선 {target_price:.2f})"
                            ),
                        )
                    else:
                        was_active_crash = _is_active_crash_dummy_round(r_info)
                        updated_info = update_round_stage(
                            stock_code,
                            round_number,
                            stage=2,
                            preservation_line=target_price,
                            target_price=target_price,
                            buy_price=buy_price,
                            quantity=quantity,
                            initial_quantity=initial_quantity,
                            is_dummy=is_dummy,
                            crash_cycle_active=(False if was_active_crash else None),
                        )
                        rounds_dict[r_key] = updated_info
                        crash_cnt_note = ""
                        if was_active_crash:
                            _prev_s = get_crash_dummy_streak(stock_code)
                            _new_s = decrement_crash_dummy_streak(stock_code, 1, reason=f"{round_number}차 급락더미 1차 목표가 돌파(2단계 승격)")
                            crash_cnt_note = f"\n🛡️ 급락더미 카운터: {format_crash_streak(_prev_s)} → {format_crash_streak(_new_s)}"
                        skip_note = "(분할익절 0% 설정)" if part1_ratio <= 0.0 else "(최소주문금액 제약으로 분할 생략)"
                        print(f"{stock_code} {round_number}차 {dummy_tag}1차 목표가 돌파 {skip_note} -> 전량 2단계(추세추종) 승격!")
                        s2_header = (
                            f"👻🎯 [더미 1차 목표가 돌파] {stock_code} {round_number}차(더미) 2단계 승격"
                            if is_dummy
                            else f"🎯 [1차 목표가 돌파] {stock_code} {round_number}차 2단계 승격"
                        )
                        msg = (
                            f"{s2_header}\n"
                            f"🔹 진입 단계: [2단계 추세 추종 모드 {skip_note}]\n"
                            f"📈 1차 목표가: {target_price:.2f} (수익률 +{SELL_PROFIT_PCT*100:.1f}%)\n"
                            f"💲 현재가: {current_price:.2f}\n"
                            f"🛡️ 최소 이익 보존선: {target_price:.2f}\n"
                            f"💡 {TREND_TIMEFRAME}봉 {TREND_MA_PERIOD}MA 꺾임"
                            + (f"(완성봉 이탈 / 실시간 비상 -{ma5_emergency_ratio*100:.1f}%)" if ma5_emergency_ratio > 0 else "")
                            + f" 시 초과 익절 또는 보존선 하향 터치({PRESERVATION_LINE_MULTIPLIER}) 시 즉시 방어 매도합니다."
                            f"{crash_cnt_note}"
                        )
                        telegram_alert.SendMessage(msg)
                else:
                    print(f"{stock_code} {round_number}차 {dummy_tag}1단계 일일 점검({phase_label}, 보유 {held_days}일): 현재가 {current_price:.2f} < 목표가 {dynamic_target_price:.2f}")
            else:
                print(f"{stock_code} {round_number}차 {dummy_tag}1단계 대기 중 (일일 점검 시점에만 목표/승격 확인)")

        # 3) 2단계: 추세추종 (기존 수익 추세추종 + 구제 반등 추세추종 + 본전 래칫 상향)
        elif current_stage == 2:
            if skip_stage2_for_crash:
                order_tag = "RESCUE_STAGE2" if rescue_stage2 else "NORMAL"
                reason_str = "급락더미 2단계 트레일링 생략 즉시 잔여 전량 청산"
                print(f"{stock_code} {round_number}차 {dummy_tag}{reason_str}")
                sell_orders.append((index, quantity, current_price * 0.98, reason_str, buy_price, buy_date, round_number, order_tag, is_dummy))
                continue

            if rescue_stage2:
                be_line = buy_price * (1.0 + STEPDOWN_BREAKEVEN_PCT)
                if current_price >= be_line and preservation_line < be_line - 1e-6:
                    preservation_line = be_line
                    rounds_dict[r_key] = update_round_stage(
                        stock_code,
                        round_number,
                        stage=2,
                        preservation_line=preservation_line,
                        target_price=preservation_line,
                        rescue_stage2=True,
                        is_dummy=is_dummy,
                    )
                    print(f"{stock_code} {round_number}차 {dummy_tag}구제 추세추종 본전선({be_line:.2f}) 돌파 -> 보존선 상향 잠금!")
                    r_lock_header = (
                        f"👻🛡️ [더미 구제 추세추종 본전 잠금] {stock_code} {round_number}차(더미)"
                        if is_dummy
                        else f"🛡️ [구제 추세추종 본전 잠금] {stock_code} {round_number}차"
                    )
                    telegram_alert.SendMessage(
                        f"{r_lock_header}\n"
                        f"🔹 현재가 {current_price:.2f}가 본전선(+{STEPDOWN_BREAKEVEN_PCT*100:.1f}%, {be_line:.2f})을 돌파했습니다.\n"
                        f"🔒 최저보존선을 {be_line:.2f}로 자동 상향하여 손실 재진입을 차단합니다."
                    )

            order_tag = "RESCUE_STAGE2" if rescue_stage2 else "NORMAL"
            pres_label = "구제 보존선 방어" if rescue_stage2 else "최소 이익 보존선 방어"
            ma_label = "구제 추세 꺾임 청산" if rescue_stage2 else "추세 꺾임 익절"

            # 시나리오 ②: 보존선 방어 매도 (현재가 <= 보존선 * 0.998)
            if current_price <= preservation_line * PRESERVATION_LINE_MULTIPLIER:
                print(f"{stock_code} {round_number}차 {dummy_tag}{pres_label} 조건 충족: 현재가 {current_price:.2f} <= {preservation_line * PRESERVATION_LINE_MULTIPLIER:.2f}")
                sell_orders.append((index, quantity, current_price * 0.98, f"{pres_label}(보존선 {preservation_line:.2f} × {PRESERVATION_LINE_MULTIPLIER} 대비 하향 터치)", buy_price, buy_date, round_number, order_tag, is_dummy))
            # 시나리오 ①: 추세 꺾임 익절 (TREND_TIMEFRAME TREND_MA_PERIOD MA 버퍼 기준 이탈)
            elif is_ma5_broken:
                _buf_p = float(TREND_MA_BUFFER_PCT)
                _buf_r = (_buf_p / 100.0) if _buf_p >= 0.05 else max(0.0, _buf_p)
                _ma_cut = ma5_4h * (1.0 - _buf_r)
                print(
                    f"{stock_code} {round_number}차 {dummy_tag}{ma_label} 조건 충족: "
                    f"{TREND_TIMEFRAME}봉 종가 {prev_close_4h:.2f} < {TREND_MA_PERIOD}MA 버퍼기준 {_ma_cut:.2f} (원본MA {ma5_4h:.2f})"
                )
                sell_orders.append((
                    index,
                    quantity,
                    current_price * 0.98,
                    f"{ma_label}({TREND_TIMEFRAME}봉 완성봉 {prev_close_4h:.2f} < {TREND_MA_PERIOD}MA 버퍼기준 {_ma_cut:.2f})",
                    buy_price,
                    buy_date,
                    round_number,
                    order_tag,
                    is_dummy,
                ))
            # 시나리오 ①-비상: 1h 완성봉 마감 전 실시간 급락 비상 탈출
            elif is_ma5_emergency:
                emerg_label = "구제 실시간 급락 비상청산" if rescue_stage2 else "실시간 급락 비상익절"
                print(
                    f"{stock_code} {round_number}차 {dummy_tag}{emerg_label} 조건 충족: "
                    f"현재가 {current_price:.2f} < {TREND_TIMEFRAME} {TREND_MA_PERIOD}MA 비상기준(-{ma5_emergency_ratio*100:.2f}%) {ma5_emergency_cut:.2f} (원본MA {ma5_4h:.2f})"
                )
                sell_orders.append((
                    index,
                    quantity,
                    current_price * 0.98,
                    f"{emerg_label}(현재가 {current_price:.2f} < {TREND_TIMEFRAME} {TREND_MA_PERIOD}MA 비상기준 {ma5_emergency_cut:.2f}, -{ma5_emergency_ratio*100:.2f}%)",
                    buy_price,
                    buy_date,
                    round_number,
                    order_tag,
                    is_dummy,
                ))
            else:
                emerg_info = f", 비상선 {ma5_emergency_cut:.2f}" if ma5_emergency_cut > 0 else ""
                print(f"{stock_code} {round_number}차 {dummy_tag}2단계 홀딩 중 (잔여 {quantity}주 | 현재가 {current_price:.2f} > 보존선 {preservation_line:.2f}{emerg_info}, {TREND_TIMEFRAME} {TREND_MA_PERIOD}MA 상승 추세 유지)")

    closed_round_nums = {r_n for (_, _, _, _, _, _, r_n, _, _) in sell_orders}
    has_other_rescue_waiting = _has_rescue_waiting(rounds_dict, exclude_rounds=closed_round_nums)
    any_sell_completed = False

    for index, quantity, sell_price, sell_reason, buy_price, buy_date, round_number, order_tag, is_dummy in sell_orders:
        r_key = str(round_number)
        r_info_before = rounds_dict.get(r_key, {})
        should_dec_crash = _is_active_crash_dummy_round(r_info_before)
        part1_qty_done = float(r_info_before.get("part1_sold_qty", 0.0) or 0.0)
        part1_price_done = r_info_before.get("part1_sold_price", None)
        part1_pct_done = r_info_before.get("part1_sold_pct", None)
        part1_saved_ratio = 0.0 if is_dummy else float(r_info_before.get("part1_pool_saved_ratio", 0.0) or 0.0)
        offset_qty_done = 0.0 if is_dummy else float(r_info_before.get("offset_sold_qty", 0.0) or 0.0)
        offset_proceeds_done = 0.0 if is_dummy else float(r_info_before.get("offset_sold_proceeds", 0.0) or 0.0)

        if is_dummy:
            # 더미 차수는 실제 Bitget 주문을 내지 않고 현재 선물가 기준으로 가상 청산
            real_sell_price = float(current_price)
            real_sell_qty = float(quantity)
            print(f"[더미 매도 가상체결 ({round_number}차)] 가격={real_sell_price:.4f}, 수량={real_sell_qty}")
        else:
            # ✅ 주문은 Bitget 선물 (청산), 엑셀엔 실체결값 저장
            order, order_price = place_close_long(exchange, symbol, quantity)
            print("[매도주문]", order)

            fallback_sell = float(order_price) if order_price is not None else float(current_price)
            order_id = order.get("id") if isinstance(order, dict) else None
            if order_id:
                filled_ok, _ = wait_order_filled(exchange, order_id, symbol)
                if not filled_ok and USE_LIMIT_ORDER:
                    cancel_order_safe(exchange, order_id, symbol)
                    telegram_alert.SendMessage(f"⚠️ 떨사오팔(Bitget) {stock_code} 매도 지정가 미체결 → 취소 ({df.at[index,'차수']}차)")
                    continue

            # ★ 비트겟 실제 체결가/수량
            real_sell_price, real_sell_qty, _ = 체결가_조회(exchange, symbol, order, fallback_sell, quantity)
        quantity = real_sell_qty

        try:
            buy_price_f = float(buy_price)
        except Exception:
            buy_price_f = float(pd.to_numeric(pd.Series([buy_price]), errors="coerce").iloc[0])

        # 1차 분할익절 / 이전 부분 구제상계 / 금회 최종 매도를 합산하여 가중평균 매도가 산출
        has_part1 = (part1_qty_done > 0 and part1_price_done is not None and float(part1_price_done) > 0)
        has_offset = (not is_dummy) and (offset_qty_done > 0 and offset_proceeds_done > 0)
        p1_proceeds = (float(part1_price_done) * float(part1_qty_done)) if has_part1 else 0.0
        off_proceeds = float(offset_proceeds_done) if has_offset else 0.0
        this_proceeds = float(real_sell_price) * float(real_sell_qty)

        total_sold_qty = (float(part1_qty_done) if has_part1 else 0.0) + (float(offset_qty_done) if has_offset else 0.0) + float(real_sell_qty)
        avg_sell_price = ((p1_proceeds + off_proceeds + this_proceeds) / total_sold_qty) if total_sold_qty > 0 else float(real_sell_price)

        df.at[index, "매도가"] = avg_sell_price
        df.at[index, "매도일"] = datetime.now(KST).strftime("%Y-%m-%d")
        df.at[index, "매도수량"] = total_sold_qty

        sell_price_f = float(avg_sell_price)
        net_sell = sell_price_f * (1.0 - SELL_FEE_RATE)

        if buy_price_f is None or pd.isna(buy_price_f) or buy_price_f <= 0:
            profit_pct = 0.0
        else:
            profit_pct = ((net_sell / buy_price_f) - 1.0) * 100.0

        pool_msg_suffix = ""
        if is_dummy:
            # 더미 차수는 실제 투자금·손익차트·구제적립금에서 완전 격리
            weight = HIGH_DROP_ADJ_WEIGHT if bool(df.at[index, "고점대비하락조건"]) else 1.0
            adj_pct = 0.0
            next_invest_money = current_invest_money
            df.at[index, "수수료율(매도)"] = 0.06
            df.at[index, "순매도가(수수료반영)"] = net_sell
            df.at[index, "수익률(%)"] = profit_pct
            df.at[index, "조정률(수익률/7)(%)"] = 0.0
            df.at[index, "다음투자금"] = next_invest_money
            df.at[index, "더미여부"] = True
            dummy_this_pnl = ((float(real_sell_price) * (1.0 - SELL_FEE_RATE)) - buy_price_f) * float(real_sell_qty) if buy_price_f > 0 else 0.0
            dummy_p1_pnl = ((float(part1_price_done) * (1.0 - SELL_FEE_RATE) - buy_price_f) * float(part1_qty_done)) if (has_part1 and buy_price_f > 0) else 0.0
            dummy_total_line = f" / 합산 {dummy_this_pnl + dummy_p1_pnl:+.4f} USDT" if has_part1 else ""
            pool_msg_suffix = (
                f"\n👻 가상 손익(참고): {dummy_this_pnl:+.4f} USDT (금회){dummy_total_line}"
                "\n👻 실제 주문 없음 (더미 가상청산 / 투자금·손익차트·구제적립금 미반영)"
            )
        else:
            # 구제 적립금 적립 / 손실 보전 및 복리 조정률 왜곡 방지
            this_net_sell = float(real_sell_price) * (1.0 - SELL_FEE_RATE)
            this_fill_pnl = (this_net_sell - buy_price_f) * float(real_sell_qty) if buy_price_f > 0 else 0.0
            part1_pnl_done = ((float(part1_price_done) * (1.0 - SELL_FEE_RATE) - buy_price_f) * float(part1_qty_done)) if (has_part1 and buy_price_f > 0) else 0.0

            this_saved_usdt = 0.0
            this_covered_usdt = 0.0
            if ENABLE_OFFSET_RESCUE:
                if this_fill_pnl > 0 and has_other_rescue_waiting:
                    save_ratio = max(0.0, min(1.0, float(OFFSET_PROFIT_SAVE_RATIO)))
                    this_saved_usdt = this_fill_pnl * save_ratio
                    if this_saved_usdt > 0:
                        new_pool = add_offset_pool(stock_code, this_saved_usdt)
                        pool_msg_suffix = f"\n🏦 구제 적립금 적립: +${this_saved_usdt:.2f} USDT (누적 ${new_pool:.2f} USDT)"
                elif this_fill_pnl < 0 and order_tag in ("RESCUE_REBOUND", "RESCUE_STAGE2"):
                    this_covered_usdt, remain_pool = consume_offset_pool(stock_code, abs(this_fill_pnl))
                    if this_covered_usdt > 0:
                        pool_msg_suffix = f"\n🏦 구제 적립금 보전: ${this_covered_usdt:.2f} USDT 차감 (잔여 ${remain_pool:.2f} USDT)"

            part1_unoffset_pnl = part1_pnl_done * (1.0 - part1_saved_ratio)
            this_unoffset_pnl = this_fill_pnl - this_saved_usdt + this_covered_usdt
            total_cost_basis = buy_price_f * total_sold_qty if (buy_price_f > 0 and total_sold_qty > 0) else 0.0
            effective_profit_pct = ((part1_unoffset_pnl + this_unoffset_pnl) / total_cost_basis) * 100.0 if total_cost_basis > 0 else 0.0

            weight = HIGH_DROP_ADJ_WEIGHT if bool(df.at[index, "고점대비하락조건"]) else 1.0
            adj_pct = (effective_profit_pct / ADJ_DIVISOR) * weight

            next_invest_money = int(round(current_invest_money * (1.0 + (adj_pct / 100.0))))

            df.at[index, "수수료율(매도)"] = 0.06
            df.at[index, "순매도가(수수료반영)"] = net_sell
            df.at[index, "수익률(%)"] = profit_pct
            df.at[index, "조정률(수익률/7)(%)"] = adj_pct
            df.at[index, "다음투자금"] = next_invest_money

            투자금시트_업데이트(stock_code, next_invest_money, effective_profit_pct, adj_pct)
            current_invest_money = next_invest_money

        # 상태 파일에서 해당 차수 제거
        remove_round_from_state(stock_code, round_number)
        any_sell_completed = True
        if should_dec_crash:
            _prev_s = get_crash_dummy_streak(stock_code)
            _new_s = decrement_crash_dummy_streak(stock_code, 1, reason=f"{round_number}차 급락더미 매도 조건 충족 청산")
            pool_msg_suffix += f"\n🛡️ 급락더미 카운터: {format_crash_streak(_prev_s)} → {format_crash_streak(_new_s)}"

        drop_rate = 0.0
        if highest_price_30d and highest_price_30d > 0:
            drop_rate = (highest_price_30d - current_price) / highest_price_30d * 100.0

        round_disp = f"{df.at[index, '차수']}차(더미)" if is_dummy else f"{df.at[index, '차수']}차"
        if has_part1:
            _, default_p1_str, default_rem_str, default_p1_val = get_stage1_partial_sell_config()
            p1_val = float(part1_pct_done) if part1_pct_done is not None else default_p1_val
            r2_val = round(100.0 - p1_val, 1)
            p1_label = f"{int(p1_val)}%" if p1_val.is_integer() else f"{p1_val:.1f}%"
            r2_label = f"{int(r2_val)}%" if r2_val.is_integer() else f"{r2_val:.1f}%"

            part2_net_sell = float(real_sell_price) * (1.0 - SELL_FEE_RATE)
            part2_profit_pct = ((part2_net_sell / buy_price_f) - 1.0) * 100.0 if buy_price_f > 0 else 0.0
            adj_line = (
                f"💵 실제 투자금(유지): {next_invest_money}\n"
                if is_dummy
                else f"✅ 조정률(유효수익률/{int(ADJ_DIVISOR)}×가중치 {weight}): {adj_pct:.2f}%\n💰 다음 투자금(종목별, 정수): {next_invest_money}\n"
            )
            msg = (
                f"{'👻📌 [더미] ' if is_dummy else '📌 '}떨사오팔 일반전략 {stock_code} {round_disp} 2단계 잔여({r2_label}) 최종 {'가상 ' if is_dummy else ''}매도 완료\n"
                f"🔹 매도 사유: {sell_reason}\n"
                f"📉 매수가(기록): {buy_price_f:.2f}\n"
                f"📈 1차({p1_label}) 기{'가상' if is_dummy else ''}익절: {part1_qty_done}주 @ {float(part1_price_done):.4f}\n"
                f"📈 2차({r2_label}) 금회{'가상' if is_dummy else ''}체결: {quantity}주 @ {float(real_sell_price):.4f} ({part2_profit_pct:+.2f}%)\n"
                f"📊 합산 평균매도가: {sell_price_f:.4f} (총 {total_sold_qty}주 완판)\n"
                f"📅 매수일: {buy_date} | 📅 매도완결일: {datetime.now(KST).strftime('%Y-%m-%d')}\n"
                f"💸 매도수수료: 0.06% (매도만)\n"
                f"✅ 최종 합산 수익률(수수료반영): {profit_pct:.2f}%\n"
                f"{adj_line}"
                f"📊 고점 대비 낙폭률(현재가 기준): {drop_rate:.2f}%"
                f"{pool_msg_suffix}"
            )
        else:
            offset_hist_line = (
                f"\n🛟 기 상계청산분: {offset_qty_done}주 (합산 {total_sold_qty}주 완판)"
                if has_offset
                else ""
            )
            adj_line = (
                f"💵 실제 투자금(유지): {next_invest_money}\n"
                if is_dummy
                else f"✅ 조정률(유효수익률/{int(ADJ_DIVISOR)}×가중치 {weight}): {adj_pct:.2f}%\n💰 다음 투자금(종목별, 정수): {next_invest_money}\n"
            )
            msg = (
                f"{'👻📌 [더미] ' if is_dummy else '📌 '}떨사오팔 일반전략 {stock_code} {round_disp} {'가상 ' if is_dummy else ''}매도 발생\n"
                f"🔹 매도 사유: {sell_reason}\n"
                f"📉 매수가(기록): {buy_price_f:.2f}\n"
                f"📈 매도가({'가상' if is_dummy else 'Bitget 체결'}): {sell_price_f:.4f}\n"
                f"📊 매도 수량: {quantity}주{offset_hist_line}\n"
                f"📅 매수일: {buy_date}\n"
                f"📅 매도일: {datetime.now(KST).strftime('%Y-%m-%d')}\n"
                f"💸 매도수수료: 0.06% (매도만)\n"
                f"✅ 수익률(수수료반영): {profit_pct:.2f}%\n"
                f"{adj_line}"
                f"📊 고점 대비 낙폭률(현재가 기준): {drop_rate:.2f}%"
                f"{pool_msg_suffix}"
            )
        telegram_alert.SendMessage(msg)

        # [구글 시트 체결 기록 전송 추가]
        part2_net = float(real_sell_price) * (1.0 - SELL_FEE_RATE)
        real_pnl = (part2_net - buy_price_f) * float(quantity)  # 금회 체결분 실현 손익 (USDT)
        fee_usdt = float(real_sell_price) * float(quantity) * SELL_FEE_RATE  # 금회 체결분 매도 수수료 (USDT)
        part2_pct = ((part2_net / buy_price_f) - 1.0) * 100.0 if buy_price_f > 0 else 0.0
        sheet_level = (
            (f"더미 {df.at[index, '차수']}차(2/2)" if has_part1 else f"더미 {df.at[index, '차수']}차")
            if is_dummy
            else (f"{df.at[index, '차수']}차(2/2)" if has_part1 else f"{df.at[index, '차수']}차")
        )
        sheet_note = (
            f"[더미 가상청산] {sell_reason} (가상수익률 {profit_pct:+.2f}%, 실제자금 미반영)"
            f" | 가상참고 {(part2_pct if has_part1 else profit_pct):+.2f}% ({real_pnl:+.4f} USDT)"
            if is_dummy
            else (f"{sell_reason} (합산수익률 {profit_pct:.2f}%, 조정률 {adj_pct:+.2f}%)" if has_part1 else f"{sell_reason} (조정률 {adj_pct:+.2f}%)")
        )
        sheet_logger.log_trade(
            action="SELL",
            symbol=symbol,
            level=sheet_level,
            price=real_sell_price,
            amount=quantity,
            fee=0.0 if is_dummy else fee_usdt,
            pnl=0.0 if is_dummy else real_pnl,
            pnl_pct=part2_pct if has_part1 else profit_pct,
            event="SELL_DUMMY" if is_dummy else "SELL",
            side="LONG",
            is_dummy=is_dummy,
            close_all=True,
            note=sheet_note,
        )

    if sell_orders:
        # 매도(강제매도/익절) 발생으로 빈 차수가 생기면 남은 미매도 차수들을 매수가 내림차순으로 1차부터 순서대로 앞당김
        state = sync_round_state_from_excel(df, stock_code)
        rounds_dict = state.get(stock_code, {}).get("rounds", {})

    # D 전략(트랙 B): 누적 구제 적립금이 있으면 최우선 구제 대기 차수 자동 부분/전량 상계 소각
    try:
        offset_events = execute_offset_rescue(exchange, symbol, stock_code, df, current_price, current_invest_money)
    except Exception as e:
        print(f"[구제 상계 오류(격리)] {stock_code} 구제 상계 처리 중 예외 발생(매도 알림 및 매수 점검은 계속 진행): {e}")
        offset_events = []
    if offset_events:
        state = sync_round_state_from_excel(df, stock_code)
        rounds_dict = state.get(stock_code, {}).get("rounds", {})
        stock_data = df[(df["종목"] == stock_code) & (df["포지션"].apply(_norm_position_side) == "LONG")]

    # 모든 활성 차수가 청산된 경우에만 급락 더미 카운터 안전 정리 (실매수 단독 익절은 카운터 미변경, 급락더미는 개별 차감)
    stock_data = (
        df[(df["종목"] == stock_code) & (df["포지션"].apply(_norm_position_side) == "LONG")]
        if (df is not None and not df.empty and "종목" in df.columns)
        else pd.DataFrame()
    )
    active_after_sell = 0 if stock_data.empty else len(stock_data[pd.isna(stock_data["매도가"])])
    if (any_sell_completed or offset_events) and active_after_sell == 0:
        if get_crash_dummy_streak(stock_code) > 0:
            reset_crash_dummy_cycle(stock_code, reason="전체 보유 차수 0개 완전 청산으로 카운터 정리")

    if not sell_orders and not partial_sell_events and not offset_events:
        remaining = 0 if stock_data.empty else len(stock_data[pd.isna(stock_data["매도가"])])
        now_et = datetime.now(US_EASTERN)

        # 미매도 보유 차수별 매도 기준가 목록 구성
        rounds_detail_lines = []
        has_any_rescue = False
        real_cnt = 0
        dummy_cnt = 0
        if not stock_data.empty:
            uncompleted_df = stock_data[pd.isna(stock_data["매도가"])].copy()
            if not uncompleted_df.empty:
                try:
                    uncompleted_df["_sort_round"] = pd.to_numeric(uncompleted_df["차수"], errors="coerce")
                    uncompleted_df = uncompleted_df.sort_values(by="_sort_round")
                except Exception:
                    pass

                for _, r_row in uncompleted_df.iterrows():
                    try:
                        r_num = int(r_row["차수"])
                    except Exception:
                        r_num = r_row["차수"]

                    try:
                        b_price = float(r_row["매수가"])
                    except Exception:
                        b_price = 0.0

                    t_price = b_price * (1.0 + SELL_PROFIT_PCT)
                    r_key = str(r_num)
                    r_state_info = rounds_dict.get(r_key, {})
                    r_is_dummy = _to_bool_safe(r_row.get("더미여부", False)) or bool(r_state_info.get("is_dummy", False))
                    if r_is_dummy:
                        dummy_cnt += 1
                        r_dum_reason = _clean_dummy_reason(r_row.get("더미사유", "")) or _clean_dummy_reason(r_state_info.get("dummy_reason", ""))
                        r_label = f"{r_num}차[{r_dum_reason}]" if r_dum_reason.startswith("급락더미") else f"{r_num}차[더미]"
                    else:
                        real_cnt += 1
                        r_label = f"{r_num}차"

                    r_stage = int(r_state_info.get("stage", 1))
                    r_pres_line = float(r_state_info.get("preservation_line", t_price))
                    r_part1_qty = float(r_state_info.get("part1_sold_qty", 0.0) or 0.0)
                    r_part1_pct = r_state_info.get("part1_sold_pct", None)
                    r_rescue_mode = bool(r_state_info.get("rescue_mode", False))
                    r_deep_loss = bool(r_state_info.get("deep_loss_seen", False))
                    r_rescue_stage2 = bool(r_state_info.get("rescue_stage2", False))
                    r_offset_sold_qty = 0.0 if r_is_dummy else float(r_state_info.get("offset_sold_qty", 0.0) or 0.0)
                    r_rem_qty = float(r_state_info.get("quantity", r_row.get("수량", 0.0)) or 0.0)

                    r_max_hold_days = MAX_HOLD_DAYS_HIGH_DROP if bool(r_row.get("고점대비하락조건", False)) else MAX_HOLD_DAYS_NORMAL
                    r_held_days = 0
                    force_sell_str = ""
                    r_is_rescue_phase = r_rescue_mode
                    r_allow_stage2 = True
                    r_target_pct = SELL_PROFIT_PCT
                    try:
                        if isinstance(r_row["날짜"], pd.Timestamp):
                            r_buy_date = r_row["날짜"].date()
                        else:
                            r_buy_date = datetime.strptime(str(r_row["날짜"])[:10], "%Y-%m-%d").date()
                        r_held_days = (today - r_buy_date).days
                        r_target_pct, r_allow_stage2, r_is_rescue_phase, _ = get_round_target_profile(r_held_days, r_max_hold_days)
                        if ENABLE_HARD_TIMECUT:
                            force_sell_date = r_buy_date + timedelta(days=r_max_hold_days)
                            force_sell_str = f", 강제매도일 {force_sell_date.strftime('%Y-%m-%d')}"
                        elif r_is_rescue_phase or r_rescue_mode:
                            if r_is_dummy:
                                force_sell_str = f", 구제(트랙A, 보유 {r_held_days}일)"
                            else:
                                has_any_rescue = True
                                off_str = f", 상계 {r_offset_sold_qty:g}주" if r_offset_sold_qty > 0 else ""
                                force_sell_str = f", 구제진행중(보유 {r_held_days}일, 잔여 {r_rem_qty:g}주{off_str})"
                        else:
                            rescue_date = r_buy_date + timedelta(days=r_max_hold_days + 1)
                            force_sell_str = f", 구제전환일 {rescue_date.strftime('%Y-%m-%d')}"
                    except Exception:
                        pass

                    if r_stage == 2:
                        if r_rescue_stage2:
                            stage2_tag = "🛟구제2단계 추세"
                        elif r_part1_qty > 0:
                            _, _, def_rem_str, def_p1_val = get_stage1_partial_sell_config()
                            p1_v = float(r_part1_pct) if r_part1_pct is not None else def_p1_val
                            rem_v = round(100.0 - p1_v, 1)
                            rem_lbl = f"{int(rem_v)}%" if rem_v.is_integer() else f"{rem_v:.1f}%"
                            stage2_tag = f"2단계 잔여{rem_lbl}"
                        else:
                            stage2_tag = "2단계 진입"
                        _bp = float(TREND_MA_BUFFER_PCT)
                        _br = (_bp / 100.0) if _bp >= 0.05 else max(0.0, _bp)
                        _pres_trigger = r_pres_line * PRESERVATION_LINE_MULTIPLIER
                        _ma_trigger = ma5_4h * (1.0 - _br) if ma5_4h > 0 else 0.0
                        if _ma_trigger > 0 and _ma_trigger >= _pres_trigger:
                            active_sell_price = _ma_trigger
                            cond_label = (
                                f"조건2: {TREND_TIMEFRAME} {TREND_MA_PERIOD}MA완성봉 / 비상 {ma5_emergency_cut:.2f}"
                                if ma5_emergency_cut > 0
                                else f"조건2: {TREND_TIMEFRAME} {TREND_MA_PERIOD}MA"
                            )
                        else:
                            active_sell_price = _pres_trigger
                            cond_label = "조건1: 최저보전가"
                        rounds_detail_lines.append(
                            f"  • {r_label}: {active_sell_price:.2f}({stage2_tag} · {cond_label}) (매수가 {b_price:.2f}{force_sell_str})"
                        )
                    else:
                        if (r_is_rescue_phase or r_rescue_mode) and not ENABLE_HARD_TIMECUT:
                            if r_deep_loss:
                                reb_price = b_price * (1.0 + RESCUE_REBOUND_TRIGGER_PCT)
                                rounds_detail_lines.append(
                                    f"  • {r_label}: {reb_price:.2f}(🛟구제 반등선 {RESCUE_REBOUND_TRIGGER_PCT*100:+.0f}%) (매수가 {b_price:.2f}{force_sell_str})"
                                )
                            else:
                                be_price = b_price * (1.0 + STEPDOWN_BREAKEVEN_PCT)
                                rounds_detail_lines.append(
                                    f"  • {r_label}: {be_price:.2f}(🛟구제 본전선 +{STEPDOWN_BREAKEVEN_PCT*100:.1f}%) (매수가 {b_price:.2f}{force_sell_str})"
                                )
                        elif not r_allow_stage2:
                            dyn_t = b_price * (1.0 + r_target_pct)
                            rounds_detail_lines.append(
                                f"  • {r_label}: {dyn_t:.2f}(본전구간 +{r_target_pct*100:.1f}%) (매수가 {b_price:.2f}{force_sell_str})"
                            )
                        else:
                            rounds_detail_lines.append(
                                f"  • {r_label}: {t_price:.2f} (매수가 {b_price:.2f}{force_sell_str})"
                            )

        remaining_summary = f"{remaining}개 (실매수 {real_cnt}개 / 더미 {dummy_cnt}개)" if dummy_cnt > 0 else f"{remaining}개"
        pool_bal_disp = get_offset_pool(stock_code)
        pool_footer = f"\n🏦 구제 적립금 잔액: ${pool_bal_disp:.2f} USDT" if (pool_bal_disp > 0 or has_any_rescue) else ""
        if ENABLE_CRASH_DUMMY_BUY:
            cur_crash_s = get_crash_dummy_streak(stock_code)
            if cur_crash_s > 0:
                pool_footer += f"\n🛡️ 급락 더미 방어 상태: {format_crash_streak(cur_crash_s, compact=False)}"
        if ENABLE_SHORT_STRATEGY:
            _st_now = load_round_state().get(stock_code, {})
            _sw_on = bool(_st_now.get("short_switch_active", False))
            _sw_cap = bool(_st_now.get("short_switch_max_cap_blocked", False))
            _sr_dict = _st_now.get("short_rounds", {})
            _sr_real = sum(1 for rv in _sr_dict.values() if not rv.get("is_dummy"))
            _sr_dum = sum(1 for rv in _sr_dict.values() if rv.get("is_dummy"))
            _sw_txt = "상한차단(>13차)" if _sw_cap else ("ON" if _sw_on else "OFF")
            _sr_txt = f" | 보유 숏: 실{_sr_real}/더미{_sr_dum}" if (_sr_real + _sr_dum) > 0 else ""
            pool_footer += f"\n{'🟡' if _sw_cap else ('🟢' if _sw_on else '🔴')} 오사떨팔(Short) 스위치: {_sw_txt}{_sr_txt}"
        rounds_detail_str = ("\n🎯 차수별 매도 기준가:\n" + "\n".join(rounds_detail_lines) + pool_footer) if rounds_detail_lines else pool_footer

        # 1) 매일 1회 일일 매수 점검 턴 (평일 15:56 ET [썸머타임 자동 반영] 또는 force_buy):
        #    사용자 요청에 따라 매도 점검 결과(매도 없음)와 매수 결과를 순차적으로 항상 전송
        if is_daily_buy_turn:
            # 매수 메시지와 일관성을 위해 가능하면 LS 현재가 조회 시도, 실패 시 선물 현재가 사용
            disp_price = current_price
            try:
                ls_curr = LsiUS.GetCurrentPrice(stock_code)
                if ls_curr is not None and not _값이_비정상(ls_curr):
                    disp_price = float(ls_curr)
            except Exception:
                pass

            msg = (
                f"⏸️ {stock_code} 매도 없음\n"
                f"🔹 이유: 목표가 미도달 & 구제모드 대기\n"
                f"📈 현재가(LS): {disp_price:.2f}\n"
                f"🧾 미매도 보유 차수: {remaining_summary}"
                f"{rounds_detail_str}"
            )
            telegram_alert.SendMessage(msg)
            print(f"[매도 점검] {stock_code} 매도 없음 알림 발송 (일일 매수 점검 턴 / 잔여 {remaining}개)")
        # 2) 그 외 일반 시간대의 정기 브리핑 (STAGE2_BRIEFING_INTERVAL_HOURS > 0일 때만, 2단계 추세추종 차수 1개 이상 보유 시 발송):
        elif STAGE2_BRIEFING_INTERVAL_HOURS > 0 and now_et.minute == DAILY_CHECK_ET_MINUTE and (now_et.hour - DAILY_CHECK_ET_HOUR) % STAGE2_BRIEFING_INTERVAL_HOURS == 0:
            latest_state = load_round_state()
            latest_rounds = latest_state.get(stock_code, {}).get("rounds", {})
            stage2_cnt = sum(1 for r in latest_rounds.values() if r.get("stage") == 2)
            if stage2_cnt > 0:
                msg = (
                    f"⏸️ {stock_code} 매도 현황 브리핑 (정기)\n"
                    f"🔹 상태: 목표가 미도달 & 2단계 추세 유지 중\n"
                    f"📈 현재가(LS): {current_price:.2f}\n"
                    f"🧾 미매도 보유 차수: {remaining_summary} (2단계 추세추종: {stage2_cnt}개)"
                    f"{rounds_detail_str}"
                )
                telegram_alert.SendMessage(msg)
            else:
                print(f"[매도 없음] {stock_code} (2단계 추세추종 0개로 {STAGE2_BRIEFING_INTERVAL_HOURS}시간 정기 브리핑 생략 / 잔여 {remaining}개)")
        else:
            print(f"[매도 없음] {stock_code} (목표가 미도달 or 2단계 홀딩 중 / 잔여 {remaining}개)")

    매매기록저장(df)
    _sync_bot_state_to_sheet(exchange, symbol, stock_code, ma_status=(is_ma5_broken, prev_close_4h, ma5_4h))
    return bool(sell_orders or partial_sell_events or offset_events)


# =========================
# ✅ 봇 상태 동기화 & 매수 기록
# =========================
def _sync_bot_state_to_sheet(exchange, symbol, stock_code, ma_status=None):
    try:
        latest_state = load_round_state()
        latest_stock_state = latest_state.get(stock_code, {})
        latest_rounds = latest_stock_state.get("rounds", {})
        latest_short_rounds = latest_stock_state.get("short_rounds", {})
        has_stage2_now = any(r.get("stage") == 2 for r in latest_rounds.values())
        rescue_cnt = sum(1 for r in latest_rounds.values() if r.get("rescue_mode") and not r.get("is_dummy"))
        real_rounds_cnt = sum(1 for r in latest_rounds.values() if not r.get("is_dummy"))
        dummy_rounds_cnt = sum(1 for r in latest_rounds.values() if r.get("is_dummy"))
        crash_dummy_rounds_cnt = sum(
            1 for r in latest_rounds.values()
            if r.get("is_dummy") and _clean_dummy_reason(r.get("dummy_reason", "")).startswith("급락더미")
        )
        funds_dummy_rounds_cnt = max(0, int(dummy_rounds_cnt) - int(crash_dummy_rounds_cnt))
        brake_rounds_cnt = int(real_rounds_cnt) + int(funds_dummy_rounds_cnt)
        max_crash_s = get_crash_dummy_max_streak()

        short_real_rounds_cnt = sum(1 for r in latest_short_rounds.values() if not r.get("is_dummy"))
        short_dummy_rounds_cnt = sum(1 for r in latest_short_rounds.values() if r.get("is_dummy"))
        short_surge_dummy_rounds_cnt = sum(
            1 for r in latest_short_rounds.values()
            if r.get("is_dummy") and _clean_dummy_reason(r.get("dummy_reason", "")).startswith("급등더미")
        )
        short_funds_dummy_rounds_cnt = max(0, int(short_dummy_rounds_cnt) - int(short_surge_dummy_rounds_cnt))
        short_brake_rounds_cnt = int(short_real_rounds_cnt) + int(short_funds_dummy_rounds_cnt)

        if ma_status is None:
            is_ma5_broken, prev_close_4h, ma5_4h = get_trend_ma_status(exchange, symbol)
        else:
            is_ma5_broken, prev_close_4h, ma5_4h = ma_status
        sheet_logger.log_bot_state({
            "symbol": symbol,
            "stock_code": stock_code,
            "updated_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"),
            "offset_pool_usdt": round(_safe_nonneg_float(latest_stock_state.get("offset_pool_usdt", 0.0), 0.0), 4),
            "rescue_rounds_cnt": int(rescue_cnt),
            "real_rounds_cnt": int(real_rounds_cnt),
            "dummy_rounds_cnt": int(dummy_rounds_cnt),
            "funds_dummy_rounds_cnt": int(funds_dummy_rounds_cnt),
            "crash_dummy_rounds_cnt": int(crash_dummy_rounds_cnt),
            "brake_rounds_cnt": int(brake_rounds_cnt),
            "enable_crash_dummy_buy": bool(ENABLE_CRASH_DUMMY_BUY),
            "crash_dummy_streak": int(get_crash_dummy_streak(stock_code)),
            "crash_dummy_max": int(max_crash_s),
            "crash_dummy_unlimited": bool(max_crash_s == 0),
            "enable_short_strategy": bool(ENABLE_SHORT_STRATEGY),
            "short_switch_active": bool(latest_stock_state.get("short_switch_active", False)),
            "short_switch_max_cap_blocked": bool(latest_stock_state.get("short_switch_max_cap_blocked", False)),
            "short_real_rounds_cnt": int(short_real_rounds_cnt),
            "short_dummy_rounds_cnt": int(short_dummy_rounds_cnt),
            "short_funds_dummy_rounds_cnt": int(short_funds_dummy_rounds_cnt),
            "short_surge_dummy_rounds_cnt": int(short_surge_dummy_rounds_cnt),
            "short_brake_rounds_cnt": int(short_brake_rounds_cnt),
            "enable_short_surge_dummy": bool(ENABLE_SHORT_SURGE_DUMMY),
            "short_surge_dummy_streak": int(get_short_surge_dummy_streak(stock_code)),
            "short_contributed_pool_usdt": round(_safe_nonneg_float(latest_stock_state.get("short_contributed_pool_usdt", 0.0), 0.0), 4),
            "trend_riding": {
                "active": bool(prev_close_4h > 0 and not is_ma5_broken),
                "stage2_active": bool(has_stage2_now),
                "prev_close_4h": round(float(prev_close_4h), 4),
                "ma5_4h": round(float(ma5_4h), 4),
                "timeframe": TREND_TIMEFRAME,
                "ma_period": TREND_MA_PERIOD,
                "ma_buffer_pct": TREND_MA_BUFFER_PCT,
                "ma_intrabar_emergency_pct": TREND_MA_INTRABAR_EMERGENCY_PCT,
                "stage1_partial_sell_pct": STAGE1_PARTIAL_SELL_PCT,
            },
            "rounds": latest_rounds,
            "short_rounds": latest_short_rounds,
        }, strategy_name="떨사오팔")
    except Exception as e:
        print(f"⚠️ [STATE_SYNC] 떨사오팔 상태 동기화 오류(무시): {e}")


def 매수기록(stock_code, round_number, buy_price, quantity, high_drop_condition, is_dummy=False, dummy_reason="", crash_cycle_active=False):
    df = 매매기록불러오기()
    buy_date = datetime.now(KST).strftime("%Y-%m-%d")
    clean_reason = _clean_dummy_reason(dummy_reason) if is_dummy else ""

    new_data = {
        "차수": round_number,
        "날짜": buy_date,
        "종목": stock_code,
        "포지션": "LONG",
        "매수가": buy_price,
        "수량": quantity,
        "고점대비하락조건": high_drop_condition,
        "매도가": None,
        "매도일": None,
        "매도수량": None,
        "더미여부": bool(is_dummy),
        "더미사유": clean_reason,
    }

    df = pd.concat([df, pd.DataFrame([new_data])], ignore_index=True)
    df["더미여부"] = df["더미여부"].apply(_to_bool_safe)
    if "더미사유" in df.columns:
        df["더미사유"] = df["더미사유"].apply(_clean_dummy_reason)
    매매기록저장(df)

    # 차수별 상태 파일 등록 (새로운 매수는 1단계로 진입) 후 매수가 내림차순 1~N차 정렬 동기화
    target_price = float(buy_price) * (1.0 + SELL_PROFIT_PCT)
    update_round_stage(
        stock_code,
        round_number,
        stage=1,
        preservation_line=target_price,
        target_price=target_price,
        buy_price=float(buy_price),
        quantity=float(quantity),
        initial_quantity=float(quantity),
        part1_sold_qty=0.0,
        buy_date=buy_date,
        part1_pool_saved_ratio=0.0,
        rescue_mode=False,
        deep_loss_seen=False,
        rescue_stage2=False,
        offset_sold_qty=0.0,
        offset_sold_proceeds=0.0,
        offset_used_usdt=0.0,
        offset_count=0,
        is_dummy=bool(is_dummy),
        dummy_reason=clean_reason,
        crash_cycle_active=bool(is_dummy and _is_crash_dummy_reason(clean_reason) and crash_cycle_active),
    )
    sync_round_state_from_excel(df, stock_code)
    reason_tag = f"[{clean_reason}] " if clean_reason else ("[더미] " if is_dummy else "")
    print(f"{stock_code} {round_number}차 {reason_tag}매수 기록 및 상태(1단계) 등록 완료 - 매수가: {buy_price}, 수량: {quantity}, 고점대비하락조건: {high_drop_condition}")


def _record_dummy_buy(
    exchange,
    symbol,
    stock_code,
    next_round,
    adjusted_investment,
    invest_money,
    open_price,
    current_price,
    highest_price,
    high_drop_condition,
    effective_buy_drop_pct,
    heavy_hold_note,
    shortage_reason,
    available_usdt=None,
    precomputed_price=None,
    precomputed_amount=None,
    dummy_kind="FUNDS",
    crash_seq=0,
    crash_max=0,
    prev_close=None,
    buy_reason_str=None,
):
    if precomputed_price is not None and float(precomputed_price) > 0:
        dummy_price = float(precomputed_price)
    else:
        try:
            dummy_price = float(get_current_futures_price(exchange, symbol))
        except Exception:
            dummy_price = float(current_price)

    if precomputed_amount is not None and float(precomputed_amount) > 0:
        dummy_qty = float(precomputed_amount)
    else:
        dummy_qty = _safe_dummy_amount(exchange, symbol, adjusted_investment, dummy_price)

    is_crash_dummy = (str(dummy_kind).upper() == "CRASH")
    crash_max_norm = int(crash_max) if int(crash_max or 0) > 0 else 0
    crash_label = format_crash_streak(crash_seq, crash_max_norm, compact=True)
    dummy_reason_str = f"급락더미({crash_label})" if is_crash_dummy else "잔고부족"

    매수기록(
        stock_code,
        next_round,
        dummy_price,
        dummy_qty,
        high_drop_condition,
        is_dummy=True,
        dummy_reason=dummy_reason_str,
        crash_cycle_active=is_crash_dummy,
    )

    drop_rate = 0.0
    if highest_price and highest_price > 0:
        drop_rate = (highest_price - current_price) / highest_price * 100.0

    invest_suffix = f" → 증액({HIGH_DROP_INVEST_MULTIPLIER:.1f}배) 적용" if high_drop_condition else ""
    cond_desc = buy_reason_str if buy_reason_str else f"현재가 ≤ 시가×{(1.0-effective_buy_drop_pct):.3f}"
    prev_str = f" | 📅 전일종가: {float(prev_close):.2f}" if (prev_close is not None and float(prev_close) > 0) else ""

    if is_crash_dummy:
        if crash_max_norm <= 0:
            next_guide = (
                f"💡 [방식 2 안내] 무제한 급락 방어 모드 적용 중입니다. "
                f"다음 매수 신호 당일에도 급락 지속 시 추가 더미로 방어하며, 급락이 진정된 일반 하락 시 즉시 실매수로 전환합니다."
            )
        elif int(crash_seq) < crash_max_norm:
            next_guide = (
                f"💡 [방식 2 안내] 다음 매수 신호 당일에도 급락 조건 충족 시 {int(crash_seq)+1}/{crash_max_norm}차 더미로 방어하며, "
                f"급락이 진정된 일반 하락 시에는 즉시 실매수로 전환합니다."
            )
        else:
            next_guide = (
                f"💡 [방식 2 안내] 전략적 급락 더미 {crash_max_norm}/{crash_max_norm}회 방어를 완료했습니다. "
                f"다음 매수 신호부터는 실매수를 정상 재개합니다."
            )
        msg = (
            f"👻🛡️ [급락 방어 → 전략적 더미 매수 ({crash_label})] 떨사오팔 {stock_code} {next_round}차(더미)\n"
            f"🔹 급락 사유: {shortage_reason}\n"
            f"🔹 매수 조건: {cond_desc}"
            f"{' + 고점 대비 하락조건 충족' if high_drop_condition else ''}{heavy_hold_note}\n"
            f"📈 시가(LS): {open_price:.2f}{prev_str} | 💲 현재가(LS): {current_price:.2f} | 📉 가상 매수가(Bitget): {dummy_price:.4f}\n"
            f"💵 기준 투자금(가상): {invest_money}{invest_suffix}\n"
            f"📊 가상 수량: {dummy_qty}주\n"
            f"📅 매수일: {datetime.now(KST).strftime('%Y-%m-%d')}\n"
            f"📊 고점 대비 낙폭률(LS): {drop_rate:.2f}%\n"
            f"{next_guide}\n"
            f"👻 실제 Bitget 주문은 나가지 않았으며, 실제 투자금·손익차트·구제적립금·브레이크 카운트(10/15개)에는 반영되지 않습니다."
        )
        sheet_note = f"[더미 매수|급락방어 {crash_label}] {shortage_reason} (고점낙폭 {drop_rate:.2f}%)"
    else:
        bal_line = (
            f"💰 가용 잔고: {available_usdt:.2f} USDT (필요 약 {adjusted_investment:.1f} USDT)\n"
            if available_usdt is not None and available_usdt >= 0
            else f"💵 필요 투자금: 약 {adjusted_investment:.1f} USDT\n"
        )
        msg = (
            f"👻 [보유금 부족 → 더미 매수 기록] 떨사오팔 {stock_code} {next_round}차(더미)\n"
            f"🔹 사유: {shortage_reason}\n"
            f"🔹 매수 조건: {cond_desc}"
            f"{' + 고점 대비 하락조건 충족' if high_drop_condition else ''}{heavy_hold_note}\n"
            f"{bal_line}"
            f"📈 시가(LS): {open_price:.2f}{prev_str} | 💲 현재가(LS): {current_price:.2f} | 📉 가상 매수가(Bitget): {dummy_price:.4f}\n"
            f"💵 기준 투자금(가상): {invest_money}{invest_suffix}\n"
            f"📊 가상 수량: {dummy_qty}주\n"
            f"📅 매수일: {datetime.now(KST).strftime('%Y-%m-%d')}\n"
            f"📊 고점 대비 낙폭률(LS): {drop_rate:.2f}%\n"
            f"💡 실제 Bitget 주문은 나가지 않았으며, 실제 투자금·손익차트·구제적립금에는 반영되지 않고 매매 원리만 동일 적용됩니다."
        )
        sheet_note = f"[더미 매수] {shortage_reason} (낙폭률 {drop_rate:.2f}%)"

    telegram_alert.SendMessage(msg)

    sheet_logger.log_trade(
        action="BUY",
        symbol=symbol,
        level=f"더미 {next_round}차",
        price=dummy_price,
        amount=dummy_qty,
        event="BUY_DUMMY",
        side="LONG",
        is_dummy=True,
        note=sheet_note,
    )
    _sync_bot_state_to_sheet(exchange, symbol, stock_code)
    return True


# =========================
# ✅ 매수 체크
#    데이터=LS / 주문=Bitget 선물
# =========================
def 매수체크(exchange, symbol, stock_code, default_invest_money, ohlcv=None):
    df = 매매기록불러오기()
    sync_round_state_from_excel(df, stock_code)
    stock_data = df[(df["종목"] == stock_code) & (df["포지션"].apply(_norm_position_side) == "LONG")]

    # ✅ 당일(KST 기준) 이미 매수한 이력이 있는지 사전 점검 (5분 크론탭 급락 시 연속 매수 원천 차단)
    today_str = datetime.now(KST).strftime("%Y-%m-%d")
    if not stock_data.empty and "날짜" in stock_data.columns:
        bought_today = stock_data[stock_data["날짜"].astype(str).str.startswith(today_str)]
        if not bought_today.empty:
            rounds_bought = bought_today["차수"].tolist()
            print(f"⏸️ [당일 매수 완료] {stock_code}는 오늘({today_str}) 이미 {rounds_bought}차 매수가 완료되었습니다. (추가 매수 차단)")
            return False

    active_rows = stock_data[stock_data["매도가"].isna()] if not stock_data.empty else pd.DataFrame()
    breakdown = count_active_round_breakdown(active_rows)
    active_cnt = breakdown["total_cnt"]
    real_cnt = breakdown["real_cnt"]
    dummy_cnt = breakdown["dummy_cnt"]
    funds_dummy_cnt = breakdown["funds_dummy_cnt"]
    crash_dummy_cnt = breakdown["crash_dummy_cnt"]
    brake_cnt = breakdown["brake_cnt"]

    next_round = 가능다음차수(stock_data) if not stock_data.empty else 1
    if next_round is None:
        hold_parts = [f"실매수 {real_cnt}개"]
        if funds_dummy_cnt > 0:
            hold_parts.append(f"잔고더미 {funds_dummy_cnt}개")
        if crash_dummy_cnt > 0:
            hold_parts.append(f"급락더미 {crash_dummy_cnt}개[브레이크 제외]")
        hold_breakdown = f" ({' / '.join(hold_parts)})" if (dummy_cnt > 0) else ""
        msg = (
            f"⏸️ [최대 보유 차수 제한] {stock_code} 매수 보류\n"
            f"🔹 사유: 브레이크 기준 보유 차수({brake_cnt}개 / 전체 {active_cnt}개{hold_breakdown})가 상한({MAX_ACTIVE_ROUNDS}개)에 도달했습니다.\n"
            f"💡 기존 차수 익절 또는 구제 상계 완결로 보유 차수가 줄어들면 자동 매수를 재개합니다."
        )
        telegram_alert.SendMessage(msg)
        print(f"⏸️ [매수 보류 - 최대 차수 상한] 브레이크 {brake_cnt}개 (전체 {active_cnt}개) >= {MAX_ACTIVE_ROUNDS}개")
        return False

    is_heavy_hold = brake_cnt >= HEAVY_HOLD_ROUND_THRESHOLD
    effective_buy_drop_pct = HEAVY_HOLD_BUY_DROP_PCT if is_heavy_hold else BUY_DROP_PCT
    effective_prev_close_buy_drop_pct = HEAVY_HOLD_PREV_CLOSE_BUY_DROP_PCT if is_heavy_hold else BUY_PREV_CLOSE_DROP_PCT
    heavy_hold_note = (
        f" [과부하 방어: 브레이크 {brake_cnt}개 → 시가 -{effective_buy_drop_pct*100:.1f}% / 전일비 -{effective_prev_close_buy_drop_pct*100:.1f}% 강화]"
        if is_heavy_hold
        else ""
    )

    invest_money = 투자금시트_초기화_및_불러오기(stock_code, default_invest_money)

    # ✅ 데이터는 LS
    current_price = LsiUS.GetCurrentPrice(stock_code)
    if ohlcv is None:
        ohlcv = LsCommon.GetOhlcv("US", stock_code)
    open_price = ohlcv["open"].iloc[-1]
    prev_close = extract_prev_close_safe(ohlcv)

    highest_price = 과거_고점찾기(stock_code, ohlcv)
    high_drop_condition = (highest_price - current_price) / highest_price >= HIGH_DROP_THRESHOLD if highest_price else False
    cur_crash_streak = get_crash_dummy_streak(stock_code)
    max_crash_streak = get_crash_dummy_max_streak()
    under_crash_limit = (max_crash_streak == 0) or (cur_crash_streak < max_crash_streak)

    buy_eval = evaluate_buy_condition(
        open_price=open_price,
        current_price=current_price,
        prev_close=prev_close,
        open_drop_pct=effective_buy_drop_pct,
        prev_close_drop_pct=effective_prev_close_buy_drop_pct,
        direction_filter=BUY_DAILY_DIRECTION_FILTER,
    )

    if buy_eval["is_met"]:
        adjusted_investment = invest_money * HIGH_DROP_INVEST_MULTIPLIER if high_drop_condition else invest_money

        # ✅ [방안 A - 방식 2] 급락률 트리거 당일 즉시 판정 및 전략적 더미 매수 (0 = 무제한, N > 0 = 최대 N회)
        is_crash, crash_reason_str, _, _ = evaluate_crash_trigger(open_price, current_price, prev_close)
        skip_crash_dummy = bool(CRASH_DUMMY_SKIP_ON_HIGH_DROP and high_drop_condition)
        if ENABLE_CRASH_DUMMY_BUY and (not skip_crash_dummy) and is_crash and under_crash_limit:
            new_streak = cur_crash_streak + 1
            new_lbl = format_crash_streak(new_streak, max_crash_streak, compact=True)
            print(
                f"[전략적 급락 더미 매수 ({new_lbl})] {stock_code} {crash_reason_str} -> 실주문 생략 및 더미 차수 기록"
            )
            set_crash_dummy_streak(stock_code, new_streak, reason=f"급락더미 {new_lbl} 기록")
            return _record_dummy_buy(
                exchange=exchange,
                symbol=symbol,
                stock_code=stock_code,
                next_round=next_round,
                adjusted_investment=adjusted_investment,
                invest_money=invest_money,
                open_price=open_price,
                current_price=current_price,
                highest_price=highest_price,
                high_drop_condition=high_drop_condition,
                effective_buy_drop_pct=effective_buy_drop_pct,
                heavy_hold_note=heavy_hold_note,
                shortage_reason=crash_reason_str,
                available_usdt=None,
                dummy_kind="CRASH",
                crash_seq=new_streak,
                crash_max=max_crash_streak,
                prev_close=prev_close,
                buy_reason_str=buy_eval["reason_summary"],
            )

        crash_resume_note = ""
        if ENABLE_CRASH_DUMMY_BUY and cur_crash_streak > 0:
            cur_lbl = format_crash_streak(cur_crash_streak, max_crash_streak, compact=True)
            if max_crash_streak > 0 and cur_crash_streak >= max_crash_streak:
                crash_resume_note = f" [급락더미 {cur_lbl} 소진 완료 → 실매수 재개]"
            elif not is_crash:
                crash_resume_note = f" [당일 급락 진정(더미 {cur_lbl} 종료) → 즉시 실매수 전환]"

        # ✅ 보유금(가용 USDT) 사전 점검 → 부족 시 더미 매수 차수 기록
        available_usdt = get_available_usdt(exchange)
        if 0 <= available_usdt < adjusted_investment:
            shortage_msg = f"비트겟 선물 가용 USDT 부족 ({available_usdt:.2f} < {adjusted_investment:.1f} USDT)"
            print(f"[더미 매수 전환 - 보유금 부족] 가용={available_usdt:.2f} USDT < 필요={adjusted_investment:.1f} USDT")
            reset_crash_dummy_cycle(stock_code, reason="실매수 차례 잔고부족 더미 대체로 급락더미 사이클 초기화")
            return _record_dummy_buy(
                exchange=exchange,
                symbol=symbol,
                stock_code=stock_code,
                next_round=next_round,
                adjusted_investment=adjusted_investment,
                invest_money=invest_money,
                open_price=open_price,
                current_price=current_price,
                highest_price=highest_price,
                high_drop_condition=high_drop_condition,
                effective_buy_drop_pct=effective_buy_drop_pct,
                heavy_hold_note=heavy_hold_note,
                shortage_reason=shortage_msg,
                available_usdt=available_usdt,
                prev_close=prev_close,
                buy_reason_str=buy_eval["reason_summary"],
            )

        # ✅ 주문은 Bitget 선물 (USDT ÷ 선물가), 엑셀엔 실체결값 저장(매수가=실체결가)
        futures_price = get_current_futures_price(exchange, symbol)
        amount = usdt_to_amount(exchange, symbol, adjusted_investment, futures_price)

        # ✅ 주문 실행 및 잔고부족 예외 안전 처리 (사후 방어 → 부족 시 더미 매수 기록)
        try:
            order, order_price = place_open_long(exchange, symbol, amount)
        except ccxt.InsufficientFunds as e:
            print(f"[더미 매수 전환 - 거래소 증거금 부족] {e}")
            reset_crash_dummy_cycle(stock_code, reason="실매수 차례 거래소 증거금 부족 더미 대체로 급락더미 사이클 초기화")
            return _record_dummy_buy(
                exchange=exchange,
                symbol=symbol,
                stock_code=stock_code,
                next_round=next_round,
                adjusted_investment=adjusted_investment,
                invest_money=invest_money,
                open_price=open_price,
                current_price=current_price,
                highest_price=highest_price,
                high_drop_condition=high_drop_condition,
                effective_buy_drop_pct=effective_buy_drop_pct,
                heavy_hold_note=heavy_hold_note,
                shortage_reason="거래소 증거금 부족(InsufficientFunds)",
                available_usdt=available_usdt,
                precomputed_price=futures_price,
                precomputed_amount=amount,
                prev_close=prev_close,
                buy_reason_str=buy_eval["reason_summary"],
            )
        except ccxt.ExchangeError as e:
            err_str = str(e).lower()
            if any(k in err_str for k in ["margin", "balance", "fund", "insufficient", "40754", "40762"]):
                print(f"[더미 매수 전환 - 비트겟 증거금 에러] {e}")
                reset_crash_dummy_cycle(stock_code, reason="실매수 차례 거래소 증거금 오류 더미 대체로 급락더미 사이클 초기화")
                return _record_dummy_buy(
                    exchange=exchange,
                    symbol=symbol,
                    stock_code=stock_code,
                    next_round=next_round,
                    adjusted_investment=adjusted_investment,
                    invest_money=invest_money,
                    open_price=open_price,
                    current_price=current_price,
                    highest_price=highest_price,
                    high_drop_condition=high_drop_condition,
                    effective_buy_drop_pct=effective_buy_drop_pct,
                    heavy_hold_note=heavy_hold_note,
                    shortage_reason=f"거래소 증거금 부족 오류 ({e})",
                    available_usdt=available_usdt,
                    precomputed_price=futures_price,
                    precomputed_amount=amount,
                    prev_close=prev_close,
                    buy_reason_str=buy_eval["reason_summary"],
                )
            raise

        print("[매수주문]", order)

        fallback_buy = float(order_price) if order_price is not None else float(futures_price)
        order_id = order.get("id") if isinstance(order, dict) else None
        if order_id:
            filled_ok, _ = wait_order_filled(exchange, order_id, symbol)
            if not filled_ok and USE_LIMIT_ORDER:
                cancel_order_safe(exchange, order_id, symbol)
                telegram_alert.SendMessage(f"⚠️ 떨사오팔(Bitget) {stock_code} {next_round}차 매수 지정가 미체결 → 취소")
                return False

        # ★ 비트겟 실제 체결가/수량
        real_buy_price, real_buy_qty, _ = 체결가_조회(exchange, symbol, order, fallback_buy, amount)
        buy_amt = real_buy_qty

        reset_crash_dummy_cycle(stock_code, reason="실매수 정상 체결 완료로 급락더미 사이클 초기화")

        매수기록(stock_code, next_round, real_buy_price, buy_amt, high_drop_condition, is_dummy=False, dummy_reason="")

        drop_rate = 0.0
        if highest_price and highest_price > 0:
            drop_rate = (highest_price - current_price) / highest_price * 100.0

        invest_suffix = f" → 증액({HIGH_DROP_INVEST_MULTIPLIER:.1f}배) 적용" if high_drop_condition else ""
        prev_str = f" | 📅 전일종가: {float(prev_close):.2f}" if (prev_close is not None and float(prev_close) > 0) else ""

        msg = (
            f"🟢 떨사오팔 일반전략 {stock_code} {next_round}차 매수 실행\n"
            f"🔹 매수 사유: {buy_eval['reason_summary']}"
            f"{' + 고점 대비 하락조건 충족' if high_drop_condition else ''}{heavy_hold_note}{crash_resume_note}\n"
            f"📈 시가(LS): {open_price:.2f}{prev_str} | 💲 현재가(LS): {current_price:.2f} | 📉 매수체결가(Bitget): {real_buy_price:.4f}\n"
            f"💵 투자금(종목별, 정수): {invest_money}{invest_suffix}\n"
            f"📊 주문 수량: {buy_amt}주\n"
            f"📅 매수일: {datetime.now(KST).strftime('%Y-%m-%d')}\n"
            f"📊 고점 대비 낙폭률(LS): {drop_rate:.2f}%"
        )
        telegram_alert.SendMessage(msg)

        # [구글 시트 체결 기록 전송 추가]
        sheet_logger.log_trade(
            action="BUY",
            symbol=symbol,
            level=f"{next_round}차",
            price=real_buy_price,
            amount=buy_amt,
            event="BUY",
            side="LONG",
            note=f"떨사 분할 매수 실행 ({buy_eval['reason_summary']}){crash_resume_note} (낙폭률 {drop_rate:.2f}%)"
        )
        _sync_bot_state_to_sheet(exchange, symbol, stock_code)

        return True

    else:
        price_items = [
            ("📈 시가(LS)", open_price),
            ("💲 현재가(LS)", current_price),
        ]
        if buy_eval["open_target"] is not None:
            price_items.append(("🎯 기준가①(시가)", buy_eval["open_target"]))
        if prev_close is not None and prev_close > 0:
            price_items.append(("📅 전일종가(LS)", float(prev_close)))
        if buy_eval["prev_close_target"] is not None:
            price_items.append(("🎯 기준가②(전일종가)", buy_eval["prev_close_target"]))

        # 가격 높은 순(내림차순) 정렬
        price_items.sort(key=lambda x: x[1], reverse=True)
        price_lines = "\n".join([f"{label}: {val:.2f}" for label, val in price_items])
        daily_chg_str = f", 전일비: {buy_eval['daily_change_pct']:+.2f}%" if buy_eval["daily_change_pct"] is not None else ""
        change_line = f"📊 변동률: 시가대비 {buy_eval['open_change_pct']:+.2f}%{daily_chg_str}"
        crash_status_line = (
            f"\n🛡️ 급락 더미 방어 상태: {format_crash_streak(cur_crash_streak, max_crash_streak, compact=False)}"
            if (ENABLE_CRASH_DUMMY_BUY and cur_crash_streak > 0)
            else ""
        )

        msg = (
            f"⏸️ {stock_code} 매수 보류\n"
            f"🔹 조건: {buy_eval['condition_formula']}{heavy_hold_note}\n"
            f"{price_lines}\n"
            f"{change_line}\n"
            f"메모: {buy_eval['reason_summary']} — 매수하지 않습니다.{crash_status_line}"
        )
        telegram_alert.SendMessage(msg)
        return False


# =========================
# ✅ 조건부 오사떨팔 (Short) 진입 기록 · 더미 · 청산 · 진입 로직
# =========================
def 숏진입기록(stock_code, round_number, entry_price, quantity, is_dummy=False, dummy_reason="", surge_cycle_active=False):
    df = 매매기록불러오기()
    buy_date = datetime.now(KST).strftime("%Y-%m-%d")
    clean_reason = _clean_dummy_reason(dummy_reason) if is_dummy else ""

    new_data = {
        "차수": round_number,
        "날짜": buy_date,
        "종목": stock_code,
        "포지션": "SHORT",
        "매수가": entry_price,
        "수량": quantity,
        "고점대비하락조건": False,
        "매도가": None,
        "매도일": None,
        "매도수량": None,
        "더미여부": bool(is_dummy),
        "더미사유": clean_reason,
    }

    df = pd.concat([df, pd.DataFrame([new_data])], ignore_index=True)
    df["더미여부"] = df["더미여부"].apply(_to_bool_safe)
    if "더미사유" in df.columns:
        df["더미사유"] = df["더미사유"].apply(_clean_dummy_reason)
    if "포지션" in df.columns:
        df["포지션"] = df["포지션"].apply(_norm_position_side)
    매매기록저장(df)

    short_target_price = float(entry_price) * (1.0 - SHORT_SELL_PROFIT_PCT)
    short_sl_price = (float(entry_price) * (1.0 + SHORT_HARD_STOP_LOSS_PCT)) if SHORT_HARD_STOP_LOSS_PCT > 0 else 0.0
    update_short_round_stage(
        stock_code,
        round_number,
        stage=1,
        preservation_line=short_target_price,
        target_price=short_target_price,
        stop_loss_price=short_sl_price,
        buy_price=float(entry_price),
        quantity=float(quantity),
        initial_quantity=float(quantity),
        part1_sold_qty=0.0,
        buy_date=buy_date,
        part1_pool_saved_ratio=0.0,
        is_dummy=bool(is_dummy),
        dummy_reason=clean_reason,
        surge_cycle_active=bool(is_dummy and _is_short_surge_dummy_reason(clean_reason) and surge_cycle_active),
    )
    sync_round_state_from_excel(df, stock_code)
    reason_tag = f"[{clean_reason}] " if clean_reason else ("[더미] " if is_dummy else "")
    print(f"{stock_code} 숏 {round_number}차 {reason_tag}진입 기록 및 상태(1단계) 등록 완료 - 진입가: {entry_price}, 수량: {quantity}")


def _record_dummy_short_entry(
    exchange,
    symbol,
    stock_code,
    next_round,
    short_invest_usdt,
    invest_money,
    open_price,
    current_price,
    shortage_reason,
    available_usdt=None,
    precomputed_price=None,
    precomputed_amount=None,
    dummy_kind="FUNDS",
    dummy_reason_override=None,
    surge_seq=0,
    surge_max=0,
    prev_close=None,
    entry_reason_str=None,
):
    if precomputed_price is not None and float(precomputed_price) > 0:
        dummy_price = float(precomputed_price)
    else:
        try:
            dummy_price = float(get_current_futures_price(exchange, symbol))
        except Exception:
            dummy_price = float(current_price)

    if precomputed_amount is not None and float(precomputed_amount) > 0:
        dummy_qty = float(precomputed_amount)
    else:
        dummy_qty = _safe_dummy_amount(exchange, symbol, short_invest_usdt, dummy_price)

    is_surge_dummy = (str(dummy_kind).upper() == "SURGE")
    surge_max_norm = int(surge_max) if int(surge_max or 0) > 0 else 0
    surge_label = format_short_surge_streak(surge_seq, surge_max_norm, compact=True)
    if dummy_reason_override:
        dummy_reason_str = str(dummy_reason_override)
    else:
        dummy_reason_str = f"급등더미({surge_label})" if is_surge_dummy else "잔고부족"

    숏진입기록(
        stock_code,
        next_round,
        dummy_price,
        dummy_qty,
        is_dummy=True,
        dummy_reason=dummy_reason_str,
        surge_cycle_active=is_surge_dummy,
    )

    cond_desc = entry_reason_str if entry_reason_str else f"현재가 ≥ 시가×{(1.0 + SHORT_BUY_RISE_PCT):.3f}"
    prev_str = f" | 📅 전일종가: {float(prev_close):.2f}" if (prev_close is not None and float(prev_close) > 0) else ""
    if is_surge_dummy:
        msg = (
            f"👻🛡️ [급등 방어 → 전략적 더미 숏 ({surge_label})] 오사떨팔 {stock_code} 숏 {next_round}차(더미)\n"
            f"🔹 급등 사유: {shortage_reason}\n"
            f"🔹 진입 조건: {cond_desc}\n"
            f"📈 시가(LS): {open_price:.2f}{prev_str} | 💲 현재가(LS): {current_price:.2f} | 📉 가상 진입가(Bitget): {dummy_price:.4f}\n"
            f"💵 기준 숏투자금(가상, {SHORT_INVEST_RATIO:.1f}배): {short_invest_usdt:.1f} USDT (롱 기본 {invest_money})\n"
            f"📊 가상 수량: {dummy_qty}주\n"
            f"👻 실제 Bitget 주문은 나가지 않았으며, 최대 숏 상한({SHORT_MAX_ACTIVE_ROUNDS}개)에도 포함되지 않습니다."
        )
        sheet_note = f"[더미 숏 진입|급등방어 {surge_label}] {shortage_reason}"
    else:
        bal_line = (
            f"💰 가용 잔고: {available_usdt:.2f} USDT (필요: 숏 {short_invest_usdt:.1f} + 롱예비금 {invest_money * max(0.0, float(SHORT_RESERVE_LONG_UNITS)):.1f} USDT)\n"
            if available_usdt is not None and available_usdt >= 0
            else f"💵 필요 숏투자금: 약 {short_invest_usdt:.1f} USDT\n"
        )
        msg = (
            f"👻 [잔고/예비금 보호 → 더미 숏 기록] 오사떨팔 {stock_code} 숏 {next_round}차(더미)\n"
            f"🔹 사유: {shortage_reason}\n"
            f"🔹 진입 조건: {cond_desc}\n"
            f"{bal_line}"
            f"📈 시가(LS): {open_price:.2f}{prev_str} | 💲 현재가(LS): {current_price:.2f} | 📉 가상 진입가(Bitget): {dummy_price:.4f}\n"
            f"💵 기준 숏투자금(가상): {short_invest_usdt:.1f} USDT | 📊 가상 수량: {dummy_qty}주\n"
            f"💡 남은 현금은 롱 바닥 실매수 총알로 우선 보존됩니다."
        )
        sheet_note = f"[더미 숏 진입] {shortage_reason}"

    telegram_alert.SendMessage(msg)

    sheet_logger.log_trade(
        action="BUY",
        symbol=symbol,
        level=f"더미 숏 {next_round}차",
        price=dummy_price,
        amount=dummy_qty,
        event="SHORT_OPEN_DUMMY",
        side="SHORT",
        is_dummy=True,
        note=sheet_note,
    )
    _sync_bot_state_to_sheet(exchange, symbol, stock_code)
    return True


def 숏청산체크(exchange, symbol, stock_code, default_invest_money, ohlcv=None, is_daily_buy_turn=False):
    """
    조건부 오사떨팔(Short) 청산 감시:
    - 5분 상시 감시: 장중 비상 하드손절(+15% 역행) & Stage 2 하락 추세추종(보존선 반등 / 1h 5MA 상향 돌파·비상)
    - 일일 점검 턴(15:56 ET): 20MA×1.02 추세전환 일괄청산 / 20일 타임컷 / 14~19일 본전(-0.2%) / 0~13일 -3.5% 분할익절+2단계 승격
    - 실숏 익절 수익은 물린/구제 롱 존재 시 offset_pool_usdt에 적립 후 즉시 execute_offset_rescue() 연동
    """
    if not ENABLE_SHORT_STRATEGY:
        return False

    df = 매매기록불러오기()
    state = sync_round_state_from_excel(df, stock_code)
    stock_all = df[df["종목"] == stock_code] if not df.empty else pd.DataFrame()
    short_data = stock_all[stock_all["포지션"].apply(_norm_position_side) == "SHORT"] if not stock_all.empty else pd.DataFrame()
    active_short = short_data[short_data["매도가"].isna()] if not short_data.empty else pd.DataFrame()
    if active_short.empty:
        return False

    current_price = get_current_futures_price(exchange, symbol)
    today = datetime.now(KST).date()
    current_invest_money = 투자금시트_초기화_및_불러오기(stock_code, default_invest_money)

    stock_state = state.get(stock_code, {})
    long_rounds_dict = stock_state.get("rounds", {})
    short_rounds_dict = stock_state.get("short_rounds", {})

    _, prev_close_1h, ma5_1h = get_trend_ma_status(exchange, symbol)
    is_short_ma_broken, is_short_ma_emergency, ma_up_cut, ma_emerg_up_cut, ma_emerg_ratio = evaluate_short_ma_break(
        current_price, prev_close_1h, ma5_1h
    )
    ma_align = extract_daily_ma_alignment(ohlcv, current_price=current_price)
    ma_fast = float(ma_align.get("ma_fast", 0.0) or 0.0)
    regime_exit_line = (ma_fast * float(SHORT_REGIME_EXIT_MA_MULT)) if (ma_fast > 0.0 and float(SHORT_REGIME_EXIT_MA_MULT or 0.0) > 0.0) else 0.0
    is_regime_exit = bool(is_daily_buy_turn and regime_exit_line > 0.0 and current_price >= regime_exit_line)

    close_orders = []
    partial_close_events = []

    for index, row in active_short.iterrows():
        try:
            buy_date = (
                row["날짜"].date()
                if isinstance(row["날짜"], pd.Timestamp)
                else datetime.strptime(str(row["날짜"])[:10], "%Y-%m-%d").date()
            )
        except Exception:
            print(f"[숏 청산 날짜 오류] {row.get('날짜')}")
            continue

        entry_price = float(row["매수가"])
        excel_quantity = float(row["수량"])
        round_number = int(row["차수"])
        held_days = (today - buy_date).days

        r_key = str(round_number)
        r_info = short_rounds_dict.get(r_key, {})
        is_dummy = _to_bool_safe(row.get("더미여부", False)) or bool(r_info.get("is_dummy", False))
        dummy_reason = _clean_dummy_reason(row.get("더미사유", "")) or _clean_dummy_reason(r_info.get("dummy_reason", ""))
        is_surge_dummy = bool(is_dummy and _is_short_surge_dummy_reason(dummy_reason))
        skip_stage2_for_surge = bool(SHORT_SURGE_DUMMY_SKIP_STAGE2 and is_surge_dummy)

        current_stage = int(r_info.get("stage", 1))
        target_price = entry_price * (1.0 - float(SHORT_SELL_PROFIT_PCT))
        preservation_line = float(r_info.get("preservation_line", target_price))
        initial_quantity = float(r_info.get("initial_quantity", excel_quantity) or excel_quantity)
        part1_sold_qty = float(r_info.get("part1_sold_qty", 0.0) or 0.0)
        quantity = float(r_info.get("quantity", max(0.0, initial_quantity - part1_sold_qty)) or max(0.0, initial_quantity - part1_sold_qty)) if part1_sold_qty > 0 else excel_quantity
        if quantity <= 0:
            continue

        dummy_tag = "[더미] " if is_dummy else ""

        # 1) 상시(5분 + 일일 공통) 최우선: 장중 비상 하드손절 (+15% 역행 시 즉시 100% 손절)
        if float(SHORT_HARD_STOP_LOSS_PCT or 0.0) > 0.0 and entry_price > 0.0:
            sl_price = entry_price * (1.0 + float(SHORT_HARD_STOP_LOSS_PCT))
            if current_price >= sl_price:
                reason_str = f"숏 비상 하드손절(+{float(SHORT_HARD_STOP_LOSS_PCT)*100:.1f}% 역행 터치: 현재가 {current_price:.2f} ≥ {sl_price:.2f})"
                print(f"{stock_code} 숏 {round_number}차 {dummy_tag}{reason_str} -> 즉시 전량 손절!")
                close_orders.append((index, quantity, current_price * 1.02, reason_str, entry_price, buy_date, round_number, "SHORT_STOP_LOSS", is_dummy))
                continue

        # 2) 일일 점검 턴: 하락 레짐 종료 (일봉 20MA × 1.02 상향 돌파 시 숏 일괄 청산)
        if is_regime_exit:
            reason_str = f"숏 레짐종료 청산(현재가 {current_price:.2f} ≥ {SHORT_BEAR_FAST_MA}MA×{SHORT_REGIME_EXIT_MA_MULT} = {regime_exit_line:.2f})"
            print(f"{stock_code} 숏 {round_number}차 {dummy_tag}{reason_str} -> 일괄 청산!")
            close_orders.append((index, quantity, current_price * 1.02, reason_str, entry_price, buy_date, round_number, "SHORT_REGIME_EXIT", is_dummy))
            continue

        # 3) 일일 점검 턴: 보유기한 타임컷 (20일 도달)
        if is_daily_buy_turn and int(SHORT_MAX_HOLD_DAYS or 0) > 0 and held_days >= int(SHORT_MAX_HOLD_DAYS):
            reason_str = f"숏 보유기간 상한 타임컷({int(SHORT_MAX_HOLD_DAYS)}일 경과, 보유 {held_days}일)"
            print(f"{stock_code} 숏 {round_number}차 {dummy_tag}{reason_str} -> 전량 정리!")
            close_orders.append((index, quantity, current_price * 1.02, reason_str, entry_price, buy_date, round_number, "SHORT_TIMECUT", is_dummy))
            continue

        # 4) 1단계 일일 점검 (0~13일 -3.5%, 14~19일 본전 -0.2%)
        if current_stage == 1:
            if is_daily_buy_turn:
                target_pct, allow_stage2, _, phase_label = get_short_target_profile(held_days)
                dynamic_target = entry_price * (1.0 - target_pct)
                if current_price <= dynamic_target:
                    if not allow_stage2:
                        reason_str = f"숏 본전 탈출 구간 도달(보유 {held_days}일, -{target_pct*100:.1f}%)"
                        close_orders.append((index, quantity, current_price * 1.02, reason_str, entry_price, buy_date, round_number, "SHORT_CLOSE", is_dummy))
                        continue

                    part1_ratio, part1_pct_str, rem_pct_str, part1_pct_val = get_stage1_partial_sell_config()
                    if skip_stage2_for_surge or is_short_ma_broken or is_short_ma_emergency or part1_ratio >= 1.0:
                        if skip_stage2_for_surge:
                            reason_str = f"급등더미 숏 1차 목표 도달(-{target_pct*100:.1f}%, 2단계 생략 즉시 청산)"
                        elif is_short_ma_broken:
                            reason_str = f"숏 1차 목표 도달 + {TREND_TIMEFRAME} {TREND_MA_PERIOD}MA 상향 돌파 즉시 익절(완성봉 {prev_close_1h:.2f} > {ma_up_cut:.2f})"
                        elif is_short_ma_emergency:
                            reason_str = f"숏 1차 목표 도달 + {TREND_TIMEFRAME} {TREND_MA_PERIOD}MA 실시간 급등 비상선(+{ma_emerg_ratio*100:.2f}%) 상회 익절({current_price:.2f} > {ma_emerg_up_cut:.2f})"
                        else:
                            reason_str = f"숏 1차 목표 도달 ({part1_pct_str} 전량 익절 설정)"
                        close_orders.append((index, quantity, current_price * 1.02, reason_str, entry_price, buy_date, round_number, "SHORT_CLOSE", is_dummy))
                        continue

                    part1_qty, rem_qty, can_split = (
                        split_stage1_sell_quantity(exchange, symbol, quantity, current_price, ratio=part1_ratio)
                        if part1_ratio > 0.0
                        else (0.0, float(quantity), False)
                    )
                    if can_split:
                        if is_dummy:
                            real_part1_price = float(current_price)
                            real_part1_qty = float(part1_qty)
                        else:
                            p_order, p_order_price = place_close_short(exchange, symbol, part1_qty)
                            fallback_part1 = float(p_order_price) if p_order_price is not None else float(current_price)
                            p_order_id = p_order.get("id") if isinstance(p_order, dict) else None
                            if p_order_id:
                                p_filled_ok, _ = wait_order_filled(exchange, p_order_id, symbol)
                                if not p_filled_ok and USE_LIMIT_ORDER:
                                    cancel_order_safe(exchange, p_order_id, symbol)
                                    telegram_alert.SendMessage(f"⚠️ 오사떨팔(Bitget) {stock_code} 숏 {round_number}차 1단계 분할청산 지정가 미체결 → 취소")
                                    continue
                            real_part1_price, real_part1_qty, _ = 체결가_조회(exchange, symbol, p_order, fallback_part1, part1_qty)

                        rem_qty = safe_amount_to_precision(exchange, symbol, max(0.0, float(quantity) - float(real_part1_qty)))
                        now_kst_str = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
                        part1_net_cover = float(real_part1_price) * (1.0 + SELL_FEE_RATE)
                        part1_profit_pct = ((entry_price - part1_net_cover) / entry_price) * 100.0 if entry_price > 0 else 0.0
                        part1_pnl = (entry_price - part1_net_cover) * float(real_part1_qty)
                        part1_fee = float(real_part1_price) * float(real_part1_qty) * SELL_FEE_RATE

                        part1_saved_ratio = 0.0
                        part1_pool_note = "\n👻 실제 주문 없음 (더미 숏 가상 분할익절)" if is_dummy else ""
                        if (not is_dummy) and ENABLE_OFFSET_RESCUE and part1_pnl > 0 and _has_long_rescue_or_underwater(long_rounds_dict, current_price):
                            save_ratio = max(0.0, min(1.0, float(SHORT_PROFIT_TO_OFFSET_RATIO)))
                            saved_amt = part1_pnl * save_ratio
                            if saved_amt > 0:
                                part1_saved_ratio = save_ratio
                                new_pool = add_offset_pool(stock_code, saved_amt)
                                add_short_contributed_pool(stock_code, saved_amt)
                                part1_pool_note = f"\n🏦 [숏→롱 구제 적립금] +${saved_amt:.2f} USDT (누적 ${new_pool:.2f} USDT)"

                        was_active_surge = _is_active_short_surge_dummy_round(r_info)
                        updated_info = update_short_round_stage(
                            stock_code,
                            round_number,
                            stage=2,
                            preservation_line=target_price,
                            target_price=target_price,
                            buy_price=entry_price,
                            quantity=rem_qty,
                            initial_quantity=initial_quantity,
                            part1_sold_qty=real_part1_qty,
                            part1_sold_price=real_part1_price,
                            part1_sold_pct=part1_pct_val,
                            part1_sold_at=now_kst_str,
                            part1_pool_saved_ratio=part1_saved_ratio,
                            is_dummy=is_dummy,
                            surge_cycle_active=(False if was_active_surge else None),
                        )
                        short_rounds_dict[r_key] = updated_info
                        partial_close_events.append((round_number, real_part1_qty, real_part1_price, rem_qty))
                        if was_active_surge:
                            decrement_short_surge_dummy_streak(stock_code, 1, reason=f"숏 {round_number}차 급등더미 1차 분할청산")

                        msg = (
                            f"{'👻🎯 [더미 숏] ' if is_dummy else '🎯 '}오사떨팔 {stock_code} 숏 {round_number}차 {part1_pct_str} 분할익절 & 2단계 승격\n"
                            f"🔹 1차 {'가상 ' if is_dummy else ''}청산: {real_part1_qty}주 @ {real_part1_price:.4f} (수익률 {part1_profit_pct:+.2f}%)\n"
                            f"🔹 잔여({rem_pct_str}): {rem_qty}주 → 2단계 하락 추세추종 (보존선 {target_price:.2f} × {SHORT_PRESERVATION_LINE_MULTIPLIER})"
                            f"{part1_pool_note}"
                        )
                        telegram_alert.SendMessage(msg)

                        sheet_logger.log_trade(
                            action="SELL",
                            symbol=symbol,
                            level=f"더미 숏 {round_number}차(1/2)" if is_dummy else f"숏 {round_number}차(1/2)",
                            price=real_part1_price,
                            amount=real_part1_qty,
                            fee=0.0 if is_dummy else part1_fee,
                            pnl=0.0 if is_dummy else part1_pnl,
                            pnl_pct=part1_profit_pct,
                            event="SHORT_CLOSE_DUMMY" if is_dummy else "SHORT_CLOSE",
                            side="SHORT",
                            is_dummy=is_dummy,
                            close_all=False,
                            note=f"숏 1단계 목표 도달 {part1_pct_str} 분할익절 (잔여 {rem_qty}주 2단계, 보존선 {target_price:.2f})",
                        )
                    else:
                        was_active_surge = _is_active_short_surge_dummy_round(r_info)
                        updated_info = update_short_round_stage(
                            stock_code,
                            round_number,
                            stage=2,
                            preservation_line=target_price,
                            target_price=target_price,
                            buy_price=entry_price,
                            quantity=quantity,
                            initial_quantity=initial_quantity,
                            is_dummy=is_dummy,
                            surge_cycle_active=(False if was_active_surge else None),
                        )
                        short_rounds_dict[r_key] = updated_info
                        if was_active_surge:
                            decrement_short_surge_dummy_streak(stock_code, 1, reason=f"숏 {round_number}차 급등더미 2단계 승격")
                        telegram_alert.SendMessage(
                            f"{'👻🎯 [더미 숏] ' if is_dummy else '🎯 '}오사떨팔 {stock_code} 숏 {round_number}차 1차 목표 도달 → 전량 2단계 추세추종 승격 (보존선 {target_price:.2f})"
                        )
                else:
                    print(f"{stock_code} 숏 {round_number}차 {dummy_tag}1단계 대기({phase_label}, 보유 {held_days}일): 현재가 {current_price:.2f} > 목표가 {dynamic_target:.2f}")

        # 5) 2단계: 하락 추세추종 (상시 5분 감시)
        elif current_stage == 2:
            if skip_stage2_for_surge:
                close_orders.append((index, quantity, current_price * 1.02, "급등더미 숏 2단계 생략 즉시 청산", entry_price, buy_date, round_number, "SHORT_CLOSE", is_dummy))
                continue

            pres_trigger = preservation_line * float(SHORT_PRESERVATION_LINE_MULTIPLIER)
            if current_price >= pres_trigger:
                reason_str = f"숏 최소이익 보존선 방어(현재가 {current_price:.2f} ≥ {preservation_line:.2f} × {SHORT_PRESERVATION_LINE_MULTIPLIER})"
                close_orders.append((index, quantity, current_price * 1.02, reason_str, entry_price, buy_date, round_number, "SHORT_CLOSE", is_dummy))
            elif is_short_ma_broken:
                reason_str = f"숏 하락추세 꺾임 익절({TREND_TIMEFRAME} 완성봉 {prev_close_1h:.2f} > {TREND_MA_PERIOD}MA 버퍼기준 {ma_up_cut:.2f})"
                close_orders.append((index, quantity, current_price * 1.02, reason_str, entry_price, buy_date, round_number, "SHORT_CLOSE", is_dummy))
            elif is_short_ma_emergency:
                reason_str = f"숏 실시간 급등 비상청산(현재가 {current_price:.2f} > {TREND_TIMEFRAME} {TREND_MA_PERIOD}MA 비상기준 {ma_emerg_up_cut:.2f}, +{ma_emerg_ratio*100:.2f}%)"
                close_orders.append((index, quantity, current_price * 1.02, reason_str, entry_price, buy_date, round_number, "SHORT_CLOSE", is_dummy))
            else:
                print(f"{stock_code} 숏 {round_number}차 {dummy_tag}2단계 하락추세 홀딩 중 (현재가 {current_price:.2f} < 보존선 {pres_trigger:.2f})")

    any_short_closed = False
    added_to_offset_pool = False

    for index, quantity, close_limit_fallback, close_reason, entry_price, buy_date, round_number, close_event, is_dummy in close_orders:
        r_key = str(round_number)
        r_info_before = short_rounds_dict.get(r_key, {})
        should_dec_surge = _is_active_short_surge_dummy_round(r_info_before)
        part1_qty_done = float(r_info_before.get("part1_sold_qty", 0.0) or 0.0)
        part1_price_done = r_info_before.get("part1_sold_price", None)

        if is_dummy:
            real_close_price = float(current_price)
            real_close_qty = float(quantity)
        else:
            order, order_price = place_close_short(exchange, symbol, quantity)
            print(f"[숏 청산주문 ({round_number}차)]", order)
            fallback_close = float(order_price) if order_price is not None else float(current_price)
            order_id = order.get("id") if isinstance(order, dict) else None
            if order_id:
                filled_ok, _ = wait_order_filled(exchange, order_id, symbol)
                if not filled_ok and USE_LIMIT_ORDER:
                    cancel_order_safe(exchange, order_id, symbol)
                    telegram_alert.SendMessage(f"⚠️ 오사떨팔(Bitget) {stock_code} 숏 {round_number}차 청산 지정가 미체결 → 취소")
                    continue
            real_close_price, real_close_qty, _ = 체결가_조회(exchange, symbol, order, fallback_close, quantity)

        entry_f = float(entry_price)
        has_part1 = (part1_qty_done > 0 and part1_price_done is not None and float(part1_price_done) > 0)
        p1_proceeds = (float(part1_price_done) * float(part1_qty_done)) if has_part1 else 0.0
        this_proceeds = float(real_close_price) * float(real_close_qty)
        total_closed_qty = (float(part1_qty_done) if has_part1 else 0.0) + float(real_close_qty)
        avg_close_price = ((p1_proceeds + this_proceeds) / total_closed_qty) if total_closed_qty > 0 else float(real_close_price)

        net_cover = float(avg_close_price) * (1.0 + SELL_FEE_RATE)
        profit_pct = ((entry_f - net_cover) / entry_f) * 100.0 if entry_f > 0 else 0.0

        df.at[index, "매도가"] = avg_close_price
        df.at[index, "매도일"] = datetime.now(KST).strftime("%Y-%m-%d")
        df.at[index, "매도수량"] = total_closed_qty
        df.at[index, "수수료율(매도)"] = 0.06
        df.at[index, "순매도가(수수료반영)"] = net_cover
        df.at[index, "수익률(%)"] = profit_pct

        this_net_cover = float(real_close_price) * (1.0 + SELL_FEE_RATE)
        this_fill_pnl = (entry_f - this_net_cover) * float(real_close_qty) if entry_f > 0 else 0.0
        fee_usdt = float(real_close_price) * float(real_close_qty) * SELL_FEE_RATE
        this_pct = ((entry_f - this_net_cover) / entry_f) * 100.0 if entry_f > 0 else 0.0

        pool_msg_suffix = ""
        if is_dummy:
            df.at[index, "조정률(수익률/7)(%)"] = 0.0
            df.at[index, "다음투자금"] = current_invest_money
            df.at[index, "더미여부"] = True
            pool_msg_suffix = (
                f"\n👻 가상 손익(참고): {this_fill_pnl:+.4f} USDT"
                "\n👻 실제 주문 없음 (더미 숏 가상청산 / 실제 자금·구제적립금 미반영)"
            )
        else:
            this_saved_usdt = 0.0
            this_covered_usdt = 0.0
            if ENABLE_OFFSET_RESCUE:
                if this_fill_pnl > 0 and _has_long_rescue_or_underwater(long_rounds_dict, current_price):
                    save_ratio = max(0.0, min(1.0, float(SHORT_PROFIT_TO_OFFSET_RATIO)))
                    this_saved_usdt = this_fill_pnl * save_ratio
                    if this_saved_usdt > 0:
                        new_pool = add_offset_pool(stock_code, this_saved_usdt)
                        add_short_contributed_pool(stock_code, this_saved_usdt)
                        added_to_offset_pool = True
                        pool_msg_suffix = f"\n🏦 [숏→롱 구제 적립금] +${this_saved_usdt:.2f} USDT 적립 (누적 ${new_pool:.2f} USDT)"
                elif this_fill_pnl < 0 and SHORT_LOSS_COVER_FROM_OFFSET_POOL:
                    this_covered_usdt, remain_pool = consume_offset_pool(stock_code, abs(this_fill_pnl))
                    if this_covered_usdt > 0:
                        pool_msg_suffix = f"\n🏦 [구제 적립금 손실 상계] ${this_covered_usdt:.2f} USDT 차감 (잔여 ${remain_pool:.2f} USDT)"

            if SHORT_AFFECT_NEXT_INVEST:
                part1_pnl_done = ((entry_f - float(part1_price_done) * (1.0 + SELL_FEE_RATE)) * float(part1_qty_done)) if has_part1 else 0.0
                part1_saved_ratio = float(r_info_before.get("part1_pool_saved_ratio", 0.0) or 0.0)
                unoff_pnl = (part1_pnl_done * (1.0 - part1_saved_ratio)) + (this_fill_pnl - this_saved_usdt + this_covered_usdt)
                cost_basis = entry_f * total_closed_qty if total_closed_qty > 0 else 0.0
                eff_pct = (unoff_pnl / cost_basis) * 100.0 if cost_basis > 0 else 0.0
                adj_pct = eff_pct / ADJ_DIVISOR
                next_invest_money = int(round(current_invest_money * (1.0 + (adj_pct / 100.0))))
                투자금시트_업데이트(stock_code, next_invest_money, eff_pct, adj_pct)
                current_invest_money = next_invest_money
            else:
                adj_pct = 0.0
                next_invest_money = current_invest_money

            df.at[index, "조정률(수익률/7)(%)"] = adj_pct
            df.at[index, "다음투자금"] = next_invest_money

        remove_short_round_from_state(stock_code, round_number)
        any_short_closed = True
        if should_dec_surge:
            decrement_short_surge_dummy_streak(stock_code, 1, reason=f"숏 {round_number}차 급등더미 청산")

        icon = "🚨" if close_event == "SHORT_STOP_LOSS" else ("🔄" if close_event == "SHORT_REGIME_EXIT" else ("⏱️" if close_event == "SHORT_TIMECUT" else "📌"))
        msg = (
            f"{'👻' if is_dummy else ''}{icon} 오사떨팔(Short) {stock_code} 숏 {round_number}차{'(더미)' if is_dummy else ''} {'가상 ' if is_dummy else ''}청산\n"
            f"🔹 사유: {close_reason}\n"
            f"📈 진입가: {entry_f:.4f} → 📉 청산가: {avg_close_price:.4f}\n"
            f"📊 청산 수량: {total_closed_qty}주 | ✅ 수익률: {profit_pct:+.2f}%\n"
            f"💰 롱 기본투자금 유지: {next_invest_money} USDT"
            f"{pool_msg_suffix}"
        )
        telegram_alert.SendMessage(msg)

        sheet_logger.log_trade(
            action="SELL",
            symbol=symbol,
            level=f"더미 숏 {round_number}차(2/2)" if (is_dummy and has_part1) else (f"더미 숏 {round_number}차" if is_dummy else (f"숏 {round_number}차(2/2)" if has_part1 else f"숏 {round_number}차")),
            price=real_close_price,
            amount=real_close_qty,
            fee=0.0 if is_dummy else fee_usdt,
            pnl=0.0 if is_dummy else this_fill_pnl,
            pnl_pct=this_pct if has_part1 else profit_pct,
            event="SHORT_CLOSE_DUMMY" if is_dummy else close_event,
            side="SHORT",
            is_dummy=is_dummy,
            close_all=True,
            note=f"[숏 청산] {close_reason} (수익률 {profit_pct:+.2f}%)",
        )

    if any_short_closed or partial_close_events:
        state = sync_round_state_from_excel(df, stock_code)
        if added_to_offset_pool and ENABLE_OFFSET_RESCUE:
            try:
                offset_events = execute_offset_rescue(exchange, symbol, stock_code, df, current_price, current_invest_money)
                if offset_events:
                    state = sync_round_state_from_excel(df, stock_code)
            except Exception as e:
                print(f"[숏 수익→롱 구제 상계 오류(격리)] {e}")

        stock_short_after = df[(df["종목"] == stock_code) & (df["포지션"].apply(_norm_position_side) == "SHORT")]
        active_short_after = len(stock_short_after[pd.isna(stock_short_after["매도가"])]) if not stock_short_after.empty else 0
        if active_short_after == 0 and get_short_surge_dummy_streak(stock_code) > 0:
            reset_short_surge_dummy_cycle(stock_code, reason="보유 숏 차수 0개 완전 청산으로 카운터 정리")

        매매기록저장(df)
        _sync_bot_state_to_sheet(exchange, symbol, stock_code)
        return True

    return False


def 숏진입체크(exchange, symbol, stock_code, default_invest_money, ohlcv=None):
    """
    조건부 오사떨팔(Short) 일일 진입 점검:
    - 가동 범위(7~13차) + 물림/구제 히스테리시스 스위치 ON & 롱 브레이크 <= 13차
    - 역배열 필터(현재가 < 20MA < 50MA)
    - 최대 숏 상한(4회, 급등더미 제외)
    - 오사 조건(전일비 > 0% & 시가 +3.0% OR 전일비 +4.5%)
    - 자금 관리(0.5배 투자금 + 롱 2차수 예비금 보호 가드)
    """
    if not ENABLE_SHORT_STRATEGY:
        return False

    df = 매매기록불러오기()
    state = sync_round_state_from_excel(df, stock_code)
    stock_all = df[df["종목"] == stock_code] if not df.empty else pd.DataFrame()
    long_data = stock_all[stock_all["포지션"].apply(_norm_position_side) == "LONG"] if not stock_all.empty else pd.DataFrame()
    short_data = stock_all[stock_all["포지션"].apply(_norm_position_side) == "SHORT"] if not stock_all.empty else pd.DataFrame()

    # KST 당일 SHORT 중복 진입 차단
    today_str = datetime.now(KST).strftime("%Y-%m-%d")
    if not short_data.empty and "날짜" in short_data.columns:
        entered_today = short_data[short_data["날짜"].astype(str).str.startswith(today_str)]
        if not entered_today.empty:
            print(f"⏸️ [당일 숏 진입 완료] {stock_code}는 오늘({today_str}) 이미 숏 진입 이력이 있어 건너뜁니다.")
            return False

    active_long_rows = long_data[long_data["매도가"].isna()] if not long_data.empty else pd.DataFrame()
    long_breakdown = count_active_round_breakdown(active_long_rows)
    long_brake_cnt = long_breakdown["brake_cnt"]
    long_rounds_dict = state.get(stock_code, {}).get("rounds", {})

    current_price = LsiUS.GetCurrentPrice(stock_code)
    if ohlcv is None:
        ohlcv = LsCommon.GetOhlcv("US", stock_code)

    underwater_cnt, has_rescue_waiting = _count_long_underwater_and_rescue(long_rounds_dict, current_price)
    can_enter_window, switch_active, is_over_max_cap, switch_reason = evaluate_and_update_short_switch(
        stock_code, long_brake_cnt, underwater_cnt, has_rescue_waiting
    )

    if not can_enter_window:
        print(f"⏸️ [오사떨팔(Short) 대기] {switch_reason}")
        if is_over_max_cap:
            telegram_alert.SendMessage(
                f"⏸️ [오사떨팔 상한 구간 보류] {stock_code}\n"
                f"🔹 사유: {switch_reason}"
            )
        _sync_bot_state_to_sheet(exchange, symbol, stock_code)
        return False

    next_short_round = 가능다음숏차수(stock_all) if not stock_all.empty else 1
    if next_short_round is None:
        active_short_rows = short_data[short_data["매도가"].isna()] if not short_data.empty else pd.DataFrame()
        sb = count_active_short_round_breakdown(active_short_rows)
        msg = (
            f"⏸️ [최대 숏 보유 상한] {stock_code} 숏 진입 보류\n"
            f"🔹 브레이크 기준 숏 보유 {sb['brake_cnt']}/{SHORT_MAX_ACTIVE_ROUNDS}개 "
            f"(전체 {sb['total_cnt']}개: 실숏 {sb['real_cnt']} / 잔고더미 {sb['funds_dummy_cnt']} / 급등더미 {sb['surge_dummy_cnt']}[상한 제외])"
        )
        telegram_alert.SendMessage(msg)
        print(f"⏸️ [숏 진입 보류 - 최대 차수 상한] 브레이크 {sb['brake_cnt']}/{SHORT_MAX_ACTIVE_ROUNDS}개")
        _sync_bot_state_to_sheet(exchange, symbol, stock_code)
        return False

    ma_align = extract_daily_ma_alignment(ohlcv, current_price=current_price)
    if SHORT_REQUIRE_BEAR_MA_ALIGNMENT and not ma_align["is_bear_aligned"]:
        print(
            f"⏸️ [오사떨팔 역배열 미충족] 현재가={current_price:.2f}, "
            f"{SHORT_BEAR_FAST_MA}MA={ma_align['ma_fast']:.2f}, {SHORT_BEAR_SLOW_MA}MA={ma_align['ma_slow']:.2f} → 숏 진입 생략"
        )
        _sync_bot_state_to_sheet(exchange, symbol, stock_code)
        return False

    open_price = float(ohlcv["open"].iloc[-1])
    prev_close = extract_prev_close_safe(ohlcv)
    short_eval = evaluate_short_entry_condition(
        open_price=open_price,
        current_price=current_price,
        prev_close=prev_close,
    )
    if not short_eval["is_met"]:
        print(f"⏸️ [오사떨팔 조건 미충족] {short_eval['reason_summary']}")
        _sync_bot_state_to_sheet(exchange, symbol, stock_code)
        return False

    invest_money = 투자금시트_초기화_및_불러오기(stock_code, default_invest_money)
    short_invest_usdt = max(5.0, round(float(invest_money) * float(SHORT_INVEST_RATIO), 2))

    # 전략적 급등 더미 토글 (기본 False = 적극적 구제 부스터형; True일 때만 급등 방어)
    cur_surge_streak = get_short_surge_dummy_streak(stock_code)
    max_surge_streak = get_short_surge_dummy_max_streak()
    under_surge_limit = (max_surge_streak == 0) or (cur_surge_streak < max_surge_streak)
    is_surge, surge_reason_str, _, _ = evaluate_short_surge_trigger(open_price, current_price, prev_close)

    if ENABLE_SHORT_SURGE_DUMMY and is_surge and under_surge_limit:
        new_streak = cur_surge_streak + 1
        new_lbl = format_short_surge_streak(new_streak, max_surge_streak, compact=True)
        set_short_surge_dummy_streak(stock_code, new_streak, reason=f"급등더미 {new_lbl} 기록")
        return _record_dummy_short_entry(
            exchange=exchange,
            symbol=symbol,
            stock_code=stock_code,
            next_round=next_short_round,
            short_invest_usdt=short_invest_usdt,
            invest_money=invest_money,
            open_price=open_price,
            current_price=current_price,
            shortage_reason=surge_reason_str,
            dummy_kind="SURGE",
            surge_seq=new_streak,
            surge_max=max_surge_streak,
            prev_close=prev_close,
            entry_reason_str=short_eval["reason_summary"],
        )

    # 롱 바닥 총알 보호용 예비금 가드 검사
    available_usdt = get_available_usdt(exchange)
    reserve_usdt = float(invest_money) * max(0.0, float(SHORT_RESERVE_LONG_UNITS or 0.0))
    required_free_usdt = short_invest_usdt + reserve_usdt
    if 0 <= available_usdt < required_free_usdt:
        is_reserve_protected = (available_usdt >= short_invest_usdt)
        shortage_kind = "잔고부족(롱예비금보호)" if is_reserve_protected else "잔고부족"
        shortage_msg = (
            f"롱 2차수 예비금 보호 (가용 {available_usdt:.2f} < 필요 {required_free_usdt:.1f} USDT = 숏 {short_invest_usdt:.1f} + 예비 {reserve_usdt:.1f})"
            if is_reserve_protected
            else f"비트겟 선물 가용 USDT 부족 ({available_usdt:.2f} < {short_invest_usdt:.1f} USDT)"
        )
        print(f"[더미 숏 전환 - {shortage_kind}] {shortage_msg}")
        reset_short_surge_dummy_cycle(stock_code, reason=f"{shortage_kind} 더미 숏 대체로 급등더미 사이클 초기화")
        return _record_dummy_short_entry(
            exchange=exchange,
            symbol=symbol,
            stock_code=stock_code,
            next_round=next_short_round,
            short_invest_usdt=short_invest_usdt,
            invest_money=invest_money,
            open_price=open_price,
            current_price=current_price,
            shortage_reason=shortage_msg,
            available_usdt=available_usdt,
            dummy_kind="FUNDS",
            dummy_reason_override=shortage_kind,
            prev_close=prev_close,
            entry_reason_str=short_eval["reason_summary"],
        )

    futures_price = get_current_futures_price(exchange, symbol)
    amount = usdt_to_amount(exchange, symbol, short_invest_usdt, futures_price)

    try:
        order, order_price = place_open_short(exchange, symbol, amount)
    except ccxt.InsufficientFunds as e:
        reset_short_surge_dummy_cycle(stock_code, reason="거래소 증거금 부족 더미 숏 대체")
        return _record_dummy_short_entry(
            exchange=exchange, symbol=symbol, stock_code=stock_code, next_round=next_short_round,
            short_invest_usdt=short_invest_usdt, invest_money=invest_money, open_price=open_price,
            current_price=current_price, shortage_reason=f"거래소 증거금 부족 ({e})",
            available_usdt=available_usdt, precomputed_price=futures_price, precomputed_amount=amount,
            dummy_kind="FUNDS", dummy_reason_override="잔고부족", prev_close=prev_close,
            entry_reason_str=short_eval["reason_summary"],
        )
    except ccxt.ExchangeError as e:
        err_str = str(e).lower()
        if any(k in err_str for k in ["margin", "balance", "fund", "insufficient", "40754", "40762"]):
            reset_short_surge_dummy_cycle(stock_code, reason="거래소 증거금 오류 더미 숏 대체")
            return _record_dummy_short_entry(
                exchange=exchange, symbol=symbol, stock_code=stock_code, next_round=next_short_round,
                short_invest_usdt=short_invest_usdt, invest_money=invest_money, open_price=open_price,
                current_price=current_price, shortage_reason=f"거래소 증거금 오류 ({e})",
                available_usdt=available_usdt, precomputed_price=futures_price, precomputed_amount=amount,
                dummy_kind="FUNDS", dummy_reason_override="잔고부족", prev_close=prev_close,
                entry_reason_str=short_eval["reason_summary"],
            )
        raise

    print("[숏 진입주문]", order)
    fallback_entry = float(order_price) if order_price is not None else float(futures_price)
    order_id = order.get("id") if isinstance(order, dict) else None
    if order_id:
        filled_ok, _ = wait_order_filled(exchange, order_id, symbol)
        if not filled_ok and USE_LIMIT_ORDER:
            cancel_order_safe(exchange, order_id, symbol)
            telegram_alert.SendMessage(f"⚠️ 오사떨팔(Bitget) {stock_code} 숏 {next_short_round}차 진입 지정가 미체결 → 취소")
            return False

    real_entry_price, real_entry_qty, _ = 체결가_조회(exchange, symbol, order, fallback_entry, amount)
    reset_short_surge_dummy_cycle(stock_code, reason="실숏 정상 체결 완료로 급등더미 사이클 초기화")
    숏진입기록(stock_code, next_short_round, real_entry_price, real_entry_qty, is_dummy=False, dummy_reason="")

    short_tp_price = float(real_entry_price) * (1.0 - float(SHORT_SELL_PROFIT_PCT))
    short_sl_price = (float(real_entry_price) * (1.0 + float(SHORT_HARD_STOP_LOSS_PCT))) if float(SHORT_HARD_STOP_LOSS_PCT or 0.0) > 0.0 else 0.0
    prev_str = f" | 📅 전일종가: {float(prev_close):.2f}" if (prev_close is not None and float(prev_close) > 0) else ""
    sl_disp = f" | 🛡️ 하드손절(+{SHORT_HARD_STOP_LOSS_PCT*100:.0f}%): {short_sl_price:.2f}" if short_sl_price > 0 else ""

    msg = (
        f"🔴 오사떨팔(Short) {stock_code} 숏 {next_short_round}차 진입 실행\n"
        f"🔹 스위치: {switch_reason}\n"
        f"🔹 진입 사유: {short_eval['reason_summary']}\n"
        f"📈 시가(LS): {open_price:.2f}{prev_str} | 💲 현재가(LS): {current_price:.2f} | 📉 숏진입가(Bitget): {real_entry_price:.4f}\n"
        f"🎯 1차 익절(-{SHORT_SELL_PROFIT_PCT*100:.1f}%): {short_tp_price:.2f}{sl_disp}\n"
        f"💵 숏 투자금({SHORT_INVEST_RATIO:.1f}배): {short_invest_usdt:.1f} USDT (롱 기본 {invest_money}) | 📊 수량: {real_entry_qty}주"
    )
    telegram_alert.SendMessage(msg)

    sheet_logger.log_trade(
        action="BUY",
        symbol=symbol,
        level=f"숏 {next_short_round}차",
        price=real_entry_price,
        amount=real_entry_qty,
        event="SHORT_OPEN",
        side="SHORT",
        note=f"오사떨팔 숏 진입 ({short_eval['reason_summary']})",
    )
    _sync_bot_state_to_sheet(exchange, symbol, stock_code)
    return True


# =========================
# ✅ 매수/매도 프로세스
# =========================
def 매수매도프로세스(exchange, symbol, stock_code, default_invest_money):
    # 1. 일일 매수/매도2단계 진입 체크 시점 판별 : 미국 동부시간(ET) 평일 장 마감 4분 전 (정규장 15:56 / 조기폐장 12:56 ET, 썸머타임 자동 반영)
    #    - 썸머타임 적용(EDT, UTC-4): 15:56 EDT = 19:56 UTC = 04:56 KST (조기폐장 12:56 EDT = 16:56 UTC = 01:56 KST)
    #    - 썸머타임 해제(EST, UTC-5): 15:56 EST = 20:56 UTC = 05:56 KST (조기폐장 12:56 EST = 17:56 UTC = 02:56 KST)
    now_utc = datetime.now(timezone.utc)
    now_et = now_utc.astimezone(US_EASTERN)
    et_tz_name = now_et.tzname() or "ET"
    is_weekday = now_et.weekday() < 5                 # 미국 정규장 기준 월~금 (0~4)
    check_et_hour = get_daily_check_et_hour(now_et) if is_weekday else None
    disp_et_hour = check_et_hour if check_et_hour is not None else DAILY_CHECK_ET_HOUR
    early_tag = " [조기폐장]" if (check_et_hour is not None and check_et_hour < DAILY_CHECK_ET_HOUR) else ""
    target_utc_hour = (disp_et_hour - int(now_et.utcoffset().total_seconds() // 3600)) % 24
    target_kst_hour = (target_utc_hour + 9) % 24
    schedule_desc = (
        f"평일 {disp_et_hour:02d}:{DAILY_CHECK_ET_MINUTE:02d} {et_tz_name}{early_tag} "
        f"({target_utc_hour:02d}:{DAILY_CHECK_ET_MINUTE:02d} UTC / {target_kst_hour:02d}:{DAILY_CHECK_ET_MINUTE:02d} KST)"
    )

    is_buy_minute = (check_et_hour is not None and now_et.hour == check_et_hour and now_et.minute == DAILY_CHECK_ET_MINUTE)
    force_buy = os.environ.get("FORCE_BUY_CHECK", "0") == "1"
    is_daily_buy_turn = (is_weekday and is_buy_minute) or force_buy

    # 2. 일일 점검 턴이 아닌 일반 5분 크론탭 턴에서는 롱/숏 2단계 또는 실숏 하드손절 감시 대상이 있을 때만 수행
    if not is_daily_buy_turn:
        if not has_active_intraday_watch_targets(stock_code):
            print(
                f"[매도/매수 스킵] 현재 상시 감시 대상(2단계/숏 하드손절)이 없으며 일일 점검 시간({schedule_desc}, 현재 {now_et.strftime('%H:%M')} {et_tz_name} / {now_utc.strftime('%H:%M')} UTC)이 아니므로 다음 날 점검 시점까지 대기합니다."
            )
            return

    # ✅ OHLCV 데이터는 LS
    ohlcv = LsCommon.GetOhlcv("US", stock_code)

    # 3. [매도/청산 감시] :
    #    - 롱 매도체크() -> (ENABLE_SHORT_STRATEGY 시) 숏청산체크()
    매도_발생 = 매도체크(exchange, symbol, stock_code, default_invest_money, ohlcv, is_daily_buy_turn=is_daily_buy_turn)
    숏청산_발생 = False
    if ENABLE_SHORT_STRATEGY:
        숏청산_발생 = 숏청산체크(exchange, symbol, stock_code, default_invest_money, ohlcv, is_daily_buy_turn=is_daily_buy_turn)

    if 매도_발생 or 숏청산_발생:
        print("매도/청산 완료. 계좌 정리 대기를 위해 10초 대기 중...")
        time.sleep(10)
    elif is_daily_buy_turn:
        # 매도 메시지와 매수 메시지 순차 전송 시 텔레그램 수신 순서 보장을 위해 2초 대기
        time.sleep(2)

    # 4. [일일 매수/숏 진입 체크] : 미국 장 마감 4분 전(평일 15:56 ET) 턴에만 실행!
    if is_daily_buy_turn:
        print(f"[일일 매수 실행] {schedule_desc} (현재: {now_et.strftime('%H:%M:%S')} {et_tz_name} / {now_utc.strftime('%H:%M:%S')} UTC) 매수 조건을 점검합니다.")
        매수체크(exchange, symbol, stock_code, default_invest_money, ohlcv)
        if ENABLE_SHORT_STRATEGY:
            숏진입체크(exchange, symbol, stock_code, default_invest_money, ohlcv)
    else:
        print(f"[매수 스킵] 현재 시각({now_et.strftime('%H:%M')} {et_tz_name} / {now_utc.strftime('%H:%M')} UTC)은 매수 시간({schedule_desc})이 아니므로 매수를 건너뜁니다.")


def 전략_1회실행():
    # ✅ 장 열림 여부도 LS 기준 (단, IGNORE_MARKET_OPEN=True 면 장 상태 무시하고 무조건 실행)
    if IGNORE_MARKET_OPEN or LsiUS.IsMarketOpen():
        exchange = create_exchange()
        symbol = resolve_symbol(exchange)
        매수매도프로세스(exchange, symbol, "SOXL", INITIAL_INVEST_USDT)
    else:
        msg = (
            "⏹️ 시장 닫힘 알림\n"
            "📅 떨사오팔일반 전략 오늘은 거래가 실행되지 않았습니다.\n"
            "🔹 이유: 미국 주식 시장 휴장/폐장 시간(LS 기준)\n"
            "💡 자동매매는 시장 개장 시 다시 시작됩니다."
        )
        telegram_alert.SendMessage(msg)
        print("시장 닫힘: 떨사오팔 일반전략 매수와 매도 조건이 실행되지 않았습니다.")


def 전략_재실행_루프():
    start_ts = time.time()
    attempt = 0
    last_err = ""

    while (time.time() - start_ts) < STRATEGY_RETRY_MAX_WAIT_SEC:
        attempt += 1
        try:
            print(f"[전략 실행 시도 {attempt}] LS주문 + LS데이터 떨사오팔 일반전략")
            전략_1회실행()
            return
        except RuntimeError as e:
            last_err = str(e)

            remain_sec = int(STRATEGY_RETRY_MAX_WAIT_SEC - (time.time() - start_ts))
            if remain_sec <= 0:
                break

            print(f"[전략 재실행 대기] {last_err}")
            print(f"{STRATEGY_RETRY_INTERVAL_SEC}초 후 재실행 / 남은 최대 대기 시간: {remain_sec}초")
            time.sleep(STRATEGY_RETRY_INTERVAL_SEC)

    print(f"[전략 종료] 최대 대기 시간 초과 - 마지막 오류: {last_err}")


if __name__ == "__main__":
    전략_재실행_루프()
