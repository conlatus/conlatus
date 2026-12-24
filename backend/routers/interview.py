import logging
import os
import sys
import uuid
from datetime import datetime, timezone
from typing import Dict, Optional
from fastapi import APIRouter, File, HTTPException, UploadFile, status, Depends, Request, Response, BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

# Ensure backend root is always on sys.path for absolute imports
_backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _backend_dir not in sys.path:
    sys.path.insert(0, _backend_dir)

logger = logging.getLogger(__name__)

from routers.auth import limiter
from api.deps import verify_interview_token, get_db
from core.security import create_interview_token
from core.llm import llm_evaluator
from core.config import settings
from services.rubric_scoring import calculate_verdict
from core.session import session_store
from core.stt import stt_transcriber
from core.interview_store import interview_store
from models.interview import Interview
from models.role import Role
from models.company import Company
from dal import get_dal
from models.schemas import (
    CandidateMessageRequest,
    CandidateMessageResponse,
    RubricEvidenceItem,
    SessionStatusResponse,
    StartInterviewRequest,
    StartInterviewResponse,
    VerdictResult,
    InterviewConfig,
    InterviewDetailsResponse,
    JoinInterviewRequest,
    JoinInterviewResponse,
    TelemetryBatchRequest,
    TelemetryBatchResponse,
)
import rubric_config

router = APIRouter(prefix="/interview", tags=["interview"])


async def _resolve_interview_metadata(code: str, db: AsyncSession) -> Optional[dict]:
    """Helper to find interview config in memory store or database by UUID, access_code, or token."""
    clean_code = code.strip()

    # 1. Check in-memory store (skip for DEMO so DB-backed DEMO row is preferred when present)
    is_demo_code = clean_code.lower() in ("demo", "demo-interview")
    if not is_demo_code:
        config = interview_store.get_interview(clean_code)
        if config:
            return {
                "id": config.id,
                "role_title": config.role_title,
                "company_name": config.company_name,
                "duration_minutes": config.duration_minutes,
                "config": config,
            }

    # 2. Check database (supports UUID, access_code, or token — including DEMO)
    try:
        dal = get_dal(db)
        interview_record = await dal.get_interview_by_code(clean_code)

        if interview_record:
            role_title = interview_record.role.title if interview_record.role else "Software Engineer"
            company_name = interview_record.role.company.name if (interview_record.role and interview_record.role.company) else "Conlatus Partner"
            
            # If not in memory store, rebuild config
            record_id = str(interview_record.id)
            cached_config = interview_store.get_interview(record_id)
            if not cached_config:
                rubric = interview_record.role.rubric if (interview_record.role and interview_record.role.rubric) else rubric_config.RUBRIC_CRITERIA
                cached_config = InterviewConfig(
                    id=record_id,
                    role_title=role_title,
                    company_name=company_name,
                    duration_minutes=30,
                    job_description=interview_record.role.description if interview_record.role else "",
                    questions=[{"id": f"q{i+1}", "text": q["text"], "maps_to": list(rubric.keys())} for i, q in enumerate(rubric_config.QUESTIONS)],
                    rubric_criteria=rubric,
                    access_code=interview_record.access_code,
                    candidate_email=interview_record.candidate_email,
                )
                interview_store.create_interview(cached_config)

            return {
                "id": record_id,
                "role_title": role_title,
                "company_name": company_name,
                "duration_minutes": cached_config.duration_minutes if cached_config else 30,
                "config": cached_config,
                "db_record": interview_record,
            }
    except Exception as e:
        logger.warning(f"Error querying interview from DB for code '{clean_code}': {e}")

    # 3. Fallback in-memory DEMO config if DB has no DEMO row
    if is_demo_code:
        demo_id = "demo-session"
        demo_config = InterviewConfig(
            id=demo_id,
            role_title="Junior Web Developer — Fundamentals",
            company_name="Conlatus AI",
            duration_minutes=15,
            job_description="Introductory technical assessment on basic web and programming fundamentals (HTML, CSS, variables, languages).",
            questions=[{"id": q["id"], "text": q["text"], "maps_to": list(rubric_config.RUBRIC_CRITERIA.keys())} for q in rubric_config.QUESTIONS],
            rubric_criteria=rubric_config.RUBRIC_CRITERIA,
        )
        interview_store.create_interview(demo_config)
        return {
            "id": demo_id,
            "role_title": demo_config.role_title,
            "company_name": demo_config.company_name,
            "duration_minutes": demo_config.duration_minutes,
            "config": demo_config,
        }

    return None


