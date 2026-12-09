"""
FastAPI backend for the Senior AI Analyst chat.

    uvicorn app.main:app --reload        (from the senior-ai-analyst folder) → http://127.0.0.1:8000

POST /api/chat      {question, history?, mode?}  → Server-Sent Events stream (see src/agent.py for the event types)
GET  /api/health    which mode is active (live = OpenAI agent, demo = scripted, no LLM)
GET  /api/examples  example questions
GET  /api/metrics   the governed metric definitions
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path
from typing import Literal

from fastapi import FastAPI
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

try:                                    # optional: read OPENAI_API_KEY / OPENAI_MODEL from a private .env
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

import agent  # noqa: E402
import demo  # noqa: E402
from core import METRICS  # noqa: E402

app = FastAPI(title="Senior AI Analyst", version="1.0")
STATIC = Path(__file__).parent / "static"


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    history: list[Turn] = Field(default_factory=list, max_length=12)
    mode: Literal["auto", "live", "demo"] = "auto"


def active_mode(requested: str = "auto") -> str:
    if requested == "demo" or not agent.has_key():
        return "demo"
    return "live"


@app.get("/api/health")
def health():
    return {"status": "ok", "mode": active_mode(), "model": os.environ.get("OPENAI_MODEL") or "sdk-default",
            "warehouse": (ROOT / "data" / "warehouse.db").exists()}


@app.get("/api/examples")
def examples():
    return {"demo": [p["question"] for p in demo.PLAYBOOKS.values()],
            "live": ["Why did the average review score drop in early 2018?",
                     "Which categories have the highest freight share, and does it hurt conversion to repeat buyers?",
                     "Compare boleto and credit card customers: order value, cancellations and reviews",
                     "Which sellers caused the most late deliveries in March 2018?"]}


@app.get("/api/metrics")
def metrics():
    return {k: {"label": v["label"], "description": v["description"], "unit": v["unit"]} for k, v in METRICS.items()}


@app.post("/api/chat")
async def chat(req: ChatRequest):
    mode = active_mode(req.mode)
    sid = uuid.uuid4().hex[:8]

    async def stream():
        yield f"event: meta\ndata: {json.dumps({'mode': mode, 'session': sid})}\n\n"
        try:
            gen = (agent.investigate(req.question, [t.model_dump() for t in req.history], sid) if mode == "live"
                   else demo.investigate(req.question, sid))
            async for ev in gen:
                yield f"event: {ev['type']}\ndata: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"
        except Exception as e:  # noqa: BLE001  - surface the reason in the chat instead of a broken stream
            msg = str(e).splitlines()[0][:300]
            if "api key" in msg.lower() or "401" in msg:
                msg = "The OpenAI API key was rejected. Check OPENAI_API_KEY, or switch to demo mode."
            yield f"event: error\ndata: {json.dumps({'type': 'error', 'text': msg})}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")
