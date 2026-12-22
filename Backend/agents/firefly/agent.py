"""sub agent ของ Firefly III (จัดการเงินส่วนตัว) — openapi + skill.md + ui + rules
เอกสารของระบบนี้ (หน้าจอ, selector, วิธีรัน, ข้อมูลทดสอบ): agents/firefly/README.md

ฝัง widget ในหน้า Firefly (host_agent) เรียก API ด้วย session ของผู้ใช้ผ่านหน้าเว็บ (cookie + X-CSRF-TOKEN)
base_url ใช้เมื่อเซิร์ฟเวอร์เรียกเอง (Personal Access Token): AGENT_FIREFLY_BASE_URL ใน .env
"""
from agents.firefly import rules
from agents.firefly.ui import ui
from app.subagent.base import OpenAPI, SubAgent

AGENT = SubAgent(
    name="firefly",
    title="Firefly III (การเงิน)",
    description="จัดการเงินส่วนตัว (Firefly III): บัญชีและยอดเงิน รายรับ รายจ่าย การโอน หมวดหมู่ "
                "งบประมาณ แท็ก บิล กระปุกออมเงิน สรุปการใช้จ่าย",
    keywords=["firefly", "รายจ่าย", "รายรับ", "ใช้เงิน", "ยอดเงิน", "งบประมาณ", "ธุรกรรม",
              "บัญชีธนาคาร", "ค่าใช้จ่าย", "ออมเงิน"],
    base_url="http://localhost:8090",
    auth={"type": "bearer"},          # Personal Access Token (เมื่อเซิร์ฟเวอร์เรียกเอง)
    # widget ในหน้า Firefly: Laravel Passport ตั้ง cookie laravel_token ให้แล้ว API รับ cookie นี้คู่กับ X-CSRF-TOKEN
    # token ของ widget = ค่า CSRF ในหน้า ใช้แยก session ของผู้ใช้ (เปลี่ยนเมื่อล็อกอินใหม่)
    widget={
        "token": {"from": "meta", "name": "csrf-token"},
        "request": {
            "auth": "none",
            "csrf": {"from": "meta", "name": "csrf-token", "header": "X-CSRF-TOKEN"},
            "headers": {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"},
        },
    },
    ui=ui,
    adapt=rules.adapt,
    present=rules.present,
    summarize=rules.summarize,
    prepare=rules.prepare,   # แก้รายการแยกจ่าย: เติมส่วนที่ไม่ได้แตะ, group_title และบัญชีร่วม จาก Firefly
    check=rules.check,       # ปฏิเสธสิ่งที่เติมให้ไม่ได้ (Firefly ลบส่วนที่ไม่ได้อ้างถึง / ส่วนใหม่หายเงียบ)
    examples=[
        "เดือนนี้ใช้เงินไปกับหมวดไหนบ้าง",
        "บันทึกรายจ่าย ข้าวมันไก่ 50 บาท จากบัญชีกสิกร หมวดอาหาร",
        "ยอดเงินในแต่ละบัญชีเหลือเท่าไหร่",
    ],
    openapi=OpenAPI(
        spec="openapi.json",
        search_threshold=40,
        policy={
            # หมวดที่ AI ไม่ควรแตะ: ผู้ใช้/สิทธิ์, ระบบ, webhook, ส่งออก/ลบข้อมูลทั้งหมด, ไฟล์แนบ, กราฟ
            "blocked_tags": [
                "users", "user_groups", "configuration", "webhooks", "data", "preferences",
                "charts", "attachments", "links", "currency_exchange_rates", "about",
            ],
            # อ่านได้อย่างเดียว (แก้ผ่านหน้าเว็บเอง): กฎอัตโนมัติ, รายการประจำ, สกุลเงิน, กลุ่ม
            "readonly_tags": ["rules", "rule_groups", "recurrences", "currencies", "object_groups",
                              "available_budgets"],
            # ลบ journal เดี่ยว ๆ ทำให้รายการที่แยกหลายส่วนเหลือครึ่งเดียว ใช้ deleteTransaction แทน
            "blocked": ["deleteTransactionJournal"],
            # ช่องที่ชื่อเหมือน id แต่เป็นข้อความอิสระของผู้ใช้ ไม่ใช่การอ้างถึงข้อมูลในระบบ (กฎห้ามเดา id ไม่ตรวจ)
            "not_ids": ["external_id", "sepa_ct_id", "sepa_batch_id"],
            # กันบันทึกรายการซ้ำ (ไม่แสดงในกล่องยืนยัน)
            "defaults": {"storeTransaction": {"error_if_duplicate_hash": True}},
            "synonyms": {
                "บัญชี": "account", "ยอดเงิน": "balance", "ยอดคงเหลือ": "balance",
                "รายการ": "transaction", "ธุรกรรม": "transaction", "บันทึก": "store",
                "รายจ่าย": "withdrawal expense", "ค่าใช้จ่าย": "expense", "ใช้เงิน": "expense",
                "รายรับ": "deposit income revenue", "รายได้": "income revenue", "โอน": "transfer",
                "หมวด": "category", "หมวดหมู่": "category", "งบ": "budget", "งบประมาณ": "budget",
                "แท็ก": "tag", "บิล": "bill subscription", "ค่าสมาชิก": "subscription",
                "กระปุก": "piggy bank", "ออมเงิน": "piggy bank", "สรุป": "summary insight",
                "ค้นหา": "search", "แก้": "update", "ลบ": "delete", "สร้าง": "store",
            },
            "labels": {
                # อ่าน
                "listAccount": "ดูรายการบัญชี", "getAccount": "ดูบัญชี",
                "listTransactionByAccount": "ดูรายการเดินบัญชี",
                "listTransaction": "ดูรายการรับจ่าย", "getTransaction": "ดูรายการ",
                "searchTransactions": "ค้นหารายการ", "searchAccounts": "ค้นหาบัญชี",
                "getBasicSummary": "ดูสรุปการเงิน",
                "insightExpenseCategory": "สรุปรายจ่ายตามหมวด", "insightExpenseBudget": "สรุปรายจ่ายตามงบ",
                "insightExpenseExpense": "สรุปรายจ่ายตามร้าน/ผู้รับ", "insightExpenseTotal": "รวมรายจ่าย",
                "insightIncomeCategory": "สรุปรายรับตามหมวด", "insightIncomeTotal": "รวมรายรับ",
                "insightExpenseTag": "สรุปรายจ่ายตามแท็ก",
                "listCategory": "ดูหมวดหมู่", "listTransactionByCategory": "ดูรายการในหมวด",
                "listBudget": "ดูงบประมาณ", "listBudgetLimitByBudget": "ดูวงเงินงบ",
                "listTransactionByBudget": "ดูรายการในงบ", "listTag": "ดูแท็ก",
                "listBill": "ดูบิล", "listPiggyBank": "ดูกระปุกออมเงิน",
                "getAccountsAC": "ค้นชื่อบัญชี", "getCategoriesAC": "ค้นชื่อหมวดหมู่",
                "getBudgetsAC": "ค้นชื่องบประมาณ", "getTagAC": "ค้นชื่อแท็ก", "getBillsAC": "ค้นชื่อบิล",
                "getPiggiesAC": "ค้นชื่อกระปุกออมเงิน", "getTransactionsAC": "ค้นชื่อรายการ",
                "getCurrenciesAC": "ค้นสกุลเงิน",
                # เขียน
                "storeTransaction": "บันทึกรายการ", "updateTransaction": "แก้ไขรายการ",
                "deleteTransaction": "ลบรายการ",
                "storeAccount": "สร้างบัญชี", "updateAccount": "แก้ไขบัญชี", "deleteAccount": "ลบบัญชี",
                "storeCategory": "สร้างหมวดหมู่", "updateCategory": "แก้ไขหมวดหมู่",
                "deleteCategory": "ลบหมวดหมู่",
                "storeBudget": "สร้างงบประมาณ", "updateBudget": "แก้ไขงบประมาณ", "deleteBudget": "ลบงบประมาณ",
                "storeBudgetLimit": "ตั้งวงเงินงบ", "updateBudgetLimit": "แก้วงเงินงบ",
                "deleteBudgetLimit": "ลบวงเงินงบ",
                "storeTag": "สร้างแท็ก", "updateTag": "แก้ไขแท็ก", "deleteTag": "ลบแท็ก",
                "storeBill": "สร้างบิล", "updateBill": "แก้ไขบิล", "deleteBill": "ลบบิล",
                "storePiggyBank": "สร้างกระปุกออมเงิน", "updatePiggyBank": "แก้ไขกระปุกออมเงิน",
                "deletePiggyBank": "ลบกระปุกออมเงิน",
            },
        },
    ),
)
