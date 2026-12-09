import argparse
import json
from pathlib import Path
from typing import Any

from praxis_core.audit import AuditExportSigner


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Verify a signed Praxis audit export")
    parser.add_argument("export", type=Path, help="Path to the exported JSON document")
    parser.add_argument(
        "--trusted-public-key",
        required=True,
        help="Pinned base64 Ed25519 public key from a trusted external record",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        document: Any = json.loads(args.export.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(f"Unable to read audit export: {exc}")
        return 2
    if not isinstance(document, dict):
        print("Invalid audit export: top-level JSON value must be an object")
        return 2
    if not AuditExportSigner.verify(
        document,
        trusted_public_key=args.trusted_public_key,
    ):
        print("INVALID: signature, digest, or trusted public key check failed")
        return 1
    print("VALID: signed audit export matches the trusted public key")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
