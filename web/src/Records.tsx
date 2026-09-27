import { useCallback, useEffect, useState, type FormEvent } from "react";

import {
  ApiError,
  api,
  type DocumentRecord,
  type ExtractedField,
  type FhirImport,
  type FhirVersion,
  type Medication,
  type PrescriptionVersion,
  type Profile,
  type RegimenCreatePayload,
  type RoutineAnchor,
  type ShareCreated,
  type ShareSummary,
} from "./api";
import { Dialog } from "./forms";
import { canLoadDocumentCollections } from "./domain";
import { AddRegimenDialog } from "./RegimenForm";

type RecordsTab = "documents" | "sharing" | "fhir";

function messageOf(caught: unknown): string {
  if (caught instanceof ApiError || caught instanceof Error) return caught.message;
  return "The operation could not be completed.";
}

function profileName(profiles: Profile[], id: string): string {
  return profiles.find((profile) => profile.id === id)?.display_name ?? "Unknown profile";
}

function displayValue(value: unknown): string {
  if (typeof value === "string") return value;
  return JSON.stringify(value, null, 2);
}

function parseReviewedValue(value: string): unknown {
  const trimmed = value.trim();
  if (!trimmed) return "";
  try {
    return JSON.parse(trimmed) as unknown;
  } catch {
    return value;
  }
}

export function Records({
  profiles,
  medications,
  anchors,
  canManage,
  canViewDocuments,
  documentUploadProfileIds,
  canViewRecordExports,
  onChanged,
}: {
  profiles: Profile[];
  medications: Medication[];
  anchors: RoutineAnchor[];
  canManage: boolean;
  canViewDocuments: boolean;
  documentUploadProfileIds: string[];
  canViewRecordExports: boolean;
  onChanged: () => Promise<void>;
}) {
  const [tab, setTab] = useState<RecordsTab>("documents");
  return (
    <section className="content records-workspace">
      <div className="prealpha-banner" role="status">
        <span>Administrative only</span>
        Imports and extraction create review drafts. Nothing changes an active regimen until a
        manager approves the source and activates a previewed schedule.
      </div>
      <div className="records-tabs" role="tablist" aria-label="Records workspace">
        <button type="button" className={tab === "documents" ? "active" : ""} onClick={() => setTab("documents")}>Documents & prescriptions</button>
        {canManage && (
          <button type="button" className={tab === "sharing" ? "active" : ""} onClick={() => setTab("sharing")}>Emergency sharing</button>
        )}
        <button type="button" className={tab === "fhir" ? "active" : ""} onClick={() => setTab("fhir")}>FHIR R4/R5</button>
      </div>
      {tab === "documents" ? (
        <DocumentsPanel
          profiles={profiles}
          medications={medications}
          anchors={anchors}
          canManage={canManage}
          canView={canViewDocuments}
          documentUploadProfileIds={documentUploadProfileIds}
          onChanged={onChanged}
        />
      ) : tab === "sharing" && canManage ? (
        <SharingPanel profiles={profiles} />
      ) : tab === "fhir" ? (
        <FhirPanel
          profiles={profiles}
          medications={medications}
          anchors={anchors}
          canManage={canManage}
          canViewExports={canViewRecordExports}
          onChanged={onChanged}
        />
      ) : null}
    </section>
  );
}

