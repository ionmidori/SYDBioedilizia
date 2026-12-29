"""Phase 140 step 3: what the client may send from the confirmation card."""
import pytest
from pydantic import ValidationError
from src.schemas.confirmation import ConfirmationUpdate


@pytest.mark.parametrize("body", [
    pytest.param({}, id="nothing-to-confirm"),
    pytest.param({"measures": [{"name": "volume", "value": 3}]}, id="unknown-measure"),
    pytest.param({"measures": [{"name": "mq", "value": 10_001}]}, id="measure-too-large"),
    pytest.param({"measures": [{"name": "mq", "value": -1}]}, id="negative-measure"),
    pytest.param({"measures": [{"name": "mq", "value": 6}, {"name": "mq", "value": 7}]}, id="measure-twice"),
    pytest.param({"element_choices": [{"element": "sanitari", "action": "demolish"}]}, id="unknown-action"),
    pytest.param({"element_choices": [{"element": "sanitari", "action": "keep"},
                                      {"element": "sanitari", "action": "reuse"}]}, id="element-twice"),
    pytest.param({"measures": [], "extra": 1}, id="extra-field"),
])
def test_invalid_updates_are_rejected(body: dict) -> None:
    with pytest.raises(ValidationError):
        ConfirmationUpdate.model_validate(body)


def test_a_valid_update() -> None:
    update = ConfirmationUpdate.model_validate(
        {"measures": [{"name": "mq", "value": 6.5}], "element_choices": [{"element": "sanitari", "action": "keep"}]}
    )
    assert update.measures[0].value == 6.5 and update.element_choices[0].action == "keep"


_WINDOW = {"kind": "finestra", "count": 2, "width_m": 1.2, "height_m": 1.4, "opening": "battente"}


@pytest.mark.parametrize("windows", [
    pytest.param([], id="no-rows"),
    pytest.param([_WINDOW] * 11, id="eleven-rows"),
    pytest.param([{**_WINDOW, "count": 0}], id="count-zero"),
    pytest.param([{**_WINDOW, "count": 51}], id="count-too-large"),
    pytest.param([{**_WINDOW, "width_m": 120, "height_m": 140}], id="centimetres"),
    pytest.param([{**_WINDOW, "height_m": None}], id="one-side"),
    pytest.param([{**_WINDOW, "size_source": "confirmed"}], id="a-source-from-the-client"),
])
def test_invalid_window_rows_are_rejected(windows: list[dict]) -> None:
    with pytest.raises(ValidationError):
        ConfirmationUpdate.model_validate({"windows": windows})


def test_windows_alone_are_a_confirmation_and_absent_ones_are_not_touched() -> None:
    update = ConfirmationUpdate.model_validate({"windows": [{"kind": "porta_finestra", "count": 1}]})
    assert update.windows is not None and update.windows[0].width_m is None
    assert ConfirmationUpdate.model_validate({"measures": [{"name": "mq", "value": 6}]}).windows is None


def test_the_rows_the_card_showed_travel_with_the_new_ones() -> None:
    update = ConfirmationUpdate.model_validate({"windows": [_WINDOW], "windows_before": [{**_WINDOW, "count": 1}]})
    assert update.windows_before is not None and update.windows_before[0].count == 1
    assert ConfirmationUpdate.model_validate({"windows": [_WINDOW]}).windows_before is None


@pytest.mark.parametrize("rows", [
    pytest.param([], id="no-rows"),
    pytest.param([_WINDOW] * 11, id="eleven-rows"),
    pytest.param([{**_WINDOW, "size_source": "confirmed"}], id="a-source-from-the-client"),
])
def test_invalid_shown_rows_are_rejected(rows: list[dict]) -> None:
    with pytest.raises(ValidationError, match="windows_before"):
        ConfirmationUpdate.model_validate({"windows": [_WINDOW], "windows_before": rows})


def test_shown_rows_alone_are_not_a_confirmation() -> None:
    with pytest.raises(ValidationError, match="without the new ones"):
        ConfirmationUpdate.model_validate({"measures": [{"name": "mq", "value": 6}], "windows_before": [_WINDOW]})


# Package choices (L5, PR 5)

_CHOICE = {"assembly_id": "ASM-PAVIMENTO", "choice": "posa_pavimento", "option": "sopra"}


def test_a_package_choice_alone_is_a_confirmation() -> None:
    update = ConfirmationUpdate.model_validate({"package_choices": [_CHOICE]})
    assert update.package_choices[0].option == "sopra"


@pytest.mark.parametrize("choices", [
    pytest.param([_CHOICE, {**_CHOICE, "option": "togliere"}], id="same-choice-twice"),
    pytest.param([{**_CHOICE, "option": ""}], id="empty-option"),
    pytest.param([{**_CHOICE, "choice": "c" * 65}], id="choice-too-long"),
    pytest.param([{**_CHOICE, "label": "Posa"}], id="extra-field"),
    pytest.param([{**_CHOICE, "choice": f"c{i}"} for i in range(33)], id="too-many"),
])
def test_invalid_package_choices_are_rejected(choices: list[dict]) -> None:
    with pytest.raises(ValidationError):
        ConfirmationUpdate.model_validate({"package_choices": choices})


def test_the_same_choice_of_two_packages_is_two_choices() -> None:
    update = ConfirmationUpdate.model_validate(
        {"package_choices": [_CHOICE, {**_CHOICE, "assembly_id": "ASM-CUCINA-FULL"}]}
    )
    assert len(update.package_choices) == 2
