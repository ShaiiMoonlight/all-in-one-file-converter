"""3D models. STL is bare triangles, so it can move to other formats exactly."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import trimesh

from ..core import ConversionError, Target

MODELS = ("stl", "obj", "ply", "glb", "off", "3mf")


def _load(path: Path, fmt: str) -> trimesh.Trimesh:
    try:
        mesh = trimesh.load(path, file_type=fmt, process=False, force="mesh")
    except Exception as e:  # trimesh's readers raise all sorts of things on bad files
        raise ConversionError(f"This 3D model couldn't be read: {e}") from e
    if not isinstance(mesh, trimesh.Trimesh) or not len(mesh.faces):
        raise ConversionError("This 3D model has no surfaces to convert.")
    return mesh


def _has_colour(path: Path) -> bool:
    """Some programs hide colours in the spare bytes of a binary STL."""
    size = path.stat().st_size
    with open(path, "rb") as f:
        head = f.read(84)
        if len(head) < 84:
            return False
        count = int.from_bytes(head[80:84], "little")
        if size != 84 + 50 * count:
            return False
        data = np.frombuffer(f.read(), np.uint8).reshape(count, 50)
    return bool(data[:, 48:].any())


def targets(path: Path, fmt: str) -> list[Target]:
    if fmt not in MODELS:
        return []
    _load(path, fmt)
    if fmt == "stl" and not _has_colour(path):
        return [Target(t, True, "Every triangle kept") for t in MODELS if t != fmt]
    note = "Shape kept; materials, colours or part names may be dropped"
    return [Target(t, False, note) for t in MODELS if t != fmt]


def convert(src: Path, fmt: str, target: str, outdir: Path) -> list[Path]:
    out = outdir / f"out.{target}"
    mesh = _load(src, fmt)
    if target == "obj":
        data = mesh.export(file_type="obj", digits=17, include_normals=False)
    elif target == "off":
        data = mesh.export(file_type="off", digits=17)
    else:
        data = mesh.export(file_type=target)
    out.write_bytes(data.encode() if isinstance(data, str) else data)
    return [out]


def verify(src: Path, fmt: str, target: str, outs: list[Path]) -> bool:
    a, b = (_load(p, f).triangles.astype(np.float32)
            for p, f in ((src, fmt), (outs[0], target)))
    return a.shape == b.shape and np.array_equal(a, b)