function DocumentsPanel({
  profiles,
  medications,
  anchors,
  canManage,
  canView,
  documentUploadProfileIds,
  onChanged,
}: {
  profiles: Profile[];
  medications: Medication[];
  anchors: RoutineAnchor[];
  canManage: boolean;
  canView: boolean;
  documentUploadProfileIds: string[];
  onChanged: () => Promise<void>;
}) {
  const [documents, setDocuments] = useState<DocumentRecord[]>([]);
  const [prescriptions, setPrescriptions] = useState<PrescriptionVersion[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [fields, setFields] = useState<ExtractedField[]>([]);
  const [uploading, setUploading] = useState(false);
  const [working, setWorking] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [activation, setActivation] = useState<PrescriptionVersion | null>(null);
  const uploadProfiles = profiles.filter((profile) =>
    documentUploadProfileIds.includes(profile.id),
  );
  const canUpload = uploadProfiles.length > 0;

  const load = useCallback(async () => {
    if (!canLoadDocumentCollections(canView, canManage)) {
      setDocuments([]);
      setPrescriptions([]);
      setSelectedId(null);
      return;
    }
    const [nextDocuments, nextPrescriptions] = await Promise.all([
      api.documents(),
      api.prescriptions(),
    ]);
    setDocuments(nextDocuments);
    setPrescriptions(nextPrescriptions);
    setSelectedId((current) => current ?? nextDocuments[0]?.id ?? null);
  }, [canView, canManage]);

  useEffect(() => {
    void load().catch((caught) => setError(messageOf(caught)));
  }, [load]);

  useEffect(() => {
    if (!selectedId) {
      setFields([]);
      return;
    }
    void api.documentFields(selectedId)
      .then(setFields)
      .catch((caught) => setError(messageOf(caught)));
  }, [selectedId]);

  const selected = documents.find((document) => document.id === selectedId) ?? null;

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    const file = form.get("document") as File | null;
    if (!file || file.size === 0) {
      setError("Choose a document to upload.");
      return;
    }
    setUploading(true);
    setError(null);
    try {
      const document = await api.uploadDocument(
        String(form.get("profile_id")),
        String(form.get("document_type")),
        String(form.get("locale") || "").trim() || null,
        file,
      );
      await load();
      setSelectedId(document.id);
      setNotice("Encrypted original stored. Run local OCR or enter reviewed fields manually.");
      formElement.reset();
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setUploading(false);
    }
  }

  async function extract(document: DocumentRecord) {
    setWorking(document.id);
    setError(null);
    setNotice("Running local OCR and creating review proposals…");
    try {
      const run = await api.extractDocument(document.id, true, document.locale);
      await load();
      setFields(await api.documentFields(document.id));
      setNotice(
        run.status === "succeeded"
          ? `Extraction completed with ${run.engine}. Review every field below.`
          : `Extraction failed: ${run.error_detail ?? run.error_code ?? "unknown error"}`,
      );
    } catch (caught) {
      setError(messageOf(caught));
      setNotice(null);
    } finally {
      setWorking(null);
    }
  }

  async function createDraft(documentId: string) {
    setWorking(documentId);
    setError(null);
    try {
      await api.createPrescriptionDraft(documentId);
      await load();
      setNotice("Prescription version created as a draft. Review the projection, then approve it.");
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setWorking(null);
    }
  }

  async function approve(prescriptionId: string) {
    setWorking(prescriptionId);
    setError(null);
    try {
      await api.approvePrescription(prescriptionId);
      await load();
      setNotice("Prescription approved. It is still inactive until you build and activate a regimen.");
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setWorking(null);
    }
  }

  const matchingMedication = activation
    ? medications.find(
        (medication) => medication.exact_wording.trim() ===
          String(activation.reviewed_fields.medication_exact_wording ?? "").trim(),
      ) ?? null
    : null;

  if (!canView && !canUpload && !canManage) {
    return <p className="empty-state">You do not have access to documents for any profile.</p>;
  }

  return (
    <div className="records-stack">
      {(canUpload || canManage) && (
        <section className="panel padded">
          <div className="panel-heading"><div><p className="eyebrow">Immutable source</p><h2>Upload a document</h2><p className="section-copy">PDF, image, HEIC, or UTF-8 text is encrypted before it reaches disk. The source digest is bound to every review version.</p></div></div>
          <form className="dialog-form records-upload" onSubmit={(event) => void upload(event)}>
            <div className="field-row two-column">
              <label>Profile<select name="profile_id" required>{uploadProfiles.map((profile) => <option key={profile.id} value={profile.id}>{profile.display_name}</option>)}</select></label>
              <label>Document type<select name="document_type" defaultValue="prescription"><option value="prescription">Prescription</option><option value="packaging_label">Packaging label</option><option value="discharge_instruction">Discharge instruction</option><option value="lab_report">Lab report</option><option value="general_record">General record</option><option value="other">Other</option></select></label>
            </div>
            <div className="field-row two-column">
              <label>Locale (optional)<input name="locale" placeholder="en-IN" /></label>
              <label>Original file<input name="document" type="file" accept="application/pdf,image/png,image/jpeg,image/tiff,image/heic,image/heif,text/plain" required /></label>
            </div>
            <div className="dialog-actions"><button className="primary-button" disabled={uploading}>{uploading ? "Encrypting and uploading…" : "Upload encrypted original"}</button></div>
          </form>
        </section>
      )}

      {error && <p className="form-error" role="alert">{error}</p>}
      {notice && <div className="notice" role="status"><span>{notice}</span><button type="button" onClick={() => setNotice(null)} aria-label="Dismiss">✕</button></div>}

      {(canView || canManage) && (
        <section className="panel padded">
          <div className="panel-heading"><div><p className="eyebrow">Human review queue</p><h2>Documents</h2></div></div>
          {documents.length === 0 ? <p className="empty-state">No documents uploaded yet.</p> : (
            <div className="document-layout">
              <div className="document-list" role="list">
                {documents.map((document) => (
                  <button key={document.id} type="button" className={selectedId === document.id ? "active" : ""} onClick={() => setSelectedId(document.id)}>
                    <strong>{document.original_filename}</strong>
                    <small>{profileName(profiles, document.profile_id)} · {document.document_type.replaceAll("_", " ")} · {document.status}</small>
                  </button>
                ))}
              </div>
              {selected && (
                <div className="document-review">
                  <div className="panel-heading">
                    <div><strong>{selected.original_filename}</strong><small>{selected.media_type} · {(selected.size_bytes / 1024).toFixed(1)} KiB · SHA-256 {selected.sha256.slice(0, 12)}…</small></div>
                    <span className="panel-actions">
                      <a href={api.documentContentUrl(selected.id)} target="_blank" rel="noreferrer">Open original</a>
                      {canManage && (
                        <button type="button" disabled={working != null} onClick={() => void extract(selected)}>{working === selected.id ? "Working…" : "Run local OCR"}</button>
                      )}
                    </span>
                  </div>
                  <FieldReviewList document={selected} fields={fields} onChanged={setFields} onError={setError} canManage={canManage} canUpload={documentUploadProfileIds.includes(selected.profile_id)} />
                  {canManage && selected.document_type === "prescription" && (
                    <div className="dialog-actions"><button className="primary-button" type="button" disabled={working != null} onClick={() => void createDraft(selected.id)}>Create prescription draft from reviewed fields</button></div>
                  )}
                </div>
              )}
            </div>
          )}
        </section>
      )}

      {canManage && (
        <section className="panel padded">
          <div className="panel-heading"><div><p className="eyebrow">Versioned approval</p><h2>Prescription versions</h2><p className="section-copy">Approval freezes the reviewed source projection. Activation remains a separate step that requires a 30-day deterministic schedule preview.</p></div></div>
          {prescriptions.length === 0 ? <p className="empty-state">No prescription version has been created.</p> : (
            <div className="table-wrap"><table><thead><tr><th>Profile</th><th>Version</th><th>Reviewed prescription</th><th>Status</th><th /></tr></thead><tbody>
              {prescriptions.map((item) => (
                <tr key={item.id}>
                  <td>{profileName(profiles, item.profile_id)}</td>
                  <td>v{item.version_number}</td>
                  <td><strong>{String(item.reviewed_fields.medication_exact_wording ?? "—")}</strong><small>{String(item.reviewed_fields.dose_quantity ?? "—")} {String(item.reviewed_fields.dose_unit ?? "")}</small></td>
                  <td>{item.status}</td>
                  <td className="row-actions">
                    {item.status === "draft" && <button type="button" disabled={working != null} onClick={() => void approve(item.id)}>Approve</button>}
                    {item.status === "approved" && <button className="primary-button small" type="button" onClick={() => setActivation(item)}>Build & activate</button>}
                  </td>
                </tr>
              ))}
            </tbody></table></div>
          )}
        </section>
      )}

      {activation && matchingMedication && (
        <AddRegimenDialog
          profiles={profiles}
          medications={medications}
          anchors={anchors}
          initialProfileId={activation.profile_id}
          initialMedicationId={matchingMedication.id}
          initialPrescribedQuantity={String(activation.reviewed_fields.dose_quantity ?? "1")}
          initialPrescribedUnit={String(activation.reviewed_fields.dose_unit ?? matchingMedication.canonical_unit)}
          initialInstructions={typeof activation.reviewed_fields.instructions_as_written === "string" ? activation.reviewed_fields.instructions_as_written : null}
          lockSourceSelection
          title="Activate approved prescription"
          submitLabel="Activate reviewed regimen"
          submitRegimen={(regimen: RegimenCreatePayload) => api.activatePrescription(activation.id, regimen)}
          onClose={() => setActivation(null)}
          onDone={() => {
            setActivation(null);
            void Promise.all([load(), onChanged()]);
          }}
        />
      )}
      {activation && !matchingMedication && (
        <Dialog title="Medication record required" onClose={() => setActivation(null)}>
          <p>The approved wording is <strong>{String(activation.reviewed_fields.medication_exact_wording ?? "")}</strong>. Add a medication with that exact wording first; DoseHearth will not silently bind an approval to a different medicine.</p>
          <div className="dialog-actions"><button type="button" onClick={() => setActivation(null)}>Close</button></div>
        </Dialog>
      )}
    </div>
  );
}

