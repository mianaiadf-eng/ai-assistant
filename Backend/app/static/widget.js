/*
 * AI Assistant widget (เชื่อมต่อแบบ WebSocket)
 * ฝังในหน้าเว็บใดก็ได้:
 *   <script src="https://<assistant>/widget.js" data-tenant="<client id>" data-key="pk_..."></script>
 * - data-api    : URL ของ assistant (ค่าเริ่มต้น = ที่อยู่ของไฟล์นี้)
 * - data-tenant : client id (ระบบที่ฝัง widget)
 * - data-key    : public key ของ client (ฝังในหน้าเว็บได้ ใช้ได้เฉพาะ client นี้และเว็บที่อนุญาต)
 *
 * ตัวตนผู้ใช้ (ตั้งใน tenants.json ของ client ไม่ต้องแก้ไฟล์นี้):
 * - widget.token = ที่อยู่ของ token ในหน้าเว็บระบบหลัก (cookie / localStorage / sessionStorage / meta / global)
 *   -> ใช้ session ที่ผู้ใช้ล็อกอินอยู่แล้ว ปุ่มแชตแสดงเฉพาะตอนล็อกอินระบบหลักอยู่
 *   และ API ของระบบนี้ถูกเรียกจากหน้าเว็บนี้ (cookie ของผู้ใช้)
 * - widget.request = วิธีแนบตัวตนตอนเรียก API นั้น (header ยืนยันตัวตน, CSRF, header เพิ่มเติม)
 * - ไม่ตั้ง token -> widget สร้างรหัสผู้ใช้ชั่วคราวเอง
 * ระบบอื่น ๆ ผู้ใช้ผูกบัญชีทีละระบบผ่าน auth กลาง (ฟอร์มจะขึ้นเองเมื่อจำเป็น)
 *
 * แสดงสถานะแบบเรียลไทม์ผ่าน WebSocket hub (เช่น "ส่งให้ผู้ช่วยของ <ระบบ>", "กำลังอ่านข้อมูล ...")
 * รายการ action (ข้อความ "action"): ทุกครั้งที่ผู้ช่วยแตะระบบจริง จะมีบรรทัดค้างไว้ในแชต บอกระบบ สิ่งที่ทำ
 *   รายการที่เกี่ยวข้อง และ endpoint ที่เรียก ถ้าเป็นระบบที่ฝัง widget กด "ดูบนหน้าจอ" เพื่อชี้ตำแหน่งซ้ำได้
 * พาผู้ใช้ไปดูบนหน้าจอ (ข้อความ "ui" จากเซิร์ฟเวอร์): เปลี่ยนหน้าแบบ SPA, เลื่อนไปหา + ไฮไลต์ + เคอร์เซอร์ชี้
 * - หน้าเว็บที่มี router ของตัวเอง: ฟัง "ai-assistant:navigate" แล้วเรียก event.preventDefault() เพื่อเปลี่ยนหน้าเอง
 * ใช้ Shadow DOM เพื่อไม่ให้ style ชนกับหน้าเว็บที่ฝัง
 */
