"""Real WebAuthn ceremony round-trip test for the passkey endpoints (Phase 92c).

The pyright reportAttributeAccessIssue ratchet surfaced that the passkey code
called ``AttestedCredentialData.to_dict()`` / ``.from_dict()`` — methods that do
not exist in python-fido2 2.x (the class is a ``bytes`` subclass). Registration
and authentication were broken symmetrically.

This test drives the four real endpoints with an in-process **software
authenticator** that produces genuine cryptographic material: a real EC P-256
keypair, a real CBOR ``attestationObject`` and a real ECDSA assertion signature.
The ``Fido2Server`` inside the endpoints verifies all of it for real, so the
serialize (register) -> store -> deserialize (authenticate) round-trip is
exercised end to end — the fixture requested to validate the fix.
"""
import json
import os
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fido2 import cbor
from fido2.cose import ES256
from fido2.utils import sha256, websafe_encode
from fido2.webauthn import AttestedCredentialData, AuthenticatorData
from google.api_core.exceptions import NotFound
from google.cloud import firestore
from main import app_exception_handler
from src.auth.jwt_handler import verify_token
from src.core.exceptions import AppException
from src.schemas.internal import UserSession

RP_ID = "localhost"
ORIGIN = "https://localhost"
UID = "user-abc"

# WebAuthn authenticatorData flag bytes
_FLAG_UP_UV_AT = 0x45  # User Present | User Verified | Attested credential data
_FLAG_UP_UV = 0x05  # User Present | User Verified


class SoftwareAuthenticator:
    """Minimal FIDO2 platform authenticator for tests (fmt='none' attestation)."""

    def __init__(self):
        self._priv = ec.generate_private_key(ec.SECP256R1())
        nums = self._priv.public_key().public_numbers()
        self._cose = ES256(
            {1: 2, 3: -7, -1: 1, -2: nums.x.to_bytes(32, "big"), -3: nums.y.to_bytes(32, "big")}
        )
        self.cred_id = os.urandom(32)
        self.aaguid = b"\x00" * 16
        self.rp_hash = sha256(RP_ID.encode())

    def _client_data(self, typ: str, challenge_b64: str) -> bytes:
        return json.dumps(
            {"type": typ, "challenge": challenge_b64, "origin": ORIGIN, "crossOrigin": False}
        ).encode()

    def make_registration(self, challenge_b64: str, counter: int = 0) -> dict:
        acd = AttestedCredentialData.create(self.aaguid, self.cred_id, self._cose)
        auth_data = AuthenticatorData.create(self.rp_hash, _FLAG_UP_UV_AT, counter, acd)
        cdj = self._client_data("webauthn.create", challenge_b64)
        att = cbor.encode({"fmt": "none", "attStmt": {}, "authData": bytes(auth_data)})
        cid = websafe_encode(self.cred_id)
        return {
            "id": cid,
            "rawId": cid,
            "type": "public-key",
            "response": {
                "clientDataJSON": websafe_encode(cdj),
                "attestationObject": websafe_encode(att),
            },
        }

    def make_assertion(self, challenge_b64: str, counter: int = 1) -> dict:
        auth_data = AuthenticatorData.create(self.rp_hash, _FLAG_UP_UV, counter)
        cdj = self._client_data("webauthn.get", challenge_b64)
        sig = self._priv.sign(bytes(auth_data) + sha256(cdj), ec.ECDSA(hashes.SHA256()))
        cid = websafe_encode(self.cred_id)
        return {
            "id": cid,
            "rawId": cid,
            "type": "public-key",
            "response": {
                "clientDataJSON": websafe_encode(cdj),
                "authenticatorData": websafe_encode(bytes(auth_data)),
                "signature": websafe_encode(sig),
                "userHandle": websafe_encode(UID.encode()),
            },
        }


# ── Minimal in-memory Firestore for the users/{uid}/passkeys/{id} path ───────

class _FakeSnapshot:
    def __init__(self, doc_id, data):
        self.id = doc_id
        self._data = data

    @property
    def exists(self):
        return self._data is not None

    def to_dict(self):
        return self._data


