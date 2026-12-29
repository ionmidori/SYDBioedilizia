"""
Unit tests for InsightEngine.

Skill: fastapi-enterprise-patterns — §Service Layer / Unit Testing
Rule #20: When creating a Service, create tests/unit/test_{service}.py

Verifies:
  - _build_price_book_prompt() generates a categorized, non-empty string
    with all known SKU codes present.
  - _build_assembly_prompt() lists the packages (measures, conditions, elements) without formulas
  - _build_system_prompt() is non-empty and contains key constraints
    (only SKUs from listino, chain-of-thought instructions, etc.)
  - analyze_project_for_quote() handles Gemini response_schema output correctly
    when mocked, and raises InsightEngineError on empty/failed responses.
  - completeness_score < 0.7 flow returns missing_info questions.
  - every analysis logs one `insight_engine_timing` line (duration, model, thinking, tokens).
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import get_args
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import src.services.insight_engine as insight_engine_module
from src.core import models
from src.core.models import ModelRole
from src.schemas.assembly_library import FORMULA_VARIABLES, MEASURE_LABELS, AssemblyLibrary
from src.schemas.intervention_spec import RequestIntent
from src.services import assembly_library, price_book
from src.services.insight_engine import (
    InsightAnalysis,
    InsightEngine,
    InsightEngineError,
    SKUItemSuggestion,
    _package_lines,
    get_insight_engine,
    response_schema_for,
)
from src.services.pricing_service import PricingService

# ─── Fixtures ─────────────────────────────────────────────────────────────────

@pytest.fixture
def engine() -> InsightEngine:
    """Return an InsightEngine instance with the real price book loaded."""
    return InsightEngine(model_name="gemini-3.1-flash-lite-preview")


# ─── _build_price_book_prompt ─────────────────────────────────────────────────

class TestBuildPriceBookPrompt:
    def test_prompt_is_non_empty(self, engine: InsightEngine) -> None:
        """Prompt must not be empty when the price book is populated."""
        prompt = engine._build_price_book_prompt()
        assert prompt.strip(), "Price book prompt is empty — check master_price_book.json"

    def test_prompt_contains_categories(self, engine: InsightEngine) -> None:
        """Prompt must include category headers (### <Category>) from the price book."""
        prompt = engine._build_price_book_prompt()
        assert "###" in prompt, "Expected category headers (###) in price book prompt"

    def test_all_skus_present_in_prompt(self, engine: InsightEngine) -> None:
        """Every SKU in the master price book must appear in the generated prompt."""
        price_book = PricingService.load_price_book()
        prompt = engine._build_price_book_prompt()
        missing = [item["sku"] for item in price_book if item["sku"] not in prompt]
        assert not missing, f"SKUs missing from prompt: {missing}"

    def test_prompt_contains_absolute_rule(self, engine: InsightEngine) -> None:
        """The critical hallucination-prevention warning must be in the prompt."""
        prompt = engine._build_price_book_prompt()
        assert "REGOLA ASSOLUTA" in prompt or "ESCLUSIVAMENTE" in prompt

    def test_empty_price_book_returns_error_string(self, engine: InsightEngine) -> None:
        """If price book is empty, returns a safe fallback string (not raises)."""
        with patch.object(PricingService, "load_price_book", return_value=[]):
            prompt = engine._build_price_book_prompt()
        assert "Listino non disponibile" in prompt or "No items" in prompt


# ─── _build_system_prompt ─────────────────────────────────────────────────────

class TestBuildSystemPrompt:
    _MOCK_PRICE = "## Mock Price Book\n- `DEM-001` | Test"
    _MOCK_ASSEMBLY = "## Libreria Assembly\n### 🔧 Test Assembly"

    def test_system_prompt_is_non_empty(self, engine: InsightEngine) -> None:
        prompt = engine._build_system_prompt(self._MOCK_PRICE, self._MOCK_ASSEMBLY)
        assert len(prompt) > 100

    def test_system_prompt_contains_price_book_section(self, engine: InsightEngine) -> None:
        prompt = engine._build_system_prompt(self._MOCK_PRICE, self._MOCK_ASSEMBLY)
        assert self._MOCK_PRICE in prompt

    def test_system_prompt_keeps_measures_net(self, engine: InsightEngine) -> None:
        """P0.3 (F-03): the library formulas add the scrap; a measure with +5% gets it twice."""
        prompt = engine._build_system_prompt(self._MOCK_PRICE, self._MOCK_ASSEMBLY)
        assert "mai nelle `measures`, che restano nette" in prompt
        assert "nette e senza scarto" in prompt

    def test_a_condition_the_client_asks_is_tied_to_their_words(self, engine: InsightEngine) -> None:
        """A change for the team that only takes lines out passes only when the analysis says
        which words of the client ask it (`client_requests.asked_out`)."""
        prompt = engine._build_system_prompt(self._MOCK_PRICE, self._MOCK_ASSEMBLY)
        phase = prompt.split("**FASE 3")[1].split("**FASE 4")[0]
        assert "va nel `covered_by` di quella richiesta" in phase
        assert "covered_by `if_sopra_esistente`" in phase

    def test_system_prompt_contains_instructions(self, engine: InsightEngine) -> None:
        prompt = engine._build_system_prompt(self._MOCK_PRICE, self._MOCK_ASSEMBLY)
        assert "Geometra" in prompt or "Quantity Surveyor" in prompt

    def test_system_prompt_contains_wbs_protocol(self, engine: InsightEngine) -> None:
        """WBS Chain-of-Thought reasoning block must appear in the system prompt."""
        prompt = engine._build_system_prompt(self._MOCK_PRICE, self._MOCK_ASSEMBLY)
        assert "FASE 1" in prompt or "Chain-of-Thought" in prompt or "Protocollo" in prompt

    def test_the_client_s_latest_measure_beats_the_room_brief(self, engine: InsightEngine) -> None:
        """A correction in chat ("il bagno è 8 mq") is newer than the brief (5 mq):
        the model gives 8, and the backend turns a confirmed value into a proposal."""
        prompt = engine._build_system_prompt(self._MOCK_PRICE, self._MOCK_ASSEMBLY)
        phase = prompt.split("**FASE 2")[1].split("**FASE 3")[0]
        assert "vale l'ultimo valore detto dal cliente" in phase

    def test_the_prompt_explains_the_client_requests(self, engine: InsightEngine) -> None:
        prompt = engine._build_system_prompt(self._MOCK_PRICE, self._MOCK_ASSEMBLY)
        phase = prompt.split("**FASE 3")[1].split("**FASE 4")[0]
        assert "`client_requests`" in phase
        assert all(f"`{name}`" in phase for name in (*get_args(RequestIntent), "element", "words", "covered_by"))
        # A record: the works are chosen as before.
        assert "L'elenco registra e basta" in phase
        # An example without them teaches to leave them out.
        examples = prompt.split("**Esempio ")[1:]
        assert len(examples) == 2 and all("- client_requests: " in example for example in examples)

    def test_system_prompt_excludes_furniture(self, engine: InsightEngine) -> None:
        """System prompt must explicitly exclude furniture from scope."""
        prompt = engine._build_system_prompt(self._MOCK_PRICE, self._MOCK_ASSEMBLY)
        assert "arredamento" in prompt.lower() or "arredi" in prompt.lower()


# ─── _build_assembly_prompt (renovation packages) ─────────────────────────────

_SKU_CODE = re.compile(r"\b[A-Z]{2,5}(?:-[A-Z]{2,8})?-\d{3}\b")


class TestAssemblyPrompt:
    def test_every_code_in_the_system_prompt_is_in_the_price_book(self, engine: InsightEngine) -> None:
        """The packages and the few-shot example only name codes the price book has
        (a stale code is dropped by validate_sku_suggestions and the line is lost)."""
        prompt = engine._build_system_prompt("", engine._build_assembly_prompt())
        known = {item["sku"] for item in price_book.seed_items()}
        assert sorted(set(_SKU_CODE.findall(prompt)) - known) == []

    def test_assembly_prompt_lists_every_assembly_and_manual_items(self, engine: InsightEngine) -> None:
        library = assembly_library.load_library()
        assert library is not None
        prompt = engine._build_assembly_prompt()
        for assembly in library.assemblies:
            assert assembly.id in prompt
        assert "Posa della rubinetteria" in prompt

    def test_assembly_prompt_has_measures_conditions_elements_and_no_formulas(self, engine: InsightEngine) -> None:
        """The backend computes the quantities: the model gets what to give, never a formula."""
        library = assembly_library.load_library()
        assert library is not None
        prompt = engine._build_assembly_prompt()
        formulas = {item.qty_formula for a in library.assemblies for ph in a.phases for item in ph.skus}
        formulas |= {r.requires_qty_formula for r in library.dependency_rules if r.requires_qty_formula}
        assert sorted(f for f in formulas if any(op in f for op in "*/+-") and f in prompt) == []
        bath = prompt.split("(`ASM-BAGNO-FULL`)", 1)[1].split("###", 1)[0]
        assert f"`mq` = {MEASURE_LABELS['mq']}" in bath
        assert "`sanitari` (Sanitari)" in bath
        assert "`if_cottura_gas`" in prompt
        doors = prompt.split("(`ASM-PORTE-INTERNE`)", 1)[1].split("###", 1)[0]
        assert "il backend usa `if_battente`" in doors, "the default alternative is explained"
        windows = prompt.split("(`ASM-INFISSI`)", 1)[1].split("###", 1)[0]
        assert "`if_pvc`" in windows and "`if_alluminio`" in windows, "conditions of works by hand"

    def test_the_colour_condition_is_offered_to_the_model(self, engine: InsightEngine) -> None:
        prompt = engine._build_assembly_prompt()
        windows = prompt.split("(`ASM-INFISSI`)", 1)[1].split("###", 1)[0]
        assert "`if_colore_non_standard`" in windows and "marrone" in windows
        assert "`if_legno`" in windows
        assert "if_infissi" not in prompt, "the code sets them"
        assert "n_finestre" not in prompt and "mq_finestre" not in prompt, "the code computes them"

    def test_the_prompt_asks_only_what_the_client_said_about_windows(self, engine: InsightEngine) -> None:
        prompt = engine._build_system_prompt("", "")
        assert "in `windows` solo ciò che il cliente ha detto, apertura compresa; mai mq" in prompt

    def test_the_prompt_asks_no_waste(self, engine: InsightEngine) -> None:
        """The prices include the waste, and the walls are gross (L4, §000.3)."""
        prompt = engine._build_system_prompt("", "")
        assert "+5%" not in prompt
        assert "aperture" not in prompt

    def test_the_prompt_explains_the_new_choices_and_the_debris(self, engine: InsightEngine) -> None:
        prompt = engine._build_system_prompt("", "")
        for condition in (
            "if_sopra_esistente", "if_vasca_nuova", "if_rimozione_vasca", "if_induzione", "if_cucina_da_rimontare",
            "if_solo_pittura", "if_rasatura_zl", "if_cambio_caldaia", "if_interno",
        ):
            assert f"`{condition}`" in prompt
        assert "`SMAL-003`" in prompt

    def test_every_package_and_element_named_in_the_system_prompt_exists(self, engine: InsightEngine) -> None:
        """Rules and few-shot name packages and elements: a stale name would teach a value the schema rejects."""
        library = assembly_library.load_library()
        assert library is not None
        prompt = engine._build_system_prompt("", "")
        named = set(re.findall(r"`(ASM-[A-Z-]+)`", prompt))
        assert named and named <= {a.id for a in library.assemblies}
        assert "`sanitari` → `keep`" in prompt
        assert set(re.findall(r"`(if_[a-z_]+)`", prompt)) <= set(library.conditions())

    def test_plaster_is_never_mapped_to_the_structural_opening(self, engine: InsightEngine) -> None:
        """MUR-003 is the load-bearing opening (850 EUR cad), MUR-004 the plaster."""
        prompt = engine._build_system_prompt("", engine._build_assembly_prompt())
        wrong = [line for line in prompt.splitlines() if "MUR-003" in line and "intonaco" in line.lower()]
        assert wrong == []

    def test_unmappable_work_goes_to_unmapped_work_requests(self, engine: InsightEngine) -> None:
        """Phase 140: a client request with no code is kept for the technician, never dropped."""
        prompt = engine._build_system_prompt("", "")
        rule = prompt.split("1. **Solo codici del listino", 1)[1].split("2. **", 1)[0]
        assert "unmapped_work_requests" in rule
        assert "ometti" not in rule

    def test_prompt_says_a_full_package_already_covers_the_room(self, engine: InsightEngine) -> None:
        """Two packages with the same line double it after room aggregation."""
        prompt = engine._build_system_prompt("", "")
        rule = prompt.split("2. **Niente voci contate due volte", 1)[1].split("3. **", 1)[0]
        assert "`ASM-PAVIMENTO`" in rule and "Voci comprese" in rule

    def test_furniture_rule_bathroom_cabinet_and_case_by_case(self, engine: InsightEngine) -> None:
        """User decision (10 Nov 2026): the bathroom cabinet is quoted; furniture elsewhere,
        when the client asks for it, goes to the technician as "da valutare"."""
        prompt = engine._build_system_prompt("", "")
        exceptions = prompt.split("ECCEZIONI SULL'ARREDO:", 1)[1].split("REGOLA CRITICA", 1)[0]
        assert "`BAG-MOB-001`" in exceptions and "`suggestions`" in exceptions
        assert "`unmapped_work_requests`" in exceptions and "(da valutare)" in exceptions
        assert "rimuovi senza eccezioni" not in prompt

    def test_measure_labels_cover_every_formula_variable(self) -> None:
        assert set(MEASURE_LABELS) == FORMULA_VARIABLES

    def test_assembly_prompt_is_empty_when_library_is_unreadable(
        self, engine: InsightEngine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(insight_engine_module, "load_library", lambda: None)
        assert engine._build_assembly_prompt() == ""


# ─── analyze_project_for_quote ────────────────────────────────────────────────

class TestAnalyzeProjectForQuote:
    """Tests for the Gemini call + structured output parsing.

    Mocks the Gemini client to avoid real API calls in CI.
    """

    def _make_mock_response(self, analysis: InsightAnalysis) -> MagicMock:
        """Creates a mock Gemini response containing the analysis as JSON."""
        mock_resp = MagicMock()
        mock_resp.text = analysis.model_dump_json()
        return mock_resp

    @pytest.mark.asyncio
    async def test_returns_insight_analysis_on_success(self, engine: InsightEngine) -> None:
        """Should return a valid InsightAnalysis when Gemini responds correctly."""
        expected = InsightAnalysis(
            suggestions=[
                SKUItemSuggestion(
                    sku="DEM-001",
                    qty=15.0,
                    ai_reasoning="Rimozione pavimentazione vecchia.",
                    phase="Demolizioni",
                )
            ],
            summary="Ristrutturazione bagno 7mq con demolizioni e nuova pavimentazione.",
            completeness_score=0.9,
            missing_info=[],
        )

        with patch.object(
            engine.client.aio.models, "generate_content", new_callable=AsyncMock
        ) as mock_generate:
            mock_generate.return_value = self._make_mock_response(expected)

            result = await engine.analyze_project_for_quote(
                chat_history=[
                    {"role": "user", "content": "Voglio ristrutturare il bagno, è di circa 7mq"},
                ]
            )

        assert isinstance(result, InsightAnalysis)
        assert len(result.suggestions) == 1
        assert result.suggestions[0].sku == "DEM-001"
        assert result.suggestions[0].qty == 15.0

    @pytest.mark.asyncio
    async def test_raises_insight_engine_error_on_empty_response(
        self, engine: InsightEngine
    ) -> None:
        """An empty Gemini response must raise InsightEngineError (not generic Exception)."""
        mock_resp = MagicMock()
        mock_resp.text = ""

        with patch.object(
            engine.client.aio.models, "generate_content", new_callable=AsyncMock
        ) as mock_generate:
            mock_generate.return_value = mock_resp

            with pytest.raises(InsightEngineError, match="empty response"):
                await engine.analyze_project_for_quote(
                    chat_history=[{"role": "user", "content": "test"}]
                )

    @pytest.mark.asyncio
    async def test_raises_insight_engine_error_on_gemini_failure(
        self, engine: InsightEngine
    ) -> None:
        """A Gemini SDK exception must be wrapped in InsightEngineError."""
        with patch.object(
            engine.client.aio.models, "generate_content", new_callable=AsyncMock,
            side_effect=RuntimeError("Quota exceeded")
        ):
            with pytest.raises(InsightEngineError, match="Project analysis failed"):
                await engine.analyze_project_for_quote(
                    chat_history=[{"role": "user", "content": "test"}]
                )

    def _storage(self, data: bytes = b"jpeg-bytes", content_type: str = "image/jpeg") -> MagicMock:
        blob = MagicMock(size=len(data), content_type=content_type)
        blob.download_as_bytes.return_value = data
        storage = MagicMock()
        storage.bucket.return_value.get_blob.return_value = blob
        return storage

    async def _analyze(self, engine: InsightEngine, storage: MagicMock, media_urls: list[str]) -> list:
        """Run the analysis with the given Storage double; return the parts sent to Gemini."""
        from src.utils import download

        expected = InsightAnalysis(suggestions=[], summary="ok", completeness_score=0.5, missing_info=[])
        with patch.object(download, "storage", storage),              patch.object(download.settings, "FIREBASE_STORAGE_BUCKET", self.BUCKET),              patch.object(engine.client.aio.models, "generate_content", new_callable=AsyncMock) as mock_generate:
            mock_generate.return_value = self._make_mock_response(expected)
            result = await engine.analyze_project_for_quote(
                chat_history=[{"role": "user", "content": "Hai visto le foto?"}],
                media_urls=media_urls,
                session_id="s1",
            )
        assert isinstance(result, InsightAnalysis)
        return mock_generate.await_args.kwargs["contents"][0].parts

    BUCKET = "test-bucket.firebasestorage.app"

    @pytest.mark.asyncio
    async def test_media_ssrf_protection(self, engine: InsightEngine) -> None:
        """External hosts and other sessions' files are never read; the analysis goes on."""
        storage = self._storage()
        parts = await self._analyze(engine, storage, [
            "https://evil.example.com/fake-image.jpg",
            f"https://storage.googleapis.com/{self.BUCKET}/user-uploads/s2/img.jpg",
        ])
        storage.bucket.assert_not_called()
        notes = [p.text for p in parts if p.text and p.text.startswith("[Allegato")]
        assert notes == ["[Allegato 1 non accessibile]", "[Allegato 2 non accessibile]"]
        assert not any("evil" in (p.text or "") for p in parts)

    @pytest.mark.asyncio
    async def test_session_photo_is_read_by_path(self, engine: InsightEngine) -> None:
        """Phase 138: the photo is read by its Storage path, even with an expired signed URL."""
        storage = self._storage()
        parts = await self._analyze(engine, storage, [
            f"https://storage.googleapis.com/{self.BUCKET}/user-uploads/s1/img.jpg?X-Goog-Expires=3600",
        ])
        storage.bucket.return_value.get_blob.assert_called_once_with("user-uploads/s1/img.jpg")
        inline = [p.inline_data for p in parts if p.inline_data]
        assert len(inline) == 1 and inline[0].mime_type == "image/jpeg"

    @pytest.mark.asyncio
    async def test_oversized_media_is_skipped(self, engine: InsightEngine) -> None:
        """A long video is not sent inline (one request carries every attachment)."""
        from src.services import insight_engine as ie_mod

        storage = self._storage()
        storage.bucket.return_value.get_blob.return_value.size = ie_mod._INLINE_MEDIA_MAX_BYTES + 1
        parts = await self._analyze(engine, storage, [f"gs://{self.BUCKET}/user-uploads/s1/clip.mp4"])
        storage.bucket.return_value.get_blob.return_value.download_as_bytes.assert_not_called()
        assert not any(p.inline_data for p in parts)

    @pytest.mark.asyncio
    async def test_empty_chat_history_does_not_crash(self, engine: InsightEngine) -> None:
        """Engine must handle empty chat history without crashing (returns empty analysis)."""
        expected = InsightAnalysis(
            suggestions=[],
            summary="Nessuna lavorazione identificata.",
            completeness_score=0.0,
            missing_info=["Puoi descrivere il progetto?"],
        )

        with patch.object(
            engine.client.aio.models, "generate_content", new_callable=AsyncMock
        ) as mock_generate:
            mock_generate.return_value = self._make_mock_response(expected)

            result = await engine.analyze_project_for_quote(chat_history=[])

        assert isinstance(result, InsightAnalysis)
        assert result.suggestions == []

    @pytest.mark.asyncio
    async def test_gemini_gets_the_schema_with_the_allowed_values(self, engine: InsightEngine) -> None:
        expected = InsightAnalysis(summary="ok")
        with patch.object(engine.client.aio.models, "generate_content", new_callable=AsyncMock) as mock_generate:
            mock_generate.return_value = self._make_mock_response(expected)
            await engine.analyze_project_for_quote(chat_history=[{"role": "user", "content": "bagno"}])
        skus = [str(item["sku"]) for item in PricingService.load_price_book()]
        sent = mock_generate.await_args.kwargs["config"].response_schema
        assert sent is response_schema_for(assembly_library.load_library(), skus)

    @pytest.mark.asyncio
    async def test_gemini_gets_the_schema_of_the_room_type(self, engine: InsightEngine) -> None:
        """P0.3 (F-05): a kitchen's analysis is offered no bathroom item or package."""
        expected = InsightAnalysis(summary="ok")
        with patch.object(engine.client.aio.models, "generate_content", new_callable=AsyncMock) as mock_generate:
            mock_generate.return_value = self._make_mock_response(expected)
            await engine.analyze_project_for_quote(
                chat_history=[{"role": "user", "content": "cucina"}], room_type="cucina"
            )
        skus = [str(item["sku"]) for item in PricingService.load_price_book()]
        sent = mock_generate.await_args.kwargs["config"].response_schema
        assert sent is response_schema_for(assembly_library.load_library(), skus, room_type="cucina")

    @pytest.mark.asyncio
    async def test_value_outside_the_lists_is_parsed_not_rejected(self, engine: InsightEngine) -> None:
        """One unknown package or SKU must not lose the whole analysis: expand() and
        validate_sku_suggestions report it downstream."""
        body = (
            '{"summary": "ok", "packages": [{"assembly_id": "ASM-INVENTATO", "conditions": ["if_boh"]}],'
            ' "element_choices": [{"element": "lavandino", "action": "keep"}],'
            ' "suggestions": [{"sku": "NON-ESISTE-1", "qty": 1, "ai_reasoning": "x"}]}'
        )
        with patch.object(engine.client.aio.models, "generate_content", new_callable=AsyncMock) as mock_generate:
            mock_generate.return_value = MagicMock(text=body)
            result = await engine.analyze_project_for_quote(chat_history=[{"role": "user", "content": "x"}])
        assert type(result) is InsightAnalysis
        assert result.packages[0].assembly_id == "ASM-INVENTATO"
        assert result.suggestions[0].sku == "NON-ESISTE-1"

    @pytest.mark.asyncio
    async def test_markdown_fenced_json_is_unwrapped(self, engine: InsightEngine) -> None:
        """A response wrapped in a ```json fence must still parse."""
        body = '{"suggestions": [{"sku": "DEM-001", "qty": 5.0, "ai_reasoning": "test"}], "summary": "ok"}'
        mock_resp = MagicMock()
        mock_resp.text = f"```json\n{body}\n```"

        with patch.object(
            engine.client.aio.models, "generate_content", new_callable=AsyncMock
        ) as mock_generate:
            mock_generate.return_value = mock_resp
            result = await engine.analyze_project_for_quote(
                chat_history=[{"role": "user", "content": "test"}]
            )

        assert result.summary == "ok"
        assert result.suggestions[0].sku == "DEM-001"


# ─── analyze_project_for_quote: timing log ────────────────────────────────────

_TIMING_EVENT = "insight_engine_timing"


def _timing_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if getattr(r, "event", None) == _TIMING_EVENT]


def _response(text: str, *, prompt: object = 1200, thoughts: object = 300, output: object = 450) -> MagicMock:
    resp = MagicMock()
    resp.text = text
    resp.usage_metadata = MagicMock(
        prompt_token_count=prompt, thoughts_token_count=thoughts, candidates_token_count=output
    )
    return resp


class TestAnalysisTimingLog:
    """One structured line per analysis: how long the model call took, with which
    model and thinking, so the PR D decision reads median and p95 from the logs."""

    BODY = '{"suggestions": [], "summary": "ok"}'

    @pytest.mark.asyncio
    async def test_success_logs_duration_model_thinking_tokens_and_trace(
        self, engine: InsightEngine, caplog: pytest.LogCaptureFixture
    ) -> None:
        clock = MagicMock()
        clock.perf_counter.side_effect = [10.0, 12.5]
        with (
            patch.object(engine.client.aio.models, "generate_content", new_callable=AsyncMock) as mock_generate,
            patch.object(insight_engine_module, "time", clock),
            patch.object(insight_engine_module, "current_trace_id", return_value="a" * 32),
            patch.object(models.settings, "THINKING_LEVEL_INSIGHT", "low"),
            caplog.at_level(logging.INFO, logger=insight_engine_module.__name__),
        ):
            mock_generate.return_value = _response(self.BODY)
            await engine.analyze_project_for_quote([{"role": "user", "content": "bagno 6 mq"}])

        [record] = _timing_records(caplog)
        assert record.getMessage() == "[InsightEngine] Analysis complete."
        assert record.outcome == "ok"
        assert record.duration_ms == 2500.0
        assert record.model == "gemini-3.1-flash-lite-preview"
        assert record.thinking == "low"
        assert record.n_media == 0
        assert record.trace_id == "a" * 32
        assert (record.prompt_tokens, record.thoughts_tokens, record.output_tokens) == (1200, 300, 450)

    @pytest.mark.asyncio
    async def test_without_a_thinking_level_the_fixed_budget_is_logged(
        self, engine: InsightEngine, caplog: pytest.LogCaptureFixture
    ) -> None:
        with (
            patch.object(engine.client.aio.models, "generate_content", new_callable=AsyncMock) as mock_generate,
            patch.object(models.settings, "THINKING_LEVEL_INSIGHT", None),
            caplog.at_level(logging.INFO, logger=insight_engine_module.__name__),
        ):
            mock_generate.return_value = _response(self.BODY)
            await engine.analyze_project_for_quote([{"role": "user", "content": "test"}])

        [record] = _timing_records(caplog)
        assert record.thinking == "budget:2048"

    @pytest.mark.asyncio
    async def test_missing_usage_counts_are_logged_as_none(
        self, engine: InsightEngine, caplog: pytest.LogCaptureFixture
    ) -> None:
        with (
            patch.object(engine.client.aio.models, "generate_content", new_callable=AsyncMock) as mock_generate,
            caplog.at_level(logging.INFO, logger=insight_engine_module.__name__),
        ):
            mock_generate.return_value = _response(self.BODY, prompt=None, thoughts=MagicMock(), output=None)
            await engine.analyze_project_for_quote([{"role": "user", "content": "test"}])

        [record] = _timing_records(caplog)
        assert (record.prompt_tokens, record.thoughts_tokens, record.output_tokens) == (None, None, None)

    @pytest.mark.asyncio
    async def test_failure_logs_duration_and_error_type(
        self, engine: InsightEngine, caplog: pytest.LogCaptureFixture
    ) -> None:
        clock = MagicMock()
        clock.perf_counter.side_effect = [3.0, 23.0]
        with (
            patch.object(
                engine.client.aio.models, "generate_content", new_callable=AsyncMock,
                side_effect=TimeoutError("deadline"),
            ),
            patch.object(insight_engine_module, "time", clock),
            caplog.at_level(logging.INFO, logger=insight_engine_module.__name__),
        ):
            with pytest.raises(InsightEngineError):
                await engine.analyze_project_for_quote([{"role": "user", "content": "test"}])

        [record] = _timing_records(caplog)
        assert record.outcome == "error"
        assert record.error_type == "TimeoutError"
        assert record.duration_ms == 20000.0
        assert record.levelno == logging.ERROR

    @pytest.mark.asyncio
    async def test_empty_response_logs_its_own_outcome(
        self, engine: InsightEngine, caplog: pytest.LogCaptureFixture
    ) -> None:
        with (
            patch.object(engine.client.aio.models, "generate_content", new_callable=AsyncMock) as mock_generate,
            caplog.at_level(logging.INFO, logger=insight_engine_module.__name__),
        ):
            mock_generate.return_value = _response("")
            with pytest.raises(InsightEngineError):
                await engine.analyze_project_for_quote([{"role": "user", "content": "test"}])

        [record] = _timing_records(caplog)
        assert record.outcome == "empty"
        assert record.duration_ms >= 0

    @pytest.mark.asyncio
    async def test_unparsable_json_logs_error_with_the_call_duration_and_tokens(
        self, engine: InsightEngine, caplog: pytest.LogCaptureFixture
    ) -> None:
        clock = MagicMock()
        clock.perf_counter.side_effect = [1.0, 4.0]
        with (
            patch.object(engine.client.aio.models, "generate_content", new_callable=AsyncMock) as mock_generate,
            patch.object(insight_engine_module, "time", clock),
            caplog.at_level(logging.INFO, logger=insight_engine_module.__name__),
        ):
            mock_generate.return_value = _response("{not json")
            with pytest.raises(InsightEngineError):
                await engine.analyze_project_for_quote([{"role": "user", "content": "test"}])

        [record] = _timing_records(caplog)
        assert record.outcome == "error"
        assert record.error_type == "ValidationError"
        assert record.duration_ms == 3000.0
        assert record.prompt_tokens == 1200

    @pytest.mark.parametrize("answer", [
        # No `summary`, a line without its quantity, an answer cut in the middle.
        '{"client_requests": [{"intent": "do_not_touch", "words": "non spostare gli scarichi"}]}',
        '{"summary": "s", "suggestions": [{"sku": "PIT-001", "ai_reasoning": "non spostare gli scarichi"}]}',
        '{"summary": "s", "client_requests": [{"words": "non spostare gli scarichi',
    ])
    async def test_an_unreadable_answer_never_logs_the_client_words(
        self, engine: InsightEngine, caplog: pytest.LogCaptureFixture, answer: str
    ) -> None:
        with (
            patch.object(engine.client.aio.models, "generate_content", new_callable=AsyncMock) as mock_generate,
            caplog.at_level(logging.DEBUG),
        ):
            mock_generate.return_value = _response(answer)
            with pytest.raises(InsightEngineError) as raised:
                await engine.analyze_project_for_quote([{"role": "user", "content": "test"}])

        logged = "".join(f"{vars(r)}{r.exc_info and r.exc_info[1]}" for r in caplog.records)
        assert "ValidationError" in logged
        for text in (logged, str(raised.value)):
            assert "scarichi" not in text.lower()

    @pytest.mark.asyncio
    async def test_only_attached_media_are_counted(
        self, engine: InsightEngine, caplog: pytest.LogCaptureFixture
    ) -> None:
        download = AsyncMock(side_effect=[(b"jpeg", "image/jpeg"), RuntimeError("gone")])
        with (
            patch.object(engine.client.aio.models, "generate_content", new_callable=AsyncMock) as mock_generate,
            patch.object(insight_engine_module, "download_session_media", download),
            caplog.at_level(logging.INFO, logger=insight_engine_module.__name__),
        ):
            mock_generate.return_value = _response(self.BODY)
            await engine.analyze_project_for_quote(
                [{"role": "user", "content": "test"}], ["a.jpg", "b.jpg"], session_id="s1"
            )

        [record] = _timing_records(caplog)
        assert record.n_media == 1
        assert "a.jpg" not in caplog.text and "b.jpg" not in caplog.text


# ─── Construction & singleton ─────────────────────────────────────────────────

class TestConstruction:
    def test_model_resolved_from_registry_by_role(self) -> None:
        with patch("src.services.insight_engine.get_genai_client"), \
             patch("src.services.insight_engine.get_model_id", return_value="model-from-registry") as model_id:
            engine = InsightEngine()

        assert engine.model_name == "model-from-registry"
        model_id.assert_called_once_with(ModelRole.INSIGHT)

    def test_explicit_model_name_wins(self) -> None:
        with patch("src.services.insight_engine.get_genai_client"), \
             patch("src.services.insight_engine.get_model_id") as model_id:
            engine = InsightEngine(model_name="custom-model")

        assert engine.model_name == "custom-model"
        model_id.assert_not_called()

    def test_get_insight_engine_is_a_singleton(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(insight_engine_module, "_insight_engine", None)
        with patch("src.services.insight_engine.get_genai_client"):
            first = get_insight_engine()
            second = get_insight_engine()

        assert first is second
        assert isinstance(first, InsightEngine)


def test_a_broken_request_never_loses_the_analysis():
    analysis = InsightAnalysis.model_validate({
        "summary": "Bagno", "packages": [{"assembly_id": "ASM-BAGNO-FULL"}],
        "client_requests": [
            {"intent": "forse", "element": "scarichi", "words": "gli scarichi"},
            {"intent": "keep", "element": "caminetto", "words": "tenere il camino"},
        ],
    })
    assert analysis.packages[0].assembly_id == "ASM-BAGNO-FULL"
    assert [(r.intent, r.element) for r in analysis.client_requests] == [("keep", "altro")]
    assert InsightAnalysis.model_validate({"summary": "Bagno", "client_requests": None}).client_requests == []


def test_the_model_writes_no_price_range():
    """Phase 140 step 3: the range is computed by code from the measure sources
    (`price_range.estimate`); the model's guess was never read."""
    fields = InsightAnalysis.model_fields
    assert "price_range_low" not in fields
    assert "price_range_high" not in fields


class TestCallTimeout:
    """30 Nov 2026: two analyses waited 78-80 s on Vertex `global` (usually 2-10 s).
    Each attempt is bounded and a timed-out call is tried again; the last timeout
    fails the analysis (the quote tool then asks the client to retry)."""

    BODY = '{"suggestions": [], "summary": "ok"}'

    @staticmethod
    def _slow_then(response: MagicMock, slow_calls: int):
        calls = {"n": 0}

        async def generate(**_: object) -> MagicMock:
            calls["n"] += 1
            if calls["n"] <= slow_calls:
                await asyncio.sleep(1)  # longer than the test timeout
            return response

        return generate, calls

    @pytest.mark.asyncio
    async def test_a_timed_out_call_is_tried_again(
        self, engine: InsightEngine, caplog: pytest.LogCaptureFixture
    ) -> None:
        generate, calls = self._slow_then(_response(self.BODY), slow_calls=1)
        with (
            patch.object(engine.client.aio.models, "generate_content", side_effect=generate),
            patch.object(insight_engine_module.settings, "INSIGHT_TIMEOUT_SECONDS", 0.05),
            patch.object(insight_engine_module.settings, "INSIGHT_RETRY_ATTEMPTS", 2),
            caplog.at_level(logging.INFO, logger=insight_engine_module.__name__),
        ):
            result = await engine.analyze_project_for_quote([{"role": "user", "content": "bagno 6 mq"}])

        assert result.summary == "ok" and calls["n"] == 2
        [record] = _timing_records(caplog)
        assert record.outcome == "ok" and record.attempts == 2

    @pytest.mark.asyncio
    async def test_the_last_timeout_fails_the_analysis(self, engine: InsightEngine) -> None:
        generate, calls = self._slow_then(_response(self.BODY), slow_calls=2)
        with (
            patch.object(engine.client.aio.models, "generate_content", side_effect=generate),
            patch.object(insight_engine_module.settings, "INSIGHT_TIMEOUT_SECONDS", 0.05),
            patch.object(insight_engine_module.settings, "INSIGHT_RETRY_ATTEMPTS", 2),
            pytest.raises(InsightEngineError, match="timed out 2 times"),
        ):
            await engine.analyze_project_for_quote([{"role": "user", "content": "bagno 6 mq"}])
        assert calls["n"] == 2


def test_the_model_reads_every_condition(engine: InsightEngine, monkeypatch: pytest.MonkeyPatch) -> None:
    """A condition the prompt does not show is one the model cannot choose (L4, A2)."""
    line = {"sku": "PIT-001", "unit": "mq", "qty_formula": "mq", "note": "pittura", "unless": ["if_solo_riga"]}
    library = AssemblyLibrary.model_validate({
        "version": "t", "description": "t", "dependency_rules": [],
        "assemblies": [{
            "id": "ASM-T", "name": "Prova", "description": "t", "triggers": ["t"], "questions_required": [],
            "phases": [{"phase": "Lavori", "skus": [line]}],
            "manual_items": [
                {"work": "Vasca", "note": "t", "conditional": "if_solo_lavoro"},
                {"work": "Infissi", "note": "t", "unless": ["if_solo_escluso"]},
            ],
        }],
    })
    monkeypatch.setattr(insight_engine_module, "load_library", lambda: library)

    assert library.conditions() == ["if_solo_escluso", "if_solo_lavoro", "if_solo_riga"]
    prompt = engine._build_assembly_prompt()
    assert [name for name in library.conditions() if f"`{name}`" not in prompt] == []


def test_a_conditional_work_by_hand_is_not_announced_as_always_added() -> None:
    assembly = AssemblyLibrary.model_validate({
        "version": "t", "description": "t", "dependency_rules": [],
        "assemblies": [{
            "id": "ASM-T", "name": "Prova", "description": "t", "triggers": ["t"], "questions_required": [],
            "phases": [],
            "manual_items": [
                {"work": "Allacci", "note": "t"},
                {"work": "Posa di vasca", "note": "t", "conditional": "if_vasca_nuova"},
            ],
        }],
    }).assemblies[0]

    lines = _package_lines(assembly)

    assert "- Il backend aggiunge da quotare a mano: Allacci" in lines
    assert any("`if_vasca_nuova` (Posa di vasca)" in line for line in lines)


def test_the_card_choices_stay_out_of_the_prompt(engine: InsightEngine, monkeypatch: pytest.MonkeyPatch) -> None:
    """The choices are for the card (L5, PR 5): the model reads the same packages with or without."""
    library = insight_engine_module.load_library()
    assert library is not None
    assert any(assembly.choices for assembly in library.assemblies)
    with_choices = engine._build_assembly_prompt()
    bare = library.model_copy(
        update={"assemblies": [a.model_copy(update={"choices": []}) for a in library.assemblies]}
    )
    monkeypatch.setattr(insight_engine_module, "load_library", lambda: bare)

    assert engine._build_assembly_prompt() == with_choices


@pytest.mark.parametrize("floor", [99, -3, "quarto"])
def test_a_floor_out_of_range_does_not_lose_the_analysis(floor: object) -> None:
    analysis = InsightAnalysis.model_validate({
        "summary": "ok", "packages": [{"assembly_id": "ASM-BAGNO-FULL"}],
        "floor_number": floor, "second_floor": floor, "has_elevator": "forse",
    })

    assert (analysis.floor_number, analysis.second_floor, analysis.has_elevator) == (None, None, None)
    assert [p.assembly_id for p in analysis.packages] == ["ASM-BAGNO-FULL"]
