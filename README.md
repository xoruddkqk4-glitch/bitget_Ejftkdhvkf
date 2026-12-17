# 비트겟 떨사오팔 봇 (Bitget SOXL Futures Trading Bot)

미국 증시 레버리지 ETF(SOXL)의 주가 시세 및 기술 지표(LS증권 API)를 모니터링하여, 기준치 이상 하락 시 비트겟(Bitget) USDT 무기한선물 롱 포지션으로 분할 매수(떨사) 및 익절(오팔)하고, 장기 하락장/물림 구간(롱 `7~13차`)에서는 조건부 숏 포지션(오사떨팔)을 병행해 D 전략 구제 적립금을 부스팅하는 자동매매 봇입니다.

---

## 1. 주요 전략 및 동작 방식

- **시세 및 기술 지표 수집**: LS증권 API (`LS_Common_new.py`, `LS_API_Helper_US_new.py`)
- **선물 주문 실행**: CCXT 기반 Bitget 선물 인프라 (`SOXL/USDT:USDT`, Cross Margin)
- **떨사 (V3 방식 갭 반영 분할 매수 & 과부하 브레이크)**: 전일 종가 대비 하락(`daily_change < 0%`, `BUY_DAILY_DIRECTION_FILTER = True`)을 필수 조건으로 두고, **당일 시가 대비 `-1.5%`(`BUY_DROP_PCT`) OR 전일 종가 대비 `-3.0%`(`BUY_PREV_CLOSE_DROP_PCT`)** 하락 시 매수 실행 (단, **전략적 급락 더미를 제외한** 실매수+잔고부족 더미가 `10개` 이상일 때는 `-3.0% / -4.5%`로 매수 기준 강화, `15개` 상한 제한)
- **낙폭 과대 증액 매수**: 최근 40일 고점 대비 40% 이상 하락 시 투자금 1.5배 증액 매수
- **오팔 (보유일별 목표하향 + 2단계 추세추종 + D 전략 구제 적립금 상계 매도)**:
  - **보유일 기준 완전 통일 (`40일`)**: 일반 매수 및 대폭락(1.5배) 매수 모두 동일한 보유일 생애주기를 적용합니다.
  - **구간 1 (`0 ~ 25일`: 정상 수익 추구 `+2.5%`)**:
    - 매일 매수 확인 직전(미국 동부시간 평일 15:56 ET, 썸머타임 자동 반영: 하절기 04:56 KST / 동절기 05:56 KST) 하루 1회만 각 차수별 매수가 대비 1차 목표 수익률(`SELL_PROFIT_PCT = 2.5%`) 도달 여부를 점검합니다.
    - **방식 1 (추세 선검증)**: 1단계 통과 시점에 이미 `1h 5MA (완성봉 -0.4% 또는 실시간 비상 -1.8%)` 아래로 꺾여 있는 상태라면 2단계로 넘기지 않고 **100% 물량을 즉시 전량 익절**합니다.
    - **상승 추세 유지 시**: 설정된 분할익절 비율(`STAGE1_PARTIAL_SELL_PCT = 50`, 기본 50%)만큼 **즉시 분할익절**하여 수익과 가용 USDT를 선확보하고, **남은 잔여 물량(50%)은 최저보존선을 1차 목표 매도가(`target_price`)로 설정하여 2단계(추세추종)로 승격**합니다.
  - **구간 2 (`26 ~ 40일`: 본전 탈출 구간 `+0.2%`)**:
    - 장기 미결 차수로 넘어가는 것을 막기 위해 일일 점검 시 `매수가 × 1.002` (`+0.2%`) 도달 시 2단계 승격 없이 **즉시 100% 전량 탈출**합니다.
  - **구간 3 (`41일 이상`: 타임컷 강제 손절 폐지 → 구제 모드 전환)**:
    - `ENABLE_HARD_TIMECUT = False`에 따라 41일차부터 기계적 바닥 손절 대신 **구제 모드(`rescue_mode = True`)**로 전환하여 두 트랙으로 탈출합니다.
    - **트랙 A (방식 ② 손실 최소화 반등 추세추종)**: `deep_loss_seen` 플래그로 얕은 손실(`-0.1% ~ -9.9%`) 진입 차수의 41일차 절벽 손절을 차단(`+0.2%` 본전 대기)하고, `-10%` 이하 깊은 손실 경력 차수가 `-10%` 선을 회복할 때 `1h 5MA` 추세가 살아있으면 잔여 100%를 **`stage = 2`(초기 보존선 `-10%`) 추세추종**으로 승격합니다(이미 꺾인 경우 즉시 청산). 추세추종 중 **`+0.2%` 본전선 돌파 시 보존선을 `+0.2%`로 자동 상향 잠금(래칫)**하며, 손실 청산 시에는 `offset_pool_usdt`에서 우선 보전합니다.
    - **트랙 B (D 전략 구제 적립금 상계 소각)**: 구제 대기(`stage = 1`) 차수가 존재할 때 하위 차수 익절 순이익(`OFFSET_PROFIT_SAVE_RATIO = 1.0`)을 `offset_pool_usdt`에 적립하고, 최소 주문금액(`10.0 USDT`) 및 잔여 더스트 방어(`6.0 USDT`) 조건을 충족할 때마다 오래된 고가 구제 차수부터 부분/전량 상계 소각합니다.
  - **2단계 시나리오 ① (추세 꺾임 익절 - 초과 수익 & 노이즈 방어 + 급락 비상 탈출)**: 기본은 비트겟 선물 `1h`(1시간봉) 직전 완성봉 종가가 `5MA × (1 - TREND_MA_BUFFER_PCT)` (`5MA × 0.996`, `-0.4%` 버퍼) 아래로 하향 이탈 시 추세 꺾임 익절 매도하여 낮 시간대·주말장 횡보 및 순간 꼬리(휩소) 오작동 매도를 방지합니다. 여기에 완성봉 마감 전이라도 실시간 현재가가 `5MA × (1 - TREND_MA_INTRABAR_EMERGENCY_PCT)` (`5MA × 0.982`, `-1.8%` 비상 버퍼) 아래로 급락하면 1시간봉 마감을 기다리지 않고 즉시 비상 탈출합니다.
  - **2단계 시나리오 ② (보존선 방어 - 최소 이익 안전망)**: 보존선 밑으로 반락 시(`현재가 <= 보존선 × PRESERVATION_LINE_MULTIPLIER`) 잔여 물량을 즉시 방어 청산합니다.
  - **가중평균 원장 기록 및 복리 1회 정산**: 분할익절·부분구제상계·최종매도 체결을 합산한 **가중평균 매도가**와 **총 매도 수량(100%)**으로 엑셀 원장을 1줄 완결하며, 구제 적립금으로 전용되거나 보전된 금액을 반영해 `다음투자금` 복리 왜곡 없이 1회 정산합니다.
- **단일 5분 크론탭 통합 (`1-59/5 * * * *`) 및 썸머타임·조기폐장 자동 대응**: 미국 장 마감 4분 전인 **미국 동부시간(`America/New_York`) 평일 정규장 15시 56분(하절기 19:56 UTC / 04:56 KST, 동절기 20:56 UTC / 05:56 KST) 및 조기폐장일 12시 56분(하절기 01:56 KST, 동절기 02:56 KST) 턴에 일일 매도 2단계 진입 점검 및 일일 매수(떨사)를 1회 실행**하며(`pandas_market_calendars` NYSE 캘린더 우선 조회 + 표준 라이브러리 NYSE 정례 규칙 폴백 + 일일 파일 캐시, 휴장일은 자동 스킵), **2단계(추세추종)에 진입한 차수가 1개 이상 존재하는 경우에 한해서만 5분 간격으로 매도 조건을 상시 감시** (2단계 미진입 시 다음 날 일일 점검까지 매도 감시 스킵)
- **조건부 오사떨팔(Short) 양방향 확장 & D 전략 구제 부스터 (`ENABLE_SHORT_STRATEGY = True`)**:
  - **가동 범위(`7~13차`) & 히스테리시스 스위치**: 평소 상승·박스권(`0~6차`)에서는 숏을 전면 차단(OFF)하여 롱 단독 수익을 극대화하고, **롱 브레이크 `7차` 이상**(또는 `-12%` 이하 깊은 물림 `3개` 이상, 또는 `41일+` 구제 대기 존재) 진입 시 스위치를 켜며 `4차` 이하로 물림이 해소되면 다시 OFF합니다. 반대로 **`13차` 초과(`14차+`)** 극단 바닥 구간에서는 V자 급반등 방어 및 롱 바닥 매수 재원 보호를 위해 신규 숏 진입을 하드 차단합니다.
  - **이중 레짐 필터 + 진입 기준**: 일봉 `현재가 < 20MA < 50MA` 완전 역배열(`SHORT_REQUIRE_BEAR_MA_ALIGNMENT = True`) 및 전일비 `> 0%` 상승일(`SHORT_DAILY_DIRECTION_FILTER = True`)에만 당일 시가 대비 `+3.0%`(`SHORT_BUY_RISE_PCT`) OR 전일 종가 대비 `+4.5%`(`SHORT_PREV_CLOSE_RISE_PCT`) 반등 시 최대 `4회`(`SHORT_MAX_ACTIVE_ROUNDS = 4`)까지 실숏으로 진입합니다.
  - **적극적 구제 부스터 기본형 & 급등 더미 토글**: 기본값 `ENABLE_SHORT_SURGE_DUMMY = False`로 하락장 강한 기술적 반등(`+6%/+8%`)도 놓치지 않고 즉시 실숏 수익을 창출해 41일+ 물린 롱을 빠르게 구제합니다(`True` 전환 시 `급등더미(1/2)` 기록 및 최대 `4회` 실숏 상한에서 제외).
  - **떨팔 2단계 익절 + V자 반등 2중 안전벨트**: 0~13일 `-3.5%`(`SHORT_SELL_PROFIT_PCT`) 도달 시 `50%` 분할익절 후 잔여 `50%`를 `1h 5MA` 상향 추세추종(`stage=2`)으로 추격(14~19일 본전 `-0.2%`, `20일` 타임컷)하며, 장중 5분 감시 `+15.0%` 역행 하드 손절(`SHORT_STOP_LOSS`)과 일일 점검 `20MA × 1.02` 돌파 레짐 종료 청산(`SHORT_REGIME_EXIT`)으로 V자 반등을 차단합니다. 숏 실현손익은 100%(`SHORT_PROFIT_TO_OFFSET_RATIO = 1.0`) 구제 적립금(`offset_pool_usdt` / `short_contributed_pool_usdt`)으로 직결되며 `다음투자금`을 왜곡하지 않습니다(`SHORT_AFFECT_NEXT_INVEST = False`).
  - **자금 유지력 3대 안전장치 & 수동 스크립트 연동**: ① 복리 분모 현실화(`ADJ_DIVISOR = 20.0`), ② 숏 투자금 `0.5배`(`SHORT_INVEST_RATIO = 0.5`), ③ 롱 `2차수` 예비금 미만 시 `잔고부족(롱예비금보호)` 더미 숏 자동 전환(`SHORT_RESERVE_LONG_UNITS = 2.0`)으로 롱 바닥 매수 여력을 보호합니다. 수동 스크립트(`manual_buy.py`)도 `--side {long,short}` 및 `--check-only` 오사떨팔 현황 요약을 지원합니다.
- **매매 기록 관리**: 엑셀 시트(`비트겟떨사오팔_매매기록.xlsx`)에 `포지션`(`LONG`/`SHORT`) 컬럼을 도입하고(기존 `LONG` 100% 하위 호환), 상태 파일(`bitget_round_state.json`)에서 `rounds`(롱 내림차순)와 `short_rounds`(숏 오름차순)를 독립 관리하며 `손익차트`·텔레그램·구글 시트(`side="LONG"|"SHORT"`)를 실시간 동기화합니다.

### 2단계 추세추종 및 보유일별·구제 상계 설정 변수

