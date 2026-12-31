"""`deploy/observability/`: metrics match the events in the code, and `apply.sh` is safe to run again.

The script runs for real but can never reach Google Cloud: a fake `gcloud` that records its
calls is the only one on a PATH reduced to the system tools, the project does not exist and
the gcloud configuration folder is empty (no credentials).
"""
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import get_args

import pytest
import yaml
from src.middleware.app_check import AppCheckEvent
from src.services.model_armor.armor_events import ArmorErrorClass, ArmorEvent

DIR = Path(__file__).resolve().parents[2] / "deploy" / "observability"
APPLY = DIR / "apply.sh"
EXCLUDE = "export MSYS2_ARG_CONV_EXCL='--path='"
UPTIME_CREATE = "monitoring uptime create"

ALERTS = {p.name: p.read_text(encoding="utf-8") for p in sorted(DIR.glob("alert-*.yaml"))}
METRICS = {p.stem: p.read_text(encoding="utf-8") for p in sorted(DIR.glob("*.yaml")) if p.name not in ALERTS}
NATIVE = {"alert-service-checks-off.yaml", "alert-service-checks-refusing.yaml"}
CHANNEL = "projects/p/notificationChannels/1"


def _display_name(text: str) -> str:
    return yaml.safe_load(text)["displayName"]


COMMON = [_display_name(text) for name, text in ALERTS.items() if name not in NATIVE]


# ── Files ────────────────────────────────────────────────────────────────────


def test_the_script_exists():
    assert APPLY.is_file(), f"{APPLY} not found: the guard would pass on nothing"


def test_path_argument_is_excluded_from_msys_conversion_before_the_uptime_check_is_created():
    """MSYS rewrites an argument that starts with `/` into a Windows path: `--path=/health`
    became `/C:/Program Files/Git/health`, the uptime check got a 403 from every region and
    the "Uptime /health" alert fired for nothing."""
    script = APPLY.read_text(encoding="utf-8")
    assert UPTIME_CREATE in script
    assert EXCLUDE in script, "Git Bash would turn --path=/health into a Windows path"
    assert script.index(EXCLUDE) < script.index(UPTIME_CREATE)


def _metric_events() -> set[str]:
    return {event for text in METRICS.values() for event in re.findall(r'jsonPayload\.event="(\w+)"', text)}


def test_every_event_in_code_has_a_metric_filter():
    assert {*get_args(ArmorEvent), *get_args(AppCheckEvent)} <= _metric_events()


def test_every_metric_filter_has_an_event_in_code():
    source = "\n".join(p.read_text(encoding="utf-8") for p in (DIR.parents[1] / "src").rglob("*.py"))
    assert [event for event in _metric_events() if f'"{event}"' not in source] == []


def test_metric_labels_are_in_the_closed_set():
    allowed = {"phase", "error_class", "reason", "tier", "cold_start"}
    for name, text in METRICS.items():
        metric = yaml.safe_load(text)
        labels = {label["key"] for label in metric["metricDescriptor"].get("labels", [])}
        assert labels <= allowed, name
        assert labels == set(metric.get("labelExtractors", {})), name
        assert metric["name"] == name


def test_every_file_is_applied_and_every_alert_reads_a_metric_of_the_repo():
    script = APPLY.read_text(encoding="utf-8")
    assert [name for name in [*METRICS, *ALERTS] if not re.search(rf"\b{re.escape(name)}\b", script)] == []
    used = {m for text in ALERTS.values() for m in re.findall(r"logging\.googleapis\.com/user/(\w+)", text)}
    assert used <= set(METRICS)


def test_every_failure_of_a_scan_can_raise_the_alert():
    text = ALERTS["alert-content-check-not-running.yaml"]
    assert {c for c in get_args(ArmorErrorClass) if f'"{c}"' in text} == set(get_args(ArmorErrorClass))


# ── Script ───────────────────────────────────────────────────────────────────

