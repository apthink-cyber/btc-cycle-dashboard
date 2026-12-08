#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""김치프리미엄 기준(빗썸 ↔ 바이낸스 + 실시간 환율) 검증

확인 항목
 1) 콘솔 에러 0 / CORS·요청 실패 0 (TradingView 위젯의 Permissions policy 안내는 제외)
 2) 실시간 상태(LIVE.state)에 빗썸 BTC·바이낸스 BTC·USD/KRW 가 모두 채워짐
 3) 카드 라벨이 빗썸·바이낸스 기준이고 화면에 '업비트' 라벨이 남아 있지 않음
 4) 김프 = 빗썸 ÷ (바이낸스 × 환율) − 1 이 배지·KPI 값과 일치
 5) 파이썬이 직접 호출한 같은 API 값과 상태 값이 일치(호출 시각 차이 허용)
 6) 1일 곡선이 빗썸·바이낸스 봉으로 그려지고 마지막 점이 실시간 값
 7) 김프 카드 스크린샷 저장

사용법
    python3 verify_kimp.py                       # 라이브(GitHub Pages) 검증
    python3 verify_kimp.py --local               # 로컬 파일을 임시 서버로 띄워 검증
    python3 verify_kimp.py --url <주소> --shot <파일경로>
"""
import argparse, json, os, socketserver, threading, time, urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
LIVE_URL = "https://apthink-cyber.github.io/btc-cycle-dashboard/"
CHROME = os.environ.get("CHROME_PATH") or "/workspace/.cache/btcdash-chrome/chrome-headless-shell-linux64/chrome-headless-shell"
for p in ["/workspace/.cache/btcdash-chrome/sysroot/usr/lib/x86_64-linux-gnu",
          "/workspace/.cache/btcdash-chrome/sysroot/lib/x86_64-linux-gnu"]:
    if Path(p).exists():
        os.environ["LD_LIBRARY_PATH"] = p + ":" + os.environ.get("LD_LIBRARY_PATH", "")

fails = []
def check(name, ok, detail=""):
    print(("  OK   " if ok else "  FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not ok:
        fails.append(f"{name} {detail}")

def getjson(url):
    r = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return json.load(urllib.request.urlopen(r, timeout=25))

def serve_local(port):
    import http.server
    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(ROOT), **kw)
        def log_message(self, *a):
            pass
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", port), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd

STATE_JS = """()=>{
  const s = window.BTCDASH_LIVE.state || {};
  const g = id => (document.getElementById(id)||{}).textContent || "";
  const stats = [...document.querySelectorAll('#card-kimchi .stats [data-stat]')].map(d=>({
     label:(d.childNodes[0] && d.childNodes[0].textContent || "").trim(),
     value:(d.querySelector('b.sv')||{}).textContent||"",
     sub:(d.querySelector('span.ss')||{}).textContent||""}));
  const kpi = [...document.querySelectorAll('#kpis .kpi')]
     .map(k=>({label:(k.querySelector('.lbl')||{}).textContent||"", value:(k.querySelector('.val')||{}).textContent||"",
               sub:(k.querySelector('.sml')||{}).textContent||""}))
     .find(k=>k.label.indexOf('김치')>=0) || null;
  return {usd:s.usd, btc:s.btc, bnb:s.bnb, fx:s.fx, fxSrc:s.fxSrc, fxAt:s.fxAt,
          usdt:s.usdt, btcOK:s.btcOK, bnbOK:s.bnbOK, kst:s.kst, src:s.src, krwSrc:s.krwSrc,
          ok:window.BTCDASH_LIVE.ok, fail:window.BTCDASH_LIVE.fail, lastError:window.BTCDASH_LIVE.lastError,
          badge:g('b2-kimchi'), hint:g('b3-kimchi'), b1:g('b1-kimchi'), stats:stats, kpi:kpi, foot:(document.querySelector('#card-kimchi .foot')||{}).textContent||"",
          upbitHits: (document.body.innerText.match(/업비트/g)||[]).length,
          labelHasUpbit: [...document.querySelectorAll('#card-kimchi .stats [data-stat], #kpis .kpi .lbl, #card-kimchi .ctitle, #card-kimchi .badge')]
                          .some(e=>(e.textContent||'').indexOf('업비트')>=0)};
}"""

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=LIVE_URL)
    ap.add_argument("--local", action="store_true")
    ap.add_argument("--shot", default="/workspace/downloads/btc_kimp_bithumb_binance_1208.png")
    a = ap.parse_args()
    url = a.url
    httpd = None
    if a.local:
        httpd = serve_local(8819)
        url = "http://127.0.0.1:8819/index.html"
    print(f"[검증] {url}")

    # 파이썬이 직접 호출한 기준값 (브라우저 값과 독립 비교)
    ref = {}
    try:
        b = getjson("https://api.bithumb.com/public/ticker/BTC_KRW")
        ref["btc"] = float(b["data"]["closing_price"])
        u = getjson("https://api.bithumb.com/public/ticker/USDT_KRW")
        ref["usdt"] = float(u["data"]["closing_price"])
    except Exception as e:
        print("  ! 빗썸 참조값 실패:", e)
    try:
        n = getjson("https://data-api.binance.vision/api/v3/ticker/24hr?symbol=BTCUSDT")
        ref["bnb"] = float(n["lastPrice"])
    except Exception as e:
        print("  ! 바이낸스 참조값 실패:", e)
    try:
        f = getjson("https://open.er-api.com/v6/latest/USD")
        ref["fx"] = float(f["rates"]["KRW"])
    except Exception as e:
        print("  ! 환율 참조값 실패:", e)
    print("  참조값:", json.dumps(ref, ensure_ascii=False))

    errs, reqfail = [], []
    with sync_playwright() as p:
        br = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        pg = br.new_page(viewport={"width": 1280, "height": 1000})
        pg.on("pageerror", lambda e: errs.append(("pageerror", str(e))))
        pg.on("console", lambda m: errs.append(("console", m.text))
              if m.type == "error" and "Permissions policy" not in m.text else None)
        pg.on("requestfailed", lambda r: reqfail.append((r.url, str(r.failure)))
              if not any(h in r.url for h in ("tradingview.com", "telemetry")) else None)
        pg.goto(url, wait_until="load", timeout=90000)
        pg.wait_for_timeout(10000)
        st = pg.evaluate(STATE_JS)
        print("\n[1] 실시간 상태")
        print("   ", json.dumps({k: st[k] for k in ("btc", "bnb", "fx", "fxSrc", "usdt", "kst", "src", "krwSrc")}, ensure_ascii=False))
        check("빗썸 BTC 수신", st["btc"] is not None and st["btcOK"] is True, str(st["btc"]))
        check("바이낸스 BTC 수신", st["bnb"] is not None and st["bnbOK"] is True, str(st["bnb"]))
        check("실시간 USD/KRW 수신", bool(st["fx"]), str(st["fx"]))
        check("실시간 폴링 성공", st["ok"] >= 1 and st["fail"] == 0, f"ok={st['ok']} fail={st['fail']} {st['lastError']}")

        print("\n[2] 카드 표시")
        print("   배지:", st["b1"], st["badge"], "|", st["hint"])
        for s_ in st["stats"]:
            print("   -", s_["label"], s_["value"], s_["sub"])
        print("   KPI:", st["kpi"])
        labels = [s_["label"] for s_ in st["stats"]]
        check("스탯 라벨 = 빗썸 BTC", labels.count("빗썸 BTC") == 1, str(labels))
        check("스탯 라벨 = 바이낸스 BTC", labels.count("바이낸스 BTC") == 1, str(labels))
        check("스탯 라벨 = USD/KRW(기준 환율)", any("USD/KRW" in x for x in labels), str(labels))
        check("라벨·배지·KPI에 '업비트' 없음", st["labelHasUpbit"] is False)
        check("'업비트' 언급은 과거 구간 설명 1곳뿐", st["upbitHits"] <= 1, str(st["upbitHits"]))
        check("출처에 빗썸·바이낸스", "빗썸" in st["foot"] and "바이낸스" in st["foot"], st["foot"][:80])

        print("\n[3] 계산 검산")
        calc = (st["btc"] / (st["bnb"] * st["fx"]) - 1) * 100
        shown = float(str(st["badge"]).replace("%", "").replace("+", ""))
        kpi_v = float(st["kpi"]["value"].replace("%", "").replace("+", "")) if st["kpi"] else None
        print(f"   직접계산 {calc:.4f}% | 배지 {shown}% | KPI {kpi_v}%")
        check("배지 = 빗썸÷(바이낸스×환율)", abs(shown - calc) < 0.02, f"{shown} vs {calc:.3f}")
        check("KPI = 배지", kpi_v is not None and abs(kpi_v - shown) < 0.02, str(kpi_v))
        if "btc" in ref and "bnb" in ref and "fx" in ref:
            ref_prem = (ref["btc"] / (ref["bnb"] * ref["fx"]) - 1) * 100
            print(f"   파이썬 독립 계산 {ref_prem:.4f}%")
            check("브라우저 값 ≈ 독립 계산(±0.15%p)", abs(calc - ref_prem) < 0.15, f"{calc:.3f} vs {ref_prem:.3f}")
            check("빗썸 BTC 일치(±0.5%)", abs(st["btc"] / ref["btc"] - 1) < 0.005, f"{st['btc']} vs {ref['btc']}")
            check("바이낸스 BTC 일치(±0.5%)", abs(st["bnb"] / ref["bnb"] - 1) < 0.005, f"{st['bnb']} vs {ref['bnb']}")
            check("환율 일치(±0.5%)", abs(st["fx"] / ref["fx"] - 1) < 0.005, f"{st['fx']} vs {ref['fx']}")

        print("\n[4] 1일 곡선(빗썸·바이낸스 봉)")
        pg.evaluate("()=>window.BTCDASH_SETGLOBALPERIOD('1d')")
        pg.wait_for_timeout(9000)
        dense = pg.evaluate("()=>window.BTCDASH_DENSE()")
        chart = pg.evaluate("""()=>{
          const cv=document.querySelector('#card-kimchi canvas');
          const inst=Object.values(Chart.instances).find(x=>x.canvas===cv);
          const ds=inst && inst.data.datasets[0].data || [];
          const st=window.BTCDASH_LIVE.state;
          return {n:ds.length, last:ds[ds.length-1]||null,
                  live:(st.btc/(st.bnb*st.fx)-1)*100, kst:st.kst};
        }""")
        print("   ", json.dumps(dense, ensure_ascii=False), "| chart:", json.dumps(chart, ensure_ascii=False)[:160])
        check("빗썸 10분봉 수신(≥48)", dense.get("kimp", 0) >= 48, str(dense.get("kimp")))
        check("김프 곡선 점 8개 이상", dense.get("kimchi", 0) >= 8, str(dense.get("kimchi")))
        check("곡선 마지막 점 = 같은 시각 실시간 값(±0.05%p)",
              bool(chart.get("last")) and abs(chart["last"][1] - chart["live"]) < 0.05,
              f"{chart.get('last')} vs {chart.get('live')}")

        print("\n[5] 콘솔·네트워크")
        print("   errors:", errs[:6], "| requestfailed:", reqfail[:6])
        check("콘솔 에러 0", len(errs) == 0, str(errs[:3]))
        check("CORS/요청 실패 0", len(reqfail) == 0, str(reqfail[:3]))

        print("\n[6] 스크린샷")
        pg.evaluate("()=>window.BTCDASH_SETGLOBALPERIOD('1Y')")
        pg.wait_for_timeout(3000)
        card = pg.locator("#card-kimchi")
        card.scroll_into_view_if_needed()
        pg.wait_for_timeout(1200)
        out = Path(a.shot); out.parent.mkdir(parents=True, exist_ok=True)
        card.screenshot(path=str(out))
        print("   저장:", out, out.stat().st_size, "bytes")
        br.close()
    if httpd:
        httpd.shutdown()

    print("\n결과:", "실패 " + str(len(fails)) if fails else "전부 통과")
    for f in fails:
        print("  -", f)
    return 1 if fails else 0

if __name__ == "__main__":
    raise SystemExit(main())
