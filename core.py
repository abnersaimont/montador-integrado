from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from pathlib import Path


SEPARADOR_SL_PATH = r"C:\Users\Abner\Documents\caixinha_sl.indd"
SEPARADOR_OP_PATH = r"C:\Users\Abner\Documents\caixinha_op.indd"

MAPEAMENTOS = [
    {"slBase": r"C:\Users\Abner\Documents\Conteúdo\Matemática", "opBase": r"C:\Users\Abner\Documents\Conteúdo\OP\OP - Matemática"},
    {"slBase": r"C:\Users\Abner\Documents\Conteúdo\Lógica", "opBase": r"C:\Users\Abner\Documents\Conteúdo\OP\OP - Lógica"},
    {"slBase": r"C:\Users\Abner\Documents\Conteúdo\Informática", "opBase": r"C:\Users\Abner\Documents\Conteúdo\OP\OP - Informatica"},
]

MIOLO_SL = r"C:\Users\Abner\Documents\03- SL_MIOLO.indd"
MIOLO_OP = r"C:\Users\Abner\Documents\05- OP_MIOLO.indd"

ROTULO_QUADRO_DESTINO = "quadro_certo"
PASTA_INICIAL = r"C:\Users\Abner\Documents\Conteúdo"

DATA_ROOT = Path(r"C:\Users\Abner\Documents\VS Code\Dados Montador Integrado")
APP_DIR = DATA_ROOT
DB_PATH = DATA_ROOT / "montagens.db"
FINALIZADOS_ROOT = Path(r"D:\Users\Nova Concursos\Documents\Finalizados")
MONTH_FOLDER_NAMES = {
    1: "JAN",
    2: "FEV",
    3: "MAR",
    4: "ABR",
    5: "MAI",
    6: "JUN",
    7: "JUL",
    8: "AGO",
    9: "SET",
    10: "OUT",
    11: "NOV",
    12: "DEZ",
}

INVALID_FILENAME_CHARS = r'<>:"/\|?*'


def ensure_db():
    APP_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    cur = conn.cursor()
    cur.execute(
        """
    CREATE TABLE IF NOT EXISTS paragraphs (
        pid TEXT PRIMARY KEY,
        norm TEXT NOT NULL,
        raw_sample TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """
    )
    cur.execute(
        """
    CREATE TABLE IF NOT EXISTS mappings (
        pid TEXT NOT NULL,
        file_path TEXT NOT NULL,
        position INTEGER NOT NULL,
        use_count INTEGER NOT NULL DEFAULT 1,
        last_used_at TEXT NOT NULL,
        PRIMARY KEY (pid, file_path, position)
    );
    """
    )
    cur.execute(
        """
    CREATE TABLE IF NOT EXISTS bans (
        pid TEXT NOT NULL,
        file_path TEXT NOT NULL,
        ban_count INTEGER NOT NULL DEFAULT 1,
        last_banned_at TEXT NOT NULL,
        PRIMARY KEY (pid, file_path)
    );
    """
    )
    cur.execute(
        """
    CREATE TABLE IF NOT EXISTS learning_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """
    )
    conn.commit()
    return conn


@contextmanager
def db_transaction(conn: sqlite3.Connection):
    try:
        yield conn.cursor()
    except Exception:
        conn.rollback()
        raise
    else:
        conn.commit()


def now_iso():
    return datetime.datetime.now().isoformat(timespec="seconds")


