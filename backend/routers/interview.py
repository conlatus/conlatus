import asyncio
import logging
import os
import sys
import uuid
from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Request, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

# Ensure backend root is always on sys.path for absolute imports
_backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _backend_dir not in sys.path:
    sys.path.insert(0, _backend_dir)

logger = logging.getLogger(__name__)

try:
    from core.firebase import upload_file_to_storage
except ImportError:
    try:
        from backend.core.firebase import upload_file_to_storage
    except ImportError:
        upload_file_to_storage = None

try:
    from core.ratelimit import limiter
    from api.deps import verify_interview_token, get_db, require_session_owner
    from core.security import create_interview_token
    # Re-exported deliberately: tests patch `routers.interview.llm_evaluator`.
    from core.llm import llm_evaluator  # noqa: F401
    from services.rubric_scoring import calculate_verdict
    from core.session import session_store
    from core.stt import stt_transcriber
    from core.interview_store import interview_store
    from models.interview import Interview
    from models.role import Role
    from models.telemetry import InterviewTelemetry
    from models.schemas import (
        CandidateMessageRequest,
        CandidateMessageResponse,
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
    from core.config import settings
    import rubric_config
except ImportError:
    from backend.core.ratelimit import limiter
    from backend.api.deps import verify_interview_token, get_db, require_session_owner
    from backend.core.security import create_interview_token
    from backend.core.llm import llm_evaluator  # noqa: F401
    from backend.services.rubric_scoring import calculate_verdict
    from backend.core.session import session_store
    from backend.core.stt import stt_transcriber
    from backend.core.interview_store import interview_store
    from backend.models.interview import Interview
    from backend.models.role import Role
    from backend.models.telemetry import InterviewTelemetry
    from backend.models.schemas import (
        CandidateMessageRequest,
        CandidateMessageResponse,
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
    from backend.core.config import settings
    import backend.rubric_config as rubric_config

# Starlette renamed 413; keep a single constant that exists on every version.
HTTP_413_CONTENT_TOO_LARGE = getattr(
    status, "HTTP_413_CONTENT_TOO_LARGE", 413
)

router = APIRouter(prefix="/interview", tags=["interview"])


def _is_placeholder_candidate(name: Optional[str], email: Optional[str]) -> bool:
    """True when the DB row still holds the auto-generated invite placeholders."""
    name_norm = (name or "").strip().lower()
    email_norm = (email or "").strip().lower()
    return name_norm in ("", "pending candidate") or email_norm.startswith("candidate-")


async def _load_interview_record(code: str, db: AsyncSession) -> Optional[Interview]:
    """Fetch an Interview row by UUID or candidate token (role/company eager-loaded)."""
    query = select(Interview).options(selectinload(Interview.role).selectinload(Role.company))
    try:
        stmt = query.where(Interview.id == uuid.UUID(str(code)))
    except ValueError:
        stmt = query.where(Interview.token == str(code))

    res = await db.execute(stmt)
    return res.scalar_one_or_none()


async def _resolve_interview_metadata(code: str, db: AsyncSession) -> Optional[dict]:
    """Helper to find interview config in memory store or database."""
    clean_code = code.strip()

    # 1. Check in-memory store (cache hit still resolves the DB row when the
    #    invite was persisted, so joining can fill in candidate details).
    config = interview_store.get_interview(clean_code)
    if config:
        meta = {
            "id": config.id,
            "role_title": config.role_title,
            "company_name": config.company_name,
            "duration_minutes": config.duration_minutes,
            "config": config,
        }
        db_record = await _load_interview_record(config.id, db)
        if db_record is not None:
            meta["db_record"] = db_record
        return meta

    # 2. Check DEMO code
    if clean_code.lower() in ("demo", "demo-interview"):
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

    # 3. Check database
    try:
        interview_record = await _load_interview_record(clean_code, db)

        if interview_record:
            role_title = interview_record.role.title if interview_record.role else "Software Engineer"
            company_name = interview_record.role.company.name if (interview_record.role and interview_record.role.company) else "Conlatus Partner"
            
            # If not in memory store, rebuild config (cached read-through)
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
                )
                interview_store.create_interview(cached_config)

            return {
                "id": record_id,
                "role_title": role_title,
                "company_name": company_name,
                "duration_minutes": 30,
                "config": cached_config,
                "db_record": interview_record,
            }
    except Exception as e:
        logger.warning(f"Error querying interview from DB for code '{clean_code}': {e}")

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
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """Verifies candidate credentials and issues candidate session token."""
    meta = await _resolve_interview_metadata(req_data.interview_code, db)
    if not meta:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invalid interview code. Please verify the code or link provided by your recruiter.",
        )

    interview_id = meta["id"]
    token = create_interview_token(interview_id=interview_id, candidate_email=req_data.candidate_email)

    # Link the candidate to their DB row. Placeholder invite rows
    # ("Pending Candidate" + generated email) are claimed by whoever joins first;
    # a row already claimed by a different candidate is left untouched.
    db_record = meta.get("db_record")
    if db_record is not None:
        try:
            name = (req_data.candidate_name or "").strip()
            email = (req_data.candidate_email or "").strip().lower()
            same_candidate = (db_record.candidate_email or "").strip().lower() == email

            if same_candidate or _is_placeholder_candidate(
                db_record.candidate_name, db_record.candidate_email
            ):
                db_record.candidate_name = name or db_record.candidate_name
                db_record.candidate_email = email or db_record.candidate_email

            if db_record.status in ("created", None, ""):
                db_record.status = "in_progress"
            await db.flush()
        except Exception as e:
            await db.rollback()
            logger.warning("Failed to update candidate DB info on join: %s", e)

    # Candidate token is HttpOnly: it is only ever read by the browser to
    # authorize XHR uploads, never by page JavaScript.
    response.set_cookie(
        key="candidate_token",
        value=token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.COOKIE_SAMESITE,
        max_age=86400 * settings.INTERVIEW_TOKEN_EXPIRE_DAYS,
        path="/",
    )

    return JoinInterviewResponse(
        interview_id=interview_id,
        access_token=token,
        token_type="bearer",
        role_title=meta["role_title"],
        company_name=meta["company_name"],
        duration_minutes=meta["duration_minutes"],
        candidate_name=req_data.candidate_name,
        candidate_email=req_data.candidate_email,
    )


