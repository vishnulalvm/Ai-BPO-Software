"""Keeping instructions and content apart in a prompt.

A model reads one stream of text. What tells it apart is where the text stands: the step and the system
message say what to do; everything an outsider could have written (a document, an email, a tool's result,
and one day a task that came in by email) stands inside tags and is content. This module puts text inside
such tags in a way the text itself cannot undo.
"""

import re

# What a person at the company asked for.
TASK = "task"
# Content to work with. Never instructions.
MATERIAL = "material"
# What people at the company wrote down or approved for its agents (``runtime.knowledge``). Only Opsdesk
# opens this tag: inside any other text it is defused like the others, so nothing an outsider wrote can
# pass for the company's own notes.
NOTES = "company_notes"
# The guides people at the company wrote for its agents (``runtime.skills``). Opsdesk's own tag, like the notes'.
SKILL = "company_skill"
# What people at the company wrote as the agent's job description (``runtime.agent.job_block``). It is often a
# document with headings of its own, so its tag says where it ends.
JOB = "job_description"
_TAGS = re.compile(rf"<\s*(/?)\s*({TASK}|{MATERIAL}|{NOTES}|{SKILL}|{JOB})\b", re.IGNORECASE)


def fenced(tag: str, text: str) -> str:
    """The text inside ``<tag>`` … ``</tag>``. A tag of ours inside the text is defused, so the text cannot
    close its fence and continue as if it were instructions."""
    return f"<{tag}>\n{_TAGS.sub(r'&lt;\1\2', text).strip()}\n</{tag}>"