@router.get("/details/{code}", response_model=InterviewDetailsResponse)
async def get_interview_details(code: str, db: AsyncSession = Depends(get_db)):
    """Retrieves public metadata for candidate onboarding before interview starts."""
    meta = await _resolve_interview_metadata(code, db)
    if not meta:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Interview access code is invalid or expired. Please check your invitation.",
        )

    return InterviewDetailsResponse(
        interview_id=meta["id"],
        role_title=meta["role_title"],
        company_name=meta["company_name"],
        duration_minutes=meta["duration_minutes"],
        is_valid=True,
    )


@router.post("/join", response_model=JoinInterviewResponse)
async def join_interview(
    req_data: JoinInterviewRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """
    Verifies candidate credentials, validates single-use access code and expiration,
    records usage in DB, and issues candidate session token with 'seb': true and client IP.
    """
    meta = await _resolve_interview_metadata(req_data.interview_code, db)
    if not meta:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invalid interview code. Please verify the code or link provided by your recruiter.",
        )

    db_record: Optional[Interview] = meta.get("db_record")
    now_utc = datetime.now(timezone.utc)

    is_demo_code = req_data.interview_code.strip().lower() in ("demo", "demo-interview")

    # Validate single-use, expiration, and candidate email if DB record is present (skip locks for DEMO)
    if db_record and not is_demo_code:
        # Check single-use
        if db_record.access_code_used or db_record.status in ("completed", "length_limited"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This access code has already been used. Each interview link or code is single-use.",
            )

        # Check expiration
        if db_record.access_code_expires_at:
            expires_at = db_record.access_code_expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if now_utc > expires_at:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="This access code has expired. Please contact your recruiter for a new link.",
                )

        # Check candidate email tie (unless generic placeholder)
        if db_record.candidate_email and not db_record.candidate_email.endswith("@applicant.com"):
            if db_record.candidate_email.strip().lower() != req_data.candidate_email.strip().lower():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"This access code was issued specifically for a different candidate email ({db_record.candidate_email}).",
                )

    interview_id = meta["id"]
    duration_minutes = meta.get("duration_minutes", 30)

    # Extract client IP
    client_ip = request.headers.get("x-forwarded-for")
    if client_ip:
        client_ip = client_ip.split(",")[0].strip()
    elif request.client:
        client_ip = request.client.host
    else:
        client_ip = "127.0.0.1"

    # Generate token with "seb": true, request IP, and duration + buffer
    token = create_interview_token(
        interview_id=interview_id,
        candidate_email=req_data.candidate_email.strip(),
        duration_minutes=duration_minutes,
        buffer_minutes=15,
        client_ip=client_ip,
        seb=True,
    )

    # Update candidate DB info and mark access code used
    if db_record:
        try:
            dal = get_dal(db)
            await dal.mark_interview_started(
                interview_record=db_record,
                candidate_name=req_data.candidate_name,
                candidate_email=req_data.candidate_email,
                started_at=now_utc,
            )
        except Exception as e:
            logger.warning(f"Failed to update candidate DB info on join: {e}")

    # Set candidate auth cookie for seamless browser calls with httponly=True
    cookie_max_age = (duration_minutes + 15) * 60
    response.set_cookie(
        key="candidate_token",
        value=token,
        httponly=True,
        samesite="lax",
        max_age=cookie_max_age,
        path="/",
    )

    return JoinInterviewResponse(
        interview_id=interview_id,
        access_token=token,
        token_type="bearer",
        role_title=meta["role_title"],
        company_name=meta["company_name"],
        duration_minutes=duration_minutes,
        candidate_name=req_data.candidate_name,
        candidate_email=req_data.candidate_email,
    )


@router.post("/start", response_model=StartInterviewResponse)
@limiter.limit("5/minute")
def start_interview(
    request: Request,
    req_data: StartInterviewRequest,
    token_payload: dict = Depends(verify_interview_token),
):
    """Starts a new interview session."""
    target_interview_id = req_data.interview_id or token_payload.get("sub")
    candidate_id = req_data.candidate_id
    if candidate_id == "candidate-1" and token_payload.get("email"):
        candidate_id = token_payload.get("email")

    config = None
    if target_interview_id:
        config = interview_store.get_interview(target_interview_id)
        if not config:
            logger.info(f"Custom interview {target_interview_id} not in memory, using default rubric config.")

    session = session_store.create_session(candidate_id=candidate_id, config=config)
    if target_interview_id:
        session.interview_id = target_interview_id

    if config and config.questions:
        first_question = config.questions[0]["text"]
        role_title = config.role_title
        company_name = config.company_name
    else:
        first_question = rubric_config.QUESTIONS[0]["text"]
        role_title = rubric_config.ROLE_TITLE
        company_name = None

    session.add_turn(role="interviewer", content=first_question)

    return StartInterviewResponse(
        session_id=session.session_id,
        status=session.status,
        question=first_question,
        current_question_index=session.current_question_index,
        role_title=role_title,
        company_name=company_name,
    )


