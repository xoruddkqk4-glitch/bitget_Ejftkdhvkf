# -*- coding: utf-8 -*-
# =========================================================
#  비트겟 떨사오팔 봇 — 수동 매수 전용 스크립트 (manual_buy.py)
# =========================================================
#  ※ 24시간 상시 구동 봇(bitget_Ejftkdhvkf.py)을 멈추지 않고,
#     수동으로 보유금을 보충했거나 추가 매수를 진행하고자 할 때
#     매수 기준을 즉시 확인하고 1회 매수를 안전하게 실행합니다.
#
#  ※ 매수 조건, 투자금 계산, 비트겟 선물 주문, 실체결가 회수,
#     엑셀 매매기록, JSON 상태 등록, 텔레그램/구글시트 알림까지
#     bitget_Ejftkdhvkf.py 와 100% 동일하게 동작합니다.
#
#  ※ 매수 완료 후 엑셀 및 JSON 상태가 갱신되면,
#     24시간 돌아가고 있는 기존 봇이 다음 주기(최대 5분 이내)에
#     신규 차수를 자동으로 인식하여 목표가(+2.5%) 및 2단계 추세추종 매도를 감시합니다.
#
#  [ 실행 방법 ]
#   1) 매수 기준(시가 대비 -1.5% 하락) 점검 후 매수 실행 (기본)
#      python manual_buy.py
#
#   2) 주문 없이 현재 시세, 매수 기준가, 가용 USDT 잔고만 확인
#      python manual_buy.py --check-only
#
#   3) 매수 조건 미달이어도 지금 즉시 1차수 강제 매수
#      python manual_buy.py --force
# =========================================================
import os
import sys
import time
import json
import argparse
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import pandas as pd
import ccxt

# --- 경로 설정 및 LS공통모듈 탐색 ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LS_MODULE_DIR = os.path.join(BASE_DIR, "LS공통모듈")
if os.path.exists(LS_MODULE_DIR) and LS_MODULE_DIR not in sys.path:
    sys.path.append(LS_MODULE_DIR)

# --- 텔레그램 및 LS 공통 모듈 임포트 ---
import telegram_alert
import LS_Common_new as LsCommon
import LS_API_Helper_US_new as LsiUS

# --- 구글 시트 로거 임포트 ---
from sheets_logger import SheetsLogger
sheet_logger = SheetsLogger(
    # webhook_url / auth_token 은 환경변수 GSHEET_WEBHOOK_URL / GSHEET_AUTH_TOKEN (/var/autobot/gsheet.env) 에서 읽습니다
    strategy_name="떨사오팔",
    exchange="Bitget"
)

# --- 시간 기준: 한국시간(KST) 및 미국동부시간(US_EASTERN) ---
KST = ZoneInfo("Asia/Seoul")
US_EASTERN = ZoneInfo("America/New_York")

# --- 텔레그램 메시지 접두사 ---
_original_send = telegram_alert.SendMessage
def _prefixed_send(msg):
    return _original_send(f"🤖 [비트겟_떨사오팔|수동매수]\n{msg}")
telegram_alert.SendMessage = _prefixed_send

# --- 비트겟 API 키 로드 ---
try:
    from bitget_keys import BITGET_API_KEY, BITGET_SECRET, BITGET_PASSPHRASE
except ImportError:
    BITGET_API_KEY = "여기에_API_KEY"
    BITGET_SECRET = "여기에_SECRET"
    BITGET_PASSPHRASE = "여기에_PASSPHRASE"
BITGET_API_KEY = BITGET_API_KEY.strip()
BITGET_SECRET = BITGET_SECRET.strip()
BITGET_PASSPHRASE = BITGET_PASSPHRASE.strip()

# --- 심볼 및 주문 파라미터 ---
BITGET_SYMBOL_CANDIDATES = ["SOXL/USDT:USDT", "SOXLUSDT"]
MARGIN_MODE = "cross"
POSITION_SIDE = "long"
USE_LIMIT_ORDER = True
BUY_LIMIT_PRICE_MULTIPLIER = 1.008
SELL_LIMIT_PRICE_MULTIPLIER = 0.992
ORDER_WAIT_SEC = 2
ORDER_CHECK_COUNT = 5
FILL_FETCH_RETRIES = 5
FILL_FETCH_DELAY = 0.5

# --- 전략 파라미터 (bitget_Ejftkdhvkf.py 와 100% 동일) ---
INITIAL_INVEST_USDT = 150
ADJ_DIVISOR = 20.0
BUY_DROP_PCT = 0.015             # 시가 대비 -1.5% 하락 시 매수
BUY_DAILY_DIRECTION_FILTER = True       # V3 동일: 전일 종가 대비 하락(daily_change < 0%) 필수 필터 (갭상승 후 음봉 차단)
BUY_PREV_CLOSE_DROP_PCT = 0.030         # V3 동일: 전일 종가 대비 -3.0% 이하 하락 시 매수 허용 (0 이하 설정 시 비활성)
SELL_PROFIT_PCT = 0.025          # 매수 후 +2.5% 목표가
HIGH_DROP_THRESHOLD = 0.40       # 고점 대비 -40% 하락 시 대폭락 판정
HIGH_DROP_INVEST_MULTIPLIER = 1.5 # 대폭락 시 매수금 1.5배 증액
LOOKBACK_DAYS = 40               # 고점 탐색 기간
MAX_ACTIVE_ROUNDS = 15           # 최대 동시 보유 허용 차수 (초과 시 기본 매수 보류, 급락 더미 제외)
HEAVY_HOLD_ROUND_THRESHOLD = 10  # 다차수 과부하 기준 (급락 더미 제외 10개 이상 보유 시 매수 하락 기준 강화)
HEAVY_HOLD_BUY_DROP_PCT = 0.030  # 다차수 과부하 구간 시가 대비 하락 매수 기준 (-3.0%)
HEAVY_HOLD_PREV_CLOSE_BUY_DROP_PCT = 0.045  # 다차수 과부하 구간 전일 종가 대비 하락 매수 기준 (-4.5%)

# --- 급락률 트리거 기반 전략적 더미 매수 설정 (bitget_Ejftkdhvkf.py 와 동일하게 유지) ---
ENABLE_CRASH_DUMMY_BUY = True           # ★ 사용자 설정 토글 (True: 사용 / False: 미사용)
CRASH_DUMMY_MAX_STREAK = 2              # 연속 급락 시 전략적 더미 최대 횟수 (0 이하: 무제한, 양수 N: 최대 N회 후 실매수)
CRASH_OPEN_DROP_PCT = 0.060             # 급락 기준 ①: 당일 시가 대비 -6.0% 이상 하락 (0 이하 설정 시 비활성)
CRASH_PREV_CLOSE_DROP_PCT = 0.080       # 급락 기준 ②: 전일 종가 대비 -8.0% 이상 하락 (0 이하 설정 시 비활성)
CRASH_DUMMY_SKIP_ON_HIGH_DROP = False   # True 시 40일 고점대비 -40% 대폭락 구간에서는 급락 더미 생략
TREND_TIMEFRAME = "1h"
TREND_MA_PERIOD = 5
TREND_OHLCV_LIMIT = 10
TREND_MA_BUFFER_PCT = 0.004
TREND_MA_INTRABAR_EMERGENCY_PCT = 0.018
STAGE1_PARTIAL_SELL_PCT = 50
DATA_RETRY_COUNT = 5
DATA_RETRY_SLEEP_SEC = 4

