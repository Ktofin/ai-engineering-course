"""Локальный однопользовательский веб-интерфейс."""
import asyncio
import uvicorn
from starlette.applications import Starlette
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route
from starlette.middleware.trustedhost import TrustedHostMiddleware
from agent import ROOT, Run
from demo import TASKS
from archive_views import overview, download, FILES

sessions = {}



async def home(request):
    return FileResponse(ROOT / "index.html")


async def examples(request):
    return JSONResponse(TASKS)


async def start(request):
    if request.headers.get("content-type") != "application/json":
        return JSONResponse({}, 415)
    text = (await request.json()).get("task")
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 1500:
        return JSONResponse({"error": "Введите от 1 до 1500 символов"}, 400)
    run = Run(text.strip())
    sessions[run.id] = run
    run.worker = asyncio.create_task(run.start())
    return JSONResponse({"id": run.id})


async def state(request):
    run = sessions.get(request.path_params["key"])
    if not run:
        return JSONResponse({}, 404)
    if request.method == "POST":
        if request.headers.get("content-type") != "application/json":
            return JSONResponse({}, 415)
        accepted = (await request.json()).get("accepted")
        if type(accepted) is not bool or not run.draft or not run.worker.done():
            return JSONResponse({}, 409)
        run.worker = asyncio.create_task(run.decide(accepted))
    if run.worker.done() and run.worker.exception():
        return JSONResponse({"error": "Ошибка выполнения. Проверьте доступ к outbox."}, 500)
    return JSONResponse(dict(events=run.events, facts=run.facts, tokens=run.tokens,
                             steps=run.step, draft=run.draft if run.worker.done() else None,
                             done=run.done, answer=run.answer, files=FILES if run.done else []))


app = Starlette(routes=[
    Route("/", home), Route("/overview", overview), Route("/examples", examples), Route("/runs", start, methods=["POST"]),
    Route("/runs/{key}", state, methods=["GET", "POST"]),
    Route("/runs/{key}/{name}", download)
])
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8088)
