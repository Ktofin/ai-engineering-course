"""Локальная система учёта. Отдельный процесс, транспорт stdio."""
import json
import re
from datetime import datetime
from pathlib import Path
from mcp.server.mcpserver import MCPServer

ROOT = Path(__file__).resolve().parent
app = MCPServer("PromTech")


def lookup(code):
    data = json.loads((ROOT / "data/equipment_status.json").read_text(encoding="utf8"))
    for row in data["equipment"]:
        if row["id"] == code:
            return {**row, "updated_at": data["updated_at"], "source": "equipment_status.json"}
    return {"error": f"{code} не найдено в оперативном учёте."}


@app.tool()
def get_status(code: str) -> dict:
    """Читает оперативный статус по коду."""
    return lookup(code)


@app.tool()
def create_ticket(code: str, problem: str, priority: str, reason: str,
                  request_id: str, confirmed: bool) -> dict:
    """Записывает одну подтверждённую заявку на осмотр."""
    if not confirmed or not re.fullmatch("[a-f0-9]{32}", request_id):
        return {"error": "Нет подтверждения или неверный номер обращения."}
    status = lookup(code)
    if "error" in status:
        return status
    ticket = dict(id="TKT-" + request_id[:10].upper(), code=code, problem=problem,
                  priority=priority, reason=reason, created_at=datetime.now().astimezone().isoformat(),
                  status="created")
    folder = ROOT / "ledger"
    folder.mkdir(exist_ok=True)
    path = folder / (request_id + ".json")
    try:
        with path.open("x", encoding="utf8") as file:
            json.dump(ticket, file, ensure_ascii=False, indent=2)
    except FileExistsError:
        return json.loads(path.read_text(encoding="utf8"))
    return ticket


if __name__ == "__main__":
    app.run(transport="stdio")
