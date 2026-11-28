import json
import logging
import os
from typing import Optional, Dict, Any, TYPE_CHECKING
from datetime import timedelta

if TYPE_CHECKING:  # pragma: no cover - typing only
    from firebase_admin import App as FirebaseApp

try:
    import firebase_admin
    from firebase_admin import auth, credentials, storage, firestore
    _FIREBASE_AVAILABLE = True
except ImportError:
    _FIREBASE_AVAILABLE = False

from core.config import settings

logger = logging.getLogger(__name__)

# The SDK is optional at import time, so the handle is typed loosely at runtime
# and precisely for type checkers.
_app: Optional["FirebaseApp"] = None


def get_firebase_app() -> Optional["FirebaseApp"]:
    """
    Returns the initialized Firebase Admin App singleton, or initializes it if credentials are provided.
    Does not crash if credentials are not configured yet.
    """
    global _app

    if not _FIREBASE_AVAILABLE:
        logger.warning("firebase-admin package is not installed.")
        return None

    if _app is not None:
        return _app

    # Check if firebase_admin was already initialized elsewhere
    if len(firebase_admin._apps) > 0:
        _app = firebase_admin.get_app()
        return _app

    cred = None
    app_options: Dict[str, Any] = {}

    if settings.FIREBASE_STORAGE_BUCKET:
        # Strip gs:// prefix if provided
        clean_bucket = settings.FIREBASE_STORAGE_BUCKET.replace("gs://", "").strip()
        app_options["storageBucket"] = clean_bucket

    if settings.FIREBASE_PROJECT_ID:
        app_options["projectId"] = settings.FIREBASE_PROJECT_ID

    # 1. Check for raw Service Account JSON in env
    if settings.FIREBASE_SERVICE_ACCOUNT_JSON:
        try:
            cert_data = json.loads(settings.FIREBASE_SERVICE_ACCOUNT_JSON)
            cred = credentials.Certificate(cert_data)
            logger.info("Initializing Firebase Admin with inline JSON credentials.")
        except Exception as e:
            logger.error(f"Failed to parse FIREBASE_SERVICE_ACCOUNT_JSON: {e}")

    # 2. Check for Service Account file path in env
    if cred is None and settings.FIREBASE_SERVICE_ACCOUNT_PATH:
        path = settings.FIREBASE_SERVICE_ACCOUNT_PATH
        if not os.path.isabs(path):
            # Resolve relative to backend root
            backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            candidate_path = os.path.join(backend_dir, path)
            if os.path.exists(candidate_path):
                path = candidate_path

        if os.path.exists(path):
            try:
                cred = credentials.Certificate(path)
                logger.info(f"Initializing Firebase Admin from file: {path}")
            except Exception as e:
                logger.error(f"Failed to load Firebase credentials from {path}: {e}")
        else:
            logger.warning(f"FIREBASE_SERVICE_ACCOUNT_PATH points to non-existent file: {path}")

    # 3. Initialize app
    try:
        if cred is not None:
            _app = firebase_admin.initialize_app(cred, app_options if app_options else None)
        elif app_options.get("projectId") or app_options.get("storageBucket"):
            # Attempt default application credentials
            _app = firebase_admin.initialize_app(options=app_options)
            logger.info("Initializing Firebase Admin with Application Default Credentials.")
        else:
            logger.info("Firebase Admin credentials not set. Firebase integration remains idle until configured.")
            return None
    except Exception as e:
        logger.warning(f"Could not initialize Firebase Admin: {e}")
        return None

    return _app


def is_firebase_configured() -> bool:
    """Checks whether Firebase Admin has an active initialization."""
    return get_firebase_app() is not None


def verify_firebase_token(id_token: str) -> Dict[str, Any]:
    """
    Verifies a Firebase ID token obtained from Google sign-in on frontend.
    Returns normalized user information dictionary.
    Raises ValueError on token failure.
    """
    app = get_firebase_app()
    if not app:
        raise ValueError(
            "Firebase is not configured on the backend. Please provide FIREBASE_SERVICE_ACCOUNT_PATH or FIREBASE_SERVICE_ACCOUNT_JSON in .env."
        )

    try:
        decoded = auth.verify_id_token(id_token, app=app)
        email = decoded.get("email")
        if not email:
            raise ValueError("Firebase token does not contain a verified email address.")

        return {
            "uid": decoded.get("uid"),
            "email": email.lower(),
            "name": decoded.get("name") or email.split("@")[0],
            "picture": decoded.get("picture"),
            "email_verified": decoded.get("email_verified", False),
            "firebase_claims": decoded,
        }
    except auth.ExpiredIdTokenError:
        raise ValueError("Firebase ID token has expired. Please sign in again.")
    except auth.InvalidIdTokenError as e:
        raise ValueError(f"Invalid Firebase ID token: {str(e)}")
    except Exception as e:
        raise ValueError(f"Failed to verify Firebase token: {str(e)}")


def upload_file_to_storage(
    file_bytes: bytes,
    destination_blob_path: str,
    content_type: str = "audio/webm",
    is_public: bool = True,
) -> Optional[str]:
    """
    Uploads bytes to Firebase Cloud Storage bucket and returns accessible URL.
    Returns None if storage bucket is not configured.
    """
    app = get_firebase_app()
    if not app:
        logger.debug("Firebase not initialized; skipping Cloud Storage upload.")
        return None

    bucket_name = settings.FIREBASE_STORAGE_BUCKET
    if not bucket_name:
        logger.debug("FIREBASE_STORAGE_BUCKET not set; skipping Cloud Storage upload.")
        return None

    clean_bucket = bucket_name.replace("gs://", "").strip()

    try:
        bucket = storage.bucket(clean_bucket, app=app)
        blob = bucket.blob(destination_blob_path)
        blob.upload_from_string(file_bytes, content_type=content_type)

        if is_public:
            try:
                blob.make_public()
                return blob.public_url
            except Exception as e:
                logger.debug(f"Could not make blob public directly ({e}), generating signed URL instead.")

        # Fallback to a signed URL valid for 7 days
        signed_url = blob.generate_signed_url(expiration=timedelta(days=7), method="GET")
        return signed_url
    except Exception as e:
        logger.error(f"Error uploading file to Firebase Storage '{clean_bucket}/{destination_blob_path}': {e}")
        return None


_firestore_client: Optional[Any] = None


def get_firestore_client() -> Optional[Any]:
    """
    Returns the initialized Google Cloud Firestore client singleton.
    Returns None if Firebase Admin is not configured.
    """
    global _firestore_client
    if not _FIREBASE_AVAILABLE:
        logger.warning("firebase-admin is not installed. Firestore client unavailable.")
        return None

    if _firestore_client is not None:
        return _firestore_client

    app = get_firebase_app()
    if not app:
        logger.debug("Firebase App not initialized; Firestore client remains unavailable.")
        return None

    try:
        _firestore_client = firestore.client(app=app)
        logger.info(f"Connected to Cloud Firestore database for project '{_firestore_client.project}'")
        return _firestore_client
    except Exception as e:
        logger.error(f"Failed to initialize Firestore client: {e}")
        return None


def is_firestore_configured() -> bool:
    """Checks whether Firestore client is active and accessible."""
    return get_firestore_client() is not None

