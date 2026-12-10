import argparse
import json
from pathlib import Path
from uuid import uuid4

from app.core.config import settings
from app.infra.state.sqlite import Store


def write(path: Path, content: str) -> None:
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        temp.write_text(content, encoding="utf-8", newline="\n")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def jsonl(rows) -> str:
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


def export_run(store: Store, run_id: str) -> Path:
    run = store.get(run_id)
    if run is None:
        raise ValueError("研究任务不存在。")
    if run["status"] not in {"succeeded", "partial", "failed"}:
        raise ValueError("请在任务结束后导出。")
    state = run["checkpoint"]
    target = store.path.parent / "workspace" / run["id"]
    write(target / "plan.json", json.dumps(state.get("plan"), ensure_ascii=False, indent=2) + "\n")
    write(target / "notes.jsonl", jsonl(state.get("findings", {}).values()))
    for source in state.get("sources", {}).values():
        write(target / "raw" / f"{source['id']}.txt", source["text"])
    report = store.report(run_id)
    if report is not None:
        write(target / "report.md", report)
    cursor = 0
    trace = []
    while batch := store.events(run_id, cursor, 500):
        trace.extend(batch)
        cursor = batch[-1]["seq"]
    write(target / "trace.jsonl", jsonl(trace))
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description="Export a finished research run.")
    parser.add_argument("run_id")
    args = parser.parse_args()
    try:
        print(export_run(Store(settings.research_db_path), args.run_id))
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
