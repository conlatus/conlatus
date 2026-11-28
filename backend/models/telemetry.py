import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Optional, Dict, Any
from sqlalchemy import ForeignKey, Index, String, Float, DateTime, JSON, UUID, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin, UUIDMixin

if TYPE_CHECKING:
    from models.interview import Interview


class InterviewTelemetry(Base, UUIDMixin, TimestampMixin):
    """
    Entity recording visual proctoring events during candidate interviews:
    - NO_FACE_IN_FRAME
    - MULTIPLE_FACES_DETECTED
    - OFF_SCREEN_GAZE
    - HEAD_DOWN
    """
    __tablename__ = "interview_telemetry"
    __table_args__ = (
        # Session timeline scans (report synthesis) sort by time within one interview.
        Index("ix_telemetry_interview_timestamp", "interview_id", "timestamp"),
    )

    interview_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("interviews.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(20), default="low", nullable=False)  # low, medium, critical
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    metadata_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, default=dict, nullable=True)

    # Relationships
    interview: Mapped["Interview"] = relationship("Interview", back_populates="telemetry_events")

    def __repr__(self) -> str:
        return f"<InterviewTelemetry id={self.id} event='{self.event_type}' severity='{self.severity}' duration={self.duration_seconds}s>"

