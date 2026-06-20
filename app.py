"""Local web server for the Texas Hold'em practice table.

Run with ``python app.py`` — it starts Uvicorn on 127.0.0.1:8000 and opens your
browser. The browser holds a Server-Sent Events stream (`/events`) that receives
live table snapshots; your clicks go back as plain ``POST /action`` requests.

Everything runs as native Python locally: one human (seat 0) versus five bots.
Dealing is genuinely random (Python's RNG seeded from OS entropy) — nothing is
rigged for or against you.
"""

from __future__ import annotations

import asyncio
import json
import threading
import webbrowser
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from poker.engine import GameEngine

WEB_DIR = Path(__file__).parent / "web"
BOT_DELAY = 0.7          # seconds between animated bot actions
HOST, PORT = "127.0.0.1", 8000

app = FastAPI(title="Hold'em Practice")
engine = GameEngine()                     # truly-random seed
subscribers: set[asyncio.Queue] = set()   # one queue per connected browser tab
drive_lock = asyncio.Lock()               # serializes all engine mutation/reads


class ActionIn(BaseModel):
    action: str
    amount: int | None = None


def _sse(obj: dict | str) -> str:
    if isinstance(obj, str):
        return obj
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


async def _broadcast(snap: dict) -> None:
    for q in list(subscribers):
        try:
            q.put_nowait(snap)
        except asyncio.QueueFull:
            pass


async def _build(reveal: bool = False, message: str | None = None) -> dict:
    """Build a snapshot off the event loop (equity Monte Carlo is CPU-bound)."""
    return await asyncio.to_thread(engine.snapshot, reveal, message)


async def _advance_locked() -> None:
    """Drive bots one action at a time until it's the human's turn or the hand ends.

    Caller MUST hold ``drive_lock``. Each bot action is broadcast with a short
    delay so the browser can animate the table.
    """
    while True:
        if engine.is_hand_over():
            await _broadcast(await _build(reveal=True))
            return
        if engine.current_is_human():
            await _broadcast(await _build())
            return
        res = await asyncio.to_thread(engine.step_bot)
        if res is None:
            continue
        name = engine.seats[res["seat"]].name
        await _broadcast(await _build(message=f"{name}: {res['desc']}"))
        await asyncio.sleep(BOT_DELAY)


@app.get("/")
async def index() -> HTMLResponse:
    return HTMLResponse((WEB_DIR / "index.html").read_text(encoding="utf-8"))


@app.get("/events")
async def events(request: Request) -> StreamingResponse:
    queue: asyncio.Queue = asyncio.Queue(maxsize=200)
    subscribers.add(queue)

    async def gen():
        try:
            async with drive_lock:                       # consistent initial snapshot
                first = await asyncio.to_thread(engine.snapshot)
            yield _sse(first)
            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15)
                    yield _sse(item)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"               # keep the connection warm
        finally:
            subscribers.discard(queue)

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/newhand")
async def newhand() -> JSONResponse:
    async with drive_lock:
        if engine.is_hand_over() or engine.hand_no == 0:
            await asyncio.to_thread(engine.new_hand)
        await _advance_locked()
    return JSONResponse({"ok": True})


@app.post("/action")
async def action(a: ActionIn) -> JSONResponse:
    async with drive_lock:
        try:
            res = await asyncio.to_thread(engine.apply_human_action, a.action, a.amount)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        await _broadcast(await _build(message=f"You: {res['desc']}"))
        await _advance_locked()
    return JSONResponse({"ok": True})


@app.get("/state")
async def state() -> JSONResponse:
    async with drive_lock:
        snap = await asyncio.to_thread(engine.snapshot)
    return JSONResponse(snap)


def _open_browser() -> None:
    webbrowser.open(f"http://{HOST}:{PORT}")


if __name__ == "__main__":
    import uvicorn

    threading.Timer(1.2, _open_browser).start()
    print(f"德州扑克练习台已启动 →  http://{HOST}:{PORT}")
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
