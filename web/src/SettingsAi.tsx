/**
 * AI / document-intelligence provider configuration.
 *
 * This is the manager-only provider contract: one OpenAI-compatible endpoint
 * per household, an optional write-only API key, and three model assignments.
 * The server never returns the stored key, so the field here is always empty
 * and only ever *sends* a replacement.
 */

import { useEffect, useMemo, useState } from "react";
import {
  ApiError,
  api,
  type AiModelCatalogue,
  type AiSettings,
} from "./api";
import { hasUnsavedAiSettings } from "./aiSettingsState";
import { willDropStoredApiKey } from "./settingsFormat";
import { SettingsCard, SectionHeader } from "./SettingsPrimitives";

type TaskKey = "ocr_model" | "vision_model" | "text_model";

const TASKS: { key: TaskKey; title: string; description: string; placeholder: string }[] = [
  {
    key: "ocr_model",
    title: "OCR assistance",
    description:
      "Optional AI second pass for difficult text. Conventional/local OCR remains the first fallback.",
    placeholder: "Optional OCR-capable model",
  },
  {
    key: "vision_model",
    title: "Vision / document model",
    description:
      "For difficult layouts, handwriting, tables, and document regions that need visual context.",
    placeholder: "Vision-language model id",
  },
  {
    key: "text_model",
    title: "Text / normalization model",
    description:
      "For structured extraction and normalization after source text has been captured.",
    placeholder: "Text model id",
  },
];