def _process_candidate_turn(
    session_id: str,
    candidate_text: str,
    transcript: Optional[str] = None,
    audio_url: Optional[str] = None,
) -> CandidateMessageResponse:
    """Core interview turn handler shared by typed text and transcribed audio messages."""
    session = session_store.get_session(session_id)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Interview session '{session_id}' not found.",
        )

    if session.status in ("completed", "length_limited"):
        return CandidateMessageResponse(
            session_id=session.session_id,
            status=session.status,
            next_question=None,
            is_followup=False,
            verdict=session.verdict,
            transcript=transcript or candidate_text,
            audio_url=audio_url,
        )

    # 1. Record candidate response turn
    session.add_turn(role="candidate", content=candidate_text, audio_url=audio_url)

    # 2. Delegate to dialogue manager
    try:
        from services.dialogue_manager import dialogue_manager
    except ImportError:
        from backend.services.dialogue_manager import dialogue_manager

    try:
        is_followup, next_question_text = dialogue_manager.process_turn(session_id, candidate_text)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to process dialogue turn: {str(e)}"
        )

    verdict_res = None
    if session.status in ("completed", "length_limited"):
        active_rubric_criteria = session.interview_config.rubric_criteria if session.interview_config else rubric_config.RUBRIC_CRITERIA
        active_verdict_threshold = session.interview_config.verdict_threshold if session.interview_config else rubric_config.VERDICT_THRESHOLD
        verdict_dict = calculate_verdict(
            rubric_evidence=session.rubric_evidence,
            rubric_criteria=active_rubric_criteria,
            verdict_threshold=active_verdict_threshold,
        )
        verdict_res = VerdictResult(**verdict_dict)
        session.verdict = verdict_res
        next_question_text = None

    return CandidateMessageResponse(
        session_id=session.session_id,
        status=session.status,
        next_question=next_question_text,
        is_followup=is_followup,
        verdict=verdict_res,
        transcript=transcript,
        audio_url=audio_url,
    )


async def _finalize_interview_session(session_id: str, bg_tasks: BackgroundTasks):
    """
    Cleanly transition an interview session to completed, persist turn transcripts
    to SQLite, mark status as 'completed', and queue asynchronous report synthesis.
    """
    session = session_store.get_session(session_id)
    if not session:
        return
    session.status = "completed"
    raw_id = getattr(session, "interview_id", None) or session_id
    try:
        target_uuid = uuid.UUID(str(raw_id))
    except Exception:
        target_uuid = None

    if target_uuid:
        try:
            from core.database import AsyncSessionLocal
            from dal import get_dal
            from services.report_generator import report_generator
            async with AsyncSessionLocal() as db_session:
                dal = get_dal(db_session)
                transcripts = getattr(session, "transcripts", None) or getattr(session, "conversation_history", None)
                if transcripts:
                    await dal.save_transcripts(target_uuid, transcripts)
                await dal.mark_interview_completed(target_uuid)
            bg_tasks.add_task(report_generator.generate_report_background, target_uuid)
            logger.info(f"[INTERVIEW] Finalized interview {target_uuid} and scheduled report synthesis.")
        except Exception as e:
            logger.error(f"[INTERVIEW] Failed during interview session finalization: {e}")


@router.post("/{session_id}/message", response_model=CandidateMessageResponse)
@limiter.limit("20/minute")
async def submit_candidate_message(
    request: Request,
    session_id: str,
    req_data: CandidateMessageRequest,
    bg_tasks: BackgroundTasks,
    token_payload: dict = Depends(verify_interview_token),
):
    """Processes candidate typed text response through interview loop."""
    import asyncio
    response = await asyncio.to_thread(_process_candidate_turn, session_id, candidate_text=req_data.message)
    if response.status in ("completed", "length_limited"):
        await _finalize_interview_session(session_id, bg_tasks)
    return response