FAKE_GCLOUD = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >> "$FAKE_DIR/calls"
case "$*" in
  *"policies list"*) cat "$FAKE_DIR/policies" ;;
  *"policies create"*)
    for a in "$@"; do [[ "$a" == --policy-from-file=* ]] && file="${a#*=}"; done
    while IFS= read -r line; do
      [[ "$line" == displayName:* ]] && { name="${line#*\"}"; name="${name%\"}"; break; }
    done < "$file"
    id="projects/p/alertPolicies/new$RANDOM$RANDOM"
    cp "$file" "$FAKE_DIR/sent-${id##*/}.yaml"
    echo "$name|$id|" >> "$FAKE_DIR/policies"; echo "$id" ;;
  *"policies update"*)
    for a in "$@"; do
      case "$a" in
        projects/*) id="$a" ;;
        --policy-from-file=*) file="${a#*=}" ;;
        --set-notification-channels=*) channels="${a#*=}" ;;
      esac
    done
    [[ -n "${file:-}" ]] && cp "$file" "$FAKE_DIR/sent-${id##*/}.yaml"
    while IFS='|' read -r n i c; do
      [[ "$i" == "$id" ]] && c="${channels:-}"
      echo "$n|$i|$c"
    done < "$FAKE_DIR/policies" > "$FAKE_DIR/policies.new"
    mv "$FAKE_DIR/policies.new" "$FAKE_DIR/policies" ;;
  *"services describe"*) echo "https://syd.example" ;;
  *"uptime list-configs"*) echo "check1" ;;
esac
"""

THRESHOLDS = {name: "7" for text in ALERTS.values() for name in re.findall(r"__([A-Z_]+)__", text)}
THRESHOLDS.pop("UPTIME_CHECK_ID", None)
THRESHOLDS.pop("ENFORCED_SERVICES", None)


def _bash() -> Path:
    """Git's bash on Windows: the one in System32 is WSL and does not see these paths."""
    git = shutil.which("git")
    if os.name == "nt" and git:
        for parent in Path(git).parents:
            if (parent / "usr" / "bin" / "bash.exe").is_file():
                return parent / "usr" / "bin" / "bash.exe"
    found = shutil.which("bash")
    if not found:
        pytest.skip("bash not available")
    return Path(found)


class Run:
    def __init__(self, tmp_path: Path):
        self.dir = tmp_path
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        (tmp_path / "gcloud-config").mkdir()
        self.fake(FAKE_GCLOUD)
        self.thresholds = dict(THRESHOLDS)
        self.policies: list[tuple[str, str]] = []  # (displayName, channels)

    def fake(self, script: str) -> None:
        (self.bin / "gcloud").write_text(script, encoding="utf-8", newline="\n")
        (self.bin / "gcloud").chmod(0o755)

    def bash(self, *args: str, channel: str = "") -> subprocess.CompletedProcess[str]:
        """Run bash in an environment built from nothing: no real gcloud, no credentials."""
        bash = _bash()
        system = [str(bash.parent)] if os.name == "nt" else ["/usr/bin", "/bin"]
        env = {
            "PATH": os.pathsep.join([str(self.bin), *system]),
            "HOME": str(self.dir),
            "TMPDIR": self.dir.as_posix(),
            "CLOUDSDK_CONFIG": str(self.dir / "gcloud-config"),
            "PROJECT": "test-project",
            "FAKE_DIR": self.dir.as_posix(),
            "THRESHOLDS_FILE": (self.dir / "thresholds.conf").as_posix(),
            "NOTIFICATION_CHANNEL": channel,
            "RETRY_SECONDS": "0",
        }
        if os.name == "nt":
            env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        return subprocess.run([str(bash), *args], env=env, capture_output=True, timeout=100,
                              encoding="utf-8", errors="replace", check=False)

    def __call__(self, *args: str, channel: str = "") -> subprocess.CompletedProcess[str]:
        found = self.bash("-c", "command -v gcloud").stdout.strip()
        assert found.endswith("/bin/gcloud") and self.dir.name in found, f"not the fake gcloud: {found}"
        rows = [f"{name}|projects/p/alertPolicies/{n}|{c}\n" for n, (name, c) in enumerate(self.policies)]
        (self.dir / "policies").write_text("".join(rows), encoding="utf-8", newline="\n")
        lines = [f"{key}={value}\n" for key, value in self.thresholds.items()]
        (self.dir / "thresholds.conf").write_text("# comment\n" + "".join(lines), encoding="utf-8", newline="\n")
        return self.bash(APPLY.as_posix(), *args, channel=channel)

    @property
    def calls(self) -> list[str]:
        calls = self.dir / "calls"
        return calls.read_text(encoding="utf-8").splitlines() if calls.is_file() else []

    @property
    def writes(self) -> list[str]:
        return [c for c in self.calls if re.search(r" (create|update|delete) ", c)]

    @property
    def sent(self) -> list[str]:
        """The policy files gcloud received."""
        return [p.read_text(encoding="utf-8") for p in self.dir.glob("sent-*.yaml")]

    def channels(self) -> dict[str, str]:
        rows = (self.dir / "policies").read_text(encoding="utf-8").splitlines()
        assert len(rows) == len({row.split("|")[0] for row in rows}), "a policy was created twice"
        return {name: channels for name, _, channels in (row.split("|") for row in rows)}


