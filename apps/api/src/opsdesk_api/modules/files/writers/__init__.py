"""Writing the files that agents create: a workbook, a PDF, a Word document, a text file.

A model gives the content (``marks``: Markdown; ``workbook``: rows of texts) and never a file's bytes, so
what is in the file is decided here. Nothing in it is fetched, run or worked out later: pictures and HTML
are words, cells are values. Each writer is a plain function from content to bytes.
"""


class UnwritableError(ValueError):
    """The content cannot become this kind of file. ``str()`` is a sentence that says what to do."""