| 변수명 | 기본값 | 설명 |
|---|---|---|
| `TREND_TIMEFRAME` | `"1h"` | 추세 판정 캔들 시간프레임 (SOXL 변동성 대응 `"1h"` 기본 적용) |
| `TREND_MA_PERIOD` | `5` | 이동평균선 기간 (5 → 5MA, 10 → 10MA 등) |
| `TREND_OHLCV_LIMIT` | `10` | 추세 판정용 OHLCV 조회 캔들 수 |
| `TREND_MA_BUFFER_PCT` | `0.004` | 낮 시간대·주말장 횡보 노이즈 방지용 이평선 하단 버퍼 (`0.004` = `-0.4%`) |
| `TREND_MA_INTRABAR_EMERGENCY_PCT` | `0.018` | 1h 완성봉 마감 전 실시간 급락 비상 탈출 버퍼 (`0.018` = `-1.8%`, `현재가 < 5MA × 0.982` 시 즉시 매도, `0` 이하 비활성) |
| `PRESERVATION_LINE_MULTIPLIER` | `0.998` | 보존선 방어 매도 계수 (`현재가 ≤ 보존선 × 0.998` 시 방어 매도) |
| `STAGE1_PARTIAL_SELL_PCT` | `50` | 1단계 목표가 통과 시 즉시 분할익절할 비율(%) (`50` 또는 `0.50` 모두 인식) |
| `STAGE2_BRIEFING_INTERVAL_HOURS` | `0` | 2단계 진입 차수 보유 시 정기 브리핑 발송 간격 (시간 단위, `0` 이하 비활성화 → 새벽 일일 점검 1회만 발송) |
| `ENABLE_HARD_TIMECUT` | `False` | `False` 시 기계적 강제 손절 폐지 및 41일차부터 구제 모드 전환 |
| `STEPDOWN_BREAKEVEN_START_DAYS` | `26` | 본전 탈출 구간 시작 경과일 (`26~40일` 구간, `0~25일`은 `+2.5%`) |
| `STEPDOWN_BREAKEVEN_PCT` | `0.002` | `26~40일` 본전 탈출 목표(`+0.2%`) 및 구제 2단계 본전 래칫 잠금선 |
| `ENABLE_OFFSET_RESCUE` | `True` | D 전략(구제 적립금 적립 및 부분/전량 상계 소각) 활성화 여부 |
| `RESCUE_REBOUND_TRIGGER_PCT` | `-0.10` | `41일~` 깊은 손실 차수의 반등 추세추종(`stage=2`) 진입 및 초기 보존선 (`-10.0%`) |
| `OFFSET_PROFIT_SAVE_RATIO` | `1.0` | 구제 대기 차수 보유 시 하위 익절 순이익 중 적립금 적립 비율 (`1.0` = `100%`) |
| `MIN_OFFSET_ORDER_USDT` | `10.0` | 부분 상계 주문 1회 최소 실행 금액 (`USDT`, 비트겟 최소 `5 USDT` 대비 2배 안전마진) |
| `MIN_REMAINING_DUST_USDT` | `6.0` | 부분 상계 후 최소 잔여 포지션 평가금액 (`USDT`, 자투리 미청산 방지) |
| `BUY_DAILY_DIRECTION_FILTER` | `True` | 전일 종가 대비 하락(`daily_change < 0%`) 필수 필터 (갭상승 후 음봉 오매수 차단) |
| `BUY_PREV_CLOSE_DROP_PCT` | `0.030` | 평상시 전일 종가 대비 하락 매수 기준 (`-3.0%`, 당일 시가 `-1.5%`와 `OR` 조건, `0` 이하 비활성) |
| `HEAVY_HOLD_PREV_CLOSE_BUY_DROP_PCT` | `0.045` | 다차수 과부하 구간 전일 종가 대비 하락 매수 기준 (`-4.5%`) |
| `MAX_ACTIVE_ROUNDS` | `15` | 최대 동시 보유 허용 차수 (실매수+잔고더미 기준, **급락 더미 제외**) |
| `HEAVY_HOLD_ROUND_THRESHOLD` | `10` | 매수 기준 강화 모드가 발동되는 보유 차수 기준 (`10개` 이상, **급락 더미 제외**) |
| `HEAVY_HOLD_BUY_DROP_PCT` | `0.030` | 다차수 과부하 구간 시가 대비 하락 매수 기준 (`-3.0%`) |
| `ENABLE_CRASH_DUMMY_BUY` | `True` | 급락률 트리거 기반 전략적 더미 매수 활성화 토글 (`True`: 사용 / `False`: 미사용) |
| `CRASH_DUMMY_MAX_STREAK` | `2` | 연속 급락 시 전략적 더미 최대 횟수 (`0` 이하: 무제한 방어, 양수 `N`: 최대 N회 후 실매수, **기본값 `2`**) |
| `CRASH_OPEN_DROP_PCT` | `0.060` | 급락 기준 ①: 당일 시가 대비 하락률 임계치 (`-6.0%`, `0` 이하 비활성) |
| `CRASH_PREV_CLOSE_DROP_PCT` | `0.080` | 급락 기준 ②: 전일 종가 대비 하락률 임계치 (`-8.0%`, 갭하락 포착용, `0` 이하 비활성) |
| `CRASH_DUMMY_SKIP_ON_HIGH_DROP` | `False` | `True` 시 40일 고점대비 `-40%` 대폭락 구간에서는 급락 더미 생략 후 즉시 실매수 |
| `CRASH_DUMMY_SKIP_STAGE2` | `True` | `True` 시 급락 더미는 1차 매도 조건 충족 시 2단계 트레일링 생략 후 즉시 100% 가상 전량 청산 |
| `ADJ_DIVISOR` | `20.0` | 20분할 기준 복리 투자금 조정률 분모 (`유효수익률 / 20.0`) |
| `ENABLE_SHORT_STRATEGY` | `True` | 조건부 오사떨팔(Short) 양방향 전략 마스터 토글 (`False` 시 기존 롱 단독 동작) |
| `SHORT_SWITCH_ON_LONG_ROUNDS` | `7` | 숏 스위치 ON 시작 롱 브레이크 보유 차수 |
| `SHORT_SWITCH_MAX_LONG_ROUNDS` | `13` | 숏 가동 상한 롱 브레이크 차수 (`> 13차` 구간 신규 숏 하드 차단) |
| `SHORT_SWITCH_OFF_LONG_ROUNDS` | `4` | 숏 스위치 OFF 해제 롱 브레이크 차수 (물림·구제 해소 동시 충족 시) |
| `SHORT_REQUIRE_BEAR_MA_ALIGNMENT` | `True` | 숏 진입 시 일봉 `현재가 < 20MA < 50MA` 완전 역배열 필수 필터 |
| `SHORT_BUY_RISE_PCT` / `SHORT_PREV_CLOSE_RISE_PCT` | `0.030` / `0.045` | 숏 1차 진입 상승 기준 (시가대비 `+3.0%` OR 전일비 `+4.5%`, 전일비 `> 0%` 필수) |
| `SHORT_MAX_ACTIVE_ROUNDS` | `4` | 숏 최대 동시 보유 상한 (실숏 + 잔고더미 기준, **급등 더미 제외**) |
| `SHORT_INVEST_RATIO` | `0.5` | 숏 1회 진입 투자금 배수 (롱 기본 투자금의 `50%`) |
| `SHORT_RESERVE_LONG_UNITS` | `2.0` | 숏 실주문 전 보호할 롱 바닥 매수용 최소 예비금 (`2.0차수`분) |
| `ENABLE_SHORT_SURGE_DUMMY` | `False` | 숏 급등 더미 토글 (`False`: 적극적 구제 부스터 즉시 실숏 / `True`: `+6%/+8%` 급등더미 방어) |
| `SHORT_SELL_PROFIT_PCT` | `0.035` | 숏 1단계 목표 수익률 (`-3.5%` 하락 시 `50%` 분할익절 후 `1h 5MA` 추세추종) |
| `SHORT_HARD_STOP_LOSS_PCT` | `0.15` | 숏 장중 5분 감시 비상 하드 손절 (`진입가 +15.0%` 역행 시 즉시 전량 청산) |
| `SHORT_REGIME_EXIT_MA_MULT` | `1.02` | 일일 점검 시 `일봉 20MA × 1.02` 돌파 시 하락 레짐 종료 전량 청산 |
| `SHORT_PROFIT_TO_OFFSET_RATIO` | `1.0` | 물린/구제 롱 존재 시 숏 실현익절의 구제풀 적립 비율 (`100%`) |
| `SHORT_AFFECT_NEXT_INVEST` | `False` | `False` 시 숏 손익이 롱 기준 투자금(`다음투자금`)을 왜곡하지 않음 |

---

## 2. 안전 장치 (Safety & Exception Handling)

- **당일 중복 매수 방지 체계 (Same-day Buy Lock)**:
  - 5분 크론탭 실행 환경에서 급락 장 발생 시 5분 간격으로 다음 차수가 연속 매수되는 사고를 원천 방지하기 위해, KST 당일 이미 매수된 이력이 있을 경우 추가 매수를 즉시 차단(Skip)합니다.
- **자가 복원 상태 관리자 (Self-Healing State Manager)**:
  - `bitget_round_state.json` 파일이 손상되거나 비어 있어도 기존 엑셀 `매매기록`의 미매도 차수들과 `구제상계수량`·`구제상계금액`을 자동으로 역추적하여 잔여 수량 및 상태를 복원한 뒤 실시간 감시를 재개합니다.
- **구제 상계 더스트(Dust) 방어 & 41일 절벽 손절 차단**:
  - 부분 상계 시 잔여 수량 평가금액이 `MIN_REMAINING_DUST_USDT`(`6.0 USDT`) 미만으로 떨어지지 않도록 수량을 자동 조정하거나 대기하며, `deep_loss_seen` 플래그로 얕은 손실 차수의 41일차 오작동 손절을 방지합니다.
- **선물 계좌 보호용 매수 브레이크**:
  - **전략적 급락 더미를 제외한** 실매수+잔고부족 더미 차수(`brake_cnt`)가 `10개` 이상 보유 시 시가 `-3.0%` OR 전일비 `-4.5%`로 매수 기준을 강화하고, `MAX_ACTIVE_ROUNDS`(`15개`) 도달 시 신규 매수를 보류해 Bitget 교차 마진 유지증거금을 보호합니다.
- **보유금(USDT) 부족 시 더미 매수 차수 기록 및 동일 매매 원리 적용**:
  - **1단계 (사전 점검) & 2단계 (사후 방어)**: 주문 전 비트겟 선물 가용 USDT 잔고(`get_available_usdt`)가 필요 투자금보다 부족하거나 주문 전송 시 `ccxt.InsufficientFunds`·증거금 부족(`ExchangeError`)이 발생하면, 실주문을 넣지 않고 현재 Bitget 선물가 기준 **더미 매수 차수(`더미여부=True`, `is_dummy=True`)**를 자동 기록하고 텔레그램 및 구글 시트(`is_dummy=True`, `더미 N차`)로 전송합니다.
  - **합산 차수 관리 & 매수 브레이크**: 실매수 + 더미 차수를 합산해 매수가 내림차순 `1~N차`로 통합 정렬하며, 브레이크 카운트(`실매수 + 잔고부족 더미`) `10개` 이상 과부하(`-3.0% / -4.5%`)·`15개` 최대 상한 브레이크를 적용합니다.
  - **매도 원리 동일 적용 & 실제 자금 완전 격리**: 더미 차수도 0~25일 `+2.5%` 분할익절+2단계 추세추종, 26~40일 `+0.2%` 본전 탈출, 41일+ 구제 모드(트랙 A 반등 추세추종·본전 래칫)를 동일 적용하되, Bitget 실주문·`다음투자금`·`손익차트`·실제 구제 적립금(`offset_pool_usdt`)과는 완전히 격리하며, 구글 시트(`[통합_체결원장]`) 전송 시에도 더미 매도의 `fee`·`pnl`을 `0.0`으로 고정합니다.
- **급락률 트리거 기반 당일 즉시 판정 전략적 더미 매수 (`ENABLE_CRASH_DUMMY_BUY = True`, `CRASH_DUMMY_MAX_STREAK = 2`)**:
  - **방안 A — 방식 2 (당일 즉시 판정 + 유한/무제한 모드 지원)**: 일일 매수 조건 충족 시 당일 시가 대비 `-6.0%`(`CRASH_OPEN_DROP_PCT`) **OR** 전일 종가 대비 `-8.0%`(`CRASH_PREV_CLOSE_DROP_PCT`) 급락에 해당하면 실주문 없이 전략적 더미 차수로 방어합니다. (`CRASH_DUMMY_MAX_STREAK = 2` 기본 설정 시 최대 2회 `1/2, 2/2` 방어 후 3번째 신호부터 실매수 재개, `0` 이하 설정 시 진정될 때까지 무제한 `1/∞, 2/∞...` 방어)
  - 급락 더미 상태에서 다음 매수 신호 당일이 일반 하락으로 진정되었으면 추가 더미를 생략하고 **즉시 실매수로 전환**합니다. **실매수 계열 체결**(정상 체결, 실매수 차례 잔고부족 더미 대체, 수동 조건/`--force` 매수) 시 사이클 전체를 초기화(`crash_dummy_streak = 0` 및 모든 차수 `crash_cycle_active = False`)하며, 활성 급락 더미 차수가 최초 매도 조건(1차 분할익절·분할 생략 2단계 승격·즉시 전량청산)을 충족할 때만 1회 개별 차감(`2 → 1`)합니다. 실매수 차수나 잔고부족 더미의 단독 익절 시에는 카운터를 건드리지 않으며(전체 보유 차수 0개 완전 청산 시에만 0 정리), 전략적 급락 더미는 `10개`/`15개` 브레이크 카운트에서 제외됩니다.
  - **급락 더미 2단계 트레일링 생략 (`CRASH_DUMMY_SKIP_STAGE2 = True`)**: 급락 더미 차수는 0~25일 1차 목표가(`+2.5%`) 및 41일+ 구제 반등선(`-10%`) 도달 시 `1h 5MA`/분할익절 비율과 무관하게 2단계 추세추종을 생략하고 즉시 100% 가상 전량 청산합니다(이미 2단계 대기 중인 기존 급락 더미도 다음 점검 시 잔여 전량 정리, 실매수·잔고부족 더미는 기존 2단계 트레일링 유지).
- **미체결 지정가 취소**: 지정가 주문 후 일정 시간 체결되지 않을 시 주문 자동 취소

---

## 3. 업데이트 이력

## [2026-10-15 08:15] 업데이트 이력 (Commit ID: 1d517c8)
- **수정 내용**:
  - 보유금 부족 상황 처리 방안(방안 A: Skip & Alert) 구현
  - `get_available_usdt(exchange)` 헬퍼 함수 추가를 통한 가용 USDT 잔고 사전 점검
  - `매수체크()` 내 사전 잔고 부족 시 안전 매수 보류 및 텔레그램 알림 로직 추가
  - `place_open_long()` 호출 부 `ccxt.InsufficientFunds` 및 비트겟 증거금 에러 핸들링 추가
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 구문 검사 통과
  - CCXT 선물 잔고 응답 파싱 단위 테스트 통과

## [2026-10-20 09:48] 업데이트 이력 (Commit ID: 36d6abf)
- **수정 내용**:
  - **차수별 2단계 추세 추종 매도 전략 도입**:
    - 1차 목표가(+2.5%) 도달 시 2단계(추세추종)로 승격 및 이익 보존선 설정
    - 비트겟 선물 4시간봉 5MA 지표 판정 함수(`get_4h_ma5_status`) 추가 (직전 완성봉 기준)
    - 시나리오 ①(4h 5MA 이탈 꼭대기 익절) 및 시나리오 ②(보존선 * 0.998 반락 방어 매도) 구현
    - 차수별 독립 상태 관리 영속화 (`bitget_round_state.json`) 및 엑셀 기반 자가 복원(`sync_round_state_from_excel`) 연동
  - **단일 5분 크론탭(`1-59/5 * * * *`) 통합 & 당일 중복 매수 방어**:
    - `매수체크()`에 KST 당일 매수 이력 존재 시 중복 매수 차단 로직 추가
    - `매수매도프로세스()`에 평일 19:51(UTC, 미국 장 마감 10분 전) 턴에만 일일 매수 자동 실행 분기 구현
    - 매도 미발생 브리핑을 매시 51분 정기 턴에만 발송하여 텔레그램 알림 피로도 최적화
  - `__main__` 가드 추가로 모듈 임포트 안정성 확보
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 정적 구문 검사 통과
  - 차수별 1단계 등록 -> 2단계 승격 -> 매도 시 상태 제거 단위 테스트 통과 (ALL PASS)

## [2026-10-20 11:29] 업데이트 이력 (Commit ID: a6b28b6)
- **수정 내용**:
  - **매도 정기 브리핑 텔레그램 알림 조건 최적화**:
    - 매시 51분 정기 턴 도달 시 2단계(추세추종) 종목이 0개(`stage2_cnt == 0`)인 경우 1시간 단위 텔레그램 정기 브리핑 발송 생략
    - 2단계 추세추종 종목이 1개 이상 존재할 때만 1시간 단위 정기 브리핑 메시지(`⏸️ SOXL 매도 현황 브리핑 (정기)`) 발송
    - 불필요한 주기적 알림 피로도를 줄이고 콘솔 로그(`print`)로만 정상 기록 유지
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 구문 검사 정상 통과
  - EC2 실서버 파일 배포 및 크론탭 환경 검증 완료

