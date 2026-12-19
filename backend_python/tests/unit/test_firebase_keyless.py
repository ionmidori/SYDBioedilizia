"""SYD-SEC-10: on Cloud Run the Firebase Admin SDK runs without a service account key."""

from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from firebase_admin import _token_gen
from google.auth import compute_engine
from google.auth import credentials as google_credentials
from google.cloud import storage
from src.db import firebase_client

RUNTIME_EMAIL = "runtime-sa@example-project.iam.gserviceaccount.com"


@pytest.fixture
def no_key(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """No key file, no key in the environment, Firebase not initialized yet."""
    monkeypatch.setattr(firebase_client, "_cached_cred", None)
    monkeypatch.setattr(firebase_client.settings, "FIREBASE_CREDENTIALS", None)
    monkeypatch.setattr(firebase_client.settings, "FIREBASE_PRIVATE_KEY", None)
    monkeypatch.setattr(firebase_client.settings, "FIREBASE_PROJECT_ID", "example-project")
    monkeypatch.setattr(firebase_client.settings, "FIREBASE_STORAGE_BUCKET", "example-bucket")
    monkeypatch.setattr(firebase_client.os.path, "exists", lambda _path: False)
    monkeypatch.setattr(firebase_client.firebase_admin, "get_app", MagicMock(side_effect=ValueError))
    initialize = MagicMock()
    monkeypatch.setattr(firebase_client, "initialize_app", initialize)
    return initialize


def _metadata_credentials() -> compute_engine.Credentials:
    source = compute_engine.Credentials(universe_domain="googleapis.com")  # no metadata call

    def _refresh(_request: object) -> None:
        source._service_account_email = RUNTIME_EMAIL  # what the metadata server answers

    source.refresh = _refresh  # type: ignore[method-assign]
    return source


def test_runtime_service_account_used_without_key(no_key: MagicMock) -> None:
    with patch.object(firebase_client.google.auth, "default", return_value=(_metadata_credentials(), "adc-project")):
        firebase_client.init_firebase()

    cred, options = no_key.call_args.args
    assert isinstance(cred, firebase_client._KeylessCredential)
    assert cred.project_id == "example-project"
    google_cred = cred.get_credential()
    # Data calls keep metadata-server tokens (no IAM in their path); signed
    # Storage URLs need a Signing credential, signing as the runtime account.
    assert isinstance(google_cred, compute_engine.Credentials)
    assert isinstance(google_cred, google_credentials.Signing)
    assert google_cred.signer_email == RUNTIME_EMAIL
    # Copies (with_scopes, ...) keep the signing ability.
    assert isinstance(google_cred.with_scopes(["scope"]), google_credentials.Signing)
    # Firebase Auth signs custom tokens (passkeys) through IAM with this option.
    assert options == {"storageBucket": "example-bucket", "serviceAccountId": RUNTIME_EMAIL}


def test_custom_tokens_signed_through_iam_as_runtime_account(no_key: MagicMock) -> None:
    with patch.object(firebase_client.google.auth, "default", return_value=(_metadata_credentials(), "adc-project")):
        firebase_client.init_firebase()
    cred, options = no_key.call_args.args
    app = MagicMock(credential=cred, options=MagicMock(get=options.get))
    app.project_id = "example-project"

    with patch.object(_token_gen._SigningProvider, "from_iam") as from_iam:
        _token_gen.TokenGenerator(app, http_client=MagicMock())._init_signing_provider()

    assert from_iam.call_args.args[2] == RUNTIME_EMAIL


def test_no_key_outside_google_cloud_fails_clearly(no_key: MagicMock) -> None:
    user_adc = MagicMock(spec=google_credentials.Credentials)
    with (
        patch.object(firebase_client.google.auth, "default", return_value=(user_adc, "adc-project")),
        pytest.raises(RuntimeError, match="FIREBASE_PRIVATE_KEY"),
    ):
        firebase_client.init_firebase()
    no_key.assert_not_called()


def test_key_in_environment_still_used(no_key: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(firebase_client.settings, "FIREBASE_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\\nabc")
    certificate = MagicMock()
    with (
        patch.object(firebase_client.credentials, "Certificate", return_value=certificate) as cert,
        patch.object(firebase_client.google.auth, "default") as adc,
    ):
        firebase_client.init_firebase()

    assert cert.call_args.args[0]["private_key"] == "-----BEGIN PRIVATE KEY-----\nabc"
    adc.assert_not_called()
    assert no_key.call_args.args == (certificate, {"storageBucket": "example-bucket"})


def _keyless_google_credential(no_key: MagicMock) -> firebase_client._IamSigningCredentials:
    with patch.object(firebase_client.google.auth, "default", return_value=(_metadata_credentials(), "adc-project")):
        firebase_client.init_firebase()
    return no_key.call_args.args[0].get_credential()


def test_signed_storage_url_signed_through_iam(no_key: MagicMock) -> None:
    google_cred = _keyless_google_credential(no_key)
    blob = storage.Client(project="example-project", credentials=google_cred).bucket("example-bucket").blob("a.jpg")

    with patch.object(firebase_client.iam.Signer, "sign", return_value=b"signature") as sign:
        url = blob.generate_signed_url(expiration=timedelta(minutes=5), version="v4")

    sign.assert_called_once()
    assert "runtime-sa%40example-project.iam.gserviceaccount.com" in url
    assert "X-Goog-Signature=" + b"signature".hex() in url