# --- 조건부 오사떨팔 (Short) 양방향 확장 설정 (bitget_Ejftkdhvkf.py 와 동일하게 유지) ---
ENABLE_SHORT_STRATEGY = True
SHORT_POSITION_SIDE = "short"
SHORT_SWITCH_ON_LONG_ROUNDS = 7
SHORT_SWITCH_MAX_LONG_ROUNDS = 13
SHORT_SWITCH_ON_UNDERWATER_ROUNDS = 3
SHORT_SWITCH_UNDERWATER_DROP_PCT = 0.12
SHORT_SWITCH_ON_RESCUE_WAITING = True
SHORT_SWITCH_OFF_LONG_ROUNDS = 4
SHORT_REQUIRE_BEAR_MA_ALIGNMENT = True
SHORT_BEAR_FAST_MA = 20
SHORT_BEAR_SLOW_MA = 50
SHORT_DAILY_DIRECTION_FILTER = True
SHORT_BUY_RISE_PCT = 0.030
SHORT_PREV_CLOSE_RISE_PCT = 0.045
SHORT_MAX_ACTIVE_ROUNDS = 4
SHORT_INVEST_RATIO = 0.5
SHORT_RESERVE_LONG_UNITS = 2.0
ENABLE_SHORT_SURGE_DUMMY = False
SHORT_SURGE_MAX_STREAK = 2
SHORT_SURGE_OPEN_RISE_PCT = 0.060
SHORT_SURGE_PREV_CLOSE_RISE_PCT = 0.080
SHORT_SELL_PROFIT_PCT = 0.035
SHORT_HARD_STOP_LOSS_PCT = 0.15

# --- 엑셀 및 상태 파일 경로 (서버 우선, 없으면 로컬 자동 전환) ---
SERVER_FILENAME = "/var/autobot/bitget_Ejftkdhvkf/비트겟떨사오팔_매매기록.xlsx"
if os.path.exists(SERVER_FILENAME) or os.path.exists(os.path.dirname(SERVER_FILENAME)):
    FILENAME = SERVER_FILENAME
else:
    FILENAME = os.path.join(BASE_DIR, "비트겟떨사오팔_매매기록.xlsx")

ROUND_STATE_FILE = os.path.join(os.path.dirname(FILENAME), "bitget_round_state.json") if os.path.dirname(FILENAME) else "./bitget_round_state.json"
INVEST_SHEET_NAME = "투자금"

# =========================
# ✅ 비트겟 거래소 인프라 함수
# =========================
def validate_api_strings():
    for name, value in {"API_KEY": BITGET_API_KEY, "SECRET": BITGET_SECRET, "PASSPHRASE": BITGET_PASSPHRASE}.items():
        if not value or "여기에" in value:
            raise RuntimeError(f"비트겟 {name} 가 설정되지 않았습니다. bitget_keys.py 를 확인하세요.")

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
        return -1.0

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

def place_open_short(exchange, symbol, amount):
    params = {"reduceOnly": False, "marginMode": MARGIN_MODE, "posSide": SHORT_POSITION_SIDE}
    if USE_LIMIT_ORDER:
        price = get_limit_sell_price(exchange, symbol)
        order = exchange.create_limit_sell_order(symbol, amount, price, params=params)
        return order, price
    order = exchange.create_market_sell_order(symbol, amount, params=params)
    return order, None

def 체결가_조회(exchange, symbol, order_result, fallback_price, fallback_qty):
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
    """직전 완성봉 종가 대비 TREND_MA_PERIOD MA 추세 이탈 여부를 반환합니다."""
    try:
        min_candles = TREND_MA_PERIOD + 2
        ohlcv = exchange.fetch_ohlcv(symbol, timeframe=TREND_TIMEFRAME, limit=TREND_OHLCV_LIMIT)
        if not ohlcv or len(ohlcv) < min_candles:
            return False, 0.0, 0.0
        df_candle = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df_candle["close"] = pd.to_numeric(df_candle["close"], errors="coerce")
        completed_n = df_candle["close"].iloc[-(TREND_MA_PERIOD + 1):-1]
        ma_val = float(completed_n.mean())
        prev_close = float(df_candle["close"].iloc[-2])
        buf_pct = float(TREND_MA_BUFFER_PCT)
        buf_ratio = (buf_pct / 100.0) if buf_pct >= 0.05 else max(0.0, buf_pct)
        is_broken = prev_close < (ma_val * (1.0 - buf_ratio))
        return is_broken, prev_close, ma_val
    except Exception as e:
        print(f"[{TREND_TIMEFRAME} {TREND_MA_PERIOD}MA 조회 에러] {e}")
        return False, 0.0, 0.0

# =========================
# ✅ 상태 관리 및 엑셀 함수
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
    if val is None:
        return "LONG"
    try:
        if pd.isna(val):
            return "LONG"
    except Exception:
        pass
    return "SHORT" if str(val).strip().upper() == "SHORT" else "LONG"

def _is_short_surge_dummy_reason(reason) -> bool:
    return _clean_dummy_reason(reason).startswith("급등더미")

