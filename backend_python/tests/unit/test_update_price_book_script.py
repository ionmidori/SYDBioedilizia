"""scripts/update_price_book.py (card L3): it shows every difference first, writes only with
--apply, never overwrites what the admin set by hand without being told to, and does not publish
before the packages use the new codes."""
from datetime import UTC, datetime
from typing import Any

import pytest
from scripts import update_price_book as script
from src.schemas.assembly_library import AssemblyLibrary
from src.schemas.price_book import PriceBookItem
from src.services import price_book
from tests.unit.firestore_fakes import FakeDb, FakeTransaction

NOW = datetime(2026, 12, 27, 10, 0, tzinfo=UTC)
PATH = ("app_config", "price_book")
NO_PACKAGES = AssemblyLibrary(version="t", description="t", assemblies=[], dependency_rules=[])


@pytest.fixture
def db(monkeypatch: pytest.MonkeyPatch) -> FakeDb:
    fake = FakeDb()

    async def transact(_db: Any, body: Any) -> Any:
        return await body(FakeTransaction(fake))

    monkeypatch.setattr(price_book, "_transact", transact)
    return fake


@pytest.fixture
def packages_updated(monkeypatch: pytest.MonkeyPatch) -> None:
    """As after card L4: no package uses an old code."""
    monkeypatch.setattr(script, "load_library", lambda: NO_PACKAGES)
    monkeypatch.setattr(price_book, "load_library", lambda: NO_PACKAGES)


async def _saved(db: FakeDb, **edits: dict[str, Any]) -> None:
    """The price book saved from /admin: the bundled one with the admin's `edits` by SKU."""
    items = price_book.seed_items()
    for sku, fields in edits.items():
        next(i for i in items if i["sku"] == sku.replace("_", "-")).update(fields)
    await price_book.save(db, [PriceBookItem(**i) for i in items], 0, "admin-a", NOW)


def _stored(db: FakeDb) -> dict[str, dict[str, Any]]:
    return {i["sku"]: i for i in db.get_data(*PATH)["items"]}


async def test_the_script_changes_nothing_without_apply(db: FakeDb, capsys: pytest.CaptureFixture[str]) -> None:
    await _saved(db)
    before = dict(db.docs)

    assert await script.run(db, apply=False) == 0

    out = capsys.readouterr().out
    assert db.docs == before
    assert "PAV-001: prezzo 30.0 -> 50.0" in out
    assert "BAG-POSA-001: nuova, 650.0 / ps" in out
    assert "BAG-SAN-001: esce dal listino" in out
    assert "non ha scritto niente" in out


async def test_admin_prices_are_not_overwritten_silently(
    db: FakeDb, packages_updated: None, capsys: pytest.CaptureFixture[str]
) -> None:
    await _saved(db, PAV_001={"unit_price": 33.0}, BAG_SAN_001={"unit_price": 600.0})
    before = dict(db.docs)

    assert await script.run(db, apply=True) == 1

    out = capsys.readouterr().out
    assert db.docs == before
    assert "PAV-001" in out and "33.0" in out and "BAG-SAN-001" in out and "600.0" in out


@pytest.mark.parametrize(("decision", "price", "retired_stays"), [("keep", 33.0, True), ("take", 50.0, False)])
async def test_each_hand_edit_is_decided(
    db: FakeDb, packages_updated: None, decision: str, price: float, retired_stays: bool
) -> None:
    await _saved(db, PAV_001={"unit_price": 33.0}, BAG_SAN_001={"unit_price": 600.0})
    skus = frozenset({"PAV-001", "BAG-SAN-001"})

    assert await script.run(db, apply=True, **{decision: skus}) == 0

    assert _stored(db)["PAV-001"]["unit_price"] == price
    assert ("BAG-SAN-001" in _stored(db)) is retired_stays


async def test_publishing_writes_the_new_price_book_once(
    db: FakeDb, packages_updated: None, capsys: pytest.CaptureFixture[str]
) -> None:
    await _saved(db)

    assert await script.run(db, apply=True) == 0

    stored = _stored(db)
    assert db.get_data(*PATH)["version"] == 2
    assert stored["BAG-POSA-001"]["unit_price"] == 650.0
    assert stored["IMP-ID-001"]["unit_price"] == 280.0
    assert "BAG-SAN-001" not in stored and "TERM-CAL-001" not in stored
    assert "range_max" not in stored["CS-001"]
    assert stored["MUR-005"]["description"] == "Rasatura pareti con solo stucco, da aggiungere alla pittura"

    capsys.readouterr()
    assert await script.run(db, apply=True) == 0
    assert db.get_data(*PATH)["version"] == 2
    assert "niente da cambiare" in capsys.readouterr().out


