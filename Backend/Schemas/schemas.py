from sqlalchemy import Boolean, Column, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql.expression import text
from sqlalchemy.sql.sqltypes import TIMESTAMP

from Config.database import Base


class PipelineRun(Base):
    __tablename__ = "pipeline_runs"
    id = Column(Integer, primary_key=True, nullable=False)
    job_id = Column(String, unique=True, nullable=False, index=True)
    thread_id = Column(String, unique=True, nullable=False, index=True)
    repo_owner = Column(String, nullable=False)
    repo_name = Column(String, nullable=False)
    base_branch = Column(String, server_default="main", nullable=False)
    model_name = Column(String, nullable=True)
    status = Column(String, server_default="queued", nullable=False)
    tests_passed = Column(Boolean, server_default="FALSE", nullable=False)
    pr_url = Column(String, nullable=True)
    error = Column(Text, nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    )

    bugs = relationship("DetectedBug", back_populates="run", cascade="all, delete-orphan")
    fixes = relationship("RunFix", back_populates="run", cascade="all, delete-orphan")
    report = relationship(
        "RunReport", back_populates="run", uselist=False, cascade="all, delete-orphan"
    )


class DetectedBug(Base):
    __tablename__ = "detected_bugs"

    id = Column(Integer, primary_key=True, nullable=False)
    run_id = Column(
        Integer, ForeignKey("pipeline_runs.id", ondelete="CASCADE"), nullable=False
    )
    file_path = Column(String, nullable=False)
    line_number = Column(Integer, nullable=True)
    title = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    severity = Column(String, nullable=True)
    priority = Column(String, nullable=True)
    evidence = Column(Text, nullable=True)
    recommendation = Column(Text, nullable=True)
    fixed = Column(Boolean, server_default="FALSE", nullable=False)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    )
    run = relationship("PipelineRun", back_populates="bugs")


class RunFix(Base):
    __tablename__ = "run_fixes"
    id = Column(Integer, primary_key=True, nullable=False)
    run_id = Column(
        Integer, ForeignKey("pipeline_runs.id", ondelete="CASCADE"), nullable=False
    )
    file_path = Column(String, nullable=False)
    diff_summary = Column(Text, nullable=True)
    validated = Column(Boolean, server_default="FALSE", nullable=False)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    )

    run = relationship("PipelineRun", back_populates="fixes")


class RunReport(Base):
    __tablename__ = "run_reports"

    id = Column(Integer, primary_key=True, nullable=False)
    run_id = Column(
        Integer,
        ForeignKey("pipeline_runs.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    report_summary = Column(Text, nullable=True)
    email_sent = Column(Boolean, server_default="FALSE", nullable=False)
    recipient_email = Column(String, nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    )

    run = relationship("PipelineRun", back_populates="report")