def get_short_surge_dummy_max_streak() -> int:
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
    stock_dict["crash_dummy_streak"] = new_val
    stock_dict["crash_dummy_updated_at"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
    if reason:
        stock_dict["crash_dummy_last_note"] = str(reason)
    save_round_state(state)
    return new_val

def reset_crash_dummy_cycle(stock_code, reason="") -> int:
    """실매수 체결로 급락 사이클 종료: 카운터 0 + 모든 차수 crash_cycle_active=False (1회 저장)."""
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
        print(f"[급락더미 사이클 초기화] {stock_code}: {prev_val} -> 0 (활성 해제 {deactivated}개)" + (f" ({reason})" if reason else ""))
    save_round_state(state)
    return 0

def _sync_bot_state_to_sheet(exchange, symbol, stock_code):
    """대시보드 및 구글 시트 상태(STATE_SYNC)를 최신 보유 차수로 동기화합니다."""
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
        is_ma5_broken, prev_close_4h, ma5_4h = get_trend_ma_status(exchange, symbol)
        try:
            offset_pool = max(0.0, float(latest_stock_state.get("offset_pool_usdt", 0.0) or 0.0))
        except (TypeError, ValueError):
            offset_pool = 0.0
        sheet_logger.log_bot_state({
            "symbol": symbol,
            "stock_code": stock_code,
            "updated_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"),
            "offset_pool_usdt": round(offset_pool, 4),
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
            "short_contributed_pool_usdt": round(float(latest_stock_state.get("short_contributed_pool_usdt", 0.0) or 0.0), 4),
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

def save_round_state(state):
    try:
        d = os.path.dirname(ROUND_STATE_FILE)
        if d and not os.path.exists(d):
            os.makedirs(d, exist_ok=True)
        with open(ROUND_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[상태파일 저장 실패] {e}")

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

from openpyxl import load_workbook, Workbook

def 투자금시트_초기화_및_불러오기(stock_code, default_invest_money):
    default_invest_money = int(default_invest_money)
    if not os.path.exists(FILENAME):
        wb = Workbook()
        ws_trade = wb.active
        ws_trade.title = "매매기록"
        ws_trade.append(["차수", "날짜", "종목", "매수가", "수량", "고점대비하락조건", "매도가", "매도일", "매도수량"])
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
        if ws.cell(row=r, column=1).value == stock_code:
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
    return int(invest_val)

def _to_bool_safe(v):
    if isinstance(v, bool):
        return v
    if v is None:
        return False
    try:
        if pd.isna(v):
            return False
    except Exception:
        pass
    if isinstance(v, (int, float)):
        return bool(int(v))
    s = str(v).strip().lower()
    return s in ("true", "t", "1", "y", "yes")

def 매매기록불러오기():
    try:
        wb = load_workbook(FILENAME, read_only=True)
        sheet_name = "매매기록" if "매매기록" in wb.sheetnames else 0
        wb.close()
        df = pd.read_excel(FILENAME, engine="openpyxl", sheet_name=sheet_name)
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
        if "매매기록" not in wb.sheetnames:
            wb.create_sheet("매매기록", 0)
            wb.save(FILENAME)
        with pd.ExcelWriter(FILENAME, engine="openpyxl", mode="a", if_sheet_exists="replace") as writer:
            df.to_excel(writer, index=False, sheet_name="매매기록")
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "매매기록"
        ws.append(["차수", "날짜", "종목", "매수가", "수량", "고점대비하락조건", "매도가", "매도일", "매도수량", "더미여부"])
        wb.save(FILENAME)
        with pd.ExcelWriter(FILENAME, engine="openpyxl", mode="a", if_sheet_exists="replace") as writer:
            df.to_excel(writer, index=False, sheet_name="매매기록")

def 과거_고점찾기(stock_code, ohlcv=None):
    if ohlcv is None:
        ohlcv = LsCommon.GetOhlcv("US", stock_code)
    if len(ohlcv) >= LOOKBACK_DAYS:
        recent_ohlcv = ohlcv[-LOOKBACK_DAYS:]
    else:
        recent_ohlcv = ohlcv
    return float(recent_ohlcv["close"].max())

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


def 가능다음차수(stock_data, allow_overflow=False):
    """
    빈 차수 없이 1~N차 앞당김 + 맨 뒤 차수 추가 방식(LONG 전용):
    - 브레이크 카운트(실매수 + 잔고부족 더미, 급락 더미 제외)가 MAX_ACTIVE_ROUNDS 미만이면 total_cnt + 1 반환
    - allow_overflow=True(--force 강제 매수 시)면 상한 초과 시에도 total_cnt + 1 반환
    """
    if stock_data is None or stock_data.empty:
        return 1
    if "포지션" in stock_data.columns:
        stock_data = stock_data[stock_data["포지션"].apply(_norm_position_side) == "LONG"]
    if stock_data.empty:
        return 1
    active_rows = stock_data[stock_data["매도가"].isna()]
    breakdown = count_active_round_breakdown(active_rows)
    if breakdown["brake_cnt"] < MAX_ACTIVE_ROUNDS or allow_overflow:
        return breakdown["total_cnt"] + 1
    return None

def count_active_short_round_breakdown(active_short_rows) -> dict:
    if active_short_rows is None or active_short_rows.empty:
        return {
            "total_cnt": 0, "real_cnt": 0, "dummy_cnt": 0,
            "funds_dummy_cnt": 0, "surge_dummy_cnt": 0, "brake_cnt": 0,
        }
    total_cnt = len(active_short_rows)
    has_dummy_col = "더미여부" in active_short_rows.columns
    has_reason_col = "더미사유" in active_short_rows.columns
    real_cnt, funds_dummy_cnt, surge_dummy_cnt = 0, 0, 0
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
        "total_cnt": total_cnt, "real_cnt": real_cnt,
        "dummy_cnt": funds_dummy_cnt + surge_dummy_cnt,
        "funds_dummy_cnt": funds_dummy_cnt, "surge_dummy_cnt": surge_dummy_cnt,
        "brake_cnt": real_cnt + funds_dummy_cnt,
    }

def 가능다음숏차수(stock_data, allow_overflow=False):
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

def 매수기록(stock_code, round_number, buy_price, quantity, high_drop_condition):
    df = 매매기록불러오기()
    buy_date = datetime.now(KST).strftime("%Y-%m-%d")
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
        "더미여부": False,
        "더미사유": "",
    }
    df = pd.concat([df, pd.DataFrame([new_data])], ignore_index=True)
    df["더미여부"] = df["더미여부"].apply(_to_bool_safe)
    if "더미사유" in df.columns:
        df["더미사유"] = df["더미사유"].apply(_clean_dummy_reason)
    매매기록저장(df)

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
        is_dummy=False,
        dummy_reason="",
        crash_cycle_active=False,
    )
    print(f"✅ {stock_code} {round_number}차 매수 기록 및 상태(1단계) 등록 완료 (매수가: {buy_price}, 수량: {quantity})")

def 숏진입기록(stock_code, round_number, entry_price, quantity):
    df = 매매기록불러오기()
    buy_date = datetime.now(KST).strftime("%Y-%m-%d")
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
        "더미여부": False,
        "더미사유": "",
    }
    df = pd.concat([df, pd.DataFrame([new_data])], ignore_index=True)
    df["더미여부"] = df["더미여부"].apply(_to_bool_safe)
    if "더미사유" in df.columns:
        df["더미사유"] = df["더미사유"].apply(_clean_dummy_reason)
    if "포지션" in df.columns:
        df["포지션"] = df["포지션"].apply(_norm_position_side)
    매매기록저장(df)

    short_tp = float(entry_price) * (1.0 - SHORT_SELL_PROFIT_PCT)
    short_sl = (float(entry_price) * (1.0 + SHORT_HARD_STOP_LOSS_PCT)) if SHORT_HARD_STOP_LOSS_PCT > 0 else 0.0
    update_short_round_stage(
        stock_code,
        round_number,
        stage=1,
        preservation_line=short_tp,
        target_price=short_tp,
        stop_loss_price=short_sl,
        buy_price=float(entry_price),
        quantity=float(quantity),
        initial_quantity=float(quantity),
        part1_sold_qty=0.0,
        buy_date=buy_date,
        part1_pool_saved_ratio=0.0,
        is_dummy=False,
        dummy_reason="",
        surge_cycle_active=False,
    )
    print(f"✅ {stock_code} 숏 {round_number}차 진입 기록 및 상태(1단계) 등록 완료 (진입가: {entry_price}, 수량: {quantity})")

# =========================
# ✅ 시세 조회 폴백 함수
# =========================
# =========================
# ✅ 시세 데이터 재시도 및 폴백 래퍼 (bitget_Ejftkdhvkf.py 동일)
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

_원본_GetCurrentPrice = LsiUS.GetCurrentPrice
_원본_GetOhlcv = LsiUS.GetOhlcv

def _get_yf_current_price(stock_code):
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

    yf_price = _get_yf_current_price(stock_code)
    if yf_price is not None:
        print(f"[시세소스] {stock_code} 현재가 ← 야후 직접HTTP 폴백: {yf_price}")
        return float(yf_price)

    raise RuntimeError(f"{stock_code} LS 현재가 조회 실패: {last_err}")

def _GetOhlcv_with_retry(*args, **kwargs):
    market = args[0] if len(args) > 0 else kwargs.get("market", "UNKNOWN")
    stock_code = args[1] if len(args) > 1 else kwargs.get("stock_code", "UNKNOWN")
    limit = args[2] if len(args) > 2 else kwargs.get("limit", None)
    last_err = None

    for attempt in range(1, DATA_RETRY_COUNT + 1):
        try:
            _kw = dict(kwargs)
            if not (limit is not None and int(limit) <= 10):
                _kw.setdefault("source", "yf_auto")
            ohlcv = _원본_GetOhlcv(*args, **_kw)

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

        print(f"[OHLCV 재시도 {attempt}/{DATA_RETRY_COUNT}] {market} {stock_code} - {last_err}")
        time.sleep(DATA_RETRY_SLEEP_SEC)

    raise RuntimeError(f"{stock_code} OHLCV 조회 실패: {last_err}")

# LS 데이터 함수를 재시도/폴백 버전으로 패치
LsiUS.GetCurrentPrice = _GetCurrentPrice_with_retry
LsCommon.GetOhlcv = _GetOhlcv_with_retry

def _norm_pct_ratio(val) -> float:
    try:
        v = float(val or 0.0)
    except Exception:
        return 0.0
    if v <= 0:
        return 0.0
    return (v / 100.0) if v >= 1.0 else v

def extract_prev_close_safe(ohlcv, now_et=None):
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

        if last_bar_date is not None and today_et.weekday() < 5 and last_bar_date < today_et:
            cand = ohlcv["close"].iloc[-1]
        elif len(ohlcv) >= 2:
            cand = ohlcv["close"].iloc[-2]
        else:
            return None

        if not _값이_비정상(cand):
            return float(cand)
    except Exception:
        pass
    return None

