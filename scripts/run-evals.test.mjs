import assert from 'node:assert/strict';
import { test } from 'node:test';
import { productionSettings, vertexProblem } from './run-evals-lib.mjs';

const VERTEX = {
    GOOGLE_GENAI_USE_VERTEXAI: 'true',
    GOOGLE_CLOUD_PROJECT: 'prod-project',
    GOOGLE_CLOUD_LOCATION: 'global',
};
const container = (vars) => Object.entries(vars).map(([name, value]) => ({ name, value }));

test('copies the models and the Vertex backend of the Cloud Run service', () => {
    const settings = productionSettings(
        container({ ...VERTEX, MODEL_QUOTE: 'm-quote', THINKING_LEVEL_QUOTE: 'low', CHAT_MODEL_VERSION: 'v1' }),
        {},
    );
    assert.deepEqual(settings, {
        ...VERTEX,
        MODEL_QUOTE: 'm-quote',
        THINKING_LEVEL_QUOTE: 'low',
        CHAT_MODEL_VERSION: 'v1',
    });
});

test('never copies secrets, unrelated settings or model guardrails', () => {
    const settings = productionSettings(
        [
            { name: 'GEMINI_API_KEY', valueFrom: { secretKeyRef: { name: 'k' } } },
            { name: 'FIREBASE_PRIVATE_KEY', value: 'secret' },
            { name: 'MODEL_ARMOR_TEMPLATE', value: 'x' },
            { name: 'MODEL_VALIDATION_MODE', value: 'x' },
            { name: 'LLM_TIMEOUT_SECONDS', value: '20' },
        ],
        {},
    );
    assert.deepEqual(settings, {});
});

test('a variable already set in the shell wins', () => {
    const settings = productionSettings(container({ ...VERTEX, MODEL_QUOTE: 'prod' }), { MODEL_QUOTE: 'mine' });
    assert.equal(settings.MODEL_QUOTE, undefined);
    assert.equal(settings.GOOGLE_CLOUD_LOCATION, 'global');
});

test('Vertex like production: nothing to say', () => {
    assert.equal(vertexProblem(VERTEX), null);
    assert.equal(vertexProblem({ ...VERTEX, GOOGLE_GENAI_USE_VERTEXAI: 'True' }), null);
    assert.equal(vertexProblem({ ...VERTEX, GOOGLE_GENAI_USE_VERTEXAI: '1' }), null);
});

test('the Gemini API (with a key) is refused', () => {
    assert.match(vertexProblem({}), /Vertex/);
    assert.match(vertexProblem({ ...VERTEX, GOOGLE_GENAI_USE_VERTEXAI: 'false' }), /Vertex/);
    assert.match(vertexProblem({ GOOGLE_API_KEY: 'k' }), /Vertex/);
});

test('Vertex without project or location is refused', () => {
    assert.match(vertexProblem({ ...VERTEX, GOOGLE_CLOUD_PROJECT: '' }), /GOOGLE_CLOUD_PROJECT/);
    assert.match(vertexProblem({ ...VERTEX, GOOGLE_CLOUD_LOCATION: undefined }), /GOOGLE_CLOUD_LOCATION/);
});
