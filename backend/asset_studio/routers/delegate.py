"""/api/delegate: a chat's agent gives a task to another provider's agent (see delegation.py)."""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from .. import delegation

router = APIRouter(prefix="/api/delegate", tags=["delegate"])


class Task(BaseModel):
    token: str = Field(max_length=100)
    task: str = Field("", max_length=60_000)
    agent: str = Field("", max_length=120)
    model: str = Field("", max_length=200)
    effort: str = Field("", max_length=20)
    job_id: str = Field("", max_length=40)


@router.post("")
def start(body: Task) -> dict:
    """Start a task, or read one when `job_id` is there."""
    return delegation.request(**body.model_dump())


@router.get("")
def result(token: str, job_id: str = "") -> dict:
    """Wait up to 50 s for a task. Only POST starts one."""
    if not job_id:
        return {"ok": False, "running": False, "error": "Start a task with POST and a JSON body."}
    return delegation.request(token, job_id=job_id)
