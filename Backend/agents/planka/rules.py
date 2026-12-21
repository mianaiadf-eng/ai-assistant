"""กฎของ Planka ที่ตรวจด้วยโค้ด แทนการให้โมเดลคิดเอง (hook present / check ของ SubAgent)

ทำไม: getProjects คืนโปรเจกต์ทั้งหมด และบอร์ดของทุกโปรเจกต์รวมกันใน included.boards
ผูกกันด้วย projectId ตัวเลข 19 หลัก โมเดลจับคู่ผิดบ่อย (เคยบอกว่าโปรเจกต์ว่างยังมีบอร์ดของโปรเจกต์อื่นอยู่)
- present: จัดบอร์ดเข้าไปอยู่ในโปรเจกต์ของมันเลย พร้อม boardCount
- check:   ก่อนลบโปรเจกต์ นับบอร์ดจาก Planka จริง (Planka ไม่ให้ลบโปรเจกต์ที่ยังมีบอร์ด)
"""
from urllib.parse import quote


def _boards_by_project(boards) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for b in boards if isinstance(boards, list) else []:
        if isinstance(b, dict):
            out.setdefault(str(b.get("projectId")), []).append({"id": b.get("id"), "name": b.get("name")})
    return out


def present(action: str, args: dict, data):
    if action != "getProjects" or not isinstance(data, dict):
        return data
    items, included = data.get("items"), data.get("included")
    if not isinstance(items, list) or not isinstance(included, dict):
        return data
    by_project = _boards_by_project(included.get("boards"))
    projects = []
    for p in items:
        if isinstance(p, dict):
            boards = by_project.get(str(p.get("id")), [])
            p = {**p, "boardCount": len(boards), "boards": boards}
        projects.append(p)
    rest = {k: v for k, v in included.items() if k != "boards"}   # บอร์ดย้ายไปอยู่ในโปรเจกต์แล้ว
    return {**data, "items": projects, "included": rest}


async def check(action: str, args: dict, ctx) -> str | None:
    if action != "deleteProject" or not args.get("id"):
        return None
    project_id = str(args["id"])
    status, data = await ctx.http("GET", f"/api/projects/{quote(project_id, safe='')}")
    if status >= 400 or not isinstance(data, dict):
        return None                       # ให้ขั้นตอนปกติจัดการ (เช่น id ผิด -> 404 พร้อมคำใบ้)
    item = data.get("item") if isinstance(data.get("item"), dict) else {}
    boards = _boards_by_project((data.get("included") or {}).get("boards")).get(project_id, [])
    if not boards:
        return None
    names = ", ".join(f"“{b['name']}”" for b in boards)
    return (f"โปรเจกต์ “{item.get('name', project_id)}” ยังมีบอร์ด {len(boards)} บอร์ด: {names} "
            "Planka ไม่ให้ลบโปรเจกต์ที่ยังมีบอร์ด ต้องลบบอร์ดเหล่านี้ก่อน "
            "ให้ถามผู้ใช้ว่าจะลบบอร์ดเหล่านี้หรือไม่")
