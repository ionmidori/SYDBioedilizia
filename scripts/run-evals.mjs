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
import { productionSettings, vertexProblem } from "./run-evals-lib.mjs";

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
 * The settings production runs with (models MODEL_*, THINKING_LEVEL_*, CHAT_MODEL_VERSION and the
 * Vertex backend GOOGLE_GENAI_USE_VERTEXAI / GOOGLE_CLOUD_PROJECT / GOOGLE_CLOUD_LOCATION of the
 * Cloud Run service, read-only): an eval must test the agents with what the clients get. On 30 Nov
 * 2026 six sets failed only because they ran on the local fallback models; on 3 Dec 2026 a run went
 * to the Gemini API with a key instead of Vertex. A variable already set in the shell wins;
 * SYD_EVAL_LOCAL_MODELS=1 skips the read (then the shell must name Vertex itself).
 */
function productionEnv() {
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
    console.warn("[evals] production settings not read (gcloud failed).");
    return {};
  }
  const vars = JSON.parse(result.stdout).spec.template.spec.containers[0].env ?? [];
  const settings = productionSettings(vars, process.env);
  console.log(`[evals] production settings: ${JSON.stringify(settings)}`);
  return settings;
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
Object.assign(env, productionEnv());
// Never on the Gemini API: the evals test the backend production uses (run_evals.py checks it too).
const problem = vertexProblem(env);
if (problem) {
  console.error(`[evals] not run: ${problem} Set them in the shell if gcloud cannot read the service.`);
  process.exit(2);
}
uv([
  "run",
  "--no-sync",
  "python",
  "tests/evals/run_evals.py",
  ...process.argv.slice(2),
]);
