"""
Move the portfolio photos to static public links (storage.googleapis.com), or back.

For each project in `portfolio_projects`: the photo gets the one-hour cache of the new
ones and is made readable by anyone, then its link is changed. --revert takes two runs: the first saves the previous Firebase
links back, the second, at least 15 minutes later, makes the photos private again. In
between the site still has the static links in its cached pages. Only links the site itself accepts as `portfolio/<file>` of the named bucket
are touched; any other value is listed and left alone.

It writes nothing without --apply. --project and --bucket are required and must be
the ones the credentials point at. A run can be repeated: what is done is skipped,
and an interrupted run is completed by the next one. A project edited in the Console
during the run keeps the Console's version. Output: project ids, never links.

--revert needs the Firebase service to serve public links: not once App Check is
enforced on Storage.

Usage (from backend_python/, credentials from .env):
    uv run python scripts/migrate_portfolio_links.py --project ID --bucket NAME            # dry run
    uv run python scripts/migrate_portfolio_links.py --project ID --bucket NAME --apply
    uv run python scripts/migrate_portfolio_links.py --project ID --bucket NAME --revert [--apply]
Exit code: 0 done, 1 some project failed (run it again), 2 wrong arguments or target.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from google.api_core.exceptions import GoogleAPIError  # noqa: E402
from google.auth.exceptions import GoogleAuthError  # noqa: E402
from src.db.firebase_client import get_async_firestore_client  # noqa: E402
from src.schemas.admin_content import portfolio_blob_path  # noqa: E402
from src.services import admin_content as svc  # noqa: E402
from src.services import portfolio_images  # noqa: E402
from src.services.audit import AuditAction, AuditResourceType, write_audit_event  # noqa: E402

VIA = "scripts/migrate_portfolio_links.py"


class WrongTargetError(ValueError):
    """The credentials point at a project or bucket other than the named one."""


@dataclass(frozen=True)
class Photo:
    """A project's photo as it was when the run read it."""

    project_id: str
    url: str
    path: str
    read_at: datetime


@dataclass
class Report:
    changed: int = 0
    unchanged: int = 0
    skipped: int = 0
    failed: int = 0
    still_public: int = 0  # revert only: photos left for the next run


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", required=True, help="the Google Cloud project you mean to change")
    parser.add_argument("--bucket", required=True, help="its Storage bucket")
    parser.add_argument("--apply", action="store_true", help="write (default: only show what would change)")
    parser.add_argument("--revert", action="store_true", help="give the previous links back")
    parser.add_argument("--operator", default="cli", help="who runs the change (stored in the audit log)")
    return parser.parse_args(argv)


def check_target(args: argparse.Namespace, project: str | None, bucket: str) -> None:
    if args.project != project or args.bucket != bucket:
        raise WrongTargetError("The credentials point at another project or bucket: nothing was done.")


def firebase_url(bucket: str, blob_path: str) -> str:
    """The link used before this change, served by Firebase."""
    return f"https://firebasestorage.googleapis.com/v0/b/{bucket}/o/{blob_path.replace('/', '%2F')}?alt=media"


async def _save_link(db: Any, photo: Photo, url: str) -> None:
    """Change the link only if the project is still as it was read."""
    option = db.write_option(last_update_time=photo.read_at)
    await db.collection(svc.PORTFOLIO).document(photo.project_id).update({"image_url": url}, option=option)


async def _audit(project_id: str, operator: str, revert: bool) -> None:
    metadata = {"via": VIA, "fields": ["image_url"], "revert": revert}
    await write_audit_event(
        AuditAction.PORTFOLIO_UPDATE, AuditResourceType.CONTENT, project_id, user_id=operator, metadata=metadata
    )


async def migrate(
    db: Any, bucket: str, *, apply: bool = False, revert: bool = False, operator: str = "cli"
) -> Report:
    report = Report()
    would = "" if apply else "would be "
    in_use: set[str] = set()  # photos a project had the static link of when the run began
    photos: list[Photo] = []
    async for snap in db.collection(svc.PORTFOLIO).stream():
        url = (snap.to_dict() or {}).get("image_url")
        path = portfolio_blob_path(url, bucket) if isinstance(url, str) else None
        if not isinstance(url, str) or path is None:
            report.skipped += 1
            print(f"  {snap.id}: no portfolio link, left alone")
            continue
        photos.append(Photo(snap.id, url, path, snap.update_time))
        if not url.startswith("https://firebasestorage.googleapis.com/"):
            in_use.add(path)

    for photo in photos:
        path = photo.path
        target = firebase_url(bucket, path) if revert else portfolio_images.public_url(bucket, path)
        try:
            public = await asyncio.to_thread(portfolio_images.is_public_sync, path)
            waiting = revert and public and path in in_use
            report.still_public += waiting
            if photo.url == target and (public != revert or waiting):
                report.unchanged += 1
                print(f"  {photo.project_id}: already done")
                continue
            if apply:
                # The link must never point at a photo nobody can open: publish before, withdraw after.
                if not revert and not public:
                    await asyncio.to_thread(portfolio_images.publish_sync, path)
                if photo.url != target:
                    await _save_link(db, photo, target)
                if revert and public and not waiting:
                    await asyncio.to_thread(portfolio_images.withdraw_sync, path)
                await _audit(photo.project_id, operator, revert)
            report.changed += 1
            done = "moved to the static link" if not revert else "given the previous link" if waiting else "made private"
            print(f"  {photo.project_id}: {would}{done}")
        except (GoogleAPIError, GoogleAuthError, OSError) as exc:
            report.failed += 1
            print(f"  {photo.project_id}: FAILED [{type(exc).__name__}], run it again")
    return report


async def _run(args: argparse.Namespace) -> int:
    db = get_async_firestore_client()
    try:
        check_target(args, db.project, svc.bucket_name())
    except WrongTargetError as exc:
        print(exc, file=sys.stderr)
        return 2
    print(f"{'REVERT' if args.revert else 'MIGRATE'} on {args.project}{'' if args.apply else ' - DRY RUN, nothing is written'}")
    report = await migrate(db, args.bucket, apply=args.apply, revert=args.revert, operator=args.operator)
    print(
        f"{'Changed' if args.apply else 'To change'}: {report.changed} · already done: {report.unchanged}"
        f" · left alone: {report.skipped} · failed: {report.failed}"
    )
    if report.still_public:
        print(f"Still public: {report.still_public}. Wait 15 minutes, then run --revert again to make them private.")
    return 1 if report.failed else 0


def main() -> int:
    return asyncio.run(_run(parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
