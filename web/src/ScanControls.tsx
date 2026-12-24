import { useState } from "react";
import type { AiSettings, DocumentRecord, ExtractedField, ExtractionOptions } from "./api";
import { scanChoices } from "./prescription";

export function ScanControls({ document, settings, fields, busy, onScan }: {
  document: DocumentRecord;
  settings: AiSettings;
  fields: ExtractedField[];
  busy: boolean;
  onScan: (options: ExtractionOptions | null) => void;
}) {
  const textFields = fields.filter(field => field.field_key === "document_text" && field.review_status !== "rejected");
  const choices = scanChoices(settings, document.media_type, !!textFields.length);
  const [selection, setSelection] = useState("");
  const [sourceId, setSourceId] = useState("");
  const task = choices.find(option => option.task === selection)?.task ??
    (choices[0]?.task === "local" ? "local" : "");
  const source = textFields.find(field => field.id === sourceId) ?? textFields[0];

  function scan() {
    if (!task) return;
    if (task === "local") return onScan(null);
    onScan({
      model_task: task === "proposal" ? "text" : task,
      settings_updated_at: settings.updated_at,
      ...(task === "proposal" ? { source_field_id: source.id } : {}),
    });
  }

  return (
    <div className="scan-controls dialog-form">
      {choices.length > 0 && <>
        <label>Scan method
          <select value={task} disabled={busy} onChange={event => setSelection(event.target.value)}>
            {!choices.some(c => c.task === "local") && <option value="">Choose a model</option>}
            {choices.map(c => <option key={c.task} value={c.task}>{c.label}</option>)}
          </select>
        </label>
        {task === "proposal" && <label>Saved text to process
          <select value={source.id} disabled={busy} onChange={event => setSourceId(event.target.value)}>
            {textFields.map((field, index) => <option key={field.id} value={field.id}>
              {index + 1} · {String(field.reviewed_value ?? field.candidate).slice(0, 90)}
            </option>)}
          </select>
        </label>}
        {task && <small role="status">{task === "local" ? "This stays on the household server." :
          "This sends " + (task === "vision" || task === "ocr" ? "the original image" : "text only") +
          " to " + settings.base_url + " for review proposals."}</small>}
        <button type="button" className="primary-button" disabled={busy || !task} onClick={scan}>
          {busy ? "Working…" : "Run scan"}
        </button>
      </>}
      {!choices.some(choice => choice.task === "local") && (
        <small>
          Server OCR is unavailable for this file. Check Tesseract
          {document.media_type === "application/pdf" ? " and Poppler" :
            ["image/heic", "image/heif"].includes(document.media_type) ? " and ImageMagick" : ""}.
          {settings.provider_allowed && !choices.length && " You can configure an image model for JPEG or PNG."}
          {" "}Manual entry is available below.
        </small>
      )}
    </div>
  );
}
