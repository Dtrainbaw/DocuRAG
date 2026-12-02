"""Decode source pages and build stable, version-scoped evidence records."""
import hashlib
import re
from pathlib import PurePath


def digest(value):
    if isinstance(value, str):
        value = value.encode()
    return hashlib.sha256(value).hexdigest()


def validate_name(name):
    if not name or len(name) > 160 or re.search(r'[\\/:\x00-\x1f]', name) or name in {".", ".."}:
        raise ValueError("invalid source filename")
    if PurePath(name).suffix.lower() not in {".md", ".pdf"}:
        raise ValueError("expected Markdown or text PDF")


def pages(name, raw):
    if name.lower().endswith(".md"):
        return [(None, raw.decode("utf-8-sig"))]
    import pymupdf
    try:
        with pymupdf.open(stream=raw, filetype="pdf") as doc:
            if doc.needs_pass or len(doc) > 300:
                raise ValueError("encrypted PDF or page limit exceeded")
            return [(n + 1, page.get_text(sort=True)) for n, page in enumerate(doc)]
    except Exception as exc:
        raise ValueError("cannot extract PDF pages") from exc


def sections(text):
    label, body, fence = "", [], None
    for line in text.splitlines():
        marker = re.match(r"^\s*(`{3,}|~{3,})", line)
        if marker and fence is None:
            fence = marker[1]
        elif marker and marker[1].startswith(fence or " "):
            fence = None
        elif not fence and re.match(r"^#{1,6}\s+", line):
            if body:
                yield label, "\n".join(body)
            label, body = line.lstrip("# ").strip(), []
        body.append(line)
    if body:
        yield label, "\n".join(body)


def windows(text, size, overlap, structured):
    start = 0
    while start < len(text):
        end = min(len(text), start + size)
        if structured and end < len(text):
            # Prefer whole paragraphs, then complete lines, then a hard boundary.
            for separator in ("\n\n", "\n", "。", " "):
                stop = text.rfind(separator, start + max(size // 2, overlap), end)
                if stop >= 0:
                    end = stop + len(separator)
                    break
        part = text[start:end].strip()
        if part:
            yield part
        if end >= len(text):
            break
        start = end - overlap


def chunks(name, raw, strategy, size, overlap):
    validate_name(name)
    if strategy not in {"fixed", "section"} or not 0 <= overlap < size or size < 32:
        raise ValueError("invalid chunk configuration")
    doc = digest(name)
    version = digest(f"v1/{strategy}/{size}/{overlap}/{digest(raw)}")
    records = []
    title = name
    for page, text in pages(name, raw):
        text = text.replace("\r\n", "\n").replace("\x00", "").strip()
        if not records and text.startswith("# "):
            title = text.splitlines()[0][2:].strip()
        for section, body in sections(text) if strategy == "section" else [("", text)]:
            for content in windows(body, size, overlap, strategy == "section"):
                records.append(dict(document_id=doc, document_version=version, source=name,
                                    chunk_id=digest(f"{doc}/{version}/{len(records)}"),
                                    title=title, section=section, page_number=page,
                                    content=content, content_hash=digest(content)))
    if not records:
        raise ValueError("no extractable text")
    return records
