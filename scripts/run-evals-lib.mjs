/**
 * What the eval runner takes from the production Cloud Run service, and the check that the
 * evals run on Vertex like production (scripts/run-evals.mjs).
 */

/** The Gemini backend of production: evals never run on the Gemini API with a key (3 Dec 2026). */
const BACKEND_SETTINGS = ['GOOGLE_GENAI_USE_VERTEXAI', 'GOOGLE_CLOUD_PROJECT', 'GOOGLE_CLOUD_LOCATION'];

/** A setting the evals take from production: the models and the Vertex backend, never a secret. */
export function isProductionSetting(name) {
    if (BACKEND_SETTINGS.includes(name)) return true;
    if (name.startsWith('MODEL_ARMOR_') || name.startsWith('MODEL_VALIDATION_')) return false;
    return name.startsWith('MODEL_') || name.startsWith('THINKING_LEVEL_') || name === 'CHAT_MODEL_VERSION';
}

/**
 * The production settings of the container's `env` (plain values only: a secret reference has
 * no `value`). A variable already set in the shell wins.
 */
export function productionSettings(containerEnv, shellEnv) {
    return Object.fromEntries(
        containerEnv
            .filter(({ name, value }) => value !== undefined && isProductionSetting(name) && shellEnv[name] === undefined)
            .map(({ name, value }) => [name, value]),
    );
}

/** Why `env` would not run the evals on Vertex like production; null when it does. */
export function vertexProblem(env) {
    const flag = (env.GOOGLE_GENAI_USE_VERTEXAI ?? '').trim().toLowerCase();
    if (flag !== 'true' && flag !== '1') {
        return 'GOOGLE_GENAI_USE_VERTEXAI is not true: the evals must run on Vertex like production, never on the Gemini API.';
    }
    const missing = ['GOOGLE_CLOUD_PROJECT', 'GOOGLE_CLOUD_LOCATION'].filter((name) => !env[name]);
    return missing.length > 0 ? `Vertex without ${missing.join(' and ')}.` : null;
}
