from __future__ import annotations

import json
import random
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

from PySide6 import QtCore

from questions import (
    _find_entry_key_for_question,
    choose_target_question_count,
    content_entries_from_files,
    count_questions,
    query_questions,
)


class TaskThread(QtCore.QThread):
    succeeded = QtCore.Signal(object)
    failed = QtCore.Signal(str)

    def __init__(self, fn, *args, parent=None):
        super().__init__(parent)
        self._fn = fn
        self._args = args

    def run(self):
        try:
            result = self._fn(*self._args)
        except Exception:
            self.failed.emit(traceback.format_exc())
        else:
            self.succeeded.emit(result)


def _entry_key(entry: dict) -> tuple[str, str]:
    return (str(entry.get("materia") or "").strip(), str(entry.get("content_name") or "").strip())


def _question_key(question: dict, entries: list[dict]) -> tuple[str, str] | None:
    return _find_entry_key_for_question(question, entries)


def _count_by_entry(questions: list[dict], entries: list[dict]) -> dict[tuple[str, str], int]:
    counts: dict[tuple[str, str], int] = {}
    for question in questions or []:
        key = _question_key(question, entries)
        if not key:
            continue
        counts[key] = counts.get(key, 0) + 1
    return counts


def _entry_subjects(entry: dict) -> list[str]:
    subjects: list[str] = []
    seen: set[str] = set()
    for value in entry.get("subjects") or []:
        assunto = str(value or "").strip()
        if not assunto or assunto in seen:
            continue
        seen.add(assunto)
        subjects.append(assunto)
    return subjects


def _subject_counts_for_entry(questions: list[dict], entry: dict) -> dict[str, int]:
    subjects = set(_entry_subjects(entry))
    counts: dict[str, int] = {}
    for question in questions or []:
        assunto = str(question.get("Assunto") or "").strip()
        if not assunto or assunto not in subjects:
            continue
        counts[assunto] = counts.get(assunto, 0) + 1
    return counts


def _ordered_subjects_for_entry(entry: dict, current_questions: list[dict]) -> list[str]:
    subjects = _entry_subjects(entry)
    counts = _subject_counts_for_entry(current_questions, entry)
    positions = {assunto: idx for idx, assunto in enumerate(subjects)}
    return sorted(subjects, key=lambda assunto: (counts.get(assunto, 0), positions.get(assunto, 0)))


