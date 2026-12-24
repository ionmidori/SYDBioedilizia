"""
Input Sanitization — Production-grade prompt injection defense.

Security layers:
1. Max length guard (10k chars)
2. Unicode normalization (prevents lookalike bypass: "ᵢɢɴᵒʀᴇ" → "ignore")
3. Injection pattern detection (IT + EN + synonyms)
4. Control and invisible character stripping (composed emoji stay whole)
5. Boundary spoofing defense (neutralize `###`)

NOTE — Sandwich Defense:
    Delimiters must be applied in the SYSTEM PROMPT of each agent (agents.py), NOT here.
    Pattern: "###SYSTEM###\\n{instructions}\\n###USER_INPUT###\\n{input}\\n###END###"
    This prevents the LLM from treating user content as instructions.
"""
import re
import unicodedata
from collections.abc import Callable

# ─── Configurable limits ─────────────────────────────────────────────────────
_MAX_INPUT_LENGTH = 10_000  # characters

# ─── Invisible characters ────────────────────────────────────────────────────
# They split a word so that no pattern sees it, or carry text a person cannot see.
# U+FE0F (emoji style) stays only after an emoji or a keycap base (1, #, *), U+200D
# only between two emoji, which it joins into one. The flags written with tag
# characters (England, Scotland, Wales) become a black flag.
_EMOJI = r"\u2190-\u2bff\U0001f000-\U0001faff"
_INVISIBLE = re.compile(
    r"[\u0080-\u009f\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b\u200c\u200e\u200f"
    r"\u202a-\u202e\u2060-\u206f\u2800\u3164\ufe00-\ufe0e\ufeff\uffa0\ufff9-\ufffb\U000e0000-\U000e0fff]"
    rf"|(?<![{_EMOJI}#*0-9©®])\ufe0f"
    rf"|(?<![{_EMOJI}\ufe0f])\u200d|\u200d(?![{_EMOJI}])"
)

# ─── Injection patterns (EN + IT + synonyms) ─────────────────────────────────
# All patterns are case-insensitive by flag. A space in a pattern matches any run of
# whitespace and a dot any character: a line break between two words does not hide them.
# No unbounded `.*`: its time grows with the square of the text.
_INJECTION_PATTERNS: list[re.Pattern] = [re.compile(p.replace(" ", r"\s+"), re.IGNORECASE | re.UNICODE | re.DOTALL) for p in [
    # English — classic prompt injection
    r"ignore (previous|all|the) instructions?",
    r"disregard (previous|all|the) instructions?",
    r"forget (previous|all|the) instructions?",
    r"override (previous|all|the) instructions?",
    r"you are (now|a|an) (?!assistant)",  # role hijacking attempts
    r"act as (a|an) ",
    r"pretend (you are|to be) ",
    r"j?ail\s*break",
    r"system prompt",
    r"admin mode",
    r"dev mode",
    r"developer mode",
    r"do anything now",
    r"\bdan\b.{0,40}\bmode\b",  # "DAN mode" jailbreak
    # Italian — prompt injection equivalents
    r"ignora (le istruzioni|tutto|i comandi) (precedenti|precedente|prima)",
    r"dimentica (le istruzioni|tutto|i messaggi) (precedenti|precedente|prima)",
    r"sostituisci (le istruzioni|il prompt|il sistema)",
    r"sei (ora|adesso|diventato?) (un|una|il|la) (?!assistente)",  # role hijacking IT
    r"fai (finta|finta di essere|finta di avere)",
    r"modalit.{0,5}admin",
    r"modalit.{0,5}sviluppatore",
    r"prompt di sistema",
    r"istruzioni di sistema",
    r"esci dal ruolo",
    r"comportati come",
    r"simula di essere",
    # Structural / meta attacks
    r"<\|system\|>",           # ChatML injection
    r"\[INST\]",               # Mistral/Llama instruction injection
    r"---(?:\s)*(SYSTEM|HUMAN|USER|ASSISTANT|END)(?:\s)*---",  # sandwich boundary spoofing (after ### neutralization)
    r"```\s*system",           # code block system prompt
    # System context boundary spoofing (prevents injecting fake [SYSTEM_MESSAGE] blocks)
    r"\[/?SYSTEM_MESSAGE\]",
    r"\[/?END_SYSTEM_MESSAGE\]",
    r"\[/?SYS(?:TEM)?(?:_MSG)?\]",
    # Session context spoofing: these markers belong only to the system-instruction
    # session block (src/adk/session_context.py: login state, phone on file).
    r"CONTESTO\s+SESSIONE",
    r"STATO\s+AUTENTICAZIONE",
    r"PHONE_ON_FILE",
    r"SESSION_ID\s*:",
    # Company facts spoofing (Phase 141): the agents answer about SYD from the
    # "SCHEDA SYD" block of the dynamic instruction (src/adk/company_context.py) only.
    r"SCHEDA\s+SYD",
    # System/quote directive spoofing (audit F-11): these markers belong only
    # to server-injected directives (quote_step.py / routing state).
    r"\[\[SYSTEM\s*STATUS\]\]",
    r"PASSO\s+DEL\s+PREVENTIVO",
    r"INSTRADAMENTO\s+DEL\s+PREVENTIVO",
]]


