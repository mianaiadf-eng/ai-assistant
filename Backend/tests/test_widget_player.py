"""เทสต์ตัวเล่นขั้นตอนบนหน้าจอของ widget (click / type / highlight จาก usecases.yaml) ในเบราว์เซอร์จริงแบบ headless

ตรวจว่า click / type เป็นภาพเคลื่อนไหวให้ดูเท่านั้น: ไม่มี event จริงถึงหน้าเว็บ ค่าในช่องไม่เปลี่ยน
หาไม่เจอแล้วหยุดพร้อมบอกผู้ใช้ และขั้น optional ที่หาไม่เจอถูกข้ามเงียบ ๆ
ใช้ harness เดียวกับ test_widget_voice.py (ไม่มี Chrome/Edge = ข้าม)"""
import functools
import http.server
import shutil
import tempfile
import threading
from pathlib import Path

import pytest

from tests.test_widget_voice import BROWSER, WIDGET, _QuietHandler, browser, open_page  # noqa: F401 (fixture)

pytestmark = pytest.mark.skipif(BROWSER is None, reason="ไม่พบ Chrome หรือ Edge สำหรับเทสต์ widget")

# หน้าของ "ระบบ" จำลอง: ปุ่มบันทึก / ลบ และช่องพิมพ์ ที่นับทุก event ที่ได้รับ
PAGE = """<!doctype html><html lang="th"><head><meta charset="utf-8"></head><body>
<div style="padding:40px">
  <input id="title" value="เดิม" style="font:16px serif;width:240px">
  <button id="save">บันทึก</button>
  <button id="del">ลบ</button>
</div>
<script>
  window.__events = [];
  for (const t of ["click", "mousedown", "pointerdown", "mouseup", "focus", "input", "keydown", "change"])
    document.addEventListener(t, e => { if (e.target.id) window.__events.push(t + ":" + e.target.id); }, true);
  document.getElementById("save").onclick = () => window.__saved = true;
  document.getElementById("del").onclick = () => window.__deleted = true;
</script>
<script src="/widget.js" data-tenant="t" data-key="k" data-api="http://127.0.0.1:9"></script>
</body></html>"""

# WebSocket จำลองที่ให้เทสต์ส่งข้อความจาก "เซิร์ฟเวอร์" ได้: window.__push({type: "ui", ...})
FAKE_WS = """(() => {
  class FakeWS {
    constructor() { this.readyState = 0; const me = this;
      window.__push = m => me.onmessage && me.onmessage({ data: JSON.stringify(m) });
      setTimeout(() => { this.readyState = 1; this.onopen && this.onopen();
        window.__push({ type: "ready", agents: [] }); }, 0); }
    send() {}
    close() {}
  }
  window.WebSocket = FakeWS;
})();"""

# รอจนตัวเล่นทำขั้นตอนในคิวเสร็จ (ไม่มีกรอบบนหน้าจอและไม่มีอะไรเปลี่ยนสักพัก) หรือจนครบเวลา
WAIT = """
const until = async (fn, ms = 8000) => { const t0 = Date.now();
  while (Date.now() - t0 < ms) { if (fn()) return true; await tick(50); } return false; };
"""


@pytest.fixture(scope="module")
def server():
    d = tempfile.mkdtemp()
    shutil.copy(WIDGET, Path(d) / "widget.js")
    (Path(d) / "app.html").write_text(PAGE, encoding="utf-8")
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_QuietHandler, directory=d))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/app.html"
    httpd.shutdown()
    shutil.rmtree(d, ignore_errors=True)