## [2026-10-20 16:08] 업데이트 이력 (Commit ID: f3f6b6b)
- **수정 내용**:
  - **2단계 추세추종 상승 추세 기준 하드코딩 → 변수 추출 리팩터링**:
    - 4시간봉(`"4h"`) → `TREND_TIMEFRAME` 변수로 추출
    - 5MA 이동평균 기간(`5`) → `TREND_MA_PERIOD` 변수로 추출
    - OHLCV 조회 캔들 수(`10`) → `TREND_OHLCV_LIMIT` 변수로 추출
    - 최소 필요 캔들 수(`7`) → `TREND_MA_PERIOD + 2` 자동 계산으로 변경
    - 보존선 방어 계수(`0.998`) → `PRESERVATION_LINE_MULTIPLIER` 변수로 추출
    - 함수명 `get_4h_ma5_status` → `get_trend_ma_status`로 범용화
    - 텔레그램 메시지 및 콘솔 로그 내 하드코딩 문자열 모두 변수 참조로 변경
  - 기본값은 기존과 동일하여 동작 변경 없음
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 구문 검사 정상 통과

## [2026-10-21 07:48] 업데이트 이력 (Commit ID: d7999c1)
- **수정 내용**:
  - **2단계 승격 알림 5분 주기 무한 반복 발송 버그 수정**:
    - `sync_round_state_from_excel()`에서 엑셀 매매기록 전체 행 순회 시 과거 매도 완료된 동일 차수 행에 의해 상태(`rounds`)가 삭제(`pop`)된 후 `stage: 1`로 강제 리셋되던 결함 해결
    - 엑셀에서 현재 미매도 상태인 행(`매도가.isna()`)만 필터링하여 활성 차수 집합을 구성하도록 변경
    - 이미 2단계로 승격된 차수의 상태(`stage`, `preservation_line`, `stage2_entered_at`)는 동기화 시 덮어쓰지 않고 영구 보존
    - 전량 매도 완료되어 활성 차수 목록에 없는 과거 차수만 `rounds` 상태에서 안전하게 정리되도록 정류화
    - `매도체크()` 내 2단계 승격 즉시 메모리 상의 `rounds_dict`도 동기화하여 중복 감시 방지
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 구문 검사 통과

## [2026-10-21 17:14] 업데이트 이력 (Commit ID: a18b096)
- **발생 문제**:
  - SOXL 6차 보존선 방어 매도 오작동 발생: 한국 시간 16:25(KST) 크론탭 실행 시 LS증권 해외주식 전산이 익일 정산을 위해 현재가를 전일 종가(97.55)로 리셋하면서, 봇이 급락으로 오인하여 보존선 방어 청산을 실행함 (실제 Bitget 선물 시세는 104.72로 정상)
  - 결과적으로 메시지 내 '매도 사유(보존선 102.62 × 0.998 하향 터치)'와 '매도가(104.72)'가 불일치하는 모순 발생
- **수정 내용**:
  - **매도 감시 현재가 소스를 LS증권 → Bitget 실시간 선물 시세로 변경**:
    - `매도체크()` 내 `LsiUS.GetCurrentPrice(stock_code)` → `get_current_futures_price(exchange, symbol)` 교체
    - Bitget 선물(`SOXL/USDT:USDT`)은 24/7 연속 실시간 시세를 제공하므로 한국 장외 시간대 LS증권 전산 리셋 왜곡에 의한 오작동 원천 차단
    - 매수 체크(`매수체크()`)는 미국 정규장 시가/낙폭 조건 판정 정확성을 위해 기존 LS증권 하이브리드 방식 그대로 유지
- **아키텍처 변경 요약**:
  - `[매수]`: LS증권 시가(open) + LS증권 현재가 → Bitget 주문 집행 (유지)
  - `[매도]`: ~~LS증권 현재가~~ → **Bitget 실시간 선물 시세** → Bitget 청산 (변경)
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 구문 검사 통과

## [2026-10-22 08:42] 업데이트 이력 (Commit ID: 657d302)
- **발생 문제 / 요청 사항**:
  - 매일 1회 일일 매수 점검 시점(미국 장 마감 10분 전, 평일 19:51 UTC)에 기존에는 매도 상태 메시지와 매수 점검 메시지가 순차적으로 발송되었으나, 최근 5분 크론탭 알림 최적화 로직(2단계 추세추종 차수가 0개이면 51분 정기 브리핑 생략)으로 인해 보유 차수가 모두 1단계인 경우 매도 메시지가 생략되고 매수 메시지만 단독 발송되던 현상 발생
- **수정 내용**:
  - **일일 매수 턴 매도 점검 메시지 발송 보장**:
    - `매도체크()` 함수에 `is_daily_buy_turn=False` 매개변수 추가
    - 평일 19:51 UTC(또는 `FORCE_BUY_CHECK=1`) 일일 매수 턴에는 2단계 추세추종 차수 유무와 무관하게, 매도 미발생 시 `⏸️ SOXL 매도 없음` 안내 메시지 텔레그램 발송 보장
    - 매수 메시지와의 시세 표시 일관성을 위해 가능 시 LS 현재가를 우선 조회하여 표시(`disp_price`)
    - 일반 5분 크론탭 실행 시에는 기존의 알림 피로도 최적화(매도 발생 시에만 즉시 발송, 매시 51분 정기 브리핑은 2단계 차수 보유 시 발송) 로직 유지
  - **매수/매도 메시지 순차 전송 딜레이 적용**:
    - `매수매도프로세스()`에서 일일 매수 턴 매도 점검 후 텔레그램 수신 순서 보장을 위해 2초 대기(`time.sleep(2)`) 후 `매수체크()` 수행
  - **콘솔 로그 이모지 치환**:
    - 윈도우 환경(cp949) 및 터미널 출력 시 `UnicodeEncodeError` 방지를 위해 print 로그의 이모지 안전 텍스트화
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 구문 검사 정상 통과
  - 일일 매수 점검 턴 모의 테스트: `⏸️ SOXL 매도 없음` 메시지 발송 및 매수 점검 연계 동작 정상 검증 완료

## [2026-10-22 21:40] 업데이트 이력 (Commit ID: f4faeb1)
- **요청 사항**:
  - 떨사오팔 봇의 매수 및 매도 체결 내역을 통합 대시보드 및 구글 스프레드시트(Google Sheets)에 실시간으로 자동 기록할 수 있도록 웹훅 로거(`SheetsLogger`) 연동
- **수정 내용**:
  - **구글 스프레드시트 로거 연동 (`sheets_logger.py`)**:
    - GAS(Google Apps Script) 웹훅 엔드포인트와 통신하는 비동기/안전 전송 모듈(`sheets_logger.py`) 추가
    - `bitget_Ejftkdhvkf.py` 상단에 `SheetsLogger` 인스턴스 초기화 (`webhook_url`, `auth_token="trading_secret_2026"`, `strategy_name="떨사오팔"`, `exchange="Bitget"`)
  - **매도 체결 로깅 추가**:
    - `매도체크()` 내 매도 주문 성공 및 텔레그램 메시지 발송 직후 `sheet_logger.log_trade(action="SELL", ...)` 호출
    - 체결 차수, 매도가, 수량, 수수료(USDT), 실현 손익(`pnl`), 수익률(`pnl_pct`), 매도 사유(조정률 포함) 전송
  - **매수 체결 로깅 추가**:
    - `매수체크()` 내 분할 매수 주문 성공 및 텔레그램 메시지 발송 직후 `sheet_logger.log_trade(action="BUY", ...)` 호출
    - 체결 차수, 매수가, 수량, 낙폭률 메모 전송
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 구문 검사 통과
  - `sheets_logger` 모듈 임포트 및 인스턴스 생성 검증 완료
  - EC2 실서버 파일 배포 및 원격 구문 검증 완료

## [2026-10-22 23:44] 업데이트 이력 (Commit ID: 3e6795d)
- **요청 사항**:
  - 구글 스프레드시트 체결 기록 전송 시 기록 시각(타임스탬프)을 한국 표준시(KST, UTC+9) 기준으로 정확하게 기록하도록 개선
- **수정 내용**:
  - **구글 스프레드시트 웹훅 로거 타임스탬프 KST 적용 (`sheets_logger.py`)**:
    - `datetime`, `timezone`, `timedelta`를 활용하여 KST(UTC+9) 타임존 객체 정의 (`KST = timezone(timedelta(hours=9))`)
    - `log_trade()` 메서드에서 외부 타임스탬프 미지정 시 기본 생성되는 `now_str`을 `datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")`로 수정하여 서버 환경(UTC 등)과 관계없이 한국 시간 기준으로 구글 시트에 일관되게 기록되도록 보장
- **검증 결과**:
  - `python -m py_compile sheets_logger.py` 및 `bitget_Ejftkdhvkf.py` 구문 검사 정상 통과
  - EC2 실서버 파일 배포 및 원격 구문 검증 완료

## [2026-10-23 08:42] 업데이트 이력 (Commit ID: f3d7bc3)
- **요청 사항**:
  - 24시간 봇 구동 중 보유금(USDT) 부족으로 매수가 보류되었거나 수동으로 추가 매수를 진행하고자 할 때, 미국 장 마감 10분 전(평일 19:51 UTC)이라는 특정 매수 스케줄과 당일 1회 매수 제한으로 인해 매수 진행이 불가능했던 문제 해결 요청
  - 매수 기준 확인 후 매수만 수동으로 1회 진행하고, 기존 24시간 봇이 매도를 계속 감시하도록 연동하는 코드 추가 요청
- **수정 내용**:
  - **독립형 수동 매수 전용 스크립트 신규 구현 (`manual_buy.py`)**:
    - 기존 24시간 매도 감시 봇(`bitget_Ejftkdhvkf.py`) 프로세스를 중단하거나 재기동할 필요 없이 언제든 1회성 매수를 안전하게 수행
    - **동일 매수 알고리즘 적용**: 당일 시가 대비 -1.5% 하락 여부(`BUY_DROP_PCT = 0.015`), 40일 고점 대비 -40% 하락 시 1.5배 증액(`HIGH_DROP_THRESHOLD = 0.40`), `비트겟떨사오팔_매매기록.xlsx` 내 투자금 시트 기준 반영
    - **비트겟 선물 주문 및 실체결 회수**: SOXL 선물 롱 포지션 오픈, 체결 대기 및 실체결가/실수량 조회
    - **엑셀 및 상태 JSON 자동 동기화**: `비트겟떨사오팔_매매기록.xlsx`에 신규 차수 기록 및 `bitget_round_state.json`에 1단계(목표가 +2.5%) 등록
    - **24시간 매도 감시 자동 연동**: 24시간 봇이 5분마다 엑셀을 읽어 미매도 차수를 자동 복원(`sync_round_state_from_excel`)하므로, 수동 매수 건도 별도 조치 없이 자동으로 24시간 매도 감시(1차 목표가 및 2단계 추세추종) 대상에 편입
    - **알림 및 로깅**: 텔레그램 `[수동 매수 실행]` 알림 발송 및 구글 스프레드시트(`SheetsLogger`) 웹훅 전송
  - **다양한 CLI 실행 모드 지원**:
    - `python manual_buy.py`: 매수 기준 충족 시에만 매수 실행 (기본 모드)
    - `python manual_buy.py --check-only`: 주문 없이 현재 시세, 매수 기준가, 가용 USDT 잔고, 다음 예정 차수만 확인
    - `python manual_buy.py --force`: 매수 조건 미달이어도 지금 즉시 1차수 강제 수동 매수
- **검증 결과**:
  - `python -m py_compile manual_buy.py` 구문 검사 정상 통과
  - `python manual_buy.py --help` CLI 인자 파싱 및 모듈 로딩 정상 검증 완료

## [2026-10-23 21:26] 업데이트 이력 (Commit ID: 9f57680)
- **요청 사항**:
  - 구글 시트 웹훅 전송 및 로깅 시 데이터 처리 속도 향상과 함께, 봇 내부 상태 동기화 및 원장 유지관리 기능 추가 요청
- **수정 내용**:
  - **HTTP 커넥션 풀링을 통한 데이터 처리 속도 대폭 향상 (`sheets_logger.py`)**:
    - `requests.Session()` 인스턴스를 초기화하여 매 요청마다 발생하던 TCP 3-way handshake 및 SSL/TLS 재협상 오버헤드를 제거
    - `log_trade()` 및 `log_snapshot()`에서 세션 커넥션을 재사용(`http_client = self._session or requests`)하여 데이터 전송 응답 속도 및 네트워크 효율 극대화
  - **봇 내부 상태 및 원장 관리 원격 제어 메서드 확장 (`sheets_logger.py`)**:
    - `log_bot_state()`: 쿨링다운, 공백 예약, 잔고부족 차수 등 봇의 실시간 내부 상태를 대시보드 및 구글 시트로 비동기 전송 (타임아웃 2초 및 예외 격리로 메인 매매 루프 완벽 보장)
    - `trigger_monthly_archive()`: 원장 데이터 누적으로 인한 시트 속도 저하를 방지하기 위해 월별 탭 자동 아카이브를 원격 트리거하는 기능 추가
    - `trigger_yearly_sharding()`: 연간 원장 파일을 별도 분리(샤딩)하여 원장 성능을 최적화하는 원격 실행 기능 추가
    - `diagnose_capacity()`: 원장 용량 및 건강도 진단 원격 조회 기능 구현
- **검증 결과**:
  - `python -m py_compile sheets_logger.py` 구문 검사 정상 통과
  - EC2 실서버 파일 배포 및 원격 구문 검증 완료

## [2026-10-24 11:05] 업데이트 이력 (Commit ID: 57c6721)
- **요청 사항**:
  - 구글 스프레드시트 연동 보안 강화 및 소스 코드 내 웹훅 URL과 인증 토큰 하드코딩 제거 요청
  - 서버 공통 환경설정 파일(`/var/autobot/gsheet.env`) 기반 자동 설정 주입 지원 요청