async def test_nothing_is_published_before_the_packages_use_the_new_codes(
    db: FakeDb, capsys: pytest.CaptureFixture[str]
) -> None:
    await _saved(db)
    before = dict(db.docs)

    assert await script.run(db, apply=True) == 1
    assert await script.run(db, apply=True, keep=frozenset(script.load_update().retired)) == 1

    assert db.docs == before
    assert "i pacchetti usano ancora" in capsys.readouterr().out


async def test_without_a_saved_price_book_nothing_is_created(
    db: FakeDb, packages_updated: None, capsys: pytest.CaptureFixture[str]
) -> None:
    """The admin's price book is saved: not finding it means the wrong project."""
    assert await script.run(db, apply=True) == 1
    assert db.docs == {}
    assert "Non trovo il listino salvato" in capsys.readouterr().out


async def test_a_code_written_by_hand_and_other_hand_edits_are_reported(
    db: FakeDb, packages_updated: None, capsys: pytest.CaptureFixture[str]
) -> None:
    items = price_book.seed_items()
    next(i for i in items if i["sku"] == "SC-002")["unit_price"] = 130.0
    items.append({"sku": "BAG-POSA-001", "description": "Posa a mano", "unit": "ps", "unit_price": 500.0,
                  "category": "Bagno"})
    items.append({"sku": "ADM-001", "description": "Voce dell'admin", "unit": "cad", "unit_price": 10.0,
                  "category": "Bagno"})
    await price_book.save(db, [PriceBookItem(**i) for i in items], 0, "admin-a", NOW)

    assert await script.run(db, apply=False) == 0
    out = capsys.readouterr().out
    assert "BAG-POSA-001: c'è già" in out and "SC-002" in out and "ADM-001" in out

    assert await script.run(db, apply=True, keep=frozenset({"BAG-POSA-001"})) == 0
    stored = _stored(db)
    assert (stored["BAG-POSA-001"]["unit_price"], stored["SC-002"]["unit_price"]) == (500.0, 130.0)
    assert "ADM-001" in stored


async def test_a_code_that_is_not_in_the_update_cannot_be_decided(
    db: FakeDb, packages_updated: None, capsys: pytest.CaptureFixture[str]
) -> None:
    await _saved(db)
    assert await script.run(db, apply=True, take=frozenset({"PAV-01"})) == 1
    assert db.get_data(*PATH)["version"] == 1
    assert "PAV-01" in capsys.readouterr().out


async def test_a_code_cannot_be_both_kept_and_taken(
    db: FakeDb, packages_updated: None, capsys: pytest.CaptureFixture[str]
) -> None:
    await _saved(db, PAV_001={"unit_price": 33.0})
    both = frozenset({"PAV-001"})

    assert await script.run(db, apply=True, take=both, keep=both) == 1

    assert _stored(db)["PAV-001"]["unit_price"] == 33.0
    assert "sia in --take sia in --keep" in capsys.readouterr().out


def test_a_repeated_option_adds_its_codes() -> None:
    args = script.parse_args(["--keep", "PAV-001", "--keep", "SC-002", "DEM-002", "--take", "MUR-005"])
    assert (args.keep, args.take, args.apply) == (["PAV-001", "SC-002", "DEM-002"], ["MUR-005"], False)


@pytest.mark.parametrize("edit", [{"description": "Un altro lavoro"}, {"unit": "cad"}], ids=["words", "unit"])
async def test_a_replaced_code_rewritten_by_hand_is_not_removed_silently(
    db: FakeDb, packages_updated: None, capsys: pytest.CaptureFixture[str], edit: dict[str, str]
) -> None:
    await _saved(db, BAG_SAN_001=edit)

    assert await script.run(db, apply=True) == 1

    assert "BAG-SAN-001" in _stored(db)
    assert "BAG-SAN-001: cambiata a mano" in capsys.readouterr().out
