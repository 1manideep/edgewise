"""What both sides are told. The system prompt is the same on both, word for word; only the way each
side gets at the notes differs: the folder side has tools, the Edgewise side is handed a brief."""

from __future__ import annotations

from typing import Final

SYSTEM_PROMPT: Final = (
    "You answer questions about one person's notes: tickets, decisions, people, documents and commits. "
    "Base your answer only on what the notes show. If you cannot see what the question needs, say so. If "
    "the notes have no such thing, say so. Reply in one or two sentences, and name the items your answer "
    "rests on by their ids (a ticket key such as QRY-12, a decision id such as D-104, a document path, a "
    "commit sha, or a person's handle)."
)

FOLDER_HINT: Final = "The notes are in a folder. Use the tools to list, search and read it."

BRIEF_HEAD: Final = "Evidence from the notes for this question (A -TYPE-> B: A links to B):"


def folder_system(base: str = SYSTEM_PROMPT) -> str:
    return f"{base}\n\n{FOLDER_HINT}"


def brief_user_message(question: str, brief_text: str) -> str:
    """The Edgewise side's one user message: the question, then the brief that was built for it."""
    return f"{question}\n\n{BRIEF_HEAD}\n{brief_text}"
