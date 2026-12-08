# BTC 사이클 대시보드

`https://cryptodan.vercel.app` (Crypto Dan · 암호화폐 사이클 분석 Dashboard Beta)의 22개 지표에
**미국 10년물 국채금리 · 달러인덱스(DXY) · 금(XAU/USD)** 3개 매크로 지표와 **TradingView 실제 위젯 5개**를 더한 26개 지표를
**무료·공개 API만으로 직접 수집·계산**해 보여주는 개인용 웹 대시보드입니다.
서버·빌드 없이 `index.html` 하나로 열리고, Vercel·GitHub Pages 같은 정적 호스팅에 그대로 올릴 수 있습니다.

> 모든 수치는 공개 원자료에서 실제로 받아 계산한 값입니다. **더미·가상 값은 없습니다.**
> 무료 소스로 완전히 같게 재현되지 않는 지표는 화면과 이 문서에 `근사·대체` / `부분 수집`으로 표시했습니다.

---

## 1. 파일 구성

| 파일 | 설명 |
|---|---|
| `update_data.py` | 데이터 수집·계산 파이프라인 (표준 라이브러리만 사용, `lxml` 1개만 외부 의존) |
| `index.html` | 대시보드 본체 (Chart.js CDN, 한국어, 다크/라이트) |
| `data.json` | 계산 결과 원본 (지표 26개 + KPI + 출처) |
| `data.js` | 같은 내용을 `window.DASHBOARD_DATA` 로 감싼 파일 — `file://` 로 열어도 차트가 뜨게 함 |
| `verify.py` | 헤드리스 브라우저로 렌더링·콘솔 에러·차트 픽셀·봉 단위 7종·기간별 9종·카드별 개별 기간·TradingView 위젯·모바일을 확인하고 스크린샷을 저장 |
| `verify_live.py` | 실시간 갱신 계층 검증 (15초 주기 실측, CORS, 백그라운드 절전, API 차단 폴백, 계산식 검산) |
| `verify_hl.py` | 차트 최고·최저 대비 캘아웃 검증 (카드 24개 × 7구간, 라벨 영역·겹침·NaN, 실시간 반영, 모바일 390px) |
| `verify_summary.py` | 상단 `📋 전체 지표 언제 보나 · 현재 위치 모아보기` 검증 (26개 항목·상태 필터·접기/펼치기·행 클릭 이동·실시간 배지 동기화·PC 1500/1280·모바일 390) |
| `verify_tooltip.py` | 차트 말풍선(툴팁) ON/OFF 검증 (차트 터치 시 표시·바깥 터치/스크롤 시 닫힘·OFF 시 미표시·localStorage 유지·기간/봉 전환 후 새 차트 적용·모바일 390 터치) |
| `screenshots/` | 검증 스크린샷 |
| `cache/` | 원본 응답 캐시(자동 생성). 지우면 다음 실행 때 다시 받습니다 |

---

## 2. 빠른 시작

```bash
cd btc-cycle-dashboard
python3 update_data.py          # 데이터 수집·계산 → data.json / data.js 생성
# index.html 을 브라우저로 열기 (file:// 가능)
```

- 소요 시간: 캐시가 없을 때 약 2~4분(고래 CVD 제외), 캐시가 있으면 30~45초 안팎
  (미 10년물 금리는 1990~올해 연도별 CSV 37개를 따로 받으므로 첫 실행 때만 30초쯤 더 걸립니다. 과거 연도 파일은 30일 캐시)
- `--whale-days 400` (기본 365) : 고래 CVD를 며칠치까지 모을지. 하루치 파일을 하나씩 받아 `cache/whale/` 에
  쌓으므로 **처음 한 번만 오래 걸리고**(하루 약 2초), 다음부터는 새 날짜만 받습니다. 현재 400일치가 들어 있습니다.
- `--skip-heavy` : 고래 CVD 수집을 건너뛰고 나머지만 갱신
- `--stage whale` : 고래 CVD만 수집 (시간이 오래 걸릴 때 나눠 실행)
- `--offline` : 네트워크 없이 캐시만으로 재계산

브라우저 캐시 때문에 새 값이 안 보이면 페이지에서 **`데이터 다시 읽기`** 버튼을 누르세요
(`data.json` 재조회 + 실시간 시세 API 즉시 재조회를 한 번에 실행합니다).

---

## 3. 대시보드 기능

