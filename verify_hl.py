#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""최고·최저 대비 캘아웃(hlCallout) 검증 — 헤드리스 Chrome

확인 항목
 1) 26개 카드·35개 캔버스 모두 chart.$hl 설정 + chart.$hlInfo 계산 완료
 2) 23개 기간 버튼 카드 × 7구간에서 콘솔 에러 0 · NaN/Infinity/undefined 0
 3) 라벨이 chartArea 안에 들어가고 고점/저점 라벨이 서로 겹치지 않는지
 4) 기간을 바꾸면 최고·최저 지점이 실제로 바뀌는지
 5) 15초 실시간 값(합성 $200,000)이 캘아웃 현재값·%에 반영되는지
 6) 대표 카드·모바일 화면 스크린샷 저장
"""
import http.server, os, re, json, socketserver, threading
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "screenshots"
OUT.mkdir(exist_ok=True)
PORT = 8803
CHROME = os.environ.get("CHROME_PATH") or "/workspace/.cache/btcdash-chrome/chrome-headless-shell-linux64/chrome-headless-shell"
for p in ["/workspace/.cache/btcdash-chrome/sysroot/usr/lib/x86_64-linux-gnu",
          "/workspace/.cache/btcdash-chrome/sysroot/lib/x86_64-linux-gnu"]:
    if Path(p).exists():
        os.environ["LD_LIBRARY_PATH"] = p + ":" + os.environ.get("LD_LIBRARY_PATH", "")

class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw): super().__init__(*a, directory=str(ROOT), **kw)
    def log_message(self, *a): pass

socketserver.TCPServer.allow_reuse_address = True
httpd = socketserver.TCPServer(("127.0.0.1", PORT), H)
threading.Thread(target=httpd.serve_forever, daemon=True).start()

fails = []
def check(name, ok, detail=""):
    print(("  OK   " if ok else "  FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not ok: fails.append(f"{name} {detail}")

PROBE = """(key) => {
  const card=document.getElementById('card-'+key);
  const out=[];
  if(!card) return out;
  for(const c of card.querySelectorAll('canvas')){
    const ch=window.Chart.getChart(c);
    out.push({id:c.id, hasChart:!!ch, hasCfg:!!(ch&&ch.$hl), info:(ch&&ch.$hlInfo)||null,
              pts:(ch&&ch.data.datasets[ch.$hl?ch.$hl.ds:0]&&ch.data.datasets[ch.$hl?ch.$hl.ds:0].data.length)||0});
  }
  return out;
}"""

RE_REL = re.compile(r"^[+-]?[\d,]+(\.\d+)?(%|%p)?$")
BAD = re.compile(r"NaN|Infinity|undefined|null")

def inspect(rows, key, label):
    bad = []
    for r in rows:
        if not r["hasChart"]:
            bad.append(f"{r['id']}: 차트 인스턴스 없음"); continue
        if not r["hasCfg"]:
            bad.append(f"{r['id']}: $hl 없음"); continue
        info = r["info"]
        if not info:
            bad.append(f"{r['id']}: $hlInfo 없음"); continue
        if info.get("error"):
            bad.append(f"{r['id']}: {info['error']}"); continue
        if info.get("flat"):
            if not isinstance(info["current"]["v"], (int, float)):
                bad.append(f"{r['id']}: flat current 값 없음")
            continue
        for k in ("high", "low"):
            t = info[k]["text"]
            if BAD.search(t): bad.append(f"{r['id']}/{k}: {t}")
            if not RE_REL.match(str(info[k]["rel"])): bad.append(f"{r['id']}/{k}: rel={info[k]['rel']}")
            if info[k].get("drawn"):
                x, y, w, h = info[k]["rect"]
                al, at, ar, ab = info["area"]
                if x < al - 1.5 or y < at - 1.5 or x + w > ar + 1.5 or y + h > ab + 1.5:
                    bad.append(f"{r['id']}/{k}: 라벨이 영역 밖 {info[k]['rect']} area={info['area']}")
        if not info["high"].get("drawn") and not info["low"].get("drawn"):
            bad.append(f"{r['id']}: 두 라벨 다 생략됨")
        if info["high"].get("drawn") and info["low"].get("drawn"):
            (ax, ay, aw, ah), (bx, by, bw, bh) = info["high"]["rect"], info["low"]["rect"]
            if ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah:
                bad.append(f"{r['id']}: 고점/저점 라벨 겹침")
        if not (info["high"]["v"] >= info["low"]["v"]):
            bad.append(f"{r['id']}: high<low")
        if not isinstance(info["current"]["v"], (int, float)):
            bad.append(f"{r['id']}: current 값 없음")
    if bad:
        print(f"   {key}/{label}: " + " | ".join(bad[:4]))
    return bad

errors, logs = [], []
with sync_playwright() as p:
    br = p.chromium.launch(executable_path=CHROME, headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
    ctx = br.new_context(viewport={"width": 1500, "height": 1000}, device_scale_factor=1.5)
    pg = ctx.new_page()
    pg.on("console", lambda m: (logs.append(f"{m.type}: {m.text}"), errors.append(m.text) if m.type == "error" else None))
    pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    pg.goto(f"http://127.0.0.1:{PORT}/index.html", wait_until="load", timeout=90000)
    pg.wait_for_timeout(7000)

    print("\n[1] 초기 렌더")
    base = pg.evaluate("""() => ({
        cards: document.querySelectorAll('.card').length,
        canvases: document.querySelectorAll('canvas').length,
        charts: Object.keys(Chart.instances||{}).length,
        withHl: [...document.querySelectorAll('canvas')].filter(c=>{const ch=Chart.getChart(c); return !!(ch&&ch.$hl);}).length,
        withInfo: [...document.querySelectorAll('canvas')].filter(c=>{const ch=Chart.getChart(c); return !!(ch&&ch.$hlInfo&&!ch.$hlInfo.error);}).length,
        generated: window.DASHBOARD_DATA.meta.generated_at_kst,
        prices: {btc: window.BTCDASH_LIVE.state && window.BTCDASH_LIVE.state.usd}
    })""")
    print("   ", base)
    check("카드 26개", base["cards"] == 26, str(base["cards"]))
    check("모든 캔버스에 $hl 설정", base["withHl"] == base["canvases"], f"{base['withHl']}/{base['canvases']}")
    check("모든 캔버스에 $hlInfo 계산", base["withInfo"] == base["canvases"], f"{base['withInfo']}/{base['canvases']}")

    cards = pg.evaluate("""() => [...document.querySelectorAll('.card')].map(c=>({
        key:c.id.replace('card-',''),
        periods:[...c.querySelectorAll('[data-period]')].map(b=>[b.dataset.period,b.innerText.trim()]),
        canvases:[...c.querySelectorAll('canvas')].map(x=>x.id)
    }))""")
    with_p = [c for c in cards if c["periods"]]
    print(f"   기간 버튼 카드 {len(with_p)}개 · 캔버스 {sum(len(c['canvases']) for c in cards)}개")

    print("\n[2] 카드 × 기간 매트릭스")
    rows_all = []
    for c in with_p:
        for val, label in c["periods"]:
            before = len(errors)
            pg.click(f"#card-{c['key']} .controls [data-period='{val}']", timeout=5000)
            pg.wait_for_timeout(230)
            rows = pg.evaluate(PROBE, c["key"])
            bad = inspect(rows, c["key"], label)
            new_err = errors[before:]
            ok = not bad and not new_err
            rows_all.append((c["key"], label, ok, rows))
            if not ok:
                fails.append(f"{c['key']}/{label}: callout={bad[:2]} err={new_err[:1]}")
    total_cells = len(rows_all)
    ok_cells = sum(1 for r in rows_all if r[2])
    print(f"   기간 셀 {total_cells}개 중 정상 {ok_cells}개")
    check("모든 기간 셀 정상", ok_cells == total_cells, f"{ok_cells}/{total_cells}")

    print("\n[3] 기간을 바꾸면 극값 지점이 바뀌는지")
    def info_of(key, period):
        pg.click(f"#card-{key} .controls [data-period='{period}']", timeout=5000)
        pg.wait_for_timeout(260)
        return pg.evaluate(PROBE, key)
    a = info_of("rainbow", "3Y")[0]["info"]
    b = info_of("rainbow", "1M")[0]["info"]
    print("   rainbow 3년:", a and a["high"]["date"], a and a["low"]["date"],
          "| 1달:", b and b["high"]["date"], b and b["low"]["date"])
    check("기간별 최고 지점 상이(3년 vs 1달)", bool(a and b) and a["high"]["date"] != b["high"]["date"])
    c = info_of("halfyear", "ALL")[0]["info"]
    d = info_of("halfyear", "1M")[0]["info"]
    print("   halfyear 전체:", c and c["high"]["v"], c and c["high"]["date"],
          "| 1달:", d and d["high"]["v"], d and d["high"]["date"])

    print("\n[4] 실시간 값 반영 (합성 BTC $200,000)")
    pg.evaluate("""() => {
      const L=window.BTCDASH_LIVE;
      L.set({usd:200000, btc:265000000, bnb:200000, fx:(window.BTCDASH_LIVE.base()||{}).fx, btcOK:true, bnbOK:true, usdt:1420, src:'OKX', srcLabel:'OKX BTC/USDT', open24:190000, kst:'10:30:00', at:Date.now()});
    }""")
    pg.wait_for_timeout(600)
    r = pg.evaluate(PROBE, "rainbow")
    info = r[0]["info"]
    print("   rainbow current:", info and info["current"], "| high:", info and info["high"]["text"])
    check("캘아웃 현재값이 실시간가", bool(info) and abs(info["current"]["v"] - 200000) < 1e-6, str(info and info["current"]))
    check("실시간 신고가 라벨 반영", bool(info) and "200,000" in info["high"]["text"] and info["high"]["rel"] == "0.00%",
          str(info and info["high"]))
    k = pg.evaluate(PROBE, "kimchi")[0]["info"]
    print("   kimchi current:", k and k["current"], "| high:", k and k["high"]["text"])
    check("김치프리미엄 캘아웃도 실시간", bool(k) and k["current"]["live"] is True, str(k and k["current"]))
    pg.evaluate("() => window.BTCDASH_LIVE.tick(true)")
    pg.wait_for_timeout(4000)
    rr = pg.evaluate(PROBE, "rainbow")[0]["info"]
    check("실제 시세로 복구", bool(rr) and abs(rr["current"]["v"] - 200000) > 1, str(rr and rr["current"]))

    print("\n[5] 스크린샷")
    for key, period, name in [("halfyear", "1M", "60_hl_halfyear"), ("rainbow", "3Y", "61_hl_rainbow"),
                              ("mvrv", "1Y", "62_hl_mvrv"), ("etf", "6M", "63_hl_etf"),
                              ("whale", "6M", "64_hl_whale"), ("macro", None, "65_hl_macro"),
                              ("kimchi", "1M", "66_hl_kimchi"), ("nupl", "1Y", "67_hl_nupl"),
                              ("gold", "1Y", "68_hl_gold"), ("monthly_bb", "3Y", "69_hl_bb"),
                              ("us10y", "5Y", "70_hl_us10y")]:
        if period:
            try:
                pg.click(f"#card-{key} .controls [data-period='{period}']", timeout=5000)
                pg.wait_for_timeout(350)
            except Exception as e:
                print("   period skip", key, e)
        el = pg.query_selector(f"#card-{key}")
        if not el: continue
        el.scroll_into_view_if_needed(); pg.wait_for_timeout(200)
        el.screenshot(path=str(OUT / f"{name}.png"))

    # 라이트 테마
    pg.click("#btn-theme"); pg.wait_for_timeout(900)
    pg.click("#card-rainbow .controls [data-period='3Y']", timeout=5000); pg.wait_for_timeout(400)
    pg.query_selector("#card-rainbow").scroll_into_view_if_needed(); pg.wait_for_timeout(200)
    pg.query_selector("#card-rainbow").screenshot(path=str(OUT / "71_hl_light_rainbow.png"))
    pg.click("#btn-theme"); pg.wait_for_timeout(600)

    # 모바일 뷰포트
    m = ctx.new_page()
    m.set_viewport_size({"width": 390, "height": 900})
    m.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    m.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    m.goto(f"http://127.0.0.1:{PORT}/index.html", wait_until="load", timeout=90000)
    m.wait_for_timeout(6000)
    mrows = m.evaluate("""() => {
      const out={};
      for(const key of ['halfyear','rainbow','etf','macro','gold','kimchi']){
        const c=document.getElementById('card-'+key);
        out[key]=[...c.querySelectorAll('canvas')].map(cv=>{
          const ch=Chart.getChart(cv); const i=ch&&ch.$hlInfo;
          return i ? {h:(i.high&&i.high.text)||'',l:(i.low&&i.low.text)||'',
                      rect:[i.high&&i.high.rect,i.low&&i.low.rect],area:i.area,flat:!!i.flat} : null;
        });
      }
      return out;
    }""")
    mb = []
    for key, infos in mrows.items():
        for i in infos:
            if not i: mb.append(f"{key}: info 없음"); continue
            if i.get("flat"): continue
            for r in i["rect"]:
                if not r: continue
                al, at, ar, ab = i["area"]
                if r[0] < al - 1.5 or r[0] + r[2] > ar + 1.5 or r[1] < at - 1.5 or r[1] + r[3] > ab + 1.5:
                    mb.append(f"{key}: 영역 밖")
            if BAD.search(i["h"]) or BAD.search(i["l"]): mb.append(f"{key}: NaN")
    check("모바일 390px 라벨 영역 안", not mb, str(mb[:3]))
    for key, name in [("halfyear", "72_hl_mobile_halfyear"), ("rainbow", "73_hl_mobile_rainbow"),
                      ("etf", "74_hl_mobile_etf"), ("macro", "75_hl_mobile_macro")]:
        el = m.query_selector(f"#card-{key}")
        if el:
            el.scroll_into_view_if_needed(); m.wait_for_timeout(250)
            el.screenshot(path=str(OUT / f"{name}.png"))
    br.close()

httpd.shutdown()
other = [e for e in errors if "CORS" not in e and "Access-Control" not in e]
print(f"\n콘솔 에러 {len(errors)}건 (CORS {len(errors)-len(other)}건)")
for e in errors[:8]: print("   ERR:", e)
check("콘솔 에러 0건", len(other) == 0, str(other[:2]))
print("\n결과:", "모두 통과" if not fails else f"실패 {len(fails)}건")
for f in fails[:20]: print("  -", f)
raise SystemExit(0 if not fails else 1)