export function AiProviderSection() {
  const [settings, setSettings] = useState<AiSettings | null>(null);
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [clearApiKey, setClearApiKey] = useState(false);
  const [ocrModel, setOcrModel] = useState("");
  const [visionModel, setVisionModel] = useState("");
  const [textModel, setTextModel] = useState("");
  const [timeoutSeconds, setTimeoutSeconds] = useState(10);
  const [catalogue, setCatalogue] = useState<AiModelCatalogue | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [connection, setConnection] = useState<string>("Not tested in this browser session");
  const [confirmingClear, setConfirmingClear] = useState(false);

  function apply(next: AiSettings) {
    setSettings(next);
    setBaseUrl(next.base_url ?? "");
    setOcrModel(next.ocr_model ?? "");
    setVisionModel(next.vision_model ?? "");
    setTextModel(next.text_model ?? "");
    setTimeoutSeconds(next.request_timeout_seconds);
    setApiKey("");
    setClearApiKey(false);
    setConfirmingClear(false);
  }

  useEffect(() => {
    let cancelled = false;
    void api
      .aiSettings()
      .then((next) => {
        if (!cancelled) apply(next);
      })
      .catch((caught) => {
        if (!cancelled) setError(messageOf(caught));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const modelOptions = useMemo(() => catalogue?.models ?? [], [catalogue]);
  const hasUnsavedChanges = useMemo(
    () =>
      settings
        ? hasUnsavedAiSettings(settings, {
            baseUrl,
            apiKey,
            clearApiKey,
            ocrModel,
            visionModel,
            textModel,
            timeoutSeconds,
          })
        : true,
    [apiKey, baseUrl, clearApiKey, ocrModel, settings, textModel, timeoutSeconds, visionModel],
  );
  const canProbeSavedConfiguration = settings?.configured === true && !hasUnsavedChanges;

  const endpointWillBeCleared = Boolean(settings?.base_url && !baseUrl.trim());

  const keyWillBeDropped = settings
    ? willDropStoredApiKey({
        savedBaseUrl: settings.base_url,
        draftBaseUrl: baseUrl,
        apiKeyConfigured: settings.api_key_configured,
        replacementApiKey: apiKey,
        clearApiKey,
      })
    : false;

  function modelValue(key: TaskKey): string {
    if (key === "ocr_model") return ocrModel;
    if (key === "vision_model") return visionModel;
    return textModel;
  }

  function setModelValue(key: TaskKey, value: string) {
    if (key === "ocr_model") setOcrModel(value);
    else if (key === "vision_model") setVisionModel(value);
    else setTextModel(value);
  }

  async function save() {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const next = await api.saveAiSettings({
        base_url: baseUrl,
        ...(apiKey.trim() ? { api_key: apiKey } : {}),
        clear_api_key: clearApiKey,
        ocr_model: ocrModel,
        vision_model: visionModel,
        text_model: textModel,
        request_timeout_seconds: timeoutSeconds,
      });
      apply(next);
      setCatalogue(null);
      setConnection("Not tested after the latest save");
      setNotice("AI settings saved on the household server.");
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  }

  async function testConnection() {
    if (!canProbeSavedConfiguration) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const result = await api.testAiProvider();
      setConnection(
        `Connected · ${result.model_count} model${result.model_count === 1 ? "" : "s"} · ${result.latency_ms} ms`,
      );
      setNotice("Connection test succeeded. No prescription or medication data was sent.");
    } catch (caught) {
      setConnection("Connection failed");
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  }

  async function discoverModels() {
    if (!canProbeSavedConfiguration) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const next = await api.discoverAiModels();
      setCatalogue(next);
      setNotice(
        next.models.length
          ? `Discovered ${next.models.length} model${next.models.length === 1 ? "" : "s"}.`
          : "The endpoint responded successfully but returned no model ids. You can still enter model ids manually.",
      );
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  }

  if (!settings) {
    return (
      <div className="set-section">
        <p className="set-loading">{error ?? "Loading AI provider settings…"}</p>
      </div>
    );
  }

  const connectionStatus =
    hasUnsavedChanges && settings.configured
      ? "Unsaved changes — save configuration before testing or refreshing models"
      : connection;

  return (
    <div className="set-section">
      <SectionHeader
        kicker="Document intelligence"
        title="AI & Document Intelligence"
        capability="configurable"
        description="Configure one OpenAI-compatible endpoint for this household. DoseHearth ships no cloud AI service and never uses this configuration to make a medication decision."
      />

      {error && (
        <p className="set-alert error" role="alert">
          {error}
        </p>
      )}
      {notice && (
        <p className="set-alert notice" role="status">
          {notice}
        </p>
      )}

      <div className="set-split">
        <SettingsCard
          title="OpenAI-compatible endpoint"
          description="Any endpoint implementing the conventional /models route — a local runner such as Ollama, LM Studio, or vLLM, or a hosted provider."
          capability="configurable"
          aside={
            <span className="set-chip violet">
              {settings.configured ? "Configured" : "Not configured"}
            </span>
          }
        >
          <label className="set-field">
            <span>Base URL</span>
            <input
              type="url"
              value={baseUrl}
              onChange={(event) => setBaseUrl(event.target.value)}
              placeholder="http://127.0.0.1:11434/v1"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
            />
            <small>
              Use the API root that exposes <code>/models</code>. Credentials, query strings,
              and fragments in the URL are rejected.
            </small>
          </label>

          <label className="set-field">
            <span>
              API key <em>optional</em>
            </span>
            <input
              type="password"
              value={apiKey}
              onChange={(event) => {
                const next = event.target.value;
                setApiKey(next);
                if (next.trim()) {
                  setClearApiKey(false);
                  setConfirmingClear(false);
                }
              }}
              placeholder={
                settings.api_key_configured
                  ? "Stored on server — enter only to replace"
                  : "Leave blank if the endpoint needs no key"
              }
              autoComplete="new-password"
            />
            <small>
              Stored on the household server and never returned to this browser. Leaving this
              blank keeps the existing key.
            </small>
          </label>

          {(endpointWillBeCleared || keyWillBeDropped) && (
            <div className="set-consequence" role="alert">
              <strong>
                {endpointWillBeCleared
                  ? "Saving now will remove the AI endpoint configuration."
                  : "Saving now will remove the stored API key."}
              </strong>
              <p>
                {endpointWillBeCleared
                  ? "Clearing the base URL also removes the stored API key and all OCR, vision, and text model assignments. A stored key cannot be recovered from DoseHearth afterwards."
                  : "A credential belongs to the endpoint it was issued for, so DoseHearth will not carry the existing key over to a different base URL. Enter a replacement key above if the new endpoint needs one, or the provider will start failing authentication after you save."}
              </p>
            </div>
          )}

          {settings.api_key_configured && (
            <div className="set-danger-zone">
              {!clearApiKey && !confirmingClear && (
                <button
                  className="set-button quiet danger"
                  type="button"
                  onClick={() => setConfirmingClear(true)}
                >
                  Remove stored API key
                </button>
              )}
              {confirmingClear && !clearApiKey && (
                <div className="set-consequence" role="alert">
                  <strong>Remove the stored API key?</strong>
                  <p>
                    The key is not recoverable from DoseHearth afterwards — it is never shown
                    to the browser. If the endpoint requires authentication, model discovery
                    and connection tests will fail until a new key is entered. This takes
                    effect when you save.
                  </p>
                  <div className="set-actions tight">
                    <button
                      className="set-button danger"
                      type="button"
                      onClick={() => {
                        setClearApiKey(true);
                        setConfirmingClear(false);
                      }}
                    >
                      Yes, remove it on save
                    </button>
                    <button
                      className="set-button quiet"
                      type="button"
                      onClick={() => setConfirmingClear(false)}
                    >
                      Keep the key
                    </button>
                  </div>
                </div>
              )}
              {clearApiKey && (
                <p className="set-pending-destructive" role="status">
                  Stored API key will be removed when you save.{" "}
                  <button
                    className="set-linkish"
                    type="button"
                    onClick={() => setClearApiKey(false)}
                  >
                    Undo
                  </button>
                </p>
              )}
            </div>
          )}

          <details className="set-advanced">
            <summary>Advanced connection settings</summary>
            <label className="set-field compact">
              <span>Request timeout</span>
              <div className="set-inline-control">
                <input
                  type="number"
                  min={1}
                  max={120}
                  value={timeoutSeconds}
                  onChange={(event) => setTimeoutSeconds(Number(event.target.value))}
                />
                <span>seconds</span>
              </div>
            </label>
          </details>

          <div className="set-actions">
            <button
              className="set-button primary"
              type="button"
              disabled={busy}
              onClick={() => void save()}
            >
              Save configuration
            </button>
            <button
              className="set-button"
              type="button"
              disabled={busy || !canProbeSavedConfiguration}
              onClick={() => void testConnection()}
            >
              Test connection
            </button>
            <button
              className="set-button"
              type="button"
              disabled={busy || !canProbeSavedConfiguration}
              onClick={() => void discoverModels()}
            >
              Refresh models
            </button>
          </div>
          <p className="set-inline-status">
            <strong>Status:</strong> {connectionStatus}
          </p>
        </SettingsCard>

        <SettingsCard
          title="Data boundary"
          tone="warn"
          description="Where household data can and cannot travel."
        >
          <p className="set-prose">
            The endpoint is chosen by the household manager. If it points at another machine,
            future document-processing requests sent there leave this DoseHearth server.
          </p>
          <p className="set-prose">
            Connection tests and model discovery send only an authenticated{" "}
            <code>/models</code> request. They never send prescriptions, medication records, or
            household data.
          </p>
          <p className="set-prose">
            Requests do not follow redirects, so an <code>Authorization</code> header cannot be
            bounced to a different origin.
          </p>
        </SettingsCard>
      </div>

      <SettingsCard
        title="Task model profiles"
        description="Use a different model per stage, or reuse one model id where that is appropriate."
        capability="configurable"
        aside={catalogue ? <span className="set-chip violet">{catalogue.models.length} discovered</span> : undefined}
      >
        <datalist id="ai-model-options">
          {modelOptions.map((model) => (
            <option key={model} value={model} />
          ))}
        </datalist>
        <div className="set-model-grid">
          {TASKS.map((task) => (
            <label className="set-model" key={task.key}>
              <strong>{task.title}</strong>
              <span>{task.description}</span>
              <input
                list="ai-model-options"
                value={modelValue(task.key)}
                onChange={(event) => setModelValue(task.key, event.target.value)}
                placeholder={task.placeholder}
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
              />
            </label>
          ))}
        </div>
      </SettingsCard>

      <SettingsCard
        title="Document capture and extraction"
        capability="planned"
        description="The pipeline that would consume these models is not built yet."
      >
        <p className="set-prose">
          Configuring a provider here does not enable document capture. Capture, OCR extraction,
          and the review queue are still unimplemented, so nothing currently sends documents to
          the configured endpoint.
        </p>
        <p className="set-prose">
          The documented fallback for when that pipeline exists: fall back to conventional/local
          OCR wherever it can safely continue, require human review, and queue work that
          genuinely needs the configured model rather than guessing or discarding it. OCR and
          models propose data only — reviewed source material and deterministic medication rules
          remain authoritative.
        </p>
      </SettingsCard>
    </div>
  );
}

function messageOf(caught: unknown): string {
  if (caught instanceof ApiError) return caught.message;
  if (caught instanceof Error) return caught.message;
  return "Could not update AI settings.";
}