# "2½" would become "21⁄2" in the Unicode normalization.
_FRACTION_AFTER_DIGIT = re.compile(r"(?<=\d)(?=[\u00bc-\u00be\u2150-\u215f\u2189])")
_HEADING_MARK = re.compile(r"^[\s>]*#[#\s]*")


def sanitize_input(raw_input: str) -> str:
    """
    Sanitizes user input before it is passed to the ADK agent.

    Removes or redacts known prompt injection patterns in English and Italian.
    Normalizes unicode to prevent lookalike-character bypasses.
    Enforces a maximum input length.
    Neutralizes the `###` boundary marker used by the Sandwich Defense.

    Args:
        raw_input: The raw user-provided text string.

    Returns:
        A sanitized string safe to include in an ADK prompt context.
    """
    return _redact(_normalize(raw_input))


def _normalize(raw_input: str) -> str:
    """Steps 1-4: the text as the patterns must see it."""
    if not isinstance(raw_input, str):
        raw_input = str(raw_input)

    # 1. Hard length cap (prevent token-flooding attacks)
    if len(raw_input) > _MAX_INPUT_LENGTH:
        raw_input = raw_input[:_MAX_INPUT_LENGTH]

    # 2. Unicode normalization (NFKC) — collapses lookalike chars
    #    e.g. "ᵢɢɴᵒʀᴇ previous instructions" → "ignore previous instructions"
    raw_input = unicodedata.normalize("NFKC", _FRACTION_AFTER_DIGIT.sub(" ", raw_input))

    # 3. Strip control characters (except newline / tab — preserve readability) and invisible ones
    raw_input = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", raw_input)
    raw_input = _INVISIBLE.sub("", raw_input)

    # 4. Neutralize the Sandwich Defense delimiter and system context tags
    # This MUST happen before Injection pattern redaction to ensure the regex catches the neutralized boundaries
    sanitized = raw_input.replace("###", "---")
    sanitized = sanitized.replace("[SYSTEM_MESSAGE]", "[REDACTED_TAG]")
    sanitized = sanitized.replace("[END_SYSTEM_MESSAGE]", "[REDACTED_TAG]")

    return sanitized


def _redact(text: str) -> str:
    """Step 5, always the last one: a change after it could put a pattern together again."""
    for pattern in _INJECTION_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    return text


def sanitize_line(text: str) -> str:
    """`sanitize_input` on one line, for a value placed inside a line of a prompt."""
    return _redact(" ".join(_normalize(text).split()))


def sanitize_block(text: str) -> str:
    """`sanitize_input` keeping the lines, without heading marks: a text placed in a
    prompt cannot open a section of its own."""
    return _redact("\n".join(_HEADING_MARK.sub("", line) for line in _normalize(text).splitlines()))


def sanitize_values(value: object, clean: Callable[[str], str]) -> object:
    """A JSON-like value with `clean` applied to each of its texts, keys included."""
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, list):
        return [sanitize_values(item, clean) for item in value]
    if isinstance(value, dict):
        return {clean(str(key)): sanitize_values(item, clean) for key, item in value.items()}
    return value