- **상단 KPI 12개**: BTC 현재가·미국 10년물·달러인덱스·금(XAU/USD)·ETF 5거래일·고래 순매수·MVRV Z·NUPL·200주선 대비·해시리본·김치프리미엄·공포탐욕 (카드 배치 순서와 같게 매크로 → 수급 → 추세 순)
- **26개 지표 카드**: 최신 값 배지, 보조 통계, 인터랙티브 차트, 실시간 등급 칩(`LIVE` / `LIVE·근사` / `일간`), 로그축 토글
  - **컨트롤은 상단 한 덩어리에 세 줄로 붙어 있습니다(2026-12-05 변경).** ① 위 줄 **`기간별 (나머지 25개 카드)`** 9종(`1일 · 1주일 · 1달 · 3달 · 6달 · 1년 · 3년 · 5년 · 전체`)은 카드 #2~#26의 계산 차트 표시 구간을 한 번에 바꾸고, S&P500·미10년물·달러·금의 TradingView 위젯 interval도 같이 바꿉니다. ② 둘째 줄 **`봉 단위 (BTC 대표)`** 7종(`1분봉 · 15분봉 · 1시간봉 · 4시간봉 · 1일봉 · 주봉 · 달봉` + `로그축`)은 대표 차트(#1)의 TradingView interval(1·15·60·240·D·W·M)만 바꿉니다. ③ 셋째 줄 **`말풍선 (전 차트 공통)`** `말풍선 ON / OFF` 토글은 아래 3-5. 모바일(390px)에서는 세 줄이 각각 가로 스크롤됩니다.
  - **카드별 개별 기간(2026-12-04 추가).** 카드 #2~#26 안에 각각 그 카드만의 기간 9종(`1일 · 1주일 · 1달 · 3달 · 6달 · 1년 · 3년 · 5년 · 전체`)이 들어 있습니다. 누르면 **그 카드만** 다시 그려지고(카드 상태 `CARDPERIOD[key]`, 초기값 = 글로벌 기간), 상단과 다른 기간이면 카드 캡션에 `· 개별` 과 바 안의 `개별` 칩이 붙습니다. 상단 글로벌 `기간별` 을 누르면 전 카드가 그 기간으로 **일괄 동기화**되고 `개별` 표시가 사라집니다. 대표 차트(#1)에는 이 버튼이 없고(상단 `봉 단위` 7종만), 사이클 표 카드도 표라서 기간 버튼이 없습니다(24개 카드에 9종씩). 모바일에서는 한 줄 가로 스크롤.
  - **`1일`·`1주일`은 촘촘한 실시간 곡선**: BTC 분·시간봉(Kraken/Coinbase/OKX, 15m 96점·1h 168점)을 받아 가격 계열은 마지막 값에 BTC 가격비를 곱해 그리고, MVRV는 `MVRV×가격비`, NUPL은 `1−1/MVRV`, MVRV Z는 `z+(Δ가격)/σ` 로 다시 계산합니다. 김치프리미엄은 빗썸 10분봉(1일)·1시간봉(1주일) ÷ (바이낸스 5분봉·1시간봉 × 실시간 환율) 실데이터입니다. 이동평균·밴드처럼 천천히 변하는 계열은 마지막 값으로 평평하게 두고, 카드 캡션에 `15분봉 연동 근사` / `1시간봉 연동 근사` 를 표시합니다. 체결 틱마다 각 곡선의 마지막 점이 현재가로 움직입니다.
  - **카드별 가이드 블록(26개 전부)**: 제목 아래 `언제 보나` 1~2줄 + 🔴 **고점(과열·매도 참고)** / 🟢 **저점(침체·분할매수 참고)** 2열 박스 + 현재 값이 어느 영역인지 `현재 · 🔴 고점권 / 🟡 중립권 / 🟢 저점권` 칩. 배지 값이 실시간으로 바뀌면 칩도 따라 바뀝니다. 내용은 `index.html`의 `GUIDES`와 `update_data.py`의 `GUIDE`(→ `data.json indicators[].guide`)에 같이 들어 있어 매일 자동 갱신에도 덮어쓰이지 않습니다.
  - **📋 전체 지표 언제 보나 · 현재 위치 모아보기(2026-12-04 추가, 상단 컨트롤 바 바로 아래).** 26개 카드의 `언제 보나`·`현재 상태`·`🔴 고점 기준`·`🟢 저점 기준`을 한 표에 모아 보여 줍니다. **카드 안의 가이드 박스는 그대로 유지**되고, 이 섹션은 같은 `GUIDES`/`data.json` 문구와 같은 판정 함수(`guideZoneKind`)를 쓰므로 두 곳의 문구·판정이 어긋나지 않습니다.
    - 상태 칩 필터 `전체 / 🟢 저점·매수권 / 🟡 중립권 / 🔴 고점·과열권 / ⚪ 복합` — 칩의 숫자는 **지금 값 기준 실시간 집계**이고, 필터를 걸어 둔 상태에서 값이 바뀌면 행도 따라 빠지고 들어옵니다. 구역(`zone`)이 없는 복합 지표(대표 차트·해시리본·미국 매크로)는 `⚪ 복합`으로 모입니다.
    - 행을 누르면 그 카드(`#1`~`#26`)로 부드럽게 스크롤하고 카드에 주황 테두리를 잠깐 표시합니다(상단 sticky 컨트롤 높이를 빼고 이동).
    - PC는 5열 표(`# · 지표 · 현재 상태 · 🔴 고점 기준 · 🟢 저점 기준`, 지표 아래 `언제 보나` 1줄), 모바일 390px는 컴팩트 카드 1열. 가로 넘침 0.
    - 접기/펼치기 버튼이 있고, **PC는 펼침 / 모바일은 접힘**이 기본값이며 누른 상태는 브라우저에 기억됩니다.
    - `현재 상태` 배지는 `applyLiveSnapshot()` 이 끝날 때마다 `updateGuideZones()` 를 다시 돌려 카드 안 칩과 함께 초 단위로 갱신됩니다.
- **카드 배치 5개 섹션**: ⓿ 대표 차트 — **TradingView Advanced Chart 위젯**(`BITSTAMP:BTCUSD`) + Bitstamp 체결 스트림 실시간 캔들 카드(전체폭) → ① 1순위 매크로·선행 유동성(10년물·DXY·금 3열 + 미국 매크로 전체폭) → ② 2순위 실시간 수급·바닥 확인 온체인(ETF·실현가격·MVRV·MVRV Z·NUPL·공급 P/L·손실 주소·고래 CVD) → ③ 3순위 추세·채굴자·심리(200/240주선·해시리본·공포탐욕·김치프리미엄·25주선 MACD) → ④ 4순위 장기 사이클 배경(월간 RSI 45/85·월봉 RSI·월봉 볼린저·반기봉·사이클 표·HODL·뉴 레인보우·밸류에이션).
  **카드 번호는 화면에 보이는 순서 그대로 `#1`(대표 차트)~`#26`** 이며, `render()`가 순서대로 부여하고 `data.json indicators[].num` 에도 같은 값이 들어갑니다(2026-12-04 변경). 행이 비지 않게 매크로·사이클 표·25주선·밸류에이션 카드는 전체폭(`wide`)입니다.
