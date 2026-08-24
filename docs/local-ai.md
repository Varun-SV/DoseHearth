# Local document intelligence

## Rule of authority

OCR and vision models propose text and structure. They never decide an active medication schedule. The reviewed source document and deterministic domain engine remain authoritative.

## Executable review pipeline

1. Store the immutable original in an AES-GCM envelope bound to its household, document ID,
   digest, and host-owned key.
2. Optionally run script-specific on-device ML Kit OCR and upload its editable result as an
   explicitly untrusted proposal.
3. Run server Tesseract OCR (and Poppler/ImageMagick conversion where required) on the household
   server, retaining page/region text, geometry, confidence, engine version, and source digest.
4. Optionally ask a manager-selected, private-network OpenAI-compatible model for schema-bounded
   proposals; redirects and public/ambiguous endpoint addresses are rejected.
5. Present raw text, candidates, warnings, confidence, and the immutable source to a manager.
6. Require a confirmed/corrected/rejected decision for clinically relevant fields.
7. Freeze those decisions into a versioned prescription draft, require explicit approval, then
   build/preview and explicitly activate a separate regimen.

Barcode adapters, image cleanup/orientation, hardened document-decoder sandboxing, downloadable
language packs, and document/language accuracy qualification remain release gates.

## Initial model direction

The implemented baseline is native-phone ML Kit plus CPU Tesseract on the server. The structured
adapter speaks a narrow OpenAI-compatible JSON-schema contract so a household can choose a local
model without giving that model activation authority. PaddleOCR/PaddleOCR-VL remains a possible
future adapter after its packaging, licensing, hardware, and corpus results are qualified.

The 6 GB VRAM goal is a **qualification target, not a current guarantee**. PaddlePaddle's [FastDeploy guidance](https://github.com/PaddlePaddle/FastDeploy/blob/develop/docs/best_practices/PaddleOCR-VL-0.9B.md) recommends 8 GB or more for its standard deployment path. A 6 GB profile therefore requires measured quantization, reduced context/image limits, selective region processing, or CPU offload. If it cannot meet accuracy and reliability gates, the product falls back to phone/CPU OCR and manual review rather than silently weakening safety.


## Server AI settings

Household managers configure document-intelligence models in **Web admin → Settings → AI provider**. The initial provider contract is deliberately generic: one OpenAI-compatible base URL, an optional API key, and independent model ids for OCR assistance, vision/document understanding, and text/normalization. Providers that implement the conventional `/models` route can be tested and have their models discovered from the settings page; model ids may still be entered manually for compatible endpoints that do not expose discovery.

The API key is write-only from the browser's point of view: after it is saved, APIs report only whether a key is configured. It is AES-GCM encrypted with the host-owned master key and is never included in audit details, logs, or responses. Provider requests do not follow redirects, so an Authorization header cannot be redirected to another origin accidentally. A saved key is also bound to the configured endpoint: changing the base URL automatically removes the previous key unless the same save supplies a replacement key, preventing a credential from being carried to a newly entered host.

Saving AI settings does **not** send prescription or medication data anywhere. **Test connection** and **Refresh models** make only the provider's authenticated `/models` request against the last saved configuration. If the form contains unsaved endpoint, key, model, or timeout changes, those actions are disabled until the manager saves, so a successful probe cannot be mistaken for validation of values that have not reached the server. When the later document pipeline actually invokes a model, an endpoint on another machine is outside the DoseHearth server boundary; the settings page calls this out rather than implying that an arbitrary remote OpenAI-compatible endpoint is local.

Failure policy is local-first: when the configured endpoint is unavailable, DoseHearth retains the original, records a redacted extraction failure, and allows conventional/local OCR or manual review. It never guesses or silently activates a result.

## Hardware tiers

| Tier | Processing path | Product behavior |
| --- | --- | --- |
| Phone only | Native OCR and manual identifier capture, encrypted upload | Fast capture; server may reprocess later |
| CPU server | Tesseract OCR with operator-installed language packs | Slower background processing; all review features remain available |
| Approximately 6 GB GPU | Quantized/limited local document VLM if qualified | Optional difficult-layout second pass |
| 8 GB+ GPU | Standard local document VLM profile | Higher throughput and larger page/context budgets |

## Language packs

A pack is signed, versioned, checksummed, and declares UI locales, OCR scripts/languages, normalization resources, test fixtures, model requirements, and attribution/license metadata. Community translations never replace safety-critical strings until a maintainer marks the pack reviewed.

## Evaluation corpus

Only synthetic, consented, or properly licensed documents may enter the test corpus. Results are reported by language, script, document type, handwriting/print, field class, device tier, and confidence calibration. A global average cannot hide a weak launch language.