@router.post("/{session_id}/audio-message", response_model=CandidateMessageResponse)
@limiter.limit("20/minute")
async def submit_candidate_audio_message(
    request: Request,
    session_id: str,
    bg_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    token_payload: dict = Depends(verify_interview_token),
):
    """Transcribes audio message via Groq Whisper and feeds transcript through interview loop."""
    import asyncio
    session = session_store.get_session(session_id)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Interview session '{session_id}' not found.",
        )
    
    if session.status in ("completed", "length_limited"):
        return CandidateMessageResponse(
            session_id=session.session_id,
            status=session.status,
            next_question=None,
            is_followup=False,
            verdict=session.verdict,
            transcript="(Interview is already completed)",
        )

    audio_bytes = await file.read()
    if not audio_bytes or len(audio_bytes) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Empty audio payload or audio recording was too short. Please speak clearly into the mic and try again.",
        )
    
    filename = file.filename or "audio.webm"
    try:
        transcript = await asyncio.to_thread(stt_transcriber.transcribe_audio, audio_bytes, filename=filename)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Audio transcription error: {str(e)}. Please try speaking again.",
        )

    if not transcript or not transcript.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not detect clear speech in the recording. Please speak clearly and try again.",
        )

    # Persist audio recording locally on disk
    audio_url = None
    try:
        session_audio_dir = os.path.join(settings.AUDIO_UPLOAD_DIR, str(session_id))
        os.makedirs(session_audio_dir, exist_ok=True)
        saved_filename = f"{uuid.uuid4().hex}_{filename}"
        saved_path = os.path.join(session_audio_dir, saved_filename)
        with open(saved_path, "wb") as f:
            f.write(audio_bytes)
        audio_url = f"/uploads/audio/{session_id}/{saved_filename}"
    except Exception as audio_err:
        logger.warning(f"Could not persist audio recording locally: {audio_err}")

    response = await asyncio.to_thread(
        _process_candidate_turn,
        session_id,
        candidate_text=transcript.strip(),
        transcript=transcript.strip(),
        audio_url=audio_url,
    )
    if response.status in ("completed", "length_limited"):
        await _finalize_interview_session(session_id, bg_tasks)
    return response


@router.post("/{session_id}/end")
async def end_interview_session(
    session_id: str,
    bg_tasks: BackgroundTasks,
    token_payload: dict = Depends(verify_interview_token),
):
    """
    Explicitly ends an interview session, persists transcripts to DB,
    marks interview as completed in SQLite, and triggers background report generation.
    """
    session = session_store.get_session(session_id)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Interview session '{session_id}' not found.",
        )
    await _finalize_interview_session(session_id, bg_tasks)
    return {"status": "completed", "session_id": session_id, "message": "Interview completed successfully"}


@router.get("/{session_id}/status", response_model=SessionStatusResponse)
def get_session_status(session_id: str, token_payload: dict = Depends(verify_interview_token)):
    """Returns current status and evidence of an interview session."""
    session = session_store.get_session(session_id)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Interview session '{session_id}' not found.",
        )

    return SessionStatusResponse(
        session_id=session.session_id,
        candidate_id=session.candidate_id,
        status=session.status,
        role_title=session.role_title,
        current_question_index=session.current_question_index,
        current_question_followup_count=session.current_question_followup_count,
        total_turns=session.total_turns,
        conversation_history=session.conversation_history,
        rubric_evidence=session.rubric_evidence,
        verdict=session.verdict,
    )


@router.post("/{session_id}/telemetry", response_model=TelemetryBatchResponse)
@limiter.limit("60/minute")
async def record_interview_telemetry(
    request: Request,
    session_id: str,
    req_data: TelemetryBatchRequest,
    db: AsyncSession = Depends(get_db),
    token_payload: dict = Depends(verify_interview_token),
):
    """
    Ingests batch visual proctoring events (face absence, multi-face, off-screen gaze).
    Records into active database (SQLite) linked to the interview session.
    """
    session = session_store.get_session(session_id)
    raw_interview_id = (
        token_payload.get("sub")
        or (getattr(session, "interview_id", None) if session else None)
        or session_id
    )
    try:
        interview_uuid = uuid.UUID(str(raw_interview_id))
    except ValueError:
        interview_uuid = None

    recorded_count = 0
    if interview_uuid:
        raw_events = [
            {
                "event_type": item.event_type,
                "severity": item.severity,
                "duration_seconds": item.duration_seconds,
                "timestamp": item.timestamp,
                "metadata": item.metadata,
            }
            for item in req_data.events
        ]
        dal = get_dal(db)
        try:
            recorded_count = await dal.record_telemetry_batch(
                interview_id=interview_uuid,
                events=raw_events,
            )
        except Exception as exc:
            await db.rollback()
            logger.warning(f"Skipping telemetry persistence for {interview_uuid}: {exc}")

    return TelemetryBatchResponse(
        status="ok",
        events_recorded=recorded_count or len(req_data.events),
    )
