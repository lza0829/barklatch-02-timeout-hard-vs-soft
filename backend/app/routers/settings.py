from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db import db, tx
from app.services import gate
from app.services.common import emit, rows_to_list

router = APIRouter(tags=["板规"])

# 全局单臂：只允许一个键 timeout_arm，只认两种口径。
ARM_KEY = "timeout_arm"


class SettingIn(BaseModel):
    key: str
    value: str


@router.get("/板规")
def list_settings():
    with db() as conn:
        return rows_to_list(conn.execute("SELECT * FROM settings ORDER BY key").fetchall())


@router.post("/板规")
def upsert_setting(body: SettingIn):
    value = body.value
    if body.key == ARM_KEY:
        try:
            value = gate.normalize_arm(body.value)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    with tx() as conn:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (body.key, value),
        )
        emit(conn, "板规", f"{body.key}={value}")
        settled = gate.settle_all(conn) if body.key == ARM_KEY else []
        return {"key": body.key, "value": value, "settled": settled}


@router.get("/板规/臂")
def current_arm():
    with db() as conn:
        arm = gate.get_arm(conn)
        return {"arm": arm, "可选": list(gate.ARMS), "说明": {
            gate.ARM_HARD: "到点整笔扳闩并开复位窗，写口不得再写成，缺口记待补",
            gate.ARM_SOFT: "到点先挂漏喂缺口并保持开闩，缺口关闭前写口仍可按开闩试",
        }}


@router.get("/事件")
def list_events(limit: int = 60):
    with db() as conn:
        return rows_to_list(
            conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        )
