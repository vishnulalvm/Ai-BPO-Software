# Phase 28: Files that agents create

> Status: **In progress** · Depends on: 09 (agent runtime), 10 (chat), 11 (files), 12 (Gmail), 14 (approvals), 27 (hierarchy) · Asked for by the owner on 24 December 2026

## 1. Goal

An agent can hand over its work as a file: an Excel workbook, a PDF, a Word document or a text file. A person taps the file and reads it inside Opsdesk, in a viewer made for that kind of file. Nothing is edited there.

## 2. What the owner decided

| Question | Decision |
| --- | --- |
| Where files are created | In tasks and in every chat, also in a chat with the Opsdesk assistant |
| In the viewer | View and download. No editing |
| Sending a created file by email | In this phase: an agent attaches a file it created to an email, which goes out by the same approval as every email |
| Languages in a PDF | English and ₹. For another script the agent is told to make a Word file |

## 3. The rules

- Creating a file changes nothing outside Opsdesk, so it needs no approval. Sending it does, as before.
- A file an agent created is a file like any other: a `files` row, the same check (size, virus scan, the reader in a process of its own), the same storage, the same retention, `read_file` opens it. `files.made` says that an agent or the assistant created it, `files.agent_id` which agent.
- The model gives the content, never the file's bytes, and never code. Opsdesk writes the file (`modules/files/writers`).
- Cells are values, never formulas, whatever the text begins with. Totals are worked out by Opsdesk, not by the model.
- A step that runs again, or an agent that corrects its file, writes under the same name: the new file takes the old one's place. A file a person attached is never replaced: the agent's file then gets another name ("quote (2).pdf").
- In a task the file is on the task. In a chat it is with the answer, and belongs to the person the answer is for.
- When a part of a split task reports, the files it created go onto the main task, so the lead can read and send them.
- Only an action step and a chat answer can create files. A message step can attach the files that agents created on its task, and no others: a file a person attached is never sent out by an agent.
- The model that reads a chat message first (`runtime/economy.py`) does not have these tools: it hands over.

## 4. What the model calls

`create_document`: `name` (ending in .pdf, .docx or .txt), `title`, `text` in Markdown (headings, paragraphs, bold, italic, lists, tables). Images, links to files and HTML are not taken over; they are written as words.

`create_spreadsheet`: `name` (ending in .xlsx), `sheets`, each with `name`, `columns` (`title`, `kind`: text, number, rupees, percent, date, and `total`: whether Opsdesk adds the column up in a last row) and `rows` (lists of texts). The total is chosen per column, because a sum of quantities can make sense where a sum of rates does not. A cell that is not what its column holds ("to come" among amounts) is kept as text, left out of the total, and the agent is told.

Limits: 5 files per step or answer, 5 sheets, 40 columns, 2,000 rows in all, 100,000 characters of text. What one answer of a model can hold is less: about 300 rows, which the tool says. An answer that is cut off in the middle of a file saves nothing, and the model is told to do it again with less: half a list of rows can look like a whole one.

So that a long file can be written, one model call may take 4 minutes (`OPSDESK_AI_TIMEOUT_SECONDS`, was 2) and a chat answer 4 minutes (was 3) and 16,000 tokens (was 4,000; the model that reads first keeps 4,000).

## 5. The shared shapes

**Database** (migration `0027_agent_documents.py`): `files.made boolean not null default false`, `files.agent_id uuid null` (agents, on delete set null), `message_drafts.file_ids uuid[] not null default '{}'`.

**API**: `FileOut` gains `made: bool` and `agentId: uuid | null`. `ChatMessageOut.files` is filled for answers too.

`GET /files/{id}/preview` answers what a sheet, a document, a text file or an email holds, as data that the browser draws. PDFs and images have no preview: the viewer fetches the file itself (`GET /files/{id}/link?view=true`).