def evaluate_crash_trigger(open_price, current_price, prev_close=None):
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
            f"시가대비 -{open_drop_pct:.2f}%(기준 -{open_thr*100:.1f}%) & "
            f"전일종가({prev_f:.2f})대비 -{prev_drop_pct:.2f}%(기준 -{prev_thr*100:.1f}%) 급락"
        )
    elif hit_open:
        reason_str = f"시가대비 -{open_drop_pct:.2f}% 급락 (기준 -{open_thr*100:.1f}%)"
    elif hit_prev:
        reason_str = f"전일종가({prev_f:.2f})대비 -{prev_drop_pct:.2f}% 급락 (기준 -{prev_thr*100:.1f}%)"
    else:
        prev_part = f", 전일비 {-prev_drop_pct:+.2f}%" if prev_drop_pct is not None else ""
        reason_str = f"급락 미달 (시가대비 {-open_drop_pct:+.2f}%{prev_part})"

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
    is_met = False if blocked_by_direction else bool(hit_open or hit_prev_close)

    formula_parts = [f"현재가 ≤ 시가×{(1.0 - open_thr):.3f}"]
    if prev_thr > 0.0:
        formula_parts.append(f"전일종가×{(1.0 - prev_thr):.3f}")
    or_expr = " OR ".join(formula_parts)
    condition_formula = f"전일비 < 0% & ({or_expr})" if (direction_filter and prev_f > 0.0) else or_expr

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


def extract_daily_ma_alignment(ohlcv, current_price=None, fast_period=None, slow_period=None) -> dict:
    """일봉 OHLCV 기준 단기/중기 이동평균선(기본 20MA / 50MA) 및 완전 역배열(현재가 < 20MA < 50MA) 판정."""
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


def evaluate_short_surge_trigger(open_price, current_price, prev_close=None):
    """당일 시가 대비 급등률 OR 전일 종가 대비 급등률을 판정합니다."""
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
    """오사(Short 진입) 1차 조건 판정기."""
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


def evaluate_and_update_short_switch(stock_code, long_brake_cnt, underwater_cnt, has_rescue_waiting, persist=True):
    """오사떨팔 가동 범위(7~13차) 및 히스테리시스 스위치 상태를 평가합니다."""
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
            f"→ 극단 바닥 V자 반등 방어 및 롱 재원 보호를 위해 신규 숏 차단)"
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

    if persist:
        stock_dict["short_switch_active"] = bool(new_active)
        stock_dict["short_switch_max_cap_blocked"] = bool(is_over_max_cap)
        stock_dict["short_switch_reason"] = reason_str
        stock_dict["short_switch_updated_at"] = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")
        save_round_state(state)

    can_enter_short_window = bool(new_active and (not is_over_max_cap))
    return can_enter_short_window, new_active, is_over_max_cap, reason_str

def get_market_prices(stock_code, exchange, symbol):
    """LS 시세 조회 (실패 시 야후 및 비트겟 선물 시세 폴백)"""
    ohlcv = LsCommon.GetOhlcv("US", stock_code)
    current_price = None
    try:
        current_price = LsiUS.GetCurrentPrice(stock_code)
    except Exception as e:
        print(f"[현재가 조회 실패] {e}")

    futures_price = get_current_futures_price(exchange, symbol)
    if current_price is None:
        current_price = futures_price
        print(f"[시세소스] 비트겟 선물 현재가 대체 사용: {current_price}")

    open_price = float(ohlcv["open"].iloc[-1])
    return current_price, open_price, futures_price, ohlcv

# =========================
# ✅ 수동 매수 메인 프로세스 (Long / Short 양방향)
# =========================
def _build_short_status_snapshot(stock_code, stock_all, current_price, open_price, prev_close, ohlcv, base_invest_money, available_usdt, persist_switch=False):
    """오사떨팔(Short) 현황 요약 및 진입 판단에 필요한 모든 지표를 계산합니다."""
    if stock_all is not None and not stock_all.empty:
        pos_series = stock_all["포지션"].apply(_norm_position_side) if "포지션" in stock_all.columns else pd.Series("LONG", index=stock_all.index)
        long_data = stock_all[pos_series == "LONG"]
        short_data = stock_all[pos_series == "SHORT"]
    else:
        long_data = pd.DataFrame()
        short_data = pd.DataFrame()

    active_long_rows = long_data[long_data["매도가"].isna()] if not long_data.empty else pd.DataFrame()
    long_bd = count_active_round_breakdown(active_long_rows)

    active_short_rows = short_data[short_data["매도가"].isna()] if not short_data.empty else pd.DataFrame()
    short_bd = count_active_short_round_breakdown(active_short_rows)

    state = load_round_state()
    long_rounds_map = state.get(stock_code, {}).get("rounds", {})
    underwater_cnt, has_rescue_waiting = _count_long_underwater_and_rescue(long_rounds_map, current_price=current_price)

    can_short_window, switch_active, over_max_cap, switch_reason = evaluate_and_update_short_switch(
        stock_code,
        long_brake_cnt=long_bd["brake_cnt"],
        underwater_cnt=underwater_cnt,
        has_rescue_waiting=has_rescue_waiting,
        persist=persist_switch,
    )

    ma_info = extract_daily_ma_alignment(ohlcv, current_price=current_price)
    short_eval = evaluate_short_entry_condition(
        open_price=open_price,
        current_price=current_price,
        prev_close=prev_close,
    )
    is_surge, surge_reason, _, _ = evaluate_short_surge_trigger(open_price, current_price, prev_close)
    cur_surge_streak = get_short_surge_dummy_streak(stock_code)
    max_surge_streak = get_short_surge_dummy_max_streak()
    under_surge_limit = (max_surge_streak == 0) or (cur_surge_streak < max_surge_streak)

    short_invest_usdt = float(base_invest_money) * float(SHORT_INVEST_RATIO)
    reserve_required_usdt = float(base_invest_money) * float(SHORT_RESERVE_LONG_UNITS)
    has_enough_reserve = (available_usdt < 0) or (available_usdt >= short_invest_usdt + reserve_required_usdt)

    return {
        "long_data": long_data,
        "short_data": short_data,
        "long_bd": long_bd,
        "short_bd": short_bd,
        "underwater_cnt": underwater_cnt,
        "has_rescue_waiting": has_rescue_waiting,
        "can_short_window": can_short_window,
        "switch_active": switch_active,
        "over_max_cap": over_max_cap,
        "switch_reason": switch_reason,
        "ma_info": ma_info,
        "short_eval": short_eval,
        "is_surge": is_surge,
        "surge_reason": surge_reason,
        "cur_surge_streak": cur_surge_streak,
        "max_surge_streak": max_surge_streak,
        "under_surge_limit": under_surge_limit,
        "short_invest_usdt": short_invest_usdt,
        "reserve_required_usdt": reserve_required_usdt,
        "has_enough_reserve": has_enough_reserve,
    }