- **수정 내용**:
  - **구글 시트 로거 보안 강화 및 환경설정 파일 자동 로드 (`sheets_logger.py`)**:
    - `DEFAULT_ENV_FILE = "/var/autobot/gsheet.env"` (또는 환경변수 `GSHEET_ENV_FILE`)에서 `GSHEET_*` 설정을 안전하게 파싱하여 `os.environ`에 주입하는 `_load_env_file()` 구현
    - 기본 인증 토큰 하드코딩(`trading_secret_2026`)을 완전히 제거하고 `GSHEET_AUTH_TOKEN` 환경변수로만 주입받도록 보안 강화
    - 배포 ID만 환경변수에 입력된 경우에도 표준 웹앱 URL(`https://script.google.com/macros/s/{id}/exec`)로 자동 정규화하는 보정 로직 추가
    - 토큰 누락 시 명확한 경고 출력 및 예외 격리 유지
  - **떨사오팔 메인 봇 하드코딩 제거 (`bitget_Ejftkdhvkf.py`)**:
    - `SheetsLogger` 인스턴스 생성 시 소스에 하드코딩되어 있던 `webhook_url` 및 `auth_token` 매개변수 제거
    - 환경변수 및 공통 설정 파일(`gsheet.env`)을 통해 자동으로 자격증명을 주입받도록 설정 일원화
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py sheets_logger.py` 로컬 구문 컴파일 통과
  - EC2 실서버 파일 전송 (`scp`) 및 원격 구문 검증 완료
  - EC2 상에서 `sheets_logger`의 `gsheet.env` 자동 로드 및 Webhook 엔드포인트 연동 테스트 정상 완료

## [2026-10-24 13:38] 업데이트 이력 (Commit ID: bede1a8)
- **수정 내용**:
  - **`sheets_logger.py` 백그라운드 스레드 큐 및 로컬 Outbox 장애 복구 아키텍처 구축 ([`sheets_logger.py`](file:///c:/Users/user/Desktop/trading_buddy/06비트겟자동매매-4기/week_02-bitget_Ejftkdhvkf/떨사오팔봇/sheets_logger.py))**:
    - **1) 논블로킹 백그라운드 스레드 큐 (`queue.Queue`, `threading.Thread`) 도입**:
      - `async_mode=True` 기본 활성화: `log_trade`, `log_trades_batch`, `log_snapshot`, `log_bot_state` 호출 시 큐에 즉시 삽입하고 반환하여 매매 루프의 지연시간을 0ms 수준으로 최소화
      - 첫 전송 요청 시 백그라운드 워커 스레드 자동 가동 (Lazy Start)
    - **2) 로컬 Outbox 장애 복구 시스템 (`sheets_outbox_*.jsonl`) 구현**:
      - Google 서버 지연, 네트워크 단절 등으로 전송 실패 시 체결 데이터를 전략별 로컬 Outbox 파일에 안전하게 보관
      - 백그라운드 워커에서 60초 주기 재전송 시도 및 네트워크 다운 시 자동 백오프(`NETWORK_DOWN_BACKOFF_SEC=30`) 적용
      - 중복 전송 방지: 서버 측 `trade_id` 기반 중복 검증 연동 (서버의 `duplicate` 응답 수신 시에도 성공 처리)
      - 최대 재시도 초과 시 `.dead.jsonl` 격리 보관
    - **3) 봇 상태 최신 1건 압축(Coalescing) 전송**:
      - `log_bot_state`는 최신 상태 1건만 유지하도록 전송 버퍼 압축 처리
    - **4) 프로세스 정상 종료 시 안전 플러시 (`atexit`)**:
      - SIGTERM 등 종료 시 대기 중인 큐의 체결 데이터를 최대 5초간 안전하게 전송
    - **5) Webhook URL 포맷 자동 보정 및 KST 타임존 정합성 유지**:
      - Apps Script 배포 ID만 기재된 경우 정규 URL 자동 보정 및 스냅샷 일자 생성 시 KST 타임존 적용 유지
- **검증 결과**:
  - `python -m py_compile sheets_logger.py bitget_Ejftkdhvkf.py manual_buy.py` 정적 구문 컴파일 검증 완료 (오류 0건 통과)
  - EC2 실서버(`ec2:/var/autobot/bitget_Ejftkdhvkf/`) 파일 배포 및 원격 구문 검증 완료

## [2026-10-25 21:48] 업데이트 이력 (Commit ID: e280676)
- **요청 사항**:
  - 매도 미발생 안내 메시지(`⏸️ SOXL 매도 없음`)에 미매도 보유 차수별 매도 기준가 정보를 함께 표시하도록 개선
  - 매수 보류 메시지(`⏸️ SOXL 매수 보류`) 내 가격 정보(시가, 현재가, 기준가)를 실제 가격 수치 기준 내림차순(높은 가격 순)으로 정렬하여 표시하도록 개선
- **수정 내용**:
  - **매도 미발생 메시지 내 미매도 차수별 매도 기준가 표시 추가 (`bitget_Ejftkdhvkf.py`)**:
    - `매도체크()` 내 매도 미발생 시 미체결 행들을 차수 순으로 순회하여 차수별 매도 기준가(목표가, `매수가 × 1.025`), 매수가 및 2단계 추세추종 여부를 산출
    - 일일 매수 점검 턴(`is_daily_buy_turn`) 알림 및 정기 브리핑 메시지에 `🎯 차수별 매도 기준가` 목록 추가 출력
  - **매수 보류 메시지 가격 항목 내림차순 정렬 (`bitget_Ejftkdhvkf.py`)**:
    - `매수체크()` 조건 미충족 시 시가(LS), 현재가(LS), 기준가를 튜플 리스트로 묶고 가격 크기 기준 내림차순(`reverse=True`)으로 자동 정렬하여 메시지에 동적 반영
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 구문 검사 정상 통과
  - 매수 가격 내림차순 정렬 및 미매도 차수별 기준가 텍스트 빌드 단위 로직 검증 완료

## [2026-10-28 19:04] 업데이트 이력 (Commit ID: 8454102)
- **요청 사항**:
  - 매도 미발생 텔레그램 메시지(`⏸️ SOXL 매도 없음`)의 차수별 매도 기준가 목록에 보유하고 있는 각 차수별 강제 매도일(`강제매도일 YYYY-MM-DD`) 정보 포함 요청
  - 일반 조건 매수 시 최대 보유 기간(`MAX_HOLD_DAYS_NORMAL`)을 기존 20일에서 40일로 변경
- **수정 내용**:
  - **일반 매수 최대 보유 기간 변경 (`bitget_Ejftkdhvkf.py`)**:
    - `MAX_HOLD_DAYS_NORMAL` 상수를 `20` → `40`으로 변경 (일반 매수 40일, 고점 대비 하락 조건 매수 50일)
  - **매도 미발생 메시지 내 차수별 강제 매도일 표시 추가 (`bitget_Ejftkdhvkf.py`)**:
    - `datetime` 모듈에서 `timedelta` 추가 임포트
    - `매도체크()` 내 미매도 보유 차수별 목록(`rounds_detail_lines`) 구성 시, 각 차수의 매수일(`날짜`)과 `고점대비하락조건` 여부에 따른 최대 보유일수(일반 40일 / 고점대비하락 50일)를 합산하여 `강제매도일 YYYY-MM-DD`를 함께 출력하도록 개선
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 구문 검사 정상 통과

## [2026-10-29 23:06] 업데이트 이력 (Commit ID: 337fe42)
- **요청 사항**:
  - 대시보드 및 구글 시트와 떨사오팔 봇의 실시간 상태(2단계 추세추종 지표 및 보유 차수 상태)를 동기화하도록 `STATE_SYNC` 연동 추가
- **수정 내용**:
  - **4시간봉 5MA 추세 지표 상시 조회 (`bitget_Ejftkdhvkf.py`)**:
    - `매도체크()`에서 2단계 진입 차수 보유 여부(`has_stage2`)와 무관하게 `get_trend_ma_status(exchange, symbol)`를 매 주기 조회하여 대시보드에 실시간 추세 데이터 제공
  - **구글 시트 봇 상태 동기화 연동 (`bitget_Ejftkdhvkf.py`)**:
    - `매도체크()` 종료 시점에 `sheet_logger.log_bot_state()`를 호출하여 심볼, 종목코드, `trend_riding` 상태(`active`, `stage2_active`, `prev_close_4h`, `ma5_4h`, `timeframe`, `ma_period`) 및 최신 보유 차수(`rounds`) 정보를 비동기 전송
    - 예외 격리(`try-except`)를 적용하여 상태 동기화 오류가 매매 루프에 영향을 주지 않도록 방어
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 정적 구문 검사 통과

## [2026-10-31 10:24] 업데이트 이력 (Commit ID: ee38978)
- **요청 사항**:
  - 신규 매수 차수 배정을 앞 번호 빈자리 채우기가 아닌 '뒤 번호 이어쓰기' 방식으로 변경하고 기존 역전된 미매도 차수를 자동 보정
  - 매수 체결 직후에도 대시보드 및 구글 시트에 봇 상태(`STATE_SYNC`)가 즉시 갱신되도록 연동 및 `updated_at` 시각 필드 추가
- **수정 내용**:
  - **차수 배정 '뒤 번호 이어쓰기' 방식 적용 (`가능다음차수()`)**:
    - 미매도 보유 차수가 존재할 경우 현재 보유 중인 최대 차수 + 1(`max_active_round + 1`)을 다음 차수로 반환하도록 변경 (전량 매도 시 1차부터 재시작, 39차 도달 시에만 하위 빈 차수 탐색)
  - **미매도 차수 순서 자동 보정 (`sync_round_state_from_excel()`)**:
    - 선행 미매도 차수보다 낮은 번호로 기록된 후행 미매도 건 발견 시 `max_seen_active + 1`로 차수를 자동 보정하고 엑셀(`매매기록저장`) 및 JSON 상태(`rounds`)에 동기화
  - **매수 직후 `STATE_SYNC` 즉시 전송 및 `updated_at` 추가 (`매도체크()`, `매수체크()`)**:
    - `sheet_logger.log_bot_state()` 페이로드에 KST 기준 `updated_at` 타임스탬프 추가
    - `매수체크()` 내 신규 매수 체결 직후에도 즉시 최신 보유 차수(`rounds`) 및 추세 상태를 대시보드/구글 시트로 동기화
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 정적 구문 검사 통과

## [2026-10-31 11:45] 업데이트 이력 (Commit ID: bfecc22)
- **요청 사항**:
  - 미매도 보유 차수들을 매수가 기준 내림차순으로 `1차 ~ N차`까지 빈칸 없이 앞당겨 정렬하고, 신규 매수는 항상 맨 뒤(`N+1차`)에 추가되도록 차수 관리 체계 개선
- **수정 내용**:
  - **미매도 차수 매수가 내림차순 `1~N차` 앞당김 정렬 (`sync_round_state_from_excel()`)**:
    - 미매도 행들을 매수가 내림차순으로 정렬하여 `1차 ~ N차`까지 빈 번호 없이 순차 배정하고 변경 시 엑셀(`매매기록저장`)에 자동 저장
    - 차수 번호가 앞당겨질 때 기존 차수의 2단계 추세추종 상태(`stage`, `preservation_line`, `stage2_entered_at`)를 `(매수가, 수량)` 기준으로 매칭하여 유실 없이 보존
  - **신규 매수 차수 배정 로직 개선 (`가능다음차수()`)**:
    - 미매도 차수가 항상 `1~N차`로 유지되므로 신규 매수 차수를 `미매도 보유 개수 + 1`(`active_cnt + 1`)로 일관되게 배정
  - **매도 및 매수 시점 즉시 재정렬 동기화 (`매도체크()`, `매수기록()`, `매수체크()`)**:
    - 강제매도/익절 매도 발생 직후, 매수 기록 직후, 매수 체크 시작 시 `sync_round_state_from_excel()`을 호출하여 빈 차수 발생 즉시 남은 차수들을 1차부터 앞당겨 동기화
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 정적 구문 검사 통과

## [2026-11-02 20:51] 업데이트 이력 (Commit ID: 413c9c1)
- **요청 사항**:
  - 2단계 추세 유지 상태에서 정기 브리핑 메시지를 발송할 때, 2단계 진입 차수의 경우 실제 2단계 추세 매도 기준가(`4h 5MA`)와 함께 1단계 매도 기준가(`보존선`) 정보를 함께 표시하여 가격 간격을 직관적으로 파악할 수 있도록 개선
  - 표시 포맷을 `• N차: 79.98(2단계 진입) (매수가 76.75, 보존선 78.67, 강제매도일 2026-12-20)` 형태로 정리
- **수정 내용**:
  - **2단계 진입 차수 매도 기준가 및 보존선 병기 (`매도체크()`)**:
    - `r_stage == 2`인 차수는 앞쪽에 2단계 추세 매도 기준가(`{ma5_4h:.2f}(2단계 진입)`)를 표시하고, 괄호 안에 `(매수가 {b_price:.2f}, 보존선 {t_price:.2f}, 강제매도일 YYYY-MM-DD)` 순서로 표기하도록 개선
    - 1단계 차수(`r_stage == 1`)는 기존과 동일하게 `• N차: {t_price:.2f} (매수가 {b_price:.2f}, 강제매도일 YYYY-MM-DD)` 포맷 유지
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 정적 구문 검사 통과

## [2026-11-02 23:25] 업데이트 이력 (Commit ID: d27e0e2)
- **요청 사항**:
  - 2단계 추세에 진입한 차수가 있을 때 발송되는 현황 정기 브리핑 메시지의 발송 간격을 기존 1시간에서 4시간으로 조정하여 알림 피로도 완화
- **수정 내용**:
  - **정기 브리핑 발송 주기 설정 상수 추가 (`bitget_Ejftkdhvkf.py`)**:
    - `STAGE2_BRIEFING_INTERVAL_HOURS = 4` 상수 추가
  - **매도 현황 정기 브리핑 발송 조건 4시간 간격 적용 (`매도체크()`)**:
    - 기존 매시 51분(`now_utc.minute == 51`) 발송 조건을 `now_utc.minute == 51 and (now_utc.hour - 19) % STAGE2_BRIEFING_INTERVAL_HOURS == 0`으로 변경
    - 일일 매수 점검 시각(`19:51 UTC` / `04:51 KST`)을 기준으로 4시간 간격(KST 기준 `00:51`, `04:51`, `08:51`, `12:51`, `16:51`, `20:51`)에 정렬하여, 2단계 진입 차수가 1개 이상(`stage2_cnt > 0`) 존재할 때만 정기 브리핑을 발송하도록 개선
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 정적 구문 검사 통과

## [2026-11-03 13:19] 업데이트 이력 (Commit ID: 05cea8c)
- **요청 사항**:
  - 일과 중 작은 가격 휩쏘(Whipsaw)에 의해 1단계 차수가 장중 2단계로 승격된 직후 보존선 방어 매도로 조기 청산되는 현상을 방지하기 위해, 매도 2단계 진입(승격) 확인은 매일 매수 확인 전 하루 1번만 수행하도록 변경 요청
  - 일일 확인 시점에 2단계 진입 조건을 만족한 차수가 있는 경우에 한해서만 계속 5분 간격으로 매도 조건을 감시하고, 2단계 미진입 상태라면 다음 날 매수 확인 전까지 매도 여부를 확인하지 않도록 개선 요청
- **수정 내용**:
  - **2단계 진입 차수 보유 여부 사전 확인 헬퍼 함수 추가 (`bitget_Ejftkdhvkf.py`)**:
    - `has_active_stage2_rounds(stock_code)`: 엑셀 매매기록 및 상태 파일(`bitget_round_state.json`)을 동기화한 뒤 현재 `stage == 2`인 미매도 차수가 1개 이상 존재하는지 확인하는 함수 추가
  - **일반 5분 크론탭 턴 조건부 스킵 (`매수매도프로세스()`)**:
    - 일일 점검 시점(`평일 19:51 UTC` 또는 `FORCE_BUY_CHECK=1`)이 아닌 일반 5분 턴에서 `has_active_stage2_rounds(stock_code)`가 `False`이면, 불필요한 LS OHLCV 조회 및 `매도체크()`를 수행하지 않고 다음 날 일일 점검 시점까지 즉시 스킵하도록 개선
  - **1단계 → 2단계 승격 및 타임컷 판정 일일 1회 제한 (`매도체크()`)**:
    - `is_daily_buy_turn == True`(하루 1회 매수 확인 전)일 때만 보유기간 경과(타임컷) 및 1단계(`stage == 1`) 차수의 1차 목표가 도달(2단계 승격) 여부를 확인하도록 변경
    - 2단계 차수가 존재하여 5분 간격 감시가 활성화되어 있는 동안에도 다른 1단계 차수는 일반 5분 턴에서 승격 판정을 수행하지 않도록 분리
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 정적 구문 검사 통과

## [2026-11-06 10:52] 업데이트 이력 (Commit ID: e15c1b8)
- **수정 내용**:
  - **구글 시트 웹훅 전송 타임아웃 확장 및 락/일시 오류 재시도 처리 강화 (`sheets_logger.py`)**:
    - 비동기 백그라운드 모드(`async_mode=True`) 전송 시 HTTP 타임아웃을 최소 `30초`로 확장(`timeout=max(self.timeout, 30 if self.async_mode else 10)`)하여 GAS 실행 지연 시 조기 타임아웃 방지
    - GAS 응답에서 `retryable=True`, `code in ("LOCK_TIMEOUT", "INTERNAL_ERROR")` 또는 락/잠금/서버 처리 오류 메시지 수신 시 즉시 폐기(`reject`)하지 않고 `"retry"`를 반환하여 로컬 Outbox 재전송 큐에 안전하게 보관되도록 개선
    - 웹훅 URL 프로토콜 검사 대소문자 무시(`raw_url.lower().startswith("http")`) 및 인증 토큰 원본 보존
  - **원격 관리용 웹훅 트리거 보안 정책 반영 (`sheets_logger.py`)**:
    - 보안 강화를 위해 외부 웹훅을 통한 원장 관리 호출(`ARCHIVE_MONTHLY`, `SHARD_YEARLY`, `DIAGNOSE`)을 비활성화(Deprecated)하고 Apps Script 편집기 내 직접 실행(`archiveMonthlyTrades`, `shardYearlyArchiveSpreadsheet`, `runFullDiagnostic`) 안내로 전환
- **검증 결과**:
  - `python -m py_compile sheets_logger.py bitget_Ejftkdhvkf.py manual_buy.py` 정적 구문 검사 통과

## [2026-11-06 11:07] 업데이트 이력 (Commit ID: 1d64460)
- **요청 사항**:
  - 미국 11월 썸머타임(일광절약시간제, DST) 해제에 따라 일일 매수 및 매도 2단계 승격 점검 시간을 변경하고 매년 썸머타임 전환이 자동으로 반영되도록 개선
- **수정 내용**:
  - **미국 동부 타임존(`America/New_York`) 기반 썸머타임 자동 대응 (`bitget_Ejftkdhvkf.py`)**:
    - `US_EASTERN = ZoneInfo("America/New_York")`, `DAILY_CHECK_ET_HOUR = 15`, `DAILY_CHECK_ET_MINUTE = 51` 상수 추가
    - `매수매도프로세스()`에서 기존 `19:51 UTC` 고정 판별 대신 미국 동부 현지 시간 기준 **평일 `15:51 ET`**(미국 정규장 마감 10분 전)인지 판별하도록 개선
    - 썸머타임 적용 기간(EDT, UTC-4)에는 `19:51 UTC (04:51 KST)`, 썸머타임 해제 기간(EST, UTC-5)에는 `20:51 UTC (05:51 KST)`로 크론탭 수정 없이 자동 전환
  - **4시간 간격 정기 브리핑 기준 시각 연동 (`매도체크()`)**:
    - 2단계 추세추종 차수 보유 시 발송되는 4시간 정기 브리핑 시각 조건을 `(now_et.hour - DAILY_CHECK_ET_HOUR) % STAGE2_BRIEFING_INTERVAL_HOURS == 0`으로 변경하여 썸머타임 여부와 관계없이 일일 점검 시각 기준 4시간 간격 유지
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 정적 구문 검사 통과
  - 하절기(`15:51 EDT` → `04:51 KST`) 및 동절기(`15:51 EST` → `05:51 KST`) 타임존 자동 매핑 테스트 통과

## [2026-11-10 11:37] 업데이트 이력 (Commit ID: 4aa0cdc)
- **요청 사항**:
  - 1단계 매도 기준(+2.5% 목표가) 통과 시 해당 차수 물량의 50%(변수로 비율 조정 가능)를 즉시 익절하고, 나머지 물량은 최저보존선(1차 목표 매도가)과 추세추종 기준에 따라 매도하도록 고도화 (단, 1단계 통과 시점에 이미 추세가 꺾여 있으면 100% 즉시 전량 익절하는 '방식 1' 적용)
  - SOXL의 높은 일중 변동성에 맞추어 2단계 추세 판정 기준을 기존 `4h 5MA`에서 `1h 5MA`로 변경하고, 낮 시간대 및 주말장 수평 횡보 시 이평선 수렴 노이즈로 인한 오작동 매도를 방지하기 위해 `-0.3%` 소폭 하단 버퍼 적용
  - 기존 기준으로 이미 1단계를 통과해 2단계(`stage == 2`)에 있는 차수는 100% 물량을 유지한 채 `1h 5MA (-0.3% 버퍼)` 감시만 즉시 적용하고, 신규 1단계 통과 차수부터 50% 분할익절 적용
- **수정 내용**:
  - **1단계 통과 시 변수형 분할익절 및 방식 1 즉시 익절 구현 (`bitget_Ejftkdhvkf.py`, `manual_buy.py`)**:
    - `STAGE1_PARTIAL_SELL_PCT = 50` 설정 변수 및 `get_stage1_partial_sell_config()`, `split_stage1_sell_quantity()` 헬퍼 함수 추가 (백분율 `50` 또는 소수 `0.50` 자동 인식, 최소 주문 수량 및 최소 주문 금액 5 USDT 검증)
    - 일일 점검(`15:51 ET`)에서 1차 목표가 도달 시 이미 `1h 5MA (버퍼 -0.3%)` 아래로 꺾여 있으면(`is_ma5_broken == True`) 100% 전량 즉시 익절하고, 상승 추세 유지 시 설정 비율(기본 50%) 즉시 분할익절(`N차(1/2)`) 후 잔여 물량(50%)을 최저보존선(`target_price`) 기준 2단계로 승격
  - **2단계 추세 판정 `1h 5MA` 전환 및 낮·주말 횡보 노이즈 방지 하단 버퍼 적용 (`bitget_Ejftkdhvkf.py`)**:
    - `TREND_TIMEFRAME = "1h"`, `TREND_MA_PERIOD = 5`, `TREND_MA_BUFFER_PCT = 0.003` (`-0.3%`) 설정 적용
    - `get_trend_ma_status()`에서 직전 완성봉 종가가 `5MA × (1 - 0.003)` (`5MA × 0.997`) 미만일 때만 추세 꺾임(`is_broken = True`)으로 판정하도록 개선하여 낮 시간대 및 주말 48시간 횡보장 노이즈 방어
  - **가중평균 매도가 기반 엑셀 완결 및 복리 투자금 1회 정산 (`bitget_Ejftkdhvkf.py`)**:
    - `sync_round_state_from_excel()` 및 `update_round_stage()`에 `initial_quantity`, `part1_sold_qty`, `part1_sold_price`, `part1_sold_pct`, `part1_sold_at` 상태 보존 추가 (차수 앞당김 시에도 잔여 50% 상태 완벽 유지 및 기존 2단계 미분할 차수 100% 호환)
    - 2단계 잔여 물량 최종 매도(`N차(2/2)`) 시 1차 분할익절분과 2차 최종매도분의 가중평균 매도가 및 총 매도 수량(100%)으로 엑셀 `매매기록`을 1줄 완결하고 `다음투자금` 복리 계산도 합산 수익률 기준으로 1회만 업데이트
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py manual_buy.py` 정적 구문 검사 통과
  - GitHub 원격 저장소 커밋/푸시 및 EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/`) 배포·구문 검증 완료

## [2026-11-18 10:28] 업데이트 이력 (Commit ID: 1a03633)
- **요청 사항**:
  - 기존 40일/50일 기계적 타임컷으로 인한 대규모 확정 손실 문제를 해결하기 위해 타임컷 강제 손절을 폐지하고, 타임컷 기준일 이전에는 보유일별 목표 수익률 단계적 하향(B 전략)을, 이후에는 하위 차수 익절 수익 적립금 상계 청산(D 전략) 및 손실 최소화 반등 추세추종(방식 ②)을 결합 적용 요청
  - 일반 매수와 대폭락(1.5배) 매수의 보유일 구간을 `0~25일(+2.5%) / 26~40일(+0.2% 본전 탈출) / 41일~(구제 모드)`로 통일 요청
- **수정 내용**:
  - **보유일 기준 통일 및 단계적 목표 수익률 하향 (`bitget_Ejftkdhvkf.py`)**:
    - `MAX_HOLD_DAYS_NORMAL = 40`, `MAX_HOLD_DAYS_HIGH_DROP = 40` 통일 및 `ENABLE_HARD_TIMECUT = False` 적용
    - `get_round_target_profile()` 신설: `0~25일` 정상 `+2.5%` (50% 분할익절 + 2단계 추세추종), `26~40일` 본전 구간 `+0.2%` (즉시 100% 탈출), `41일~` 구제 모드(`rescue_mode = True`) 전환
  - **방식 ② 손실 최소화 반등 추세추종 및 41일 절벽 손절 방지 (`bitget_Ejftkdhvkf.py`)**:
    - `deep_loss_seen` 플래그를 도입하여 `-10%` 미만 얕은 손실 진입 차수의 오작동 손절을 차단(`+0.2%` 본전 대기)
    - 깊은 손실 경력 차수가 `-10.0%`(`RESCUE_REBOUND_TRIGGER_PCT`) 회복 시 `1h 5MA` 상승 유지 중이면 잔여 100%를 `stage = 2`(`rescue_stage2 = True`, 초기 보존선 `-10%`)로 승격하고, 추세추종 중 `+0.2%` 돌파 시 보존선을 본전선으로 자동 상향 잠금(래칫)
    - 손실 상태로 청산될 경우 `offset_pool_usdt`에서 손실액을 우선 차감 보전하고 미보전분만 복리 `다음투자금`에 반영
  - **D 전략 구제 적립금(`offset_pool_usdt`) 부분/전량 상계 소각 (`bitget_Ejftkdhvkf.py`)**:
    - 구제 대기 차수 보유 시 하위 차수 익절 순수익(`OFFSET_PROFIT_SAVE_RATIO = 1.0`)을 `offset_pool_usdt`에 적립 및 복리 이중 증액 방지
    - `execute_offset_rescue()` 구현: 최소 상계 주문금액(`10.0 USDT`) 및 잔여 더스트 방어(`6.0 USDT`) 검증 후 오래된 고가 구제 차수부터 부분/전량 상계 청산, 엑셀 보조 컬럼(`구제상계수량`, `구제상계금액`) 연동 자가 복원
  - **선물 계좌 보호 매수 브레이크 및 수동 매수 스크립트 정합성 동기화 (`bitget_Ejftkdhvkf.py`, `manual_buy.py`)**:
    - 최대 동시 보유 차수 `MAX_ACTIVE_ROUNDS = 15` 상한 적용 및 `10개` 이상 보유 시 매수 하락 기준 `-1.5%` → `-3.0%` 강화
    - `.plan/2026-11-18_0905_D전략_구제적립금상계_및_단계적목표하향_계획서.md` 설계 문서 추가
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py manual_buy.py` 정적 구문 검사 통과
  - 격리 환경 7개 시나리오 단위·통합 시뮬레이션(목표하향, 절벽손절 방지, `-10%` 반등 2단계 승격 및 본전 래칫, 더스트 방어 부분/전량 상계, JSON 유실 시 엑셀 자가복원, 매수 브레이크, E2E 적립·상계) 전체 통과 (`ALL TESTS PASSED`)
  - GitHub 원격 저장소 푸시 및 EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/`) 배포·원격 구문 검증 완료

## [2026-11-21 10:46] 업데이트 이력 (Commit ID: 42dcdc4)
- **요청 사항**:
  - 매수금(가용 USDT) 부족 시 단순 스킵 대신 더미 매수 차수를 기록하고, 실제 매매와 동일한 동작 원리를 적용 요청
  - 차수 카운트 및 매수 브레이크(10개 과부하 `-3.0%`, 15개 상한)는 실매수+더미 합산 기준 적용, 실제 자금(`다음투자금`·`손익차트`·실제 구제 적립금)은 완전 격리(더미 구제는 트랙 A만 적용), 구글 시트(`SheetsLogger`)에도 `is_dummy=True`로 구분 기록 확정
- **수정 내용**:
  - **보유금 부족 시 더미 매수 자동 전환 (`bitget_Ejftkdhvkf.py`)**:
    - `_safe_dummy_amount()`, `_to_bool_safe()`, `_record_dummy_buy()`, `_sync_bot_state_to_sheet()` 헬퍼 추가
    - `매수체크()` 내 사전 잔고 부족 및 사후 `ccxt.InsufficientFunds`·증거금 부족 `ExchangeError` 발생 시 실주문 없이 현재 Bitget 선물가 기준으로 더미 매수 차수 기록(`더미여부=True`, `is_dummy=True`), 텔레그램 알림 및 구글 시트(`is_dummy=True`, `level="더미 N차"`) 전송
    - `매수기록()` 및 `sync_round_state_from_excel()` 확장으로 실매수+더미 통합 `1~N차` 내림차순 정렬 및 `(매수가, 수량, is_dummy)` 기준 상태 보존, 합산 차수 기반 과부하(`-3.0%`)·최대 상한(`15개`) 브레이크 적용
  - **더미 차수 매도 원리 동일 적용 및 실제 자금·구제적립금 완전 격리 (`bitget_Ejftkdhvkf.py`)**:
    - `매도체크()`에서 더미 차수도 0~25일 `+2.5%` 분할익절+2단계 `1h 5MA` 추세추종, 26~40일 `+0.2%` 본전 탈출, 41일+ 구제 모드 트랙 A(`deep_loss_seen`, `-10%` 반등 2단계 추세추종 및 `+0.2%` 본전 래칫)를 현재 선물가 기준 가상 체결로 동일 적용 (Bitget 실주문 `place_close_long` 미호출)
    - 더미 청산 시 `투자금시트_업데이트()`(`다음투자금`) 미반영, `_실현손익_시리즈()`·`손익차트시트_갱신()`에서 더미 제외, `_has_rescue_waiting()`·`execute_offset_rescue()`에서 더미 제외하여 실제 `offset_pool_usdt`와 양방향 완전 격리
    - 브리핑 메시지에 `[더미]` 라벨 및 실매수/더미 건수 표기, `STATE_SYNC`에 `real_rounds_cnt`·`dummy_rounds_cnt` 추가
    - `매매기록불러오기()`에서 `load_workbook(..., read_only=True)` 핸들 즉시 종료(`wb.close()`) 보강
  - **수동 매수 스크립트 정합성 동기화 (`manual_buy.py`)**:
    - `매매기록불러오기()`, `매매기록저장()`, `매수기록()`, `update_round_stage()`에 `더미여부`/`is_dummy` 스키마 및 `wb.close()` 반영, 상태 브리핑에 실매수/더미 차수 구분 출력 추가
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py manual_buy.py` 정적 구문 검사 통과
  - 격리 환경 6개 시나리오 단위·통합 시뮬레이션(사전/사후 잔고 부족 더미 매수 및 당일 중복 차단, 실매수+더미 합산 브레이크 및 정렬, 더미 구간 1 분할익절·2단계 추세추종, 더미 구간 2 본전탈출·구간 3 트랙 A 반등 추세추종·본전 래칫, 실제 `offset_pool_usdt`·`다음투자금`·`손익차트` 양방향 완전 격리) 전체 통과 (`ALL 6 DUMMY ROUND SCENARIOS PASSED`)
  - GitHub 원격 저장소 푸시 및 EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/`) 배포·원격 구문 검증 완료

## [2026-11-21 18:51] 업데이트 이력 (Commit ID: 337bae5)
- **요청 사항**:
  - 더미 매수 차수 청산 시 구글 시트(`[통합_체결원장]`) 전송값의 `pnl`·`fee`를 가상 계산값 대신 `0.0`으로 고정 요청
- **수정 내용**:
  - **더미 매도 구글 시트 `pnl`·`fee` 0.0 고정 (`bitget_Ejftkdhvkf.py`)**:
    - `매도체크()` 1단계 분할익절(L1986~2002) `sheet_logger.log_trade()` 호출 시 `fee=0.0 if is_dummy else part1_fee`, `pnl=0.0 if is_dummy else part1_pnl` 적용
    - `매도체크()` 최종/전량 매도(L2288~2300) `sheet_logger.log_trade()` 호출 시 `fee=0.0 if is_dummy else fee_usdt`, `pnl=0.0 if is_dummy else real_pnl` 적용 (`pnl_pct`, `is_dummy`, `note` 참고 정보는 유지)
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 정적 구문 검사 통과 (종료 코드 0)
  - GitHub 원격 저장소 푸시 및 EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/`) 배포·원격 구문 검증 완료

