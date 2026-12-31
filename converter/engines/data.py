"""JSON, JSON Lines, YAML, TOML, CSV, TSV and XML.

Whether a target is lossless depends on the actual contents, so each target is
tried: write it, read it back, and compare every value and type.
"""
from __future__ import annotations

import csv
import io
import json
import re
import tomllib
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.etree import ElementTree as ET

import openpyxl
import tomli_w
import yaml

from ..core import ConversionError, Target, read_text

SOURCES = ("json", "jsonl", "yaml", "toml", "csv", "tsv", "xml")
TARGETS = ("json", "csv", "xlsx", "yaml", "jsonl", "tsv", "toml", "xml")
MAX_NODES = 20_000_000
COMMENT = re.compile(r"(^|\s)#", re.M)

csv.field_size_limit(2**31 - 1)


class Unsupported(Exception):
    pass


# --- reading -----------------------------------------------------------------

def _json_loads(text: str, issues: set[str]):
    def pairs(items):
        d = dict(items)
        if len(d) != len(items):
            issues.add("Repeated keys are merged")
        return d

    def number(s):
        value = float(s)
        try:
            if Decimal(s) != Decimal(repr(value)):
                issues.add("Very precise numbers are rounded")
        except InvalidOperation:
            issues.add("Very large numbers are not kept")
        return value

    return json.loads(text, object_pairs_hook=pairs, parse_float=number)


class _Loader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
    issues: set[str]

    def construct_mapping(self, node, deep=False):
        keys = [k.value for k, _ in node.value if isinstance(k, yaml.ScalarNode)]
        if len(keys) != len(set(keys)):
            self.issues.add("Repeated keys are merged")
        return super().construct_mapping(node, deep)


def _yaml_loads(text: str, issues: set[str]):
    loader = _Loader(text)
    loader.issues = issues
    try:
        docs = []
        while loader.check_data():
            docs.append(loader.get_data())
    finally:
        loader.dispose()
    if COMMENT.search(text):
        issues.add("Comments are dropped")
    if re.search(r"(^|[\s\[{,])\*\S", text, re.M):
        issues.add("Shared anchors are written out in full")
    if len(docs) > 1:
        issues.add("Separate documents become one list")
        return docs
    return docs[0] if docs else None


def _count(value, seen: dict, stack: set) -> int:
    """Size once shared parts are written out; guards against alias bombs."""
    if not isinstance(value, (dict, list)):
        return 1
    key = id(value)
    if key in stack:
        raise ConversionError("This file contains itself, so it can't be written out.")
    if key not in seen:
        stack.add(key)
        items = value.values() if isinstance(value, dict) else value
        seen[key] = 1 + sum(_count(v, seen, stack) for v in items)
        stack.discard(key)
    return seen[key]


def _delimiter(text: str) -> str:
    sample = "\n".join(text.splitlines()[:20])
    try:
        return csv.Sniffer().sniff(sample, ",;\t|").delimiter
    except csv.Error:
        return ","


def _read_rows(text: str, delimiter: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))


def rows_to_value(rows: list[list[str]]):
    if len(rows) > 1:
        head = rows[0]
        if head and all(head) and len(set(head)) == len(head) and all(
                len(r) == len(head) for r in rows):
            return [dict(zip(head, r)) for r in rows[1:]]
    return rows


def _xml_value(el: ET.Element):
    out: dict = {f"@{k}": v for k, v in el.attrib.items()}
    for child in el:
        value, tag = _xml_value(child), child.tag
        if tag in out:
            if not isinstance(out[tag], list):
                out[tag] = [out[tag]]
            out[tag].append(value)
        else:
            out[tag] = value
    text = (el.text or "").strip()
    if not out:
        return text
    if text:
        out["#text"] = text
    return out


