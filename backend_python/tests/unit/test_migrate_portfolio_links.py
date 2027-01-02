"""scripts/migrate_portfolio_links.py: dry run by default, only recognised links of
the named project and bucket change, a second run changes nothing, and --revert
gives the previous links back."""
import importlib.util
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from google.api_core.exceptions import NotFound, ServiceUnavailable
from google.auth.exceptions import RefreshError
from tests.unit.firestore_fakes import LONG_AGO, FakeDb

_SPEC = importlib.util.spec_from_file_location(
    "migrate_portfolio_links", Path(__file__).resolve().parents[2] / "scripts" / "migrate_portfolio_links.py"
)
assert _SPEC and _SPEC.loader
script = importlib.util.module_from_spec(_SPEC)
# As in test_add_portfolio_project.py: never load the developer's credentials.
with patch("dotenv.load_dotenv"):
    _SPEC.loader.exec_module(script)

BUCKET = "demo.firebasestorage.app"
COLLECTION = "portfolio_projects"


def old(file: str) -> str:
    return f"https://firebasestorage.googleapis.com/v0/b/{BUCKET}/o/portfolio%2F{file}?alt=media"


def new(file: str) -> str:
    return f"https://storage.googleapis.com/{BUCKET}/portfolio/{file}"


class FakeStorage:
    """Which objects exist, which are public, and every permission change."""

    def __init__(self, *files: str) -> None:
        self.public = {f"portfolio/{f}": False for f in files}
        self.changes: list[tuple[str, str]] = []
        self.fail: set[str] = set()

    def is_public_sync(self, path: str) -> bool:
        if path not in self.public:
            raise NotFound("no such object")
        return self.public[path]

    def _set(self, path: str, public: bool) -> None:
        if path in self.fail:
            raise ServiceUnavailable("down")
        self.public[path] = public
        self.changes.append(("publish" if public else "withdraw", path))

    def publish_sync(self, path: str) -> None:
        self._set(path, True)

    def withdraw_sync(self, path: str) -> None:
        self._set(path, False)


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> FakeStorage:
    fake = FakeStorage("a.webp", "b.webp")
    for name in ("is_public_sync", "publish_sync", "withdraw_sync"):
        monkeypatch.setattr(script.portfolio_images, name, getattr(fake, name))
    return fake


