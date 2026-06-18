from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
import traceback
from pathlib import Path

from questions import delete_question_from_bank, update_question_in_bank


MANAGEMENT_LOG_PATH = Path(tempfile.gettempdir()) / "management_perf_log.txt"


def _log(message: str):
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    pid = os.getpid()
    try:
        with MANAGEMENT_LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(f"[{timestamp}] [pid:{pid}] {message}\n")
    except Exception:
        pass


def _load_payload(path: str) -> dict:
    started = time.perf_counter()
    payload_path = Path(path)
    with payload_path.open("r", encoding="utf-8") as f:
        payload = json.load(f)
    _log(f"payload_loaded path={payload_path.name} elapsed={time.perf_counter() - started:.4f}s")
    return payload


def _handle_save(payload: dict):
    original_question = dict(payload.get("original_question") or {})
    updated_record = dict(payload.get("updated_record") or {})
    qid = str(updated_record.get("QID") or original_question.get("QID") or "").strip()
    materia = str(updated_record.get("Materia") or original_question.get("Materia") or "").strip()
    started = time.perf_counter()
    _log(f"save_begin qid={qid} materia={materia}")
    update_question_in_bank(
        str(original_question.get("Materia") or ""),
        str(original_question.get("QID") or ""),
        str(updated_record.get("Materia") or ""),
        str(updated_record.get("Assunto") or ""),
        str(updated_record.get("Nivel") or ""),
        updated_record,
    )
    _log(f"save_end qid={qid} materia={materia} elapsed={time.perf_counter() - started:.4f}s")
    return updated_record


def _handle_delete(payload: dict):
    items = list(payload.get("items") or [])
    count = 0
    started = time.perf_counter()
    _log(f"delete_batch_begin count={len(items)}")
    for item in items:
        question = dict(item or {})
        qid = str(question.get("QID") or "").strip()
        materia = str(question.get("Materia") or "").strip()
        item_started = time.perf_counter()
        _log(f"delete_begin qid={qid} materia={materia}")
        delete_question_from_bank(
            materia,
            qid,
            delete_media=True,
        )
        _log(f"delete_end qid={qid} materia={materia} elapsed={time.perf_counter() - item_started:.4f}s")
        count += 1
    _log(f"delete_batch_end count={count} elapsed={time.perf_counter() - started:.4f}s")
    return count


def _handle_bulk_update(payload: dict):
    operations = list(payload.get("operations") or [])
    updated = 0
    started = time.perf_counter()
    _log(f"bulk_update_begin count={len(operations)}")
    for op in operations:
        item = dict(op or {})
        record = dict(item.get("record") or {})
        qid = str(item.get("original_qid") or record.get("QID") or "").strip()
        materia = str(item.get("materia") or item.get("original_materia") or "").strip()
        item_started = time.perf_counter()
        _log(f"bulk_item_begin qid={qid} materia={materia}")
        update_question_in_bank(
            str(item.get("original_materia") or ""),
            str(item.get("original_qid") or ""),
            str(item.get("materia") or ""),
            str(item.get("assunto") or ""),
            str(item.get("nivel") or ""),
            record,
        )
        _log(f"bulk_item_end qid={qid} materia={materia} elapsed={time.perf_counter() - item_started:.4f}s")
        updated += 1
    _log(f"bulk_update_end count={updated} elapsed={time.perf_counter() - started:.4f}s")
    return updated


def main():
    total_started = time.perf_counter()
    parser = argparse.ArgumentParser()
    parser.add_argument("--payload", required=True)
    args = parser.parse_args()
    payload = _load_payload(args.payload)
    op = str(payload.get("op") or "").strip()
    _log(f"main_begin op={op}")

    if op == "save":
        result = _handle_save(payload)
    elif op == "delete":
        result = _handle_delete(payload)
    elif op == "bulk_update":
        result = _handle_bulk_update(payload)
    else:
        raise ValueError(f"Operação inválida: {op}")

    _log(f"main_end op={op} elapsed={time.perf_counter() - total_started:.4f}s")
    print(json.dumps({"ok": True, "result": result}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        _log("main_exception\n" + traceback.format_exc())
        print(json.dumps({"ok": False, "error": traceback.format_exc()}, ensure_ascii=False))
