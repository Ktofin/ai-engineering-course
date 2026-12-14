"""Read-only views of completed packages and the equipment snapshot."""
import json
import re
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from starlette.responses import JSONResponse, FileResponse, Response

ROOT = Path(__file__).resolve().parent
FILES = ("shift_note.md", "ticket.json", "trace.json", "shift_note.pdf")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def package(key):
    if re.fullmatch("[0-9a-f]{32}", key):
        return ROOT / "outbox/runs" / key
    if re.fullmatch("demo-(?:[A-H]|reject)", key):
        return ROOT / "outbox/demo" / key[5:]


def overview(request):
    status = read(ROOT / "data/equipment_status.json")
    registry = read(ROOT / "data/equipment_registry.json")
    names = {r["id"]: r["name"] for r in registry["equipment"]}
    for row in status["equipment"]:
        row["name"] = names.get(row["id"], row["id"])
    rows = []
    for group in ("runs", "demo"):
        for path in (ROOT / "outbox" / group).glob("*/trace.json"):
            key = ("demo-" if group == "demo" else "") + path.parent.name
            if package(key) != path.parent:
                continue
            try:
                trace = read(path)
                ticket = read(path.parent / "ticket.json")
                events = trace["events"]
                rows.append(dict(key=key, demo=group == "demo", task=trace["task"],
                                 time=events[-1]["time"], ticket=ticket,
                                 code=next((e["code"] for e in events if "code" in e), ""),
                                 rejected=any(e.get("accepted") is False for e in events)))
            except (OSError, ValueError, KeyError, IndexError):
                continue
    return JSONResponse(dict(**status, rows=sorted(rows, key=lambda x:x["time"], reverse=True)))


def pdf(folder):
    fonts = Path("C:/Windows/Fonts")
    if not (fonts / "arial.ttf").exists():
        fonts = Path("/usr/share/fonts/truetype/dejavu")
        paths = ["DejaVuSans.ttf", "DejaVuSans-Bold.ttf"]
    else:
        paths = ["arial.ttf", "arialbd.ttf"]
    for name, file in zip(("BodyRU","BoldRU"), paths):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(fonts / file)))
    out = BytesIO()
    doc = SimpleDocTemplate(out, title="ПромТех — Сменный лист", pagesize=(595,842),
                            leftMargin=44, rightMargin=44, topMargin=66, bottomMargin=56)
    stamp = read(folder / "trace.json")["events"][-1]["time"][:16].replace("T"," ")
    def frame(c, d):
        c.setFillColorRGB(.06,.16,.24)
        c.rect(0,796,595,46,fill=1,stroke=0)
        c.setFont("BoldRU",11)
        c.setFillColorRGB(1,1,1)
        c.drawString(44,814,"ПРОМТЕХ   /   ЖУРНАЛ СМЕНЫ")
        c.drawRightString(551,814,stamp)
        c.setFillColorRGB(.3,.4,.5)
        c.setFont("BodyRU",9)
        c.drawString(44,27,"Учебный контур    /    " + folder.name)
        c.drawRightString(551,27,f"Стр. {d.page}")
    story = []
    for line in (folder / "shift_note.md").read_text(encoding="utf8").splitlines():
        if not line.strip():
            story.append(Spacer(1,5))
            continue
        heading = line.startswith("#")
        size = 21 if line.startswith("# ") else 13 if heading else 10
        style = ParagraphStyle("line", fontName="BoldRU" if heading else "BodyRU",
                               fontSize=size, leading=size+4, spaceBefore=5 if heading else 0,
                               keepWithNext=heading, textColor="#006c67" if heading else "#193047")
        story.append(Paragraph(escape(line.lstrip("# ")),style))
    doc.build(story,onFirstPage=frame,onLaterPages=frame)
    return out.getvalue()


def download(request):
    folder = package(request.path_params["key"])
    name = request.path_params["name"]
    if not folder or name not in FILES or not (folder / "trace.json").is_file():
        return JSONResponse({},404)
    if name.endswith(".pdf"):
        return Response(pdf(folder), media_type="application/pdf", headers={
            "Content-Disposition": f'attachment; filename="shift-{folder.name}.pdf"'})
    return FileResponse(folder / name, filename=name)
