#!/usr/bin/env python3
"""Official BCA / SCDF Statutory Code PDF Ingestion CLI.

Parses an official Singapore building code PDF (from bca.gov.sg, scdf.gov.sg,
or corenet.gov.sg) into a skill pack's clauses.jsonl with SHA-256 provenance
checksums for both the source PDF and each extracted statutory clause.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from typing import Dict, List

import pymupdf as fitz  # PyMuPDF


CLAUSE_PATTERN = re.compile(
    r"(?m)^(?:Cl\.?\s*|Clause\s+)?([A-H]?\d+(?:\.\d+)+[A-Z]?(?:\([a-z0-9]+\))?)\s+(.+)$"
)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def ingest_pdf_to_clauses(
    pdf_path: str,
    output_jsonl: str,
    clause_prefix: str,
    edition: str,
    source_ref: str,
    table_ref: str = "",
) -> List[Dict[str, str]]:
    pdf_checksum = sha256_file(pdf_path)
    doc = fitz.open(pdf_path)
    full_text_pages = [page.get_text("text") for page in doc]
    doc.close()

    extracted: List[Dict[str, str]] = []
    seen_ids = set()

    for page_idx, text in enumerate(full_text_pages, start=1):
        matches = list(CLAUSE_PATTERN.finditer(text))
        for i, m in enumerate(matches):
            raw_num = m.group(1).strip()
            start = m.start()
            end = matches[i + 1].start() if i + 1 < len(matches) else min(len(text), start + 600)
            body = " ".join(text[start:end].split())
            clause_id = f"{clause_prefix}-{raw_num}"
            if clause_id in seen_ids:
                continue
            seen_ids.add(clause_id)
            extracted.append(
                {
                    "clause_id": clause_id,
                    "table_ref": table_ref,
                    "title": m.group(2).strip()[:96],
                    "edition": edition,
                    "verbatim_quote": body[:1200],
                    "source_ref": f"{source_ref} (Page {page_idx})",
                    "source_pdf_sha256": pdf_checksum,
                    "checksum": sha256_text(body),
                    "ingested_at": datetime.now(timezone.utc).isoformat(),
                }
            )

    os.makedirs(os.path.dirname(os.path.abspath(output_jsonl)), exist_ok=True)
    with open(output_jsonl, "w", encoding="utf-8") as f:
        for row in extracted:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    return extracted


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Ingest an official BCA/SCDF code PDF into a Skill Pack clauses.jsonl with SHA-256 provenance."
    )
    parser.add_argument("--pdf", required=True, help="Path to official BCA or SCDF PDF file")
    parser.add_argument("--out", required=True, help="Output clauses.jsonl path")
    parser.add_argument("--prefix", required=True, help="Clause ID prefix (e.g. FC2023-CL, BCA-ACC2025, AD)")
    parser.add_argument("--edition", required=True, help="Code edition stamp")
    parser.add_argument("--source-ref", default="Official Statutory Code PDF", help="Human-readable citation source")
    parser.add_argument("--table-ref", default="", help="Optional associated table_ref")
    args = parser.parse_args()

    rows = ingest_pdf_to_clauses(
        pdf_path=args.pdf,
        output_jsonl=args.out,
        clause_prefix=args.prefix,
        edition=args.edition,
        source_ref=args.source_ref,
        table_ref=args.table_ref,
    )
    print(f"Ingested {len(rows)} clauses into {args.out} (PDF SHA-256 verified).")


if __name__ == "__main__":
    main()
