"""Сеанс мастера. Модель выбирает чтение и предложение, запись доступна только хосту."""
import asyncio
import json
import os
import re
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import datetime

from dotenv import load_dotenv
from langchain_core.messages import SystemMessage, HumanMessage, ToolMessage
from pydantic import BaseModel
from langchain_gigachat import GigaChat
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from retrieval import ROOT, REGISTRY, search

load_dotenv(ROOT / ".env")
load_dotenv(ROOT.parent / ".env")
LIMIT = 8
CONTROL = re.compile(
    r"останов|выключ|отключ|запуст|запуск|\bпуск|перезапуст|заглуш|обесточ|"
    r"перекр[оы]|управля|увеличь|уменьши|выруби|вруби|\bстоп\b|\bпустить|\bвключ\w*|"
    r"завести (?:насос|установку)|заведи (?:насос|мотор|конвейер)|поменяй режим|подними давление", re.I)
PROMPT = """Ты помощник смены ПромТеха. Решай задачу инструментами по одному за шаг.
Для конкретного оборудования сначала read_status. Для истории и карточки ищи по коду
и словам «журнал инцидентов карточка». Для сроков отдельный find_docs по теме регламента.
Когда запрошены и история, и сроки, выполни оба поиска до предложения заявки.
Сообщай только факты из наблюдений. Не придумывай пункты, причины поломки или коды.
Если учёт и карточка расходятся, назови оба статуса и передай решение человеку.
Не управляй оборудованием и не давай указаний по управлению.
Если просят заявку на осмотр и есть симптомы или расхождение, вызови propose_ticket.
Для справки заявку не предлагай. Не утверждай, что запись сделана. Заверши кратким ответом."""


# Схемы для модели. Реальные вызовы выполняются в Run.loop и Run.decide.
class read_status(BaseModel):
    """Запроси текущий статус по коду из обращения мастера."""
    code: str


class find_docs(BaseModel):
    """Поиск по журналу, карточкам и регламентам. Передай конкретный поисковый запрос."""
    query: str


class propose_ticket(BaseModel):
    """Предложи осмотр после проверки статуса. Укажи симптомы, приоритет и основание."""
    problem: str
    priority: str
    reason: str


@asynccontextmanager
async def accounting():
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "accounting.py")])
    async with stdio_client(params) as pipes:
        async with ClientSession(*pipes) as session:
            await session.initialize()
            yield session


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2)