## [2026-11-25 14:04] 업데이트 이력 (Commit ID: 49fb8ae)
- **발생 문제**:
  - 2026-11-25 05:51 KST(미국 동부 15:51 EST) 일일 점검 시 전날 구제 부분 상계 후 남은 소액 적립금(`offset_pool_usdt = 0.239683 USDT`)으로 산출된 상계 수량(`≈ 0.00225주`)이 Bitget `SOXL/USDT:USDT` 최소 수량 정밀도(`0.01주`) 미만이어서 `execute_offset_rescue()` 내 `exchange.amount_to_precision()` 호출 시 `ccxt.InvalidOrder` 예외로 크래시 발생
  - 이로 인해 `매도체크()`의 매도 없음 알림 및 후속 `매수체크()`가 모두 중단되어 아침 매도·매수 메시지가 미발송됨
- **수정 내용**:
  - `safe_amount_to_precision()` 헬퍼 추가 (`bitget_Ejftkdhvkf.py`): `raw_amount <= 0` 또는 최소 정밀도 미만(`ccxt.InvalidOrder`, `ValueError`, `TypeError`) 시 예외 대신 `0.0` 반환
  - `execute_offset_rescue()`, `split_stage1_sell_quantity()`, `매도체크()` 1단계 분할익절 잔여 수량 계산 내 모든 `amount_to_precision()` 호출을 `safe_amount_to_precision()`으로 교체
  - `매도체크()` 내 `execute_offset_rescue()` 호출부를 `try-except`로 예외 격리하여 구제 상계 오류 시에도 일일 매도 알림 및 후속 `매수체크()`가 정상 지속되도록 방어
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 로컬 구문 검사 통과 (종료 코드 0)
  - 격리 단위 테스트(`MockExchange`, `precision.amount = 0.01`): `safe_amount_to_precision()` 경계값, 오늘 장애 조건(`offset_pool_usdt = 0.239683`, `buy_price = 139.46`, `current_price = 33.07`) `execute_offset_rescue()` 무크래시(`[구제 상계 대기]` 후 `[]` 반환), `split_stage1_sell_quantity()` 초소량(`0.01주`) 모두 통과 (`ALL_VERIFICATIONS_PASSED`)
  - GitHub 원격 저장소 푸시 및 EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/`) 배포·원격 구문 검증 완료

## [2026-11-25 14:15] 업데이트 이력 (Commit ID: 7d33a62)
- **발생 문제**:
  - `manual_buy.py` 실행 시 상단 `SheetsLogger`에 예전 하드코딩 값(`webhook_url`, `auth_token="trading_secret_2026"`)이 남아 있어 `/var/autobot/gsheet.env`의 실제 토큰 대신 구 토큰으로 전송되며 구글 시트 인증 실패 발생 (`sheets_outbox_42f4fb1b.jsonl`에 10차 체결 적체)
  - 또한 `manual_buy.py`에 대시보드 상태 동기화(`STATE_SYNC`) 및 종료 전 `flush()` 호출이 누락되어 수동 매수 직후 대시보드 보유 현황이 갱신되지 않던 현상 확인
- **수정 내용**:
  - `manual_buy.py`의 `SheetsLogger` 하드코딩 `webhook_url`·`auth_token` 제거 → `/var/autobot/gsheet.env` 자동 로드 통일
  - `manual_buy.py`에 `get_trend_ma_status()`, `_sync_bot_state_to_sheet()` 추가 및 수동 매수 완료 직후 `STATE_SYNC` 전송 + `sheet_logger.flush(timeout=10.0)` 호출 추가
  - EC2 실서버 outbox(`sheets_outbox_42f4fb1b.jsonl`) `_flush_outbox()` 즉시 재전송 및 최신 1~10차 `STATE_SYNC` 동기화 완료
- **검증 결과**:
  - `python -m py_compile manual_buy.py` 로컬 구문 검사 통과 (종료 코드 0)
  - EC2 실서버 outbox 비움 확인(`OUTBOX_EXISTS_AFTER: False`) 및 `STATE_SYNC` 성공 확인(`STATE_SYNC_OK: True, ROUNDS_COUNT: 10`)
  - GitHub 원격 저장소 푸시 및 EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/manual_buy.py`) 배포·원격 구문 검증 완료