@pytest.fixture
def audit(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    mock = AsyncMock()
    monkeypatch.setattr(script, "write_audit_event", mock)
    return mock


@pytest.fixture
def db(storage: FakeStorage, audit: AsyncMock) -> FakeDb:
    fake = FakeDb()
    fake.put(COLLECTION, "p1", {"title": "Bagno", "image_url": old("a.webp"), "order": 1})
    fake.put(COLLECTION, "p2", {"title": "Cucina", "image_url": old("b.webp"), "order": 2})
    return fake


def links(db: FakeDb) -> dict[str, object]:
    return {path[1]: data.get("image_url") for path, data in db.docs.items() if path[0] == COLLECTION}


async def test_dry_run_changes_nothing(db: FakeDb, storage: FakeStorage, audit: AsyncMock):
    before = links(db)
    report = await script.migrate(db, BUCKET)
    assert (links(db), storage.changes) == (before, [])
    assert report.changed == 2 and report.failed == 0
    audit.assert_not_awaited()


def test_dry_run_is_default():
    args = script.parse_args(["--project", "demo", "--bucket", BUCKET])
    assert args.apply is False and args.revert is False


@pytest.mark.parametrize("argv", [[], ["--project", "demo"], ["--bucket", BUCKET], ["--apply"]])
def test_the_target_must_be_named(argv: list[str]):
    with pytest.raises(SystemExit):
        script.parse_args(argv)


@pytest.mark.parametrize(("project", "bucket"), [("other", BUCKET), ("demo", "other.appspot.com"), (None, BUCKET), ("demo", "")])
def test_another_project_or_bucket_stops_the_run(project: str | None, bucket: str):
    args = script.parse_args(["--project", "demo", "--bucket", BUCKET, "--apply"])
    with pytest.raises(script.WrongTargetError):
        script.check_target(args, project, bucket)
    script.check_target(args, "demo", BUCKET)


async def test_apply_publishes_then_changes_the_link(db: FakeDb, storage: FakeStorage, audit: AsyncMock):
    report = await script.migrate(db, BUCKET, apply=True)
    assert links(db) == {"p1": new("a.webp"), "p2": new("b.webp")}
    assert storage.changes == [("publish", "portfolio/a.webp"), ("publish", "portfolio/b.webp")]
    assert db.get_data(COLLECTION, "p1") == {"title": "Bagno", "image_url": new("a.webp"), "order": 1}
    assert report.changed == 2 and report.failed == 0
    assert [c.args[2] for c in audit.await_args_list] == ["p1", "p2"]


async def test_a_second_run_changes_nothing(db: FakeDb, storage: FakeStorage, audit: AsyncMock):
    await script.migrate(db, BUCKET, apply=True)
    storage.changes.clear()
    audit.reset_mock()
    report = await script.migrate(db, BUCKET, apply=True)
    assert storage.changes == [] and report.changed == 0 and report.unchanged == 2
    audit.assert_not_awaited()


STRANGE = [
    "https://evil.example/portfolio/a.webp",
    "https://storage.googleapis.com/other-bucket/portfolio/a.webp",
    f"https://storage.googleapis.com/{BUCKET}/user-uploads/s1/a.jpg",
    f"https://storage.googleapis.com/{BUCKET}/portfolio/../users/u1/avatar.webp",
    f"https://firebasestorage.googleapis.com/v0/b/{BUCKET}/o/users%2Fu1%2Favatar.webp?alt=media",
    f"https://storage.googleapis.com/{BUCKET}/portfolio/a.webp%0A",
    f"gs://{BUCKET}/portfolio/a.webp", "", None, 7, ["x"],
]


@pytest.mark.parametrize("revert", [False, True])
async def test_only_known_portfolio_links_change(storage: FakeStorage, audit: AsyncMock, revert: bool):
    db = FakeDb()
    for index, url in enumerate(STRANGE):
        db.put(COLLECTION, f"s{index:02d}", {"image_url": url})
    db.put(COLLECTION, "zz", {"title": "no image"})
    before = links(db)
    report = await script.migrate(db, BUCKET, apply=True, revert=revert)
    assert links(db) == before and storage.changes == []
    assert report.skipped == len(STRANGE) + 1 and report.changed == 0


async def test_revert_restores_the_old_link(db: FakeDb, storage: FakeStorage):
    before = links(db)
    await script.migrate(db, BUCKET, apply=True)
    storage.changes.clear()
    report = await script.migrate(db, BUCKET, apply=True, revert=True)
    assert links(db) == before and report.changed == 2
    # The site keeps the static links in its cached pages for some minutes: the photos stay public...
    assert storage.changes == [] and report.still_public == 2
    # ...until a later run finds no project that links them.
    report = await script.migrate(db, BUCKET, apply=True, revert=True)
    assert storage.public == {"portfolio/a.webp": False, "portfolio/b.webp": False}
    assert links(db) == before and report.still_public == 0
    report = await script.migrate(db, BUCKET, apply=True, revert=True)
    assert report.changed == 0 and report.unchanged == 2


async def test_revert_is_also_a_dry_run_by_default(db: FakeDb, storage: FakeStorage):
    await script.migrate(db, BUCKET, apply=True)
    storage.changes.clear()
    after = links(db)
    await script.migrate(db, BUCKET, revert=True)
    assert links(db) == after and storage.changes == []


async def test_a_photo_that_cannot_be_published_keeps_its_link_and_the_rest_goes_on(db: FakeDb, storage: FakeStorage):
    storage.fail.add("portfolio/a.webp")
    report = await script.migrate(db, BUCKET, apply=True)
    assert links(db) == {"p1": old("a.webp"), "p2": new("b.webp")}
    assert report.failed == 1 and report.changed == 1
    storage.fail.clear()  # the next run finishes the job
    assert (await script.migrate(db, BUCKET, apply=True)).changed == 1
    assert links(db) == {"p1": new("a.webp"), "p2": new("b.webp")}


async def test_a_login_error_on_one_photo_is_counted_like_the_others(
    db: FakeDb, storage: FakeStorage, monkeypatch: pytest.MonkeyPatch
):
    def expired(path: str) -> bool:
        raise RefreshError("token")

    monkeypatch.setattr(script.portfolio_images, "is_public_sync", expired)
    assert (await script.migrate(db, BUCKET, apply=True)).failed == 2


async def test_a_missing_photo_is_reported_also_by_the_dry_run(db: FakeDb, storage: FakeStorage):
    del storage.public["portfolio/a.webp"]
    assert (await script.migrate(db, BUCKET)).failed == 1
    assert (await script.migrate(db, BUCKET, apply=True)).failed == 1
    assert links(db)["p1"] == old("a.webp")


@pytest.mark.parametrize("revert", [False, True])
async def test_an_edit_made_meanwhile_in_the_console_wins(
    db: FakeDb, storage: FakeStorage, monkeypatch: pytest.MonkeyPatch, revert: bool
):
    """The admin replaces the photo of p1 after the script has read the project."""
    if revert:
        await script.migrate(db, BUCKET, apply=True)
    real = storage.is_public_sync

    def edited_meanwhile(path: str) -> bool:
        if path == "portfolio/a.webp":
            db.clock = LONG_AGO + timedelta(days=1)
            db.apply_update((COLLECTION, "p1"), {"image_url": new("c.webp")})
        return real(path)

    monkeypatch.setattr(script.portfolio_images, "is_public_sync", edited_meanwhile)
    report = await script.migrate(db, BUCKET, apply=True, revert=revert)
    assert links(db)["p1"] == new("c.webp") and report.failed == 1


async def test_revert_keeps_a_photo_public_while_a_project_still_links_it(
    db: FakeDb, storage: FakeStorage, monkeypatch: pytest.MonkeyPatch
):
    alias = old("a.webp").removesuffix("?alt=media")  # the same photo, spelled another way
    db.put(COLLECTION, "p3", {"image_url": alias, "order": 3})
    await script.migrate(db, BUCKET, apply=True)
    save = script._save_link

    async def fails_on_p3(db_: FakeDb, photo: script.Photo, url: str) -> None:
        if photo.project_id == "p3":
            raise ServiceUnavailable("down")
        await save(db_, photo, url)

    monkeypatch.setattr(script, "_save_link", fails_on_p3)
    for _ in range(3):
        await script.migrate(db, BUCKET, apply=True, revert=True)
    assert links(db)["p3"] == new("a.webp") and storage.public["portfolio/a.webp"] is True
    assert storage.public["portfolio/b.webp"] is False


async def test_output_has_no_links(db: FakeDb, capsys: pytest.CaptureFixture[str]):
    db.put(COLLECTION, "p9", {"image_url": "https://evil.example/secret"})
    await script.migrate(db, BUCKET, apply=True)
    out = capsys.readouterr().out
    assert "p1" in out and "p9" in out
    assert "http" not in out and ".webp" not in out and "secret" not in out