const REQUIRED_FIELDS = [
  ["subject", "Prescription subject"],
  ["medication_exact_wording", "Medication wording exactly as written"],
  ["dose_quantity", "Prescribed dose quantity"],
  ["dose_unit", "Prescribed dose unit"],
  ["schedule", "Schedule exactly as written"],
] as const;

function FieldReviewList({
  document,
  fields,
  onChanged,
  onError,
  canManage,
  canUpload,
}: {
  document: DocumentRecord;
  fields: ExtractedField[];
  onChanged: (fields: ExtractedField[]) => void;
  onError: (error: string | null) => void;
  canManage: boolean;
  canUpload: boolean;
}) {
  const [addingKey, setAddingKey] = useState("");
  const [addingValue, setAddingValue] = useState("");
  const [busy, setBusy] = useState<string | null>(null);

  async function reload() {
    onChanged(await api.documentFields(document.id));
  }

  async function add(event: FormEvent) {
    event.preventDefault();
    setBusy("add");
    onError(null);
    try {
      await api.addDocumentField(document.id, {
        field_key: addingKey,
        raw_text: addingValue,
        candidate: parseReviewedValue(addingValue),
      });
      setAddingKey("");
      setAddingValue("");
      await reload();
    } catch (caught) {
      onError(messageOf(caught));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="field-review-list">
      {fields.map((field) => (
        <FieldReviewRow key={field.id} documentId={document.id} field={field} disabled={busy != null} onBusy={setBusy} onChanged={reload} onError={onError} canManage={canManage} />
      ))}
      {(canUpload || canManage) && (
        <form className="manual-field" onSubmit={(event) => void add(event)}>
          <label>Reviewed field
            <select value={addingKey} onChange={(event) => setAddingKey(event.target.value)} required>
              <option value="">Choose a field</option>
              {REQUIRED_FIELDS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              <option value="instructions_as_written">Instructions exactly as written</option>
            </select>
          </label>
          <label>Value<textarea value={addingValue} onChange={(event) => setAddingValue(event.target.value)} required /></label>
          <button type="submit" disabled={busy != null}>{busy === "add" ? "Adding…" : "Add proposal"}</button>
        </form>
      )}
    </div>
  );
}

function FieldReviewRow({
  documentId,
  field,
  disabled,
  onBusy,
  onChanged,
  onError,
  canManage,
}: {
  documentId: string;
  field: ExtractedField;
  disabled: boolean;
  onBusy: (id: string | null) => void;
  onChanged: () => Promise<void>;
  onError: (error: string | null) => void;
  canManage: boolean;
}) {
  const [corrected, setCorrected] = useState(displayValue(field.reviewed_value ?? field.candidate));
  async function review(decision: "confirmed" | "corrected" | "rejected") {
    onBusy(field.id);
    onError(null);
    try {
      await api.reviewDocumentField(
        documentId,
        field.id,
        decision,
        decision === "corrected" ? parseReviewedValue(corrected) : undefined,
      );
      await onChanged();
    } catch (caught) {
      onError(messageOf(caught));
    } finally {
      onBusy(null);
    }
  }
  return (
    <article className="review-field">
      <div><strong>{field.field_key.replaceAll("_", " ")}</strong><small>Page {field.page_number}{field.confidence ? ` · confidence ${field.confidence}` : ""} · {field.review_status}</small></div>
      <details><summary>Source and proposal</summary><pre>{field.raw_text}</pre></details>
      <label>Reviewed value<textarea value={corrected} onChange={(event) => setCorrected(event.target.value)} /></label>
      {field.warnings.map((warning) => <small className="field-warning" key={warning}>{warning}</small>)}
      {canManage && (
        <div className="row-actions">
          <button type="button" disabled={disabled} onClick={() => void review("confirmed")}>Confirm proposal</button>
          <button type="button" disabled={disabled} onClick={() => void review("corrected")}>Save correction</button>
          <button type="button" disabled={disabled} onClick={() => void review("rejected")}>Reject</button>
        </div>
      )}
    </article>
  );
}

function SharingPanel({ profiles }: { profiles: Profile[] }) {
  const [shares, setShares] = useState<ShareSummary[]>([]);
  const [created, setCreated] = useState<ShareCreated | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => api.shares().then(setShares), []);
  useEffect(() => { void load().catch((caught) => setError(messageOf(caught))); }, [load]);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const categories = ["medications", "schedule", "dose_history", "inventory", "documents"]
      .filter((category) => form.get(category) === "on");
    setBusy(true);
    setError(null);
    try {
      const next = await api.createShare({
        profile_id: String(form.get("profile_id")),
        categories,
        expires_in_hours: Number.parseInt(String(form.get("expires_in_hours")), 10),
      });
      setCreated(next);
      await load();
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  }

  async function revoke(id: string) {
    try {
      await api.revokeShare(id);
      await load();
    } catch (caught) {
      setError(messageOf(caught));
    }
  }

  async function downloadEmergencyCard(profileId: string) {
    try {
      downloadJson(`dosehearth-emergency-card-${profileId}.json`, await api.emergencyCard(profileId));
    } catch (caught) {
      setError(messageOf(caught));
    }
  }

  const absoluteShare = created ? new URL(created.relative_url, window.location.origin).toString() : null;
  return (
    <div className="records-stack">
      <section className="panel padded">
        <div className="panel-heading"><div><p className="eyebrow">Offline copy</p><h2>Emergency medication card</h2><p className="section-copy">Exports current medication wording and active schedule for a profile. It is household-entered administrative data, not a clinical record.</p></div></div>
        <div className="panel-actions">{profiles.map((profile) => <button type="button" key={profile.id} onClick={() => void downloadEmergencyCard(profile.id)}>Download for {profile.display_name}</button>)}</div>
      </section>
      <section className="panel padded">
        <div className="panel-heading"><div><p className="eyebrow">Expiring selective disclosure</p><h2>Create a share</h2><p className="section-copy">The projection is frozen when the share is created. The unguessable URL is shown once; revoke it when no longer needed.</p></div></div>
        <form className="dialog-form" onSubmit={(event) => void create(event)}>
          <div className="field-row two-column"><label>Profile<select name="profile_id" required>{profiles.map((profile) => <option key={profile.id} value={profile.id}>{profile.display_name}</option>)}</select></label><label>Expires in hours<input name="expires_in_hours" type="number" min="1" max="720" defaultValue="24" required /></label></div>
          <fieldset><legend>Shared categories</legend><div className="weekday-grid">{[["medications", "Medications"], ["schedule", "Schedule"], ["dose_history", "Dose history"], ["inventory", "Inventory"], ["documents", "Document index"]].map(([value, label]) => <label className="weekday-toggle" key={value}><input type="checkbox" name={value} defaultChecked={value === "medications" || value === "schedule"} /><span>{label}</span></label>)}</div></fieldset>
          <div className="dialog-actions"><button className="primary-button" disabled={busy}>{busy ? "Creating…" : "Create expiring share"}</button></div>
        </form>
        {created && absoluteShare && <div className="share-secret" role="status"><strong>Copy this URL now</strong><p>{absoluteShare}</p><div className="row-actions"><button type="button" onClick={() => void navigator.clipboard.writeText(absoluteShare)}>Copy</button><a href={`${created.relative_url}/print`} target="_blank" rel="noreferrer">Print view</a></div><small>DoseHearth stores only a hash of the token and cannot show this URL again.</small></div>}
        {error && <p className="form-error" role="alert">{error}</p>}
      </section>
      <section className="panel padded"><div className="panel-heading"><div><h2>Existing shares</h2></div></div>{shares.length === 0 ? <p className="empty-state">No share grants.</p> : <div className="table-wrap"><table><thead><tr><th>Profile</th><th>Categories</th><th>Expires</th><th>Status</th><th /></tr></thead><tbody>{shares.map((share) => <tr key={share.id}><td>{profileName(profiles, share.profile_id)}</td><td>{share.categories.join(", ")}</td><td>{new Date(share.expires_at).toLocaleString()}</td><td>{share.status}</td><td>{share.status === "active" && <button type="button" onClick={() => void revoke(share.id)}>Revoke</button>}</td></tr>)}</tbody></table></div>}</section>
    </div>
  );
}

function FhirPanel({
  profiles,
  medications,
  anchors,
  canManage,
  canViewExports,
  onChanged,
}: {
  profiles: Profile[];
  medications: Medication[];
  anchors: RoutineAnchor[];
  canManage: boolean;
  canViewExports: boolean;
  onChanged: () => Promise<void>;
}) {
  const [imports, setImports] = useState<FhirImport[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [reviewing, setReviewing] = useState<FhirImport | null>(null);
  const [activation, setActivation] = useState<FhirImport | null>(null);
  // The import queue -- listing, reviewing, activating, rejecting -- is a
  // manager-only workflow at the server regardless of upload_documents
  // grants (list_fhir_imports has no capability fallback), so it is never
  // fetched for anyone else.
  const load = useCallback(
    () => (canManage ? api.fhirImports().then(setImports) : Promise.resolve()),
    [canManage],
  );
  useEffect(() => { void load().catch((caught) => setError(messageOf(caught))); }, [load]);

  async function importBundle(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    setBusy("import");
    setError(null);
    try {
      const parsed = JSON.parse(String(form.get("bundle"))) as Record<string, unknown>;
      await api.importFhir(
        String(form.get("version")) as FhirVersion,
        String(form.get("profile_id")),
        parsed,
      );
      formElement.reset();
      await load();
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(null);
    }
  }

  async function reject(id: string) {
    try {
      await api.rejectFhirImport(id);
      await load();
    } catch (caught) {
      setError(messageOf(caught));
    }
  }

  const reviewed = activation?.proposed_fields.reviewed;
  const matchingMedication = reviewed
    ? medications.find((medication) => medication.exact_wording.trim() === String(reviewed.medication_exact_wording ?? "").trim()) ?? null
    : null;

  if (!canViewExports && !canManage) {
    return <p className="empty-state">You do not have access to FHIR records for any profile.</p>;
  }

  return (
    <div className="records-stack">
      {(canViewExports || canManage) && (
        <section className="panel padded">
          <div className="panel-heading"><div><p className="eyebrow">Versioned exchange</p><h2>FHIR R4 / R5 export</h2><p className="section-copy">Exports Patient, Medication, MedicationRequest, and current MedicationAdministration resources. DoseHearth schedule semantics remain in a declared extension.</p></div></div>
          <div className="fhir-export-grid">{profiles.map((profile) => <article key={profile.id}><strong>{profile.display_name}</strong><span className="row-actions"><a href={api.fhirExportUrl("R4", profile.id)} target="_blank" rel="noreferrer">Export R4</a><a href={api.fhirExportUrl("R5", profile.id)} target="_blank" rel="noreferrer">Export R5</a></span></article>)}</div>
        </section>
      )}
      {canManage && (
        <>
          <section className="panel padded">
            <div className="panel-heading"><div><p className="eyebrow">Review-only import</p><h2>Import a Bundle</h2><p className="section-copy">Imported timing never becomes active. Select one medication request, correct its fields, then build a DoseHearth schedule explicitly.</p></div></div>
            <form className="dialog-form" onSubmit={(event) => void importBundle(event)}>
              <div className="field-row two-column"><label>FHIR version<select name="version" defaultValue="R4"><option>R4</option><option>R5</option></select></label><label>Target profile<select name="profile_id">{profiles.map((profile) => <option key={profile.id} value={profile.id}>{profile.display_name}</option>)}</select></label></div>
              <label>FHIR JSON Bundle<textarea name="bundle" rows={12} spellCheck={false} required /></label>
              <div className="dialog-actions"><button className="primary-button" disabled={busy != null}>{busy === "import" ? "Validating…" : "Import as review draft"}</button></div>
            </form>
            {error && <p className="form-error" role="alert">{error}</p>}
          </section>
          <section className="panel padded"><div className="panel-heading"><div><h2>FHIR import queue</h2></div></div>{imports.length === 0 ? <p className="empty-state">No FHIR imports.</p> : <div className="table-wrap"><table><thead><tr><th>Profile</th><th>Adapter</th><th>Candidates</th><th>Status</th><th /></tr></thead><tbody>{imports.map((item) => <tr key={item.id}><td>{profileName(profiles, item.profile_id)}</td><td>{item.adapter}</td><td>{item.proposed_fields.requests?.length ?? 0}</td><td>{item.status}</td><td className="row-actions">{item.status === "needs_review" && <button type="button" onClick={() => setReviewing(item)}>Review</button>}{item.status === "reviewed" && <button className="primary-button small" type="button" onClick={() => setActivation(item)}>Build & activate</button>}{!(["activated", "rejected"].includes(item.status)) && <button type="button" onClick={() => void reject(item.id)}>Reject</button>}</td></tr>)}</tbody></table></div>}</section>
        </>
      )}
      {reviewing && <FhirReviewDialog item={reviewing} targetProfileName={profileName(profiles, reviewing.profile_id)} onClose={() => setReviewing(null)} onDone={() => { setReviewing(null); void load(); }} />}
      {activation && reviewed && matchingMedication && (
        <AddRegimenDialog
          profiles={profiles}
          medications={medications}
          anchors={anchors}
          initialProfileId={activation.profile_id}
          initialMedicationId={matchingMedication.id}
          initialPrescribedQuantity={String(reviewed.dose_quantity ?? "1")}
          initialPrescribedUnit={String(reviewed.dose_unit ?? matchingMedication.canonical_unit)}
          initialInstructions={typeof reviewed.instructions_as_written === "string" ? reviewed.instructions_as_written : null}
          lockSourceSelection
          title="Activate reviewed FHIR import"
          submitLabel="Activate reviewed regimen"
          submitRegimen={(regimen: RegimenCreatePayload) => api.activateFhirImport(activation.id, regimen)}
          onClose={() => setActivation(null)}
          onDone={() => { setActivation(null); void Promise.all([load(), onChanged()]); }}
        />
      )}
      {activation && reviewed && !matchingMedication && <Dialog title="Medication record required" onClose={() => setActivation(null)}><p>Add a medication whose exact wording is <strong>{String(reviewed.medication_exact_wording ?? "")}</strong> before activation.</p><div className="dialog-actions"><button type="button" onClick={() => setActivation(null)}>Close</button></div></Dialog>}
    </div>
  );
}

function FhirReviewDialog({ item, targetProfileName, onClose, onDone }: { item: FhirImport; targetProfileName: string; onClose: () => void; onDone: () => void }) {
  const candidates = item.proposed_fields.requests ?? [];
  const [index, setIndex] = useState(0);
  const candidate = candidates[index] ?? {};
  const [wording, setWording] = useState(String(candidate.medication_exact_wording ?? ""));
  const [instructions, setInstructions] = useState(String(candidate.instructions_as_written ?? ""));
  const [quantity, setQuantity] = useState(String(candidate.dose_quantity ?? ""));
  const [unit, setUnit] = useState(String(candidate.dose_unit ?? ""));
  const [subjectConfirmed, setSubjectConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function choose(next: number) {
    setIndex(next);
    const value = candidates[next] ?? {};
    setWording(String(value.medication_exact_wording ?? ""));
    setInstructions(String(value.instructions_as_written ?? ""));
    setQuantity(String(value.dose_quantity ?? ""));
    setUnit(String(value.dose_unit ?? ""));
    setSubjectConfirmed(false);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.reviewFhirImport(item.id, {
        request_index: index,
        subject_profile_id: item.profile_id,
        subject_confirmed: true,
        medication_exact_wording: wording,
        instructions_as_written: instructions || null,
        dose_quantity: quantity || null,
        dose_unit: unit || null,
      });
      onDone();
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  }

  const sourceSubject = candidate.source_subject;
  const subject = sourceSubject && typeof sourceSubject === "object"
    ? sourceSubject as Record<string, unknown>
    : null;
  const sourceSubjectLabel = subject
    ? String(subject.display ?? subject.reference ?? (subject.identifier as Record<string, unknown> | undefined)?.value ?? "")
    : "";

  return <Dialog title="Review FHIR medication request" onClose={onClose}><form className="dialog-form" onSubmit={(event) => void submit(event)}><label>Candidate<select value={index} onChange={(event) => choose(Number.parseInt(event.target.value, 10))}>{candidates.map((value, candidateIndex) => <option value={candidateIndex} key={candidateIndex}>{candidateIndex + 1} · {String(value.medication_exact_wording ?? "Unnamed medication")}</option>)}</select></label><div className="review-source"><strong>Source subject</strong><span>{sourceSubjectLabel || "Missing from this request"}</span><small>Target DoseHearth profile: {targetProfileName}</small></div><label className="checkbox-row"><input type="checkbox" checked={subjectConfirmed} disabled={!sourceSubjectLabel} onChange={(event) => setSubjectConfirmed(event.target.checked)} required />I verified that this source subject is {targetProfileName}.</label><label>Medication wording exactly as reviewed<input value={wording} onChange={(event) => setWording(event.target.value)} required /></label><label>Instructions exactly as reviewed<textarea value={instructions} onChange={(event) => setInstructions(event.target.value)} /></label><div className="field-row two-column"><label>Prescribed quantity<input value={quantity} onChange={(event) => setQuantity(event.target.value)} inputMode="decimal" /></label><label>Prescribed unit<input value={unit} onChange={(event) => setUnit(event.target.value)} /></label></div><p className="section-copy">FHIR timing is deliberately not trusted as an active DoseHearth schedule. You will build and preview that schedule after this review.</p>{error && <p className="form-error" role="alert">{error}</p>}<div className="dialog-actions"><button type="button" onClick={onClose}>Cancel</button><button className="primary-button" disabled={busy || !subjectConfirmed}>{busy ? "Saving…" : "Approve reviewed fields"}</button></div></form></Dialog>;
}

function downloadJson(filename: string, value: unknown) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}
