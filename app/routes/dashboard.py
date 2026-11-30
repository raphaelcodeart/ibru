from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import AuditLog, User
from app.services import stats
from app.web import current_user, render

router = APIRouter()


@router.get("/")
def home(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    recent = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(8)).all()
    return render(request, "dashboard.html", user, o=stats.overview(db), sr=stats.series(db), todo=stats.todo(db),
                  h=stats.holders(db, limit=5), recent=recent)