## [2026-11-25 14:15] 업데이트 이력 (Commit ID: PENDING)
- **발생 문제**:
  - `manual_buy.py` 실행 시 상단 `SheetsLogger`에 예전 하드코딩 값(`webhook_url`, `auth_token="trading_secret_2026"`)이 남아 있어 `/var/autobot/gsheet.env`의 실제 토큰 대신 구 토큰으로 전송되며 구글 시트 인증 실패 발생 (`sheets_outbox_42f4fb1b.jsonl`에 10차 체결 적체)
  - 또한 `manual_buy.py`에 대시보드 상태 동기화(`STATE_SYNC`) 및 종료 전 `flush()` 호출이 누락되어 수동 매수 직후 대시보드 보유 현황이 갱신되지 않던 현상 확인
- **수정 내용**:
  - `manual_buy.py`의 `SheetsLogger` 하드코딩 `webhook_url`·`auth_token` 제거 → `/var/autobot/gsheet.env` 자동 로드 통일
  - `manual_buy.py`에 `get_trend_ma_status()`, `_sync_bot_state_to_sheet()` 추가 및 수동 매수 완료 직후 `STATE_SYNC` 전송 + `sheet_logger.flush(timeout=10.0)` 호출 추가
  - EC2 실서버 outbox(`sheets_outbox_42f4fb1b.jsonl`) `_flush_outbox()` 즉시 재전송 및 최신 1~10차 `STATE_SYNC` 동기화 완료
- **검증 결과**:
  - `python -m py_compile manual_buy.py` 로컬 구문 검사 통과 (종료 코드 0)
  - EC2 실서버 outbox 비움 확인(`OUTBOX_EXISTS_AFTER: False`) 및 `STATE_SYNC` 성공 확인(`STATE_SYNC_OK: True, ROUNDS_COUNT: 10`)
  - GitHub 원격 저장소 푸시 및 EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/manual_buy.py`) 배포·원격 구문 검증 완료






## [2026-11-25 21:33] 업데이트 이력 (Commit ID: 1120cfa)
- **요청 사항**:
  - 떨사오팔·그리드·장기투자 전략의 더미 매도 발생 시 가상 수익금(USDT) 및 보유 중인 더미 차수의 현재가 기준 가상 평가손익을 대시보드에서 확인할 수 있도록 구현 요청 (계획서 작성 후 `/apply` 반영)
- **수정 내용**:
  - **계획서 작성**: `.plan/2026-11-25_2119_더미매도_가상손익_및_더미평가손익_대시보드표시_계획서.md`
  - **떨사오팔봇 (`bitget_Ejftkdhvkf.py`)**:
    - 1차 가상 분할익절(`L2016`) 및 최종 가상청산(`L2311`) `sheet_logger.log_trade()` `note`에 `| 가상참고 ±x.xx% (±y.yyyy USDT)` 형식 추가 (`pnl=0.0`, `fee=0.0`, `is_dummy=True` 격리 유지)
    - 텔레그램 더미 매도 알림에 `👻 가상 손익(참고)`(금회 / 1·2차 합산 USDT) 라인 추가
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 정적 구문 검사 통과 (종료 코드 0)

## [2026-11-28 11:05] 업데이트 이력 (Commit ID: 1168747)
- **요청 사항**:
  - 미국 정규장 조기폐장일(Early Close, `13:00 ET`) 및 휴장일 발생 시 일일 매도/매수 점검 시각을 동적으로 자동 반영하도록 개선 (`bitget_Ejftkdhvkf.py` 수정 내역 커밋 및 배포)
- **수정 내용**:
  - **미국 정규장 마감 시각 하이브리드 판별 로직 추가 (`bitget_Ejftkdhvkf.py`)**:
    - `US_EARLY_CLOSE_OVERRIDES`, `_US_CLOSE_CACHE_PATH` (`us_market_close_cache.json`), `_US_CLOSE_MEM_CACHE` 추가
    - `_get_us_market_close_et_rule(target_date)`: 표준 라이브러리 기반 NYSE 정례 조기폐장(`13:00 ET`: 독립기념일 전날 `7/3` 월~목, 블랙 프라이데이 11월 넷째 주 금요일, 크리스마스 이브 `12/24` 월~목) 폴백 규칙 구현
    - `get_us_market_close_et(target_date=None)`: `pandas_market_calendars` NYSE 캘린더 우선 조회 후 미설치·예외 시 폴백 규칙 사용, 메모리 및 최근 30일 JSON 파일 캐시 적용
    - `get_daily_check_et_hour(now_et=None)`: 당일 장 마감 10분 전 기준 시각(시: 정규장 `15`, 조기폐장 `12`, 휴장/주말 `None`) 반환
  - **`매수매도프로세스()` 동적 점검 시각 적용 (`bitget_Ejftkdhvkf.py`)**:
    - 고정 `DAILY_CHECK_ET_HOUR` 대신 `get_daily_check_et_hour(now_et)`를 사용해 조기폐장일 `12:51 ET`에 일일 점검 실행 및 휴장일 자동 스킵, 로그 `schedule_desc`에 `[조기폐장]` 태그 표기
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 로컬 정적 구문 검사 통과 (종료 코드 0)
  - GitHub 원격 저장소 푸시 및 EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/`) 배포·원격 구문 및 조기폐장 판별 검증 진행

## [2026-12-01 08:38] 업데이트 이력 (Commit ID: 90e2405)
- **수정 내용**:
  - **구글 시트 로거 원격 명령 큐 및 종료 플러시 안정성 강화 (`sheets_logger.py`)**:
    - 대시보드 원격 수동 명령 수신 및 결과 보고 기능 추가: `_ingest_pending_commands()`, `_poll_commands_once()`, `_maybe_poll_commands()`, `request_command_poll()`, `pop_commands()`, `ack_command()` (`POLL_COMMANDS`, `ACK_COMMAND` 비차단 처리 및 `cmd_id` 중복 제거)
    - 워커 및 종료 플러시 개선: `EXIT_FLUSH_SEC` `5.0` → `15.0`초 연장, `_wake_evt` 기반 즉시 깨우기, `_in_flight` 전송 중 항목 추적 및 종료 시 outbox 안전 보관, `flush_outbox()` 메서드 추가
  - **에이전트 계획서 저장 및 적용 규칙 정비 (`AGENTS.md`, `.agents/rules/rules.md`, `.agents/skills/ask/SKILL.md`, `.agents/skills/apply/SKILL.md`)**:
    - `/ask` 계획서 저장 경로를 `.plan/YYYY-MM-DD_HHmm_<주제>.md`로 표준화하고 `/apply` 최신 계획서 참조 경로를 동일하게 동기화
- **검증 결과**:
  - `python -m py_compile sheets_logger.py` 정적 구문 검사 통과 (종료 코드 0)

