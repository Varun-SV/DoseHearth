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
