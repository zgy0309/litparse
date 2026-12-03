"""litparse - page-anchored literature PDF parsing.

Public surface:

    from litparse import pipeline
    result = pipeline.parse("paper.pdf")
    result.doc.sections, result.doc.tables, result.doc.audit

Command line: ``litparse parse paper.pdf --out out/`` or, inside the harness,
``litparse case /input/case.json --out /app/output``.
"""

__version__ = "1.0.0"

from .model import Block, Document, Line, Page, Rect, Word  # noqa: F401
from .pipeline import ParseOptions, ParseResult, parse  # noqa: F401

__all__ = ["Block", "Document", "Line", "Page", "Rect", "Word", "ParseOptions",
           "ParseResult", "parse", "__version__"]