def _print_short_summary_block(snap, symbol, stock_code, next_short_round, available_usdt):
    """오사떨팔(Short) 현황 요약 블록을 콘솔에 출력합니다."""
    s_bd = snap["short_bd"]
    s_parts = [f"실매수 {s_bd['real_cnt']}"]
    if s_bd["funds_dummy_cnt"] > 0:
        s_parts.append(f"잔고더미 {s_bd['funds_dummy_cnt']}")
    if s_bd["surge_dummy_cnt"] > 0:
        s_parts.append(f"급등더미 {s_bd['surge_dummy_cnt']}[상한제외]")
    s_breakdown = f" ({' / '.join(s_parts)})" if s_bd["dummy_cnt"] > 0 else ""

    ma_info = snap["ma_info"]
    ma_str = (
        f"현재가 {ma_info['ref_price']:.2f} vs {SHORT_BEAR_FAST_MA}MA {ma_info['ma_fast']:.2f} vs {SHORT_BEAR_SLOW_MA}MA {ma_info['ma_slow']:.2f}"
        if (ma_info["ma_fast"] > 0 and ma_info["ma_slow"] > 0)
        else "이동평균 데이터 부족(미충족)"
    )
    ma_badge = "✅ 역배열(현재가<20MA<50MA)" if ma_info["is_bear_aligned"] else "❌ 역배열 미충족"
    if not SHORT_REQUIRE_BEAR_MA_ALIGNMENT:
        ma_badge += " [필터 OFF]"

    s_eval = snap["short_eval"]
    s_daily_disp = f" | 전일비: {s_eval['daily_change_pct']:+.2f}%" if s_eval["daily_change_pct"] is not None else ""
    s_prev_tgt = (
        f" | 기준②(전일종가): {s_eval['prev_close_target']:.4f} (+{SHORT_PREV_CLOSE_RISE_PCT*100:.1f}%)"
        if s_eval["prev_close_target"] is not None
        else ""
    )
    streak_disp = format_short_surge_streak(snap["cur_surge_streak"], snap["max_surge_streak"], compact=False)
    win_status = (
        f"⛔ 상한 차단 (롱 브레이크 {snap['long_bd']['brake_cnt']} > {SHORT_SWITCH_MAX_LONG_ROUNDS}차)"
        if snap["over_max_cap"]
        else ("🟢 ON (가동 허용)" if snap["can_short_window"] else "🔴 OFF (대기)")
    )
    reserve_status = (
        "✅ 충분"
        if snap["has_enough_reserve"]
        else f"⚠️ 부족 (숏 {snap['short_invest_usdt']:.1f} + 롱예비 {snap['reserve_required_usdt']:.1f} = {snap['short_invest_usdt'] + snap['reserve_required_usdt']:.1f} > 가용 {available_usdt:.2f})"
    )

    print(f"\n📉 [오사떨팔(Short) 현황 요약]")
    print(f"  • 전략 활성화    : {'ON (True)' if ENABLE_SHORT_STRATEGY else 'OFF (False)'} | 가동 범위: 롱 {SHORT_SWITCH_ON_LONG_ROUNDS}~{SHORT_SWITCH_MAX_LONG_ROUNDS}차 (해제 {SHORT_SWITCH_OFF_LONG_ROUNDS}차)")
    print(f"  • 스위치 상태    : {win_status} — {snap['switch_reason']}")
    print(f"  • 숏 보유 차수   : 전체 {s_bd['total_cnt']}개{s_breakdown} | 상한기준 {s_bd['brake_cnt']}/{SHORT_MAX_ACTIVE_ROUNDS}개 | 다음 숏차수: {next_short_round}")
    print(f"  • 일봉 역배열    : {ma_badge} ({ma_str})")
    print(f"  • 숏 진입기준    : ①시가 +{SHORT_BUY_RISE_PCT*100:.1f}% ({s_eval['open_target']:.4f}){s_prev_tgt} | 현재가 시가대비 {s_eval['open_change_pct']:+.2f}%{s_daily_disp}")
    print(f"  • 숏 1차 조건    : {'✅ 조건 충족' if s_eval['is_met'] else '❌ 조건 미충족'} ({s_eval['reason_summary']})")
    print(f"  • 숏 급등더미    : {'ON (최대 ' + str(SHORT_SURGE_MAX_STREAK) + '회)' if ENABLE_SHORT_SURGE_DUMMY else 'OFF (적극적 구제 부스터형)'} | 진행: {streak_disp} | 당일급등: {snap['surge_reason']}")
    print(f"  • 숏 투자금/예비 : 1회 {snap['short_invest_usdt']:.1f} USDT ({SHORT_INVEST_RATIO:.1f}x) | 롱 예비금 {snap['reserve_required_usdt']:.1f} USDT ({SHORT_RESERVE_LONG_UNITS:.1f}x) → {reserve_status}")
    print(f"  • 숏 익절/손절   : 익절 -{SHORT_SELL_PROFIT_PCT*100:.1f}% / 하드손절 +{SHORT_HARD_STOP_LOSS_PCT*100:.1f}% (선물 심볼: {symbol}, 종목: {stock_code})")