@pytest.fixture
def run(tmp_path: Path) -> Run:
    return Run(tmp_path)


def test_existing_policy_keeps_its_channels(run):
    run.policies = [(name, f"{CHANNEL},projects/p/notificationChannels/2") for name in COMMON]
    done = run()
    assert done.returncode == 0, done.stderr
    assert run.channels() == dict(run.policies)
    assert not [c for c in run.calls if "policies create" in c]
    assert len(run.sent) == len(COMMON)  # the content is updated too
    assert not [text for text in run.sent if re.search(r"__[A-Z_]+__", text)]


def test_new_policies_get_the_channel(run):
    done = run(channel=CHANNEL)
    assert done.returncode == 0, done.stderr
    assert run.channels() == dict.fromkeys(COMMON, CHANNEL)


def test_policy_without_channel_fails(run):
    run.policies = [(name, CHANNEL) for name in COMMON[1:]] + [(COMMON[0], "")]
    done = run()
    assert done.returncode != 0 and COMMON[0] in done.stderr
    assert run.writes == []  # refused before touching anything


def test_a_policy_present_twice_fails(run):
    run.policies = [(name, CHANNEL) for name in [*COMMON, COMMON[0]]]
    done = run()
    assert done.returncode != 0 and COMMON[0] in done.stderr
    assert run.writes == []


@pytest.mark.parametrize("value", [None, "", "many"])
def test_missing_threshold_fails(run, value):
    run.policies = [(name, CHANNEL) for name in COMMON]
    if value is None:
        del run.thresholds["TRANSIENT"]
    else:
        run.thresholds["TRANSIENT"] = value
    done = run()
    assert done.returncode != 0 and "TRANSIENT" in done.stderr
    assert run.writes == []


def test_dry_run_writes_nothing(run):
    run.policies = [(COMMON[0], CHANNEL)]
    done = run("--dry-run", channel=CHANNEL)
    assert done.returncode == 0, done.stderr
    assert run.calls and run.writes == []
    assert [name for name in COMMON if name not in done.stdout] == []


def test_native_alerts_only_for_enforced_services(run):
    native = {_display_name(ALERTS[name]) for name in NATIVE}
    run.thresholds["ENFORCED_SERVICES"] = "firestore.googleapis.com firebasestorage.googleapis.com"
    done = run(channel=CHANNEL)
    assert done.returncode == 0, done.stderr
    assert set(run.channels()) == {*COMMON, *native}
    services = 'one_of("firestore.googleapis.com","firebasestorage.googleapis.com")'
    sent = {_display_name(text): text for text in run.sent}
    assert all(services in sent[name] for name in native)


def test_an_unknown_argument_fails(run):
    done = run("--dryrun")
    assert done.returncode != 0 and run.calls == []
