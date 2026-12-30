"""The Team page: tasks shared with another person's Studio. For this PC only (see together.py)."""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import together
from .phone import _this_pc

router = APIRouter(prefix="/api/together", tags=["together"], dependencies=[Depends(_this_pc)])


def _do(fn, *a, **k):
    try:
        return fn(*a, **k)
    except together.Refused as e:
        raise HTTPException(400, str(e))
    except FileNotFoundError:
        raise HTTPException(404, "This picture is not here.")


class NameBody(BaseModel):
    name: str = Field(max_length=80)


class CodeBody(BaseModel):
    code: str = Field(max_length=400)


class BoardBody(BaseModel):
    name: Optional[str] = Field(None, max_length=80)
    folder: Optional[str] = Field(None, max_length=1000)
    gone: Optional[bool] = None


class TaskBody(BaseModel):
    text: Optional[str] = Field(None, max_length=together.MAX_TEXT)
    board: Optional[str] = Field(None, max_length=16)
    state: Optional[Literal["open", "doing", "done"]] = None
    pictures: Optional[list[str]] = Field(None, max_length=12)
    gone: Optional[bool] = None
    for_me: Optional[bool] = None


class RunBody(BaseModel):
    path: str = Field(max_length=1000)
    id: str = Field("", max_length=400)
    agent: str = Field("claude", max_length=60)
    label: str = Field("", max_length=40)


@router.get("")
def state():
    return together.state()


@router.post("/name")
def name(body: NameBody):
    _do(together.rename, body.name)
    return together.state()


@router.post("/code")
def code():
    return _do(together.make_code)


@router.post("/join")
def join(body: CodeBody):
    return _do(together.join, body.code)


@router.post("/picture")
async def add_picture(request: Request):
    size = request.headers.get("content-length", "")
    if not size.isdigit() or int(size) > together.MAX_PICTURE:
        raise HTTPException(413, "A picture can have at most 5 MB.")
    return {"id": _do(together.keep_picture, await request.body())}


@router.get("/picture/{name}")
def picture(name: str):
    return FileResponse(_do(together.picture, name), headers={"Cache-Control": "private, max-age=31536000, immutable"})


@router.delete("/{lid}")
def remove(lid: str):
    _do(together.remove, lid)
    return together.state()


@router.post("/{lid}/seen")
def seen(lid: str):
    _do(together.seen, lid)
    return {"ok": True}


@router.post("/{lid}/board")
@router.post("/{lid}/board/{bid}")
def board(lid: str, body: BoardBody, bid: str = ""):
    return {"id": _do(together.set_board, lid, bid, body.model_dump(include={"name", "gone"}, exclude_none=True), body.folder)}


@router.post("/{lid}/task")
@router.post("/{lid}/task/{tid}")
def task(lid: str, body: TaskBody, tid: str = ""):
    return {"id": _do(together.set_task, lid, tid, body.model_dump(exclude={"for_me"}, exclude_none=True), body.for_me)}


@router.post("/{lid}/task/{tid}/prepare")
def prepare(lid: str, tid: str, body: RunBody):
    return _do(together.prepare, lid, tid, body.path)


@router.post("/{lid}/task/{tid}/started")
def started(lid: str, tid: str, body: RunBody):
    _do(together.started, lid, tid, body.model_dump())
    return {"ok": True}
