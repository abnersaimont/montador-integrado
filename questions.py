from __future__ import annotations

import json
import os
import random
import re
import sqlite3
import shutil
import tempfile
import time
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from core import APP_DIR, DATA_ROOT, PASTA_INICIAL, display_name_file, now_iso, norm_path, strip_accents


BANK_ROOT = DATA_ROOT / "banco-questoes"
META_DB_PATH = BANK_ROOT / "_meta.db"
TRASH_ROOT = BANK_ROOT / "_trash"
MANAGEMENT_LOG_PATH = Path(tempfile.gettempdir()) / "management_perf_log.txt"


def _log_management_perf(message: str):
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        with MANAGEMENT_LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(f"[{timestamp}] [questions] {message}\n")
    except Exception:
        pass
DEFAULT_LEVELS = ["Fundamental", "Médio", "Superior"]


EXPLICIT_ONLY_BANK_PATTERNS = ["marinha", "exército", "exercito"]


def _is_explicit_only_banca_name(value: str) -> bool:
    banca = strip_accents((value or "").strip().lower())
    if not banca:
        return False
    return any(pattern in banca for pattern in EXPLICIT_ONLY_BANK_PATTERNS)


def _explicit_only_banca_clause() -> tuple[str, list[str]]:
    clauses: list[str] = []
    params: list[str] = []
    for pattern in EXPLICIT_ONLY_BANK_PATTERNS:
        clauses.append("LOWER(IFNULL(banca, '')) NOT LIKE ?")
        params.append(f"%{pattern}%")
    return " AND ".join(clauses), params


GLOBAL_META_SCOPE = "__global__"
EXPLICIT_ONLY_BANK_META_KIND = "explicit_only_banca"
DEFAULT_EXPLICIT_ONLY_BANK_PATTERNS = list(EXPLICIT_ONLY_BANK_PATTERNS)


@lru_cache(maxsize=1)
def list_explicit_only_bancas() -> list[str]:
    conn = ensure_meta_db()
    cur = conn.cursor()
    cur.execute(
        "SELECT value FROM metadata_options WHERE materia = ? AND kind = ? ORDER BY value COLLATE NOCASE",
        (GLOBAL_META_SCOPE, EXPLICIT_ONLY_BANK_META_KIND),
    )
    rows = [str(r[0]).strip() for r in cur.fetchall() if str(r[0] or "").strip()]
    conn.close()
    return rows


def set_explicit_only_bancas(values: list[str]):
    conn = ensure_meta_db()
    cur = conn.cursor()
    cur.execute(
        "DELETE FROM metadata_options WHERE materia = ? AND kind = ?",
        (GLOBAL_META_SCOPE, EXPLICIT_ONLY_BANK_META_KIND),
    )
    cleaned = sorted({str(v or "").strip() for v in (values or []) if str(v or "").strip()}, key=lambda x: strip_accents(x).lower())
    for value in cleaned:
        _upsert_metadata_option(cur, GLOBAL_META_SCOPE, EXPLICIT_ONLY_BANK_META_KIND, value)
    conn.commit()
    conn.close()
    list_explicit_only_bancas.cache_clear()


def _is_explicit_only_banca_name(value: str) -> bool:
    banca = strip_accents((value or "").strip().lower())
    if not banca:
        return False
    configured = {strip_accents(item).lower() for item in list_explicit_only_bancas()}
    return banca in configured


def _explicit_only_banca_clause() -> tuple[str, list[str]]:
    clauses: list[str] = []
    params: list[str] = []
    for banca in list_explicit_only_bancas():
        banca_txt = str(banca or "").strip()
        if not banca_txt:
            continue
        clauses.append("LOWER(IFNULL(banca, '')) <> ?")
        params.append(banca_txt.lower())
    return " AND ".join(clauses), params


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


MODALIDADE_MULTIPLA_ESCOLHA = "Multipla Escolha"
MODALIDADE_CERTO_ERRADO = "Certo ou Errado"
QUESTION_MODALITIES = [MODALIDADE_MULTIPLA_ESCOLHA, MODALIDADE_CERTO_ERRADO]


def _ensure_column(cur: sqlite3.Cursor, table_name: str, column_name: str, column_ddl: str):
    cur.execute(f"PRAGMA table_info({table_name})")
    columns = {str(row[1]) for row in cur.fetchall()}
    if column_name not in columns:
        cur.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_ddl}")


def slugify(value: str) -> str:
    value = strip_accents((value or "").strip().lower())
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    return value or "sem-nome"


def ensure_bank_root() -> Path:
    BANK_ROOT.mkdir(parents=True, exist_ok=True)
    ensure_meta_db()
    ensure_material_dirs_from_content_root()
    return BANK_ROOT