(function () {
  "use strict";
  if (window.__aiAssistantLoaded) return;
  window.__aiAssistantLoaded = true;

  var script = document.currentScript;
  var ds = (script && script.dataset) || {};
  var API = (ds.api || (script ? new URL(script.src).origin : "http://localhost:8000")).replace(/\/$/, "");
  var TENANT = ds.tenant || "";
  if (!TENANT) { console.warn("[ai-assistant] ต้องใส่ data-tenant ใน <script> ของ widget"); return; }
  var STORE = "aiAssistant:" + TENANT + ":";

  function load(k, persist) {
    try { return (persist ? localStorage : sessionStorage).getItem(STORE + k) || ""; } catch (e) { return ""; }
  }
  function save(k, v, persist) {
    try {
      var s = persist ? localStorage : sessionStorage;
      v ? s.setItem(STORE + k, v) : s.removeItem(STORE + k);
    } catch (e) {}
  }
  function randomId() {
    var a = new Uint8Array(18);
    window.crypto.getRandomValues(a);
    return "anon_" + Array.prototype.map.call(a, function (b) { return ("0" + b.toString(16)).slice(-2); }).join("");
  }

  var state = {
    key: ds.key || load("key"),
    session: load("session"),
    busy: false,
    hostToken: null,     // {from, name, field?} เมื่อใช้ session ของระบบหลัก
    hostReq: null,       // {auth: {header, prefix}|null, csrf: {from, name, header}|null, headers: {}}
    hostAgent: null,     // sub agent ของระบบที่ฝัง widget อยู่
    lastToken: "",
    ws: null,
    ready: false,
    retry: 0,
    seq: 0,
    waiting: {},         // req_id -> {resolve, reject}
    status: null,        // แถบสถานะของงานที่กำลังทำ
    trail: null,         // รายการ action ของงานที่กำลังทำ
    confirming: false,   // กำลังทำรายการที่ยืนยันแล้ว
    nextPage: null,      // หน้าที่จะโหลดเมื่องานเสร็จ (navigate แบบ reload ของเว็บที่ไม่ใช่ SPA)
    chatReq: null,       // req_id ของแชตที่กำลังทำ (ใช้ตอนกดยกเลิก)
    sentAt: 0,
    agents: [],
    uiDone: 0,           // จำนวนครั้งที่เซิร์ฟเวอร์พาไปดูผลหลังทำรายการ (มี = ไม่ต้องแสดงปุ่มรีเฟรช)
    greeting: null,      // ข้อความต้อนรับ (แทนด้วยตัวอย่างคำสั่งเมื่อรู้รายชื่อระบบ)
  };

  function readCookie(name) {
    var parts = document.cookie ? document.cookie.split("; ") : [];
    for (var i = 0; i < parts.length; i++) {
      var eq = parts[i].indexOf("=");
      if (parts[i].slice(0, eq) === name) {
        try { return decodeURIComponent(parts[i].slice(eq + 1)); } catch (e) { return parts[i].slice(eq + 1); }
      }
    }
    return "";
  }

  // อ่านค่าตามทาง "a.b.c" ทีละชั้น (ไม่ใช้ eval)
  function dig(obj, path) {
    var parts = String(path).split(".");
    for (var i = 0; i < parts.length && obj != null; i++) obj = obj[parts[i]];
    return obj;
  }

  // อ่านค่าจากหน้าเว็บระบบหลักตามค่าตั้ง {from, name, field?} (ใช้กับ token และ CSRF)
  function readSource(src) {
    var v = "";
    try {
      if (src.from === "cookie") v = readCookie(src.name);
      else if (src.from === "localStorage") v = localStorage.getItem(src.name);
      else if (src.from === "sessionStorage") v = sessionStorage.getItem(src.name);
      else if (src.from === "meta") {
        var metas = document.getElementsByTagName("meta");
        for (var i = 0; i < metas.length; i++) {
          if (metas[i].getAttribute("name") === src.name) { v = metas[i].getAttribute("content"); break; }
        }
      } else if (src.from === "global") v = dig(window, src.name);
      if (src.field) {                    // ค่าที่เก็บเป็น JSON เช่น localStorage "auth" = {"token": "..."}
        if (typeof v === "string") v = JSON.parse(v);
        v = dig(v, src.field);
      }
    } catch (e) { return ""; }
    return typeof v === "string" ? v : typeof v === "number" ? String(v) : "";
  }

  function getToken() {
    if (state.hostToken) return readSource(state.hostToken);
    var id = load("anon", true);
    if (!id) { id = randomId(); save("anon", id, true); }
    return id;
  }

  // ------------------------------------------------------------------ UI
  var host = document.createElement("div");
  host.style.cssText = "position:fixed;right:0;bottom:0;z-index:2147483000;";
  document.body.appendChild(host);
  var root = host.attachShadow({ mode: "open" });

  root.innerHTML =
    '<style>' +
    ':host{all:initial}[hidden]{display:none!important}' +
    '*{box-sizing:border-box;font-family:"IBM Plex Sans Thai","Leelawadee UI",Tahoma,sans-serif}' +
    '.fab{position:fixed;right:20px;bottom:20px;width:56px;height:56px;border-radius:50%;border:0;' +
    'background:#1f6b5c;color:#fff;font-size:24px;cursor:pointer;box-shadow:0 6px 18px rgba(0,0,0,.25)}' +
    '.fab:focus-visible,button:focus-visible,input:focus-visible,textarea:focus-visible{outline:2px solid #6cc3ad;outline-offset:2px}' +
    '.panel{position:fixed;right:20px;bottom:88px;width:min(400px,calc(100vw - 32px));height:min(600px,calc(100vh - 120px));' +
    'background:#fff;color:#1d2421;border-radius:14px;box-shadow:0 12px 40px rgba(0,0,0,.28);display:flex;flex-direction:column;overflow:hidden}' +
    '.head{background:#1f6b5c;color:#fff;padding:12px 14px;display:flex;align-items:center;gap:8px}' +
    '.head b{flex:1;font-size:15px}.head button{background:transparent;border:0;color:#fff;cursor:pointer;font-size:13px;opacity:.9}' +
    '.conn{width:8px;height:8px;border-radius:50%;background:#e0a33a}.conn.on{background:#7fe0b4}' +
    '.agents{padding:8px 12px;border-bottom:1px solid #d9dfdb;display:flex;flex-wrap:wrap;gap:6px;font-size:12.5px;background:#fff}' +
    '.chip{border:1px solid #d9dfdb;border-radius:999px;padding:2px 10px;background:#f6f7f5;cursor:default}' +
    '.chip.off{border-style:dashed;color:#5d6963;cursor:pointer}' +
    '.body{flex:1;overflow-y:auto;padding:14px;display:flex;flex-direction:column;gap:10px;background:#f6f7f5;font-size:14px;line-height:1.6}' +
    '.msg{flex-shrink:0;max-width:88%;padding:9px 12px;border-radius:12px;word-wrap:break-word;overflow-x:auto}' +
    '.me{align-self:flex-end;background:#1f6b5c;color:#fff;border-bottom-right-radius:4px;white-space:pre-wrap}' +
    '.bot{align-self:flex-start;background:#fff;border:1px solid #d9dfdb;border-bottom-left-radius:4px}' +
    '.bot .who{font-size:11.5px;color:#1f6b5c;font-weight:600;margin-bottom:2px}' +
    '.bot p{margin:0 0 6px}.bot p:last-child{margin:0}.bot ul{margin:4px 0;padding-left:18px}' +
    '.bot table{border-collapse:collapse;font-size:12.5px;margin:4px 0}.bot th,.bot td{border:1px solid #d9dfdb;padding:3px 6px;text-align:left}' +
    '.sys{align-self:center;font-size:12.5px;color:#5d6963;text-align:center}' +
    '.err{align-self:stretch;background:#f8e3e1;color:#a8352d;border-radius:8px;padding:8px 10px;font-size:13px}' +
    '.card{flex-shrink:0;align-self:stretch;background:#fff;border:2px solid #9a6a12;border-radius:10px;padding:10px 12px;display:flex;flex-direction:column;gap:8px}' +
    '.card.destructive{border-color:#a8352d}.card.link{border-color:#1f6b5c}' +
    '.card .tag{font-size:12px;font-weight:600;color:#9a6a12}.card.destructive .tag{color:#a8352d}.card.link .tag{color:#1f6b5c}' +
    '.card .row{display:flex;gap:8px;justify-content:flex-end}' +
    '.card label{display:flex;flex-direction:column;gap:3px;font-size:12.5px;color:#5d6963}' +
    '.card input{border:1px solid #d9dfdb;border-radius:8px;padding:7px;font-size:14px}' +
    '.btn{border:0;border-radius:8px;padding:7px 14px;cursor:pointer;font-size:13.5px}' +
    '.ok{background:#9a6a12;color:#fff}.destructive .ok{background:#a8352d}.link .ok{background:#1f6b5c}.cancel{background:#e7ebe8;color:#1d2421}' +
    '.btn[disabled]{opacity:.5;cursor:default}' +
    '.foot{display:flex;gap:8px;padding:10px;border-top:1px solid #d9dfdb;background:#fff}' +
    '.foot textarea{flex:1;resize:none;border:1px solid #d9dfdb;border-radius:8px;padding:8px;font-size:14px;height:42px}' +
    '.send{background:#1f6b5c;color:#fff}.send.stop{background:#a8352d}' +
    '.mic{background:#e7ebe8;color:#1d2421;padding:7px 10px;font-size:16px;line-height:1}' +
    '.mic.on{background:#a8352d;color:#fff;animation:mic 1.2s ease-in-out infinite}' +
    '@keyframes mic{50%{box-shadow:0 0 0 5px rgba(168,53,45,.25)}}' +
    '.keyform{padding:18px;display:flex;flex-direction:column;gap:10px;font-size:14px}' +
    '.keyform label{display:flex;flex-direction:column;gap:4px;font-size:13px;color:#5d6963}' +
    '.keyform input{border:1px solid #d9dfdb;border-radius:8px;padding:8px;font-size:14px}' +
    '.trail{flex-shrink:0;align-self:flex-start;max-width:92%;border-left:2px solid #c9d2cd;padding:1px 0 1px 10px;' +
    'display:flex;flex-direction:column;gap:5px;font-size:12.5px;line-height:1.45;color:#3c4742}' +
    '.card .trail{align-self:stretch;max-width:none}' +
    '.step{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 6px}' +
    '.badge{border-radius:999px;padding:0 7px;font-size:11px;font-weight:600;background:#e7ebe8;color:#3c4742;white-space:nowrap}' +
    '.badge.pending{background:#f5e9cf;color:#7a520b}.badge.done{background:#dcefe7;color:#17584b}' +
    '.badge.failed,.badge.pending.destructive{background:#f8e3e1;color:#a8352d}' +
    '.step .where{font-weight:600;color:#1d2421}' +
    '.step .req{flex-basis:100%;font-family:ui-monospace,Consolas,monospace;font-size:11px;color:#6b7771;word-break:break-all}' +
    '.step .look{border:0;background:none;padding:0;color:#1f6b5c;text-decoration:underline;cursor:pointer;font-size:12px}' +
    '.dots::after{content:"";animation:d 1.2s steps(4) infinite}@keyframes d{0%{content:""}25%{content:"."}50%{content:".."}75%{content:"..."}}' +
    '.spot{position:fixed;pointer-events:none;border:3px solid #2fa37f;border-radius:10px;' +
    'box-shadow:0 0 0 4px rgba(47,163,127,.28),0 0 0 100vmax rgba(10,20,16,.16)}' +
    '.spot.danger{border-color:#d0453a;box-shadow:0 0 0 4px rgba(208,69,58,.28),0 0 0 100vmax rgba(10,20,16,.16)}' +
    '.spot.tap{animation:tap .5s ease-out}@keyframes tap{40%{transform:scale(1.035)}}' +
    '.spot-tip{position:fixed;pointer-events:none;max-width:260px;background:#1d2421;color:#fff;font-size:13px;' +
    'line-height:1.5;padding:6px 10px;border-radius:8px;box-shadow:0 4px 14px rgba(0,0,0,.25)}' +
    '.spot-tip.danger{background:#a8352d}' +
    '.spot-cursor{position:fixed;left:0;top:0;width:28px;height:28px;pointer-events:none;filter:drop-shadow(0 2px 3px rgba(0,0,0,.35))}' +
    '@media (prefers-reduced-motion:reduce){.dots::after{animation:none;content:"..."}.spot.tap{animation:none}.mic.on{animation:none}}' +
    '</style>' +
    '<button class="fab" id="fab" aria-label="เปิดผู้ช่วย AI" title="ผู้ช่วย AI">💬</button>' +
    '<section class="panel" id="panel" hidden aria-label="ผู้ช่วย AI">' +
    '  <div class="head"><span class="conn" id="conn" title="กำลังเชื่อมต่อ"></span><b>ผู้ช่วย AI</b>' +
    '    <button id="reset" title="เริ่มบทสนทนาใหม่">ล้างแชต</button><button id="close" aria-label="ปิด">✕</button></div>' +
    '  <form class="keyform" id="keyform" hidden>' +
    '    <label>API key ของผู้ช่วย<input id="key" type="password" autocomplete="off" required></label>' +
    '    <button class="btn send" type="submit">เชื่อมต่อ</button>' +
    '  </form>' +
    '  <div class="agents" id="agents" hidden aria-label="ระบบที่ผู้ช่วยเข้าถึงได้"></div>' +
    '  <div class="body" id="body"></div>' +
    '  <form class="foot" id="foot">' +
    '    <textarea id="input" placeholder="พิมพ์สิ่งที่ต้องการ แล้วกด Enter" aria-label="ข้อความ"></textarea>' +
    '    <button class="btn mic" id="mic" type="button" hidden aria-pressed="false"' +
    '      aria-label="พูดแทนการพิมพ์" title="กดแล้วพูด ข้อความจะขึ้นในช่องพิมพ์ (กดอีกครั้งเพื่อหยุด)">🎤</button>' +
    '    <button class="btn send" id="send" type="submit">ส่ง</button>' +
    '  </form>' +
    '</section>';

  var $ = function (id) { return root.getElementById(id); };
  var panel = $("panel"), body = $("body");

  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  // มาร์กดาวน์แบบง่าย: ตาราง, รายการ, ตัวหนา (escape HTML ก่อนเสมอ กันสคริปต์จากข้อมูลระบบ)
  function md(text) {
    var lines = esc(text).split("\n"), out = [], i = 0;
    var inline = function (s) { return s.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>"); };
    while (i < lines.length) {
      var l = lines[i];
      if (/^\s*\|.*\|\s*$/.test(l)) {
        var rows = [];
        while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(lines[i++]);
        var cells = function (r) { return r.trim().replace(/^\||\|$/g, "").split("|").map(function (c) { return inline(c.trim()); }); };
        var html = "<table>", first = true;
        rows.forEach(function (r) {
          if (/^\s*\|[\s:\-|]+\|\s*$/.test(r)) return;
          var tag = first ? "th" : "td"; first = false;
          html += "<tr>" + cells(r).map(function (c) { return "<" + tag + ">" + c + "</" + tag + ">"; }).join("") + "</tr>";
        });
        out.push(html + "</table>");
        continue;
      }
      if (/^\s*[-*•]\s+/.test(l)) {
        var items = [];
        while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) items.push("<li>" + inline(lines[i++].replace(/^\s*[-*•]\s+/, "")) + "</li>");
        out.push("<ul>" + items.join("") + "</ul>");
        continue;
      }
      if (l.trim()) out.push("<p>" + inline(l) + "</p>");
      i++;
    }
    return out.join("");
  }

  function add(cls, html) {
    var d = document.createElement("div");
    d.className = cls;
    d.innerHTML = html;
    body.appendChild(d);
    body.scrollTop = body.scrollHeight;
    return d;
  }

  function setBusy(b) {
    state.busy = b;
    var s = $("send");                       // ระหว่างทำงาน ปุ่มส่งกลายเป็นปุ่มยกเลิก
    s.disabled = !state.ready;
    s.textContent = b ? "ยกเลิก" : "ส่ง";
    s.title = b ? "ยกเลิกคำสั่งที่กำลังทำ" : "";
    s.classList.toggle("stop", b);
    $("input").disabled = b;
    $("mic").disabled = b;
    if (b) stopVoice(true);
  }

  // ------------------------------------------------------------ สั่งด้วยเสียง (speech to text)
  // ใช้ Web Speech API ของเบราว์เซอร์ (Chrome, Edge, Safari) แปลงเสียงพูดเป็นข้อความในช่องพิมพ์ทันทีที่พูด
  // ไม่ส่งเอง: ผู้ใช้ตรวจหรือแก้ข้อความก่อนกดส่ง (เสียงอาจถูกแปลงผิด เช่น ชื่อบัญชีหรือจำนวนเงิน)
  // ใช้ได้เมื่อ: เบราว์เซอร์รองรับ (Firefox ยังไม่รองรับ), หน้าเว็บเป็น https หรือ localhost,
  // และหน้าของระบบไม่ได้ปิดไมโครโฟนด้วย Permissions-Policy (nginx กลางใน Backend/embed เปิดให้แล้ว)
  // ไม่เข้าเงื่อนไข = ไม่แสดงปุ่มไมค์ ภาษาเปลี่ยนได้ด้วย data-lang ใน <script> (ค่าเริ่มต้น th-TH)
  // Chrome และ Edge ส่งเสียงไปแปลงที่เซิร์ฟเวอร์ของผู้ผลิตเบราว์เซอร์ (ไม่ผ่าน backend ของผู้ช่วย)
  var Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  var voice = { rec: null, base: "" };
  var VOICE_ERR = {
    "not-allowed": "ยังใช้ไมโครโฟนไม่ได้ กรุณาอนุญาตไมโครโฟนให้หน้านี้ในเบราว์เซอร์ แล้วกดไมค์อีกครั้ง",
    "service-not-allowed": "เบราว์เซอร์นี้ไม่อนุญาตให้แปลงเสียงเป็นข้อความ พิมพ์แทนได้เลย",
    "audio-capture": "ไม่พบไมโครโฟน ตรวจว่าเสียบไมโครโฟนแล้ว หรือพิมพ์แทนได้เลย",
    "network": "แปลงเสียงเป็นข้อความไม่ได้ เพราะต่ออินเทอร์เน็ตไม่ได้ พิมพ์แทนได้เลย",
    "language-not-supported": "เบราว์เซอร์นี้ยังแปลงเสียงภาษานี้ไม่ได้ พิมพ์แทนได้เลย",
    "no-speech": "ไม่ได้ยินเสียงพูด กดไมค์แล้วลองพูดอีกครั้ง",
  };

  function micAllowed() {
    if (!Recognition || !window.isSecureContext) return false;
    var policy = document.permissionsPolicy || document.featurePolicy;
    try { return !policy || policy.allowsFeature("microphone"); } catch (e) { return true; }
  }

  function setMic(on) {
    var m = $("mic");
    m.classList.toggle("on", on);
    m.setAttribute("aria-pressed", on ? "true" : "false");
    m.setAttribute("aria-label", on ? "หยุดฟัง" : "พูดแทนการพิมพ์");
    $("input").placeholder = on ? "กำลังฟัง พูดได้เลย..." : "พิมพ์สิ่งที่ต้องการ แล้วกด Enter";
  }

  function startVoice() {
    if (voice.rec || state.busy) return;
    var input = $("input"), rec = new Recognition();
    rec.lang = ds.lang || "th-TH";
    rec.interimResults = true;      // แสดงคำที่กำลังพูดทันที แล้วค่อยแทนด้วยผลสุดท้าย
    rec.continuous = true;          // พูดได้หลายประโยค จนกว่าจะกดหยุดหรือเงียบไปนาน
    rec.maxAlternatives = 1;
    var typed = input.value.replace(/\s+$/, "");
    voice.base = typed ? typed + " " : "";          // ต่อท้ายข้อความที่พิมพ์ไว้แล้ว
    rec.onresult = function (e) {
      if (voice.rec !== rec) return;                // ผลที่มาช้าหลังหยุดฟังแล้ว: ไม่เขียนทับ
      var text = "";
      for (var i = 0; i < e.results.length; i++) text += e.results[i][0].transcript;
      input.value = voice.base + text.replace(/^\s+/, "");
      input.scrollTop = input.scrollHeight;
    };
    rec.onerror = function (e) {
      if (voice.rec !== rec || e.error === "aborted") return;
      add(e.error === "no-speech" ? "sys" : "err", esc(VOICE_ERR[e.error] || "แปลงเสียงเป็นข้อความไม่สำเร็จ พิมพ์แทนได้เลย"));
    };
    rec.onend = function () {
      if (voice.rec !== rec) return;
      voice.rec = null;
      setMic(false);
      if (!state.busy) input.focus();
    };
    voice.rec = rec;
    setMic(true);
    try { rec.start(); } catch (ex) {
      voice.rec = null;
      setMic(false);
      add("err", esc(VOICE_ERR["service-not-allowed"]));
    }
  }

  // now = หยุดทันทีและทิ้งเสียงที่ยังแปลงไม่เสร็จ (ใช้ตอนส่ง พิมพ์เอง หรือปิดหน้าต่าง)
  // ไม่ใช่ now = รอผลของคำสุดท้ายก่อน แล้ว onend จึงคืนปุ่มเป็นปกติ
  function stopVoice(now) {
    var rec = voice.rec;
    if (!rec) return;
    if (!now) { try { rec.stop(); } catch (e) { /* หยุดไปแล้ว */ } return; }
    voice.rec = null;
    setMic(false);
    try { rec.abort(); } catch (e) { /* หยุดไปแล้ว */ }
  }

  // ------------------------------------------------------------ WebSocket
  function wsUrl() {
    return API.replace(/^http/, "ws") + "/ws?tenant=" + encodeURIComponent(TENANT) +
      "&key=" + encodeURIComponent(state.key || "");
  }

  function setConn(on, title) {
    $("conn").className = "conn" + (on ? " on" : "");
    $("conn").title = title;
    state.ready = on;
    setBusy(state.busy);
  }

  function connect() {
    if (!state.key) { show(); return; }
    if (state.ws) return;
    var ws;
    try { ws = new WebSocket(wsUrl()); } catch (e) { setConn(false, "เชื่อมต่อไม่ได้"); return; }
    state.ws = ws;
    setConn(false, "กำลังเชื่อมต่อ");
    ws.onopen = function () { state.retry = 0; hello(); };
    ws.onmessage = function (ev) {
      var m; try { m = JSON.parse(ev.data); } catch (e) { return; }
      onEvent(m);
    };
    ws.onclose = function (ev) {
      if (state.ws !== ws) return;
      state.ws = null;
      setConn(false, "หลุดการเชื่อมต่อ");
      Object.keys(state.waiting).forEach(function (id) {
        state.waiting[id].reject(new Error("การเชื่อมต่อหลุด กรุณาลองใหม่"));
      });
      state.waiting = {};
      if (ev.code === 4401 || ev.code === 4403) {     // key ผิด / เว็บไม่ได้รับอนุญาต: ไม่ต่อใหม่
        if (!ds.key) { state.key = ""; save("key", ""); show(); }
        return;
      }
      var delay = Math.min(30000, 1000 * Math.pow(2, state.retry++));
      setTimeout(connect, delay);
    };
  }

  function raw(msg) {
    if (state.ws && state.ws.readyState === 1) state.ws.send(JSON.stringify(msg));
  }

  function request(msg) {
    return new Promise(function (resolve, reject) {
      if (!state.ws || state.ws.readyState !== 1) { reject(new Error("ยังไม่ได้เชื่อมต่อผู้ช่วย")); return; }
      msg.req_id = "r" + (++state.seq);
      state.waiting[msg.req_id] = { resolve: resolve, reject: reject };
      raw(msg);
    });
  }

  function hello() {
    var token = getToken();
    if (!token) return;
    request({ type: "hello", user_token: token }).then(function () {}, function () {});
  }

  function onEvent(m) {
    if (m.type === "call") { hostFetch(m).then(function (res) {
      raw({ type: "call_result", call_id: m.call_id, status: res.status, body: res.body });
    }); return; }
    if (m.type === "status") {
      if (state.status) state.status.innerHTML = '<span class="dots">' + esc(m.text) + "</span>";
      return;
    }
    if (m.type === "action") {
      if (state.trail) addStep(state.trail, m);
      return;
    }
    if (m.type === "ui") {
      if (m.phase === "done") state.uiDone++;
      runUi(m.steps, m.phase);
      return;
    }
    if (m.type === "ready") { setConn(true, "เชื่อมต่อแล้ว"); renderAgents(m.agents); showExample(); }
    if (m.type === "linked") renderAgents(m.agents);
    if (m.type === "error" && !m.req_id) { add("err", esc(m.detail || "เกิดข้อผิดพลาด")); return; }
    var w = m.req_id && state.waiting[m.req_id];
    if (!w) return;
    delete state.waiting[m.req_id];
    if (m.type === "error") {
      var err = new Error(m.detail || "เกิดข้อผิดพลาด"); err.status = m.status; w.reject(err);
    } else w.resolve(m);
  }

  // งานที่ผู้ช่วยขอให้หน้าเว็บนี้เรียก API ของระบบนี้แทนเซิร์ฟเวอร์ (ใช้ cookie/session ของผู้ใช้)
  async function hostFetch(c) {
    // รับเฉพาะ path ภายในเว็บนี้ (กันการถูกสั่งให้ส่ง token ไปเว็บอื่น)
    if (typeof c.path !== "string" || !/^\/(?!\/)/.test(c.path) || c.path.indexOf("\\") !== -1) {
      return { status: 400, body: { message: "path ไม่ถูกต้อง" } };
    }
    var method = String(c.method || "GET").toUpperCase();
    var url = new URL(c.path, location.origin);
    Object.keys(c.query || {}).forEach(function (k) { url.searchParams.set(k, c.query[k]); });
    if (url.origin !== location.origin) return { status: 400, body: { message: "origin ไม่ถูกต้อง" } };
    var req = state.hostReq || {}, headers = {};
    Object.keys(req.headers || {}).forEach(function (k) { headers[k] = req.headers[k]; });
    if (req.auth) {                         // ไม่ตั้ง = ใช้ cookie ของหน้าเว็บอย่างเดียว
      var tok = getToken();
      if (tok) headers[req.auth.header] = (req.auth.prefix || "") + tok;
    }
    if (req.csrf) {
      var csrf = readSource(req.csrf);
      if (csrf) headers[req.csrf.header] = csrf;
    }
    var opts = { method: method, credentials: "same-origin", headers: headers };
    if (c.body !== null && c.body !== undefined && method !== "GET") {
      var formVal = function (v) {
        return typeof v === "object" && v !== null ? JSON.stringify(v) : String(v);
      };
      if (c.format === "multipart") {
        var fd = new FormData();   // เบราว์เซอร์ใส่ Content-Type พร้อม boundary ให้เอง
        Object.keys(c.body).forEach(function (k) { fd.append(k, formVal(c.body[k])); });
        opts.body = fd;
      } else if (c.format === "form") {
        var sp = new URLSearchParams();
        Object.keys(c.body).forEach(function (k) { sp.append(k, formVal(c.body[k])); });
        opts.body = sp;
      } else {
        opts.headers["Content-Type"] = "application/json";
        opts.body = JSON.stringify(c.body);
      }
    }
    try {
      var r = await fetch(url.toString(), opts);
      var text = await r.text(), data = text;
      try { data = text ? JSON.parse(text) : {}; } catch (e) {}
      return { status: r.status, body: data };
    } catch (e) {
      return { status: 503, body: { message: "เรียกระบบหลักไม่สำเร็จ: " + e.message } };
    }
  }

  // ---------------------------------------------------------- ระบบที่เข้าถึงได้
  function renderAgents(list) {
    state.agents = list || [];
    var box = $("agents");
    box.innerHTML = "";
    box.hidden = state.agents.length < 2;
    state.agents.forEach(function (a) {
      var chip = document.createElement("span");
      chip.className = "chip" + (a.linked ? "" : " off");
      chip.textContent = (a.linked ? "✓ " : "+ ") + a.title;
      if (!a.linked && a.can_login) {
        chip.title = "ผูกบัญชี " + a.title;
        chip.tabIndex = 0;
        chip.setAttribute("role", "button");
        var open = function () { renderLink(a); };
        chip.addEventListener("click", open);
        chip.addEventListener("keydown", function (e) { if (e.key === "Enter") open(); });
      } else chip.title = a.linked ? "เชื่อมต่อแล้ว" : "ยังไม่ได้เชื่อมต่อ";
      box.appendChild(chip);
    });
  }

  // ฟอร์มผูกบัญชีระบบอื่น (auth กลาง): รหัสผ่านส่งไปล็อกอินระบบนั้นครั้งเดียว ผู้ช่วยเก็บแค่ token
  function renderLink(a) {
    var box = add("card link",
      '<div class="tag">ผูกบัญชี ' + esc(a.title) + "</div>" +
      "<div>ล็อกอินด้วยบัญชีของระบบนี้ เพื่อให้ผู้ช่วยทำรายการแทนคุณได้</div>" +
      '<label>ชื่อผู้ใช้หรืออีเมล<input class="u" autocomplete="username"></label>' +
      '<label>รหัสผ่าน<input class="p" type="password" autocomplete="current-password"></label>' +
      '<div class="row"><button class="btn cancel">ปิด</button><button class="btn ok">เข้าสู่ระบบ</button></div>');
    var ok = box.querySelector(".ok"), cancel = box.querySelector(".cancel");
    var u = box.querySelector(".u"), p = box.querySelector(".p");
    u.focus();
    cancel.addEventListener("click", function () { box.remove(); });
    var submit = async function () {
      if (!u.value.trim() || !p.value) return;
      ok.disabled = cancel.disabled = true;
      try {
        await request({ type: "link", agent: a.name, username: u.value.trim(), password: p.value });
        box.innerHTML = '<div class="tag">✓ ผูกบัญชี ' + esc(a.title) + " แล้ว ลองสั่งงานอีกครั้งได้เลย</div>";
      } catch (ex) {
        ok.disabled = cancel.disabled = false;
        p.value = "";
        var e = box.querySelector(".err") || box.appendChild(document.createElement("div"));
        e.className = "err"; e.textContent = ex.message;
      }
    };
    ok.addEventListener("click", submit);
    p.addEventListener("keydown", function (e) { if (e.key === "Enter") submit(); });
  }

  // ------------------------------------------------------- รายการ action ในแชต
  // ข้อมูลทุกช่องมาจากโค้ดฝั่งเซิร์ฟเวอร์ (ActionStep) ไม่ใช่ข้อความจากโมเดล ใส่ด้วย textContent เสมอ
  var PHASE_TH = { read: "อ่าน", pending: "รอยืนยัน", done: "ทำแล้ว", failed: "ไม่สำเร็จ" };

  function newTrail(parent, before) {
    var t = document.createElement("div");
    t.className = "trail";
    t.hidden = true;
    t.setAttribute("role", "list");
    t.setAttribute("aria-label", "สิ่งที่ผู้ช่วยทำกับระบบ");
    parent.insertBefore(t, before || null);
    return t;
  }

  function span(cls, text) {
    var e = document.createElement("span");
    e.className = cls;
    e.textContent = text;
    return e;
  }

  function addStep(trail, s) {
    var row = document.createElement("div");
    row.className = "step";
    row.setAttribute("role", "listitem");
    var destructive = s.risk === "destructive";
    var badge = PHASE_TH[s.phase] || s.phase;
    if (destructive && s.phase === "pending") badge = "รอยืนยันการลบ";
    if (destructive && s.phase === "done") badge = "ลบแล้ว";
    row.appendChild(span("badge " + s.phase + (destructive ? " destructive" : ""), badge));
    row.appendChild(span("where", s.agent_title || s.agent || ""));
    var what = "· " + (s.label || s.action || "");
    if (s.target) what += " “" + s.target + "”";
    if (s.detail) what += " — " + s.detail;
    row.appendChild(span("what", what));
    // ระบบที่ฝัง widget: กดเพื่อชี้ตำแหน่งบนหน้าจออีกครั้ง
    if (Array.isArray(s.ui) && s.ui.length && s.phase !== "failed") {
      var look = document.createElement("button");
      look.type = "button";
      look.className = "look";
      look.textContent = "ดูบนหน้าจอ";
      look.addEventListener("click", function () {
        uiRun++;
        clearSpot();
        runUi(s.ui, s.phase === "pending" ? "pending" : "read");
      });
      row.appendChild(look);
    }
    if (s.request) row.appendChild(span("req", s.request));
    trail.appendChild(row);
    trail.hidden = false;
    body.scrollTop = body.scrollHeight;
  }

  // คำตอบจากเซิร์ฟเวอร์มีรายการครบ (ใช้แทนสิ่งที่ได้ระหว่างทาง เผื่อมีเหตุการณ์ตกหล่น)
  function fillTrail(trail, list) {
    if (!trail) return;
    if (Array.isArray(list)) {
      trail.innerHTML = "";
      list.forEach(function (s) { addStep(trail, s); });
    }
    if (!trail.childElementCount) trail.remove();
  }

  // ----------------------------------------------------------------- chat
  async function send(text) {
    add("msg me", esc(text));
    var trail = state.trail = newTrail(body);
    state.status = add("sys", '<span class="dots">กำลังคิด</span>');
    setBusy(true);
    try {
      var msg = { type: "chat", message: text, session_id: state.session || null };
      var job = request(msg);
      state.chatReq = msg.req_id;
      state.sentAt = Date.now();
      var d = await job;
      if (d.type === "stopped") {
        state.status.remove();
        fillTrail(trail);                         // เก็บสิ่งที่อ่านไปแล้วก่อนยกเลิกไว้ให้เห็น
        add("sys", "ยกเลิกคำสั่งแล้ว ไม่มีการเปลี่ยนแปลง");
        return;
      }
      state.session = d.session_id;
      save("session", state.session);
      state.status.remove();
      fillTrail(trail, d.actions);
      var who = d.agent_title && state.agents.length > 1 ? '<div class="who">' + esc(d.agent_title) + "</div>" : "";
      add("msg bot", who + md(d.reply || ""));
      if (d.pending_action) renderConfirm(d.pending_action);
      if (d.link_required) {
        if (d.link_required.can_login) renderLink(d.link_required);
        else add("sys", "ระบบนี้ผูกบัญชีผ่านผู้ช่วยไม่ได้ กรุณาติดต่อผู้ดูแลระบบ");
      }
    } catch (ex) {
      state.status.remove();
      fillTrail(trail);
      add("err", esc(ex.message));
    } finally {
      state.status = null;
      state.trail = null;
      state.chatReq = null;
      setBusy(false);
      if (state.nextPage) flushPage();
      $("input").focus();
    }
  }

  // กดปุ่มซ้ำระหว่างทำงาน = ยกเลิก: หน้าจอหยุดรอทันที และบอกเซิร์ฟเวอร์ให้หยุดเรียกโมเดล
  // (แชตยังไม่แก้ข้อมูลจนกว่าจะกดยืนยัน คำตอบที่มาถึงช้ากว่าการยกเลิกจะถูกทิ้ง)
  function stopChat() {
    var id = state.chatReq, w = id && state.waiting[id];
    if (!w || Date.now() - state.sentAt < 400) return;    // กันดับเบิลคลิกตอนส่งกลายเป็นยกเลิก
    delete state.waiting[id];
    raw({ type: "stop", target: id });
    uiRun++;
    clearSpot();
    w.resolve({ type: "stopped" });
  }

  // ป๊อปอัปยืนยัน: ข้อความ summary สร้างจากโค้ดฝั่งเซิร์ฟเวอร์ ไม่ใช่จากโมเดล
  function renderConfirm(pa) {
    var destructive = pa.risk === "destructive";
    var box = add("card" + (destructive ? " destructive" : ""),
      '<div class="tag">' + (destructive ? "ต้องยืนยัน · ลบแล้วย้อนกลับไม่ได้" : "ต้องยืนยันก่อนทำรายการ") + "</div>" +
      "<div>" + esc(pa.summary) + "</div>" +
      '<div class="row"><button class="btn cancel">ยกเลิก</button>' +
      '<button class="btn ok">' + (destructive ? "ยืนยันการลบ" : "ยืนยัน") + "</button></div>");
    var ok = box.querySelector(".ok"), cancel = box.querySelector(".cancel");
    var done = function (msg, isErr) {
      ok.remove(); cancel.remove();
      box.querySelector(".row").innerHTML = '<span class="' + (isErr ? "tag" : "") + '">' + esc(msg) + "</span>";
    };
    ok.addEventListener("click", async function () {
      ok.disabled = cancel.disabled = true;
      state.confirming = true;
      var trail = state.trail = newTrail(box, box.querySelector(".row"));
      state.status = add("sys", '<span class="dots">กำลังทำรายการ</span>');
      var shownBefore = state.uiDone;
      try {
        var d = await request({ type: "confirm", action_id: pa.id });
        fillTrail(trail, d.actions);
        done("✓ " + d.message);
        // เซิร์ฟเวอร์พาไปดูผลแล้ว = หน้าจออัปเดตแล้ว ไม่ต้องรีเฟรช
        if ((d.agent || pa.agent) === state.hostAgent && state.uiDone === shownBefore) hostChanged(box, pa);
      }
      catch (ex) { fillTrail(trail); done("ทำไม่สำเร็จ: " + ex.message, true); }
      finally {
        if (state.status) state.status.remove();
        state.status = null;
        state.trail = null;
        state.confirming = false;
        if (state.nextPage) flushPage();
      }
    });
    cancel.addEventListener("click", async function () {
      ok.disabled = cancel.disabled = true;
      try { await request({ type: "cancel", action_id: pa.id }); } catch (ex) {}
      done("ยกเลิกแล้ว ไม่มีการเปลี่ยนแปลง");
    });
    setTimeout(function () {
      if (ok.isConnected) done("หมดเวลายืนยันแล้ว กรุณาสั่งใหม่", true);
    }, (pa.expires_in || 300) * 1000);
  }

  // ข้อมูลของระบบที่ฝัง widget เปลี่ยนแล้ว แต่หน้าเว็บอาจยังแสดงของเดิม
  // - หน้าเว็บที่อัปเดตตัวเองได้: ฟัง "ai-assistant:changed" แล้วเรียก event.preventDefault()
  // - ไม่มีใครรับ: แสดงปุ่มรีเฟรชหน้า (เก็บข้อความแชตไว้ ไม่ให้หายตอนโหลดใหม่)
  function hostChanged(box, pa) {
    var ev = new CustomEvent("ai-assistant:changed", {
      cancelable: true, detail: { agent: state.hostAgent, tool: pa.tool, risk: pa.risk },
    });
    if (!window.dispatchEvent(ev)) return;
    var btn = document.createElement("button");
    btn.className = "btn";
    btn.textContent = "รีเฟรชหน้าเพื่อดูข้อมูลล่าสุด";
    btn.addEventListener("click", function () {
      btn.remove();
      save("transcript", body.innerHTML);
      location.reload();
    });
    box.querySelector(".row").appendChild(btn);
  }

  function restoreTranscript() {
    var html = load("transcript");
    if (!html) return;
    save("transcript", "");
    body.innerHTML = html;
    // ปุ่มของกล่องยืนยันที่ค้างอยู่ใช้ต่อไม่ได้หลังโหลดหน้าใหม่
    Array.prototype.forEach.call(body.querySelectorAll(".card .btn, .step .look"), function (b) { b.remove(); });
    body.scrollTop = body.scrollHeight;
  }

  // ------------------------------------------------- พาไปดูบนหน้าจอ (ข้อความ "ui")
  // ทำทีละขั้นตามลำดับที่ได้รับ: navigate = เปลี่ยนหน้า, highlight = เลื่อนไปหา + กรอบ + คำอธิบาย + เคอร์เซอร์ชี้
  var uiQueue = Promise.resolve();
  var uiRun = 0;                  // เพิ่มเมื่อผู้ใช้ยกเลิก: ขั้นที่ค้างในคิวของงานเดิมไม่ต้องทำต่อ
  var spot = null;
  var reduceMotion = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  var CURSOR_SVG = '<svg viewBox="0 0 24 24" width="28" height="28" aria-hidden="true">' +
    '<path d="M4 2l16 9.5-7 1.6-3.6 6.9z" fill="#fff" stroke="#1d2421" stroke-width="1.6" stroke-linejoin="round"/></svg>';

  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

  function runUi(steps, phase) {
    var run = uiRun, list = Array.isArray(steps) ? steps : [];
    for (var i = 0; i < list.length; i++) {
      var s = list[i];
      if (s && s.do === "navigate" && s.reload) {       // เว็บที่ไม่ใช่ SPA: ขั้นที่เหลือไปทำบนหน้าใหม่
        planPage(s.path, list.slice(i + 1), phase, run);
        return;
      }
      queueStep(s, phase, run);
    }
  }

  function queueStep(s, phase, run) {
    uiQueue = uiQueue.then(function () {
      if (run !== uiRun) return;
      if (s && s.do === "navigate") return goTo(s.path);
      if (s && s.do === "highlight") return spotlight(s, phase, run);
    }).catch(function () {});
  }

  // path ภายในเว็บนี้เท่านั้น (เหมือน hostFetch) คืน URL หรือ null
  function localUrl(path) {
    if (typeof path !== "string" || !/^\/(?!\/)/.test(path) || path.indexOf("\\") !== -1) return null;
    var url = new URL(path, location.origin);
    return url.origin === location.origin ? url : null;
  }

  // โหลดหน้าใหม่ไม่ได้ระหว่างที่งานยังทำอยู่ (งานวิ่งผ่าน WebSocket ของหน้านี้) จึงรอให้งานเสร็จก่อน
  function planPage(path, rest, phase, run) {
    var url = localUrl(path);
    if (!url) return;
    if (url.pathname + url.search === location.pathname + location.search) {
      rest.forEach(function (s) { queueStep(s, phase, run); });     // อยู่หน้านั้นแล้ว ทำต่อได้เลย
      return;
    }
    state.nextPage = { path: url.pathname + url.search + url.hash, rest: rest, phase: phase, run: run };
    if (!state.busy && !state.confirming) flushPage();
  }

  function flushPage() {
    uiQueue = uiQueue.then(function () {             // ให้ขั้นก่อนหน้า (เช่น ไฮไลต์) แสดงจบก่อน
      var p = state.nextPage;
      state.nextPage = null;
      if (!p || p.run !== uiRun || userIsEditing()) return;
      var ev = new CustomEvent("ai-assistant:navigate", {
        cancelable: true, detail: { path: p.path, reload: true },
      });
      if (!window.dispatchEvent(ev)) return;          // หน้าเว็บเปลี่ยนหน้าเอง
      save("transcript", body.innerHTML);
      save("nextSteps", JSON.stringify({ steps: p.rest, phase: p.phase }));
      location.assign(p.path);
    }).catch(function () {});
  }

  // หลังโหลดหน้าใหม่: ทำขั้นที่เหลือต่อ (เช่น ไฮไลต์รายการที่เพิ่งสร้าง)
  function resumeSteps() {
    var raw = load("nextSteps");
    if (!raw) return;
    save("nextSteps", "");
    try {
      var p = JSON.parse(raw);
      runUi(p.steps, p.phase);
    } catch (e) {}
  }

  // ผู้ใช้กำลังพิมพ์อยู่ในหน้าระบบ (ไม่ใช่ในแชต) ห้ามย้ายหน้าทับงานที่ยังไม่บันทึก
  function userIsEditing() {
    var a = document.activeElement;
    if (!a || a === host || a === document.body) return false;
    return a.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName);
  }

  async function goTo(path) {
    var url = localUrl(path);
    if (!url) return;
    if (url.pathname + url.search === location.pathname + location.search) return;
    if (userIsEditing()) return;
    clearSpot();
    var ev = new CustomEvent("ai-assistant:navigate", {
      cancelable: true, detail: { path: url.pathname + url.search + url.hash },
    });
    if (window.dispatchEvent(ev)) {
      // SPA ส่วนใหญ่ (history / react-router) ฟัง popstate: เปลี่ยน URL แล้วแจ้งให้ router อ่านใหม่ โดยไม่โหลดหน้า
      // (โหลดหน้าใหม่ไม่ได้ เพราะงานของผู้ช่วยยังทำอยู่ผ่าน WebSocket ของหน้านี้)
      var cur = history.state && typeof history.state === "object" ? history.state : {};
      var st = { usr: null, key: Math.random().toString(36).slice(2, 10),
                 idx: (typeof cur.idx === "number" ? cur.idx : 0) + 1 };
      history.pushState(st, "", url.toString());
      window.dispatchEvent(new PopStateEvent("popstate", { state: st }));
    }
    await sleep(400);
  }

  function findEl(selector, wait) {
    return new Promise(function (resolve) {
      var t0 = Date.now();
      (function poll() {
        var el = null;
        try { el = document.querySelector(selector); } catch (e) { resolve(null); return; }
        if (el && el.getClientRects().length) { resolve(el); return; }
        if (Date.now() - t0 >= wait) { resolve(null); return; }
        setTimeout(poll, 150);
      })();
    });
  }

  function clearSpot() {
    if (!spot) return;
    cancelAnimationFrame(spot.raf);
    clearTimeout(spot.timer);
    document.removeEventListener("pointerdown", clearSpot, true);
    spot.nodes.forEach(function (n) { n.remove(); });
    spot = null;
  }

  async function spotlight(s, phase, run) {
    var wait = typeof s.wait === "number" ? Math.max(0, Math.min(s.wait, 15000)) : 5000;
    var el = await findEl(String(s.selector), wait);
    if (!el || run !== uiRun) return;   // ไม่อยู่บนหน้าจอ (เช่น ถูกลบไปแล้ว) หรือผู้ใช้ยกเลิกระหว่างรอ
    clearSpot();
    el.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "center", inline: "center" });

    var tone = s.tone === "danger" ? " danger" : "";
    var ring = document.createElement("div"); ring.className = "spot" + tone;
    var tip = document.createElement("div"); tip.className = "spot-tip" + tone;
    tip.textContent = s.text || ""; tip.hidden = !s.text;
    var cursor = document.createElement("div"); cursor.className = "spot-cursor"; cursor.innerHTML = CURSOR_SVG;
    root.appendChild(ring); root.appendChild(tip); root.appendChild(cursor);

    var f = $("fab").getBoundingClientRect();
    var from = f.width ? { x: f.left + f.width / 2, y: f.top + f.height / 2 }
                       : { x: innerWidth - 40, y: innerHeight - 40 };
    var t0 = performance.now(), FLY = reduceMotion ? 0 : 900, tapped = false;
    var me = spot = { nodes: [ring, tip, cursor], raf: 0, timer: 0 };

    // ตามองค์ประกอบทุกเฟรม (หน้ายังเลื่อนอยู่ / layout ขยับ) เคอร์เซอร์บินจากปุ่มแชตไปที่เป้าหมาย
    function frame(now) {
      if (spot !== me) return;
      if (!el.isConnected) { clearSpot(); return; }
      var r = el.getBoundingClientRect(), pad = 6;
      ring.style.left = (r.left - pad) + "px"; ring.style.top = (r.top - pad) + "px";
      ring.style.width = (r.width + pad * 2) + "px"; ring.style.height = (r.height + pad * 2) + "px";
      if (s.text) {
        var tw = tip.offsetWidth, th = tip.offsetHeight;
        var below = r.bottom + pad + 8 + th < innerHeight;
        tip.style.left = Math.max(8, Math.min(r.left, innerWidth - tw - 8)) + "px";
        tip.style.top = (below ? r.bottom + pad + 8 : Math.max(8, r.top - pad - 8 - th)) + "px";
      }
      var to = { x: r.left + Math.min(r.width / 2, 48), y: r.top + Math.min(r.height / 2, 24) };
      var p = FLY ? Math.min(1, (now - t0) / FLY) : 1;
      var e = 1 - Math.pow(1 - p, 3);
      cursor.style.transform = "translate(" + (from.x + (to.x - from.x) * e - 5) + "px," +
                                              (from.y + (to.y - from.y) * e - 3) + "px)";
      if (p >= 1 && !tapped) { tapped = true; ring.classList.add("tap"); }
      me.raf = requestAnimationFrame(frame);
    }
    me.raf = requestAnimationFrame(frame);
    // หายเองหลังผ่านไปสักพัก หรือเมื่อผู้ใช้คลิกที่ใดก็ได้ (ตอนรอยืนยันค้างไว้นานกว่า ให้ผู้ใช้ดูประกอบ)
    me.timer = setTimeout(clearSpot, phase === "pending" ? 20000 : 7000);
    setTimeout(function () { if (spot === me) document.addEventListener("pointerdown", clearSpot, true); }, 0);
    await sleep(FLY + 300);       // ให้ผู้ใช้เห็นก่อนขั้นต่อไป
  }

  // ------------------------------------------------------------- สถานะหน้าจอ
  function show() {
    var token = getToken(), logged = !!token;
    if (token !== state.lastToken) {        // เปลี่ยนผู้ใช้/ออกจากระบบหลัก: เริ่มบทสนทนาใหม่
      if (state.lastToken) { body.innerHTML = ""; state.session = ""; save("session", ""); }
      state.lastToken = token;
      if (logged) hello();
    }
    // ใช้ session ของระบบหลัก: ไม่ได้ล็อกอินระบบหลัก = ไม่แสดงแชต
    $("fab").hidden = !logged;
    if (!logged) panel.hidden = true;
    if (panel.hidden) stopVoice(true);
    var needKey = !state.key;
    $("keyform").hidden = !needKey;
    body.hidden = $("foot").hidden = needKey;
    if (!needKey && logged && !body.childElementCount) {
      state.greeting = add("sys", "พร้อมช่วยแล้ว พิมพ์สิ่งที่ต้องการได้เลย");
      showExample();
    }
  }

  // ตัวอย่างคำสั่งมาจาก sub agent (SubAgent.examples) ของระบบที่ฝัง widget ก่อน แล้วค่อยระบบอื่น
  function showExample() {
    var g = state.greeting;
    if (!g || !g.isConnected || body.lastElementChild !== g) return;
    var list = state.agents.slice().sort(function (a, b) {
      return (b.name === state.hostAgent) - (a.name === state.hostAgent);
    });
    for (var i = 0; i < list.length; i++) {
      var ex = list[i].examples && list[i].examples[0];
      if (ex) { g.textContent = "พร้อมช่วยแล้ว ลองพิมพ์ เช่น “" + ex + "”"; return; }
    }
  }

  $("keyform").addEventListener("submit", function (e) {
    e.preventDefault();
    state.key = $("key").value.trim();
    save("key", state.key);
    $("key").value = "";
    init();
  });

  $("foot").addEventListener("submit", function (e) {
    e.preventDefault();
    if (state.busy) { stopChat(); return; }
    stopVoice(true);                        // ส่งข้อความที่เห็นอยู่ ผลที่มาช้ากว่านี้ไม่เขียนทับช่องพิมพ์
    var t = $("input").value.trim();
    if (!t || !state.ready) return;
    $("input").value = "";
    send(t);
  });
  // พิมพ์หรือแก้เองระหว่างฟัง = หยุดฟัง (ไม่งั้นเสียงที่แปลงต่อจะเขียนทับสิ่งที่พิมพ์)
  $("input").addEventListener("input", function () { stopVoice(true); });
  $("mic").hidden = !micAllowed();
  $("mic").addEventListener("click", function () {
    if (voice.rec) stopVoice(false); else startVoice();
  });
  $("input").addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      $("foot").requestSubmit();
    }
  });

  $("fab").addEventListener("click", function () {
    panel.hidden = !panel.hidden;
    if (panel.hidden) stopVoice(true);
    if (!panel.hidden) (state.key ? $("input") : $("key")).focus();
  });
  $("close").addEventListener("click", function () { stopVoice(true); panel.hidden = true; });
  $("reset").addEventListener("click", function () {
    stopVoice(true);
    body.innerHTML = ""; state.session = ""; save("session", ""); show();
  });

  // ดึงค่าตั้งของ client (ชื่อระบบ, ที่อยู่ของ token ในหน้าเว็บ) แล้วต่อ WebSocket
  var watching = false;
  async function init() {
    if (!state.key) { show(); return; }
    try {
      var r = await fetch(API + "/widget/config/" + encodeURIComponent(TENANT), {
        headers: { "X-API-Key": state.key },
      });
      if (r.ok) {
        var cfg = await r.json();
        state.hostToken = cfg.token || null;
        state.hostReq = cfg.request || null;
        state.hostAgent = cfg.host_agent || null;
        if (cfg.title) root.querySelector(".head b").textContent = "ผู้ช่วย AI · " + cfg.title;
      }
    } catch (e) { /* ใช้รหัสผู้ใช้ชั่วคราวแทน */ }
    state.lastToken = getToken();
    restoreTranscript();
    show();
    connect();
    resumeSteps();
    if (state.hostToken && !watching) {   // ตามการล็อกอิน/ออกจากระบบหลัก (SPA ไม่โหลดหน้าใหม่)
      watching = true;
      setInterval(show, 2000);
    }
  }

  $("fab").hidden = true;
  setBusy(false);
  init();
})();