def _stored(data: dict) -> dict:
    """What Firestore keeps: the server timestamp becomes a date."""
    return {k: datetime.now(UTC) if v is firestore.SERVER_TIMESTAMP else v for k, v in data.items()}


class _FakePasskeyDoc:
    def __init__(self, store, doc_id):
        self._store = store
        self._id = doc_id

    def set(self, data):
        self._store[self._id] = _stored(data)

    def get(self):
        return _FakeSnapshot(self._id, self._store.get(self._id))

    def update(self, patch):
        if self._id not in self._store:
            raise NotFound("no document to update")
        self._store[self._id].update(_stored(patch))

    def delete(self):
        self._store.pop(self._id, None)


class _FakePasskeyCollection:
    def __init__(self, store):
        self._store = store

    def document(self, doc_id):
        return _FakePasskeyDoc(self._store, doc_id)

    def stream(self):
        for k, v in list(self._store.items()):
            yield _FakeSnapshot(k, v)


class _FakeUserDoc:
    def __init__(self, store):
        self._store = store

    def collection(self, _name):
        return _FakePasskeyCollection(self._store)


class _FakeUsersCollection:
    def __init__(self, users):
        self._users = users

    def document(self, uid):
        return _FakeUserDoc(self._users.setdefault(uid, {}))


class _FakeChallengeDoc:
    """passkey_challenges/{key}: get() carries update_time, delete() honours it."""

    def __init__(self, store, doc_id):
        self._store = store
        self._id = doc_id

    def set(self, data):
        self._store[self._id] = (dict(data), object())

    def get(self):
        data, version = self._store.get(self._id, (None, None))
        snap = _FakeSnapshot(self._id, data)
        snap.update_time = version
        return snap

    def delete(self, option=None):
        from google.api_core.exceptions import FailedPrecondition

        current = self._store.get(self._id, (None, None))[1]
        if option is not None and option != current:
            raise FailedPrecondition("document changed")
        self._store.pop(self._id, None)


class _FakeChallengeCollection:
    def __init__(self, store):
        self._store = store

    def document(self, doc_id):
        return _FakeChallengeDoc(self._store, doc_id)


class _FakeFirestore:
    """`store` holds the passkeys of UID, `users` those of everyone."""

    def __init__(self):
        self.store: dict = {}
        self.users: dict = {UID: self.store}
        self.challenges: dict = {}

    def collection(self, name):
        if name == "passkey_challenges":
            return _FakeChallengeCollection(self.challenges)
        return _FakeUsersCollection(self.users)

    def write_option(self, last_update_time):
        return last_update_time


@pytest.fixture
def passkey_client():
    from src.api.routes import passkey as pk_mod

    app = FastAPI()
    app.include_router(pk_mod.router)
    app.add_exception_handler(AppException, app_exception_handler)  # type: ignore[arg-type]
    _sign_in(app, auth_time=time.time() - 60)
    return app, pk_mod


def _sign_in(app: FastAPI, **claims: float) -> None:
    app.dependency_overrides[verify_token] = lambda: UserSession(uid=UID, is_authenticated=True, claims=claims)


@pytest.mark.parametrize("old_claims", [{"auth_time": time.time() - 86_400}, {}])
def test_registration_needs_a_recent_sign_in(passkey_client, old_claims):
    """Both steps ask for it, and the refusal is the one the client already knows."""
    app, pk_mod = passkey_client
    fake_db = _FakeFirestore()
    client = TestClient(app)

    with patch.object(pk_mod, "get_firestore_client", return_value=fake_db), patch.object(
        pk_mod.settings, "RP_ID", "localhost"
    ):
        r = client.post("/api/passkey/register/options", json={"user_id": UID}, headers={"origin": ORIGIN})
        assert r.status_code == 200, r.text
        reg = SoftwareAuthenticator().make_registration(r.json()["publicKey"]["challenge"])

        _sign_in(app, **old_claims)
        options = client.post("/api/passkey/register/options", json={"user_id": UID}, headers={"origin": ORIGIN})
        verify = client.post("/api/passkey/register/verify", json=reg, headers={"origin": ORIGIN})

    for refused in (options, verify):
        assert refused.status_code == 403
        assert refused.json()["error_code"] == "RECENT_LOGIN_REQUIRED"
    assert fake_db.store == {}


