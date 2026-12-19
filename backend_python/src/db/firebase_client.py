"""
Firebase Admin SDK client — singleton initialization and client factories.

Performance: firebase_admin.firestore and firebase_admin.storage are lazy-imported
inside their factory functions to avoid loading google.cloud.firestore_v1 (and its
~14s google.api_core protobuf chain) at module import time. Only credentials and
initialize_app are imported eagerly since init_firebase() is called early.
"""
import logging
import os
from typing import TYPE_CHECKING, Any

import firebase_admin
import google.auth
import google.auth.transport.requests
from firebase_admin import credentials, initialize_app
from google.auth import compute_engine, iam
from google.auth import credentials as google_credentials
from src.core.config import settings

if TYPE_CHECKING:
    # Type-only: google.cloud.firestore is lazy-imported inside the factories
    # below to keep module import fast (see docstring); this import is erased at
    # runtime and only gives the global its proper type.
    from google.cloud import firestore as google_firestore

logger = logging.getLogger(__name__)

# Global credential cache
_cached_cred = None
_async_db_client: "google_firestore.AsyncClient | None" = None


_CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"


class _IamSigningCredentials(compute_engine.Credentials, google_credentials.Signing):
    """Metadata-server credentials that can also sign, through IAM signBlob.

    Tokens for Firestore, Storage and Auth come from the metadata server as
    usual: only a signature (signed Storage URLs) calls IAM, so a signing
    failure never takes data access down with it. Keeps the parent's
    constructor, which `_make_copy` (`with_scopes`, ...) calls.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._iam_signer: iam.Signer | None = None

    @property
    def signer(self) -> iam.Signer:
        if self._iam_signer is None:
            self._iam_signer = iam.Signer(
                google.auth.transport.requests.Request(), self, self.service_account_email
            )
        return self._iam_signer

    @property
    def signer_email(self) -> str:
        return self.service_account_email

    def sign_bytes(self, message: bytes) -> bytes:
        return self.signer.sign(message)


class _KeylessCredential(credentials.Base):
    """The runtime service account as a Firebase Admin credential, without a key.

    SECURITY (SYD-SEC-10): a long-lived service account key in the environment
    was the only way to Firestore, Storage and Auth. Cloud Run's own service
    account (metadata server) needs none. Signatures (signed Storage URLs, the
    passkey custom tokens) go through IAM signBlob, which needs
    roles/iam.serviceAccountTokenCreator on the account itself. Firebase Auth
    signs custom tokens with google.auth's IAM signer when the account email is
    the `serviceAccountId` app option (set in `init_firebase`).
    """

    def __init__(self, google_cred: _IamSigningCredentials, project_id: str | None):
        self._google_cred = google_cred
        self._project_id = project_id

    def get_credential(self) -> _IamSigningCredentials:
        return self._google_cred

    @property
    def project_id(self) -> str | None:
        return self._project_id

    @property
    def service_account_email(self) -> str:
        return self._google_cred.service_account_email


def _keyless_credential() -> _KeylessCredential:
    """Credential of the runtime service account, able to sign through IAM."""
    source, adc_project = google.auth.default(scopes=[_CLOUD_PLATFORM_SCOPE])
    if not isinstance(source, compute_engine.Credentials):
        raise RuntimeError(
            "No Firebase key configured and not running as a Google Cloud service account: "
            "set FIREBASE_CREDENTIALS or FIREBASE_PRIVATE_KEY for local development."
        )
    # "default" until the metadata server is asked: refresh gives the real email
    # (and fails here, at startup, if the metadata server cannot give a token).
    source.refresh(google.auth.transport.requests.Request())
    signing = _IamSigningCredentials(
        service_account_email=source.service_account_email,
        scopes=[_CLOUD_PLATFORM_SCOPE],
        universe_domain=source.universe_domain,
    )
    logger.info("Using the runtime service account (no key)")
    return _KeylessCredential(signing, settings.FIREBASE_PROJECT_ID or adc_project)


def init_firebase():
    """Initialize Firebase Admin SDK if not already initialized."""
    global _cached_cred

    # Idempotency Check (Robust)
    try:
        app = firebase_admin.get_app()
        if _cached_cred is None:
            _cached_cred = app.credential
        return
    except ValueError:
        # Not initialized, proceed to init
        pass

    try:
        # Check for service account JSON file (Production Secret or Local)
        # Priority 1: settings.FIREBASE_CREDENTIALS (if set)
        # Priority 2: /secrets/service-account.json (Cloud Run default)
        # Priority 3: firebase-service-account.json (Local default)

        cert_path = settings.FIREBASE_CREDENTIALS
        if not cert_path and os.path.exists('/secrets/service-account.json'):
            cert_path = '/secrets/service-account.json'
        elif not cert_path and os.path.exists('firebase-service-account.json'):
            cert_path = 'firebase-service-account.json'

        if cert_path and os.path.exists(cert_path):
            cred = credentials.Certificate(cert_path)
            logger.info(f"Using service account: {cert_path}")
        elif settings.FIREBASE_PRIVATE_KEY:
            # Priority 4: a key in environment variables (local development)
            logger.info("Using environment variables for Firebase Creds")
            cred = credentials.Certificate({
                'type': 'service_account',
                'project_id': settings.FIREBASE_PROJECT_ID,
                'private_key_id': settings.FIREBASE_PRIVATE_KEY_ID,
                # Handle newline escaping in private key
                'private_key': settings.FIREBASE_PRIVATE_KEY.replace('\\n', '\n'),
                'client_email': settings.FIREBASE_CLIENT_EMAIL,
                'client_id': settings.FIREBASE_CLIENT_ID,
                'auth_uri': 'https://accounts.google.com/o/oauth2/auth',
                'token_uri': 'https://oauth2.googleapis.com/token',
            })
        else:
            # Priority 5 (Cloud Run): no key at all, the runtime service account.
            cred = _keyless_credential()

        options: dict[str, str] = {}
        if settings.FIREBASE_STORAGE_BUCKET:
            options['storageBucket'] = settings.FIREBASE_STORAGE_BUCKET
        if isinstance(cred, _KeylessCredential):
            options['serviceAccountId'] = cred.service_account_email
        initialize_app(cred, options or None)

        _cached_cred = cred  # Cache for generic Google Cloud clients
        logger.info("Firebase Admin SDK initialized")

    except ValueError as ve:
        # If we race-conditioned and it's already init, just ignore
        if "The default Firebase app already exists" in str(ve):
            pass
        else:
            raise ve


def get_firestore_client():
    """Get Sync Firestore client.

    Lazy-imports firebase_admin.firestore to defer google.cloud.firestore_v1
    protobuf loading until first actual Firestore access.
    """
    from firebase_admin import firestore  # Lazy: avoids ~2s google.api_core at module load

    init_firebase()
    return firestore.client()


def get_storage_client():
    """Get Firebase Storage client.

    Lazy-imports firebase_admin.storage to defer GCS proto loading.
    """
    from firebase_admin import storage  # Lazy: avoids GCS proto loading at module load

    init_firebase()
    return storage.bucket()


def get_async_firestore_client():
    """Get Asynchronous Firestore client (google-cloud-firestore).

    Singleton pattern to reuse gRPC channel.
    """
    global _async_db_client
    if _async_db_client:
        return _async_db_client

    from google.cloud import firestore as google_firestore

    init_firebase()

    # Use cached credentials if available
    if _cached_cred:
        # _cached_cred.get_credential() returns google.oauth2.service_account.Credentials
        client = google_firestore.AsyncClient(
            project=_cached_cred.project_id,
            credentials=_cached_cred.get_credential()
        )
    else:
        # Fallback (should rarely happen if init_firebase runs first)
        client = google_firestore.AsyncClient()

    _async_db_client = client
    return client
