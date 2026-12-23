"""
ModelArmorService._parse_result against REAL Model Armor protos.

Regression: the verdict was read with `str(enum)`, which on Python >= 3.11
returns "2" for MATCH_FOUND, so no prompt or response was ever blocked.
"""
import pytest
from google.cloud import modelarmor_v1
from src.services.model_armor.model_armor_client import ModelArmorService

MATCH = modelarmor_v1.FilterMatchState.MATCH_FOUND
NO_MATCH = modelarmor_v1.FilterMatchState.NO_MATCH_FOUND


def _result(state, pi_state):
    return modelarmor_v1.SanitizationResult(
        filter_match_state=state,
        filter_results={
            "pi_and_jailbreak": modelarmor_v1.FilterResult(
                pi_and_jailbreak_filter_result=modelarmor_v1.PiAndJailbreakFilterResult(match_state=pi_state)
            ),
        },
    )


def test_match_found_blocks():
    verdict = ModelArmorService._parse_result(_result(MATCH, MATCH))
    assert verdict.is_blocked is True
    assert verdict.filter_match_state == "MATCH_FOUND"
    assert verdict.matched_filters == {"pi_and_jailbreak": "MATCH_FOUND"}


def test_no_match_found_passes():
    verdict = ModelArmorService._parse_result(_result(NO_MATCH, NO_MATCH))
    assert verdict.is_blocked is False
    assert verdict.filter_match_state == "NO_MATCH_FOUND"


@pytest.mark.parametrize("member", ["inspect_result", "deidentify_result", "redact_result"])
@pytest.mark.parametrize("state, skipped", [("EXECUTION_SKIPPED", ("sdp",)), ("EXECUTION_SUCCESS", ())])
def test_the_sensitive_data_filter_reports_when_it_did_not_run(member, state, skipped):
    """Its state is one level deeper than the other filters'."""
    result = modelarmor_v1.SanitizationResult(
        filter_match_state=NO_MATCH,
        filter_results={"sdp": {"sdp_filter_result": {member: {"execution_state": state}}}},
    )
    verdict = ModelArmorService._parse_result(result)
    assert verdict.skipped_filters == skipped and verdict.is_blocked is False


@pytest.mark.parametrize(
    "invocation, sdp_skipped, incomplete",
    [
        ("SUCCESS", False, False),
        ("INVOCATION_RESULT_UNSPECIFIED", False, False),
        ("PARTIAL", False, True),  # something did not run and no filter says so
        ("PARTIAL", True, False),  # the filter that did not run is in skipped_filters
        ("FAILURE", False, True),
        ("FAILURE", True, True),  # every filter, whatever the single results say
    ],
)
def test_an_incomplete_scan_is_carried_on_the_verdict(invocation, sdp_skipped, incomplete):
    state = "EXECUTION_SKIPPED" if sdp_skipped else "EXECUTION_SUCCESS"
    result = modelarmor_v1.SanitizationResult(
        filter_match_state=NO_MATCH,
        invocation_result=invocation,
        filter_results={"sdp": {"sdp_filter_result": {"inspect_result": {"execution_state": state}}}},
    )
    verdict = ModelArmorService._parse_result(result)
    assert verdict.unnamed_skip is incomplete
    assert verdict.is_blocked is False  # unchanged: the callers decide