def test_click_and_type_are_shown_but_never_reach_the_page(browser, server):
    run = open_page(browser, server, FAKE_WS)
    out = run(WAIT + """
      window.__events = [];
      const seen = { ripple: false, pressed: false, typed: "", caret: false, font: "", kept: false };
      const watch = setInterval(() => {
        if (root.querySelector(".spot-ripple")) seen.ripple = true;
        if (root.querySelector(".spot-cursor.press")) seen.pressed = true;
        const t = root.querySelector(".spot-type:not([hidden])");
        if (t) { seen.typed = t.textContent; seen.caret = seen.caret || !!t.querySelector("i"); seen.font = t.style.fontFamily; }
        const tip = root.querySelector(".spot-tip");
        if (t && tip && tip.textContent === "กดบันทึก" && t.textContent === "ชื่อใหม่") seen.kept = true;
      }, 10);
      window.__push({ type: "ui", phase: "done", steps: [
        { do: "click", selector: "#title", text: "กดที่ช่องชื่อ" },
        { do: "type", selector: "#title", value: "ชื่อใหม่", text: "พิมพ์ชื่อ" },
        { do: "click", selector: "#save", text: "กดบันทึก" },
        { do: "click", selector: "#del", text: "กดลบ", tone: "danger" },
      ]});
      await until(() => seen.typed === "ชื่อใหม่");
      await until(() => !root.querySelector(".spot") || root.querySelector(".spot-tip").textContent === "กดลบ");
      await tick(900);
      clearInterval(watch);
      return { seen, events: window.__events, value: document.getElementById("title").value,
               saved: !!window.__saved, deleted: !!window.__deleted,
               active: document.activeElement === document.getElementById("title"),
               lastTip: root.querySelector(".spot-tip") && root.querySelector(".spot-tip").textContent,
               sys: msgs("sys") };
    """)
    assert out["seen"]["ripple"] and out["seen"]["pressed"]           # เห็นว่ากด
    assert out["seen"]["typed"] == "ชื่อใหม่" and out["seen"]["caret"]  # เห็นตัวอักษรขึ้นในช่อง พร้อมเคอร์เซอร์ข้อความ
    assert "serif" in out["seen"]["font"]                               # ฟอนต์เดียวกับช่องจริง
    assert out["seen"]["kept"]                                          # ข้อความที่พิมพ์ค้างอยู่ตอนไปกดปุ่มบันทึกต่อ
    assert out["events"] == []                                          # ไม่มี event จริงถึงหน้าเว็บเลย
    assert out["value"] == "เดิม" and not out["active"]                 # ค่าในช่องจริงไม่เปลี่ยน ไม่ถูก focus
    assert not out["saved"] and not out["deleted"]                      # ปุ่มบันทึก/ลบไม่ถูกกดจริง
    assert out["lastTip"] == "กดลบ"                                     # เล่นครบทุกขั้น
    assert not any("ไม่เจอ" in m for m in out["sys"])


def test_missing_element_stops_the_rest_and_tells_the_user(browser, server):
    run = open_page(browser, server, FAKE_WS)
    out = run(WAIT + """
      const tips = new Set();
      const watch = setInterval(() => { const t = root.querySelector(".spot-tip"); if (t) tips.add(t.textContent); }, 10);
      window.__push({ type: "ui", phase: "done", steps: [
        { do: "highlight", selector: "#title", text: "ช่องชื่อ" },
        { do: "click", selector: "#nope", text: "ปุ่มส่งออก", wait: 300 },
        { do: "click", selector: "#save", text: "ไม่ควรถึงขั้นนี้" },
      ]});
      await until(() => msgs("sys").some(m => m.includes("ไม่เจอ")));
      await tick(1500);
      clearInterval(watch);
      return { tips: [...tips], sys: msgs("sys"), events: window.__events };
    """)
    stop = [m for m in out["sys"] if "ไม่เจอ" in m]
    assert len(stop) == 1
    assert "ปุ่มส่งออก" in stop[0] and "ไม่ได้รับผลกระทบ" in stop[0]
    assert "ช่องชื่อ" in out["tips"] and "ไม่ควรถึงขั้นนี้" not in out["tips"]
    assert out["events"] == []


def test_optional_missing_step_is_skipped_quietly(browser, server):
    run = open_page(browser, server, FAKE_WS)
    out = run(WAIT + """
      const tips = new Set();
      const watch = setInterval(() => { const t = root.querySelector(".spot-tip"); if (t) tips.add(t.textContent); }, 10);
      window.__push({ type: "ui", phase: "pending", steps: [
        { do: "highlight", selector: "#gone", text: "รายการที่ถูกลบไปแล้ว", wait: 200, optional: true },
        { do: "highlight", selector: "#save", text: "ปุ่มบันทึก" },
      ]});
      await until(() => tips.has("ปุ่มบันทึก"));
      clearInterval(watch);
      // ชุดถัดไปยังเล่นได้ตามปกติ
      window.__push({ type: "ui", phase: "done", steps: [{ do: "highlight", selector: "#del", text: "ปุ่มลบ" }] });
      const next = await until(() => (root.querySelector(".spot-tip") || {}).textContent === "ปุ่มลบ");
      return { tips: [...tips], sys: msgs("sys"), next };
    """)
    assert out["tips"] == ["ปุ่มบันทึก"]
    assert not any("ไม่เจอ" in m for m in out["sys"])
    assert out["next"]


def test_stopped_batch_does_not_block_the_next_one(browser, server):
    run = open_page(browser, server, FAKE_WS)
    out = run(WAIT + """
      window.__push({ type: "ui", phase: "done", steps: [{ do: "type", selector: "#nope", value: "x", wait: 200 }] });
      window.__push({ type: "ui", phase: "done", steps: [{ do: "click", selector: "#save", text: "ปุ่มบันทึก" }] });
      const next = await until(() => (root.querySelector(".spot-tip") || {}).textContent === "ปุ่มบันทึก");
      return { next, stops: msgs("sys").filter(m => m.includes("ไม่เจอ")).length, saved: !!window.__saved };
    """)
    assert out == {"next": True, "stops": 1, "saved": False}