def ensure_meta_db():
    BANK_ROOT.mkdir(parents=True, exist_ok=True)
    conn = _connect(META_DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS content_topic_mappings (
            file_path TEXT PRIMARY KEY,
            display_name TEXT,
            materia TEXT,
            assuntos_json TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS metadata_options (
            materia TEXT NOT NULL,
            kind TEXT NOT NULL,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (materia, kind, value)
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS subject_alias_mappings (
            materia TEXT NOT NULL,
            assunto_base TEXT NOT NULL,
            assuntos_json TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (materia, assunto_base)
        )
        """
    )
    cur.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_content_topic_mappings_materia
        ON content_topic_mappings (materia, display_name)
        """
    )
    cur.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_metadata_options_lookup
        ON metadata_options (materia, kind, value)
        """
    )
    conn.commit()
    return conn


def material_dir(materia: str) -> Path:
    return BANK_ROOT / materia


def question_db_path(materia: str) -> Path:
    return material_dir(materia) / f"DB_{slugify(materia)}.db"


def media_root_path(materia: str) -> Path:
    return material_dir(materia) / "midia"


def _trash_path_for_media(materia: str, qid: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    return TRASH_ROOT / slugify(materia) / f"{qid}-{stamp}"


def ensure_material_db(materia: str):
    base = material_dir(materia)
    base.mkdir(parents=True, exist_ok=True)
    media_root_path(materia).mkdir(parents=True, exist_ok=True)
    _cached_materials.cache_clear()
    db_path = question_db_path(materia)
    conn = _connect(db_path)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS questions (
            qid TEXT PRIMARY KEY,
            materia TEXT NOT NULL,
            assunto TEXT NOT NULL,
            nivel TEXT NOT NULL,
            modalidade TEXT NOT NULL DEFAULT 'Multipla Escolha',
            ano TEXT,
            banca TEXT,
            enunciado TEXT,
            alternativa_a TEXT,
            alternativa_b TEXT,
            alternativa_c TEXT,
            alternativa_d TEXT,
            alternativa_e TEXT,
            gabarito TEXT,
            imagens_json TEXT NOT NULL DEFAULT '[]',
            mapa_imagens_json TEXT NOT NULL DEFAULT '{}',
            imagens_info_json TEXT NOT NULL DEFAULT '[]',
            texto_associado TEXT,
            texto_associado_imagens_json TEXT NOT NULL DEFAULT '[]',
            texto_associado_mapa_imagens_json TEXT NOT NULL DEFAULT '[]',
            texto_associado_imagens_info_json TEXT NOT NULL DEFAULT '[]',
            enunciado_html TEXT,
            alternativa_a_html TEXT,
            alternativa_b_html TEXT,
            alternativa_c_html TEXT,
            alternativa_d_html TEXT,
            alternativa_e_html TEXT,
            texto_associado_html TEXT,
            media_dir TEXT,
            source_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    _ensure_column(cur, "questions", "modalidade", "TEXT NOT NULL DEFAULT 'Multipla Escolha'")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_questions_filters ON questions (assunto, banca, ano, nivel)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_questions_updated ON questions (updated_at DESC, qid)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_questions_gabarito ON questions (gabarito)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_questions_modalidade ON questions (modalidade)")
    conn.commit()
    return conn


def ensure_material_dirs_from_content_root():
    content_root = Path(PASTA_INICIAL)
    if not content_root.exists():
        return
    for child in content_root.iterdir():
        if not child.is_dir():
            continue
        if child.name.strip().lower() == "op":
            continue
        ensure_material_db(child.name)
    _cached_materials.cache_clear()


@lru_cache(maxsize=1)
def _cached_materials() -> tuple[str, ...]:
    ensure_bank_root()
    names = set()
    for child in BANK_ROOT.iterdir():
        if child.is_dir():
            names.add(child.name)
    content_root = Path(PASTA_INICIAL)
    if content_root.exists():
        for child in content_root.iterdir():
            if child.is_dir() and child.name.strip().lower() != "op":
                names.add(child.name)
    return tuple(sorted(names, key=lambda x: strip_accents(x).lower()))


def list_materials() -> list[str]:
    return list(_cached_materials())


def infer_materia_from_path(file_path: str) -> str:
    normalized_path = strip_accents(norm_path(file_path)).lower()
    ranked_materials = sorted(list_materials(), key=lambda item: len(strip_accents(item)), reverse=True)
    for materia in ranked_materials:
        if strip_accents(materia).lower() in normalized_path:
            return materia
    return ""


def _upsert_metadata_option(cur: sqlite3.Cursor, materia: str, kind: str, value: str):
    value = (value or "").strip()
    if not materia or not value:
        return
    cur.execute(
        """
        INSERT INTO metadata_options (materia, kind, value, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(materia, kind, value)
        DO UPDATE SET updated_at=excluded.updated_at
        """,
        (materia, kind, value, now_iso()),
    )


def upsert_metadata_option(materia: str, kind: str, value: str):
    conn = ensure_meta_db()
    cur = conn.cursor()
    _upsert_metadata_option(cur, materia, kind, value)
    conn.commit()
    conn.close()


def list_metadata_options(materia: str, kind: str) -> list[str]:
    conn = ensure_meta_db()
    cur = conn.cursor()
    cur.execute(
        "SELECT value FROM metadata_options WHERE materia = ? AND kind = ? ORDER BY value COLLATE NOCASE",
        (materia, kind),
    )
    rows = [r[0] for r in cur.fetchall()]
    conn.close()
    return rows


def list_all_bank_options() -> list[str]:
    conn = ensure_meta_db()
    cur = conn.cursor()
    cur.execute(
        "SELECT DISTINCT value FROM metadata_options WHERE kind = ? ORDER BY value COLLATE NOCASE",
        ("banca",),
    )
    rows = [str(r[0]).strip() for r in cur.fetchall() if str(r[0] or "").strip()]
    conn.close()
    return rows


def upsert_content_mapping(file_path: str, display_name: str, materia: str, assuntos: list[str]):
    conn = ensure_meta_db()
    cur = conn.cursor()
    clean_assuntos = sorted({a.strip() for a in assuntos if a and a.strip()}, key=lambda x: strip_accents(x).lower())
    cur.execute(
        """
        INSERT INTO content_topic_mappings (file_path, display_name, materia, assuntos_json, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(file_path)
        DO UPDATE SET display_name=excluded.display_name,
                      materia=excluded.materia,
                      assuntos_json=excluded.assuntos_json,
                      updated_at=excluded.updated_at
        """,
        (norm_path(file_path), display_name, materia, json.dumps(clean_assuntos, ensure_ascii=False), now_iso()),
    )
    conn.commit()
    conn.close()
    for assunto in clean_assuntos:
        upsert_metadata_option(materia, "assunto", assunto)


def get_content_mappings(file_paths: list[str]) -> dict[str, dict]:
    if not file_paths:
        return {}
    conn = ensure_meta_db()
    cur = conn.cursor()
    placeholders = ",".join("?" for _ in file_paths)
    normalized = [norm_path(p) for p in file_paths]
    cur.execute(
        f"SELECT file_path, display_name, materia, assuntos_json FROM content_topic_mappings WHERE file_path IN ({placeholders})",
        normalized,
    )
    rows = cur.fetchall()
    conn.close()
    out = {}
    for file_path, display_name, materia, assuntos_json in rows:
        try:
            assuntos = json.loads(assuntos_json or "[]")
        except Exception:
            assuntos = []
        out[file_path] = {
            "display_name": display_name or Path(file_path).stem,
            "materia": materia or "",
            "assuntos": assuntos,
        }
    return out


def list_content_subjects_for_material(materia: str) -> list[str]:
    if not materia:
        return []
    content_root = Path(PASTA_INICIAL)
    material_root = content_root / materia
    if not material_root.exists():
        return []
    items: list[str] = []
    for path in material_root.rglob("*.indd"):
        if path.is_file():
            lowered_parts = [strip_accents(part).lower() for part in path.parts]
            if "exercicios" in lowered_parts:
                continue
            items.append(display_name_file(str(path)))
    return sorted({item.strip() for item in items if item and item.strip()}, key=lambda x: strip_accents(x).lower())


def upsert_subject_alias_mapping(materia: str, assunto_base: str, assuntos: list[str]):
    materia = str(materia or "").strip()
    assunto_base = str(assunto_base or "").strip()
    if not materia or not assunto_base:
        return
    clean_assuntos = sorted({str(a).strip() for a in assuntos if str(a).strip()}, key=lambda x: strip_accents(x).lower())
    conn = ensure_meta_db()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO subject_alias_mappings (materia, assunto_base, assuntos_json, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(materia, assunto_base)
        DO UPDATE SET assuntos_json=excluded.assuntos_json, updated_at=excluded.updated_at
        """,
        (materia, assunto_base, json.dumps(clean_assuntos, ensure_ascii=False), now_iso()),
    )
    conn.commit()
    conn.close()


def get_subject_alias_mapping(materia: str, assunto_base: str) -> list[str]:
    materia = str(materia or "").strip()
    assunto_base = str(assunto_base or "").strip()
    if not materia or not assunto_base:
        return []
    conn = ensure_meta_db()
    cur = conn.cursor()
    cur.execute(
        "SELECT assuntos_json FROM subject_alias_mappings WHERE materia = ? AND assunto_base = ?",
        (materia, assunto_base),
    )
    row = cur.fetchone()
    conn.close()
    if not row:
        return []
    try:
        values = json.loads(row[0] or "[]")
    except Exception:
        values = []
    return sorted({str(v).strip() for v in values if str(v).strip()}, key=lambda x: strip_accents(x).lower())


def list_subject_alias_mapping_keys(materia: str) -> list[str]:
    materia = str(materia or "").strip()
    if not materia:
        return []
    conn = ensure_meta_db()
    cur = conn.cursor()
    cur.execute(
        "SELECT assunto_base FROM subject_alias_mappings WHERE materia = ? ORDER BY assunto_base COLLATE NOCASE",
        (materia,),
    )
    rows = [str(r[0]).strip() for r in cur.fetchall() if str(r[0] or "").strip()]
    conn.close()
    return rows


def list_subject_choices_for_mapping(materia: str) -> list[str]:
    items = set(list_content_subjects_for_material(materia))
    items.update(list_metadata_options(materia, "assunto"))
    items.update(list_subject_alias_mapping_keys(materia))
    for assunto_base in list_subject_alias_mapping_keys(materia):
        items.update(get_subject_alias_mapping(materia, assunto_base))
    return sorted({item for item in items if item}, key=lambda x: strip_accents(x).lower())


def resolve_subjects_for_content_item(materia: str, assunto_base: str) -> list[str]:
    assunto_base = str(assunto_base or "").strip()
    if not assunto_base:
        return []
    mapped = get_subject_alias_mapping(materia, assunto_base)
    return mapped or [assunto_base]


def question_subjects_for_content_item(materia: str, assunto_base: str) -> list[str]:
    assunto_base = str(assunto_base or "").strip()
    ordered: list[str] = []
    seen: set[str] = set()
    for assunto in [assunto_base] + resolve_subjects_for_content_item(materia, assunto_base):
        assunto_txt = str(assunto or "").strip()
        if not assunto_txt or assunto_txt in seen:
            continue
        seen.add(assunto_txt)
        ordered.append(assunto_txt)
    return ordered


def content_entries_from_files(content_file_paths: list[str], materia: str | None = None) -> list[dict]:
    entries: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for file_path in content_file_paths:
        file_norm = norm_path(file_path)
        inferred = infer_materia_from_path(file_norm).strip()
        if not inferred:
            continue
        if materia and inferred != materia:
            continue
        display_name = display_name_file(file_norm)
        key = (inferred, display_name)
        if key in seen:
            continue
        seen.add(key)
        entries.append(
            {
                "materia": inferred,
                "content_name": display_name,
                "subjects": question_subjects_for_content_item(inferred, display_name),
            }
        )
    return entries


def _query_entry_questions(entry: dict, filters: dict, limit: int, exclude_qids: set[str] | None = None) -> list[dict]:
    limit = max(0, int(limit or 0))
    if limit <= 0:
        return []
    entry_materia = str(entry.get("materia") or "").strip()
    subjects = [str(v).strip() for v in (entry.get("subjects") or []) if str(v).strip()]
    if not entry_materia or not subjects:
        return []

    used = set(exclude_qids or set())
    selected: list[dict] = []

    # Primeira passada: tenta diversificar entre o assunto grupal e os vinculados.
    for assunto in subjects:
        if len(selected) >= limit:
            break
        scoped_filters = dict(filters or {})
        scoped_filters["assuntos"] = [assunto]
        for item in query_questions(entry_materia, scoped_filters, limit=1, exclude_qids=used):
            qid = str(item.get("QID") or "").strip()
            if not qid or qid in used:
                continue
            selected.append(item)
            used.add(qid)
            break

    # Segunda passada: preenche o restante priorizando a ordem base -> vinculados.
    if len(selected) < limit:
        for assunto in subjects:
            if len(selected) >= limit:
                break
            scoped_filters = dict(filters or {})
            scoped_filters["assuntos"] = [assunto]
            chunk = query_questions(entry_materia, scoped_filters, limit=limit - len(selected), exclude_qids=used)
            for item in chunk:
                qid = str(item.get("QID") or "").strip()
                if not qid or qid in used:
                    continue
                selected.append(item)
                used.add(qid)
                if len(selected) >= limit:
                    break

    return selected


def _find_entry_key_for_question(question: dict, entries: list[dict]) -> tuple[str, str] | None:
    materia = str(question.get("Materia") or "").strip()
    assunto = str(question.get("Assunto") or "").strip()
    if not materia or not assunto:
        return None
    for entry in entries:
        if str(entry.get("materia") or "").strip() != materia:
            continue
        subjects = [str(v).strip() for v in (entry.get("subjects") or []) if str(v).strip()]
        if assunto in subjects:
            return (materia, str(entry.get("content_name") or "").strip())
    return None


def save_question_to_bank(materia: str, assunto: str, nivel: str, record: dict) -> str:
    started = time.perf_counter()
    qid_for_log = str((record or {}).get("QID") or "").strip()
    _log_management_perf(f"save_question_to_bank_begin materia={materia} qid={qid_for_log}")
    BANK_ROOT.mkdir(parents=True, exist_ok=True)
    ensure_meta_db()
    record = dict(record or {})
    modalidade = str(record.get("Modalidade") or MODALIDADE_MULTIPLA_ESCOLHA).strip() or MODALIDADE_MULTIPLA_ESCOLHA
    record["Modalidade"] = modalidade
    conn = ensure_material_db(materia)
    qid = str(record.get("QID") or "").strip()
    if not qid:
        raise ValueError("Questao sem QID.")
    media_dir = record.get("MediaDir") or str((media_root_path(materia) / qid).resolve())
    created_at = now_iso()
    updated_at = now_iso()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO questions (
            qid, materia, assunto, nivel, modalidade, ano, banca, enunciado,
            alternativa_a, alternativa_b, alternativa_c, alternativa_d, alternativa_e,
            gabarito, imagens_json, mapa_imagens_json, imagens_info_json,
            texto_associado, texto_associado_imagens_json, texto_associado_mapa_imagens_json,
            texto_associado_imagens_info_json, enunciado_html, alternativa_a_html,
            alternativa_b_html, alternativa_c_html, alternativa_d_html, alternativa_e_html,
            texto_associado_html, media_dir, source_json, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(qid) DO UPDATE SET
            materia=excluded.materia,
            assunto=excluded.assunto,
            nivel=excluded.nivel,
            modalidade=excluded.modalidade,
            ano=excluded.ano,
            banca=excluded.banca,
            enunciado=excluded.enunciado,
            alternativa_a=excluded.alternativa_a,
            alternativa_b=excluded.alternativa_b,
            alternativa_c=excluded.alternativa_c,
            alternativa_d=excluded.alternativa_d,
            alternativa_e=excluded.alternativa_e,
            gabarito=excluded.gabarito,
            imagens_json=excluded.imagens_json,
            mapa_imagens_json=excluded.mapa_imagens_json,
            imagens_info_json=excluded.imagens_info_json,
            texto_associado=excluded.texto_associado,
            texto_associado_imagens_json=excluded.texto_associado_imagens_json,
            texto_associado_mapa_imagens_json=excluded.texto_associado_mapa_imagens_json,
            texto_associado_imagens_info_json=excluded.texto_associado_imagens_info_json,
            enunciado_html=excluded.enunciado_html,
            alternativa_a_html=excluded.alternativa_a_html,
            alternativa_b_html=excluded.alternativa_b_html,
            alternativa_c_html=excluded.alternativa_c_html,
            alternativa_d_html=excluded.alternativa_d_html,
            alternativa_e_html=excluded.alternativa_e_html,
            texto_associado_html=excluded.texto_associado_html,
            media_dir=excluded.media_dir,
            source_json=excluded.source_json,
            updated_at=excluded.updated_at
        """,
        (
            qid,
            materia,
            assunto,
            nivel,
            modalidade,
            record.get("Ano", ""),
            record.get("Banca", ""),
            record.get("Enunciado", ""),
            record.get("AlternativaA", ""),
            record.get("AlternativaB", ""),
            record.get("AlternativaC", ""),
            record.get("AlternativaD", ""),
            record.get("AlternativaE", ""),
            record.get("Gabarito", ""),
            json.dumps(record.get("Imagens", []), ensure_ascii=False),
            json.dumps(record.get("MapaImagens", {}), ensure_ascii=False),
            json.dumps(record.get("ImagensInfo", []), ensure_ascii=False),
            record.get("TextoAssociado", ""),
            json.dumps(record.get("TextoAssociadoImagens", []), ensure_ascii=False),
            json.dumps(record.get("TextoAssociadoMapaImagens", []), ensure_ascii=False),
            json.dumps(record.get("TextoAssociadoImagensInfo", []), ensure_ascii=False),
            record.get("EnunciadoHTML", ""),
            record.get("AlternativaAHTML", ""),
            record.get("AlternativaBHTML", ""),
            record.get("AlternativaCHTML", ""),
            record.get("AlternativaDHTML", ""),
            record.get("AlternativaEHTML", ""),
            record.get("TextoAssociadoHTML", ""),
            media_dir,
            json.dumps(record, ensure_ascii=False),
            created_at,
            updated_at,
        ),
    )
    conn.commit()
    conn.close()

    _sync_question_metadata(materia, assunto, nivel, record)
    _log_management_perf(f"save_question_to_bank_end materia={materia} qid={qid} elapsed={time.perf_counter() - started:.4f}s")
    return qid


def _sync_question_metadata(materia: str, assunto: str, nivel: str, record: dict):
    started = time.perf_counter()
    meta_conn = ensure_meta_db()
    try:
        meta_cur = meta_conn.cursor()
        _upsert_metadata_option(meta_cur, materia, "assunto", assunto)
        _upsert_metadata_option(meta_cur, materia, "nivel", nivel)
        _upsert_metadata_option(meta_cur, materia, "modalidade", str(record.get("Modalidade") or MODALIDADE_MULTIPLA_ESCOLHA))
        if record.get("Banca"):
            _upsert_metadata_option(meta_cur, materia, "banca", str(record.get("Banca")))
        if record.get("Ano"):
            _upsert_metadata_option(meta_cur, materia, "ano", str(record.get("Ano")))
        meta_conn.commit()
    finally:
        meta_conn.close()
        _log_management_perf(
            f"sync_metadata_end materia={materia} assunto={assunto} elapsed={time.perf_counter() - started:.4f}s"
        )


def load_all_qids() -> set[str]:
    ensure_bank_root()
    qids: set[str] = set()
    for materia in list_materials():
        db_path = question_db_path(materia)
        if not db_path.exists():
            continue
        conn = _connect(db_path)
        cur = conn.cursor()
        try:
            cur.execute("SELECT qid FROM questions")
            qids.update(str(row[0]) for row in cur.fetchall() if row[0])
        finally:
            conn.close()
    return qids


def load_complete_qids() -> set[str]:
    ensure_bank_root()
    qids: set[str] = set()
    for materia in list_materials():
        db_path = question_db_path(materia)
        if not db_path.exists():
            continue
        conn = _connect(db_path)
        cur = conn.cursor()
        try:
            cur.execute("SELECT qid FROM questions WHERE TRIM(IFNULL(gabarito, '')) <> ''")
            qids.update(str(row[0]) for row in cur.fetchall() if row[0])
        finally:
            conn.close()
    return qids


def _build_where(filters: dict) -> tuple[str, list]:
    clauses = []
    params = []
    selected_banca = str(filters.get("banca") or "").strip()
    allow_explicit_only_bancas = bool(filters.get("allow_explicit_only_bancas"))
    if selected_banca:
        clauses.append("banca = ?")
        params.append(selected_banca)
    if filters.get("exclude_banca"):
        clauses.append("IFNULL(banca, '') <> ?")
        params.append(filters["exclude_banca"])
    if not allow_explicit_only_bancas and not _is_explicit_only_banca_name(selected_banca):
        explicit_only_clause, explicit_only_params = _explicit_only_banca_clause()
        if explicit_only_clause:
            clauses.append(explicit_only_clause)
            params.extend(explicit_only_params)
    if filters.get("nivel"):
        clauses.append("nivel = ?")
        params.append(filters["nivel"])
    if filters.get("modalidade"):
        clauses.append("modalidade = ?")
        params.append(filters["modalidade"])
    if filters.get("gabarito"):
        clauses.append("gabarito = ?")
        params.append(filters["gabarito"])
    anos = filters.get("anos") or []
    if anos:
        clauses.append("ano IN ({})".format(",".join("?" for _ in anos)))
        params.extend(anos)
    assuntos = filters.get("assuntos") or []
    if assuntos:
        clauses.append("assunto IN ({})".format(",".join("?" for _ in assuntos)))
        params.extend(assuntos)
    enunciado_contains = str(filters.get("enunciado_contains") or "").strip()
    if enunciado_contains:
        clauses.append("LOWER(IFNULL(enunciado, '')) LIKE ?")
        params.append(f"%{enunciado_contains.lower()}%")
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def _apply_completed_constraint(where_sql: str) -> str:
    if where_sql:
        return where_sql + " AND TRIM(IFNULL(gabarito, '')) <> ''"
    return " WHERE TRIM(IFNULL(gabarito, '')) <> ''"


def _with_excluded_qids(where_sql: str, params: list, exclude_qids: set[str]) -> tuple[str, list]:
    if not exclude_qids:
        return where_sql, params
    next_params = list(params)
    extra = "qid NOT IN ({})".format(",".join("?" for _ in exclude_qids))
    if where_sql:
        where_sql = where_sql + " AND " + extra
    else:
        where_sql = " WHERE " + extra
    next_params.extend(sorted(exclude_qids))
    return where_sql, next_params


def _count_matching_questions(conn: sqlite3.Connection, filters: dict, exclude_qids: set[str] | None = None) -> int:
    where_sql, params = _build_where(filters)
    where_sql, params = _with_excluded_qids(where_sql, params, set(exclude_qids or set()))
    where_sql = _apply_completed_constraint(where_sql)
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM questions" + where_sql, params)
    row = cur.fetchone()
    return int(row[0] or 0) if row else 0


def _safe_json_load(raw: str, default):
    try:
        return json.loads(raw or "")
    except Exception:
        return default


def _hydrate_question_payload(materia: str, row) -> dict:
    (
        qid,
        assunto,
        nivel,
        modalidade,
        ano,
        banca,
        enunciado,
        alternativa_a,
        alternativa_b,
        alternativa_c,
        alternativa_d,
        alternativa_e,
        gabarito,
        imagens_json,
        mapa_imagens_json,
        imagens_info_json,
        texto_associado,
        texto_associado_imagens_json,
        texto_associado_mapa_imagens_json,
        texto_associado_imagens_info_json,
        enunciado_html,
        alternativa_a_html,
        alternativa_b_html,
        alternativa_c_html,
        alternativa_d_html,
        alternativa_e_html,
        texto_associado_html,
        media_dir,
        source_json,
    ) = row

    payload = _safe_json_load(source_json or "{}", {})
    payload["QID"] = qid
    payload["Assunto"] = assunto
    payload["Nivel"] = nivel
    payload["Modalidade"] = payload.get("Modalidade") or modalidade or MODALIDADE_MULTIPLA_ESCOLHA
    payload["Ano"] = ano
    payload["Banca"] = banca
    payload["Materia"] = materia
    payload["Enunciado"] = payload.get("Enunciado") or enunciado or ""
    payload["AlternativaA"] = payload.get("AlternativaA") or alternativa_a or ""
    payload["AlternativaB"] = payload.get("AlternativaB") or alternativa_b or ""
    payload["AlternativaC"] = payload.get("AlternativaC") or alternativa_c or ""
    payload["AlternativaD"] = payload.get("AlternativaD") or alternativa_d or ""
    payload["AlternativaE"] = payload.get("AlternativaE") or alternativa_e or ""
    payload["Gabarito"] = payload.get("Gabarito") or gabarito or ""
    payload["TextoAssociado"] = payload.get("TextoAssociado") or texto_associado or ""
    payload["EnunciadoHTML"] = payload.get("EnunciadoHTML") or enunciado_html or ""
    payload["AlternativaAHTML"] = payload.get("AlternativaAHTML") or alternativa_a_html or ""
    payload["AlternativaBHTML"] = payload.get("AlternativaBHTML") or alternativa_b_html or ""
    payload["AlternativaCHTML"] = payload.get("AlternativaCHTML") or alternativa_c_html or ""
    payload["AlternativaDHTML"] = payload.get("AlternativaDHTML") or alternativa_d_html or ""
    payload["AlternativaEHTML"] = payload.get("AlternativaEHTML") or alternativa_e_html or ""
    payload["TextoAssociadoHTML"] = payload.get("TextoAssociadoHTML") or texto_associado_html or ""
    payload["MediaDir"] = payload.get("MediaDir") or media_dir or ""
    payload["Imagens"] = payload.get("Imagens") or _safe_json_load(imagens_json, [])
    payload["MapaImagens"] = payload.get("MapaImagens") or _safe_json_load(mapa_imagens_json, {})
    payload["ImagensInfo"] = payload.get("ImagensInfo") or _safe_json_load(imagens_info_json, [])
    payload["TextoAssociadoImagens"] = payload.get("TextoAssociadoImagens") or _safe_json_load(texto_associado_imagens_json, [])
    payload["TextoAssociadoMapaImagens"] = payload.get("TextoAssociadoMapaImagens") or _safe_json_load(texto_associado_mapa_imagens_json, [])
    payload["TextoAssociadoImagensInfo"] = payload.get("TextoAssociadoImagensInfo") or _safe_json_load(texto_associado_imagens_info_json, [])
    return payload


def _hydrate_question_summary(materia: str, row) -> dict:
    qid, assunto, nivel, modalidade, ano, banca, gabarito = row
    return {
        "QID": qid,
        "Assunto": assunto or "",
        "Nivel": nivel or "",
        "Modalidade": modalidade or MODALIDADE_MULTIPLA_ESCOLHA,
        "Ano": ano,
        "Banca": banca or "",
        "Gabarito": gabarito or "",
        "Materia": materia,
    }


def _load_question_payloads(conn: sqlite3.Connection, materia: str, qids: list[str]) -> list[dict]:
    if not qids:
        return []
    placeholders = ",".join("?" for _ in qids)
    cur = conn.cursor()
    cur.execute(
        f"""
        SELECT
            qid, assunto, nivel, modalidade, ano, banca, enunciado,
            alternativa_a, alternativa_b, alternativa_c, alternativa_d, alternativa_e,
            gabarito, imagens_json, mapa_imagens_json, imagens_info_json,
            texto_associado, texto_associado_imagens_json, texto_associado_mapa_imagens_json,
            texto_associado_imagens_info_json, enunciado_html, alternativa_a_html,
            alternativa_b_html, alternativa_c_html, alternativa_d_html, alternativa_e_html,
            texto_associado_html, media_dir, source_json
        FROM questions
        WHERE qid IN ({placeholders})
        """,
        qids,
    )
    rows = cur.fetchall()
    by_qid: dict[str, dict] = {}
    for row in rows:
        payload = _hydrate_question_payload(materia, row)
        by_qid[str(payload.get("QID") or "")] = payload
    return [by_qid[qid] for qid in qids if qid in by_qid]


def load_question_by_qid(materia: str, qid: str) -> dict | None:
    materia = str(materia or "").strip()
    qid = str(qid or "").strip()
    if not materia or not qid:
        return None
    db_path = question_db_path(materia)
    if not db_path.exists():
        return None
    conn = _connect(db_path)
    try:
        payloads = _load_question_payloads(conn, materia, [qid])
        return payloads[0] if payloads else None
    finally:
        conn.close()


def count_questions(materia: str, filters: dict | None = None, exclude_qids: set[str] | None = None) -> int:
    db_path = question_db_path(materia)
    if not db_path.exists():
        return 0
    conn = _connect(db_path)
    try:
        return _count_matching_questions(conn, dict(filters or {}), set(exclude_qids or set()))
    finally:
        conn.close()


def get_filter_options(materia: str, filters: dict | None = None) -> dict[str, list[str]]:
    filters = dict(filters or {})
    db_path = question_db_path(materia)
    if not db_path.exists():
        return {"bancas": [], "niveis": [], "modalidades": [], "anos": [], "assuntos": []}
    conn = _connect(db_path)
    cur = conn.cursor()
    result = {}
    dimensions = {
        "bancas": "banca",
        "niveis": "nivel",
        "modalidades": "modalidade",
        "anos": "ano",
        "assuntos": "assunto",
    }
    for key, column in dimensions.items():
        scoped_filters = dict(filters)
        if column == "banca":
            scoped_filters.pop("banca", None)
            scoped_filters["allow_explicit_only_bancas"] = True
        elif column == "nivel":
            scoped_filters.pop("nivel", None)
        elif column == "modalidade":
            scoped_filters.pop("modalidade", None)
        elif column == "ano":
            scoped_filters.pop("anos", None)
        elif column == "assunto":
            scoped_filters.pop("assuntos", None)
        where_sql, params = _build_where(scoped_filters)
        if where_sql:
            scoped_where = where_sql + " AND TRIM(IFNULL(gabarito, '')) <> ''"
        else:
            scoped_where = " WHERE TRIM(IFNULL(gabarito, '')) <> ''"
        cur.execute(f"SELECT DISTINCT {column} FROM questions{scoped_where} ORDER BY {column} COLLATE NOCASE", params)
        result[key] = [str(r[0]) for r in cur.fetchall() if str(r[0] or "").strip()]
    conn.close()
    return result


def query_questions(materia: str, filters: dict | None = None, limit: int | None = None, exclude_qids: set[str] | None = None) -> list[dict]:
    filters = dict(filters or {})
    exclude_qids = set(exclude_qids or set())
    db_path = question_db_path(materia)
    if not db_path.exists():
        return []
    conn = _connect(db_path)
    try:
        where_sql, params = _build_where(filters)
        where_sql, params = _with_excluded_qids(where_sql, params, exclude_qids)
        where_sql = _apply_completed_constraint(where_sql)

        pool_limit = None
        if limit:
            pool_limit = max(int(limit) * 5, int(limit))
        sql = "SELECT qid FROM questions" + where_sql + " ORDER BY updated_at DESC, qid"
        if pool_limit:
            sql += f" LIMIT {pool_limit}"

        cur = conn.cursor()
        cur.execute(sql, params)
        qids = [str(row[0]) for row in cur.fetchall() if str(row[0] or "").strip()]
        if not qids:
            return []

        if limit and len(qids) > int(limit):
            random.shuffle(qids)
            qids = qids[: int(limit)]
        return _load_question_payloads(conn, materia, qids)
    finally:
        conn.close()


def search_questions_for_management(materia: str, filters: dict | None = None, limit: int | None = None) -> list[dict]:
    filters = dict(filters or {})
    db_path = question_db_path(materia)
    if not db_path.exists():
        return []
    where_sql, params = _build_where(filters)
    sql = (
        """
        SELECT
            qid, assunto, nivel, modalidade, ano, banca, gabarito
        FROM questions
        """
        + where_sql
        + " ORDER BY updated_at DESC, qid"
    )
    if limit:
        sql += f" LIMIT {int(limit)}"
    conn = _connect(db_path)
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = cur.fetchall()
    conn.close()
    return [_hydrate_question_summary(materia, row) for row in rows]


def update_question_in_bank(original_materia: str, original_qid: str, materia: str, assunto: str, nivel: str, record: dict) -> str:
    started = time.perf_counter()
    original_qid = str(original_qid or "").strip()
    if not original_qid:
        raise ValueError("QID original ausente.")
    new_qid = str(record.get("QID") or original_qid).strip()
    if not new_qid:
        raise ValueError("QID inválido.")
    record = dict(record)
    record["QID"] = new_qid
    old_media_dir = media_root_path(original_materia) / original_qid
    new_media_dir = media_root_path(materia) / new_qid
    same_identity = original_materia == materia and original_qid == new_qid
    _log_management_perf(
        f"update_question_begin original_materia={original_materia} original_qid={original_qid} "
        f"materia={materia} new_qid={new_qid} same_identity={same_identity}"
    )
    if same_identity:
        db_path = question_db_path(materia)
        if not db_path.exists():
            return save_question_to_bank(materia, assunto, nivel, record)
        record["MediaDir"] = record.get("MediaDir") or str(new_media_dir.resolve())
        conn = _connect(db_path)
        try:
            sql_started = time.perf_counter()
            cur = conn.cursor()
            cur.execute(
                """
                UPDATE questions SET
                    materia = ?,
                    assunto = ?,
                    nivel = ?,
                    modalidade = ?,
                    ano = ?,
                    banca = ?,
                    enunciado = ?,
                    alternativa_a = ?,
                    alternativa_b = ?,
                    alternativa_c = ?,
                    alternativa_d = ?,
                    alternativa_e = ?,
                    gabarito = ?,
                    imagens_json = ?,
                    mapa_imagens_json = ?,
                    imagens_info_json = ?,
                    texto_associado = ?,
                    texto_associado_imagens_json = ?,
                    texto_associado_mapa_imagens_json = ?,
                    texto_associado_imagens_info_json = ?,
                    enunciado_html = ?,
                    alternativa_a_html = ?,
                    alternativa_b_html = ?,
                    alternativa_c_html = ?,
                    alternativa_d_html = ?,
                    alternativa_e_html = ?,
                    texto_associado_html = ?,
                    media_dir = ?,
                    source_json = ?,
                    updated_at = ?
                WHERE qid = ?
                """,
                (
                    materia,
                    assunto,
                    nivel,
                    str(record.get("Modalidade") or MODALIDADE_MULTIPLA_ESCOLHA),
                    record.get("Ano", ""),
                    record.get("Banca", ""),
                    record.get("Enunciado", ""),
                    record.get("AlternativaA", ""),
                    record.get("AlternativaB", ""),
                    record.get("AlternativaC", ""),
                    record.get("AlternativaD", ""),
                    record.get("AlternativaE", ""),
                    record.get("Gabarito", ""),
                    json.dumps(record.get("Imagens", []), ensure_ascii=False),
                    json.dumps(record.get("MapaImagens", {}), ensure_ascii=False),
                    json.dumps(record.get("ImagensInfo", []), ensure_ascii=False),
                    record.get("TextoAssociado", ""),
                    json.dumps(record.get("TextoAssociadoImagens", []), ensure_ascii=False),
                    json.dumps(record.get("TextoAssociadoMapaImagens", []), ensure_ascii=False),
                    json.dumps(record.get("TextoAssociadoImagensInfo", []), ensure_ascii=False),
                    record.get("EnunciadoHTML", ""),
                    record.get("AlternativaAHTML", ""),
                    record.get("AlternativaBHTML", ""),
                    record.get("AlternativaCHTML", ""),
                    record.get("AlternativaDHTML", ""),
                    record.get("AlternativaEHTML", ""),
                    record.get("TextoAssociadoHTML", ""),
                    record.get("MediaDir"),
                    json.dumps(record, ensure_ascii=False),
                    now_iso(),
                    original_qid,
                ),
            )
            conn.commit()
            _log_management_perf(
                f"update_question_sql_commit materia={materia} qid={new_qid} elapsed={time.perf_counter() - sql_started:.4f}s"
            )
        finally:
            conn.close()
        _sync_question_metadata(materia, assunto, nivel, record)
        _log_management_perf(
            f"update_question_end materia={materia} qid={new_qid} mode=light elapsed={time.perf_counter() - started:.4f}s"
        )
        return new_qid
    if old_media_dir.exists() and old_media_dir.resolve() != new_media_dir.resolve():
        media_started = time.perf_counter()
        new_media_dir.parent.mkdir(parents=True, exist_ok=True)
        if new_media_dir.exists():
            shutil.rmtree(new_media_dir, ignore_errors=True)
        shutil.move(str(old_media_dir), str(new_media_dir))
        _log_management_perf(
            f"update_question_media_move original_qid={original_qid} new_qid={new_qid} elapsed={time.perf_counter() - media_started:.4f}s"
        )
    record["MediaDir"] = str(new_media_dir.resolve())
    if original_materia != materia or original_qid != new_qid:
        old_db_path = question_db_path(original_materia)
        if old_db_path.exists():
            delete_started = time.perf_counter()
            conn = _connect(old_db_path)
            cur = conn.cursor()
            cur.execute("DELETE FROM questions WHERE qid = ?", (original_qid,))
            conn.commit()
            conn.close()
            _log_management_perf(
                f"update_question_old_delete materia={original_materia} qid={original_qid} elapsed={time.perf_counter() - delete_started:.4f}s"
            )
    saved_qid = save_question_to_bank(materia, assunto, nivel, record)
    _log_management_perf(
        f"update_question_end materia={materia} qid={saved_qid} mode=heavy elapsed={time.perf_counter() - started:.4f}s"
    )
    return saved_qid


def delete_question_from_bank(materia: str, qid: str, delete_media: bool = True):
    started = time.perf_counter()
    qid = str(qid or "").strip()
    if not qid:
        return
    _log_management_perf(f"delete_question_begin materia={materia} qid={qid} delete_media={delete_media}")
    db_path = question_db_path(materia)
    if db_path.exists():
        conn = _connect(db_path)
        cur = conn.cursor()
        sql_started = time.perf_counter()
        cur.execute("DELETE FROM questions WHERE qid = ?", (qid,))
        conn.commit()
        conn.close()
        _log_management_perf(
            f"delete_question_sql_commit materia={materia} qid={qid} elapsed={time.perf_counter() - sql_started:.4f}s"
        )
    if delete_media:
        media_dir = media_root_path(materia) / qid
        if media_dir.exists():
            try:
                media_started = time.perf_counter()
                trash_path = _trash_path_for_media(materia, qid)
                trash_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(media_dir), str(trash_path))
                _log_management_perf(
                    f"delete_question_media_move materia={materia} qid={qid} elapsed={time.perf_counter() - media_started:.4f}s"
                )
            except Exception:
                media_started = time.perf_counter()
                shutil.rmtree(media_dir, ignore_errors=True)
                _log_management_perf(
                    f"delete_question_media_rmtree materia={materia} qid={qid} elapsed={time.perf_counter() - media_started:.4f}s"
                )
    _log_management_perf(f"delete_question_end materia={materia} qid={qid} elapsed={time.perf_counter() - started:.4f}s")


def choose_target_question_count(total_available: int, available_topic_count: int = 0) -> int:
    if available_topic_count > 30:
        return 35
    return 30


def _topic_key(question: dict) -> tuple[str, str]:
    return (str(question.get("Materia") or "").strip(), str(question.get("Assunto") or "").strip())


def subjects_from_content_files(content_file_paths: list[str], materia: str) -> list[str]:
    items: list[str] = []
    for file_path in content_file_paths:
        file_norm = norm_path(file_path)
        inferred = infer_materia_from_path(file_norm)
        if materia and inferred and inferred != materia:
            continue
        for assunto in question_subjects_for_content_item(inferred, display_name_file(file_norm)):
            items.append(assunto)
    return sorted({item for item in items if item}, key=lambda x: strip_accents(x).lower())


def subject_specs_from_content_files(content_file_paths: list[str], materia: str | None = None) -> list[tuple[str, str]]:
    specs: list[tuple[str, str]] = []
    for entry in content_entries_from_files(content_file_paths, materia):
        entry_materia = str(entry.get("materia") or "").strip()
        for assunto in entry.get("subjects") or []:
            assunto_txt = str(assunto or "").strip()
            if not assunto_txt:
                continue
            specs.append((entry_materia, assunto_txt))
    seen: set[tuple[str, str]] = set()
    ordered: list[tuple[str, str]] = []
    for spec in sorted(specs, key=lambda item: (strip_accents(item[0]).lower(), strip_accents(item[1]).lower())):
        if spec in seen:
            continue
        seen.add(spec)
        ordered.append(spec)
    return ordered


def subject_options_map_from_content_files(content_file_paths: list[str]) -> dict[str, list[str]]:
    grouped: dict[str, set[str]] = {}
    for file_path in content_file_paths:
        file_norm = norm_path(file_path)
        materia = infer_materia_from_path(file_norm).strip()
        if not materia:
            continue
        assunto_base = display_name_file(file_norm)
        if assunto_base:
            grouped.setdefault(materia, set()).add(assunto_base)
        for assunto in resolve_subjects_for_content_item(materia, assunto_base):
            if not assunto:
                continue
            grouped.setdefault(materia, set()).add(assunto)
    return {
        materia: sorted(values, key=lambda x: strip_accents(x).lower())
        for materia, values in sorted(grouped.items(), key=lambda item: strip_accents(item[0]).lower())
    }


def content_files_without_questions(content_file_paths: list[str], filters: dict | None = None) -> list[dict]:
    missing: list[dict] = []
    scoped_filters = dict(filters or {})
    availability_cache: dict[tuple[str, str, tuple[tuple[str, str], ...]], bool] = {}
    filter_key = tuple(sorted((str(k), str(v)) for k, v in scoped_filters.items() if str(v).strip()))
    for file_path in content_file_paths:
        file_norm = norm_path(file_path)
        materia = infer_materia_from_path(file_norm).strip()
        display_name = display_name_file(file_norm)
        if not materia:
            missing.append({"path": file_norm, "display_name": display_name, "materia": "", "assuntos": []})
            continue
        assuntos = [assunto for assunto in question_subjects_for_content_item(materia, display_name) if assunto]
        if not assuntos:
            missing.append({"path": file_norm, "display_name": display_name, "materia": materia, "assuntos": []})
            continue
        has_questions = False
        for assunto in assuntos:
            key = (materia, assunto, filter_key)
            if key not in availability_cache:
                topic_filters = dict(scoped_filters)
                topic_filters["assuntos"] = [assunto]
                availability_cache[key] = count_questions(materia, topic_filters) > 0
            if availability_cache[key]:
                has_questions = True
                break
        if not has_questions:
            missing.append({"path": file_norm, "display_name": display_name, "materia": materia, "assuntos": assuntos})
    return missing


def subject_options_for_material(materia: str) -> list[str]:
    return list_content_subjects_for_material(materia)


def generate_question_set(
    materia: str,
    content_file_paths: list[str],
    filters: dict | None = None,
    exclude_qids: set[str] | None = None,
    target_override: int | None = None,
) -> list[dict]:
    filters = dict(filters or {})
    exclude_qids = set(exclude_qids or set())
    # A montagem precisa respeitar todos os conteúdos presentes na apostila,
    # independentemente da matéria selecionada na UI.
    topic_specs = subject_specs_from_content_files(content_file_paths)
    if not topic_specs and materia:
        topic_specs = [(materia, assunto) for assunto in subjects_from_content_files(content_file_paths, materia)]

    available_count_cache: dict[tuple[str, tuple[str, ...], tuple[str, ...]], int] = {}

    def available_count(spec_materia: str, scoped_filters: dict, excluded: set[str]) -> int:
        key = (
            spec_materia,
            tuple(sorted(str(v) for v in (scoped_filters.get("assuntos") or []))),
            tuple(sorted(str(qid) for qid in excluded)),
        )
        if key not in available_count_cache:
            available_count_cache[key] = count_questions(spec_materia, scoped_filters, excluded)
        return available_count_cache[key]

    all_topic_specs = list(topic_specs)
    available_specs: list[tuple[str, str]] = []
    for spec_materia, assunto in all_topic_specs:
        topic_filters = dict(filters)
        topic_filters["assuntos"] = [assunto]
        if available_count(spec_materia, topic_filters, exclude_qids) > 0:
            available_specs.append((spec_materia, assunto))
    if available_specs:
        topic_specs = available_specs

    total_available = 0
    if topic_specs:
        for spec_materia, assunto in topic_specs:
            scoped_filters = dict(filters)
            scoped_filters["assuntos"] = [assunto]
            total_available += available_count(spec_materia, scoped_filters, exclude_qids)
    elif materia:
        total_available = count_questions(materia, dict(filters), exclude_qids=exclude_qids)

    available_topic_count = 0
    if topic_specs:
        for spec_materia, assunto in topic_specs:
            scoped_filters = dict(filters)
            scoped_filters["assuntos"] = [assunto]
            if available_count(spec_materia, scoped_filters, exclude_qids) > 0:
                available_topic_count += 1
    target = int(target_override) if target_override else choose_target_question_count(total_available, available_topic_count)
    if target <= 0:
        return []

    selected: list[dict] = []
    used_qids: set[str] = set(exclude_qids)

    if topic_specs:
        divisor = max(1, len(all_topic_specs) or len(topic_specs))
        per_topic = max(1, target // divisor)
        remainder = max(0, target - (per_topic * divisor))
        topic_targets: dict[tuple[str, str], int] = {}
        for idx, spec in enumerate(all_topic_specs or topic_specs):
            topic_targets[spec] = per_topic + (1 if idx < remainder else 0)
        for spec_materia, assunto in topic_specs:
            topic_limit = max(0, topic_targets.get((spec_materia, assunto), per_topic))
            if topic_limit <= 0:
                continue
            topic_filters = dict(filters)
            topic_filters["assuntos"] = [assunto]
            chunk = query_questions(spec_materia, topic_filters, limit=topic_limit, exclude_qids=used_qids)
            for item in chunk:
                qid = str(item.get("QID") or "")
                if not qid or qid in used_qids:
                    continue
                used_qids.add(qid)
                selected.append(item)

        missing_specs = [spec for spec in all_topic_specs if spec not in available_specs]
        if len(selected) < target and missing_specs:
# Se alguns assuntos da apostila não tiverem questões para os filtros
            # atuais, fazemos apenas uma segunda rodada na mesma banca,
# acrescentando no máximo +1 por assunto disponível.
            for spec_materia, assunto in topic_specs:
                if len(selected) >= target:
                    break
                topic_filters = dict(filters)
                topic_filters["assuntos"] = [assunto]
                chunk = query_questions(spec_materia, topic_filters, limit=1, exclude_qids=used_qids)
                candidate = None
                for item in chunk:
                    qid = str(item.get("QID") or "")
                    if not qid or qid in used_qids:
                        continue
                    candidate = item
                    break
                if not candidate:
                    continue
                qid = str(candidate.get("QID") or "")
                used_qids.add(qid)
                selected.append(candidate)

    random.shuffle(selected)
    return selected


def complete_question_set(
    current_questions: list[dict],
    content_file_paths: list[str],
    filters: dict | None = None,
    minimum_target: int = 20,
    exclude_qids: set[str] | None = None,
) -> list[dict]:
    current_questions = list(current_questions or [])
    minimum_target = max(0, int(minimum_target or 0))
    if len(current_questions) >= minimum_target:
        return current_questions
    completed = list(current_questions)
    seen = {str(q.get("QID") or "").strip() for q in completed if str(q.get("QID") or "").strip()}
    seen.update({str(qid).strip() for qid in (exclude_qids or set()) if str(qid).strip()})

    original_filters = dict(filters or {})
    completion_filters = dict(original_filters)
    original_banca = str(original_filters.get("banca") or "").strip()
    completion_filters.pop("banca", None)
    if original_banca:
        completion_filters["exclude_banca"] = original_banca
    topic_specs = subject_specs_from_content_files(content_file_paths)
    if not topic_specs:
        return completed

    current_counts: dict[tuple[str, str], int] = {}
    for question in completed:
        key = _topic_key(question)
        if not key[0] or not key[1]:
            continue
        current_counts[key] = current_counts.get(key, 0) + 1

    base_counts: dict[tuple[str, str], int] = {}
    available_specs: list[tuple[str, str]] = []
    original_available_specs: list[tuple[str, str]] = []
    for spec_materia, assunto in topic_specs:
        scoped_filters = dict(completion_filters)
        scoped_filters["assuntos"] = [assunto]
        count = count_questions(spec_materia, scoped_filters, exclude_qids=set())
        base_counts[(spec_materia, assunto)] = count
        if count > 0:
            available_specs.append((spec_materia, assunto))
        original_scoped_filters = dict(original_filters)
        original_scoped_filters["assuntos"] = [assunto]
        if count_questions(spec_materia, original_scoped_filters, exclude_qids=set()) > 0:
            original_available_specs.append((spec_materia, assunto))

    divisor = max(1, len(topic_specs))
    per_topic = max(1, minimum_target // divisor)
    remainder = max(0, minimum_target - (per_topic * divisor))
    topic_targets: dict[tuple[str, str], int] = {}
    for idx, spec in enumerate(topic_specs):
        topic_targets[spec] = per_topic + (1 if idx < remainder else 0)

    while len(completed) < minimum_target and available_specs:
        progress = False
        ordered_specs = sorted(
            available_specs,
            key=lambda spec: (
                0 if current_counts.get(spec, 0) < topic_targets.get(spec, 0) else 1,
                current_counts.get(spec, 0),
                0 if base_counts.get(spec, 0) == 0 else 1,
                strip_accents(spec[0]).lower(),
                strip_accents(spec[1]).lower(),
            ),
        )
        for spec_materia, assunto in ordered_specs:
            if current_counts.get((spec_materia, assunto), 0) >= topic_targets.get((spec_materia, assunto), 0):
                continue
            scoped_filters = dict(completion_filters)
            scoped_filters["assuntos"] = [assunto]
            remaining_for_topic = max(1, topic_targets.get((spec_materia, assunto), 0) - current_counts.get((spec_materia, assunto), 0))
            chunk = query_questions(spec_materia, scoped_filters, limit=min(remaining_for_topic, 5), exclude_qids=seen)
            candidate = None
            for item in chunk:
                qid = str(item.get("QID") or "").strip()
                if not qid or qid in seen:
                    continue
                candidate = item
                break
            if not candidate:
                continue
            qid = str(candidate.get("QID") or "").strip()
            completed.append(candidate)
            if qid:
                seen.add(qid)
            current_counts[(spec_materia, assunto)] = current_counts.get((spec_materia, assunto), 0) + 1
            progress = True
            if len(completed) >= minimum_target:
                break
        if not progress:
            break

    if len(completed) < minimum_target:
        same_bank_pool: list[dict] = []
        for spec_materia, assunto in original_available_specs:
            scoped_filters = dict(original_filters)
            scoped_filters["assuntos"] = [assunto]
            same_bank_pool.extend(query_questions(spec_materia, scoped_filters, exclude_qids=seen))
        random.shuffle(same_bank_pool)
        for item in same_bank_pool:
            qid = str(item.get("QID") or "").strip()
            if not qid or qid in seen:
                continue
            completed.append(item)
            seen.add(qid)
            key = _topic_key(item)
            if key[0] and key[1]:
                current_counts[key] = current_counts.get(key, 0) + 1
            if len(completed) >= minimum_target:
                break

    if len(completed) < minimum_target:
        fallback_pool: list[dict] = []
        for spec_materia, assunto in available_specs:
            scoped_filters = dict(completion_filters)
            scoped_filters["assuntos"] = [assunto]
            fallback_pool.extend(query_questions(spec_materia, scoped_filters, exclude_qids=seen))
        random.shuffle(fallback_pool)
        for item in fallback_pool:
            qid = str(item.get("QID") or "").strip()
            if not qid or qid in seen:
                continue
            completed.append(item)
            seen.add(qid)
            key = _topic_key(item)
            if key[0] and key[1]:
                current_counts[key] = current_counts.get(key, 0) + 1
            if len(completed) >= minimum_target:
                break

    if original_banca:
        completed = sorted(
            completed,
            key=lambda item: (0 if str(item.get("Banca") or "").strip() == original_banca else 1),
        )
    return completed


def generate_question_set(
    materia: str,
    content_file_paths: list[str],
    filters: dict | None = None,
    exclude_qids: set[str] | None = None,
    target_override: int | None = None,
) -> list[dict]:
    filters = dict(filters or {})
    exclude_qids = set(exclude_qids or set())
    entries = content_entries_from_files(content_file_paths)
    if not entries and materia:
        entries = [{"materia": materia, "content_name": assunto, "subjects": [assunto]} for assunto in subjects_from_content_files(content_file_paths, materia)]

    available_count_cache: dict[tuple[str, str, tuple[str, ...]], int] = {}

    def available_count(spec_materia: str, assunto: str, excluded: set[str]) -> int:
        key = (spec_materia, assunto, tuple(sorted(str(qid) for qid in excluded)))
        if key not in available_count_cache:
            scoped_filters = dict(filters)
            scoped_filters["assuntos"] = [assunto]
            available_count_cache[key] = count_questions(spec_materia, scoped_filters, excluded)
        return available_count_cache[key]

    all_entries = list(entries)
    available_entries: list[dict] = []
    total_available = 0
    for entry in all_entries:
        entry_materia = str(entry.get("materia") or "").strip()
        subjects = [str(v).strip() for v in (entry.get("subjects") or []) if str(v).strip()]
        entry_total = sum(available_count(entry_materia, assunto, exclude_qids) for assunto in subjects)
        if entry_total > 0:
            available_entries.append(entry)
            total_available += entry_total
    if available_entries:
        entries = available_entries
    elif materia:
        total_available = count_questions(materia, dict(filters), exclude_qids=exclude_qids)

    available_topic_count = len(available_entries)
    target = int(target_override) if target_override else choose_target_question_count(total_available, available_topic_count)
    if target <= 0:
        return []

    selected: list[dict] = []
    used_qids: set[str] = set(exclude_qids)

    if entries:
        divisor = max(1, len(all_entries) or len(entries))
        per_topic = max(1, target // divisor)
        remainder = max(0, target - (per_topic * divisor))
        topic_targets: dict[tuple[str, str], int] = {}
        for idx, entry in enumerate(all_entries or entries):
            key = (str(entry.get("materia") or "").strip(), str(entry.get("content_name") or "").strip())
            topic_targets[key] = per_topic + (1 if idx < remainder else 0)
        for entry in entries:
            entry_key = (str(entry.get("materia") or "").strip(), str(entry.get("content_name") or "").strip())
            topic_limit = max(0, topic_targets.get(entry_key, per_topic))
            if topic_limit <= 0:
                continue
            for item in _query_entry_questions(entry, filters, topic_limit, exclude_qids=used_qids):
                qid = str(item.get("QID") or "").strip()
                if not qid or qid in used_qids:
                    continue
                used_qids.add(qid)
                selected.append(item)

        missing_entries = [entry for entry in all_entries if entry not in available_entries]
        if len(selected) < target and missing_entries:
            for entry in entries:
                if len(selected) >= target:
                    break
                for item in _query_entry_questions(entry, filters, 1, exclude_qids=used_qids):
                    qid = str(item.get("QID") or "").strip()
                    if not qid or qid in used_qids:
                        continue
                    used_qids.add(qid)
                    selected.append(item)
                    break

    random.shuffle(selected)
    return selected


def complete_question_set(
    current_questions: list[dict],
    content_file_paths: list[str],
    filters: dict | None = None,
    minimum_target: int = 20,
    exclude_qids: set[str] | None = None,
) -> list[dict]:
    current_questions = list(current_questions or [])
    minimum_target = max(0, int(minimum_target or 0))
    if len(current_questions) >= minimum_target:
        return current_questions
    completed = list(current_questions)
    seen = {str(q.get("QID") or "").strip() for q in completed if str(q.get("QID") or "").strip()}
    seen.update({str(qid).strip() for qid in (exclude_qids or set()) if str(qid).strip()})

    original_filters = dict(filters or {})
    completion_filters = dict(original_filters)
    original_banca = str(original_filters.get("banca") or "").strip()
    completion_filters.pop("banca", None)
    if original_banca:
        completion_filters["exclude_banca"] = original_banca

    entries = content_entries_from_files(content_file_paths)
    if not entries:
        return completed

    entry_keys = [(str(entry.get("materia") or "").strip(), str(entry.get("content_name") or "").strip()) for entry in entries]
    divisor = max(1, len(entries))
    per_topic = max(1, minimum_target // divisor)
    remainder = max(0, minimum_target - (per_topic * divisor))
    topic_targets: dict[tuple[str, str], int] = {}
    for idx, key in enumerate(entry_keys):
        topic_targets[key] = per_topic + (1 if idx < remainder else 0)

    current_counts: dict[tuple[str, str], int] = {key: 0 for key in entry_keys}
    for question in completed:
        key = _find_entry_key_for_question(question, entries)
        if not key:
            continue
        current_counts[key] = current_counts.get(key, 0) + 1

    available_other_bank: list[dict] = []
    available_same_bank: list[dict] = []
    missing_entry_keys: set[tuple[str, str]] = set()
    for entry in entries:
        key = (str(entry.get("materia") or "").strip(), str(entry.get("content_name") or "").strip())
        other_chunk = _query_entry_questions(entry, completion_filters, 1, exclude_qids=set())
        same_chunk = _query_entry_questions(entry, original_filters, 1, exclude_qids=set())
        if other_chunk:
            available_other_bank.append(entry)
        if same_chunk:
            available_same_bank.append(entry)
        if current_counts.get(key, 0) < topic_targets.get(key, 0):
            missing_entry_keys.add(key)

    def append_entry_questions(pool_entries: list[dict], scoped_filters: dict, only_missing: bool = False):
        nonlocal completed
        progress = False
        ordered_entries = sorted(
            pool_entries,
            key=lambda entry: (
                0 if ((str(entry.get("materia") or "").strip(), str(entry.get("content_name") or "").strip()) in missing_entry_keys) else 1,
                current_counts.get((str(entry.get("materia") or "").strip(), str(entry.get("content_name") or "").strip()), 0),
                strip_accents(str(entry.get("materia") or "")).lower(),
                strip_accents(str(entry.get("content_name") or "")).lower(),
            ),
        )
        for entry in ordered_entries:
            if len(completed) >= minimum_target:
                break
            key = (str(entry.get("materia") or "").strip(), str(entry.get("content_name") or "").strip())
            if only_missing and key not in missing_entry_keys:
                continue
            remaining = max(1, topic_targets.get(key, 0) - current_counts.get(key, 0))
            for item in _query_entry_questions(entry, scoped_filters, remaining, exclude_qids=seen):
                qid = str(item.get("QID") or "").strip()
                if not qid or qid in seen:
                    continue
                completed.append(item)
                seen.add(qid)
                current_counts[key] = current_counts.get(key, 0) + 1
                progress = True
                if current_counts.get(key, 0) >= topic_targets.get(key, 0):
                    missing_entry_keys.discard(key)
                if len(completed) >= minimum_target:
                    break
        return progress

    while len(completed) < minimum_target:
        if not append_entry_questions(available_other_bank, completion_filters, only_missing=True):
            break

    if len(completed) < minimum_target:
        append_entry_questions(available_same_bank, original_filters, only_missing=False)

    if len(completed) < minimum_target:
        append_entry_questions(available_other_bank, completion_filters, only_missing=False)

    if original_banca:
        completed = sorted(
            completed,
            key=lambda item: (0 if str(item.get("Banca") or "").strip() == original_banca else 1),
        )
    return completed