@router.post("/start", response_model=StartInterviewResponse)
@limiter.limit("5/minute")
def start_interview(
    request: Request,
    response: Response,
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
            # Fall back to default rubric config if not explicitly found
            logger.info(f"Custom interview {target_interview_id} not in memory, using default rubric config.")

    bound_interview_id = (
        (config.id if config else None)
        or token_payload.get("sub")
    )
    session = session_store.create_session(
        candidate_id=candidate_id,
        config=config,
        interview_id=bound_interview_id,
    )

    if config and config.questions:
        first_question = config.questions[0]["text"]
        role_title = config.role_title
        company_name = config.company_name
    else:
        first_question = rubric_config.QUESTIONS[0]["text"]
        role_title = rubric_config.ROLE_TITLE
        company_name = None

    session.add_turn(role="interviewer", content=first_question)

    # Synchronize interview session initialization to Firestore database
    try:
        from services.firestore_service import firestore_service
        firestore_service.sync_session_bg(
            session_id=session.session_id,
            role_title=role_title,
            company_name=company_name or "Conlatus",
            candidate_id=candidate_id,
            candidate_email=token_payload.get("email"),
            candidate_name=token_payload.get("name"),
            initial_question=first_question,
            config=config.model_dump() if config else None,
        )
    except Exception as fs_err:
        logger.debug(f"Firestore session sync notice: {fs_err}")

    return StartInterviewResponse(
        session_id=session.session_id,
        status=session.status,
        question=first_question,
        current_question_index=session.current_question_index,
        role_title=role_title,
        company_name=company_name,
    )


def _maybe_queue_report(session_id: str, response: CandidateMessageResponse, bg_tasks: BackgroundTasks) -> None:
    """Queue report synthesis exactly once per completed session."""
    if response.status not in ("completed", "length_limited"):
        return
    try:
        interview_uuid = uuid.UUID(session_id)
    except (ValueError, TypeError, AttributeError):
        logger.debug("Session %s is not a UUID; skipping report generation.", session_id)
        return

    try:
        from services.report_generator import report_generator
    except ImportError:
        from backend.services.report_generator import report_generator

    bg_tasks.add_task(report_generator.generate_report_background, interview_uuid)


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

    # Synchronize conversation turn and status to Firestore database
    try:
        from services.firestore_service import firestore_service
        candidate_turn = {
            "role": "candidate",
            "content": candidate_text,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "audio_url": audio_url,
        }
        firestore_service.append_turn_bg(
            session_id=session_id,
            turn_data=candidate_turn,
            next_question=next_question_text,
            status=session.status,
            verdict=verdict_res.model_dump() if verdict_res else None,
        )
    except Exception as fs_turn_err:
        logger.debug(f"Firestore turn sync notice: {fs_turn_err}")

    return CandidateMessageResponse(
        session_id=session.session_id,
        status=session.status,
        next_question=next_question_text,
        is_followup=is_followup,
        verdict=verdict_res,
        transcript=transcript,
        audio_url=audio_url,
    )


@router.post("/{session_id}/message", response_model=CandidateMessageResponse)
@limiter.limit("20/minute")
def submit_candidate_message(
    request: Request,
    response: Response,
    session_id: str,
    req_data: CandidateMessageRequest,
    bg_tasks: BackgroundTasks,
    token_payload: dict = Depends(require_session_owner),
):
    """Processes candidate typed text response through interview loop."""
    response = _process_candidate_turn(session_id, candidate_text=req_data.message)
    _maybe_queue_report(session_id, response, bg_tasks)
    return response


@router.post("/{session_id}/audio-message", response_model=CandidateMessageResponse)
@limiter.limit("20/minute")
async def submit_candidate_audio_message(
    request: Request,
    response: Response,
    session_id: str,
    bg_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    token_payload: dict = Depends(require_session_owner),
):
    """Transcribe a recorded answer (Groq Whisper) and run it through the loop."""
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

    # Stream with a hard byte cap so a hostile/garbled client cannot buffer
    # arbitrarily large payloads into memory.
    max_bytes = settings.MAX_AUDIO_UPLOAD_BYTES
    chunks = []
    total = 0
    while True:
        chunk = await file.read(256 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Audio recording exceeds the {max_bytes // (1024 * 1024)}MB limit.",
            )
        chunks.append(chunk)
    audio_bytes = b"".join(chunks)

    if not audio_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Empty audio payload or audio recording was too short. Please speak clearly into the mic and try again.",
        )

    filename = (file.filename or "audio.webm").split("/")[-1].split("\\")[-1]
    try:
        # Whisper upload is blocking I/O: keep it off the event loop.
        transcript = await asyncio.to_thread(stt_transcriber.transcribe_audio, audio_bytes, filename)
    except Exception as e:
        logger.warning("Transcription failed for session %s: %s", session_id, e)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Audio transcription is temporarily unavailable. Please try speaking again.",
        )

    if not transcript or not transcript.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not detect clear speech in the recording. Please speak clearly and try again.",
        )

    # Persist the recording to Cloud Storage (best-effort, off the event loop).
    audio_url = None
    if upload_file_to_storage and settings.FIREBASE_ENABLED:
        allowed_types = {"audio/webm", "audio/wav", "audio/x-wav", "audio/mpeg", "audio/mp4", "audio/ogg", "audio/webm;codecs=opus"}
        content_type = (file.content_type or "audio/webm").lower()
        if content_type in allowed_types:
            try:
                dest_blob = f"interviews/{session_id}/audio/{uuid.uuid4().hex}_{filename}"
                audio_url = await asyncio.to_thread(
                    upload_file_to_storage,
                    file_bytes=audio_bytes,
                    destination_blob_path=dest_blob,
                    content_type=content_type,
                    is_public=False,
                )
            except Exception as e:
                logger.warning("Firebase Storage upload failed for %s: %s", session_id, e)
        else:
            logger.info("Skipping audio upload with unsupported content type %s", content_type)

    response = _process_candidate_turn(
        session_id,
        candidate_text=transcript.strip(),
        transcript=transcript.strip(),
        audio_url=audio_url,
    )
    _maybe_queue_report(session_id, response, bg_tasks)
    return response