def _execute_manual_long(exchange, symbol, stock_code, stock_all, df, check_only: bool, force: bool):
    long_data = stock_all[stock_all["포지션"].apply(_norm_position_side) == "LONG"] if (stock_all is not None and not stock_all.empty and "포지션" in stock_all.columns) else (stock_all if stock_all is not None else pd.DataFrame())
    active_rows = long_data[long_data["매도가"].isna()] if not long_data.empty else pd.DataFrame()
    breakdown = count_active_round_breakdown(active_rows)
    active_cnt = breakdown["total_cnt"]
    real_cnt = breakdown["real_cnt"]
    dummy_cnt = breakdown["dummy_cnt"]
    funds_dummy_cnt = breakdown["funds_dummy_cnt"]
    crash_dummy_cnt = breakdown["crash_dummy_cnt"]
    brake_cnt = breakdown["brake_cnt"]

    hold_parts = [f"실매수 {real_cnt}"]
    if funds_dummy_cnt > 0:
        hold_parts.append(f"잔고더미 {funds_dummy_cnt}")
    if crash_dummy_cnt > 0:
        hold_parts.append(f"급락더미 {crash_dummy_cnt}[브레이크 제외]")
    hold_breakdown = f" ({' / '.join(hold_parts)})" if dummy_cnt > 0 else ""

    next_round = 가능다음차수(stock_all, allow_overflow=force) if not stock_all.empty else 1
    if next_round is None and not force and not check_only:
        msg = (
            f"⏸️ [수동 매수 보류 - 최대 차수 제한] {stock_code}\n"
            f"🔹 브레이크 기준 보유 차수({brake_cnt}개 / 전체 {active_cnt}개{hold_breakdown})가 최대 상한({MAX_ACTIVE_ROUNDS}개)에 도달했습니다.\n"
            f"💡 강제로 추가 매수하려면 `python manual_buy.py --force` 를 사용하세요."
        )
        print(f"\n⚠️ 브레이크 보유 차수({brake_cnt}개 / 전체 {active_cnt}개)가 상한({MAX_ACTIVE_ROUNDS}개)에 도달하여 보류합니다. (강제 집행: --force)")
        telegram_alert.SendMessage(msg)
        return
    if force and brake_cnt >= MAX_ACTIVE_ROUNDS:
        print(f"\n⚠️ [경고] 브레이크 보유 차수 상한({brake_cnt}/{MAX_ACTIVE_ROUNDS}개)에 도달했으나 --force 옵션으로 {next_round}차 강제 진행합니다.")

    base_invest_money = 투자금시트_초기화_및_불러오기(stock_code, INITIAL_INVEST_USDT)

    # 2. 시세 데이터 조회
    current_price, open_price, futures_price, ohlcv = get_market_prices(stock_code, exchange, symbol)
    highest_price = 과거_고점찾기(stock_code, ohlcv)
    prev_close = extract_prev_close_safe(ohlcv)

    # 3. 매수 조건 계산
    is_heavy_hold = brake_cnt >= HEAVY_HOLD_ROUND_THRESHOLD
    effective_buy_drop_pct = HEAVY_HOLD_BUY_DROP_PCT if is_heavy_hold else BUY_DROP_PCT
    effective_prev_close_buy_drop_pct = HEAVY_HOLD_PREV_CLOSE_BUY_DROP_PCT if is_heavy_hold else BUY_PREV_CLOSE_DROP_PCT

    buy_eval = evaluate_buy_condition(
        open_price=open_price,
        current_price=current_price,
        prev_close=prev_close,
        open_drop_pct=effective_buy_drop_pct,
        prev_close_drop_pct=effective_prev_close_buy_drop_pct,
        direction_filter=BUY_DAILY_DIRECTION_FILTER,
    )
    target_buy_threshold = buy_eval["open_target"] if buy_eval["open_target"] is not None else (open_price * (1.0 - effective_buy_drop_pct))
    drop_pct_from_open = buy_eval["open_change_pct"]
    high_drop_condition = ((highest_price - current_price) / highest_price >= HIGH_DROP_THRESHOLD) if highest_price else False
    high_drop_rate = ((highest_price - current_price) / highest_price * 100.0) if highest_price else 0.0
    is_crash, crash_reason_str, _, _ = evaluate_crash_trigger(open_price, current_price, prev_close)
    cur_crash_streak = get_crash_dummy_streak(stock_code)
    max_crash_streak = get_crash_dummy_max_streak()
    under_crash_limit = (max_crash_streak == 0) or (cur_crash_streak < max_crash_streak)
    skip_crash_dummy = bool(CRASH_DUMMY_SKIP_ON_HIGH_DROP and high_drop_condition)

    # 4. 투자금 및 가용 잔고 계산
    invest_multiplier = HIGH_DROP_INVEST_MULTIPLIER if high_drop_condition else 1.0
    adjusted_investment = base_invest_money * invest_multiplier
    available_usdt = get_available_usdt(exchange)

    is_condition_met = buy_eval["is_met"]

    # 상태 브리핑 출력
    streak_disp = format_crash_streak(cur_crash_streak, max_crash_streak, compact=False)
    daily_chg_disp = f" | 전일비: {buy_eval['daily_change_pct']:+.2f}%" if buy_eval["daily_change_pct"] is not None else ""
    prev_target_disp = (
        f" | 기준가②(전일종가): {buy_eval['prev_close_target']:.4f} USD (-{effective_prev_close_buy_drop_pct*100:.1f}%)"
        if buy_eval["prev_close_target"] is not None
        else ""
    )
    print(f"\n📊 [시세 및 Long 조건 분석 보고]")
    print(f"  • 대상 종목: {stock_code} (선물 심볼: {symbol})")
    print(f"  • 보유 차수: 전체 {active_cnt}개{hold_breakdown} | 브레이크 {brake_cnt}/{MAX_ACTIVE_ROUNDS}개 {'(과부하 방어 -3.0%/-4.5% 적용)' if is_heavy_hold else ''}")
    print(f"  • 다음 진입 차수: {next_round if next_round is not None else '상한 도달(보류)'}")
    print(f"  • 당일 시가(Open): {open_price:.4f} USD" + (f" | 전일 종가: {prev_close:.4f} USD" if prev_close else ""))
    print(f"  • 현재가(Price)  : {current_price:.4f} USD (시가대비: {drop_pct_from_open:+.2f}%{daily_chg_disp})")
    print(f"  • 기준가①(시가)  : {target_buy_threshold:.4f} USD (-{effective_buy_drop_pct*100:.1f}%){prev_target_disp}")
    print(f"  • 전일비 필터    : {'ON (전일비 < 0% 필수)' if BUY_DAILY_DIRECTION_FILTER else 'OFF'}")
    print(f"  • 급락더미 토글  : {'ON (True)' if ENABLE_CRASH_DUMMY_BUY else 'OFF (False)'} | 현재 진행: {streak_disp}")
    print(f"  • 당일 급락 판정 : {'🛡️ 급락 충족 (' + crash_reason_str + ')' if is_crash else '일반 구간 (' + crash_reason_str + ')'}")
    print(f"  • 40일 최고가    : {highest_price:.4f} USD (낙폭: {high_drop_rate:.2f}%)")
    print(f"  • 대폭락 증액조건: {'충족 (1.5배 증액)' if high_drop_condition else '미충족 (기본금액)'}")
    print(f"  • 필요 투자금    : 약 {adjusted_investment:.1f} USDT (기본 {base_invest_money} USDT)")
    print(f"  • 비트겟 가용잔고: {available_usdt:.2f} USDT")
    print(f"  • 매수 조건 부합 : {'✅ 조건 충족' if is_condition_met else '❌ 조건 미충족'} ({buy_eval['reason_summary']})")

    # [조회 전용 모드] 오사떨팔(Short) 현황 요약도 함께 출력
    if check_only:
        snap = _build_short_status_snapshot(
            stock_code, stock_all, current_price, open_price, prev_close, ohlcv, base_invest_money, available_usdt, persist_switch=False
        )
        next_short_round = 가능다음숏차수(stock_all, allow_overflow=False) if not stock_all.empty else 1
        _print_short_summary_block(snap, symbol, stock_code, next_short_round, available_usdt)
        print("\n🔎 [--check-only 모드] 주문을 실행하지 않고 상태 조회를 완료했습니다.")
        return

    # [매수 조건 미충족 시 처리]
    if not is_condition_met and not force:
        prev_line = f" | 📅 전일종가: {prev_close:.2f}" if prev_close else ""
        prev_target_line = (
            f" | 기준②(전일종가): {buy_eval['prev_close_target']:.2f} (-{effective_prev_close_buy_drop_pct*100:.1f}%)"
            if buy_eval["prev_close_target"] is not None
            else ""
        )
        msg = (
            f"⏸️ [수동 매수 보류] {stock_code} 매수 조건 미충족\n"
            f"🔹 현재 진입 예정 차수: {next_round}차\n"
            f"🔹 조건: {buy_eval['condition_formula']}\n"
            f"📈 당일 시가: {open_price:.2f}{prev_line} | 💲 현재가: {current_price:.2f}\n"
            f"🎯 기준①(시가): {target_buy_threshold:.2f} (-{effective_buy_drop_pct*100:.1f}%){prev_target_line}\n"
            f"📊 현재 변동률: 시가대비 {drop_pct_from_open:+.2f}%{daily_chg_disp}\n"
            f"📝 사유: {buy_eval['reason_summary']}\n"
            f"💡 강제로 매수하시려면 `python manual_buy.py --force` 를 사용하세요."
        )
        print(f"\n⚠️ 매수 조건 미충족: {buy_eval['reason_summary']}")
        print("💡 매수를 강제 집행하려면 '--force' 옵션을 붙여 실행하세요.")
        telegram_alert.SendMessage(msg)
        return

    # [급락 방어 전략적 더미 구간 안전 가드 (--force 미사용 시)]
    if not force and ENABLE_CRASH_DUMMY_BUY and (not skip_crash_dummy) and is_crash and under_crash_limit:
        next_streak_lbl = format_crash_streak(cur_crash_streak + 1, max_crash_streak, compact=True)
        msg = (
            f"🛡️ [수동 매수 보류 - 급락 방어 구간] {stock_code}\n"
            f"🔹 당일은 급락 방어 더미({next_streak_lbl}) 대상 구간입니다 ({crash_reason_str}).\n"
            f"💡 정기 점검 시 자동 봇이 전략적 더미 차수를 기록하며, 지금 즉시 실매수를 강제하려면 `python manual_buy.py --force` 를 실행하세요."
        )
        print(f"\n🛡️ [급락 방어 구간] 당일 급락 조건 충족({crash_reason_str}, 진행 {streak_disp})으로 기본 수동 실매수를 보류합니다.")
        print("💡 즉시 실매수를 원하시면 `python manual_buy.py --force` 를 사용하세요.")
        telegram_alert.SendMessage(msg)
        return

    # [가용 잔고 부족 점검]
    if 0 <= available_usdt < adjusted_investment:
        msg = (
            f"🚨 [보유금 부족] 떨사오팔 {stock_code} {next_round}차 수동 매수 보류\n"
            f"🔹 사유: 비트겟 선물 가용 USDT가 필요 투자금보다 부족합니다.\n"
            f"💵 필요 투자금: 약 {adjusted_investment:.1f} USDT\n"
            f"💰 가용 잔고: {available_usdt:.2f} USDT\n"
            f"💡 조치: 비트겟 선물 계좌에 USDT를 보충 후 다시 실행해 주세요."
        )
        print(f"\n❌ [보유금 부족] 필요: {adjusted_investment:.1f} USDT > 가용: {available_usdt:.2f} USDT")
        telegram_alert.SendMessage(msg)
        return

    # 5. 주문 수량 산출 및 선물 롱 매수 주문 실행
    print(f"\n⚡ [{ '강제' if force and not is_condition_met else '정상' } 수동 매수 실행 시작]")
    amount = usdt_to_amount(exchange, symbol, adjusted_investment, futures_price)
    print(f"📦 주문 수량: {amount} (계산 선물현재가: {futures_price:.4f})")

    try:
        order, order_price = place_open_long(exchange, symbol, amount)
        print(f"📨 주문 접수 완료:", order)
    except ccxt.InsufficientFunds as e:
        msg = (
            f"🚨 [보유금 부족] 떨사오팔 {stock_code} {next_round}차 수동 매수 실패\n"
            f"🔹 거래소 거절: 증거금 부족 (InsufficientFunds)\n"
            f"💵 주문 금액: 약 {adjusted_investment:.1f} USDT (수량: {amount})"
        )
        telegram_alert.SendMessage(msg)
        print(f"[주문 거절 - 잔고 부족] {e}")
        return
    except Exception as e:
        print(f"❌ [주문 실패] {e}")
        telegram_alert.SendMessage(f"🚨 [수동 매수 에러] {stock_code} {next_round}차 주문 실패: {e}")
        return

    # 6. 체결 확인 및 미체결 처리
    fallback_buy = float(order_price) if order_price is not None else float(futures_price)
    order_id = order.get("id") if isinstance(order, dict) else None
    if order_id:
        filled_ok, _ = wait_order_filled(exchange, order_id, symbol)
        if not filled_ok and USE_LIMIT_ORDER:
            cancel_order_safe(exchange, order_id, symbol)
            telegram_alert.SendMessage(f"⚠️ 떨사오팔(Bitget) {stock_code} {next_round}차 수동 매수 지정가 미체결 → 취소")
            print("❌ 지정가 주문 미체결로 취소되었습니다.")
            return

    # 7. 실제 체결가 및 수량 회수
    real_buy_price, real_buy_qty, _ = 체결가_조회(exchange, symbol, order, fallback_buy, amount)
    buy_amt = real_buy_qty

    # 8. 엑셀 매매기록 및 JSON 상태 동기화 저장
    reset_crash_dummy_cycle(
        stock_code,
        reason=("수동 강제(--force) 실매수 체결로 급락더미 사이클 초기화" if force else "수동 조건 실매수 체결로 급락더미 사이클 초기화"),
    )
    매수기록(stock_code, next_round, real_buy_price, buy_amt, high_drop_condition)

    # 9. 텔레그램 및 구글 시트 알림
    invest_suffix = f" → 증액({HIGH_DROP_INVEST_MULTIPLIER:.1f}배) 적용" if high_drop_condition else ""
    target_sell_price = real_buy_price * (1.0 + SELL_PROFIT_PCT)
    prev_str = f" | 📅 전일종가: {prev_close:.2f}" if (prev_close is not None and prev_close > 0) else ""
    buy_kind_desc = "수동 강제 매수 (--force)" if (force and not is_condition_met) else f"수동 조건 매수 ({buy_eval['reason_summary']})"

    msg = (
        f"🟢 [수동 매수 실행] 떨사오팔 {stock_code} {next_round}차 매수 완료\n"
        f"🔹 구분: {buy_kind_desc}\n"
        f"📈 당일 시가(LS): {open_price:.2f}{prev_str} | 💲 체결시 현재가: {current_price:.2f}\n"
        f"📉 매수체결가(Bitget): {real_buy_price:.4f}\n"
        f"🎯 1차 목표가(+{SELL_PROFIT_PCT*100:.1f}%): {target_sell_price:.4f}\n"
        f"💵 투자금: {base_invest_money}{invest_suffix} USDT\n"
        f"📊 체결 수량: {buy_amt}주\n"
        f"📅 매수일: {datetime.now(KST).strftime('%Y-%m-%d')}\n"
        f"📊 고점 대비 낙폭률: {high_drop_rate:.2f}%\n"
        f"💡 24시간 봇이 자동으로 해당 차수의 매도 감시(목표가 도달 시 익절)를 시작합니다."
    )
    telegram_alert.SendMessage(msg)

    try:
        sheet_logger.log_trade(
            action="BUY",
            side="LONG",
            symbol=symbol,
            level=f"{next_round}차(수동)",
            price=real_buy_price,
            amount=buy_amt,
            event="BUY",
            note=f"떨사 수동 매수 실행 ({buy_kind_desc}, 낙폭률 {high_drop_rate:.2f}%)"
        )
        _sync_bot_state_to_sheet(exchange, symbol, stock_code)
        sheet_logger.flush(timeout=10.0)
    except Exception as e:
        print(f"[구글 시트 로깅 경고] {e}")

    print("\n🎉 [수동 매수 완료] 모든 처리가 정상적으로 완료되었습니다.")
    print(f"👉 엑셀 매매기록 및 {ROUND_STATE_FILE} 에 {next_round}차가 등록되었습니다.")
    print("👉 24시간 실행 중인 bitget_Ejftkdhvkf.py 가 다음 턴부터 이 포지션을 자동 매도 감시합니다.")


