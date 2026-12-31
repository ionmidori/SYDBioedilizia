"""
Model Armor Client — Singleton wrapper around google.cloud.modelarmor_v1.

Provides sanitize_prompt() and sanitize_response() methods with graceful
degradation (fail-open) if the API is unavailable.

Architecture:
    - Uses regional endpoints: modelarmor.{location}.rep.googleapis.com
    - Template ID defines active filters (RAI, PI, SDP, malicious URIs, CSAM)
    - REST transport for compatibility with Cloud Run / containerized envs

References:
    - https://docs.cloud.google.com/model-armor/sanitize-prompts-responses
    - OWASP LLM01 (Prompt Injection), OWASP LLM02 (Insecure Output)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from functools import lru_cache

from google.api_core import retry as api_retry
from google.api_core.client_options import ClientOptions
from google.api_core.exceptions import BadRequest, GoogleAPIError
from google.auth.exceptions import GoogleAuthError

from src.services.model_armor.armor_events import ArmorErrorClass, ArmorPhase, classify_error, log_armor_event

logger = logging.getLogger(__name__)

# Filters that mean an attack or abuse (not sensitive data nor RAI): one of these
# that did not run leaves the content unchecked.
THREAT_FILTERS = frozenset({"pi_and_jailbreak", "malicious_uris", "csam"})

# The API, the credentials or the network (requests' errors are OSError).
_SERVICE_ERRORS = (GoogleAPIError, GoogleAuthError, OSError)

# The sensitive-data result holds its state one level deeper, in the one of these that is set.
_SDP_RESULTS = ("inspect_result", "deidentify_result", "redact_result")


def _enum_name(value: object) -> str:
    """Name of a proto-plus enum value ("MATCH_FOUND").

    proto-plus enums are IntEnum: since Python 3.11 `str()` returns the number
    ("2"), not "FilterMatchState.MATCH_FOUND". Parsing the verdict from
    `str()` made every scan look clean on Python 3.14 (production), so Model
    Armor never blocked anything; on <=3.10 the substring check matched
    "NO_MATCH_FOUND" too and would have blocked everything.
    """
    name = getattr(value, "name", None)
    return name if isinstance(name, str) else str(value)


@dataclass(frozen=True)
class SanitizationVerdict:
    """Simplified result from Model Armor API call."""

    is_blocked: bool
    filter_match_state: str  # "MATCH_FOUND" | "NO_MATCH_FOUND"
    matched_filters: dict[str, str]  # filter_name -> match_state
    raw_response: object  # Original API response for debugging
    # Filters that did not run (e.g. a file over Model Armor's size limit).
    skipped_filters: tuple[str, ...] = ()
    # Filters whose result says they ran.
    executed_filters: tuple[str, ...] = ()
    # "SUCCESS" | "PARTIAL" (some filters did not run) | "FAILURE" (none did); "" without an answer.
    invocation_result: str = ""
    # Why there is no verdict; None when the scan answered.
    error_class: ArmorErrorClass | None = None

    def not_run(self, required: frozenset[str]) -> list[str]:
        """Which of these filters did not run. In an incomplete scan one that failed can
        be missing from the results: there, only a filter that says it ran counts."""
        if self.invocation_result in ("PARTIAL", "FAILURE"):
            return sorted(required.difference(self.executed_filters))
        return sorted(required.intersection(self.skipped_filters))

    def matched_any(self, filters: frozenset[str]) -> bool:
        """True if one of these filters found a match."""
        return any(self.matched_filters.get(name) == "MATCH_FOUND" for name in filters)


class ModelArmorService:
    """Singleton client for Google Cloud Model Armor API.

    Usage::

        service = get_model_armor_service()
        verdict = service.sanitize_prompt("user input text")
        if verdict.is_blocked:
            # reject prompt
    """

    def __init__(
        self,
        project_id: str,
        location: str,
        template_id: str,
    ) -> None:
        self._project_id = project_id
        self._location = location
        self._template_id = template_id
        self._template_name = (
            f"projects/{project_id}/locations/{location}/templates/{template_id}"
        )
        from src.core.config import settings

        self._timeout = settings.MODEL_ARMOR_TIMEOUT_SECONDS
        self._retry = api_retry.Retry(
            predicate=api_retry.if_transient_error,
            initial=0.1,
            maximum=1.0,
            timeout=self._timeout,
        )
        # A PDF takes longer than a chat message: its own, wider deadline.
        self._document_timeout = settings.MODEL_ARMOR_DOCUMENT_TIMEOUT_SECONDS
        self._document_retry = api_retry.Retry(
            predicate=api_retry.if_transient_error,
            initial=0.2,
            maximum=2.0,
            timeout=self._document_timeout,
        )
        self._client = self._create_client()
        logger.info(
            "[ModelArmor] Initialized — location=%s template=%s",
            location,
            template_id,
        )

    def _create_client(self):
        """Create ModelArmorClient with regional endpoint (REST transport)."""
        from google.cloud import modelarmor_v1

        return modelarmor_v1.ModelArmorClient(
            transport="rest",
            client_options=ClientOptions(
                api_endpoint=f"modelarmor.{self._location}.rep.googleapis.com"
            ),
        )

    @staticmethod
    def _failed(exc: Exception, phase: ArmorPhase, state: str = "API_ERROR") -> SanitizationVerdict:
        """Log the failed call and return its verdict (F-02).

        Fail-open (is_blocked=False) by default to preserve availability; set
        MODEL_ARMOR_FAIL_CLOSED=True to block on error/timeout instead.
        """
        from src.core.config import settings

        error_class = classify_error(exc)
        log_armor_event("model_armor_scan_failed", phase=phase, error_class=error_class)
        return SanitizationVerdict(
            is_blocked=settings.MODEL_ARMOR_FAIL_CLOSED,
            filter_match_state=state,
            matched_filters={},
            raw_response=None,
            error_class=error_class,
        )

    def sanitize_prompt(self, text: str, *, phase: ArmorPhase = "input") -> SanitizationVerdict:
        """Sanitize a user prompt via Model Armor API.

        Args:
            text: The raw user prompt text to scan.
            phase: Where the scan happens, for the event of a failure.

        Returns:
            SanitizationVerdict with is_blocked=True if any filter matched.

        Raises:
            Never — all API errors are caught and result in fail-open verdict.
        """
        try:
            from google.cloud import modelarmor_v1

            request = modelarmor_v1.SanitizeUserPromptRequest(
                name=self._template_name,
                user_prompt_data=modelarmor_v1.DataItem(text=text),
            )
            # Bounded: the scan sits on the chat's critical path. Transient
            # errors are retried within the same overall deadline, so an
            # unscanned pass (fail-open) needs a real outage, not one blip.
            response = self._client.sanitize_user_prompt(
                request=request, timeout=self._timeout, retry=self._retry
            )
            return self._parse_result(response.sanitization_result)
        except _SERVICE_ERRORS as exc:
            return self._failed(exc, phase)
        except Exception as exc:
            logger.error("[ModelArmor] Unexpected error on sanitize_prompt", exc_info=True)
            return self._failed(exc, phase, "UNEXPECTED_ERROR")

    def sanitize_pdf(self, content: bytes) -> SanitizationVerdict:
        """Scan an uploaded PDF as user input (SYD-SEC-08).

        The model reads the document, so an instruction hidden in it is an
        indirect prompt injection. Model Armor extracts the text itself; a file
        over its limit (4 MB, or more than 5 embedded images) comes back with
        every filter skipped. Never raises: an error gives the error verdict.
        """
        try:
            from google.cloud import modelarmor_v1

            request = modelarmor_v1.SanitizeUserPromptRequest(
                name=self._template_name,
                user_prompt_data=modelarmor_v1.DataItem(
                    byte_item=modelarmor_v1.ByteDataItem(
                        byte_data_type=modelarmor_v1.ByteDataItem.ByteItemType.PDF,
                        byte_data=content,
                    )
                ),
            )
            response = self._client.sanitize_user_prompt(
                request=request, timeout=self._document_timeout, retry=self._document_retry
            )
            return self._parse_result(response.sanitization_result)
        except BadRequest as exc:
            # The file itself was refused (400, e.g. INVALID_DOCUMENT_INPUT: the
            # REST transport raises BadRequest, InvalidArgument is its gRPC
            # subclass), not an outage: it cannot be scanned.
            return replace(self._failed(exc, "pdf", "INVALID_INPUT"), is_blocked=True)
        except _SERVICE_ERRORS as exc:
            return self._failed(exc, "pdf")
        except Exception as exc:
            logger.error("[ModelArmor] Unexpected error on sanitize_pdf", exc_info=True)
            return self._failed(exc, "pdf", "UNEXPECTED_ERROR")

    def warm_up(self) -> SanitizationVerdict:
        """One throwaway scan at startup: fetches the OAuth token and opens the
        TLS connection, which otherwise cost ~0.8s on a user's first message.

        It proves the connection and the permissions, not the filters: Model Armor
        gives no prompt-injection result for a text this short."""
        return self.sanitize_prompt("ciao", phase="warm_up")

    def sanitize_response(self, text: str) -> SanitizationVerdict:
        """Sanitize a model response via Model Armor API.

        Args:
            text: The raw model response text to scan.

        Returns:
            SanitizationVerdict with is_blocked=True if any filter matched.

        Raises:
            Never — all API errors are caught and result in fail-open verdict.
        """
        try:
            from google.cloud import modelarmor_v1

            request = modelarmor_v1.SanitizeModelResponseRequest(
                name=self._template_name,
                model_response_data=modelarmor_v1.DataItem(text=text),
            )
            response = self._client.sanitize_model_response(
                request=request, timeout=self._timeout, retry=self._retry
            )
            return self._parse_result(response.sanitization_result)
        except _SERVICE_ERRORS as exc:
            return self._failed(exc, "output")
        except Exception as exc:
            logger.error("[ModelArmor] Unexpected error on sanitize_response", exc_info=True)
            return self._failed(exc, "output", "UNEXPECTED_ERROR")

    @staticmethod
    def _parse_result(sanitization_result) -> SanitizationVerdict:
        """Parse the sanitization_result proto into a typed SanitizationVerdict.

        Filter key mapping (API response key → proto attribute):
            'rai'              → rai_filter_result
            'pi_and_jailbreak' → pi_and_jailbreak_filter_result
            'malicious_uris'   → malicious_uri_filter_result
            'csam'             → csam_filter_filter_result  (always active, not configurable)
            'sdp'              → sdp_filter_result

        Note: CSAM detection is always enforced by the Model Armor infrastructure
        regardless of filterConfig. It cannot be disabled via template settings.
        """
        filter_match_state = _enum_name(sanitization_result.filter_match_state)
        # Exact comparison: "MATCH_FOUND" is a substring of "NO_MATCH_FOUND".
        is_blocked = filter_match_state == "MATCH_FOUND"

        # The filter_results map key already identifies which oneof member is
        # set, so read that attribute directly. NOTE: hasattr() cannot detect
        # presence on a proto message (every schema field always "exists"), which
        # made the previous hasattr-chain always take the rai branch and mislabel
        # every other filter. proto-plus does not expose HasField() either, so we
        # key off the map key instead of probing presence (Gemini review).
        _KEY_TO_ATTR = {
            "rai": "rai_filter_result",
            "pi_and_jailbreak": "pi_and_jailbreak_filter_result",
            "malicious_uris": "malicious_uri_filter_result",
            # CSAM: always executed (EXECUTION_SUCCESS), not configurable in template.
            "csam": "csam_filter_filter_result",
            "sdp": "sdp_filter_result",
        }
        matched_filters: dict[str, str] = {}
        execution_states: dict[str, set[str]] = {}
        for filter_key, filter_value in sanitization_result.filter_results.items():
            attr_name = _KEY_TO_ATTR.get(filter_key)
            sub_result = getattr(filter_value, attr_name, None) if attr_name else None
            if sub_result is not None and hasattr(sub_result, "match_state"):
                matched_filters[filter_key] = _enum_name(sub_result.match_state)
            results = [getattr(sub_result, name, None) for name in _SDP_RESULTS] if filter_key == "sdp" else [sub_result]
            execution_states[filter_key] = {_enum_name(getattr(result, "execution_state", "")) for result in results}

        return SanitizationVerdict(
            is_blocked=is_blocked,
            filter_match_state=filter_match_state,
            matched_filters=matched_filters,
            raw_response=sanitization_result,
            skipped_filters=tuple(sorted(k for k, states in execution_states.items() if "EXECUTION_SKIPPED" in states)),
            executed_filters=tuple(sorted(k for k, states in execution_states.items() if "EXECUTION_SUCCESS" in states)),
            invocation_result=_enum_name(sanitization_result.invocation_result),
        )


@lru_cache(maxsize=1)
def get_model_armor_service() -> ModelArmorService | None:
    """Factory/singleton for ModelArmorService.

    Returns None if Model Armor is disabled or misconfigured.
    """
    from src.core.config import settings

    if not settings.MODEL_ARMOR_ENABLED:
        logger.debug("[ModelArmor] Disabled via MODEL_ARMOR_ENABLED=False")
        return None

    if not settings.MODEL_ARMOR_TEMPLATE_ID:
        logger.warning(
            "[ModelArmor] Enabled but MODEL_ARMOR_TEMPLATE_ID is empty — disabling"
        )
        return None

    project_id = settings.GOOGLE_CLOUD_PROJECT
    if not project_id:
        logger.warning(
            "[ModelArmor] Enabled but GOOGLE_CLOUD_PROJECT is empty — disabling"
        )
        return None

    return ModelArmorService(
        project_id=project_id,
        location=settings.MODEL_ARMOR_LOCATION,
        template_id=settings.MODEL_ARMOR_TEMPLATE_ID,
    )