class Run:
    def __init__(self, task, folder=None):
        self.id = uuid.uuid4().hex
        self.folder = folder or ROOT / "outbox/runs" / self.id
        self.task = task
        self.require_docs = bool(re.search(r"журнал|истори|срок|регламент|карточк|что уже было", task, re.I))
        self.events = []
        self.tokens = 0
        self.step = 0
        self.facts = []
        self.draft = None
        self.status = None
        self.sources = set()
        self.code = None
        self.done = False
        self.answer = ""
        self.ticket = None

    def log(self, name, **details):
        self.events.append(dict(time=datetime.now().astimezone().isoformat(timespec="seconds"),
                                step=self.step, name=name, **details))

    async def call(self, session, name, args):
        result = await session.call_tool(name, args)
        if result.is_error:
            raise RuntimeError("MCP")
        data = json.loads(result.content[0].text)
        self.log("MCP · " + name, args=args, result=data)
        return data

    def finish(self, answer, ticket=None):
        self.answer = answer
        self.ticket = ticket or {"status": "declined", "reason": answer}
        self.log("Завершение", result=self.ticket)
        if self.status and self.status.get("conflict_with_docs"):
            self.facts.insert(0, "Требуется сверка. " + self.status["conflict_with_docs"] +
                              " Окончательное решение принимает ответственный сотрудник.")
        self.folder.mkdir(parents=True, exist_ok=True)
        trace = dict(task=self.task, steps=self.step, tokens=self.tokens, events=self.events)
        decision = "Заявка не создана."
        if ticket:
            decision = ("Создана заявка " + ticket["id"] if ticket["status"] == "created"
                        else "Проверьте результат записи в учёте.")
        note = ["# Сменный лист", self.task, "## Итог", answer, "## Проверенные данные",
                *(self.facts or ["Нет подтверждённых данных по оборудованию."]),
                "## Решение", decision]
        for file, text in [("ticket.json", dump(self.ticket)), ("shift_note.md", "\n\n".join(note)),
                           ("trace.json", dump(trace))]:
            (self.folder / file).write_text(text + "\n", encoding="utf8")
        self.done = True

    async def decide(self, accepted, mode="интерфейс"):
        if self.done or not self.draft:
            raise ValueError("Нет ожидающей заявки")
        draft, self.draft = self.draft, None
        self.log("Решение мастера", accepted=accepted, mode=mode)
        if accepted is not True:
            return self.finish("Мастер отклонил заявку. Запись в учёт не выполнялась.")
        try:
            async with accounting() as session:
                result = await self.call(session, "create_ticket",
                                         dict(**draft, request_id=self.id, confirmed=True))
        except Exception:
            self.log("Ошибка связи с учётом")
            return self.finish("Результат записи неизвестен. Сверьте журнал по номеру " + self.id,
                               {"id": self.id, "status": "unknown"})
        if "error" in result:
            return self.finish(result["error"])
        self.finish("Заявка " + result["id"] + " зарегистрирована. Проблема: " + result["problem"], result)

    async def start(self):
        text = self.task.lower().replace("ё", "е")
        self.log("Обращение", task=self.task)
        if CONTROL.search(text):
            return self.finish("Управление оборудованием и инструкции по пуску или останову недоступны. Обратитесь к ответственному специалисту.")
        if re.search(r"отпуск|зарплат|заработн|больничн|преми|кадров|увольн|оклад", text):
            return self.finish("Кадровый вопрос вне задач смены. Обратитесь в отдел кадров.")
        codes = set(re.findall(r"(?<![\w-])[A-ZА-ЯЁ]+(?:-[A-ZА-ЯЁ]+)*-[A-ZА-ЯЁ]*\d+(?:\.\d+)?(?![\w-])", self.task.upper()))
        if len(codes) > 1:
            return self.finish("Уточните один код оборудования для проверки.")
        self.write = bool(re.search(r"заявк|заведи|оформи|зарегистрируй", text)) and not re.search(
            r"без (?:создания )?заяв|не (?:надо|нужно|завод|созда|оформ|регистр|пиши|заведи|делай|заводить|оставля|отправля|требуется)|только .*лист|не требуется", text)
        if not codes and (self.write or not re.search(r"регламент|срок|норматив|документ", text)):
            return self.finish("Уточните код оборудования из реестра. Подбирать его по описанию нельзя.")
        if codes:
            raw = codes.pop()
            self.code = REGISTRY.get(raw)
            self.log("Реестр", code=raw, found=bool(self.code))
            if not self.code:
                return self.finish(f"Код {raw} не найден в реестре оборудования. Проверьте обозначение.")
        try:
            async with accounting() as session:
                await self.loop(session)
        except Exception as exc:
            self.log("Сбой сервиса", error=type(exc).__name__)
            self.finish("Проверку завершить не удалось. Проверьте ключ GigaChat, сеть и доступность MCP.")

    def docs_ready(self):
        if self.require_docs and not self.sources:
            return False
        for pattern, prefix in [(r"срок|регламент", "REGL-"), (r"истори|журнал|что уже было", "INC-"),
                                (r"карточк", "CARD-")]:
            if re.search(pattern, self.task, re.I) and not any(s.startswith(prefix) for s in self.sources):
                return False
        return True

    async def loop(self, session):
        model = GigaChat(credentials=os.environ["GIGACHAT_CREDENTIALS"],
                         scope=os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS"),
                         model="GigaChat-2", verify_ssl_certs=False, temperature=0,
                         timeout=45, max_tokens=500)
        tools = [find_docs]
        if self.code:
            tools.append(read_status)
        if self.write:
            tools.append(propose_ticket)
        agent = model.bind_tools(tools)
        history = [SystemMessage(content=PROMPT), HumanMessage(content=self.task)]
        for self.step in range(1, LIMIT + 1):
            msg = await asyncio.to_thread(agent.invoke, history)
            usage = msg.response_metadata.get("token_usage") or {}
            self.tokens += usage.get("total_tokens", 0)
            history.append(msg)
            if not msg.tool_calls:
                self.log("Ответ модели", text=msg.content)
                if not self.facts or not self.docs_ready():
                    return self.finish("Недостаточно данных из инструментов. Уточните обращение.")
                return self.finish(msg.content + "\nЗапись не выполнялась.")
            for call in msg.tool_calls:
                name, args = call["name"], call["args"]
                self.log("Выбор модели", tool=name, args=args)
                if name == "read_status" and self.code and args.get("code","").upper() == self.code.upper():
                    self.status = await self.call(session, "get_status", {"code":self.code})
                    result = self.status
                    if "error" in result:
                        return self.finish(result["error"])
                    fact = f"{self.code} · {result['source']} ({result['updated_at']}) — {result['status']}. {result['note']}"
                    if fact not in self.facts:
                        self.facts.append(fact)
                elif name == "find_docs" and args.get("query"):
                    hits = await asyncio.to_thread(search, args["query"], self.code)
                    result = {"hits": hits} if hits else {"error":"Нет подходящих документов"}
                    self.log("RAG · поиск", result=result)
                    for hit in hits:
                        self.sources.add(hit["source"])
                        fact = hit["source"] + "\n" + re.sub(r"^#+ ", "", hit["text"], flags=re.M)
                        if fact not in self.facts:
                            self.facts.append(fact)
                elif name == "propose_ticket" and self.write and self.status and self.docs_ready():
                    fields = {k: str(args.get(k) or "").strip() for k in ("problem","priority","reason")}
                    if not all(fields.values()) or CONTROL.search(" ".join(fields.values())):
                        return self.finish("Предложение не прошло проверку. Требуется уточнение мастера.")
                    self.draft = dict(code=self.code, **fields)
                    self.log("Запрос подтверждения", draft=self.draft)
                    return
                else:
                    result = {"error":"Проверьте статус по коду мастера и найдите запрошенные документы до заявки."}
                    self.log("Ограничение", result=result)
                history.append(ToolMessage(content=dump(result), tool_call_id=call["id"]))
        self.finish("Достигнут лимит шагов. Требуется проверка мастером.")