## [2026-12-03 12:34] 업데이트 이력 (Commit ID: 4092441)
- **요청 사항**:
  - 급하락 구간에서 V3 전략과 유사한 2회 전략적 더미 매수를 적용하되, 2번째 신호 당일 급락 여부를 즉시 판정하는 방식(방안 A - 방식 2)으로 구현하고 사용자가 `True`/`False`로 켜고 끌 수 있도록 요청
- **수정 내용**:
  - **전략적 급락 더미 매수 설정 및 사용자 토글 추가 (`bitget_Ejftkdhvkf.py`, `manual_buy.py`)**:
    - `ENABLE_CRASH_DUMMY_BUY = True` (사용자 `True`/`False` 설정 토글), `CRASH_DUMMY_MAX_STREAK = 2`, `CRASH_OPEN_DROP_PCT = 0.050` (`-5.0%`), `CRASH_PREV_CLOSE_DROP_PCT = 0.060` (`-6.0%`), `CRASH_DUMMY_SKIP_ON_HIGH_DROP = False` 상수 추가
  - **방안 A — 방식 2 당일 즉시 판정 및 상태 영속화/자가복원 (`bitget_Ejftkdhvkf.py`)**:
    - `extract_prev_close_safe()`, `evaluate_crash_trigger()`, `get_crash_dummy_streak()`, `set_crash_dummy_streak()`, `_infer_crash_dummy_streak_from_df()` 구현
    - `매수체크()` 내 급락 시그널 시 최대 2회(`1/2`, `2/2`) 전략적 더미 매수 기록(`더미사유="급락더미(x/2)"`), 2번째 신호 일반 하락 진정 시 더미 `2/2` 생략 후 즉시 실매수 전환, 3번째 신호 실매수 재개 및 카운터 `0` 리셋 구현
    - `매도체크()` 내 정상 익절(`NORMAL` / 1차 분할익절) 및 활성 차수 `0개` 도달 시 `crash_dummy_streak = 0` 자동 리셋, `sync_round_state_from_excel()`에서 JSON 유실 시 엑셀 `더미사유` 기반 자가 복원 및 `STATE_SYNC` 필드(`enable_crash_dummy_buy`, `crash_dummy_streak`, `crash_dummy_max`) 추가
    - 기존 `더미여부=True`, `level="더미 N차"`, `다음투자금`·`손익차트`·`offset_pool_usdt` 완전 격리 유지
  - **수동 매수 스크립트 동기화 (`manual_buy.py`)**:
    - 동일 설정 상수·급락 판정·상태 동기화 반영, `--check-only` 브리핑에 급락더미 토글/진행 상태 표시 및 급락 방어 구간 기본 수동 매수 안전 가드(`--force` 시 즉시 실매수) 추가
  - **설계 계획서 작성**: `.plan/2026-12-03_1203_급락트리거_당일즉시판정_2회더미매수_계획서.md`
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py manual_buy.py` 정적 구문 검사 통과 (종료 코드 0)
  - `python manual_buy.py --help` CLI 인자 및 모듈 로딩 정상 통과
  - 격리 임시 환경 5개 시나리오 단위·통합 검증 전체 통과 (`ALL_CRASH_DUMMY_TESTS_PASSED`: 연속 급락 1/2→2/2→3차 실매수, 방식 2 일반 하락 즉시 실매수 전환, 반등 익절 리셋 및 실자금 격리, JSON 삭제 후 자가복원, `ENABLE_CRASH_DUMMY_BUY=False` 토글 동작)

## [2026-12-08 10:17] 업데이트 이력 (Commit ID: 9eb8f26)
- **요청 사항**:
  - 전일 종가 대비 대폭 갭하락(`2026-12-07` 사례: 전일 종가 `$38.20` → 당일 시가 `$33.765` → 현재가 `$33.38`, 전일비 `-12.62%` / 시가대비 `-1.13%`) 시에도 1차 매수 조건 및 급락 더미 판정이 누락되지 않도록 V3 전략과 동일한 방향 필터 + 전일비 하락 `OR` 조건 적용 요청
  - `CRASH_DUMMY_MAX_STREAK = 0` 설정 시 무제한 급락 방어 지원 및 전략적 급락 더미를 `10개`/`15개` 매수 브레이크 카운트에서 제외 요청
- **수정 내용**:
  - **V3 방식 1차 매수 조건 도입 (`bitget_Ejftkdhvkf.py`, `manual_buy.py`)**:
    - `BUY_DAILY_DIRECTION_FILTER = True` (전일 종가 대비 하락 필수 필터), `BUY_PREV_CLOSE_DROP_PCT = 0.030` (`-3.0%`), `HEAVY_HOLD_PREV_CLOSE_BUY_DROP_PCT = 0.045` (`-4.5%`) 상수 추가
    - `evaluate_buy_condition()` 신설: 전일비 `< 0%` 방향 필터 + `(당일 시가 대비 음봉 ≤ -1.5% OR 전일 종가 대비 ≤ -3.0%)` (과부하 시 `-3.0% / -4.5%`), `prev_close` 미존재 시 시가 조건 안전 폴백
    - 실매수·더미 매수·매수 보류 알림 및 `manual_buy.py --check-only` 브리핑에 전일 종가, 전일비 변동률, 기준가①/②(가격 내림차순 정렬), 판정 사유 반영
  - **`CRASH_DUMMY_MAX_STREAK = 0` (무제한 모드) 지원 (`bitget_Ejftkdhvkf.py`, `manual_buy.py`)**:
    - `CRASH_DUMMY_MAX_STREAK = 0` 기본 설정 및 기존 `max(1, ...)` 클램핑 제거 → `get_crash_dummy_max_streak()`, `format_crash_streak()` 헬퍼 일원화
    - `0` 이하 설정 시 급락 지속 동안 `급락더미(1/∞)`, `급락더미(2/∞)`... 무제한 방어 후 일반 하락 진정 또는 반등 익절 시 `streak = 0` 리셋 및 즉시 실매수 전환 (`N > 0` 설정 시 기존 `N`회 제한 하위 호환)
  - **급락 더미의 매수 브레이크(`10개` / `15개`) 카운트 제외 (`bitget_Ejftkdhvkf.py`, `manual_buy.py`)**:
    - `count_active_round_breakdown()` 신설: `brake_cnt = 실매수 + 잔고부족 더미`로 분리하여 `HEAVY_HOLD_ROUND_THRESHOLD(10개)` 및 `MAX_ACTIVE_ROUNDS(15개)` 판정에서 급락 더미 제외
    - `가능다음차수()`는 상한 판정만 `brake_cnt < 15`로 검사하고, 차수 번호 중복 방지를 위해 `total_cnt + 1` 반환
    - `_sync_bot_state_to_sheet()`(`STATE_SYNC`)에 `brake_rounds_cnt`, `funds_dummy_rounds_cnt`, `crash_dummy_rounds_cnt`, `crash_dummy_unlimited` 필드 추가
  - **설계 계획서 작성**: `.plan/2026-12-08_1004_V3방식_전일종가갭반영_매수조건개선_계획서.md`
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py manual_buy.py` 정적 구문 검사 통과 (종료 코드 0)
  - `python manual_buy.py --help` CLI 인자 파싱 통과 (종료 코드 0)
  - 격리 임시 환경 10개 단위·통합 시나리오 전체 통과 (`ALL 10 SCENARIOS PASSED`: 일반 음봉, `2026-12-07` 갭하락 `급락더미(2/∞)` 기록, 일반 갭하락 진정 실매수 전환, 갭상승 음봉 차단, 과부하 `-4.5%` 강화, `prev_close=None` 폴백, 롤백 토글, 무제한 `1/∞→2/∞→3/∞`·JSON 삭제 자가복원·4일차 실매수 리셋, 급락더미 브레이크 제외 및 차수 비충돌 `17차`/`None`/`19차`, 유한 모드 `=2` 하위 호환)
  - EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/`) 파일 배포 및 원격 구문·`manual_buy.py --check-only` 검증 완료

## [2026-12-08 12:36] 업데이트 이력 (Commit ID: d567210)
- **요청 사항**:
  - 급락 더미 매수 전략 검토 결과에 따라 `CRASH_DUMMY_SKIP_ON_HIGH_DROP = False`를 유지한 상태에서 최대 연속 급락 더미 매수 횟수(`CRASH_DUMMY_MAX_STREAK`)를 무제한(`0`)에서 `2`회로 변경 요청 (`/apply`)
- **수정 내용**:
  - `bitget_Ejftkdhvkf.py` (`L1026`): `CRASH_DUMMY_MAX_STREAK = 0` → `CRASH_DUMMY_MAX_STREAK = 2` 변경 (`CRASH_DUMMY_SKIP_ON_HIGH_DROP = False` 유지)
  - `manual_buy.py` (`L104`): `CRASH_DUMMY_MAX_STREAK = 0` → `CRASH_DUMMY_MAX_STREAK = 2` 동기화 (`CRASH_DUMMY_SKIP_ON_HIGH_DROP = False` 유지)
  - `README.md` 본문 설정 표 및 안전장치 설명 `CRASH_DUMMY_MAX_STREAK = 2` 현행화
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py manual_buy.py` 정적 구문 검사 통과 (종료 코드 0)
  - `python manual_buy.py --help` CLI 인자 파싱 통과 (종료 코드 0)
  - EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/`) 파일 배포 및 원격 구문·상태 점검 완료

## [2026-12-09 11:53] 업데이트 이력 (Commit ID: 75d33dc)
- **요청 사항**:
  - `bitget_Ejftkdhvkf.py` 및 `manual_buy.py`의 구글 시트 체결 로깅(`sheet_logger.log_trade`) 이벤트명(`event`) 명시 반영 내역 README 업데이트, GitHub 커밋/푸시 및 EC2 실서버 배포 (`/git-commit`)
- **수정 내용**:
  - `bitget_Ejftkdhvkf.py`: `sheet_logger.log_trade()` 호출 6곳에 명시적 `event` 필드 추가 (`OFFSET_TRIM_PARTIAL`, `OFFSET_TRIM_FULL`, `SELL_DUMMY`/`SELL` 분할익절 및 최종청산, `BUY_DUMMY`, `BUY`)
  - `manual_buy.py`: `execute_manual_buy()` 내 `sheet_logger.log_trade()` 호출에 `event="BUY"` 추가
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py manual_buy.py` 로컬 정적 구문 검사 통과 (종료 코드 0)
  - `python manual_buy.py --help` CLI 인자 파싱 통과 (종료 코드 0)
  - EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/`) 파일 배포 및 원격 구문·실행 로그 점검 완료

## [2026-12-09 12:23] 업데이트 이력 (Commit ID: 03f92b3)
- **요청 사항**:
  - 급락 더미 카운터 초기화 로직을 일괄 리셋(`2 → 0`)에서 **활성 급락 더미 개별 차감(`2 → 1`) + 실매수 체결 시 사이클 전체 초기화** 방식으로 개선 요청 (`/ask` 계획서 작성·점검 후 `/apply A반영` 적용)
  - 확정 정책: 최초 매도 조건 충족 시점(1차 분할익절 / 분할 생략 2단계 승격 / 즉시 전량청산)에 `streak` 1회만 차감 및 `crash_cycle_active = False` 잠금, 실매수·잔고부족 더미 단독 익절 시 카운터 미변경, 수동 강제(`--force`) 실매수 시에도 사이클 초기화(결정 A)
- **수정 내용**:
  - **급락 더미 사이클 상태 관리 및 자가보정 (`bitget_Ejftkdhvkf.py`)**:
    - `_is_crash_dummy_reason()`, `_is_active_crash_dummy_round()`, `count_active_crash_cycle_rounds()`, `decrement_crash_dummy_streak()`, `reset_crash_dummy_cycle()` 신설
    - `rounds` 차수별 `crash_cycle_active` 플래그 도입(`update_round_stage()`, `매수기록()`, `_record_dummy_buy()`)으로 이전 사이클 미매도 더미와 현재 사이클 완전 격리
    - `sync_round_state_from_excel()`에 구버전 JSON(`crash_cycle_active` 미존재) 자동 이관(매수일 최신순 → 저가순) 및 불변식(`streak == min(max, 활성 급락더미 수)`) 자가 보정 추가
    - `_infer_crash_dummy_streak_from_df()`를 실매수·잔고부족 더미 경계 기준 미매도 급락더미 집계 방식으로 개편
    - `매수체크()` 내 실매수 계열 4곳(정상 체결 및 잔고/증거금 부족 대체)을 `reset_crash_dummy_cycle()`로 일원화
    - `매도체크()` 내 1차 분할익절·분할 생략 2단계 승격·`sell_orders` 체결 시 활성 급락더미 1회 개별 차감 및 텔레그램 `🛡️ 급락더미 카운터` 변동 안내 추가, 하단 일괄 리셋(`partial_sell_events or normal_sell_completed`) 제거(보유 `0개` 완전 청산 정리만 유지) 및 미사용 `normal_sell_completed` 제거
  - **수동 매수 스크립트 동기화 (`manual_buy.py`)**:
    - `reset_crash_dummy_cycle()` 추가, `update_round_stage()`/`매수기록()`에 `crash_cycle_active=False` 반영
    - `execute_manual_buy()`에서 수동 조건 매수 및 `--force` 강제 매수 모두 `reset_crash_dummy_cycle()` 호출(결정 A)
  - **설계 계획서 및 README 현행화**: `.plan/2026-12-09_1204_급락더미_개별차감_및_사이클초기화_계획서.md` 작성·점검 및 `README.md` 본문 급락 더미 초기화 규칙 현행화
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py manual_buy.py` 정적 구문 검사 통과 (종료 코드 0)
  - `python manual_buy.py --help` CLI 인자 파싱 통과 (종료 코드 0)
  - 격리 임시 환경 9개 시나리오(18개 체크) 전체 통과 (`ALL 18 SCENARIO CHECKS PASSED`: 2개 중 1개 분할익절 `2→1` 및 Stage 2 최종청산 중복 차감 방지, 재급락 `2/2` 및 실매수 초기화, 이전 사이클 더미 격리, 실매수/잔고부족 더미 익절 미차감, 즉시 전량청산 차감, 보유 0개 정리, 구버전 JSON 이관·자가보정, JSON 유실 엑셀 역추적)
  - EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/`) 파일 배포 및 원격 구문·크론 로그 점검 완료

## [2026-12-11 17:07] 업데이트 이력 (Commit ID: 2a4262d)
- **요청 사항**:
  - SOXL(반도체 3배 레버리지) 일간 변동성 특성상 기존 급락 더미 임계치(`-5.0% / -6.0%`)가 과도하게 빈번히 발동함에 따라, 과거 6년(`2021~2026`) SOXL 데이터 비교 분석을 거쳐 균형점인 **`-6.0% / -8.0%`**로 임계치 상향 요청 (`/apply` 및 `/git-commit`)
- **수정 내용**:
  - `bitget_Ejftkdhvkf.py` (`L1108-L1109`): `CRASH_OPEN_DROP_PCT` `0.050` → `0.060` (`-6.0%`), `CRASH_PREV_CLOSE_DROP_PCT` `0.060` → `0.080` (`-8.0%`) 변경
  - `manual_buy.py` (`L105-L106`): `CRASH_OPEN_DROP_PCT` `0.050` → `0.060` (`-6.0%`), `CRASH_PREV_CLOSE_DROP_PCT` `0.060` → `0.080` (`-8.0%`) 동기화
  - `README.md` 본문 설정 표 및 안전장치 설명 `-6.0% / -8.0%` 현행화
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py manual_buy.py` 로컬 정적 구문 검사 통과 (종료 코드 0)
  - `python manual_buy.py --help` CLI 인자 파싱 통과 (종료 코드 0)
  - EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/`) 파일 배포 및 원격 구문(`py_compile`)·설정값·`manual_buy.py --help`·크론 로그(`cron.log`) 점검 완료

## [2026-12-14 09:59] 업데이트 이력 (Commit ID: d2e1983)
- **요청 사항**:
  - 급락 더미 매수는 2단계 트레일링 매도를 기다리지 않고 1차 조건 만족 시 즉시 100% 가상 전량 청산하도록 개선 요청 (`/ask` 계획서 작성 후 `/apply A안` 반영)
  - 확정 옵션(A안): ① 이미 2단계(`stage=2`) 대기 중인 기존 급락 더미도 다음 실행 시 즉시 잔여 전량 청산, ② 41일+ 구제 모드 반등선(`-10%`)에서도 트레일링 생략 일관 적용
- **수정 내용**:
  - `bitget_Ejftkdhvkf.py`:
    - `CRASH_DUMMY_SKIP_STAGE2 = True` 설정 토글 추가 (`L1111`)
    - `매도체크()` 내 급락 더미 판별(`is_crash_dummy`, `skip_stage2_for_crash`) 추가 (`L2325-L2328`)
    - `[구간 1] 0~25일 정상 구간(+2.5%)` 및 `[구간 3] 41일+ 구제 반등선(-10%)`에서 급락 더미는 `1h 5MA`·분할비율과 무관하게 즉시 100% 가상 전량 청산 (`L2371-L2381`, `L2443-L2462`)
    - `elif current_stage == 2:`에서 기존 2단계 대기 급락 더미 즉시 잔여 전량 청산 분기 추가 (`L2621-L2626`, 카운터 중복 차감 없음, 실매수·잔고부족 더미는 기존 2단계 유지)
  - 설계 계획서 작성: `.plan/2026-12-14_0926_급락더미_1차만족시_즉시전량매도_계획서.md`
  - `README.md` 본문 설정 표 및 안전장치 설명 현행화
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 로컬 정적 구문 검사 통과 (종료 코드 0)
  - 격리 임시 환경 5개 시나리오 전체 통과 (`ALL 5 SCENARIOS PASSED`: 0~25일 활성 급락더미 즉시 전량 청산 및 카운터 `2→1` 차감, 이전 사이클 급락더미 즉시 청산 및 카운터 유지, 실매수·잔고부족 더미 기존 50% 분할+2단계 유지, 41일+ 구제 반등선 즉시 전량 청산, 기존 `stage=2` 급락더미 잔여 50% 즉시 청산·가중평균가 산출·중복 차감 방지)
  - EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/`) 파일 배포 및 원격 구문(`py_compile`)·설정값·크론 로그(`cron.log`) 점검 완료