def _execute_manual_short(exchange, symbol, stock_code, stock_all, check_only: bool, force: bool):
    base_invest_money = 투자금시트_초기화_및_불러오기(stock_code, INITIAL_INVEST_USDT)
    current_price, open_price, futures_price, ohlcv = get_market_prices(stock_code, exchange, symbol)
    prev_close = extract_prev_close_safe(ohlcv)
    available_usdt = get_available_usdt(exchange)

    snap = _build_short_status_snapshot(
        stock_code, stock_all, current_price, open_price, prev_close, ohlcv, base_invest_money, available_usdt,
        persist_switch=(not check_only),
    )
    next_short_round = 가능다음숏차수(stock_all, allow_overflow=force) if (stock_all is not None and not stock_all.empty) else 1
    _print_short_summary_block(snap, symbol, stock_code, next_short_round, available_usdt)

    if check_only:
        print("\n🔎 [--check-only 모드] 주문을 실행하지 않고 오사떨팔(Short) 상태 조회를 완료했습니다.")
        return

    if not ENABLE_SHORT_STRATEGY and not force:
        print("\n⏸️ ENABLE_SHORT_STRATEGY = False 설정으로 숏 수동 진입을 보류합니다. (--force로 강제 가능)")
        return

    if next_short_round is None and not force:
        s_bd = snap["short_bd"]
        msg = (
            f"⏸️ [숏 수동 진입 보류 - 최대 차수 제한] {stock_code}\n"
            f"🔹 숏 상한 기준 보유({s_bd['brake_cnt']}개 / 전체 {s_bd['total_cnt']}개)가 상한({SHORT_MAX_ACTIVE_ROUNDS}개)에 도달했습니다.\n"
            f"💡 강제로 진입하려면 `python manual_buy.py --side short --force` 를 사용하세요."
        )
        print(f"\n⚠️ 숏 보유 차수 상한({s_bd['brake_cnt']}/{SHORT_MAX_ACTIVE_ROUNDS}개) 도달로 보류합니다.")
        telegram_alert.SendMessage(msg)
        return

    if not snap["can_short_window"] and not force:
        msg = (
            f"⏸️ [숏 수동 진입 보류 - 가동 범위/스위치 미충족] {stock_code}\n"
            f"🔹 사유: {snap['switch_reason']}\n"
            f"💡 강제로 진입하려면 `python manual_buy.py --side short --force` 를 사용하세요."
        )
        print(f"\n⚠️ 스위치/가동범위 미충족: {snap['switch_reason']}")
        telegram_alert.SendMessage(msg)
        return

    if SHORT_REQUIRE_BEAR_MA_ALIGNMENT and not snap["ma_info"]["is_bear_aligned"] and not force:
        msg = (
            f"⏸️ [숏 수동 진입 보류 - 일봉 역배열 미충족] {stock_code}\n"
            f"🔹 기준: 현재가 < {SHORT_BEAR_FAST_MA}MA < {SHORT_BEAR_SLOW_MA}MA\n"
            f"💡 강제로 진입하려면 `python manual_buy.py --side short --force` 를 사용하세요."
        )
        print("\n⚠️ 일봉 20MA < 50MA 역배열 조건 미충족으로 보류합니다.")
        telegram_alert.SendMessage(msg)
        return

    s_eval = snap["short_eval"]
    if not s_eval["is_met"] and not force:
        msg = (
            f"⏸️ [숏 수동 진입 보류 - 상승 기준 미충족] {stock_code}\n"
            f"🔹 조건: {s_eval['condition_formula']}\n"
            f"📝 사유: {s_eval['reason_summary']}\n"
            f"💡 강제로 진입하려면 `python manual_buy.py --side short --force` 를 사용하세요."
        )
        print(f"\n⚠️ 숏 진입 조건 미충족: {s_eval['reason_summary']}")
        telegram_alert.SendMessage(msg)
        return

    if not force and ENABLE_SHORT_SURGE_DUMMY and snap["is_surge"] and snap["under_surge_limit"]:
        next_streak_lbl = format_short_surge_streak(snap["cur_surge_streak"] + 1, snap["max_surge_streak"], compact=True)
        msg = (
            f"🛡️ [숏 수동 진입 보류 - 급등 방어 구간] {stock_code}\n"
            f"🔹 당일은 급등 방어 더미({next_streak_lbl}) 대상 구간입니다 ({snap['surge_reason']}).\n"
            f"💡 강제로 실진입하려면 `python manual_buy.py --side short --force` 를 사용하세요."
        )
        print(f"\n🛡️ [숏 급등 방어 구간] {snap['surge_reason']} — 기본 수동 실진입을 보류합니다.")
        telegram_alert.SendMessage(msg)
        return

    short_invest_usdt = snap["short_invest_usdt"]
    reserve_required = 0.0 if force else snap["reserve_required_usdt"]
    total_required = short_invest_usdt + reserve_required
    if 0 <= available_usdt < total_required:
        msg = (
            f"🚨 [보유금/예비금 부족] 오사떨팔 {stock_code} 숏 {next_short_round}차 수동 진입 보류\n"
            f"💵 숏 투자금: {short_invest_usdt:.1f} USDT + 롱 예비금: {reserve_required:.1f} USDT (총 필요 {total_required:.1f} USDT)\n"
            f"💰 가용 잔고: {available_usdt:.2f} USDT"
        )
        print(f"\n❌ [보유금/예비금 부족] 필요: {total_required:.1f} USDT > 가용: {available_usdt:.2f} USDT")
        telegram_alert.SendMessage(msg)
        return

    print(f"\n⚡ [{'강제' if force else '정상'} 오사떨팔(Short) 수동 진입 시작]")
    amount = usdt_to_amount(exchange, symbol, short_invest_usdt, futures_price)
    print(f"📦 주문 수량: {amount} (투자금 {short_invest_usdt:.1f} USDT, 선물현재가 {futures_price:.4f})")

    try:
        order, order_price = place_open_short(exchange, symbol, amount)
        print("📨 숏 주문 접수 완료:", order)
    except ccxt.InsufficientFunds as e:
        telegram_alert.SendMessage(f"🚨 [보유금 부족] 오사떨팔 {stock_code} 숏 {next_short_round}차 실패 (InsufficientFunds)")
        print(f"[숏 주문 거절 - 잔고 부족] {e}")
        return
    except Exception as e:
        print(f"❌ [숏 주문 실패] {e}")
        telegram_alert.SendMessage(f"🚨 [숏 수동 진입 에러] {stock_code} 숏 {next_short_round}차 실패: {e}")
        return

    fallback_entry = float(order_price) if order_price is not None else float(futures_price)
    order_id = order.get("id") if isinstance(order, dict) else None
    if order_id:
        filled_ok, _ = wait_order_filled(exchange, order_id, symbol)
        if not filled_ok and USE_LIMIT_ORDER:
            cancel_order_safe(exchange, order_id, symbol)
            telegram_alert.SendMessage(f"⚠️ 오사떨팔(Bitget) {stock_code} 숏 {next_short_round}차 지정가 미체결 → 취소")
            print("❌ 지정가 숏 주문 미체결로 취소되었습니다.")
            return

    real_entry_price, real_qty, _ = 체결가_조회(exchange, symbol, order, fallback_entry, amount)
    reset_short_surge_dummy_cycle(
        stock_code,
        reason=("숏 수동 강제(--force) 실진입으로 급등더미 사이클 초기화" if force else "숏 수동 조건 실진입으로 급등더미 사이클 초기화"),
    )
    숏진입기록(stock_code, next_short_round, real_entry_price, real_qty)

    target_cover_price = real_entry_price * (1.0 - SHORT_SELL_PROFIT_PCT)
    stop_loss_price = real_entry_price * (1.0 + SHORT_HARD_STOP_LOSS_PCT)
    kind_desc = "숏 수동 강제 진입 (--force)" if force else f"숏 수동 조건 진입 ({s_eval['reason_summary']})"
    msg = (
        f"🔴 [숏 수동 진입 완료] 오사떨팔 {stock_code} 숏 {next_short_round}차 진입\n"
        f"🔹 구분: {kind_desc}\n"
        f"📈 진입체결가(Bitget): {real_entry_price:.4f}\n"
        f"🎯 목표 익절가(-{SHORT_SELL_PROFIT_PCT*100:.1f}%): {target_cover_price:.4f} | 🛑 하드손절(+{SHORT_HARD_STOP_LOSS_PCT*100:.1f}%): {stop_loss_price:.4f}\n"
        f"💵 투자금: {short_invest_usdt:.1f} USDT | 📊 체결 수량: {real_qty}주"
    )
    telegram_alert.SendMessage(msg)

    try:
        sheet_logger.log_trade(
            action="BUY",
            side="SHORT",
            symbol=symbol,
            level=f"숏 {next_short_round}차(수동)",
            price=real_entry_price,
            amount=real_qty,
            event="SHORT_OPEN",
            note=f"오사 수동 숏 진입 실행 ({kind_desc})"
        )
        _sync_bot_state_to_sheet(exchange, symbol, stock_code)
        sheet_logger.flush(timeout=10.0)
    except Exception as e:
        print(f"[구글 시트 로깅 경고] {e}")

    print("\n🎉 [숏 수동 진입 완료] 모든 처리가 정상적으로 완료되었습니다.")
    print(f"👉 엑셀 매매기록 및 {ROUND_STATE_FILE} 의 short_rounds 에 숏 {next_short_round}차가 등록되었습니다.")


