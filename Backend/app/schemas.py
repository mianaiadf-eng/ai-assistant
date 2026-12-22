"""รูปแบบข้อมูลของ API"""
from pydantic import BaseModel


class PendingAction(BaseModel):
    """งานเขียนที่รอผู้ใช้กดยืนยัน (summary สร้างจากโค้ด ไม่ใช่โมเดล)"""
    id: str
    tool: str
    summary: str
    risk: str                 # write | destructive
    agent: str = ""           # sub agent เจ้าของงาน
    expires_in: int = 300     # วินาที


class ActionStep(BaseModel):
    """หนึ่งขั้นที่ผู้ช่วยทำกับระบบจริง แสดงเป็นรายการ action ในแชต (สร้างจากโค้ด ไม่ใช่โมเดล)
    phase: read = อ่านข้อมูลแล้ว, pending = รอผู้ใช้ยืนยัน, done = ทำรายการแล้ว, failed = ระบบปฏิเสธ/เรียกไม่สำเร็จ"""
    agent: str
    agent_title: str
    action: str                   # action id (openapi) หรือชื่อ native function
    label: str                    # ชื่อที่ผู้ใช้อ่านเข้าใจ
    risk: str                     # read | write | destructive
    phase: str                    # read | pending | done | failed
    target: str | None = None     # รายการที่เกี่ยวข้อง เช่น ชื่อรายการ หรือ "5 รายการ"
    request: str | None = None    # เช่น "GET /api/tickets/1" (เฉพาะ openapi)
    detail: str | None = None     # เหตุผลเมื่อ failed
    ui: list[dict] = []           # ขั้นตอนบนหน้าจอของขั้นนี้ (เฉพาะระบบที่ฝัง widget) widget ใช้กดดูซ้ำ


class AgentInfo(BaseModel):
    name: str
    title: str
    linked: bool = True       # มี token ใช้งานระบบนี้แล้วหรือยัง
    can_login: bool = False   # ผูกบัญชีผ่าน widget ได้ไหม
    examples: list[str] = []  # ตัวอย่างคำสั่งของระบบนี้ (จาก SubAgent.examples)


class ChatRequest(BaseModel):
    tenant_id: str
    user_token: str
    message: str
    session_id: str | None = None
    # True = ให้ไคลเอนต์เรียก API ระบบที่ฝัง widget เอง คำตอบอาจเป็น {"turn_id","call"}
    client_exec: bool = False


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    agent: str | None = None          # sub agent ที่ตอบ
    agent_title: str | None = None
    pending_action: PendingAction | None = None
    link_required: AgentInfo | None = None   # ต้องผูกบัญชีระบบนี้ก่อน
    actions: list[ActionStep] = []           # สิ่งที่ผู้ช่วยทำกับระบบระหว่างตอบข้อความนี้ ตามลำดับ


class LinkRequest(BaseModel):
    """ผูกบัญชีระบบหนึ่งเข้ากับผู้ใช้ (auth กลาง)"""
    tenant_id: str
    user_token: str
    agent: str
    username: str
    password: str


class UserRef(BaseModel):
    tenant_id: str
    user_token: str


class UnlinkRequest(UserRef):
    agent: str


class ConfirmRequest(BaseModel):
    tenant_id: str
    user_token: str
    action_id: str
    client_exec: bool = False


class TurnResult(BaseModel):
    """ผลการเรียก API ที่ไคลเอนต์ทำแทน ส่งกลับมาให้งานที่พักไว้ทำต่อ"""
    tenant_id: str
    user_token: str
    call_id: str
    status: int
    body: object = None


class ConfirmResponse(BaseModel):
    message: str
    agent: str | None = None
    actions: list[ActionStep] = []


class TurnCall(BaseModel):
    """งานยังไม่เสร็จ: ให้ไคลเอนต์เรียก API ตาม call แล้วส่งผลที่ POST /turn/{turn_id}"""
    turn_id: str
    call: dict