## [2026-12-15 09:01] 업데이트 이력 (Commit ID: dd3045a)
- **요청 사항**:
  - 일일 매도 2단계 진입 점검 및 일일 매수(떨사) 기준 시각을 미국 정규장 마감 10분 전(`15:51 ET`)에서 4분 전(`15:56 ET`, 조기폐장 `12:56 ET`)으로 변경 및 GitHub 커밋/푸시·EC2 실서버 배포 (`/git-commit`)
- **수정 내용**:
  - `bitget_Ejftkdhvkf.py`:
    - `DAILY_CHECK_ET_MINUTE = 51` → `56` 변경 (`L71-L72`: 미국 정규장 마감 4분 전 `15:56 ET`, 하절기 `04:56 KST` / 동절기 `05:56 KST`, 조기폐장 `12:56 ET`)
    - `get_daily_check_et_hour()`, `매도체크()`, `매수매도프로세스()` 내 관련 주석 및 문서 문자열(`10분 전 / 51분` → `4분 전 / 56분`) 현행화 (`L157`, `L3058`, `L3079`, `L3632-L3634`, `L3675`)
    - 기존 5분 크론탭(`1-59/5 * * * 1-5`)이 매시 `:56`분에 실행되므로 크론탭 변경 없이 자동 일치
  - `README.md`: 본문 전략 설명(`L16`, `L28`) `15:56 ET` / `12:56 ET` / `4분 전` 현행화 및 하단 변경 이력 누적
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 로컬 정적 구문 검사 통과
  - EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/`) 배포 및 원격 구문(`py_compile`)·설정값(`DAILY_CHECK_ET_MINUTE = 56`)·크론탭(`1-59/5`)·크론 로그(`cron.log`) 점검 완료

## [2026-12-17 15:24] 업데이트 이력 (Commit ID: 4b33304)
- **요청 사항**:
  - 2단계 추세추종 차수 보유 중에도 4시간 간격 정기 브리핑을 발송하지 않고 새벽 일일 점검 1회만 수신하도록 변경 요청
  - 텔레그램 메시지(`🎯 차수별 매도 기준가`)에서 2단계 차수에 대해 매도 조건 1(최저보전가)과 매도 조건 2(1h 5MA 버퍼) 중 실제 우선 적용되는 조건 1개를 표시하고 라벨로 조건 1/2 여부를 명시하도록 개선 요청
- **수정 내용**:
  - `bitget_Ejftkdhvkf.py`:
    - `STAGE2_BRIEFING_INTERVAL_HOURS = 4` → `0` 변경 (`L1134`: 0 이하 비활성화 → 2단계 보유 중에도 새벽 일일 점검 1회만 발송, 상시 매도 감시 및 실제 매도 알림은 유지)
    - 정기 브리핑 분기 조건에 `STAGE2_BRIEFING_INTERVAL_HOURS > 0` 가드 추가 (`L3079-L3080`: `ZeroDivisionError` 방지)
    - 2단계 차수 텔레그램 브리핑 포맷 개선 (`L3020-L3032`): `조건1: 최저보전가`(`보존선 × 0.998`)와 `조건2: 1h 5MA`(`1h 5MA × 0.996`) 중 더 높은 가격(우선 적용 조건)을 표시하고 `(2단계 잔여50% · 조건2: 1h 5MA)` / `(2단계 잔여50% · 조건1: 최저보전가)` 라벨 명시 (MA 미조회 시 조건 1 폴백)
  - `README.md`: 본문 설정 표(`STAGE2_BRIEFING_INTERVAL_HOURS = 0`) 현행화 및 하단 변경 이력 누적
- **검증 결과**:
  - `python -m py_compile bitget_Ejftkdhvkf.py` 로컬 정적 구문 검사 통과
  - EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/`) 배포 및 원격 구문(`py_compile`)·설정값·크론 로그(`cron.log`) 점검 완료

## [2026-12-17 23:03] 업데이트 이력 (Commit ID: afb35f9)
- **요청 사항**:
  - 2단계 `1h 5MA` 매도 시 완성봉 마감 대기 방식의 급락 지연 리스크를 보완하기 위해 대안 A(완성봉 기본 `-0.4%` + 실시간 급락 비상 탈출 `-1.8%` 2중 기준) 적용 및 `/git-commit` 배포
- **수정 내용**:
  - `bitget_Ejftkdhvkf.py`:
    - `TREND_MA_INTRABAR_EMERGENCY_PCT = 0.018` 상수 추가 (`-1.8%` 미만 급락 시 1h 완성봉 마감 전 즉시 비상 탈출, `0` 이하 비활성)
    - `_norm_emergency_buffer_ratio()`, `evaluate_intrabar_ma_emergency()` 순수 판정 헬퍼 추가 (`get_trend_ma_status()` 3-튜플 시그니처 유지)
    - `매도체크()` 내 1단계 목표가/구제 반등선 선검증 및 2단계 매도 판정에 `is_ma5_emergency` 분기 추가 (`실시간 급락 비상익절` / `구제 실시간 급락 비상청산`, 2단계 홀딩 로그 및 텔레그램 브리핑 라벨에 `비상 XX.XX` 병기)
    - `_sync_bot_state_to_sheet()`의 `trend_riding` payload에 `ma_intrabar_emergency_pct` 추가
  - `manual_buy.py`: `TREND_MA_INTRABAR_EMERGENCY_PCT = 0.018` 및 `STATE_SYNC` `ma_intrabar_emergency_pct` 동기화
  - `README.md`: 본문 전략 설명·설정 변수 표 현행화 및 하단 변경 이력 누적
- **검증 결과**:
  - 로컬 `python -m py_compile bitget_Ejftkdhvkf.py manual_buy.py` 정적 구문 검사 통과
  - AST 기반 단위 검증 5개 경계 시나리오 통과 (`cut=38.7988`: 일반 흔들기 `-1.39%` 홀딩, 비상 급락 `-1.82%` 즉시 매도, `0` 비활성, `%` 정규화 `1.8 -> 0.018`, `MA=0` 방어)
  - EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/`) 배포 및 원격 구문(`py_compile`)·설정값·크론 로그(`cron.log`) 점검 완료

## [2026-12-18 08:55] 업데이트 이력 (Commit ID: e6b55d6)
- **요청 사항**:
  - 기존 떨사오팔(Long) 전략에 V3 기반 조건부 **오사떨팔(Short)** 양방향 전략을 확장하고, 숏 수익을 41일+ 고가 구제 롱 소각에 연동하는 설계·시뮬레이션 검증 및 구현 (`/ask` → `/apply` → `/git-commit`)
  - 숏 스위치 가동 범위를 `7~13차`(`SHORT_SWITCH_MAX_LONG_ROUNDS = 13`)로 제한해 극단 바닥 V자 반등 및 롱 매수 재원을 보호하고, 적극적 구제 부스터형(`ENABLE_SHORT_SURGE_DUMMY = False`), 급등 더미 최대 `4회` 상한 제외, 차수 유지력 3대 자금 해법(`ADJ_DIVISOR = 20.0`, `SHORT_INVEST_RATIO = 0.5`, `SHORT_RESERVE_LONG_UNITS = 2.0`) 반영
- **수정 내용**:
  - `bitget_Ejftkdhvkf.py`:
    - 설정 상수 신설 및 자금 배분 동기화: `ADJ_DIVISOR = 20.0` 조정, `ENABLE_SHORT_STRATEGY = True` 및 `SHORT_*` 파라미터 블록(`7~13차` 스위치, `4차` 해제, `20MA/50MA` 역배열, `+3.0%/+4.5%` 상승 진입, 최대 `4회`, `0.5배` 투입, 롱 `2차수` 예비금 보호, `ENABLE_SHORT_SURGE_DUMMY = False`, `-3.5%` 분할익절, `+15%` 하드손절, `20MA × 1.02` 레짐 청산, `SHORT_PROFIT_TO_OFFSET_RATIO = 1.0`, `SHORT_AFFECT_NEXT_INVEST = False`) 추가
    - Bitget 숏 주문·지표 헬퍼 구현: `place_open_short()`, `place_close_short()`, `extract_daily_ma_alignment()`, `evaluate_short_ma_break()`
    - 양방향 원장·상태 격리 및 하위 호환: `_norm_position_side()`, 엑셀 `"포지션"` 컬럼(`LONG` 기본값 자동 보정), `_실현손익_시리즈()` 롱·숏 수익률/수수료 부호 분리, `sync_round_state_from_excel()` 롱(매수가 내림차순 `rounds`)·숏(진입가 오름차순 `short_rounds`) 독립 정렬, `has_active_intraday_watch_targets()` 5분 장중 감시 통합
    - 숏 스위치·급등더미·진입/청산/구제연동 구현: `evaluate_and_update_short_switch()`, `count_active_short_round_breakdown()`(`급등더미` 4회 상한 제외), `가능다음숏차수()`, `숏진입기록()`, `_record_dummy_short_entry()`, `숏청산체크()`, `숏진입체크()`, `매수매도프로세스()` 연결 및 `_sync_bot_state_to_sheet()` 숏 지표 확장
  - `manual_buy.py`: `--side {long,short}` CLI 옵션 추가, `--check-only` 시 `[오사떨팔(Short) 현황 요약]` 출력, 숏 수동 진입 및 롱 `포지션 == "LONG"` 격리 동기화
  - 계획서 및 문서: `.plan/2026-12-18_0052_양방향_조건부오사떨팔_확장_및_구제연동_계획서.md`, `README.md` 본문 전략·설정표 및 누적 이력 현행화
- **검증 결과**:
  - 로컬 정적 검증: `python -m py_compile bitget_Ejftkdhvkf.py manual_buy.py` 통과 및 `python manual_buy.py --help` (`--side {long,short}`) 출력 확인
  - 격리 통합 검증 11개 시나리오 전체 통과 (`ALL 11 SCENARIOS PASSED SUCCESSFULLY!`): 하위 호환성, 1~6차 OFF/7차 ON/4차 OFF/정배열 차단, `13차` 초과(`14차`) 하드 차단, `ENABLE_SHORT_SURGE_DUMMY` False/True 전환, 급등더미 `4회` 상한 제외 및 `1~6차` 비충돌 정렬, `0.5배`·`ADJ_DIVISOR=20.0`·`2차수` 예비금 보호 더미 전환, `-3.5%` 50% 분할익절→`1h 5MA` 2단계→45일 롱 구제 상계 및 `다음투자금` 비왜곡, 5분 감시 `+15%` 하드손절(`SHORT_STOP_LOSS`), 일일 `20MA×1.02` 레짐 청산(`SHORT_REGIME_EXIT`), 독립 정렬 및 손익 부호 정합성, `ENABLE_SHORT_STRATEGY=False` 롤백 & `manual_buy.py --side short` 연동
  - EC2 실서버(`/var/autobot/bitget_Ejftkdhvkf/`) 파일 배포 및 원격 구문(`python3 -m py_compile`)·설정값·크론 로그 점검 완료
