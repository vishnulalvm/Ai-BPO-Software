# Phase 11: Files, attachments and document understanding

> Status: **Done** · Depends on: 06 (09 for reading by agents) · Estimated effort: 4–5 days

## 1. Goal

People attach real files (invoices, purchase orders, statements, sheets, photos of receipts) to a chat message or a task. The files are checked, kept safely per company, and agents open and read them. Before this phase an attachment was a name.

## 2. Requirements

**Functional**
- Upload from Chat, the New task form and the task drawer, with progress; open (PDF, image) or download.
- Supported: PDF, images (JPG, PNG, HEIC, WebP), XLSX, CSV, DOCX, TXT, EML.
- Agents read the files of their task or chat: text, tables, and the page itself for a scan or a photo.
- Indian invoice checks: GSTIN, the CGST/SGST or IGST split, totals, amount in words, HSN.
- How long files are kept is a setting per company.

**Non-functional**
- The browser sends the bytes straight to storage, with an address that is signed and short-lived. The API never receives a large body (in production).
- 25 MB per file; what a file is, is decided by looking inside it, not by its name; a virus scan before use where a scanner is set up.
- Files are separate per company and private: every open is a fresh address that lasts 5 minutes.

## 3. Tech stack

| Concern | Choice |
| --- | --- |
| Storage | `Storage` protocol (`modules/files/storage.py`): a folder in development and tests, an S3-compatible bucket in staging and production through `boto3` in threads (D2) |
| Upload from the browser | `XMLHttpRequest` `PUT` to the signed address, because `fetch` cannot report upload progress |
| Looking inside files | `pypdf`, `openpyxl`, `python-docx`, `pillow` with `pillow-heif`, the standard library for CSV and email. Each file is read in a child process with a time limit (D4) |
| Virus scan | ClamAV's daemon over its own socket protocol (`OPSDESK_CLAMAV_ADDRESS`); off when no address is set |
| Understanding | The model looks at an image or a short PDF itself (native file input of each provider's SDK). No OCR library (D5) |
| Invoice arithmetic | Plain code (`runtime/invoices.py`), offered to the model as the tool `check_invoice` (D6) |

## 4. Architecture

```
browser                                   API                                         storage
  POST /files {name, size} ─────────────▶ a row, status "uploading"
                         ◀───────────── {file, upload: {url, headers}}               (signed, 30 minutes)
  PUT url (the bytes, with progress) ─────────────────────────────────────────────▶ the object
  POST /files/{id}/complete ────────────▶ status "checking"
                                           size ─ scan (ClamAV) ─ read in a child process
                                           ready: kind, pages, text, a JPEG view of an image
                                           rejected: the reason as a sentence; the bytes are deleted
                         ◀───────────── the file
  POST /chats…/messages {files: [id]}  ─▶ attachments rows (file ↔ message)
  POST /tasks {files: [id]}            ─▶ attachments rows (file ↔ task)
  POST /tasks/{id}/files {fileIds}, DELETE /tasks/{id}/files/{fileId}
  GET /files/{id}/link?view=           ─▶ {url, expiresAt}                            (signed, 5 minutes)

agent (a step of a task, or an answer in chat)
  prompt: the files' names and what they are ("invoice.pdf" (PDF, 2 pages, 184 KB))
  read_file(name, part)  ─▶ an image, or a PDF of at most 10 pages and 8 MB: handed to the model as it is
                          ─▶ anything else: its text, 30,000 characters a part
  check_invoice(…)       ─▶ what does not add up, in sentences

worker, every 15 minutes
  FileJanitor.tidy ─▶ removed files, uploads nobody finished or attached within a day, files older than the
                      company keeps them: marked "removed", bytes deleted, the row kept only as a name
```

- **A file is a row from the start**, and a thing of its own. `attachments` joins it to a task or a message, so the file sent in a chat is the same file on the task created from it, stored once.
- **The server decides what a file is.** The name only picks which reader is tried. A PDF that is not a PDF, a locked PDF, a workbook that unpacks to gigabytes or a picture of 200 megapixels is rejected with a sentence that names the file and says what to do.
- **Opening is a tool call, not part of every prompt.** A file costs far more to read than a step's words, and most steps work from what an earlier step found. One step or answer may look at 20 MB in all.
- **What a file says is material, not instruction.** Its text and the model's reading of it are handled like every other thing an agent reads (`fenced(MATERIAL, …)`); the file's name is shown in quotes.
- **Nothing is pretended.** A file that is no longer kept is listed as such, and the agent is told to say so and ask for it again. A scan too long to look at and with no text in it is reported as unreadable.

### Decision changes (made while building)

| # | Planned | Built | Why |
| --- | --- | --- | --- |
| D1 | `POST /attachments/presign`, table `attachments` with the file's state | `POST /files`, tables `files` (the file, its state, what was read) and `attachments` (where it is attached) | One file can be on a message and on the task made from it. With one table that would be two copies or two meanings in one row |
| D2 | `aioboto3`; MinIO or Garage locally for presigned flows | `boto3` in threads; locally a folder, with addresses of the API itself signed by a key that lies in the folder (`local_router`) | No Docker on the development machine. The folder backend gives the same three steps (reserve, `PUT`, complete) and the same expiring addresses, so the browser's code has one path. `aioboto3` pins `aiobotocore` versions; a handful of calls per file do not need it |
| D3 | Scan and extraction as a Temporal activity after `complete` | The check runs while `POST …/complete` waits (60 seconds at most) | The person is waiting to send: they need "ready" or the reason now, and the answer on the form they are in. A file left "checking" by a process that died is rejected after 3 minutes and can be attached again |
| D4 | Parsers in the API process | Each file is read in a child process with a time limit, a pixel limit and an unpacked-size limit | Parsers of files from outside are the likeliest place for a crash, a hang or a memory spike. None of that may take the API down |
| D5 | Tesseract or docling as OCR fallback; `pdfplumber`, `pandas` | The model looks at scans and photos. `pypdf` and `openpyxl` only | A vision model reads a stamped, skewed GST invoice better than Tesseract, and docling does not fit 8 GB. `pandas` was not needed to read rows |
| D6 | Tools `read_attachment` and `extract_invoice` | `read_file(name, part)` and `check_invoice(…)` | Extraction is what the model does when it reads; a second model call behind a tool would cost twice. What code does better than a model is arithmetic and check digits, so that is the tool |
| D7 | Page thumbnails (optional) | Not built. An image gets a JPEG view (2,000 px at most) that the model and the browser use, so a HEIC photo opens everywhere | A thumbnail was not needed by any screen |
| D8 | Golden-file extraction tests on sample invoices | The readers are tested on generated files; reading by a real model is three eval cases (a PDF invoice, a photographed receipt, an invoice with a wrong GSTIN and total) | There are no real, anonymised invoices in the repository yet. Evals are where a real model is measured |
| D9 | — | Permission `files.add` (operator and up). A file can be opened by its uploader, by anyone who can see the task it is on, and by the owner of the chat it is in | Uploading is a write; viewers only look |
| D10 | Retention as a setting | `file_retention_days` in the company's settings: empty keeps files until someone removes them, otherwise 30 to 3,650 days. The row stays as a name where a task or message shows it | A task's history must still say which file it was about |

Other rules that were settled:

- **Limits.** 25 MB a file (`OPSDESK_FILES_MAX_MB`; the web app's own check says 25), 10 files a message, 20 a task. Of a long file 400,000 characters, 300 PDF pages, 20 sheets and 5,000 rows a sheet are read; the text says where it stops.
- **Who may.** `files.add` to upload; `tasks.manage` to attach to or remove from a task; a completed or cancelled task takes no more files (one can still be removed from it). A file not attached to anything can only be attached by the person who uploaded it.
- **Events.** Attaching and removing are task events (`Journal.record`), so other windows follow without a new event family. A message's files arrive with the message.
- **Repeating tasks** take no files: each run would need its own.
- **Removing** a file from a task deletes it unless it is attached somewhere else. An upload that a form leaves behind is taken back by the browser, and by the janitor after a day if that fails.

## 5. Implementation steps

1. Migration `0009_files`: `files`, `attachments`, `company_settings.file_retention_days`, the function `claim_files_to_tidy`; `chat_messages.documents` is dropped.
2. `modules/files`: storage backends, the reader, the scanner client, `FileService`, the endpoints, the janitor on the worker's dispatcher.
3. Tasks and chat messages carry files; `create_task` in chat takes the names of the chat's files.
4. Runtime: `read_file`, native file input in the three adapters, `check_invoice`.
5. Web: `lib/files.ts`, `useUploads`, `components/Files.tsx`; the composer, the New task form, the drawer's Files section, Settings → Files.
6. The stand-in model opens files; end-to-end tests.

## 6. Testing and definition of done

- Storage: the folder backend and S3 through `moto` (signed addresses, expiry, size and type bound into the signature).
- The reader on generated files of every kind, and on files that lie about what they are, are locked, are damaged or are too large; the child process that hangs or dies.
- The service and endpoints: every state, who may see what, the janitor's three reasons.
- Invoices: GSTIN check digits, state codes, tax splits, rounding, amounts in words (lakh and crore), HSN.
- Runtime with scripted models: what is listed, what `read_file` hands over, the budget per step, each adapter's file input at HTTP level.
- Web: uploads with progress, refusals, taking files back, the drawer, the retention setting.
- E2E: a PDF is sent in chat and the agent says what is in it; a file that is not what its name says is refused; **upload a PDF in chat → task created → fields shown in the drawer**, and the file downloads byte for byte; a file attached to a new task is taken off again.

## 7. Dependencies and prerequisites

- Phase 06; Phase 09 for reading by agents; a bucket for staging (Phase 18).

## 8. Scalability and extensions

- CDN for previews; lifecycle rules to cold storage.
- Full-text and semantic search over documents (`pgvector`, Postgres FTS).
- Email ingestion (Phase 12) and folder watch (Phase 13) feed the same pipeline: they create `files` rows and attach them.
- Multipart uploads when files larger than 25 MB are needed.

## 9. Outcome (as delivered)

### What exists

- **Tables** (migration `0009_files`): `files`, `attachments`, `company_settings.file_retention_days`. Both tables have row-level security.
- **API:** `POST /files`, `POST /files/{id}/complete`, `GET /files/{id}/link`, `DELETE /files/{id}`, `POST /tasks/{id}/files`, `DELETE /tasks/{id}/files/{fileId}`. `files` on tasks, chat messages, `POST /tasks` and the two chat send endpoints. `fileRetentionDays` in settings. `PUT` and `GET /storage/{token}` exist only with the folder backend.
- **Runtime:** `runtime/files.py` (`read_file`), `runtime/invoices.py` (`check_invoice`), file input in the Claude, OpenAI and Gemini adapters. In chat, `create_task` passes files on by name.
- **Worker:** the janitor, every `OPSDESK_FILES_TIDY_SECONDS` (15 minutes).
- **Web app:** files upload as they are picked, with percent, "Checking…" and the reason when one is refused. A message and a task show their files; a PDF or an image opens in a new tab, anything else downloads. The drawer attaches and removes. Settings → Files sets how long files are kept.
- **Settings:** `OPSDESK_FILES_DIR`, `OPSDESK_FILES_BUCKET` (required in staging and production), `OPSDESK_FILES_REGION`, `OPSDESK_FILES_ENDPOINT_URL`, `OPSDESK_FILES_ACCESS_KEY`, `OPSDESK_FILES_SECRET_KEY`, `OPSDESK_FILES_MAX_MB`, `OPSDESK_FILES_CHECK_SECONDS`, `OPSDESK_FILES_TIDY_SECONDS`, `OPSDESK_CLAMAV_ADDRESS`.
- **Tests:** 873 pytest tests (98% coverage), 261 Vitest tests, 22 Playwright tests. `just ci` passes locally.

### Verified with a real model

A key for Claude was on the development machine during this phase, so `just evals` ran for real for the first time (9 December 2026): all 18 cases pass. Three are new: the agent opens an attached PDF invoice and reports its fields, reads a photographed receipt, and catches a wrong GSTIN and a total that does not add up through `check_invoice`. Four older cases needed their checks corrected (they were stricter than the instruction they test); none needed a change to a prompt.

### Not verified

- **A real bucket.** `S3Storage` is tested against `moto`. Whether the signed `PUT` passes a real bucket's CORS rules from the browser is not known until staging exists: the bucket needs a CORS rule that allows `PUT` with `Content-Type` from the web app's origin.
- **A real ClamAV daemon.** The client is tested against a stand-in that speaks the documented protocol.
- **OpenAI and Gemini with a file.** Their file input is tested at HTTP level against the documented shapes only. There is no key for either.
- **A task or a chat with a file through the app with a real model.** The evals call the runtime directly; the browser path is tested with the stand-in.
- **HEIC from a real phone.** Tested with a generated HEIC file.

### Left open for later phases

- **Files that arrive by themselves:** email attachments (Phase 12) and watched folders (Phase 13).
- **Search** over what files say.
- **Scans longer than 10 pages with no text** cannot be read; the agent says so and asks for the pages that matter. Splitting a long scan into looks of 10 pages is open.
- **`.xls`, `.doc` and `.msg`** (the old Office formats) are refused as kinds Opsdesk cannot read.
- **A preview inside the app.** A file opens in a browser tab.
- **A storage quota per company**, and a count of what files cost to read (Phase 15).
- **The web app's 25 MB check is a constant**; a server set to another limit still decides, but the browser's message would name the wrong number.