def execute_manual_buy(check_only: bool = False, force: bool = False, side: str = "long"):
    side_norm = _norm_position_side(side)
    print("=" * 60)
    print(f"🚀 [비트겟 떨사오팔 / 오사떨팔] 수동 진입 점검 및 실행 스크립트 시작 ({side_norm})")
    print(f"⏰ 실행시각: {datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S')} KST")
    print(f"⚙️ 실행모드: {'조회 전용 (--check-only)' if check_only else ('강제 진입 (--force)' if force else '기준 충족 시 진입 (기본)')} | 포지션: {side_norm}")
    print("=" * 60)

    LsCommon.SetChangeMode("REAL")
    exchange = create_exchange()
    symbol = resolve_symbol(exchange)
    stock_code = "SOXL"

    df = 매매기록불러오기()
    stock_all = df[df["종목"] == stock_code].copy() if not df.empty else pd.DataFrame()

    if side_norm == "SHORT":
        _execute_manual_short(exchange, symbol, stock_code, stock_all, check_only=check_only, force=force)
    else:
        _execute_manual_long(exchange, symbol, stock_code, stock_all, df, check_only=check_only, force=force)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="비트겟 떨사오팔(Long) / 오사떨팔(Short) 수동 진입 전용 스크립트")
    parser.add_argument("--check-only", action="store_true", help="주문 없이 현재 Long/Short 조건 및 가용 잔고만 조회")
    parser.add_argument("--force", action="store_true", help="매수/진입 조건 미달이어도 즉시 1회 강제 실행")
    parser.add_argument("--side", choices=["long", "short"], default="long", help="수동 진입 포지션 방향 선택 (기본: long)")
    args = parser.parse_args()

    execute_manual_buy(check_only=args.check_only, force=args.force, side=args.side)
