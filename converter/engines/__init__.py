"""Puts the engines behind one door. To add a format, add it to `formats.py`,
teach `detect.py` to spot it, and list it in the engine that handles it."""
from __future__ import annotations

from pathlib import Path

from ..core import ConversionError, Target
from . import archives, av, data, documents, fonts, images, models, subtitles

ENGINES = (images, av, data, subtitles, archives, fonts, models, documents)


def targets(path: Path, fmt: str) -> dict[str, tuple[Target, object]]:
    """Everything this file can become: id -> (target, engine). Lossless first."""
    found: dict[str, tuple[Target, object]] = {}
    problem = None
    for engine in ENGINES:
        try:
            for t in engine.targets(path, fmt):
                if t.id not in found or t.lossless and not found[t.id][0].lossless:
                    found[t.id] = (t, engine)
        except ConversionError as e:
            problem = problem or e
    if problem and not found:
        raise problem
    return dict(sorted(found.items(), key=lambda kv: not kv[1][0].lossless))
