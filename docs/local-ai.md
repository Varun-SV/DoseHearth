# Local document intelligence

## Rule of authority

OCR and vision models propose text and structure. They never decide an active medication schedule. The reviewed source document and deterministic domain engine remain authoritative.

## Pipeline

1. Decode in a sandbox and remove active content from PDFs.
2. Correct orientation, perspective, glare, blur, and page boundaries.
3. Run barcode/printed-text OCR on the phone when available.
4. Run the server OCR adapter for additional languages and layouts.
5. Optionally run a small local vision-language adapter on difficult regions.
6. Validate output against a strict schema and flag conflicting candidates.
7. Present source geometry, raw text, candidates, and confidence to a human reviewer.
8. Create an immutable reviewed prescription draft; activation is a separate action.

## Initial model direction

[PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) is the first server adapter candidate because its current PaddleOCR-VL family provides a compact 0.9B document model and the project reports 109-language coverage for complex document elements. The adapter boundary must also support conventional OCR engines and native phone OCR.

The 6 GB VRAM goal is a **qualification target, not a current guarantee**. PaddlePaddle's [FastDeploy guidance](https://github.com/PaddlePaddle/FastDeploy/blob/develop/docs/best_practices/PaddleOCR-VL-0.9B.md) recommends 8 GB or more for its standard deployment path. A 6 GB profile therefore requires measured quantization, reduced context/image limits, selective region processing, or CPU offload. If it cannot meet accuracy and reliability gates, the product falls back to phone/CPU OCR and manual review rather than silently weakening safety.


## Server AI settings

Household managers configure document-intelligence models in **Web admin → Settings → AI provider**. The initial provider contract is deliberately generic: one OpenAI-compatible base URL, an optional API key, and independent model ids for OCR assistance, vision/document understanding, and text/normalization. Providers that implement the conventional `/models` route can be tested and have their models discovered from the settings page; model ids may still be entered manually for compatible endpoints that do not expose discovery.

The API key is write-only from the browser's point of view: after it is saved, APIs report only whether a key is configured. It follows the server's existing at-rest storage policy and must never be included in audit details, logs, or responses. Provider requests do not follow redirects, so an Authorization header cannot be redirected to another origin accidentally. A saved key is also bound to the configured endpoint: changing the base URL automatically removes the previous key unless the same save supplies a replacement key, preventing a credential from being carried to a newly entered host.

Saving AI settings does **not** send prescription or medication data anywhere. **Test connection** and **Refresh models** make only the provider's authenticated `/models` request against the last saved configuration. If the form contains unsaved endpoint, key, model, or timeout changes, those actions are disabled until the manager saves, so a successful probe cannot be mistaken for validation of values that have not reached the server. When the later document pipeline actually invokes a model, an endpoint on another machine is outside the DoseHearth server boundary; the settings page calls this out rather than implying that an arbitrary remote OpenAI-compatible endpoint is local.

Failure policy is local-first: when the configured endpoint is unavailable, DoseHearth falls back to conventional/local OCR where that can safely continue and requires human review. A step that genuinely requires the configured model is queued rather than guessed or silently discarded. This configuration work does not mark document capture or OCR extraction as implemented; those remain separate gated capabilities.

## Hardware tiers

| Tier | Processing path | Product behavior |
| --- | --- | --- |
| Phone only | Native barcode and OCR, encrypted outbox | Fast capture; server may reprocess later |
| CPU server | Conventional multilingual OCR and rule-based extraction | Slower background processing; all review features remain available |
| Approximately 6 GB GPU | Quantized/limited local document VLM if qualified | Optional difficult-layout second pass |
| 8 GB+ GPU | Standard local document VLM profile | Higher throughput and larger page/context budgets |

## Language packs

A pack is signed, versioned, checksummed, and declares UI locales, OCR scripts/languages, normalization resources, test fixtures, model requirements, and attribution/license metadata. Community translations never replace safety-critical strings until a maintainer marks the pack reviewed.

## Evaluation corpus

Only synthetic, consented, or properly licensed documents may enter the test corpus. Results are reported by language, script, document type, handwriting/print, field class, device tier, and confidence calibration. A global average cannot hide a weak launch language.
