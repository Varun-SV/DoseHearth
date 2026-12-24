# Local document intelligence

## Rule of authority

OCR and vision models propose text and structure. They never decide an active medication schedule. The reviewed source document and deterministic domain engine remain authoritative.

## Set up a model for prescription photos

Use synthetic records for evaluation. First create a profile using **Profiles**. A household manager can open **Records & sharing → Configure models** or **Settings → AI provider**. These views edit the same saved configuration. On narrow screens, open **Menu** first.

1. Run an OpenAI-compatible provider on the household server or a trusted private machine. Load a vision model that accepts images and can return structured JSON. For example, with [Ollama](https://docs.ollama.com/api/openai-compatibility) running, `ollama pull qwen3-vl:2b-instruct` installs one [instruction-tuned model](https://ollama.com/library/qwen3-vl/tags) used for a synthetic workflow test. Model availability and extraction accuracy are separate questions.
2. Choose **Ollama on this server** or **LM Studio on this server**, or enter the API root including `/v1`. The presets use loopback from the DoseHearth server. If DoseHearth runs in Docker, the provider must be reachable from inside the container. A Docker Desktop host may be reachable as `http://host.docker.internal:11434/v1` if the provider listens on a reachable interface. Keep model access restricted to the household.
3. Choose **Save & discover models**. Choose an ID under **Image to fields**, then **Save model assignments**. A provider without a model catalogue can still be configured by typing its exact ID manually. Discovery alone cannot check vision or structured output support.
4. Choose **Back to documents**, select the profile and upload a JPEG or PNG. Choose **Extract fields from image**, check the displayed destination, then **Run scan**. An image model can process the original directly even if server OCR is unavailable.
5. Open the original and check each proposal. Confirm, correct or reject it. Use **Enter a missing field** to add omitted wording, then review the new proposal. Save timing with the schedule editor. Resolve remaining proposals and conflicting values before making a draft.
6. Check the prescription version, approve it, and choose **Build & activate**. Add the matching medication if prompted. Preview the regimen and check it before activating. Approval by itself never schedules a dose.

## Choose what leaves the server

| Method | Input sent to the selected model | Result |
| --- | --- | --- |
| Server OCR only or read text only | Nothing | Text proposal from installed tools or a UTF-8 file |
| Image transcription | Original JPEG or PNG | Text to check against the source |
| Image to fields | Original JPEG or PNG | Individual proposals for review |
| Text to fields | Selected saved text, server OCR text or text file | Individual proposals for review |
| Manual entry | Nothing | Manager-reviewed fields without a model |

On a phone, managers can select an assigned model after choosing a supported file. The default is **Upload without a model**. Phone OCR is optional. Choose the text option to process an editable phone transcription. A failed scan can be retried without uploading the same original again. Complete field review, approval and activation in web admin.

## Troubleshooting

- **No models found** — Check that the provider is running, a model has been loaded, and the saved server address works from the DoseHearth process. Refresh models after installation. A missing catalogue is different from an empty model selection. Save the assignment after selecting the model.
- **No scan method for a file** — Direct model input supports JPEG and PNG. PDFs use Poppler and Tesseract. HEIC and HEIF need ImageMagick and Tesseract. Check the server's installed tools and language data, or use phone text or manual entry. OCR tools may be absent from native installations.
- **Model unavailable, slow or incomplete** — Check the model ID and input support. Try an instruction-tuned vision model or adjust the timeout under **Advanced connection settings**. If the model fails, DoseHearth keeps the original and offers available OCR text or manual review. A truncated model response is a failed scan.
- **Settings changed** — Refresh the screen and confirm the destination again. A scan using a stale configuration is refused.
- **Draft unavailable** — Verify the subject matches the filing profile, the exact medication name, a positive dose quantity, the dose unit and reviewed timing. Reject superseded proposals. A saved transcription is supporting evidence and does not fill the five fields by itself.


## Initial model direction

The implemented baseline is native-phone ML Kit plus CPU Tesseract on the server. The structured
adapter speaks a narrow OpenAI-compatible JSON-schema contract so a household can choose a local
model without giving that model activation authority. PaddleOCR/PaddleOCR-VL remains a possible
future adapter after its packaging, licensing, hardware, and corpus results are qualified.

The 6 GB VRAM goal is a **qualification target, not a current guarantee**. PaddlePaddle's [FastDeploy guidance](https://github.com/PaddlePaddle/FastDeploy/blob/develop/docs/best_practices/PaddleOCR-VL-0.9B.md) recommends 8 GB or more for its standard deployment path. A 6 GB profile therefore requires measured quantization, reduced context/image limits, selective region processing, or CPU offload. If it cannot meet accuracy and reliability gates, the product falls back to phone/CPU OCR and manual review rather than silently weakening safety.


## Provider boundaries

Configuration is available to managers on single-household servers. Multi-household servers restrict model endpoints and retain local OCR and manual review. The provider must resolve only to allowed private or loopback addresses. Redirects and known cloud model tags are refused. A private address alone cannot guarantee that the provider processes data locally. Check forwarding, storage and logging on the provider before using it.

The optional key is encrypted with the server master key. The API reports whether a key is configured. A base URL change clears the existing key unless a replacement is supplied. **Save configuration** stores settings without contacting the provider. Discovery and connection testing use the saved `/models` endpoint and send no document. Only an explicit model scan sends the indicated image or text.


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
