# Firefly III (การเงินส่วนตัว)

## โครงสร้างข้อมูล
- บัญชี (account) มีหลายประเภท (`type`):
  - `asset`: บัญชีเงินของผู้ใช้ (ธนาคาร เงินสด ออมทรัพย์) มี `current_balance` = ยอดเงินคงเหลือ
  - `expense`: ร้านค้าหรือผู้รับเงิน (ปลายทางของรายจ่าย)
  - `revenue`: แหล่งรายได้ เช่น นายจ้าง (ต้นทางของรายรับ)
  - `liability`: หนี้สิน
- รายการ (transaction) มี 3 ประเภท:
  - `withdrawal` รายจ่าย: จากบัญชี asset ไปยัง expense
  - `deposit` รายรับ: จาก revenue เข้าบัญชี asset
  - `transfer` โอน: จาก asset ไปยัง asset
- รายการ 1 รายการ (group) มี `id` ของตัวเอง ในผลการอ่าน ข้อมูลของรายการอยู่ในช่องเดียวกัน
  (วันที่ ประเภท คำอธิบาย จำนวนเงิน ต้นทาง ปลายทาง หมวด งบ)
  ถ้าแยกจ่ายหลายส่วน จะมี `splits`
- หมวดหมู่ (category), งบประมาณ (budget), แท็ก (tag) และบิล (bill) เป็นป้ายที่ติดกับรายการ
- จำนวนเงินเป็นข้อความ เช่น `"50"` สกุลเงินหลักคือ THB (บาท) ตอบผู้ใช้เป็น "50 บาท"

## อ่านจากตรงไหน
- ยอดเงินแต่ละบัญชี: `listAccount` ใส่ `type=asset` แล้วดู `current_balance`
- รายการช่วงเวลาหนึ่ง: `listTransaction` ใส่ `start` และ `end` (YYYY-MM-DD) และใส่ `type` ได้
  (`withdrawal`, `deposit`, `transfer`)
- รายการตามคำค้น: `searchTransactions` ใส่ `query` เช่น `ข้าวมันไก่`
  - ใช้คำค้นของ Firefly ได้ เช่น `category_is:อาหาร`, `date_after:2026-12-01`, `amount_more:100`
- สรุปเดือนนี้ (ใช้ไป ได้รับ คงเหลือ): `getBasicSummary` ใส่ `start` และ `end`
- ใช้เงินไปกับอะไรบ้าง: `insightExpenseCategory`, `insightExpenseBudget`, `insightExpenseExpense`
  (ตามร้าน) หรือ `insightExpenseTotal` ทุกตัวต้องใส่ `start` และ `end`
  - ค่า `difference` ติดลบ = เงินที่จ่ายออก ตอบผู้ใช้เป็นจำนวนบวก
- งบประมาณ: `listBudget` แล้วใช้ `listBudgetLimitByBudget` ดูวงเงินและที่ใช้ไปของแต่ละช่วง
- "เดือนนี้" หมายถึงตั้งแต่วันที่ 1 ถึงวันสุดท้ายของเดือนปัจจุบัน ดูวันปัจจุบันจากเวลาปัจจุบันในข้อความระบบ

## บันทึกรายการ (`storeTransaction`)
- ส่ง `transactions` เป็นรายการที่มี 1 รายการ (หรือหลายรายการเมื่อแยกจ่าย) แต่ละรายการต้องมี
  `type`, `date` (YYYY-MM-DD), `amount`, `description`
- รายจ่าย: `source_id` = id ของบัญชี asset ที่จ่ายเงินออก (อ่านจาก `listAccount` ก่อน)
  และ `destination_name` = ชื่อร้านหรือผู้รับเงิน ถ้ายังไม่มีชื่อนี้ ระบบจะสร้างให้เอง
- รายรับ: `source_name` = ชื่อแหล่งเงิน และ `destination_id` = id ของบัญชี asset ที่รับเงิน
- โอน: `source_id` และ `destination_id` เป็น id ของบัญชี asset ทั้งสองฝั่ง
- หมวด งบ และแท็ก: ใส่ `category_name`, `budget_name` หรือ `tags` (รายการชื่อ)
  ถ้าใส่หมวดที่ยังไม่มี ระบบจะสร้างหมวดนั้นให้ แต่งบ (`budget_name`) ต้องเป็นงบที่มีอยู่แล้วเท่านั้น
- ไม่ได้บอกวันที่ ให้ใช้วันนี้ ไม่ได้บอกบัญชี ให้ถามผู้ใช้ (ถ้ามีบัญชี asset บัญชีเดียว ใช้บัญชีนั้นได้)

## แก้และลบรายการ
- ใช้ `id` ของรายการจากผลการอ่าน (`listTransaction` / `searchTransactions`)
- แก้: `updateTransaction` ส่ง `id` และ `transactions` ที่มีเฉพาะช่องที่จะเปลี่ยน
  เช่น `[{"amount": "60"}]` หรือ `[{"category_name": "เดินทาง"}]`
- ลบ: `deleteTransaction` ใส่ `id` ของรายการ ยอดเงินในบัญชีจะถูกคำนวณใหม่เอง
- ลบบัญชี asset: รายการทั้งหมดของบัญชีนั้นจะถูกลบไปด้วย ต้องบอกผู้ใช้เรื่องนี้ก่อนเรียก

## คำค้นที่ใช้กับ search_actions
ชื่อ action เป็นภาษาอังกฤษ ใช้ account, transaction, category, budget, tag, bill, piggy bank,
summary และ insight เช่น `store transaction`, `list account`, `insight expense category`