```
FilePreview
  kind     "sheet" | "document" | "text"
  sheets   [SheetPreview]     for a workbook or a CSV
  blocks   [BlockPreview]     for a Word document
  text     string | null      for a text file or an email
  more     bool               whether the file holds more than is shown

SheetPreview
  name     string
  rows     [[string]]         as the workbook shows them (₹1,25,000.00, 24 Dec 2026), at most 1,000 rows of 50 columns
  header   int                how many of the first rows are headings
  numeric  [int]              the columns (from 0) that hold numbers: shown to the right
  total    bool               whether the last row is a total
  more     bool

BlockPreview
  kind     "heading" | "paragraph" | "item" | "table"
  level    int                heading 1 to 6; item 0 and up, by how deep it stands; else 0
  ordered  bool               for an item: numbered
  runs     [{text, bold, italic}]
  rows     [[string]]         for a table; the first row is its heading
```

409 when the file is not ready or no longer kept, 422 `no-preview` for a PDF or an image. Who may see it is `FileService.visible`, as for the link.

## 6. The viewers

One overlay (`components/FileViewer.tsx`), opened by tapping any file (`FileCard`) and shown over whatever is open: the whole screen on a phone, a large window on a computer. At its top the file's name, what it is, Download and Close. In it, by kind:

| Kind | Viewer |
| --- | --- |
| PDF | Its pages, drawn with pdf.js, one below the other, with zoom and "page 2 of 5" |
| Excel, CSV | A grid with row numbers and column letters, headings that stay in view, and the sheets as tabs |
| Word | A page of text: headings, lists, tables |
| Text, email | The text, with its line breaks |
| Image | The image, fitted, and at its own size on a tap |

It shows files people attached in the same way. pdf.js is loaded when a PDF is opened, not before. The bytes of a PDF or an image are fetched and shown from memory: no page of another site is put in a frame, and the desktop app's content security policy needs no new site.

## 7. Email

The message step's answer gains `attach`: names of files that agents created on this task. They are put into the Gmail draft, so what a person approves is what is sent. The request to approve names them, and so does the draft in the task's result. The ids are kept in `message_drafts.file_ids`. When a named file cannot be attached, or was removed or replaced after the message was written, the step says so and Opsdesk does not send the message: a person does. At most 10 files and 20 MB go with one email (`runtime/enclosures.py` says why).

A yes to an email now counts for that email with those files only. Before, it counted for any email of the step to the same address (`covers` in `modules/approvals/rules.py`). As before, a yes at an approval step of the workflow that stands right before the message covers the whole step: that person has not seen the message or its files.

## 8. Left out

- Editing a file, and letting an agent change a file that a person attached.
- Letterheads, logos, templates and charts.
- PDFs in Indian scripts.
- Saving a created file in Google Drive or a shared folder of the office computer.
- PowerPoint.

## 9. What must be shown to work

- [x] A task's step creates each of the four kinds, and each opens in its viewer (Playwright, in Chromium; looked at on a computer's and a phone's size)
- [x] A step that runs twice leaves one file, and a person's file is never replaced
- [x] A cell that begins with "=" is text
- [x] An answer in a chat, by an agent and by the assistant, carries its file
- [x] A part's file reaches the main task
- [x] An email goes out with its file only after approval (against the stand-in for Gmail)
- [x] A person of another company cannot preview a file, nor a member who may not see the chat it is in
- [ ] Tried with a real model: the owner does this
- [ ] An email with a file through a real Gmail account

## 10. Still open

- **A real bucket** needs a CORS rule that allows `GET` as well as `PUT` from the web app's origins: the viewer fetches PDFs and images itself.
- **The web server** of staging and production must serve `.mjs` files as JavaScript, or no PDF is shown (Phase 18).
- **Not tried:** the created files in Microsoft Excel and Word (they were opened with `openpyxl`, `python-docx` and `pypdf`, and the PDF and the Word file in the Mac's previewer), a scanned PDF, a photo from a phone in the viewer, and the viewer in the built desktop app.
- **PDFs people attach** in Chinese, Japanese or Korean without their fonts may show wrong characters.