@router.get("/{session_id}/status", response_model=SessionStatusResponse)
def get_session_status(session_id: str, token_payload: dict = Depends(require_session_owner)):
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
    response: Response,
    session_id: str,
    req_data: TelemetryBatchRequest,
    db: AsyncSession = Depends(get_db),
    token_payload: dict = Depends(require_session_owner),
):
    """
    Ingests batch visual proctoring events (face absence, multi-face, off-screen gaze).
    Records into database linked to the interview session.
    """
    if len(req_data.events) > settings.MAX_TELEMETRY_EVENTS_PER_BATCH:
        raise HTTPException(
            status_code=HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Telemetry batch exceeds {settings.MAX_TELEMETRY_EVENTS_PER_BATCH} events.",
        )
    try:
        interview_uuid = uuid.UUID(session_id)
    except ValueError:
        interview_uuid = None

    events_to_add = []
    for item in req_data.events:
        ts = None
        if item.timestamp:
            try:
                ts = datetime.fromisoformat(item.timestamp.replace("Z", "+00:00"))
            except Exception:
                ts = datetime.now(timezone.utc)
        else:
            ts = datetime.now(timezone.utc)

        if interview_uuid:
            event_obj = InterviewTelemetry(
                interview_id=interview_uuid,
                event_type=item.event_type,
                severity=item.severity,
                duration_seconds=item.duration_seconds,
                timestamp=ts,
                metadata_json=item.metadata or {},
            )
            events_to_add.append(event_obj)

    recorded = 0
    if events_to_add:
        db.add_all(events_to_add)
        try:
            await db.flush()
            recorded = len(events_to_add)
        except Exception as persist_err:
            # Telemetry is observational: a missing interview row (demo/expired
            # sessions) or a transient write error must never break the candidate.
            await db.rollback()
            logger.warning("Telemetry persistence skipped for session %s: %s", session_id, persist_err)

    # Synchronize telemetry events to Firestore database
    try:
        from services.firestore_service import firestore_service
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
        firestore_service.record_telemetry_bg(
            session_id=session_id,
            events=raw_events,
        )
    except Exception as fs_tel_err:
        logger.debug(f"Firestore telemetry sync notice: {fs_tel_err}")

    return TelemetryBatchResponse(
        status="ok",
        events_recorded=recorded or len(req_data.events),
    )
