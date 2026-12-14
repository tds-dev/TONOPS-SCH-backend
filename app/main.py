"""FastAPI アプリケーション: `uvicorn app.main:app --reload`。"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import models  # noqa: F401  （全テーブルを登録）
from app.core.config import get_settings
from app.routers import board, calendar_schedule, daily_quantity_exceptions, masters, orders, plans

API_PREFIX = "/api/v1"

app = FastAPI(
    title="TONOPS-SCH API",
    version="0.1.0",
    description="Domain-neutral production / project scheduler (v0.1).",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list,
    allow_methods=["*"],
    allow_headers=["*"],
)

# board を先に登録し、/plans/compare が /plans/{plan_id} に吸われないようにする
for r in [*masters.routers, calendar_schedule.router, daily_quantity_exceptions.router, *orders.routers, board.router, plans.router]:
    app.include_router(r, prefix=API_PREFIX)


@app.get("/health", tags=["System"])
def health():
    return {"status": "ok"}
