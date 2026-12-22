"""เทสต์ปุ่มสั่งด้วยเสียงของ widget (app/static/widget.js) ในเบราว์เซอร์จริงแบบ headless

เบราว์เซอร์แปลงเสียงจริงในเทสต์ไม่ได้ (ต้องมีไมโครโฟนและบริการแปลงเสียงของผู้ผลิตเบราว์เซอร์)
จึงแทน SpeechRecognition และ WebSocket ด้วยตัวจำลองในหน้า แล้วตรวจว่า widget แสดงข้อความที่พูดในช่องพิมพ์
หยุดฟังเมื่อควรหยุด และไม่ส่งเอง ใช้ Chrome หรือ Edge ที่ติดตั้งในเครื่อง ไม่มีเบราว์เซอร์ = ข้ามเทสต์นี้
(กำหนดเองได้ด้วย env CHROME_PATH)"""
import asyncio
import functools
import http.server
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import pytest

websockets = pytest.importorskip("websockets")

WIDGET = Path(__file__).resolve().parents[1] / "app" / "static" / "widget.js"
CANDIDATES = [
    os.environ.get("CHROME_PATH", ""),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
] + [shutil.which(n) or "" for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge")]
BROWSER = next((c for c in CANDIDATES if c and Path(c).is_file()), None)
pytestmark = pytest.mark.skipif(BROWSER is None, reason="ไม่พบ Chrome หรือ Edge สำหรับเทสต์ widget")

PAGE = """<!doctype html><html lang="th"><head><meta charset="utf-8"></head><body>
<script src="/widget.js" data-tenant="t" data-key="k" data-api="http://127.0.0.1:9"></script>
</body></html>"""

# SpeechRecognition จำลอง: เทสต์สั่งให้ "พูด" ด้วย rec.say([[ข้อความ, เป็นผลสุดท้ายไหม], ...])
FAKE_SPEECH = """(() => {
  const log = window.__voice = { recs: [] };
  class FakeRecognition {
    constructor() { log.recs.push(this); this.calls = []; }
    start() { this.calls.push("start"); }
    stop() { this.calls.push("stop"); setTimeout(() => this.onend && this.onend(), 0); }
    abort() { this.calls.push("abort"); setTimeout(() => this.onend && this.onend(), 0); }
    say(parts) {
      const results = parts.map(([t, f]) => Object.assign([{ transcript: t, confidence: 0.9 }], { isFinal: f }));
      this.onresult && this.onresult({ resultIndex: 0, results });
    }
    fail(error) { this.onerror && this.onerror({ error }); setTimeout(() => this.onend && this.onend(), 0); }
  }
  window.SpeechRecognition = FakeRecognition;
  window.webkitSpeechRecognition = FakeRecognition;
})();"""

NO_SPEECH = "delete window.SpeechRecognition; delete window.webkitSpeechRecognition;"

# WebSocket จำลอง: ตอบ ready ทันที เก็บข้อความที่ widget ส่ง และไม่ตอบแชต (งานค้างอยู่ = busy)
FAKE_WS = """(() => {
  window.__sent = [];
  class FakeWS {
    constructor() { this.readyState = 0;
      setTimeout(() => { this.readyState = 1; this.onopen && this.onopen();
        this.onmessage && this.onmessage({ data: JSON.stringify({ type: "ready", agents: [] }) }); }, 0); }
    send(d) { window.__sent.push(JSON.parse(d)); }
    close() {}
  }
  window.WebSocket = FakeWS;
})();"""

# ตัวช่วยในหน้า: เข้าถึง shadow DOM ของ widget
HELPERS = """
const root = [...document.body.children].find(e => e.shadowRoot).shadowRoot;
const $ = id => root.getElementById(id);
const tick = (ms = 30) => new Promise(r => setTimeout(r, ms));
const rec = () => window.__voice.recs[window.__voice.recs.length - 1];
const msgs = cls => [...root.querySelectorAll("." + cls)].map(e => e.textContent);
"""


class Page:
    """เปิดหน้าเว็บใน Chrome/Edge แบบ headless แล้วสั่งงานผ่าน DevTools Protocol"""

    def __init__(self, ws):
        self.ws, self.seq = ws, 0

    async def cmd(self, method, **params):
        self.seq += 1
        my = self.seq
        await self.ws.send(json.dumps({"id": my, "method": method, "params": params}))
        while True:
            m = json.loads(await self.ws.recv())
            if m.get("id") == my:
                if "error" in m:
                    raise RuntimeError(m["error"])
                return m.get("result", {})

    async def js(self, body):
        """รัน async function ในหน้า แล้วคืนค่า (ใส่ HELPERS ให้ทุกครั้ง)"""
        r = await self.cmd("Runtime.evaluate", expression=f"(async () => {{{HELPERS}\n{body}\n}})()",
                           awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise AssertionError(r["exceptionDetails"].get("exception", {}).get("description")
                                 or r["exceptionDetails"])
        return r["result"].get("value")


@pytest.fixture(scope="module")
def server():
    d = tempfile.mkdtemp()
    shutil.copy(WIDGET, Path(d) / "widget.js")
    (Path(d) / "index.html").write_text(PAGE, encoding="utf-8")
    (Path(d) / "english.html").write_text(PAGE.replace('data-tenant="t"', 'data-tenant="t" data-lang="en-US"'),
                                          encoding="utf-8")
    handler = functools.partial(_QuietHandler, directory=d)
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/index.html"
    httpd.shutdown()
    shutil.rmtree(d, ignore_errors=True)


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def browser():
    profile = tempfile.mkdtemp()
    proc = subprocess.Popen([BROWSER, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={profile}",
                             "--no-first-run", "--no-default-browser-check", "--disable-extensions", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    port_file = Path(profile) / "DevToolsActivePort"
    for _ in range(200):
        if port_file.exists() and port_file.read_text().strip():
            break
        time.sleep(0.05)
    else:
        proc.kill()
        pytest.skip("เปิดเบราว์เซอร์แบบ headless ไม่ได้")
    port = int(port_file.read_text().splitlines()[0])
    yield port
    proc.kill()
    proc.wait()
    shutil.rmtree(profile, ignore_errors=True)


def open_page(browser, url, *init_scripts):
    """เปิดแท็บใหม่ ใส่สคริปต์จำลองก่อน widget โหลด แล้วรอ widget แสดงช่องพิมพ์"""
    req = urllib.request.Request(f"http://127.0.0.1:{browser}/json/new?about:blank", method="PUT")
    target = json.loads(urllib.request.urlopen(req).read())

    async def run(body):
        async with websockets.connect(target["webSocketDebuggerUrl"], max_size=None) as ws:
            page = Page(ws)
            for src in init_scripts:
                await page.cmd("Page.addScriptToEvaluateOnNewDocument", source=src)
            await page.cmd("Page.enable")
            await page.cmd("Page.navigate", url=url)
            for _ in range(100):
                ok = await page.cmd("Runtime.evaluate", returnByValue=True, expression=(
                    "(() => { const h = [...document.body.children].find(e => e.shadowRoot);"
                    " return !!h && !h.shadowRoot.getElementById('foot').hidden })()"))
                if ok.get("result", {}).get("value"):
                    break
                await asyncio.sleep(0.05)
            await page.js('$("fab").click(); await tick();')
            return await page.js(body)

    return lambda body: asyncio.run(run(body))


def test_spoken_words_appear_in_the_input_live_and_are_not_sent(browser, server):
    run = open_page(browser, server, FAKE_SPEECH, FAKE_WS)
    out = run("""
      const r = {};
      r.visible = !$("mic").hidden;
      $("input").value = "ยอดเงิน";                   // พิมพ์ไว้ก่อนแล้วค่อยพูดต่อ
      $("mic").click(); await tick();
      const s = rec();
      r.config = [s.lang, s.continuous, s.interimResults, s.calls.join()];
      r.listening = [$("mic").classList.contains("on"), $("mic").getAttribute("aria-pressed")];
      s.say([["บัญชี", false]]);
      r.interim = $("input").value;
      s.say([["บัญชีกสิกร", true], [" เท่าไร", false]]);
      r.more = $("input").value;
      $("mic").click(); await tick();                  // กดอีกครั้ง = หยุดฟัง (รอคำสุดท้าย)
      r.stopCalls = s.calls.join();
      r.after = [$("mic").classList.contains("on"), $("mic").getAttribute("aria-pressed")];
      r.sent = window.__sent.filter(m => m.type === "chat").length;
      return r;
    """)
    assert out["visible"]
    assert out["config"] == ["th-TH", True, True, "start"]
    assert out["listening"] == [True, "true"]
    assert out["interim"] == "ยอดเงิน บัญชี"          # ขึ้นในช่องพิมพ์ทันทีที่พูด
    assert out["more"] == "ยอดเงิน บัญชีกสิกร เท่าไร"
    assert out["stopCalls"] == "start,stop"
    assert out["after"] == [False, "false"]
    assert out["sent"] == 0                            # ไม่ส่งเอง ผู้ใช้ตรวจก่อนกดส่ง


def test_send_while_listening_sends_what_is_shown_and_ignores_late_words(browser, server):
    run = open_page(browser, server, FAKE_SPEECH, FAKE_WS)
    out = run("""
      $("mic").click(); await tick();
      const s = rec();
      s.say([["ยอดเงินเดือนนี้", false]]);
      $("send").click(); await tick();                  // กดส่งระหว่างฟัง
      s.say([["ยอดเงินเดือนนี้ครับ", true]]);           // ผลที่มาช้าหลังส่งแล้ว
      return { calls: s.calls.join(), input: $("input").value,
               chat: window.__sent.filter(m => m.type === "chat").map(m => m.message),
               mic: [$("mic").classList.contains("on"), $("mic").disabled] };
    """)
    assert out["calls"] == "start,abort"
    assert out["chat"] == ["ยอดเงินเดือนนี้"]
    assert out["input"] == ""                          # ไม่เขียนทับช่องพิมพ์หลังส่ง
    assert out["mic"] == [False, True]                 # ระหว่างผู้ช่วยทำงาน ใช้ไมค์ไม่ได้


def test_typing_while_listening_stops_listening(browser, server):
    run = open_page(browser, server, FAKE_SPEECH, FAKE_WS)
    out = run("""
      $("mic").click(); await tick();
      const s = rec();
      s.say([["ค่าอาหาร", false]]);
      $("input").value += " 50 บาท";                    // ผู้ใช้แก้เอง
      $("input").dispatchEvent(new Event("input"));
      await tick();
      s.say([["ค่าอาหารกลางวัน", true]]);
      return { calls: s.calls.join(), input: $("input").value, on: $("mic").classList.contains("on") };
    """)
    assert out == {"calls": "start,abort", "input": "ค่าอาหาร 50 บาท", "on": False}


def test_closing_the_panel_stops_listening(browser, server):
    run = open_page(browser, server, FAKE_SPEECH, FAKE_WS)
    out = run("""
      $("mic").click(); await tick();
      $("close").click(); await tick();
      return { calls: rec().calls.join(), on: $("mic").classList.contains("on") };
    """)
    assert out == {"calls": "start,abort", "on": False}


@pytest.mark.parametrize("error, cls, text", [
    ("not-allowed", "err", "อนุญาตไมโครโฟน"),
    ("audio-capture", "err", "ไม่พบไมโครโฟน"),
    ("network", "err", "อินเทอร์เน็ต"),
    ("no-speech", "sys", "ไม่ได้ยินเสียงพูด"),
])
def test_speech_errors_are_explained_in_thai(browser, server, error, cls, text):
    run = open_page(browser, server, FAKE_SPEECH, FAKE_WS)
    out = run(f"""
      $("mic").click(); await tick();
      rec().fail("{error}"); await tick();
      return {{ msgs: msgs("{cls}"), on: $("mic").classList.contains("on") }};
    """)
    assert any(text in m for m in out["msgs"]), out
    assert out["on"] is False


def test_no_mic_button_when_browser_cannot_transcribe(browser, server):
    run = open_page(browser, server, NO_SPEECH, FAKE_WS)
    assert run('return $("mic").hidden;') is True


def test_language_comes_from_script_tag(browser, server):
    run = open_page(browser, server.replace("index.html", "english.html"), FAKE_SPEECH, FAKE_WS)
    assert run('$("mic").click(); await tick(); return rec().lang;') == "en-US"
