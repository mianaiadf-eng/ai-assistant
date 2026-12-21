"""สร้างข้อมูลทดสอบใน Firefly III (บัญชีไทย สกุลเงินบาท หมวดหมู่ งบประมาณ และรายการเดือนนี้)

    .venv\\Scripts\\python agents\\firefly\\seed.py [base_url] [email] [password]

ค่าเริ่มต้นอ่านจาก agents/firefly/embed/.env (FIREFLY_DEMO_EMAIL / FIREFLY_DEMO_PASSWORD)
ล็อกอินผ่านหน้าเว็บแล้วเรียก API ด้วย session + X-CSRF-TOKEN แบบเดียวกับที่ widget ทำ
รันซ้ำได้: ข้ามของที่มีอยู่แล้ว (ตามชื่อ)
"""
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import httpx

ENV = Path(__file__).parent / "embed" / ".env"


def env_value(key: str) -> str:
    if ENV.exists():
        m = re.search(rf"^{key}=(.*)$", ENV.read_text(encoding="utf-8"), re.M)
        if m:
            return m.group(1).strip()
    return ""


BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090").rstrip("/")
EMAIL = sys.argv[2] if len(sys.argv) > 2 else env_value("FIREFLY_DEMO_EMAIL")
PASSWORD = sys.argv[3] if len(sys.argv) > 3 else env_value("FIREFLY_DEMO_PASSWORD")


def csrf(html: str) -> str:
    m = re.search(r'<meta name="csrf-token" content="([^"]+)"', html) or \
        re.search(r'name="_token" value="([^"]+)"', html)
    if not m:
        raise SystemExit("ไม่พบ CSRF token ในหน้าเว็บ")
    return m.group(1)


def login(c: httpx.Client) -> str:
    r = c.get("/login")
    r = c.post("/login", data={"_token": csrf(r.text), "email": EMAIL, "password": PASSWORD})
    home = c.get("/")
    if "/login" in str(home.url):
        raise SystemExit("ล็อกอินไม่สำเร็จ ตรวจอีเมล/รหัสผ่าน")
    return csrf(home.text)


class Api:
    def __init__(self, c: httpx.Client, token: str):
        self.c = c
        self.h = {"X-CSRF-TOKEN": token, "X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}

    def get(self, path, **params):
        r = self.c.get("/api/v1" + path, params=params, headers=self.h)
        r.raise_for_status()
        return r.json()

    def send(self, method, path, body=None):
        r = self.c.request(method, "/api/v1" + path, json={} if body is None else body, headers=self.h)
        if r.status_code >= 400:
            raise SystemExit(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else {}

    def names(self, path, **params) -> dict[str, str]:
        out, page = {}, 1
        while True:
            d = self.get(path, page=page, limit=100, **params)
            for x in d["data"]:
                out[x["attributes"].get("name") or x["attributes"].get("tag") or ""] = x["id"]
            if page >= d["meta"]["pagination"]["total_pages"]:
                return out
            page += 1


def main():
    if not EMAIL or not PASSWORD:
        raise SystemExit("ต้องมีอีเมล/รหัสผ่าน (อาร์กิวเมนต์ หรือ FIREFLY_DEMO_* ใน embed/.env)")
    with httpx.Client(base_url=BASE, follow_redirects=True, timeout=30) as c:
        api = Api(c, login(c))

        # สกุลเงินบาทเป็นหลัก
        api.send("POST", "/currencies/THB/enable")
        api.send("POST", "/currencies/THB/primary")

        # บัญชีสินทรัพย์: เปลี่ยนชื่อบัญชีจากหน้า new-user และใช้เงินบาท
        assets = {x["id"]: x["attributes"] for x in api.get("/accounts", type="asset")["data"]}
        wanted = ["บัญชีกสิกร", "บัญชีออมทรัพย์", "เงินสด"]
        for (aid, attrs), name in zip(sorted(assets.items(), key=lambda kv: int(kv[0])), wanted):
            if attrs["name"] != name or attrs.get("currency_code") != "THB":
                api.send("PUT", f"/accounts/{aid}", {"name": name, "currency_code": "THB"})
        have = api.names("/accounts", type="asset")
        for name in wanted:
            if name not in have:
                api.send("POST", "/accounts", {"name": name, "type": "asset", "account_role": "defaultAsset",
                                               "currency_code": "THB"})
        have = api.names("/accounts", type="asset")

        cats = api.names("/categories")
        for name in ["อาหาร", "เดินทาง", "ค่าบ้าน", "เงินเดือน", "ช้อปปิ้ง"]:
            if name not in cats:
                api.send("POST", "/categories", {"name": name})

        budgets = api.names("/budgets")
        for name, amount in [("ค่าอาหาร", "6000"), ("ค่าเดินทาง", "2000")]:
            if name not in budgets:
                bid = api.send("POST", "/budgets", {"name": name})["data"]["id"]
                first = date.today().replace(day=1)
                nxt = (first + timedelta(days=32)).replace(day=1)
                api.send("POST", f"/budgets/{bid}/limits", {
                    "amount": amount, "currency_code": "THB",
                    "start": first.isoformat(), "end": (nxt - timedelta(days=1)).isoformat()})

        # รายการเดือนนี้ (ข้ามถ้ามีคำอธิบายนี้แล้ว)
        today = date.today()
        existing = {t["attributes"]["transactions"][0]["description"]
                    for t in api.get("/transactions", limit=200)["data"]}
        rows = [
            ("deposit", 1, "เงินเดือน ธ.ค.", "30000", "บริษัท ตัวอย่าง จำกัด", "บัญชีกสิกร", "เงินเดือน", None),
            ("withdrawal", 0, "ข้าวมันไก่", "50", "บัญชีกสิกร", "ร้านข้าวมันไก่", "อาหาร", "ค่าอาหาร"),
            ("withdrawal", 0, "กาแฟ", "65", "เงินสด", "ร้านกาแฟ", "อาหาร", "ค่าอาหาร"),
            ("withdrawal", 1, "BTS ไปทำงาน", "44", "บัญชีกสิกร", "BTS", "เดินทาง", "ค่าเดินทาง"),
            ("withdrawal", 2, "ค่าไฟ", "1200", "บัญชีกสิกร", "การไฟฟ้า", "ค่าบ้าน", None),
            ("withdrawal", 3, "ส้มตำ ไก่ย่าง", "180", "บัญชีกสิกร", "ร้านส้มตำ", "อาหาร", "ค่าอาหาร"),
            ("withdrawal", 4, "เสื้อยืด", "390", "บัญชีกสิกร", "ห้างสรรพสินค้า", "ช้อปปิ้ง", None),
            ("transfer", 5, "โอนเข้าบัญชีออม", "5000", "บัญชีกสิกร", "บัญชีออมทรัพย์", None, None),
        ]
        for ttype, days_ago, desc, amount, src, dst, cat, budget in rows:
            if desc in existing:
                continue
            split = {"type": ttype, "date": (today - timedelta(days=days_ago)).isoformat(),
                     "description": desc, "amount": amount, "currency_code": "THB"}
            split["source_id" if src in have else "source_name"] = have.get(src, src)
            split["destination_id" if dst in have else "destination_name"] = have.get(dst, dst)
            if cat:
                split["category_name"] = cat
            if budget:
                split["budget_name"] = budget
            api.send("POST", "/transactions", {"transactions": [split], "error_if_duplicate_hash": True})

        print("บัญชี:", ", ".join(api.names("/accounts", type="asset")))
        print("รายการ:", len(api.get("/transactions", limit=200)["data"]))


if __name__ == "__main__":
    main()
