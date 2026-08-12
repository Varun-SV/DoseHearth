import { useEffect, useMemo, useState } from "react";
import {
  ApiError,
  api,
  type AiModelCatalogue,
  type AiSettings,
} from "./api";
import { hasUnsavedAiSettings } from "./aiSettingsState";
import "./settings.css";

type TaskKey = "ocr_model" | "vision_model" | "text_model";

const TASKS: { key: TaskKey; title: string; description: string; placeholder: string }[] = [
  {
    key: "ocr_model",
    title: "OCR assistance",
    description: "Optional AI second pass for difficult text. Conventional/local OCR remains the first fallback.",
    placeholder: "Optional OCR-capable model",
  },
  {
    key: "vision_model",
    title: "Vision / document model",
    description: "For difficult layouts, handwriting, tables, and document regions that need visual context.",
    placeholder: "Vision-language model id",
  },
  {
    key: "text_model",
    title: "Text / normalization model",
    description: "For structured extraction and normalization after source text has been captured.",
    placeholder: "Text model id",
  },
];

export function Settings() {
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

  function apply(next: AiSettings) {
    setSettings(next);
    setBaseUrl(next.base_url ?? "");
    setOcrModel(next.ocr_model ?? "");
    setVisionModel(next.vision_model ?? "");
    setTextModel(next.text_model ?? "");
    setTimeoutSeconds(next.request_timeout_seconds);
    setApiKey("");
    setClearApiKey(false);
  }

  useEffect(() => {
    let cancelled = false;
    void api.aiSettings()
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
    () => settings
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
    [
      apiKey,
      baseUrl,
      clearApiKey,
      ocrModel,
      settings,
      textModel,
      timeoutSeconds,
      visionModel,
    ],
  );
  const canProbeSavedConfiguration = settings?.configured === true && !hasUnsavedChanges;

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
      setConnection(`Connected · ${result.model_count} model${result.model_count === 1 ? "" : "s"} · ${result.latency_ms} ms`);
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
    return <section className="settings-page"><p>{error ?? "Loading settings…"}</p></section>;
  }

  const connectionStatus = hasUnsavedChanges && settings.configured
    ? "Unsaved changes — save configuration before testing or refreshing models"
    : connection;

  return (
    <section className="settings-page">
      <div className="settings-intro">
        <div>
          <p className="settings-kicker">Document intelligence</p>
          <h2>AI provider</h2>
          <p>
            Configure one OpenAI-compatible endpoint for this household. DoseHearth does not
            ship a cloud AI service and does not use this configuration to make medication decisions.
          </p>
        </div>
        <span className={`settings-state ${settings.configured ? "configured" : "idle"}`}>
          {settings.configured ? "Configured" : "Not configured"}
        </span>
      </div>

      {error && <p className="settings-error" role="alert">{error}</p>}
      {notice && <p className="settings-notice" role="status">{notice}</p>}

      <div className="settings-grid">
        <section className="settings-card settings-card-wide">
          <div className="settings-card-heading">
            <div>
              <h3>OpenAI-compatible endpoint</h3>
              <p>Examples include local OpenAI-compatible servers such as Ollama, LM Studio, or vLLM.</p>
            </div>
            <span className="provider-badge">OpenAI compatible</span>
          </div>

          <label className="settings-field">
            <span>Base URL</span>
            <input
              type="url"
              value={baseUrl}
              onChange={(event) => setBaseUrl(event.target.value)}
              placeholder="http://127.0.0.1:11434/v1"
              autoCapitalize="none"
              autoCorrect="off"
            />
            <small>Use the API root that exposes the conventional <code>/models</code> route.</small>
          </label>

          <label className="settings-field">
            <span>API key <em>optional</em></span>
            <input
              type="password"
              value={apiKey}
              onChange={(event) => setApiKey(event.target.value)}
              placeholder={settings.api_key_configured ? "Stored on server — enter only to replace" : "Leave blank if the endpoint needs no key"}
              autoComplete="new-password"
            />
            <small>
              The key is stored on the server and is never returned to the browser after saving.
              Changing the Base URL without entering a replacement key removes the stored key.
            </small>
          </label>

          {settings.api_key_configured && (
            <label className="settings-check">
              <input
                type="checkbox"
                checked={clearApiKey}
                onChange={(event) => setClearApiKey(event.target.checked)}
              />
              Remove the currently stored API key when saving
            </label>
          )}

          <details className="settings-advanced">
            <summary>Advanced connection settings</summary>
            <label className="settings-field compact">
              <span>Request timeout</span>
              <div className="timeout-control">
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

          <div className="settings-actions">
            <button className="primary-button" type="button" disabled={busy} onClick={() => void save()}>
              Save configuration
            </button>
            <button className="secondary-button" type="button" disabled={busy || !canProbeSavedConfiguration} onClick={() => void testConnection()}>
              Test connection
            </button>
            <button className="secondary-button" type="button" disabled={busy || !canProbeSavedConfiguration} onClick={() => void discoverModels()}>
              Refresh models
            </button>
          </div>
          <p className="connection-status"><strong>Status:</strong> {connectionStatus}</p>
        </section>

        <aside className="settings-card settings-boundary">
          <h3>Data boundary</h3>
          <p>
            The endpoint is controlled by the household manager. If it points to another machine,
            future document-processing requests sent there will leave this DoseHearth server.
          </p>
          <p>
            Connection tests and model discovery send only an authenticated <code>/models</code>
            request — they do not send prescriptions, medication records, or household data.
          </p>
        </aside>
      </div>

      <section className="settings-card model-section">
        <div className="settings-card-heading">
          <div>
            <h3>Task model profiles</h3>
            <p>Use different models for each stage, or reuse the same model id where appropriate.</p>
          </div>
          {catalogue && <span className="provider-badge">{catalogue.models.length} discovered</span>}
        </div>
        <datalist id="ai-model-options">
          {modelOptions.map((model) => <option key={model} value={model} />)}
        </datalist>
        <div className="model-profile-grid">
          {TASKS.map((task) => (
            <label className="model-profile" key={task.key}>
              <strong>{task.title}</strong>
              <span>{task.description}</span>
              <input
                list="ai-model-options"
                value={modelValue(task.key)}
                onChange={(event) => setModelValue(task.key, event.target.value)}
                placeholder={task.placeholder}
                autoCapitalize="none"
                autoCorrect="off"
              />
            </label>
          ))}
        </div>
      </section>

      <section className="settings-card fallback-card">
        <div className="fallback-icon" aria-hidden="true">↺</div>
        <div>
          <h3>Safe fallback behavior</h3>
          <p>
            If the configured AI endpoint is unavailable, DoseHearth falls back to conventional/local
            OCR wherever that can safely continue and requires human review. Work that genuinely needs
            the configured model is queued instead of being guessed or discarded.
          </p>
          <small>OCR and models propose data only. Reviewed source material and deterministic medication rules remain authoritative.</small>
        </div>
      </section>
    </section>
  );
}

function messageOf(caught: unknown): string {
  if (caught instanceof ApiError) return caught.message;
  if (caught instanceof Error) return caught.message;
  return "Could not update AI settings.";
}