def sha1(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()


def strip_accents(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFD", s)
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn")


def norm_text(s: str) -> str:
    if not s:
        return ""
    s = strip_accents(s.lower())
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip()
    return s


GENERIC_LEARNING_TOKENS = {
    "ano",
    "anos",
    "aspectos",
    "basico",
    "basicos",
    "conceito",
    "conceitos",
    "conteudo",
    "conteudos",
    "elemento",
    "elementos",
    "estudo",
    "estudos",
    "fundamento",
    "fundamentos",
    "geral",
    "gerais",
    "introducao",
    "introducoes",
    "modulo",
    "modulos",
    "noções",
    "nocoes",
    "parte",
    "partes",
    "pratica",
    "praticas",
    "principio",
    "principios",
    "tema",
    "temas",
    "topico",
    "topicos",
    "sistema",
    "sistemas",
}


def text_tokens(s: str) -> list[str]:
    norm = norm_text(s)
    if not norm:
        return []
    tokens = []
    seen = set()
    for token in norm.split():
        if len(token) < 4:
            continue
        if token in GENERIC_LEARNING_TOKENS:
            continue
        if token in seen:
            continue
        seen.add(token)
        tokens.append(token)
    return tokens


def upsert_paragraph(conn, raw_paragraph: str, *, commit: bool = True, cursor: sqlite3.Cursor | None = None) -> str:
    norm = norm_text(raw_paragraph)
    pid = sha1(norm)
    cur = cursor or conn.cursor()
    cur.execute("SELECT pid FROM paragraphs WHERE pid=?", (pid,))
    if cur.fetchone():
        cur.execute("UPDATE paragraphs SET updated_at=? WHERE pid=?", (now_iso(), pid))
    else:
        cur.execute(
            "INSERT INTO paragraphs(pid, norm, raw_sample, created_at, updated_at) VALUES (?,?,?,?,?)",
            (pid, norm, raw_paragraph, now_iso(), now_iso()),
        )
    if commit and cursor is None:
        conn.commit()
    return pid


def record_positive(conn, pid: str, file_path: str, position: int, *, commit: bool = True, cursor: sqlite3.Cursor | None = None):
    cur = cursor or conn.cursor()
    cur.execute(
        """
        INSERT INTO mappings(pid, file_path, position, use_count, last_used_at)
        VALUES (?, ?, ?, 1, ?)
        ON CONFLICT(pid, file_path, position)
        DO UPDATE SET use_count = use_count + 1, last_used_at = excluded.last_used_at
    """,
        (pid, str(Path(file_path)), int(position), now_iso()),
    )
    if commit and cursor is None:
        conn.commit()


def record_negative(conn, pid: str, file_path: str, *, commit: bool = True, cursor: sqlite3.Cursor | None = None):
    cur = cursor or conn.cursor()
    cur.execute(
        """
        INSERT INTO bans(pid, file_path, ban_count, last_banned_at)
        VALUES (?, ?, 1, ?)
        ON CONFLICT(pid, file_path)
        DO UPDATE SET ban_count = ban_count + 1, last_banned_at = excluded.last_banned_at
    """,
        (pid, str(Path(file_path)), now_iso()),
    )
    if commit and cursor is None:
        conn.commit()


def get_learning_meta(conn, key: str, default: str = "") -> str:
    cur = conn.cursor()
    cur.execute("SELECT value FROM learning_meta WHERE key = ?", (str(key),))
    row = cur.fetchone()
    return str(row[0]) if row and row[0] is not None else default


def set_learning_meta(conn, key: str, value: str, *, commit: bool = True, cursor: sqlite3.Cursor | None = None):
    cur = cursor or conn.cursor()
    cur.execute(
        """
        INSERT INTO learning_meta(key, value)
        VALUES (?, ?)
        ON CONFLICT(key)
        DO UPDATE SET value = excluded.value
        """,
        (str(key), str(value)),
    )
    if commit and cursor is None:
        conn.commit()


def ensure_approx_learning_reset(conn) -> str:
    key = "approx_learning_reset_at"
    existing = get_learning_meta(conn, key, "")
    if existing:
        return existing
    value = now_iso()
    set_learning_meta(conn, key, value)
    return value


def reset_learning_to_literal(conn) -> bool:
    applied_key = "literal_learning_reset_applied_v1"
    if get_learning_meta(conn, applied_key, ""):
        return False

    cur = conn.cursor()
    cur.execute("SELECT pid, norm FROM paragraphs")
    paragraph_norms = {str(pid): str(norm or "") for pid, norm in cur.fetchall()}

    cur.execute("SELECT pid, file_path, position, use_count, last_used_at FROM mappings")
    rows = cur.fetchall()
    kept_rows = []
    kept_pids = set()
    for pid, file_path, position, use_count, last_used_at in rows:
        paragraph_norm = paragraph_norms.get(str(pid), "")
        file_norm = norm_text(display_name_file(str(file_path or "")))
        if paragraph_norm and file_norm and paragraph_norm == file_norm:
            kept_rows.append((str(pid), str(Path(file_path)), int(position or 1), int(use_count or 1), str(last_used_at or now_iso())))
            kept_pids.add(str(pid))

    with db_transaction(conn) as tx:
        tx.execute("DELETE FROM mappings")
        tx.execute("DELETE FROM bans")
        if kept_pids:
            placeholders = ",".join("?" for _ in kept_pids)
            tx.execute(f"DELETE FROM paragraphs WHERE pid NOT IN ({placeholders})", tuple(sorted(kept_pids)))
        else:
            tx.execute("DELETE FROM paragraphs")
        for pid, file_path, position, use_count, last_used_at in kept_rows:
            tx.execute(
                """
                INSERT INTO mappings(pid, file_path, position, use_count, last_used_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (pid, file_path, position, use_count, last_used_at),
            )
        tx.execute(
            """
            INSERT INTO learning_meta(key, value)
            VALUES (?, ?)
            ON CONFLICT(key)
            DO UPDATE SET value = excluded.value
            """,
            (applied_key, now_iso()),
        )

    set_learning_meta(conn, "approx_learning_reset_at", now_iso())
    return True


def norm_path(p: str) -> str:
    try:
        return str(Path(p).resolve())
    except Exception:
        return str(Path(p))


def display_name_file(path_str: str) -> str:
    return Path(path_str).stem


def short_title(s: str, maxlen=120) -> str:
    s = re.sub(r"\s+", " ", (s or "").strip())
    return s if len(s) <= maxlen else s[: maxlen - 1] + "..."


def encontrar_equivalente_op(file_sl: str) -> str:
    sl_abs = norm_path(file_sl)
    sl_lower = sl_abs.lower()
    for m in MAPEAMENTOS:
        sl_base = norm_path(m["slBase"])
        op_base = norm_path(m["opBase"])
        if sl_lower.startswith(sl_base.lower()):
            rel = sl_abs[len(sl_base) :].lstrip("\\/")
            cand = norm_path(os.path.join(op_base, rel))
            return cand if Path(cand).exists() else sl_abs
    return sl_abs


def normalize_edital_text(raw: str):
    if raw is None:
        return "", []
    txt = raw.replace("\r\n", "\n").replace("\n", "\r")
    txt = re.sub(r"(\r\s*){2,}", r"\r", txt)
    parts = [p for p in txt.split("\r") if p != ""]
    return txt, parts


def parse_edital_input(raw: str):
    txt, parts = normalize_edital_text(raw)
    if not parts:
        return txt, [], ""
    if len(parts) == 1:
        return txt, [], parts[0].strip()
    return txt, parts[:-1], parts[-1].strip()


def looks_like_output_sku(value: str) -> bool:
    text = str(value or "").strip()
    return bool(re.match(r"^(SL|OP)-.+", text, flags=re.IGNORECASE))


def sanitize_output_name(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    text = text.replace("/", "-").replace("\\", "-")
    text = re.sub(r'[<>:"|?*]', "-", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text.rstrip(". ")


def build_output_names(output_name_base: str) -> tuple[str, str]:
    base = sanitize_output_name(output_name_base)
    if not base:
        return "", ""
    sl_name = base
    if re.match(r"^\s*SL-", base, flags=re.IGNORECASE):
        op_name = re.sub(r"^\s*SL-", "OP-", base, count=1, flags=re.IGNORECASE)
    elif re.match(r"^\s*OP-", base, flags=re.IGNORECASE):
        sl_name = re.sub(r"^\s*OP-", "SL-", base, count=1, flags=re.IGNORECASE)
        op_name = base
    else:
        op_name = base
    return sl_name, op_name


def current_finalizados_dir(now: datetime.datetime | None = None) -> Path:
    now = now or datetime.datetime.now()
    month_dir = FINALIZADOS_ROOT / MONTH_FOLDER_NAMES[now.month]
    month_dir.mkdir(parents=True, exist_ok=True)
    return month_dir


def downloads_dir() -> Path:
    try:
        return Path(os.path.join(os.path.expanduser("~"), "Downloads"))
    except Exception:
        return Path.cwd()


def build_payload(
    edital_raw: str,
    edital_paragraphs: list[str],
    output_name_base: str,
    all_items: list[dict],
    assemble_sl: bool,
    assemble_op: bool,
    question_result: dict | None = None,
):
    payload_items = list(all_items)
    payload_paragraphs = list(edital_paragraphs)

    if question_result is not None:
        payload_items.append(
            {
                "path": SEPARADOR_SL_PATH,
                "display_name": "QUESTOES",
                "is_separator": True,
                "sep_title": "QUESTÕES",
            }
        )
        payload_items.append(
            {
                "path": SEPARADOR_SL_PATH,
                "display_name": "GABARITO",
                "is_separator": True,
                "sep_title": "GABARITO",
            }
        )
        payload_paragraphs.append("QUESTÕES")
        payload_paragraphs.append("GABARITO")

    mapping_op = []
    if assemble_op:
        for item in payload_items:
            if item.get("is_separator"):
                mapping_op.append({"sl": SEPARADOR_SL_PATH, "op": SEPARADOR_OP_PATH})
            else:
                mapping_op.append({"sl": item["path"], "op": encontrar_equivalente_op(item["path"])})

    output_name_sl, output_name_op = build_output_names(output_name_base)
    output_dir = current_finalizados_dir()

    payload = {
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "rotulo_quadro_destino": ROTULO_QUADRO_DESTINO,
        "miolo_sl": MIOLO_SL,
        "miolo_op": MIOLO_OP,
        "assemble_SL": assemble_sl,
        "assemble_OP": assemble_op,
        "selected_files": payload_items,
        "mapping_OP": mapping_op,
        "edital_raw": edital_raw,
        "edital_paragraphs": payload_paragraphs,
        "apostila_output_base": output_name_base,
        "apostila_output_name_sl": output_name_sl,
        "apostila_output_name_op": output_name_op,
        "apostila_output_dir": str(output_dir),
        "apostila_output_path_sl": str((output_dir / f"{output_name_sl}.indd").resolve()) if output_name_sl else "",
        "apostila_output_path_op": str((output_dir / f"{output_name_op}.indd").resolve()) if output_name_op else "",
    }
    if question_result:
        payload["questoes_selected"] = question_result.get("questions", [])
        payload["questoes_selected_sl"] = question_result.get("questions_sl", question_result.get("questions", []))
        payload["questoes_selected_op"] = question_result.get("questions_op", question_result.get("questions", []))
        payload["gabarito"] = question_result.get("answer_key", [])
        payload["question_flow"] = question_result.get("question_flow", [])
    return payload


def write_payload_json(payload: dict) -> Path:
    outdir = downloads_dir()
    outdir.mkdir(parents=True, exist_ok=True)
    base_name = sanitize_output_name(str(payload.get("apostila_output_base") or "").strip()) or "Apostila"
    out = outdir / f"{base_name}.json"
    i = 2
    while out.exists():
        out = outdir / f"{base_name} ({i}).json"
        i += 1
    with open(out, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return out