def test_a_registration_started_in_time_can_be_completed(passkey_client):
    """The window may end while the person confirms on the device: the passkey is
    already there, so the second step accepts it for as long as its challenge lives."""
    app, pk_mod = passkey_client
    fake_db = _FakeFirestore()
    client = TestClient(app)
    window = pk_mod.settings.ERASURE_MAX_AUTH_AGE_SECONDS

    with patch.object(pk_mod, "get_firestore_client", return_value=fake_db), patch.object(
        pk_mod.settings, "RP_ID", "localhost"
    ):
        _sign_in(app, auth_time=time.time() - window + 20)
        r = client.post("/api/passkey/register/options", json={"user_id": UID}, headers={"origin": ORIGIN})
        assert r.status_code == 200, r.text
        reg = SoftwareAuthenticator().make_registration(r.json()["publicKey"]["challenge"])

        _sign_in(app, auth_time=time.time() - window - 20)
        late = client.post("/api/passkey/register/options", json={"user_id": UID}, headers={"origin": ORIGIN})
        verify = client.post("/api/passkey/register/verify", json=reg, headers={"origin": ORIGIN})

    assert late.status_code == 403  # a new registration still needs a recent sign-in
    assert verify.status_code == 200, verify.text
    assert len(fake_db.store) == 1


