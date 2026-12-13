from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.llm.base import LLMProvider
from app.llm.factory import get_llm

router = APIRouter(tags=["health"])


@router.get("/health")
def liveness() -> dict:
    return {"status": "ok"}


@router.get("/health/ready")
def readiness(db: Session = Depends(get_db), llm: LLMProvider = Depends(get_llm)) -> dict:
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False
    llm_ok = llm.health()
    return {
        "status": "ok" if db_ok and llm_ok else "degraded",
        "database": db_ok,
        "llm": llm_ok,
    }
