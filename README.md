# BTC 사이클 대시보드

`https://cryptodan.vercel.app` (Crypto Dan · 암호화폐 사이클 분석 Dashboard Beta)의 22개 지표에
**미국 10년물 국채금리 · 달러인덱스(DXY) · 금(XAU/USD)** 3개 매크로 지표를 더한 25개 지표를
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
| `data.json` | 계산 결과 원본 (지표 25개 + KPI + 출처) |
| `data.js` | 같은 내용을 `window.DASHBOARD_DATA` 로 감싼 파일 — `file://` 로 열어도 차트가 뜨게 함 |
| `verify.py` | 헤드리스 브라우저로 렌더링·콘솔 에러·차트 픽셀을 확인하고 스크린샷을 저장 |
| `verify_live.py` | 실시간 갱신 계층 검증 (15초 주기 실측, CORS, 백그라운드 절전, API 차단 폴백, 계산식 검산) |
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
- **25개 지표 카드**: 최신 값 배지, 보조 통계, 인터랙티브 차트, 기간 필터(1일·1달·6개월·1년·3년·5년·전체), 로그축 토글
- **카드 배치 4개 섹션**: ① 1순위 매크로·선행 유동성(#23 10년물·#24 DXY·#25 금 3열 + #22 미국 매크로 전체폭) → ② 2순위 실시간 수급·바닥 확인 온체인(#20·#15·#13·#14·#18·#17·#16·#21) → ③ 3순위 추세·채굴자·심리(#8·#9·#4·#1·#7) → ④ 4순위 장기 사이클 배경(#11·#3·#5·#2·#6·#19·#10·#12). 카드 번호는 지표 ID 그대로이며, 행이 비지 않게 `#22`·`#6`·`#7`·`#12` 는 전체폭(`wide`)으로 둡니다.
- **정확도 배지**: `직접 계산` / `근사·대체` / `부분 수집` / `미연동` — 카드마다 출처와 기준일 표시
- **실시간 시세 갱신(15초)**: 헤더 상태 배지 `LIVE · HH:MM:SS`, 현물가 연동 KPI·카드 배지가 자동 갱신 (아래 3-1)
- **다크/라이트 테마** 토글 (설정은 브라우저에 저장)
- 반응형: 데스크톱 2열, 모바일 1열

### 3-1. 실시간 갱신 (브라우저에서 직접 호출, 서버 없음)

| 용도 | 1순위 | 폴백 | 브라우저 CORS |
|---|---|---|---|
| BTC/USD(USDT) | OKX `GET /api/v5/market/ticker?instId=BTC-USDT` | Kraken `Ticker?pair=XBTUSD` → Coinbase `/v2/prices/BTC-USD/spot` | 3곳 모두 통과(2026-11-29 실측) |
| BTC/KRW | Upbit `GET /v1/ticker?markets=KRW-BTC` | USD×은행환율 환산 | 통과 |
| USD/KRW(시장) | Upbit `KRW-USDT` | — | 통과 |
| 공포·탐욕 | alternative.me `fng/?limit=1` | `data.json` 값 유지 | 통과 |

- **15초 주기**로 갱신하고, 탭이 백그라운드면 폴링을 멈추며 복귀하면 즉시 한 번 갱신한 뒤 주기를 다시 겁니다(`visibilitychange` + `focus`).
- **김치프리미엄 기준은 하나로 고정**: `업비트 KRW-BTC ÷ (BTC/USD × USD/KRW은행환율) − 1`. 환율은 `data.json meta.fx_usdkrw`(Frankfurter=ECB 고시, 카드에 기준일 표시)를 고정 사용해 과거 시계열과 같은 기준을 유지하고, 업비트 USDT 시장환율 기준 프리미엄을 보조 통계로 함께 표시합니다.
- **실시간으로 다시 계산되는 값**: BTC 원화·달러가, 24시간 변동률, 김치프리미엄, 25/200주선 괴리율(마지막 봉 종가를 실시간가로 치환), 월봉 볼린저 상단 대비, 사이클 고점 대비, 실현가격 대비, 회귀 적정가(뉴 레인보우·밸류에이션) 대비, 월간 RSI(이번 달 종가를 실시간가로 치환해 Wilder 재계산), 공포·탐욕.
- 값이 갱신된 카드에는 제목 옆 `LIVE` 칩이 붙고, 칩에 마우스를 올리면 계산 기준(예: `200주선 $67,881`)과 소스·시각이 나옵니다. 온체인·ETF·매크로처럼 일별로만 갱신되는 지표는 `data.json` 값을 그대로 씁니다.
- API가 모두 실패하면 값은 지우지 않고 마지막 성공값을 유지한 채 배지가 `캐시 · HH:MM:SS`(성공 이력 없으면 `오프라인 · data.json 값`)로 바뀝니다.

---

## 4. 25개 지표 구현 현황

| # | 지표 | 구현 | 데이터 소스 | 구분 |
|---|---|---|---|---|
| 1 | 김치프리미엄 | 업비트 BTC/KRW ÷ (OKX BTC/USDT × USD/KRW) − 1 | Upbit API · OKX API · Frankfurter(ECB) | 직접 계산 |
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
| 13 | MVRV | 시총÷실현시총 | BGeometrics 무료(최근 4년) | 직접(공개 온체인) |
| 14 | MVRV Z-Score | 원천 값 그대로 | BGeometrics | 직접 |
| 15 | 실현가격 | 실현가격 + 시장가 비교 | BGeometrics + Binance | 직접 |
| 16 | 손실 주소 | **손실 UTXO 비율(%)로 대체** | BGeometrics `utxos-in-loss-pct` | **대체** |
| 17 | 공급 대비 이익/손실 % | 이익 공급 BTC ÷ (이익+손실 공급) | BGeometrics `supply-profit`·`supply-loss` | 직접 계산 |
| 18 | NUPL | 원천 값 + 구간 라벨 | BGeometrics | 직접 |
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
| Binance 현물 REST API (`api.binance.com`) | **HTTP 451(지역 차단)** | OKX 공개 API(김치프리미엄·최근 시세), Binance Data Vision 공개 아카이브(캔들·aggTrades) |
| FRED (`fred.stlouisfed.org`) | 접속 차단(HTTP/2 오류·타임아웃) | CPI → BLS 공개 API, 기준금리 → NY Fed EFFR API, S&P500 → Nasdaq |
| Yahoo Finance ^GSPC | HTTP 429(과다 요청) | Nasdaq SPY 일별 종가 → **S&P500 지수가 아닌 SPY ETF 가격**(지수의 약 1/10 수준). 카드에 명시 |
| CoinMetrics Community API | HTTP 403 | BGeometrics 무료 플랜 |
| CoinGecko | 키 요구(401) | 미사용(가격은 Binance Data Vision/OKX/Kraken 사용) |
| CryptoCompare | 키 요구(401) | 미사용 |
| "주소(Addresses) in Loss" | 무료 공개 소스 없음 | BGeometrics **손실 UTXO 비율**로 대체(방향 동일, 절대 수준 다름) |
| New Rainbow / 밸류에이션 밴드 | Crypto Dan 고유 피팅 상수 비공개 | 공개 가격으로 같은 방식(log 회귀 + 잔차 σ 밴드)을 재현 → **값이 일치하지 않음** |
| 고래 CVD 2021-01-01~ 전체 | 원본 aggTrades가 수년치 수십 GB | **최근 400일**만 수집(캐시 누적). `--whale-days`로 확장 가능 |
| 달러인덱스 DXY 원지수 | Yahoo(`DX-Y.NYB`) 429 · WSJ 401(DataDome) · Nasdaq 심볼 없음 · Stooq `dx.f` JS 챌린지 | **CNBC 차트 API `.DXY`**(ICE 달러인덱스, 뉴욕 거래소 고시) |
| 금 현물 XAU/USD | Stooq `xauusd`/`gc.f` JS 챌린지 | **CNBC 차트 API `XAU=`**(Gold / US Dollar Spot). COMEX 선물(`@GC.1`)은 콘탱고 때문에 값이 조금 다름 |
| CNBC 차트 API 해상도 | 6M=최근 3년 일별, 10Y=주별, ALL=분기로 고정 | 세 구간을 이어 붙임(카드 note에 구간별 일별/주별/분기 명시). 값은 보간·스무딩 없이 원고시치 |

**BGeometrics 무료 플랜 제약**: 시간당 10회, 하루 15회, 최근 4년 데이터만 제공합니다.
7개 엔드포인트를 한 번에 부르면 시간당 한도를 거의 다 쓰므로, 스크립트는 **캐시를 우선 사용**하고
한도에 걸리면 만료 캐시로 버팁니다. 그 사이 새로 받지 못한 지표는 카드에 `미연동`으로 표시되고
다음 실행에서 자동 재시도됩니다. (한도 초과 시 응답 헤더 `X-RateLimit-Reset-Hour` 로 초기화 시각을 알려줍니다.)

**김치프리미엄 환율**: ECB 기준 고시환율(Frankfurter)이라 주말·공휴일 값이 없습니다.
카드의 실시간 값은 업비트 KRW-BTC를 (OKX BTC/USDT × 최근 환율)과 비교해 계산하며,
업비트 USDT 원화가격 기준 프리미엄도 함께 표시합니다.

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
```
- 로컬 HTTP 서버로 `index.html`을 띄우고 헤드리스 Chrome으로 열어
- 콘솔 에러/페이지 예외를 수집하고
- 캔버스 33개에 실제 픽셀이 그려졌는지 검사한 뒤
- 스크린샷을 `screenshots/` 에 저장합니다.

**2026-11-29 12:50 KST 실행 결과 (`verify.py`)**

```
카드 25개 · 캔버스 33개 모두 렌더링 · 콘솔 에러 0
콘솔 로그 29건 / 에러 0건
기간 버튼 셀 161개 중 실패 0개 (카드 23개 × 7구간)
지표 상태: 직접 계산 21 · 근사/대체 3 · 부분 수집 1 · 미연동 0
```

**실시간 갱신 검증 (`verify_live.py`, 같은 날짜)**

```
LIVE · 12:45:17 | OKX · 업비트 · 15초      (첫 tick 성공, 카드 25 · KPI 12)
자동 갱신 간격 실측 14.5초 / 15.0초
김치프리미엄·200주선·실현가격·고점 대비 계산식 대조 일치 (합성 시세 70,000달러 검산)
백그라운드 20초간 호출 0회 → 복귀 즉시 1회 갱신
API 전면 차단 시 '캐시 · 12:48:35' 표시 + 값 유지, 차단 해제 후 자동 복귀
CORS 에러 0건 · 콘솔/페이지 에러 0건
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
| `screenshots/20_kimchi_1d.png` / `21_halfyear_1d.png` | `1일` 구간(일봉·6개월봉) |
| `screenshots/24_etf_1d.png` / `25_whale_1d.png` / `26_rsi_1d.png` / `27_val_1d.png` | `1일` 구간(막대·월봉·밴드) |

기간 필터(1일·1달·6개월·1년·3년·5년·전체)를 기간 버튼이 있는 카드 23개 × 7구간 = 161셀 전부 눌러 본 결과 콘솔 에러 0건, 빈 캔버스 0건이었습니다.
`1일`은 일봉 카드에서 최근 2개 포인트, 주봉·월봉 카드는 최소 3개 봉을 보장합니다(예: 6개월봉 카드는 3개 봉).
보유 데이터가 선택 기간보다 짧은 카드(OKX 2년·BGeometrics 4년·고래 CVD 400일 등)는 `5년`을 눌러도 보유 전체 구간이 표시됩니다.

---

## 8. 문제 해결

| 증상 | 원인 | 대응 |
|---|---|---|
| 특정 온체인 카드가 `미연동` | BGeometrics 시간당 10회 · 하루 15회 한도 | 1시간 뒤 재실행 (`cache/bgeo_*.json` 있으면 만료 캐시로 자동 대체) |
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