def test_passkey_full_ceremony_round_trip(passkey_client):
    app, pk_mod = passkey_client
    fake_db = _FakeFirestore()
    client = TestClient(app)
    authenticator = SoftwareAuthenticator()

    with patch.object(pk_mod, "get_firestore_client", return_value=fake_db), patch.object(
        pk_mod.settings, "RP_ID", "localhost"
    ), patch.object(pk_mod.auth, "create_custom_token", return_value=b"custom-token"):
        # 1) Registration options
        r = client.post(
            "/api/passkey/register/options", json={"user_id": UID}, headers={"origin": ORIGIN}
        )
        assert r.status_code == 200, r.text
        reg_challenge = r.json()["publicKey"]["challenge"]

        # 2) Registration verify (real attestation) — serializes AttestedCredentialData
        reg = authenticator.make_registration(reg_challenge)
        r = client.post("/api/passkey/register/verify", json=reg, headers={"origin": ORIGIN})
        assert r.status_code == 200, r.text
        assert r.json()["success"] is True
        # Credential persisted under its websafe credential id
        assert len(fake_db.store) == 1
        stored_doc = next(iter(fake_db.store.values()))
        assert isinstance(stored_doc["credential_data"], str)  # serialized, not a dict

        # 3) Authentication options
        r = client.post(
            "/api/passkey/authenticate/options", json={"user_id": UID}, headers={"origin": ORIGIN}
        )
        assert r.status_code == 200, r.text
        auth_challenge = r.json()["publicKey"]["challenge"]

        # 4) Authentication verify (real assertion) — deserializes + verifies signature
        assertion = authenticator.make_assertion(auth_challenge, counter=1)
        r = client.post(
            "/api/passkey/authenticate/verify", json=assertion, headers={"origin": ORIGIN}
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["success"] is True
        assert body["user_id"] == UID
        assert body["token"] == "custom-token"

    # Signature counter advanced from 0 (registration) to 1 (assertion) and persisted.
    assert next(iter(fake_db.store.values()))["sign_count"] == 1


def test_passkey_authentication_rejects_forged_signature(passkey_client):
    """A tampered assertion signature must be rejected — proves the server does
    real cryptographic verification (guards against a no-op regression)."""
    app, pk_mod = passkey_client
    fake_db = _FakeFirestore()
    client = TestClient(app)
    authenticator = SoftwareAuthenticator()

    with patch.object(pk_mod, "get_firestore_client", return_value=fake_db), patch.object(
        pk_mod.settings, "RP_ID", "localhost"
    ), patch.object(pk_mod.auth, "create_custom_token", return_value=b"custom-token"):
        # Register a real credential first.
        r = client.post(
            "/api/passkey/register/options", json={"user_id": UID}, headers={"origin": ORIGIN}
        )
        reg = authenticator.make_registration(r.json()["publicKey"]["challenge"])
        r = client.post("/api/passkey/register/verify", json=reg, headers={"origin": ORIGIN})
        assert r.status_code == 200, r.text

        # Authentication with a corrupted signature.
        r = client.post(
            "/api/passkey/authenticate/options", json={"user_id": UID}, headers={"origin": ORIGIN}
        )
        assertion = authenticator.make_assertion(r.json()["publicKey"]["challenge"], counter=1)
        forged = websafe_encode(b"\x00" * 70)  # not a valid ECDSA signature
        assertion["response"]["signature"] = forged

        r = client.post(
            "/api/passkey/authenticate/verify", json=assertion, headers={"origin": ORIGIN}
        )
        assert r.status_code == 400, r.text
        # Counter must NOT advance on a rejected assertion.
        assert next(iter(fake_db.store.values()))["sign_count"] == 0


def test_passkey_counter_regression_with_zero_is_rejected(passkey_client):
    """Clone-detection must not be bypassable by a counter of 0.

    A device that increments its counter (stored=5) followed by an assertion
    reporting counter 0 is a regression and must be rejected. The previous
    truthiness check ``stored and new and new <= stored`` let 0 slip through
    because 0 is falsy (WebAuthn spec §6.1.1 treats 0<=stored as a clone signal
    when the stored counter is non-zero).
    """
    app, pk_mod = passkey_client
    fake_db = _FakeFirestore()
    client = TestClient(app)
    authenticator = SoftwareAuthenticator()

    with patch.object(pk_mod, "get_firestore_client", return_value=fake_db), patch.object(
        pk_mod.settings, "RP_ID", "localhost"
    ), patch.object(pk_mod.auth, "create_custom_token", return_value=b"custom-token"):
        # Register with a non-zero counter so stored_sign_count = 5.
        r = client.post(
            "/api/passkey/register/options", json={"user_id": UID}, headers={"origin": ORIGIN}
        )
        reg = authenticator.make_registration(r.json()["publicKey"]["challenge"], counter=5)
        r = client.post("/api/passkey/register/verify", json=reg, headers={"origin": ORIGIN})
        assert r.status_code == 200, r.text
        assert next(iter(fake_db.store.values()))["sign_count"] == 5

        # Assertion reporting counter 0 (a valid signature, but a counter regression).
        r = client.post(
            "/api/passkey/authenticate/options", json={"user_id": UID}, headers={"origin": ORIGIN}
        )
        assertion = authenticator.make_assertion(r.json()["publicKey"]["challenge"], counter=0)
        r = client.post(
            "/api/passkey/authenticate/verify", json=assertion, headers={"origin": ORIGIN}
        )
        assert r.status_code == 401, r.text
        # Stored counter must NOT be reset to 0.
        assert next(iter(fake_db.store.values()))["sign_count"] == 5


def test_challenge_is_single_use_and_shared_across_instances(passkey_client):
    """Security audit 2026-10-03, M7/L7: the challenge lives in Firestore (any
    instance can verify it) and a second verify with the same one is rejected."""
    app, pk_mod = passkey_client
    fake_db = _FakeFirestore()
    client = TestClient(app)
    authenticator = SoftwareAuthenticator()

    with patch.object(pk_mod, "get_firestore_client", return_value=fake_db), patch.object(
        pk_mod.settings, "RP_ID", "localhost"
    ), patch.object(pk_mod.auth, "create_custom_token", return_value=b"custom-token"):
        r = client.post(
            "/api/passkey/register/options", json={"user_id": UID}, headers={"origin": ORIGIN}
        )
        reg = authenticator.make_registration(r.json()["publicKey"]["challenge"])
        assert client.post("/api/passkey/register/verify", json=reg, headers={"origin": ORIGIN}).status_code == 200
        assert fake_db.challenges == {}  # consumed

        r = client.post(
            "/api/passkey/authenticate/options", json={"user_id": UID}, headers={"origin": ORIGIN}
        )
        assert len(fake_db.challenges) == 1
        assertion = authenticator.make_assertion(r.json()["publicKey"]["challenge"], counter=1)
        assert client.post("/api/passkey/authenticate/verify", json=assertion, headers={"origin": ORIGIN}).status_code == 200
        replay = authenticator.make_assertion(r.json()["publicKey"]["challenge"], counter=2)
        r = client.post("/api/passkey/authenticate/verify", json=replay, headers={"origin": ORIGIN})
        assert r.status_code == 400


def test_sign_in_options_have_the_same_shape_for_everyone(passkey_client):
    """With a passkey, without one, no user in the body: only the challenge changes."""
    app, pk_mod = passkey_client
    fake_db = _FakeFirestore()
    fake_db.store["AAAA"] = {"credential_data": "x"}  # returned for any uid by this fake
    empty_db = _FakeFirestore()
    client = TestClient(app)
    answers = []
    with patch.object(pk_mod.settings, "RP_ID", "localhost"):
        for db, body in ((fake_db, {"user_id": UID}), (empty_db, {"user_id": "nobody"}), (fake_db, {"user_id": None}), (fake_db, {})):
            with patch.object(pk_mod, "get_firestore_client", return_value=db):
                r = client.post("/api/passkey/authenticate/options", json=body, headers={"origin": ORIGIN})
            assert r.status_code == 200
            options = r.json()["publicKey"]
            assert options.pop("challenge")
            answers.append(options)
            assert not options.get("allowCredentials")
            assert [doc["user_id"] for doc, _ in db.challenges.values()] == [None] * len(db.challenges)
    assert all(answer == answers[0] for answer in answers)


def test_expired_or_malformed_challenge_is_rejected():
    from src.api.routes import passkey as pk_mod

    fake_db = _FakeFirestore()
    with patch.object(pk_mod, "get_firestore_client", return_value=fake_db):
        key = "A" * 43
        fake_db.collection("passkey_challenges").document(key).set({
            "user_id": UID, "challenge": key, "user_verification": "required",
            "expires_at": datetime.now(UTC) - timedelta(seconds=1),
        })
        assert pk_mod._pop_challenge_sync(key) is None
        assert pk_mod._pop_challenge_sync("../users/x") is None
        assert pk_mod._pop_challenge_sync(None) is None


# ── List and removal ─────────────────────────────────────────────────────────

LIST_URL = "/api/passkey/credentials"


@pytest.fixture
def passkeys(passkey_client):
    """The app with an in-memory Firestore: (app, client, db)."""
    app, pk_mod = passkey_client
    db = _FakeFirestore()
    with patch.object(pk_mod, "get_firestore_client", return_value=db), patch.object(
        pk_mod.settings, "RP_ID", "localhost"
    ), patch.object(pk_mod.auth, "create_custom_token", return_value=b"custom-token"):
        yield app, TestClient(app), db


def _register(client: TestClient, **extra: object) -> SoftwareAuthenticator:
    device = SoftwareAuthenticator()
    r = client.post("/api/passkey/register/options", json={"user_id": UID}, headers={"origin": ORIGIN})
    body = {**device.make_registration(r.json()["publicKey"]["challenge"]), **extra}
    assert client.post("/api/passkey/register/verify", json=body, headers={"origin": ORIGIN}).status_code == 200
    return device


def _sign_in_with(client: TestClient, device: SoftwareAuthenticator):
    r = client.post("/api/passkey/authenticate/options", json={}, headers={"origin": ORIGIN})
    assertion = device.make_assertion(r.json()["publicKey"]["challenge"])
    return client.post("/api/passkey/authenticate/verify", json=assertion, headers={"origin": ORIGIN})


def test_the_list_has_only_what_the_person_needs(passkeys):
    _, client, _ = passkeys
    device = _register(client, device_name="iPhone")
    body = client.get(LIST_URL).json()
    assert len(body["passkeys"]) == 1
    item = body["passkeys"][0]
    assert set(item) == {"id", "device_name", "created_at", "last_used_at"}
    assert item["id"] == websafe_encode(device.cred_id)
    assert item["device_name"] == "iPhone"
    assert item["created_at"] and item["last_used_at"] is None


def test_the_list_has_the_newest_first_and_accepts_old_documents(passkeys):
    _, client, db = passkeys
    db.store["old"] = {"credential_data": "x", "sign_count": 0, "created_at": datetime(2026, 1, 1, tzinfo=UTC)}
    db.store["no-date"] = {"credential_data": "x", "sign_count": 0}
    db.store["new"] = {"credential_data": "x", "sign_count": 0, "created_at": datetime(2026, 6, 1, tzinfo=UTC)}
    items = client.get(LIST_URL).json()["passkeys"]
    assert [i["id"] for i in items] == ["new", "old", "no-date"]
    assert all(i["last_used_at"] is None and i["device_name"] is None for i in items)


def test_the_list_is_empty_without_passkeys(passkeys):
    assert passkeys[1].get(LIST_URL).json() == {"passkeys": []}


@pytest.mark.parametrize("name", ["", "   ", "x" * 41, "<b>iPhone</b>", "a\nb", 7, None, ["iPhone"]])
def test_an_unusable_device_name_is_not_stored(passkeys, name):
    _, client, db = passkeys
    _register(client, device_name=name)
    assert next(iter(db.store.values()))["device_name"] is None


def test_a_sign_in_saves_the_date_of_last_use(passkeys):
    _, client, db = passkeys
    device = _register(client)
    stored = next(iter(db.store.values()))
    del stored["device_name"]  # a passkey registered before these fields
    assert "last_used_at" not in stored
    assert _sign_in_with(client, device).status_code == 200
    assert client.get(LIST_URL).json()["passkeys"][0]["last_used_at"]


def test_a_removed_passkey_no_longer_signs_in_and_the_others_do(passkeys):
    _, client, _ = passkeys
    lost, kept = _register(client), _register(client)
    r = client.delete(f"{LIST_URL}/{websafe_encode(lost.cred_id)}")
    assert r.status_code == 204, r.text
    assert [i["id"] for i in client.get(LIST_URL).json()["passkeys"]] == [websafe_encode(kept.cred_id)]
    assert _sign_in_with(client, lost).status_code == 404
    assert _sign_in_with(client, kept).status_code == 200


def test_a_passkey_removed_during_a_sign_in_does_not_complete_it(passkeys):
    _, client, db = passkeys
    device = _register(client)

    def removed_meanwhile(_self, _patch):
        db.store.clear()
        raise NotFound("no document to update")

    with patch.object(_FakePasskeyDoc, "update", removed_meanwhile):
        r = _sign_in_with(client, device)
    assert r.status_code == 404
    assert "token" not in r.json()


def test_a_user_neither_sees_nor_removes_the_passkeys_of_another(passkeys):
    _, client, db = passkeys
    db.users["other"] = {"theirs": {"credential_data": "x", "sign_count": 0}}
    assert client.get(LIST_URL).json() == {"passkeys": []}
    theirs, missing, malformed = (client.delete(f"{LIST_URL}/{i}") for i in ("theirs", "missing", "a.b"))
    for r in (theirs, missing, malformed):
        assert r.status_code == 404
        assert r.json()["error_code"] == "PASSKEY_NOT_FOUND"
        assert (r.json()["message"], r.json()["detail"]) == (missing.json()["message"], missing.json()["detail"])
    assert "theirs" in db.users["other"]


@pytest.mark.parametrize("claims", [{"auth_time": time.time() - 86_400}, {}])
def test_removal_needs_a_recent_sign_in_and_the_list_does_not(passkeys, claims):
    app, client, db = passkeys
    device = _register(client)
    _sign_in(app, **claims)
    r = client.delete(f"{LIST_URL}/{websafe_encode(device.cred_id)}")
    assert r.status_code == 403
    assert r.json()["error_code"] == "RECENT_LOGIN_REQUIRED"
    assert len(db.store) == 1
    assert client.get(LIST_URL).status_code == 200
