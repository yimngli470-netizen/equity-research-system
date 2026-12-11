"""Append-only independent assessment history, separate from prediction grading."""
from datetime import date, datetime

from sqlalchemy import (CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, String,
                        UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AssessmentRun(Base):
    __tablename__ = "assessment_runs"
    __table_args__ = (
        CheckConstraint("origin IN ('company_pipeline','batch_pipeline','archived_vintage')", name="ck_assessment_origin"),
        Index("ix_assessment_history", "ticker", "event_at", "id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    ticker: Mapped[str] = mapped_column(String(10))
    origin: Mapped[str] = mapped_column(String(24))
    as_of: Mapped[date] = mapped_column(Date)
    event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    evidence_id: Mapped[str] = mapped_column(ForeignKey("research_evidence.id"))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AssessmentReport(Base):
    __tablename__ = "assessment_reports"
    __table_args__ = (
        UniqueConstraint("run_id", "author", "attempt", name="uq_assessment_attempt"),
        Index("uq_assessment_publication", "run_id", "author", unique=True, postgresql_where=text("status = 'published'")),
        CheckConstraint("attempt > 0", name="ck_assessment_attempt"),
        CheckConstraint("status IN ('published','failed')", name="ck_assessment_status"),
        CheckConstraint("author IN ('house','opus','astra','opus_panel','opus_12m')", name="ck_assessment_author"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("assessment_runs.id"))
    author: Mapped[str] = mapped_column(String(16))
    attempt: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(12))
    model: Mapped[str | None] = mapped_column(String(100))
    verdict: Mapped[str | None] = mapped_column(String(100))
    event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    body: Mapped[dict] = mapped_column(JSONB)
    evidence_id: Mapped[str] = mapped_column(ForeignKey("research_evidence.id"))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