def load(path: Path, fmt: str):
    """Return (value, issues). Issues are things already lost by reading it."""
    issues: set[str] = set()
    try:
        if fmt == "xlsx":
            book = openpyxl.load_workbook(path, read_only=True)
            rows = [["" if c is None else c for c in r]
                    for r in book.worksheets[0].iter_rows(values_only=True)]
            book.close()
            return rows_to_value(rows), issues
        if fmt == "xml":
            root = ET.parse(path).getroot()
            issues.add("Comments and the order of mixed tags are not kept")
            return {root.tag: _xml_value(root)}, issues
        text = read_text(path)
        if fmt == "json":
            value = _json_loads(text, issues)
        elif fmt == "jsonl":
            value = [_json_loads(line, issues) for line in text.split("\n") if line.strip()]
        elif fmt == "yaml":
            value = _yaml_loads(text, issues)
        elif fmt == "toml":
            value = tomllib.loads(text)
            if COMMENT.search(text):
                issues.add("Comments are dropped")
        elif fmt in ("csv", "tsv"):
            value = rows_to_value(_read_rows(text, "\t" if fmt == "tsv" else _delimiter(text)))
        else:
            raise Unsupported(fmt)
        if _count(value, {}, set()) > MAX_NODES:
            raise ConversionError("This file expands to more data than can be converted safely.")
    except (ValueError, yaml.YAMLError, csv.Error, ET.ParseError, RecursionError) as e:
        raise ConversionError(
            f"This isn't valid {fmt.upper()}: {str(e).splitlines()[0][:200]}") from e
    return value, issues


# --- writing -----------------------------------------------------------------

def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, (dict, list, bool)):
        return json.dumps(v, ensure_ascii=False, default=str)
    return str(v)


def value_to_rows(value) -> list[list[str]]:
    if isinstance(value, dict):
        # A single wrapper such as {"rows": [...]} is a table too.
        inner = [v for v in value.values() if isinstance(v, list)]
        value = inner[0] if len(value) == 1 and inner else [value]
    if not isinstance(value, list):
        raise Unsupported("not a table")
    if value and all(isinstance(r, dict) for r in value):
        keys = list(dict.fromkeys(k for r in value for k in r))
        return [[_cell(k) for k in keys]] + [[_cell(r.get(k)) for k in keys] for r in value]
    if all(isinstance(r, list) for r in value):
        return [[_cell(c) for c in r] for r in value]
    raise Unsupported("not a table")


def _xml_name(key) -> str:
    name = re.sub(r"[^\w.-]", "_", str(key)) or "_"
    return name if re.match(r"[^\W\d]", name) else "_" + name


