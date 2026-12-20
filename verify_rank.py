#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""현재 시점 중요도 순 동적 정렬 검증 (헤드리스 Chrome)

확인 항목
 1) #1 대표 차트(tv_bitstamp) 고정, #2~#26 카드 DOM 순서 == 번호 == 상단 '언제 보나' 표 순서
 2) 카드·표의 중요도 점수가 내림차순(동점은 가중치·id 순)이고, 각 카드/행에 점수·상태·임계 이유가 표시됨
 3) 정적 섹션 제목(1순위·매크로 …)이 없어지고 단일 '현재 시점 중요도 순' 흐름인지
 4) 상단 표에서 #2·#25 행 클릭 → 해당 카드로 정확히 이동(.jump)
 5) 실시간 합성 시세로 점수가 바뀌면: 카드 순서는 그대로(스크롤 튐 없음) + 재정렬 버튼에 변동 표시
    → '재정렬' 클릭 시 순서·번호·표가 새 점수순으로 일관되게 갱신
 6) 데스크톱(1280×800)·모바일(390×844) 콘솔 에러 0 · 가로 넘침 0
 7) 스크린샷: downloads/btc-cycle-dashboard/dynamic-order-mobile-390x844.png

사용:
    python3 verify_rank.py
    BASE_URL=https://apthink-cyber.github.io/btc-cycle-dashboard/ python3 verify_rank.py   # 라이브 검증
