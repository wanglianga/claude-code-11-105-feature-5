"""FastAPI 应用入口：建表、种子初始化、路由装配。"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from .config import get_settings
from .database import Base, SessionLocal, engine
from .routers import auth, comms, delegations, meeting, reviews, subscriptions, votes
from .seed import seed_demo_data

settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="虚构股东会议案表决演示：预签凭据与在线核验双路协议、按份额防双花、撤回与封存复核。",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    # 兜底：避免把未处理异常以 HTML 形式返回给前端
    return JSONResponse(
        status_code=500,
        content={"detail": f"服务器内部错误: {type(exc).__name__}: {exc}"},
    )


@app.on_event("startup")
def on_startup() -> None:
    # 兼容已存在的旧库：person_role 枚举补充 handler 取值（新库由 create_all 一并创建）
    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text("ALTER TYPE person_role ADD VALUE IF NOT EXISTS 'handler'"))
    except Exception:
        pass
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_demo_data(db)
    finally:
        db.close()


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "app": settings.app_name}


app.include_router(auth.router)
app.include_router(meeting.router)
app.include_router(delegations.router)
app.include_router(votes.router)
app.include_router(reviews.router)
app.include_router(comms.router)
app.include_router(subscriptions.router)
