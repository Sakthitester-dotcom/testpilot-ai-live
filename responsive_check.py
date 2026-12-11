"""Responsive checker + screenshot grabber.

Setup:   pip install playwright && playwright install chromium
Usage:   python responsive_check.py http://localhost:8080 / /defects /sql
Output:  responsive_report/*.png (use these for the LinkedIn carousel)
         responsive_report/report.md (PASS/FAIL per page and screen size)
Exit code 1 if any page has horizontal overflow.
"""
import pathlib
import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8080"
PAGES = sys.argv[2:] or ["/"]
VIEWPORTS = {
    "mobile-360": (360, 740, True),
    "mobile-390": (390, 844, True),
    "tablet-768": (768, 1024, False),
    "laptop-1024": (1024, 768, False),
    "desktop-1440": (1440, 900, False),
}
OUT = pathlib.Path("responsive_report")
OUT.mkdir(exist_ok=True)

JS_OVERFLOW = """() => {
  const vw = document.documentElement.clientWidth;
  const bad = [];
  document.querySelectorAll('body *').forEach(el => {
    if (el.closest('.q-loading-bar')) return;
    const r = el.getBoundingClientRect();
    if (r.width > 0 && (r.right > vw + 1 || r.left < -1)) {
      let p = el.parentElement, scrollable = false;
      while (p && p !== document.body) {
        const s = getComputedStyle(p);
        if (['auto', 'scroll'].includes(s.overflowX) && p.scrollWidth > p.clientWidth) {
          scrollable = true; break;
        }
        p = p.parentElement;
      }
      if (!scrollable) {
        const cls = (typeof el.className === 'string' && el.className.trim())
          ? '.' + el.className.trim().split(/\\s+/).slice(0, 2).join('.') : '';
        bad.push(el.tagName.toLowerCase() + cls);
      }
    }
  });
  return {pageScroll: document.documentElement.scrollWidth > vw + 1,
          offenders: [...new Set(bad)].slice(0, 8)};
}"""


def slug(path: str) -> str:
    return path.strip("/").replace("/", "_") or "home"


def main() -> int:
    lines = ["# Responsive report", "", "| Page | Screen | Result | Offenders |", "|---|---|---|---|"]
    failed = False
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for name, (w, h, mobile) in VIEWPORTS.items():
            ctx = browser.new_context(viewport={"width": w, "height": h},
                                      device_scale_factor=2 if mobile else 1,
                                      is_mobile=mobile, has_touch=mobile)
            page = ctx.new_page()
            for path in PAGES:
                page.goto(BASE + path, wait_until="load")
                page.wait_for_timeout(1500)  # let NiceGUI render over its websocket
                page.screenshot(path=str(OUT / f"{slug(path)}_{name}.png"), full_page=True)
                res = page.evaluate(JS_OVERFLOW)
                bad = res["pageScroll"] or bool(res["offenders"])
                failed |= bad
                lines.append(f"| {path} | {name} ({w}px) | {'FAIL' if bad else 'PASS'} | "
                             f"{', '.join(res['offenders']) or '-'} |")
                print(lines[-1])
            ctx.close()
        browser.close()
    (OUT / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"\nReport: {OUT / 'report.md'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
