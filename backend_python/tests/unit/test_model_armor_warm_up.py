"""What the startup says about the content check, without ever holding the startup."""
import logging
from unittest.mock import MagicMock, patch

import main
import pytest
from google.api_core.exceptions import Forbidden
from src.core.config import settings
from src.core.warmup import WarmupStep, run_step
from src.services.model_armor.model_armor_client import ModelArmorService


def _events(caplog: pytest.LogCaptureFixture, name: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if getattr(r, "event", "") == name]


async def test_warm_up_failure_logs_phase_warm_up_and_startup_goes_on(monkeypatch, caplog):
    client = MagicMock()
    client.sanitize_user_prompt.side_effect = Forbidden("x")
    with patch.object(ModelArmorService, "_create_client", return_value=client):
        service = ModelArmorService(project_id="p", location="europe-west1", template_id="t")
    monkeypatch.setattr(main, "get_model_armor_service", lambda: service)

    outcome = await run_step(WarmupStep("model_armor", main._warm_model_armor), timeout_s=5)

    assert outcome == "done"
    [record] = _events(caplog, "model_armor_scan_failed")
    assert record.phase == "warm_up" and record.error_class == "permission"
    assert service.warm_up().error_class == "permission"


def test_service_off_in_production_logs_model_armor_off(monkeypatch, caplog):
    monkeypatch.setattr(main, "get_model_armor_service", lambda: None)
    monkeypatch.setattr(settings, "ENV", "production")
    main._warm_model_armor()
    [record] = _events(caplog, "model_armor_off")
    assert record.phase == "warm_up"


def test_service_off_outside_production_is_silent(monkeypatch, caplog):
    monkeypatch.setattr(main, "get_model_armor_service", lambda: None)
    monkeypatch.setattr(settings, "ENV", "development")
    main._warm_model_armor()
    assert _events(caplog, "model_armor_off") == []
