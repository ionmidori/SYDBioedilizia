#!/usr/bin/env node
/**
 * ADK evals in their own environment: backend_python/.venv-eval on Python 3.14.
 *
 * The evals need google-adk[eval], which is outside uv.lock, and on Python 3.15
 * its litellm -> fastuuid dependency has no wheels (building it needs Rust).
 * Evals test the agents' behaviour, not the interpreter, so they run on the
 * last Python with wheels for everything; the app and its tests run on
 * backend_python/.python-version.
 *
 * Usage: node scripts/run-evals.mjs [arguments of tests/evals/run_evals.py]
 */
import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const EVAL_PYTHON = "3.14";
const backend = path.join(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
  "backend_python",
);
const env = {
  ...process.env,
  UV_PROJECT_ENVIRONMENT: ".venv-eval",
  UV_PYTHON: EVAL_PYTHON,
};

/**
 * The models production runs with (MODEL_*, THINKING_LEVEL_*, CHAT_MODEL_VERSION of the
 * Cloud Run service, read-only): an eval must test the agents with the models the
 * clients get. On 30 Nov 2026 the quote agent and the InsightEngine ran on the local
 * fallback (flash-lite) and six sets failed for that alone. A variable already set in
 * the shell wins; SYD_EVAL_LOCAL_MODELS=1 skips the read (local .env models).
 */
function productionModels() {
  if (process.env.SYD_EVAL_LOCAL_MODELS === "1") return {};
  const result = spawnSync(
    "gcloud",
    [
      "run", "services", "describe", process.env.SYD_EVAL_SERVICE ?? "syd-brain",
      `--project=${process.env.SYD_EVAL_GCP_PROJECT ?? "chatbotluca-a8a73"}`,
      `--region=${process.env.SYD_EVAL_REGION ?? "europe-west1"}`,
      "--format=json",
    ],
    { encoding: "utf8", shell: process.platform === "win32" },
  );
  if (result.status !== 0) {
    console.warn("[evals] production models not read (gcloud failed): local .env models are used.");
    return {};
  }
  const vars = JSON.parse(result.stdout).spec.template.spec.containers[0].env ?? [];
  const models = Object.fromEntries(
    vars
      .filter(({ name, value }) => value !== undefined && isModelSetting(name) && process.env[name] === undefined)
      .map(({ name, value }) => [name, value]),
  );
  console.log(`[evals] production models: ${JSON.stringify(models)}`);
  return models;
}

function isModelSetting(name) {
  if (name.startsWith("MODEL_ARMOR_") || name.startsWith("MODEL_VALIDATION_")) return false;
  return name.startsWith("MODEL_") || name.startsWith("THINKING_LEVEL_") || name === "CHAT_MODEL_VERSION";
}

function uv(args, { capture = false } = {}) {
  const result = spawnSync("uv", args, {
    cwd: backend,
    env,
    encoding: "utf8",
    stdio: capture ? ["ignore", "pipe", "inherit"] : "inherit",
    shell: process.platform === "win32",
  });
  if (result.status !== 0) process.exit(result.status ?? 1);
  return result.stdout ?? "";
}

// The locked app dependencies, then the eval extra at the locked google-adk version.
uv(["sync", "--all-extras", "--locked", "--quiet"]);
// `uv pip` reads UV_PYTHON, not UV_PROJECT_ENVIRONMENT: name the environment.
const adkVersion = uv(["pip", "show", "--python", ".venv-eval", "google-adk"], {
  capture: true,
}).match(/^Version: (\S+)/m)?.[1];
if (!adkVersion) {
  console.error("google-adk is not installed in .venv-eval");
  process.exit(1);
}
uv([
  "pip",
  "install",
  "--quiet",
  "--python",
  ".venv-eval",
  `google-adk[eval]==${adkVersion}`,
]);
Object.assign(env, productionModels());
uv([
  "run",
  "--no-sync",
  "python",
  "tests/evals/run_evals.py",
  ...process.argv.slice(2),
]);
