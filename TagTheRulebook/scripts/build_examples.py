"""Bundle the labeled practice sections the agent retrieves as examples (app/agent/data/practice_examples.json.gz).

    cd app/agent && uv run python ../../scripts/build_examples.py

Keeps only what retrieval and the prompt use: ids, part, pack, section heading, the headings above it, the start of
the text, and the gold term IDs of indexed sections.
"""

import gzip
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
import examples  # noqa: E402


def main() -> None:
    rows = []
    for sub in ("", "us-37cfr-ip"):
        gold = {g["unit_id"]: g for g in examples._read_jsonl(examples.PRACTICE_DIR / sub / "gold_dev.jsonl") if g.get("indexed")}
        for unit in examples._read_jsonl(examples.PRACTICE_DIR / sub / "units.jsonl"):
            if unit["unit_id"] in gold:
                rows.append({
                    "unit_id": unit["unit_id"], "doc_id": unit["doc_id"], "pack_id": unit["pack_id"],
                    "heading": unit["context"]["heading_path"][-1] if unit["context"]["heading_path"] else "",
                    "group": unit["context"]["heading_path"][:-1],
                    "text": unit["text"][: examples.TEXT_CHARS], "gold": gold[unit["unit_id"]]["gold"],
                })
    examples.BUNDLE.parent.mkdir(exist_ok=True)
    with gzip.open(examples.BUNDLE, "wt") as f:
        json.dump(rows, f)
    print(f"{len(rows)} labeled sections -> {examples.BUNDLE.relative_to(Path.cwd())} ({examples.BUNDLE.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