- **TradingView 위젯 5개**(실제 임베드, `s3.tradingview.com/tv.js`): `BITSTAMP:BTCUSD`(#1) · `FOREXCOM:SPXUSD`(#5) · `FRED:DGS10`(#2) · `CAPITALCOM:DXY`(#3) · `OANDA:XAUUSD`(#4). 뒤 4개는 **그 카드 안의 기간 버튼**이나 상단 글로벌 `기간별` 을 누를 때 interval이 `5분·1시간·일·주·월`로 재초기화되고(FRED:DGS10은 일별 고시라 일·주·월만), 카드별로 누르면 **그 카드 위젯만** 바뀝니다. 위젯은 자체 실시간 데이터로 움직입니다. 같은 카드의 헤더 수치·통계·캘아웃은 우리 실시간 계산이 담당합니다. (TradingView 무료 위젯에서 `SP:SPX`·`TVC:US10Y`·`TVC:DXY` 는 "TradingView 에서만 제공되는 심볼"로 막혀 위 대체 심볼을 실측으로 골랐습니다.)
- **정확도 배지**: `직접 계산` / `근사·대체` / `부분 수집` / `미연동` — 카드마다 출처와 기준일 표시
- **실시간 시세 갱신**: 헤더 상태 배지 `LIVE · HH:MM:SS` + `Bitstamp · 실시간` — **Bitstamp 체결 스트림(WebSocket)** 으로 끊김 없이 갱신하고, 끊기면 15초 폴링으로 이어집니다 (아래 3-1)
- **차트 최고·최저 캘아웃**: 모든 차트(35개 캔버스)에 표시 구간의 고점 `→ 값(-22.51%, 10/07)`(빨강)·저점 `값(+17.88%, 11/23) ←`(파랑)을 표시. 현재값(실시간가 포함) 대비 %를 계산하며, 0을 넘나드는 순유입·CVD·김치프리미엄 등은 % 대신 부호 델타(`%p`)로 표시합니다. 기간 버튼·테마·모바일 폭에 맞춰 라벨 위치를 뒤집고 겹치면 위/아래로 밀어냅니다 (아래 3-2)
- **다크/라이트 테마** 토글 (설정은 브라우저에 저장)
- 반응형: 데스크톱 2열, 모바일 1열

### 3-1. 실시간 갱신 (WebSocket 스트림 + 15초 폴링, 서버 없음)

| 용도 | 1순위 | 폴백 | 비고 |
|---|---|---|---|
| BTC/USD 현재가 | **Bitstamp WebSocket** `wss://ws.bitstamp.net` → `live_trades_btcusd` | REST 15초: OKX `ticker?instId=BTC-USDT` → Kraken `Ticker?pair=XBTUSD` → Coinbase `/v2/prices/BTC-USD/spot` | WebSocket 은 CORS 제한이 없어 대표 차트와 같은 거래소 체결가를 그대로 받습니다(2026-12-02 헤드리스 Chrome 실측: 초당 약 0.6건) |
| BTC/KRW | **빗썸** `GET /public/ticker/BTC_KRW` | USD×환율 환산 | 15초 |
| BTC/USDT | **바이낸스** `data-api.binance.vision/api/v3/ticker/24hr?symbol=BTCUSDT` (`api.binance.com` 은 451 지역차단) | 빗썸 KRW÷환율 | 15초 |
| USD/KRW(기준 환율) | `open.er-api.com/v6/latest/USD` | `@fawazahmed0/currency-api` → `data.json` ECB 환율 | 15초(고시는 일 1회) |
| USD/KRW(시장) | 빗썸 `USDT_KRW` | — | 15초 |
| 공포·탐욕 | alternative.me `fng/?limit=1` | `data.json` 값 유지 | 15초 |

- **끊김 없는 체결 스트림**: Bitstamp `live_trades_btcusd` 로 체결가를 받아 BTC 현재가·대표 차트 마지막 봉·캘아웃을 갱신합니다.
  차트 다시 그리기는 **0.8초에 한 번**으로 묶어(마지막 값만 반영) 체결이 몰려도 UI가 멈추지 않습니다.
- **자동 재연결**: 연결이 끊기거나 90초간 조용하면 1→2→4…최대 30초 백오프로 다시 붙고, 그동안은 15초 REST 폴링이 가격을 채웁니다.
  REST 15초 폴링은 김치프리미엄·공포탐욕·24시간 변동률을 위해 계속 돕니다.
- **탭 백그라운드**에서는 스트림과 폴링을 모두 멈추고, 복귀하면 즉시 스트림을 다시 열고 한 번 갱신하며 보고 있던 봉도 다시 받습니다(`visibilitychange` + `focus`).
- **김치프리미엄 = 빗썸 BTC/KRW ÷ (바이낸스 BTC/USDT × 실시간 USD/KRW) − 1**: 국내가는 빗썸, 해외가는 바이낸스, 환율은 `open.er-api.com`(실패 시 jsDelivr currency-api → `data.json` ECB 고시). 카드에 빗썸 BTC·바이낸스 BTC·기준 환율·빗썸 USDT 프리미엄을 함께 표시합니다. 과거 일봉은 최근 200일이 빗썸 24h 봉 × 바이낸스 일봉(KST 자정), 그 이전 구간은 빗썸 캔들 제공 한도(200일) 때문에 업비트 일봉 × 바이낸스 UTC 일봉으로 이어 그립니다(차이 보통 0.1~0.4%p).
- **실시간으로 다시 계산되는 값**: BTC 원화·달러가, 24시간 변동률, 김치프리미엄, 25/200주선 괴리율(마지막 봉 종가를 실시간가로 치환), 월봉 볼린저 상단 대비, 사이클 고점 대비, 실현가격 대비, 회귀 적정가(뉴 레인보우·밸류에이션) 대비, 월간 RSI(이번 달 종가를 실시간가로 치환해 Wilder 재계산), 공포·탐욕.
- 값이 갱신된 카드에는 제목 옆 `LIVE` 칩이 붙고, 칩에 마우스를 올리면 계산 기준(예: `200주선 $67,881`)과 소스·시각이 나옵니다. 온체인·ETF·매크로처럼 일별로만 갱신되는 지표는 `data.json` 값을 그대로 씁니다.
- API가 모두 실패하면 값은 지우지 않고 마지막 성공값을 유지한 채 배지가 `캐시 · HH:MM:SS`(성공 이력 없으면 `오프라인 · data.json 값`)로 바뀝니다.

### 3-2. 차트 최고·최저 대비 캘아웃 (2026-12-02 추가)

표시 중인 구간(기간 버튼으로 잘린 범위)의 **최고점·최저점**을 찾아, 현재값이 그 지점보다 몇 % 위/아래인지 차트 안에 라벨로 붙입니다.

- 형식: 고점 `→ 124,659(-52.04%, 25/10/06)`(빨강) · 저점 `39,568(+50.96%, 24/01/22) ←`(파랑). 날짜는 1년 이하 `MM/DD`, 그보다 길면 `YY/MM/DD`(분봉 데이터만 `HH:MM`).
- 현재값은 카드의 최신 값이며, 15초 실시간 갱신 대상(BTC 가격·김치프리미엄·공포탐욕)은 매 tick마다 실시간 값으로 다시 계산합니다. 실시간가가 구간 신고가·신저가이면 그 값이 라벨이 됩니다.
- 기준 계열: 가격 카드는 가격 본선(이동평균·밴드 제외, 캔들 차트는 꼬리 고가/저가), 실현가격 카드는 시장가, ETF·고래 보조 패널은 일별 순유입/순매수, MACD·RSI 패널은 각 지표선.
- 0을 넘나드는 시리즈(김치프리미엄·NUPL·MVRV Z·ETF 순유입·고래 CVD·MACD)와 극값이 시리즈 크기에 비해 0에 가까운 경우(손실 UTXO 저점 등)는 `%` 대신 부호 델타(`+42.82%p`)로 표시해 `Infinity%`·`NaN%`가 나오지 않습니다.
- 고점·저점이 현재 지점과 같으면 그 라벨은 생략합니다(누적선 오른끝의 `0.00%` 방지).
- 라벨은 차트 영역 안에서 좌우로 뒤집히고, 고점·저점 라벨이 겹치면 한쪽을 위·아래로 밀어냅니다. 다크/라이트 테마에 각각 고대비 색을 씁니다.
- 카드 #6(사이클 표)은 차트가 아니어서 캘아웃이 없습니다.
- 대표 차트(#26)는 본선이 캔들이라 꼬리 고가/저가로 고점·저점을 잡고, 거래량 보조 패널은 거래량 시리즈로 따로 표시합니다.

### 3-3. 대표 차트 — TradingView 위젯 임베드 (2026-12-04 갱신)

카드 #26 은 **TradingView Advanced Chart 위젯을 실제로 삽입**합니다(iframe, `s3.tradingview.com/tv.js`).
카드 안의 **`봉 단위` 7종** 버튼이 위젯 `interval` 을 바꾸고, 같은 봉의 **Bitstamp 체결 스트림 실시간 캔들 + 고저점 캘아웃**을
위젯 아래에 함께 그립니다. 위젯이 막히는 환경이면 안내 문구로 대체되고 계산 차트는 그대로 남습니다.

- 심볼·주기: **BITSTAMP:BTCUSD** (`1분봉`=1 · `15분봉`=15 · `1시간봉`=60 · `4시간봉`=240 · `1일봉`=D · `주봉`=W · `달봉`=M)
- 위젯 옵션: 다크/라이트 테마 연동(테마를 바꾸면 위젯을 같은 테마로 다시 만듭니다), 상단·측면 툴바 숨김(우리 `봉 단위` 바를 유일한 주기 컨트롤로), 거래량은 위젯 기본 표시
- 카드 헤더·통계는 위젯과 별개로 **우리 계산**이 채웁니다: 현재가(체결 스트림), 마지막 봉 시·고·저·종, EMA(8) 대비, BMSB(주봉 20SMA·21EMA), 거래량·20봉 평균
- 아래 캔버스(190px): 같은 봉의 계산 캔들 + `EMA(8)` + 주봉 Bull Market Support Band + **표시 구간 고점/저점 캘아웃**
- **주봉·달봉**: `update_data.py` 의 주봉(2011-08~, 월요일 시작)과 일봉을 월 단위로 묶은 달봉을 씁니다. BMSB 는 직전 완료 주까지의 주봉 종가로 계산합니다.
- **분·시간봉 이력**: Bitstamp OHLC API 는 `Access-Control-Allow-Origin` 이 없어 브라우저에서 직접 못 부르므로, `data.json` 봉은 첫 화면·오프라인용으로 두고 화면에서는 **Kraken BTC/USD → Coinbase BTC/USD → OKX BTC/USDT** 의 같은 주기 봉으로 최신을 맞춥니다. 카드 각주에 지금 쓰는 소스가 표시됩니다.

### 3-4. 실시간 등급 (모든 카드 표시, 2026-12-04)

| 칩 | 뜻 | 대상 카드 |
|---|---|---|
| `LIVE` | 체결 스트림·실시간 API 로 초 단위 갱신 | #26 대표 차트 · #1 김치프리미엄 · #4 공포탐욕 |
| `LIVE·근사` | 일간 원천 값에 **현재가를 넣어 다시 계산**(근사) — 배지·통계·캘아웃이 tick 마다 바뀜 | 200/240주선 · 25주선 MACD · 월봉 볼린저 · 월간 RSI(2) · 실현가격 · **MVRV** · **MVRV Z** · **NUPL** · 뉴 레인보우 · 밸류에이션 · 6개월봉 · 사이클 · 매크로(BTC·S&P) |
| `일간` | 원천이 일봉만 제공 — 값과 기준일을 그대로 표시(꾸며내지 않음) | ETF 순유입 · 고래 CVD · 해시리본 · 손실 UTXO · 이익/손실 공급 · HODL Waves · 10년물 · DXY · 금 |

- 현재가 연동 계산식: `MVRV = 현재가 ÷ 실현가격`, `NUPL = 1 − 실현가격/현재가`, `MVRV Z ≈ (현재가 − 실현가격) ÷ (일봉 4년 종가 표준편차)`.
- `일간` 카드 중 #23·#24·#25 는 TradingView 위젯이 실시간 차트를 보여 주고, 카드 배지·통계는 원천 고시값과 기준일을 유지합니다.

### 3-5. 차트 말풍선(툴팁) ON/OFF (2026-12-05 추가)

- 차트를 터치하면 뜨는 **검은 툴팁 박스**를 상단 컨트롤 셋째 줄 **`말풍선 ON / OFF`** 로 끄고 켤 수 있습니다. 값은 `localStorage`(`btcdash-tooltip`: `1`/`0`)에 저장되어 다음 방문에도 유지됩니다.
- **OFF** 이면 대표 캔들 차트(#1) · 카드 #2~#26 의 라인/캔들 차트 · 보조 패널(RSI·MACD)까지 **34개 캔버스 전부**에서 툴팁이 그려지지 않습니다. 구현은 ① `baseOptions()` 의 `tooltip.enabled`(새로 그리는 차트), ② `Chart.defaults.plugins.tooltip.enabled`(기간·봉 전환·데이터 다시 읽기로 새로 만드는 차트), ③ `applyTooltipMode()` 가 살아 있는 모든 차트의 `options.plugins.tooltip.enabled` 를 맞추는 세 겹입니다. 토글을 누르면 열려 있던 툴팁도 닫힙니다.
- **ON** 이어도 툴팁이 화면에 고정되어 남지 않습니다. 차트 **바깥 영역을 터치·클릭**하거나, 페이지를 **스크롤**하거나, **다른 차트를 터치**하거나, `Esc` 를 누르면 열린 툴팁을 `chart.tooltip.setActiveElements([], {x:0, y:0})` + `chart.setActiveElements([])` + `chart.update('none')` 로 닫습니다(스크롤은 `requestAnimationFrame` 으로 한 번만 처리). 또한 **손가락으로 연 툴팁은 10초 뒤 스스로 닫히므로**, 바로 위 임베디드 TradingView 위젯(iframe)을 만져 부모 문서에 터치 이벤트가 오지 않는 경우에도 검은 박스가 화면에 남지 않습니다.
- 검증: `python3 verify_tooltip.py` (또는 `BASE_URL=https://apthink-cyber.github.io/btc-cycle-dashboard/ python3 verify_tooltip.py`). 차트 클릭 시 표시→바깥 클릭/스크롤/다른 차트 이동 시 닫힘, OFF 시 34개 캔버스 전부 미표시, 새로고침 후 유지, 기간·봉 전환 후 새 차트 적용, 모바일 390px 터치, 자사 콘솔 에러 0, 가로 넘침 0 을 확인합니다. 스크린샷: `downloads/btc-cycle-dashboard/tooltip-toggle-mobile.png`·`tooltip-toggle-pc.png`.

---

## 4. 26개 지표 구현 현황

| # | 지표 | 구현 | 데이터 소스 | 구분 |
|---|---|---|---|---|
| 26 | **BTC · Bitstamp BTC/USD** (대표 차트) | **TradingView Advanced Chart 위젯(BITSTAMP:BTCUSD)** + 카드 안 `봉 단위` 7종(1분봉~달봉). 위젯 아래에 같은 봉의 계산 캔들(EMA8·주봉 BMSB·고저점 캘아웃)과 체결 스트림 실시간 갱신 | TradingView 위젯 + Bitstamp 공개 OHLC API `api/v2/ohlc/btcusd`(일봉 2011-08-20~, 주봉, 분·시간봉) + Bitstamp WebSocket 체결 | 직접 계산 |
| 1 | 김치프리미엄 | 빗썸 BTC/KRW ÷ (바이낸스 BTC/USDT × USD/KRW) − 1 | 빗썸 공개 API · 바이낸스(data-api.binance.vision) · Frankfurter(ECB) | 직접 계산 |
| 2 | 6개월봉(H1/H2) | 월봉을 반기로 합성, 연속 상승/하락 반기 수 표시 | Binance 일봉 + Kraken 주봉 | 직접 계산 |
| 3 | 월봉 + RSI(14) | Wilder RSI 직접 계산 | Binance/Kraken 월봉 | 직접 계산 |
| 4 | 공포·탐욕 | 원본 지수 + 30일/1년/전체 평균 | alternative.me API | 직접 |
| 5 | 월봉 + 커스텀 볼린저밴드 | 월봉 종가, 기간 20·2σ (카드 내 파라미터 표기) | 월봉 종료가 | 직접 계산 |
| 6 | Bottom→Top 기간 | 사이클 저점·고점 일자와 소요일·상승률 표 | 공개 사이클 기준일 + 일별 종가 | 직접 |
| 7 | 25주선 + MACD | 주봉 SMA25, MACD(12,26,9) | 주봉 종가 | 직접 계산 |
| 8 | 200/240주선 + RSI | 주봉 SMA200·SMA240, RSI14 | 주봉 종가 | 직접 계산 |
| 9 | 해시리본 | 해시레이트 SMA30/SMA60 교차 → BUY 신호 | blockchain.info 해시레이트(5년) | 직접 계산 |
| 10 | New Rainbow | 제네시스 경과일 대비 log-log 회귀 + σ 밴드 10단 | 일별 종가(2010~) | **근사**(자체 회귀) |
| 11 | 월간 RSI 45/85 | 월간 RSI + 45·85 기준선, 기간 필터 | 월봉 종가 | 직접 계산 |
| 12 | 밸류에이션 밴드(2026~) | 같은 회귀를 2026-01~2027-12로 투영 (−2σ~+2σ) | 자체 계산 | **근사** |
| 13 | MVRV | `CapMVRVCur` 그대로 (실현시총 = 시총 ÷ MVRV 유도) | CoinMetrics Community API(무키) · 폴백 BGeometrics | 직접(공개 온체인) |
| 14 | MVRV Z-Score | (시총 − 실현시총) ÷ 전체 이력(2010-07-18~) 시총 모집단 σ | CoinMetrics Community API 유도 · 폴백 BGeometrics | 직접 계산 |
| 15 | 실현가격 | `PriceUSD ÷ CapMVRVCur` + 시장가 비교 | CoinMetrics Community API + Binance 가격 | 직접 계산 |
| 16 | 손실 주소 | **손실 UTXO 비율(%)로 대체** | BGeometrics `utxos-in-loss-pct` | **대체** |
| 17 | 공급 대비 이익/손실 % | 이익 공급 BTC ÷ (이익+손실 공급) | BGeometrics `supply-profit`·`supply-loss` | 직접 계산 |
| 18 | NUPL | `1 − 1 ÷ CapMVRVCur` + 구간 라벨 | CoinMetrics Community API · 폴백 BGeometrics | 직접 계산 |
| 19 | HODL Waves(1주~1개월) | UTXO 나이 밴드별 BTC 수량 → 전체 대비 % 환산 | BGeometrics `hodl-waves-supply` | 직접 계산 |
| 20 | 현물 ETF 순유입 | 미 전체 ETF 일별 순유입·누적 | Farside Investors 전체 데이터 표 | 직접 |
| 21 | 고래 현물 CVD($1M~$10M) | 바이낸스 BTCUSDT aggTrades 중 체결금액 100만~1000만 달러의 일별 순매수와 누적 CVD | Binance Data Vision 원본 | **부분 수집**(400일: 2025-10-24~2026-11-27) |
| 22 | 미국 매크로 | BTC 월말, S&P500, CPI YoY, 기준금리 상단 | Binance / Nasdaq(SPY) / BLS / NY Fed | 직접(일부 대체) |
| 23 | 미국 10년물 국채금리 | 재무부 일별 국채 수익률 곡선의 10년물 par yield(1990~) | US Treasury 연도별 CSV 원문 | 직접 |
| 24 | 달러인덱스 (DXY) | ICE U.S. Dollar Index 종가, 일별 3년+주별 15년+분기 1980~ | CNBC Chart API `.DXY` | 직접(해상도 혼합, 카드에 표기) |
| 25 | 금 (XAU/USD 현물) | 온스당 금 현물가, 일별 3년+주별 15년+분기 1999~ | CNBC Chart API `XAU=` | 직접(해상도 혼합, 카드에 표기) |

---

## 5. 무료 데이터 한계와 대체 내역

이 환경에서 실제로 막히거나 값을 낼 수 없어 **다른 공개 소스로 대체**한 부분입니다.

| 원래 요구 | 이 환경에서의 상태 | 대신 쓴 것 |
|---|---|---|
| Binance 현물 REST API (`api.binance.com`) | **HTTP 451(지역 차단)** | `data-api.binance.vision`(김치프리미엄 현재가·일봉·klines, CORS 허용), OKX 공개 API(최근 시세), Binance Data Vision 공개 아카이브(캔들·aggTrades) |
| FRED (`fred.stlouisfed.org`) | 접속 차단(HTTP/2 오류·타임아웃) | CPI → BLS 공개 API, 기준금리 → NY Fed EFFR API, S&P500 → Nasdaq |
| Yahoo Finance ^GSPC | HTTP 429(과다 요청) | Nasdaq SPY 일별 종가 → **S&P500 지수가 아닌 SPY ETF 가격**(지수의 약 1/10 수준). 카드에 명시 |
| CoinMetrics Community API `CapRealUSD`(실현시총) | 무료 플랜 403(유료 지표) | 시총 ÷ MVRV 로 유도(같은 값, BGeometrics 대비 MVRV 평균오차 0.0016) |
| CoinGecko | 키 요구(401) | 미사용(가격은 Binance Data Vision/OKX/Kraken 사용) |
| CryptoCompare | 키 요구(401) | 미사용 |
| "주소(Addresses) in Loss" | 무료 공개 소스 없음 | BGeometrics **손실 UTXO 비율**로 대체(방향 동일, 절대 수준 다름) |
| New Rainbow / 밸류에이션 밴드 | Crypto Dan 고유 피팅 상수 비공개 | 공개 가격으로 같은 방식(log 회귀 + 잔차 σ 밴드)을 재현 → **값이 일치하지 않음** |
| 고래 CVD 2021-01-01~ 전체 | 원본 aggTrades가 수년치 수십 GB | **최근 400일**만 수집(캐시 누적). `--whale-days`로 확장 가능 |
| 달러인덱스 DXY 원지수 | Yahoo(`DX-Y.NYB`) 429 · WSJ 401(DataDome) · Nasdaq 심볼 없음 · Stooq `dx.f` JS 챌린지 | **CNBC 차트 API `.DXY`**(ICE 달러인덱스, 뉴욕 거래소 고시) |
| 금 현물 XAU/USD | Stooq `xauusd`/`gc.f` JS 챌린지 | **CNBC 차트 API `XAU=`**(Gold / US Dollar Spot). COMEX 선물(`@GC.1`)은 콘탱고 때문에 값이 조금 다름 |
| Bitstamp 티커(실시간) | `api/v2/ticker` 는 CORS 헤더 없음 → 브라우저 직접 호출 불가 | 일봉 이력은 `api/v2/ohlc`(CORS 허용)로 `update_data.py` 가 수집, 실시간 현재가는 OKX/Kraken/Coinbase 사용 |
| TradingView 레이아웃 `dW69uYea` | 공유 링크가 아니라 로그인해야 열리는 개인 레이아웃 | 로그인 세션에서 화면·오브젝트 트리로 지표 구성을 확인해 재현(사용자가 그린 수평선 2개는 제외) |
| CNBC 차트 API 해상도 | 6M=최근 3년 일별, 10Y=주별, ALL=분기로 고정 | 세 구간을 이어 붙임(카드 note에 구간별 일별/주별/분기 명시). 값은 보간·스무딩 없이 원고시치 |

**온체인 MVRV 계열 소스**: MVRV·MVRV Z·실현가격·NUPL은 **CoinMetrics Community API**(키 불필요,
2010-07-18~전일 일별, 20초당 6,000회)를 주 소스로 씁니다. BGeometrics는 이 4개 지표의 **폴백**으로만
쓰이고(CoinMetrics 호출 실패 또는 BGeometrics 최신 날짜가 더 앞설 때), 평소에는 공급·HODL·UTXO
5개 엔드포인트만 부릅니다. Z-Score의 σ는 2010-07-18부터 전체 이력 모집단 표준편차(누적)이며,
차트 표시는 2010년 극단값(MVRV 146·Z 32)이 '전체'를 눌러서 2015-01-01 이후만 그립니다.
데이터 라이선스는 CC BY-NC 4.0(비상업적)입니다.

**BGeometrics 무료 플랜 제약**: 시간당 10회, 하루 15회, 최근 4년 데이터만 제공합니다.
현재는 공급·HODL·UTXO 5개만 부르므로 하루 한도의 1/3만 씁니다. 스크립트는 **캐시를 우선 사용**하고
한도에 걸리면 만료 캐시로 버팁니다. 그 사이 새로 받지 못한 지표는 카드에 `미연동`으로 표시되고
다음 실행에서 자동 재시도됩니다. (한도 초과 시 응답 헤더 `X-RateLimit-Reset-Hour` 로 초기화 시각을 알려줍니다.)

**김치프리미엄 환율**: 과거 일봉은 ECB 기준 고시환율(Frankfurter)이라 주말·공휴일 값이 없습니다.
카드의 실시간 값은 빗썸 BTC/KRW를 (바이낸스 BTC/USDT × 실시간 USD/KRW)과 비교해 계산하며,
빗썸 USDT 원화가격 기준 프리미엄도 함께 표시합니다. 실시간 환율 API가 모두 실패하면 `data.json`의 ECB 환율로 계산하고 연동 실패를 표시합니다.

**해시리본**: blockchain.info가 제공하는 최근 5년 해시레이트만 씁니다(전체 기간은 유료).

---

## 6. 자동 갱신

### cron (서버·NAS·라즈베리파이)
```cron
10 7 * * * cd /path/btc-cycle-dashboard && /usr/bin/python3 update_data.py >> update.log 2>&1
```
`data.js`가 갱신되면 브라우저 새로고침만으로 최신 값이 보입니다.

### Pickle 예약 작업(scheduled action)
매일 아침 `update_data.py --skip-heavy` 를 돌리고 결과 요약을 받는 형태로 연결할 수 있습니다.
(고래 CVD는 하루치만 추가되므로 `--whale-days 400` 으로 두면 1~2초 추가)

### Vercel
```bash
npm i -g vercel
cd btc-cycle-dashboard
vercel --prod          # 정적 사이트로 배포 (index.html + data.js)
```
데이터 갱신은 위 cron이 만든 `data.js`를 다시 배포하거나, GitHub Actions에서
`python3 update_data.py && git commit -am "data: $(date)" && git push` 로 처리하면 됩니다.

### GitHub Pages
`index.html`·`data.js`를 저장소 루트(또는 `docs/`)에 두고 Settings → Pages에서 지정.

---

## 7. 검증

```bash
CHROME_PATH=/usr/bin/google-chrome python3 verify.py   # Chrome 경로는 자동 탐색도 시도
python3 verify_live.py                                 # 15초 실시간 갱신·계산식 검산
python3 verify_hl.py                                   # 차트 최고·최저 캘아웃
python3 verify_summary.py                              # 상단 '전체 지표 언제 보나' 모아보기
```
- 로컬 HTTP 서버로 `index.html`을 띄우고 헤드리스 Chrome으로 열어
- 콘솔 에러/페이지 예외를 수집하고
- 캔버스 33개에 실제 픽셀이 그려졌는지 검사한 뒤
- 스크린샷을 `screenshots/` 에 저장합니다.

**2026-12-04 (카드별 개별 기간 추가 후, `verify.py`)**

```
카드 26개 · 캔버스 34개 모두 렌더 · TradingView 위젯 5개 iframe 로드 · 자사 콘솔 에러 0
통합 컨트롤 2줄: [기간별 · 나머지 25개 카드 일괄] 9종 / [봉 단위 · BTC 대표] 7종 + 로그축
대표 카드 안 봉 단위 버튼 0개(상단으로 이동) · 카드별 기간 바 24개 × 9종 (대표·표 카드 제외)
카드 번호 화면 순서 #1~#26 일치(PC·모바일)
가이드 블록 26/26, 고점·저점 2열 박스·현재 영역 칩 26개 모두 표시
봉 단위 7종 → interval 1·15·60·240·D·W·M (캔들 120·96·120·120·180·104·60개)
기간별 조회 9종 × 카드 26 = 234셀 전부 정상 · 빈 캔버스 0
카드별 개별 기간: #8 MVRV 1달 → 그 카드 캔버스만 변경(다른 카드 0개 변경) · 캡션 '기간별 조회 · 1달 · 개별'
  #5 S&P500 3년 → 그 위젯만 W(나머지 D·M 유지) · 1일 → 5분 · #2 미10년물 5년 → W(달러·금 유지)
  글로벌 6달 → 카드 26 전부 6M·'개별' 표시 0·위젯 5개 모두 D · 김치프리미엄만 1일 → 15분봉 97점
합성 시세 +8% → 현재가 연동 카드 13개 배지 전부 변경
라이트 테마 위젯 5/5 재생성 · 모바일 390px 가로 넘침 0 · 컨트롤 2줄 가로 스크롤 · 가이드 2열(145px×2)
  모바일 카드별 기간 바 24개 × 9버튼, 바 안 가로 스크롤(316px 표시 / 394px 내용)
TradingView 위젯 iframe 내부 경고 12건(자사 코드 아님, Permissions-Policy unload) 외 에러 0
```

**상단 '📋 전체 지표 언제 보나 · 현재 위치 모아보기' 검증 (`verify_summary.py`, 2026-12-04)**

```
모아보기 행 26/26 (#1~#26 순서·카드 제목 일치) · 카드 안 가이드 박스 26/26 그대로 유지
상태 칩: 전체 26 · 🟢 저점·매수권 12 · 🟡 중립권 11 · 🔴 고점·과열권 0 · ⚪ 복합 3 (칩 숫자 = 실제 행 수)
필터 🟢/🟡/🔴/⚪ → 표시 행 12 / 11 / 0 / 3 (각 상태만 표시, 0건이면 '없습니다' 안내)
접기/펼치기(aria-expanded 동기화) · 행 클릭 → 대상 카드로 이동(카드 top 95px = sticky 컨트롤 85px 아래) + 주황 강조
합성 시세 $250,000 주입 → MVRV '🟢 저점권' → '🔴 고점권' (모아보기·카드 동일) · 칩 12/11/0 → 3/10/10 로 실시간 재집계
PC 1500px · 1280px 가로 넘침 0 / 모아보기 내부 넘침 0 · 모바일 390px 기본 접힘 → 펼치면 26행 · 가로 넘침 0
라이트·다크 렌더 정상 · 모바일 행 탭 이동 OK · 자사 콘솔 에러 0 (TradingView iframe 경고만)
배포 후(https://apthink-cyber.github.io/btc-cycle-dashboard/) 같은 점검 재실행: 행 26 · 필터 12/11/0/3 · 행 클릭 이동 OK · 모바일 26행
```

**실시간 갱신 검증 (`verify_live.py`, 2026-12-02)**

```
LIVE · 13:24:33 | Bitstamp · 업비트 · 실시간      (첫 tick 성공, 카드 26 · KPI 12)
Bitstamp WebSocket 연결 · 체결 수신 · 배지 '실시간' 표시 확인
체결 스트림 15초 관측 동안 계속 수신 / 15초 REST 폴링 간격 실측 14.6·15.0·15.0초
김치프리미엄·200주선·실현가격·고점 대비 계산식 대조 일치 (합성 시세 70,000달러 검산)
백그라운드 동안 호출 0회 → 복귀 즉시 스트림 재연결 + 1회 갱신
API·스트림 차단 시 '캐시 · 13:24:08' 표시 + 값 유지, 차단 해제 후 자동 복귀
CORS 에러 0건 · 콘솔/페이지 에러 0건
```

**최고·최저 캘아웃 검증 (`verify_hl.py`, 2026-12-02)**

```
캔버스 35/35 에 $hl·$hlInfo 계산 완료
카드 24개 × 12구간 = 288셀 전부 정상 (라벨 영역 밖 0 · 고점/저점 겹침 0 · NaN/Infinity 0)
합성 시세 BTC $200,000 → 레인보우 캘아웃 현재값·신고가 라벨 즉시 반영
모바일 390px 라벨 전부 차트 영역 안 · 콘솔 에러 0
```

| 파일 | 내용 |
|---|---|
| `screenshots/01_top.png` | 상단 KPI + 1순위 매크로 3열(미국 10년물·DXY·금) |
| `screenshots/03_kimchi.png` | 김치프리미엄 |
| `screenshots/04_halfyear.png` | 6개월봉 캔들 |
| `screenshots/05_cycles.png` | 사이클 Bottom→Top 표 |
| `screenshots/06_rainbow.png` | New Rainbow 밴드 |
| `screenshots/07_valuations.png` | 2026~ 밸류에이션 밴드 |
| `screenshots/08_mvrv.png` / `09_realized.png` / `10_hodl.png` | 온체인 지표 |
| `screenshots/11_etf.png` / `12_whale.png` | ETF 순유입 · 고래 CVD |
| `screenshots/13_hashribbons.png` | 해시리본 |
| `screenshots/14_macro.png` | 미국 매크로 4종 |
| `screenshots/16_us10y.png` / `17_dxy.png` / `18_gold.png` | 미국 10년물 금리 · 달러인덱스 · 금(XAU/USD) |
| `screenshots/15_light_top.png` | 라이트 테마 |
| `screenshots/40_live_top.png` / `41_live_badge.png` | 실시간 상태 배지 + 실시간 KPI |
| `screenshots/42_live_kimchi.png` / `43_live_ma200.png` / `44_live_realized.png` | LIVE 칩이 붙은 실시간 갱신 카드 |
| `screenshots/46_live_offline_badge.png` | API 차단 시 `캐시` 표시 |
| `screenshots/28_tv_1m.png` / `29_tv_15m.png` / `30_tv_1h.png` / `31_tv_4h.png` | 대표 차트 봉 단위(1분·15분·1시간·4시간) |
| `screenshots/32_tv_1w.png` / `33_tv_1d.png` | 대표 차트 주봉(BMSB 포함) · 1일 |
| `screenshots/20_kimchi_1d.png` / `21_halfyear_1d.png` | `1일` 구간(일봉·6개월봉) |
| `screenshots/24_etf_1d.png` / `25_whale_1d.png` / `26_rsi_1d.png` / `27_val_1d.png` | `1일` 구간(막대·월봉·밴드) |
| `screenshots/60_hl_halfyear.png` / `61_hl_rainbow.png` | 최고·최저 캘아웃 (캔들·밴드) |
| `screenshots/62_hl_mvrv.png` / `63_hl_etf.png` / `64_hl_whale.png` | 최고·최저 캘아웃 (온체인·막대·누적 패널) |
| `screenshots/65_hl_macro.png` / `68_hl_gold.png` / `70_hl_us10y.png` | 최고·최저 캘아웃 (매크로 4종·금·10년물) |
| `screenshots/71_hl_light_rainbow.png` | 라이트 테마 캘아웃 |
| `screenshots/72~75_hl_mobile_*.png` | 모바일 390px 캘아웃 |

기간 필터(1일·1달·6개월·1년·3년·5년·전체)를 기간 버튼이 있는 카드 23개 × 7구간 = 161셀 전부 눌러 본 결과 콘솔 에러 0건, 빈 캔버스 0건이었습니다.
`1일`은 일봉 카드에서 최근 2개 포인트, 주봉·월봉 카드는 최소 3개 봉을 보장합니다(예: 6개월봉 카드는 3개 봉).
보유 데이터가 선택 기간보다 짧은 카드(OKX 2년·BGeometrics 4년·고래 CVD 400일 등)는 `5년`을 눌러도 보유 전체 구간이 표시됩니다.

---

## 8. 문제 해결

| 증상 | 원인 | 대응 |
|---|---|---|
| 특정 온체인 카드가 `미연동` | CoinMetrics·BGeometrics 동시 실패(네트워크·한도) | `cache/cm_btc_mvrv.json`·`cache/bgeo_*.json` 만료 캐시로 자동 대체 → 재실행 |
| `binance klines YYYY-MM 404` | 이번 달 월간 아카이브가 아직 없음 | 정상. 최근 일별 파일로 자동 보충 |
| 김치프리미엄 선이 끊김 | ECB 환율 주말 결측 | 정상 |
| 차트가 안 보임 | `data.js` 없음 (스크립트 미실행) | `python3 update_data.py` 실행 |
| 값이 갱신되지 않음 | 브라우저 캐시 | `데이터 다시 읽기` 버튼 |
| 고래 CVD가 며칠 비어 있음 | 해당일 원본 파일 미공개/일시 오류 | 다음 실행에서 재시도 |

---

## 9. data.json 구조

```jsonc
{
  "meta": { "generated_at_kst": "...", "price": 59923.1, "price_asof": "2026-11-27",
            "fx_usdkrw": 1334.9, "fx_asof": "2026-11-27", "fx_source": "Frankfurter (ECB 기준환율)" },
  "kpi": [ { "label": "BTC 현재가", "value": "81,363,000원", "tone": "neutral" } ],
  "indicators": [
    {
      "id": 1, "key": "kimchi", "title": "BTC 김치프리미엄",
      "status": "direct",              // direct | proxy | partial | missing
      "source": "...", "as_of": "...",
      "badge": { "label": "...", "value": 1.61, "unit": "%", "hint": "..." },
      "num": 17,                       // 화면 순서(#1~#26)
      "guide": { "use": "언제 보나", "hot": "고점 기준", "cold": "저점 기준",
                 "zone": { "hot": 5, "cold": 0, "dir": "lowhot" } },
      "stats": [ { "label": "...", "value": "..." } ],
      "chart": { "line": [ { "name": "...", "data": [[epoch_ms, value], ...] } ] },
      "note": "..."
    }
  ],
  "sources": [ { "name": "...", "url": "...", "role": "...", "status": "사용" } ]
}
```

---

## 10. 주의

- 이 대시보드는 **정보 정리 도구**이며 투자 권유가 아닙니다.
- 지표 정의가 원 사이트와 100% 같지 않을 수 있습니다(4·5·10·12·16·21번). 각 카드의 `note`를 함께 보세요.
- BGeometrics·Farside 등 원 제공자의 이용약관을 따르며, 개인적 용도로만 사용하세요.
