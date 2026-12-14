#!/usr/bin/env python3
"""Read-only validation for a Markdown note before or after publication."""
from __future__ import annotations
import argparse, hashlib, json, re, sys
from pathlib import Path

def validate(path: Path, expected_sha256: str | None = None) -> dict[str, object]:
    if path.is_symlink():
        raise ValueError("refusing a symbolic link")
    if not path.is_file():
        raise ValueError("path is not a regular file")
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256.lower():
        raise ValueError("SHA-256 does not match the expected value")
    if b"\x00" in raw:
        raise ValueError("file contains NUL bytes; UTF-16 or binary data is not accepted")
    try:
        # Decode a UTF-8 BOM for syntax checks while retaining its original
        # bytes in the whole-file SHA-256 reported above.
        text = raw.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError(f"file is not valid UTF-8 at byte {exc.start}") from exc
    if "\ufffd" in text:
        raise ValueError("file contains the Unicode replacement character")
    body = text
    lines = text.splitlines(keepends=True)
    frontmatter_bytes = 0
    if lines and lines[0].strip() == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].strip() in ("---", "...")), None)
        if end is None:
            raise ValueError("frontmatter is not closed")
        frontmatter_bytes = (3 if raw.startswith(b"\xef\xbb\xbf") else 0) + len("".join(lines[:end + 1]).encode("utf-8"))
        body = "".join(lines[end + 1:])
    if not body.strip():
        raise ValueError("Markdown body is empty or contains frontmatter only")
    encoded_body = body.encode("utf-8")
    return {"path": str(path), "bytes": len(raw), "sha256": digest,
            "frontmatter_bytes": frontmatter_bytes, "body_bytes": len(encoded_body),
            "body_sha256": hashlib.sha256(encoded_body).hexdigest(),
            "valid_utf8": True, "body_nonempty": True}

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="Markdown note to inspect without modifying it")
    parser.add_argument("--sha256", help="require this SHA-256 for the complete file")
    parser.add_argument("--json", action="store_true", help="emit a JSON result")
    args = parser.parse_args()
    if args.sha256 is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", args.sha256):
        parser.error("--sha256 must contain exactly 64 hexadecimal characters")
    try:
        result = validate(args.path, args.sha256)
    except (OSError, ValueError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            print(f"check_note: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"ok": True, **result}, ensure_ascii=False) if args.json else
          f"OK UTF-8 body={result['body_bytes']} bytes sha256={result['sha256']}")
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