"""
import http.server
import json
import os
import socketserver
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DL = Path("/workspace/downloads/btc-cycle-dashboard")
DL.mkdir(parents=True, exist_ok=True)
PORT = 8807

CANDIDATES = [
    os.environ.get("CHROME_PATH", ""),
    "/workspace/.cache/btcdash-chrome/chrome-headless-shell-linux64/chrome-headless-shell",
    "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser",
]
CHROME = next((c for c in CANDIDATES if c and Path(c).exists()), None)
for p in ["/workspace/.cache/btcdash-chrome/sysroot/usr/lib/x86_64-linux-gnu",
          "/workspace/.cache/btcdash-chrome/sysroot/lib/x86_64-linux-gnu"]:
    if Path(p).exists():
        os.environ["LD_LIBRARY_PATH"] = p + ":" + os.environ.get("LD_LIBRARY_PATH", "")


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT), **kw)

    def log_message(self, *a):
        pass


def serve():
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


PROBE = r"""() => {
  const cards = [...document.querySelectorAll('#sections .card')].map(c => ({
    key: c.id.replace(/^card-/, ''),
    rank: c.dataset.rank || null,
    num: (c.querySelector('.ctitle .num') || {}).innerText || '',
    title: (c.querySelector('.ctitle') || {}).innerText || '',
    rankline: (c.querySelector('.rankline') || {}).innerText || '',
    score: (() => { const m = (c.querySelector('.rankline .rscore b') || {}).innerText || ''; return m.trim(); })(),
    fixed: c.querySelector('.rankline') ? c.querySelector('.rankline').classList.contains('fixed') : null,
    grid: c.parentElement ? c.parentElement.className : '',
  }));
  const rows = [...document.querySelectorAll('#gsum-list .gsumrow')].map(r => ({
    key: r.dataset.key,
    num: (r.querySelector('.gn') || {}).innerText || '',
    name: (r.querySelector('.gname') || {}).innerText || '',
    why: (r.querySelector('.gwhy') || {}).innerText || '',
    score: (() => { const b = r.querySelector('.gwhy b'); return b ? b.innerText.trim() : ''; })(),
    kind: r.dataset.kind || '',
  }));
  const heads = [...document.querySelectorAll('#sections .group-title')].map(h => h.innerText.replace(/\s+/g, ' ').trim());
  const resort = document.getElementById('gsum-resort');
  return {
    cards, rows, heads,
    cardCount: cards.length, rowCount: rows.length,
    resortText: resort ? resort.innerText.replace(/\s+/g, ' ').trim() : null,
    resortDirty: resort ? resort.classList.contains('dirty') : null,
    rankNote: (document.getElementById('rank-note') || {}).innerText || '',
    rankDirty: window.BTCDASH_RANK ? window.BTCDASH_RANK.dirty : null,
    dirtyKeys: window.BTCDASH_RANK ? window.BTCDASH_RANK.dirtyKeys.slice() : null,
    pageOverflow: document.documentElement.scrollWidth - window.innerWidth,
    sumOverflow: (() => {
      const box = document.getElementById('gsum'); if (!box) return null;
      const br = box.getBoundingClientRect(); let worst = 0;
      for (const el of box.querySelectorAll('.gsumrow, .gsumhead, .gsumcols')) {
        const r = el.getBoundingClientRect(); if (!r.width && !r.height) continue;
        worst = Math.max(worst, Math.round(r.right - br.right), Math.round(br.left - r.left));
      }
      return worst;
    })(),
  };
}"""


def main():
    if not CHROME:
        print("!! Chrome 실행 파일을 찾지 못했습니다. CHROME_PATH 로 지정하세요.")
        return 2
    from playwright.sync_api import sync_playwright

    base = os.environ.get("BASE_URL").rstrip("/") + "/index.html" if os.environ.get("BASE_URL") else None
    httpd = None if base else serve()
    if not base:
        base = f"http://127.0.0.1:{PORT}/index.html"
    failures, errors = [], []

    def attach(page, bag):
        def on_console(m):
            if m.type != "error":
                return
            loc = ((m.location or {}).get("url") or "") if isinstance(m.location, dict) else ""
            if "tradingview" in loc:
                return
            bag.append(f"console: {m.text[:180]} @{loc[:80]}")
        page.on("console", on_console)
        page.on("pageerror", lambda e: bag.append(f"pageerror: {str(e)[:200]}"))

    def check(cond, msg):
        if not cond:
            failures.append(msg)

    def check_consistency(tag, s):
        check(s["cardCount"] == 26, f"[{tag}] 카드 {s['cardCount']}개 (26 기대)")
        check(s["rowCount"] == 26, f"[{tag}] 모아보기 행 {s['rowCount']}개 (26 기대)")
        exp_nums = [f"#{i}" for i in range(1, 27)]
        check([c["num"] for c in s["cards"]] == exp_nums, f"[{tag}] 카드 번호 순서 오류: {[c['num'] for c in s['cards']]}")
        check([r["num"] for r in s["rows"]] == exp_nums, f"[{tag}] 표 번호 순서 오류: {[r['num'] for r in s['rows']]}")
        check([c["key"] for c in s["cards"]] == [r["key"] for r in s["rows"]],
              f"[{tag}] 카드 DOM 순서와 표 행 순서 불일치:\n cards={[c['key'] for c in s['cards']]}\n rows={[r['key'] for r in s['rows']]}")
        check(s["cards"][0]["key"] == "tv_bitstamp" and s["cards"][0]["num"] == "#1",
              f"[{tag}] #1 이 대표 차트(tv_bitstamp)가 아닙니다: {s['cards'][0]}")
        # 점수 내림차순
        scores = [float(c["score"]) for c in s["cards"][1:] if c["score"]]
        check(len(scores) == 25, f"[{tag}] 점수가 없는 카드가 있습니다: {len(scores)}")
        check(all(scores[i] >= scores[i+1] for i in range(len(scores)-1)),
              f"[{tag}] 점수가 내림차순이 아닙니다: {scores}")
        # 카드 점수 == 표 점수 (#1 고정 카드는 점수 대신 '기준 차트' 표기)
        for i, (c, r) in enumerate(zip(s["cards"], s["rows"])):
            if i == 0:
                check(c["fixed"] is True and "기준 차트" in r["why"], f"[{tag}] #1 기준 차트 표시 오류")
                continue
            check(c["score"] == r["score"], f"[{tag}] {c['key']} 카드 점수({c['score']}) ≠ 표 점수({r['score']})")
            check(len(c["rankline"]) > 10 and len(r["why"]) > 8, f"[{tag}] {c['key']} 중요도 이유 문구 누락")
        # 정적 섹션 제목 제거
        joined = " ".join(s["heads"])
        check("1순위" not in joined and "2순위" not in joined and "4순위" not in joined,
              f"[{tag}] 정적 순위 섹션 제목이 남아 있습니다: {s['heads']}")
        check(any("중요도 순" in h for h in s["heads"]), f"[{tag}] '현재 시점 중요도 순' 제목이 없습니다: {s['heads']}")
        check(s["pageOverflow"] <= 0, f"[{tag}] 가로 넘침 {s['pageOverflow']}px")
        check((s["sumOverflow"] or 0) <= 1, f"[{tag}] 모아보기 내부 넘침 {s['sumOverflow']}px")
        # 상태 필터 합 = 26
        check(s["rows"][0]["kind"] in ("none",) and s["cards"][0]["fixed"] is True,
              f"[{tag}] #1 기준 차트 표시가 올바르지 않습니다")

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True,
                                    args=["--no-sandbox", "--disable-dev-shm-usage"])

        # ---------------- 데스크톱 1280×800 ----------------
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        attach(page, errors)
        page.goto(base, wait_until="load", timeout=90000)
        page.wait_for_timeout(8000)
        s = page.evaluate(PROBE)
        print("PC 1280 순서:")
        for c, r in zip(s["cards"], s["rows"]):
            print(f"  {c['num']:>3} {c['key']:16s} score={c['score']:>5s} {r['why'][:70]}")
        print("initial rankDirty:", s["rankDirty"], "| resort:", s["resortText"], "| note:", s["rankNote"])
        check(s["rankDirty"] is False, f"초기 로드 정착 후에도 순위 미반영(dirty) 상태입니다: {s['dirtyKeys']}")
        check_consistency("PC1280", s)

        # ---------------- 상단 표 행 클릭: #2 / #25 → 해당 카드로 이동 ----------------
        for idx in (1, 24):
            page.evaluate("() => window.scrollTo(0,0)")
            page.wait_for_timeout(300)
            if page.evaluate("() => document.getElementById('gsum').classList.contains('collapsed')"):
                page.click("#gsum-toggle"); page.wait_for_timeout(300)
            page.evaluate(f"() => document.querySelectorAll('#gsum-list .gsumrow')[{idx}].click()")
            page.wait_for_timeout(1800)
            nav = page.evaluate(f"""() => {{
                const row = document.querySelectorAll('#gsum-list .gsumrow')[{idx}];
                const card = document.getElementById('card-' + row.dataset.key);
                const bar = document.getElementById('ctlbar');
                const barH = bar && getComputedStyle(bar).position === 'sticky' ? bar.getBoundingClientRect().height : 0;
                const head = document.querySelector('#gsum .gsumhead');
                const gH = head ? head.getBoundingClientRect().height : 0;
                const r = card.getBoundingClientRect();
                return {{num: row.querySelector('.gn').innerText.trim(), key: row.dataset.key,
                        cardNum: card.querySelector('.ctitle .num').innerText.trim(),
                        y: window.scrollY, top: Math.round(r.top), barH: Math.round(barH), gH: Math.round(gH),
                        jump: card.classList.contains('jump'),
                        inView: r.top >= barH + gH - 2 && r.top <= barH + gH + 40 && r.bottom > 0}};
            }}""")
            print("CLICK:", json.dumps(nav, ensure_ascii=False))
            check(nav["y"] > 100, f"#{idx+1} 클릭 후 스크롤이 움직이지 않았습니다")
            check(nav["inView"], f"#{idx+1} 클릭 이동 위치가 어긋납니다: {nav}")
            check(nav["jump"], f"#{idx+1} 이동한 카드에 강조 표시가 없습니다")
            check(nav["num"] == nav["cardNum"] == f"#{idx+1}", f"#{idx+1} 표 번호와 이동 카드 번호 불일치: {nav}")

        # ---------------- 실시간 변동 → 카드 순서 고정 + dirty 표시 → 재정렬 ----------------
        page.evaluate("() => window.scrollTo(0,0)")
        page.wait_for_timeout(200)
        page.evaluate("() => window.BTCDASH_LIVE.set({usd: 250000, kst: '00:00:00'})")
        page.wait_for_timeout(1200)
        live = page.evaluate(PROBE)
        print("LIVE dirty:", live["rankDirty"], live["dirtyKeys"], "| resort:", live["resortText"], "| note:", live["rankNote"])
        check(live["cardCount"] == 26, "실시간 변동 후 카드 26개 유지 실패")
        check([c["key"] for c in live["cards"]] == [c["key"] for c in s["cards"]],
              "실시간 변동만으로 카드 순서가 자동으로 바뀌었습니다(보는 도중 튐 방지 실패)")
        check(live["rankDirty"] is True, "실시간 변동으로 순위가 바뀌었는데 재정렬 알림(dirty)이 없습니다")
        check(live["resortDirty"] is True and ("변동" in (live["resortText"] or "")), f"재정렬 버튼 표시 오류: {live['resortText']}")
        # 실시간 점수는 갱신됐는지 (mvrv 등)
        mv_before = next(c["score"] for c in s["cards"] if c["key"] == "mvrv")
        mv_after = next(c["score"] for c in live["cards"] if c["key"] == "mvrv")
        check(mv_before != mv_after, f"실시간 현재가 변경이 중요도 점수에 반영되지 않았습니다 ({mv_before} → {mv_after})")

        # 재정렬 클릭 (상단 표의 재정렬 버튼)
        page.click("#gsum-resort")
        page.wait_for_timeout(8000)
        re = page.evaluate(PROBE)
        print("AFTER RESORT:", [c["key"] for c in re["cards"][:8]], "dirty:", re["rankDirty"])
        check_consistency("재정렬", re)
        check(re["rankDirty"] is False, "재정렬 후에도 dirty 표시가 남아 있습니다")
        check([c["key"] for c in re["cards"]] != [c["key"] for c in s["cards"]],
              "재정렬을 눌렀는데 순서가 그대로입니다(실시간 값 반영 실패)")
        mv_num = int(next(c for c in re["cards"] if c["key"] == "mvrv")["num"].lstrip("#"))
        check(mv_num <= 3, f"현재가 $250,000(과열)에서 MVRV가 상위(#2~#3)로 재정렬되지 않았습니다: #{mv_num}")
        page.close()

        # ---------------- 모바일 390×844 ----------------
        err_m = []
        page3 = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2,
                                 is_mobile=True, has_touch=True)
        attach(page3, err_m)
        page3.goto(base, wait_until="load", timeout=90000)
        page3.wait_for_timeout(8000)
        m = page3.evaluate(PROBE)
        print("MOBILE:", m["cardCount"], m["rowCount"], "first:", [c["key"] for c in m["cards"][:5]],
              "overflow:", m["pageOverflow"], m["sumOverflow"])
        check_consistency("모바일", m)
        check(m["cards"][0]["key"] == "tv_bitstamp", "모바일 #1 고정 실패")
        check(m["resortText"] is not None, "모바일 재정렬 버튼 없음")

        # 모바일에서도 상단 표 펼쳐 #2·#25 확인 + 클릭 이동
        page3.click("#gsum-toggle")
        page3.wait_for_timeout(500)
        m2 = page3.evaluate(PROBE)
        check(m2["rowCount"] == 26 and m2["pageOverflow"] <= 0, "모바일 표 펼침 문제")
        page3.evaluate("() => document.querySelectorAll('#gsum-list .gsumrow')[1].click()")
        page3.wait_for_timeout(1800)
        mn = page3.evaluate("""() => {
            const row = document.querySelectorAll('#gsum-list .gsumrow')[1];
            const card = document.getElementById('card-' + row.dataset.key);
            const r = card.getBoundingClientRect();
            const head = document.querySelector('#gsum .gsumhead').getBoundingClientRect();
            return {num: row.querySelector('.gn').innerText.trim(),
                    cardNum: card.querySelector('.ctitle .num').innerText.trim(),
                    top: Math.round(r.top), headBottom: Math.round(head.bottom),
                    collapsed: document.getElementById('gsum').classList.contains('collapsed'),
                    jump: card.classList.contains('jump')};
        }""")
        print("MOBILE CLICK #2:", json.dumps(mn, ensure_ascii=False))
        check(mn["num"] == mn["cardNum"] == "#2", f"모바일 #2 행과 카드 번호 불일치: {mn}")
        check(mn["collapsed"] is True and mn["jump"] and (mn["headBottom"] - 2) <= mn["top"] <= (mn["headBottom"] + 40),
              f"모바일 #2 이동 문제: {mn}")

        # 스크린샷: 모바일 390×844 — 중요도 순 제목 + #2 카드가 고정 바 아래에 오도록
        page3.evaluate("""() => {
            const h = document.querySelector('.rankhead');
            const gs = document.getElementById('gsum');
            const head = gs.querySelector('.gsumhead');
            const bar = document.getElementById('ctlbar');
            const off = bar.getBoundingClientRect().height + head.getBoundingClientRect().height + 2;
            window.scrollTo(0, h.getBoundingClientRect().top + window.scrollY - off - 4);
        }""")
        page3.wait_for_timeout(1200)
        shot = DL / "dynamic-order-mobile-390x844.png"
        page3.screenshot(path=str(shot))
        print("SHOT:", shot, shot.exists(), shot.stat().st_size if shot.exists() else 0)
        errors.extend(err_m)
        page3.close()
        browser.close()

    if httpd:
        httpd.shutdown()
    print("\n=== 결과 ===")
    if failures:
        for f in failures:
            print("FAIL:", f)
    else:
        print("모든 점검 통과")
    if errors:
        print("콘솔 에러:")
        for e in errors:
            print("  ", e)
    print("자사 콘솔 에러", len(errors), "건")
    return 1 if (failures or errors) else 0


if __name__ == "__main__":
    sys.exit(main())