def _xml_build(el: ET.Element, value) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            if str(k).startswith("@") and not isinstance(v, (dict, list)):
                el.set(_xml_name(str(k)[1:]), _cell(v))
            elif k == "#text":
                el.text = _cell(v)
            else:
                for item in v if isinstance(v, list) else [v]:
                    _xml_build(ET.SubElement(el, _xml_name(k)), item)
    elif isinstance(value, list):
        for item in value:
            _xml_build(ET.SubElement(el, "item"), item)
    else:
        el.text = re.sub(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", _cell(value))


def _write_xlsx(rows, out: Path) -> None:
    if len(rows) > 1_048_576 or any(len(r) > 16_384 for r in rows):
        raise Unsupported("too big for one sheet")
    book = openpyxl.Workbook(write_only=True)
    sheet = book.create_sheet("Sheet1")
    for row in rows:
        cells = []
        for text in row:
            if len(text) > 32_767:
                raise Unsupported("cell too long")
            cell = openpyxl.cell.WriteOnlyCell(sheet, value=text)
            cell.data_type = "s"  # never let "=..." become a formula
            cells.append(cell)
        sheet.append(cells)
    book.save(out)


def dump(value, fmt: str, out: Path) -> None:
    try:
        if fmt == "json":
            text = json.dumps(value, ensure_ascii=False, indent=2, default=str)
        elif fmt == "jsonl":
            if not isinstance(value, list):
                raise Unsupported("not a list")
            text = "".join(json.dumps(v, ensure_ascii=False, default=str) + "\n" for v in value)
        elif fmt == "yaml":
            text = yaml.dump(value, Dumper=_NoAlias, allow_unicode=True, sort_keys=False)
        elif fmt == "toml":
            if not isinstance(value, dict):
                raise Unsupported("needs named values")
            text = tomli_w.dumps(value)
        elif fmt in ("csv", "tsv"):
            buf = io.StringIO(newline="")
            csv.writer(buf, delimiter="\t" if fmt == "tsv" else ",").writerows(value_to_rows(value))
            text = buf.getvalue()
        elif fmt == "xlsx":
            return _write_xlsx(value_to_rows(value), out)
        elif fmt == "xml":
            single = isinstance(value, dict) and len(value) == 1 and not isinstance(
                next(iter(value.values())), list)
            tag, body = next(iter(value.items())) if single else ("root", value)
            root = ET.Element(_xml_name(tag))
            _xml_build(root, body)
            ET.indent(root)
            text = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, "unicode") + "\n"
        else:
            raise Unsupported(fmt)
        out.write_bytes(text.encode("utf-8"))
    except (TypeError, ValueError, AttributeError, openpyxl.utils.exceptions.IllegalCharacterError,
            yaml.YAMLError) as e:
        raise Unsupported(str(e)) from e


class _NoAlias(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True


# --- comparing ---------------------------------------------------------------

def same(a, b) -> bool:
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return list(a) == list(b) and all(
            type(x) is type(y) for x, y in zip(a, b)) and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(map(same, a, b))
    return a == b


def _text_table(value) -> list[list[str]] | None:
    """The rows, if this is purely a table of text, else None."""
    if not isinstance(value, list) or not value:
        return None
    if all(isinstance(r, dict) for r in value):
        keys = list(value[0])
        if any(list(r) != keys for r in value):
            return None
        rows = [keys] + [list(r.values()) for r in value]
    elif all(isinstance(r, list) for r in value):
        rows = value
    else:
        return None
    return rows if all(isinstance(c, str) for r in rows for c in r) else None


def equivalent(a, b) -> bool:
    if same(a, b):
        return True
    ra, rb = _text_table(a), _text_table(b)
    return ra is not None and ra == rb


LOSS_NOTES = {
    "csv": "Numbers and nested values become plain text",
    "tsv": "Numbers and nested values become plain text",
    "xlsx": "Numbers and nested values become plain text",
    "xml": "Types become text, and some names may change",
    "toml": "Some values change type or order",
}


def targets(path: Path, fmt: str) -> list[Target]:
    if fmt not in SOURCES:
        return []
    value, issues = load(path, fmt)
    out = []
    for t in TARGETS:
        if t == fmt:
            continue
        trial = path.with_name(f"trial.{t}")
        try:
            dump(value, t, trial)
            ok = t != "xml" and equivalent(value, load(trial, t)[0])
        except (Unsupported, ConversionError):
            continue
        finally:
            trial.unlink(missing_ok=True)
        if ok and not issues:
            out.append(Target(t, True, "Every value kept"))
        else:
            notes = sorted(issues) if ok else [LOSS_NOTES.get(t, "Some values change type")]
            out.append(Target(t, False, "; ".join(notes)))
    return out


def convert(src: Path, fmt: str, target: str, outdir: Path) -> list[Path]:
    value, _ = load(src, fmt)
    out = outdir / f"out.{target}"
    try:
        dump(value, target, out)
    except Unsupported as e:
        raise ConversionError(f"This data doesn't fit in {target.upper()}: {e}") from e
    return [out]


def verify(src: Path, fmt: str, target: str, outs: list[Path]) -> bool:
    return equivalent(load(src, fmt)[0], load(outs[0], target)[0])
