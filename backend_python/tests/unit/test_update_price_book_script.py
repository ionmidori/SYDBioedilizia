"""scripts/update_price_book.py (card L3): it shows every difference first, writes only with
--apply, never overwrites what the admin set by hand without being told to, and does not publish
before the packages use the new codes."""
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from scripts import update_price_book as script
from src.schemas.assembly_library import AssemblyLibrary
from src.schemas.price_book import PriceBookItem
from src.services import price_book
from tests.unit.firestore_fakes import FakeDb, FakeTransaction
from tests.unit.new_price_book import old_book

NOW = datetime(2026, 12, 27, 10, 0, tzinfo=UTC)
PATH = ("app_config", "price_book")
NO_PACKAGES = AssemblyLibrary(version="t", description="t", assemblies=[], dependency_rules=[])


def _packages_using(sku: str) -> AssemblyLibrary:
    """One package with one line on `sku`, a code sold at a lump sum."""
    return AssemblyLibrary.model_validate({
        "version": "t", "description": "t", "dependency_rules": [],
        "assemblies": [{
            "id": "ASM-T", "name": "Prova", "description": "t", "triggers": ["t"], "questions_required": [],
            "phases": [{"phase": "Lavori", "skus": [{"sku": sku, "unit": "ps", "qty_formula": "1", "note": "n"}]}],
        }],
    })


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
    """The price book saved from /admin: the one before card L4 with the admin's `edits` by SKU."""
    items = old_book()
    for sku, fields in edits.items():
        next(i for i in items if i["sku"] == sku.replace("_", "-")).update(fields)
    # Saved while the packages still used its codes: today's would refuse it.
    with patch.object(price_book, "load_library", lambda: NO_PACKAGES):
        await price_book.save(db, [PriceBookItem(**i) for i in items], 0, "admin-a", NOW)


def _stored(db: FakeDb) -> dict[str, dict[str, Any]]:
    return {i["sku"]: i for i in db.get_data(*PATH)["items"]}


def test_the_bundled_price_book_is_the_script_s_result() -> None:
    """The script, run on the price book of before card L4, gives the one that ships with the code."""
    seed = price_book.seed_items()

    plan = script.plan_update(old_book(), seed, script.load_update())

    assert not plan.conflicts
    assert plan.items == {item["sku"]: item for item in seed}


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
    db: FakeDb, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(script, "load_library", lambda: _packages_using("BAG-SAN-001"))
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
    items = old_book()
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


# ── Restoring a stored version (L4, A5) ───────────────────────────────────────


async def _two_versions(db: FakeDb) -> None:
    """Version 1 is the price book before card L4, version 2 has a new paint price."""
    await _saved(db)
    items = [PriceBookItem(**i) for i in old_book()]
    items = [i.model_copy(update={"unit_price": 99.0}) if i.sku == "PIT-001" else i for i in items]
    await price_book.save(db, items, 1, "admin-a", NOW)


async def test_restore_writes_nothing_without_apply(db: FakeDb, capsys: pytest.CaptureFixture[str]) -> None:
    await _two_versions(db)
    before = dict(db.docs)

    assert await script.restore(db, 1, apply=False) == 0

    out = capsys.readouterr().out
    assert db.docs == before
    assert "PIT-001: prezzo 99.0 -> 12.0" in out and "non ha scritto niente" in out


async def test_restore_brings_back_the_old_version_as_a_new_one(db: FakeDb, packages_updated: None) -> None:
    await _two_versions(db)

    assert await script.restore(db, 1, apply=True) == 0

    assert db.get_data(*PATH)["version"] == 3
    assert _stored(db)["PIT-001"]["unit_price"] == 12.0


async def test_restore_is_refused_while_the_packages_need_the_new_codes(
    db: FakeDb, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Version 1 lacks a code the packages use: restoring it would take that code out."""
    await _saved(db)
    with_new = [PriceBookItem(**i) for i in old_book()]
    with_new.append(PriceBookItem(
        sku="BAG-POSA-001", description="Posa dei sanitari", unit="ps", unit_price=650.0, category="Bagno",
    ))
    await price_book.save(db, with_new, 1, "admin-a", NOW)
    monkeypatch.setattr(price_book, "load_library", lambda: _packages_using("BAG-POSA-001"))
    before = dict(db.docs)

    assert await script.restore(db, 1, apply=True) == 1

    assert db.docs == before
    assert "BAG-POSA-001" in capsys.readouterr().out


async def test_restore_of_a_version_that_is_not_there_says_so(
    db: FakeDb, capsys: pytest.CaptureFixture[str]
) -> None:
    await _saved(db)
    assert await script.restore(db, 7, apply=True) == 1
    assert "La versione 7 non c'è" in capsys.readouterr().out


@pytest.mark.parametrize("decision", ["--take", "--keep"])
def test_restore_does_not_combine_with_a_decision(decision: str) -> None:
    with pytest.raises(SystemExit):
        script.parse_args(["--restore", "1", decision, "PAV-001"])


def test_restore_reads_the_version_number() -> None:
    assert script.parse_args(["--restore", "12"]).restore == 12
    assert script.parse_args([]).restore is None


async def test_a_version_number_used_twice_reads_the_newest(db: FakeDb) -> None:
    """A reset document starts the numbering again: the history then has two version 1."""
    await _saved(db)
    del db.docs[PATH]
    items = [PriceBookItem(**i) for i in price_book.seed_items()]
    items = [i.model_copy(update={"unit_price": 99.0}) if i.sku == "PIT-001" else i for i in items]
    await price_book.save(db, items, 0, "admin-a", NOW + timedelta(days=1))

    read = await price_book.read_version(db, 1)

    assert read is not None
    assert next(i.unit_price for i in read if i.sku == "PIT-001") == 99.0