def _bank_counts(questions: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for question in questions or []:
        banca = str(question.get("Banca") or "").strip()
        if not banca:
            continue
        counts[banca] = counts.get(banca, 0) + 1
    return counts


def _query_one_for_subject(
    materia: str,
    assunto: str,
    filters: dict,
    exclude_qids: set[str],
    current_questions: list[dict] | None = None,
) -> dict | None:
    scoped_filters = dict(filters or {})
    scoped_filters["assuntos"] = [assunto]
    pool_limit = 20
    candidates: list[dict] = []
    for item in query_questions(materia, scoped_filters, limit=pool_limit, exclude_qids=exclude_qids):
        qid = str(item.get("QID") or "").strip()
        if qid and qid not in exclude_qids:
            candidates.append(item)
    if not candidates:
        return None
    if str(scoped_filters.get("banca") or "").strip():
        return random.choice(candidates)

    bank_counts = _bank_counts(current_questions or [])
    candidates.sort(
        key=lambda item: (
            bank_counts.get(str(item.get("Banca") or "").strip(), 0),
            str(item.get("Banca") or "").strip().lower(),
            str(item.get("QID") or ""),
        )
    )
    best_bank_count = bank_counts.get(str(candidates[0].get("Banca") or "").strip(), 0)
    best_candidates = [
        item
        for item in candidates
        if bank_counts.get(str(item.get("Banca") or "").strip(), 0) == best_bank_count
    ]
    return random.choice(best_candidates or candidates)
    return None


def _entry_total_available(entry: dict, filters: dict) -> int:
    materia = str(entry.get("materia") or "").strip()
    subjects = _entry_subjects(entry)
    total = 0
    seen: set[str] = set()
    for assunto in subjects:
        if assunto in seen:
            continue
        seen.add(assunto)
        scoped = dict(filters or {})
        scoped["assuntos"] = [assunto]
        total += count_questions(materia, scoped)
    return total


def _build_preferred_by_entry(prefer_distinct_from: list[dict], entries: list[dict]) -> dict[tuple[str, str], list[dict]]:
    grouped: dict[tuple[str, str], list[dict]] = {}
    for question in prefer_distinct_from or []:
        key = _question_key(question, entries)
        if not key:
            continue
        grouped.setdefault(key, []).append(question)
    return grouped


def _available_entries(entries: list[dict], filters: dict) -> list[dict]:
    return [entry for entry in entries if _entry_total_available(entry, filters) > 0]


def _take_one_for_entry(
    entry: dict,
    filters: dict,
    selected_qids: set[str],
    current_questions: list[dict],
    prefer_distinct_from: list[dict] | None,
    preferred_by_entry: dict[tuple[str, str], list[dict]],
    entries: list[dict],
) -> dict | None:
    materia = str(entry.get("materia") or "").strip()
    subject_order = _ordered_subjects_for_entry(entry, current_questions)
    if not materia or not subject_order:
        return None

    avoid_qids = {str(q.get("QID") or "").strip() for q in (prefer_distinct_from or []) if str(q.get("QID") or "").strip()}
    for assunto in subject_order:
        item = _query_one_for_subject(materia, assunto, filters, selected_qids | avoid_qids, current_questions)
        if item:
            return item

    key = _entry_key(entry)
    preferred_items = []
    order_index = {assunto: idx for idx, assunto in enumerate(subject_order)}
    for item in preferred_by_entry.get(key, []):
        qid = str(item.get("QID") or "").strip()
        if qid and qid in selected_qids:
            continue
        preferred_items.append(item)
    preferred_items.sort(
        key=lambda item: (
            _subject_counts_for_entry(current_questions, entry).get(str(item.get("Assunto") or "").strip(), 0),
            order_index.get(str(item.get("Assunto") or "").strip(), len(order_index)),
            str(item.get("QID") or ""),
        )
    )
    for item in preferred_items:
        return dict(item)

    for assunto in subject_order:
        item = _query_one_for_subject(materia, assunto, filters, selected_qids, current_questions)
        if item:
            return item
    return None


def _compute_target(entries: list[dict], filters: dict, target_override: int | None = None) -> int:
    if target_override:
        return int(target_override)
    total_available = 0
    available_count = 0
    for entry in entries:
        total = _entry_total_available(entry, filters)
        if total > 0:
            available_count += 1
            total_available += total
    return choose_target_question_count(total_available, available_count)


def _generate_single_list(
    content_files: list[str],
    filters: dict,
    target_override: int | None = None,
    prefer_distinct_from: list[dict] | None = None,
) -> list[dict]:
    entries = content_entries_from_files(content_files)
    if not entries:
        return []

    target = _compute_target(entries, filters, target_override=target_override)
    if target <= 0:
        return []

    base_quota = max(1, target // max(1, len(entries)))
    result: list[dict] = []
    selected_qids: set[str] = set()
    preferred_by_entry = _build_preferred_by_entry(prefer_distinct_from or [], entries)
    available = _available_entries(entries, filters)
    has_explicit_banca = bool(str((filters or {}).get("banca") or "").strip())

    # Primeira passada: tenta a cota-base para todos os conteúdos.
    for entry in entries:
        for _ in range(base_quota):
            candidate = _take_one_for_entry(entry, filters, selected_qids, result, prefer_distinct_from, preferred_by_entry, entries)
            if not candidate:
                break
            qid = str(candidate.get("QID") or "").strip()
            result.append(candidate)
            if qid:
                selected_qids.add(qid)

    # Segunda passada única: +1 por conteúdo disponível, na mesma banca/filtros.
    if len(result) < target:
        for entry in available:
            if len(result) >= target:
                break
            candidate = _take_one_for_entry(entry, filters, selected_qids, result, prefer_distinct_from, preferred_by_entry, entries)
            if not candidate:
                continue
            qid = str(candidate.get("QID") or "").strip()
            result.append(candidate)
            if qid:
                selected_qids.add(qid)

    # Terceira passada única: mais +1 por conteúdo disponível, na mesma banca/filtros.
    if len(result) < target:
        for entry in available:
            if len(result) >= target:
                break
            candidate = _take_one_for_entry(entry, filters, selected_qids, result, prefer_distinct_from, preferred_by_entry, entries)
            if not candidate:
                continue
            qid = str(candidate.get("QID") or "").strip()
            result.append(candidate)
            if qid:
                selected_qids.add(qid)

    # Sem banca definida, completa em rodízio pelos conteúdos disponíveis até atingir a meta.
    if not has_explicit_banca and len(result) < target:
        while len(result) < target:
            progress = False
            for entry in available:
                if len(result) >= target:
                    break
                candidate = _take_one_for_entry(
                    entry,
                    filters,
                    selected_qids,
                    result,
                    prefer_distinct_from,
                    preferred_by_entry,
                    entries,
                )
                if not candidate:
                    continue
                qid = str(candidate.get("QID") or "").strip()
                result.append(candidate)
                if qid:
                    selected_qids.add(qid)
                progress = True
            if not progress:
                break

    return result


def _complete_single_list(
    current_questions: list[dict],
    content_files: list[str],
    filters: dict,
    minimum_target: int,
    prefer_distinct_from: list[dict] | None = None,
    relax_banca: bool = True,
) -> list[dict]:
    entries = content_entries_from_files(content_files)
    if not entries:
        return list(current_questions or [])

    result = list(current_questions or [])
    selected_qids = {str(q.get("QID") or "").strip() for q in result if str(q.get("QID") or "").strip()}
    preferred_by_entry = _build_preferred_by_entry(prefer_distinct_from or [], entries)

    original_filters = dict(filters or {})
    original_banca = str(original_filters.get("banca") or "").strip()
    relaxed_filters = dict(original_filters)
    relaxed_filters.pop("banca", None)
    if original_banca:
        relaxed_filters["exclude_banca"] = original_banca

    def fill_round(scoped_filters: dict, prioritize_missing: bool) -> bool:
        progress = False
        counts = _count_by_entry(result, entries)
        ordered = sorted(
            entries,
            key=lambda entry: (
                0 if (prioritize_missing and counts.get(_entry_key(entry), 0) == 0) else 1,
                counts.get(_entry_key(entry), 0),
                str(entry.get("content_name") or "").lower(),
            ),
        )
        for entry in ordered:
            if len(result) >= minimum_target:
                break
            candidate = _take_one_for_entry(entry, scoped_filters, selected_qids, result, prefer_distinct_from, preferred_by_entry, entries)
            if not candidate:
                continue
            qid = str(candidate.get("QID") or "").strip()
            result.append(candidate)
            if qid:
                selected_qids.add(qid)
            progress = True
        return progress

    # Primeiro: tenta conteúdos faltantes em outras bancas.
    if relax_banca:
        while len(result) < minimum_target:
            if not fill_round(relaxed_filters, prioritize_missing=True):
                break

    # Segundo: completa com a banca principal, em rodízio pelos conteúdos.
    while len(result) < minimum_target:
        if not fill_round(original_filters, prioritize_missing=False):
            break

    # Terceiro: se ainda faltar, libera outras bancas também em rodízio.
    if relax_banca:
        while len(result) < minimum_target:
            if not fill_round(relaxed_filters, prioritize_missing=False):
                break

    return result


def generate_question_sets_task(
    materia: str,
    content_files: list[str],
    filters: dict,
    assemble_sl: bool,
    assemble_op: bool,
) -> dict:
    questions_sl = _generate_single_list(content_files, filters)
    questions_op: list[dict] = []
    if assemble_sl and assemble_op and questions_sl:
        questions_op = _generate_single_list(content_files, filters, target_override=len(questions_sl), prefer_distinct_from=questions_sl)
        if len(questions_op) < len(questions_sl):
            questions_op = _complete_single_list(
                questions_op,
                content_files,
                filters,
                len(questions_sl),
                prefer_distinct_from=questions_sl,
                relax_banca=False,
            )
    return {"sl": questions_sl, "op": questions_op}


def complete_question_sets_task(
    current_sl: list[dict],
    current_op: list[dict],
    content_files: list[str],
    filters: dict,
    assemble_sl: bool,
    assemble_op: bool,
    minimum_target: int = 20,
) -> dict:
    questions_sl = _complete_single_list(current_sl, content_files, filters, minimum_target)
    questions_op = list(current_op or [])
    if assemble_sl and assemble_op:
        questions_op = _complete_single_list(questions_op, content_files, filters, minimum_target, prefer_distinct_from=questions_sl)
    return {"sl": questions_sl, "op": questions_op}


def temporary_capture_task(captador_script_path: str) -> list[dict]:
    script_path = Path(captador_script_path)
    temp_output = Path(tempfile.gettempdir()) / f"captura_temporaria_{script_path.stem}.json"
    try:
        if temp_output.exists():
            temp_output.unlink()
    except Exception:
        pass

    cmd = [
        sys.executable,
        str(script_path),
        "--session-only",
        "--session-output",
        str(temp_output),
    ]
    completed = subprocess.run(cmd, cwd=str(script_path.parent), check=False)
    if completed.returncode != 0 and not temp_output.exists():
        raise RuntimeError(f"Captador encerrou com código {completed.returncode}.")
    if not temp_output.exists():
        return []
    try:
        loaded = json.loads(temp_output.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"Falha ao ler captura temporária: {exc}") from exc
    return [item for item in loaded if isinstance(item, dict)] if isinstance(loaded, list) else []


def open_captador_task(captador_script_path: str, extra_args: list[str] | None = None) -> None:
    script_path = Path(captador_script_path)
    cmd = [sys.executable, str(script_path)]
    for arg in list(extra_args or []):
        cmd.append(str(arg))
    completed = subprocess.run(cmd, cwd=str(script_path.parent), check=False)
    if completed.returncode != 0:
        raise RuntimeError(f"Captador encerrou com cÃ³digo {completed.returncode}.")
