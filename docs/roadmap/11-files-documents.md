# Phase 11: Files, attachments and document understanding

> Status: **Proposed** · Depends on: 06 (09 for AI extraction) · Estimated effort: 4–5 days

## 1. Goal

Users and integrations can attach real files (invoices, POs, spreadsheets, images); files are stored safely and agents can read them. Today `Attachment` is metadata only.

## 2. Requirements

**Functional**
- Upload from Chat, New Task modal and task drawer; download/preview.
- Supported: PDF, images (JPG/PNG/HEIC), XLSX/CSV, DOCX, EML.
- Extraction: text, tables, key fields (invoice number, GSTIN, amounts, dates, line items).

**Non-functional**
- Direct-to-storage uploads (browser → object store) with presigned URLs; API never streams large bodies.
- Size limit (e.g., 25 MB), MIME sniffing, malware scan before use.
- Files isolated per company; private by default; short-lived download URLs.

## 3. Tech stack

| Concern | Choice |
| --- | --- |
| Storage interface | `StorageBackend` abstraction: **local disk** in dev (no extra RAM), **S3-compatible** in prod (AWS S3 `ap-south-1` or Cloudflare R2) via `aioboto3` |
| Local S3 (optional) | **MinIO** or **Garage** in a container only when testing presigned flows |
| Upload UI | Native input + drag-drop (existing); progress via XHR/fetch |
| Malware scan | **ClamAV** (prod, async job) |
| PDF/text | **pypdf** / **pdfplumber**; **openpyxl** / **pandas** for sheets; **python-docx** |
| OCR / understanding | Send PDFs/images directly to a vision-capable LLM (Claude PDF support) for extraction; Tesseract/docling only as fallback (docling is RAM-heavy) |

## 4. Architecture

```
Browser → POST /attachments/presign {name,size,mime} → {uploadUrl, attachmentId}
Browser → PUT uploadUrl (direct to storage)
Browser → POST /attachments/{id}/complete → status=scanning → Temporal activity: scan + extract text
Agent activity → AttachmentService.get_content(id) → text/tables or raw bytes for vision model
```

Storage key: `{companyId}/{yyyy}/{mm}/{attachmentId}/{safeName}`.

## 5. Implementation steps

1. `attachments` table (status: uploading/scanning/ready/rejected), storage backends, presign endpoints.
2. Frontend upload component with progress; replace metadata-only attachments.
3. Processing activity: MIME check, scan (stub locally), text extraction, page thumbnails (optional).
4. Expose to agent tools: `read_attachment`, `extract_invoice` (a step of the Phase 09 runtime).
5. Indian invoice specifics: GSTIN validation (checksum), HSN codes, CGST/SGST/IGST split, amount-in-words check.
6. Retention policy setting per company.

## 6. Testing and definition of done

- Unit: storage backends (local + moto for S3), MIME validation, GSTIN checksum.
- Golden-file extraction tests on sample invoices (anonymised).
- E2E: upload a PDF in chat → task created → fields shown in drawer.

## 7. Dependencies and prerequisites

- Phase 06; Phase 09 for AI extraction; cloud bucket for staging.

## 8. Scalability and extensions

- CDN for previews; lifecycle rules to cold storage.
- Full-text + semantic search over documents (`pgvector`, Postgres FTS).
- Email ingestion (Phase 12) and folder watch (Phase 13) feed the same pipeline.
