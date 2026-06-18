from __future__ import annotations

import json
import os
import subprocess
import sys
import re
import html
import tempfile
import time
from urllib.parse import unquote
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from core import norm_path
from questions import (
    _find_entry_key_for_question,
    content_entries_from_files,
    content_files_without_questions,
    count_questions,
    DEFAULT_LEVELS,
    MODALIDADE_CERTO_ERRADO,
    MODALIDADE_MULTIPLA_ESCOLHA,
    QUESTION_MODALITIES,
    delete_question_from_bank,
    ensure_bank_root,
    get_subject_alias_mapping,
    get_filter_options,
    infer_materia_from_path,
    list_content_subjects_for_material,
    list_materials,
    list_all_bank_options,
    list_explicit_only_bancas,
    load_question_by_qid,
    media_root_path,
    list_subject_choices_for_mapping,
    query_questions,
    search_questions_for_management,
    set_explicit_only_bancas,
    subject_options_map_from_content_files,
    subject_options_for_material,
    upsert_subject_alias_mapping,
    update_question_in_bank,
)
from ui_workers import (
    TaskThread,
    complete_question_sets_task,
    generate_question_sets_task,
    open_captador_task,
    temporary_capture_task,
)

Q = QtCore
W = QtWidgets
MANAGEMENT_LOG_PATH = Path(tempfile.gettempdir()) / "management_perf_log.txt"


def _log_management_perf(message: str):
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        with MANAGEMENT_LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(f"[{timestamp}] [question_ui] {message}\n")
    except Exception:
        pass


def _ano_format(value: str) -> str:
    ano_raw = str(value or "")
    ano_match = re.search(r"(19|20)\d{2}", ano_raw)
    return ano_match.group(0) if ano_match else ano_raw


def _gabarito_options_for_modalidade(modalidade: str) -> list[str]:
    if str(modalidade or "").strip() == MODALIDADE_CERTO_ERRADO:
        return ["", "CERTO", "ERRADO"]
    return ["", "A", "B", "C", "D", "E"]


def _next_question_round(count: int) -> int:
    count = max(0, int(count or 0))
    if count <= 0:
        return 0
    for target in (20, 25, 30, 35):
        if count < target:
            return target
    return count


def _distribution_by_assunto(questions: list[dict]) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for question in questions or []:
        assunto = str(question.get("Assunto") or "").strip() or "(Sem assunto)"
        counts[assunto] = counts.get(assunto, 0) + 1
    return sorted(counts.items(), key=lambda item: (-item[1], item[0].lower()))


def _run_management_subprocess(payload: dict):
    started = time.perf_counter()
    script_path = Path(__file__).with_name("management_ops.py")
    fd, temp_path = tempfile.mkstemp(prefix="management-op-", suffix=".json")
    try:
        import os
        os.close(fd)
    except Exception:
        pass
    Path(temp_path).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    try:
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        completed = subprocess.run(
            [sys.executable, str(script_path), "--payload", temp_path],
            cwd=str(script_path.parent),
            capture_output=True,
            text=False,
            env=env,
        )
        _log_management_perf(
            f"subprocess_completed op={payload.get('op')} returncode={completed.returncode} elapsed={time.perf_counter() - started:.4f}s"
        )
        stdout_bytes = completed.stdout or b""
        stderr_bytes = completed.stderr or b""
        stdout = stdout_bytes.decode("utf-8", errors="replace").strip()
        stderr = stderr_bytes.decode("utf-8", errors="replace").strip()
        lines = [line.strip() for line in stdout.splitlines() if line.strip()]
        raw_json = lines[-1] if lines else ""
        data = {}
        if raw_json:
            try:
                data = json.loads(raw_json)
            except Exception:
                data = {}
        if completed.returncode != 0 and not data:
            raise RuntimeError(stderr or stdout or "Falha ao executar operação de gerenciamento.")
        if not data.get("ok"):
            error_text = str(data.get("error") or "").strip()
            if not error_text:
                error_text = stderr or stdout or "Falha ao executar operação de gerenciamento."
            raise RuntimeError(error_text)
        _log_management_perf(
            f"subprocess_parsed_ok op={payload.get('op')} elapsed={time.perf_counter() - started:.4f}s"
        )
        return data.get("result")
    finally:
        try:
            Path(temp_path).unlink(missing_ok=True)
        except Exception:
            pass


def _save_management_question_task(original_question: dict, updated_record: dict) -> dict:
    return dict(
        _run_management_subprocess(
            {
                "op": "save",
                "original_question": dict(original_question or {}),
                "updated_record": dict(updated_record or {}),
            }
        )
        or {}
    )


def _delete_management_questions_task(questions: list[dict]) -> int:
    return int(
        _run_management_subprocess(
            {
                "op": "delete",
                "items": [dict(question or {}) for question in (questions or [])],
            }
        )
        or 0
    )


def _bulk_update_management_questions_task(questions: list[dict], updates: dict, materia_fallback: str) -> int:
    operations: list[dict] = []
    for question in questions or []:
        record = dict(question or {})
        for key, value in dict(updates or {}).items():
            record[key] = value
        record = _normalize_record_modalidade(record)
        operations.append(
            {
                "original_materia": str(question.get("Materia") or ""),
                "original_qid": str(question.get("QID") or ""),
                "materia": str(record.get("Materia") or materia_fallback),
                "assunto": str(record.get("Assunto") or ""),
                "nivel": str(record.get("Nivel") or ""),
                "record": record,
            }
        )
    return int(_run_management_subprocess({"op": "bulk_update", "operations": operations}) or 0)


def _search_management_questions_task(materia: str, filters: dict, limit: int = 500) -> list[dict]:
    started = time.perf_counter()
    results = list(search_questions_for_management(materia, dict(filters or {}), limit=limit) or [])
    _log_management_perf(
        f"search_task_end materia={materia} count={len(results)} elapsed={time.perf_counter() - started:.4f}s"
    )
    return results


def _entry_count_for_filters(entry: dict, filters: dict) -> int:
    materia = str(entry.get("materia") or "").strip()
    if not materia:
        return 0
    total = 0
    seen_subjects: set[str] = set()
    for assunto in entry.get("subjects") or []:
        assunto_txt = str(assunto or "").strip()
        if not assunto_txt or assunto_txt in seen_subjects:
            continue
        seen_subjects.add(assunto_txt)
        scoped = dict(filters or {})
        scoped["assuntos"] = [assunto_txt]
        total += count_questions(materia, scoped)
    return total


def _normalize_record_modalidade(record: dict) -> dict:
    normalized = dict(record)
    modalidade = str(normalized.get("Modalidade") or MODALIDADE_MULTIPLA_ESCOLHA).strip() or MODALIDADE_MULTIPLA_ESCOLHA
    normalized["Modalidade"] = modalidade
    if modalidade == MODALIDADE_CERTO_ERRADO:
        normalized["AlternativaA"] = str(normalized.get("AlternativaA") or "").strip() or "Certo"
        normalized["AlternativaB"] = str(normalized.get("AlternativaB") or "").strip() or "Errado"
        normalized["AlternativaC"] = ""
        normalized["AlternativaD"] = ""
        normalized["AlternativaE"] = ""
        normalized["AlternativaCHTML"] = ""
        normalized["AlternativaDHTML"] = ""
        normalized["AlternativaEHTML"] = ""
        gabarito = str(normalized.get("Gabarito") or "").strip().upper()
        normalized["Gabarito"] = gabarito if gabarito in {"CERTO", "ERRADO"} else ""
    return normalized


def _clean_alt_value(value: str, expected_letter: str | None = None) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if not expected_letter:
        return text
    pattern_same_letter = re.compile(
        rf"^\s*{re.escape(expected_letter)}\s+(?={re.escape(expected_letter)}[\s\.\)\]\-:]|\d|[\(\[\{{<])",
        flags=re.IGNORECASE,
    )
    pattern_punctuated = re.compile(
        rf"^\s*{re.escape(expected_letter)}[\.\)\]\-:]\s*",
        flags=re.IGNORECASE,
    )
    if pattern_same_letter.search(text):
        return pattern_same_letter.sub("", text, count=1).strip()
    if pattern_punctuated.search(text):
        return pattern_punctuated.sub("", text, count=1).strip()
    return text


def _render_block_html(html_value, plain_value) -> str:
    html_value = str(html_value or "").strip()
    if html_value:
        return f"<div class='block'>{_sanitize_question_html(html_value)}</div>"
    plain_value = str(plain_value or "").strip()
    if not plain_value:
        return ""
    return "<div class='block'><p>" + html.escape(plain_value).replace("\n", "<br>") + "</p></div>"


def _render_alt_html(html_value, plain_value) -> str:
    html_value = str(html_value or "").strip()
    if html_value:
        sanitized = _sanitize_question_html(html_value)
        return re.sub(r"^\s*<p>(.*?)</p>\s*$", r"\1", sanitized, flags=re.IGNORECASE | re.DOTALL)
    return html.escape(str(plain_value or "").strip()).replace("\n", "<br>")


def _sanitize_question_html(value: str) -> str:
    allowed = {"p", "br", "b", "u", "sup", "sub", "strong", "em", "span", "i", "img"}
    text = str(value or "")

    def repl(match: re.Match) -> str:
        tag_name = str(match.group(1) or "").lower()
        full = str(match.group(0) or "")
        if tag_name in allowed:
            return full
        return html.escape(full)

    return re.sub(r"<\s*/?\s*([a-zA-Z0-9]+)(?:\s[^>]*)?>", repl, text)


def _resolve_preview_image_path(question: dict, path_value) -> Path | None:
    raw_path = str(path_value or "").strip()
    if not raw_path:
        return None
    candidate = Path(raw_path)
    if candidate.exists():
        return candidate

    file_name = candidate.name
    materia = str(question.get("Materia") or "").strip()
    qid = str(question.get("QID") or "").strip()
    media_dir = str(question.get("MediaDir") or "").strip()

    fallback_candidates: list[Path] = []
    if media_dir:
        fallback_candidates.append(Path(media_dir) / file_name)
    if materia and qid:
        fallback_candidates.append(media_root_path(materia) / qid / file_name)

    for fallback in fallback_candidates:
        if fallback.exists():
            return fallback
    return None


def _image_tag_for_path(question: dict, path_value) -> str:
    p = _resolve_preview_image_path(question, path_value)
    if p is None or not p.exists():
        return ""
    return f"<img src='{p.resolve().as_uri()}'>"


def _apply_placeholder_images(content_html: str, placeholders: dict[str, str]) -> str:
    rendered = str(content_html or "")
    if not rendered or not placeholders:
        return rendered
    for placeholder, img_html in placeholders.items():
        if not placeholder or not img_html:
            continue
        rendered = rendered.replace(html.escape(placeholder), img_html)
        rendered = rendered.replace(placeholder, img_html)
    return rendered


def _question_placeholder_map(question: dict) -> dict[str, str]:
    mapping: dict[str, str] = {}

    def add_mapping(placeholder, path_value):
        placeholder_text = str(placeholder or "").strip()
        tag = _image_tag_for_path(question, path_value)
        if not placeholder_text or not tag:
            return
        variants = {
            placeholder_text,
            html.escape(placeholder_text),
            unquote(placeholder_text),
            html.escape(unquote(placeholder_text)),
        }
        for variant in variants:
            if variant:
                mapping[variant] = tag

    for info in question.get("ImagensInfo", []) or []:
        add_mapping((info or {}).get("placeholder"), (info or {}).get("path"))
    for info in question.get("TextoAssociadoImagensInfo", []) or []:
        add_mapping((info or {}).get("placeholder"), (info or {}).get("path"))
    for placeholder, path_value in (question.get("MapaImagens") or {}).items():
        add_mapping(placeholder, path_value)
    for item in question.get("TextoAssociadoMapaImagens", []) or []:
        if isinstance(item, dict):
            add_mapping(item.get("placeholder"), item.get("path"))
    return mapping


def _question_placeholder_paths(question: dict) -> set[str]:
    paths: set[str] = set()
    for collection_name in ["ImagensInfo", "TextoAssociadoImagensInfo"]:
        for info in question.get(collection_name, []) or []:
            path_value = str((info or {}).get("path") or "").strip()
            resolved = _resolve_preview_image_path(question, path_value)
            if resolved is not None:
                paths.add(str(resolved))
    for path_value in (question.get("MapaImagens") or {}).values():
        resolved = _resolve_preview_image_path(question, path_value)
        if resolved is not None:
            paths.add(str(resolved))
    for item in question.get("TextoAssociadoMapaImagens", []) or []:
        if isinstance(item, dict):
            resolved = _resolve_preview_image_path(question, item.get("path"))
            if resolved is not None:
                paths.add(str(resolved))
    return paths


def build_question_preview_html(question: dict) -> str:
    if not question:
        return "<html><body><p>Selecione uma questão.</p></body></html>"

    def esc(v):
        return html.escape(str(v or ""))

    placeholder_map = _question_placeholder_map(question)
    placeholder_paths = _question_placeholder_paths(question)

    parts = [
        "<html><head><meta charset='utf-8'>"
        "<style>"
        "body{font-family:Calibri,Arial,sans-serif;font-size:13px;padding:10px;line-height:1.35;}"
        "h3{margin:0 0 8px 0;font-size:15px;}"
        ".meta{color:#444;display:block;margin:0 0 12px 0;}"
        ".block{display:block;margin:0 0 12px 0;}"
        ".alt{display:block;margin:4px 0 0 18px;}"
        "img{max-width:100%;height:auto;display:block;margin:8px auto;}"
        ".resp{margin-top:12px;font-weight:bold;}"
        "</style></head><body>"
    ]
    parts.append(f"<h3>{esc(question.get('QID'))} - {esc(question.get('Assunto'))}</h3>")
    meta = " - ".join([v for v in [question.get("Banca"), _ano_format(question.get("Ano"))] if str(v or "").strip()])
    if meta:
        parts.append(f"<div class='meta'>{esc(meta)}</div>")
    texto_associado = _render_block_html(
        _apply_placeholder_images(question.get("TextoAssociadoHTML"), placeholder_map),
        question.get("TextoAssociado"),
    )
    if texto_associado:
        parts.append(texto_associado)
    enunciado = _render_block_html(
        _apply_placeholder_images(question.get("EnunciadoHTML"), placeholder_map),
        question.get("Enunciado"),
    )
    if enunciado:
        parts.append(enunciado)
    for letra, html_key, plain_key in [
        ("A", "AlternativaAHTML", "AlternativaA"),
        ("B", "AlternativaBHTML", "AlternativaB"),
        ("C", "AlternativaCHTML", "AlternativaC"),
        ("D", "AlternativaDHTML", "AlternativaD"),
        ("E", "AlternativaEHTML", "AlternativaE"),
    ]:
        alt_html = _render_alt_html(
            _apply_placeholder_images(question.get(html_key), placeholder_map),
            _clean_alt_value(question.get(plain_key)),
        )
        if alt_html:
            parts.append(f"<div class='alt'><strong>({letra})</strong> {alt_html}</div>")
    for path in question.get("Imagens", []) or []:
        p = _resolve_preview_image_path(question, path)
        if p is not None and str(p) not in placeholder_paths:
            parts.append(f"<img src='{p.resolve().as_uri()}'>")
    parts.append(f"<div class='resp'>Gabarito: {esc(question.get('Gabarito'))}</div>")
    parts.append("</body></html>")
    return "".join(parts)


class QuestionPreviewWidget(W.QTextBrowser):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setOpenExternalLinks(False)
        self.setReadOnly(True)
        self.show_question(None)

    def show_question(self, question: dict | None):
        self.setHtml(build_question_preview_html(question or {}))


class QuestionPreviewDialog(W.QDialog):
    def __init__(self, question: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Preview da questão {str((question or {}).get('QID') or '').strip()}")
        self.resize(820, 720)
        lay = W.QVBoxLayout(self)
        preview = QuestionPreviewWidget(self)
        preview.show_question(question or {})
        lay.addWidget(preview, 1)
        btn = W.QDialogButtonBox(W.QDialogButtonBox.Close)
        btn.rejected.connect(self.reject)
        btn.accepted.connect(self.accept)
        lay.addWidget(btn)


class QuestionEditorDialog(W.QDialog):
    def __init__(self, question: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Editar questão {question.get('QID') or ''}")
        self.resize(1120, 760)
        self.original_question = dict(question)
        self.question = dict(question)
        self.deleted = False
        self._build_ui()
        self._load()

    def _build_ui(self):
        lay = W.QHBoxLayout(self)
        split = W.QSplitter(Q.Qt.Horizontal)
        lay.addWidget(split)

        form_box = W.QWidget()
        form_lay = W.QVBoxLayout(form_box)
        grid = W.QFormLayout()
        self.edQid = W.QLineEdit()
        self.edQid.setReadOnly(True)
        self.edMateria = W.QComboBox()
        self.edMateria.addItems(list_materials())
        self.edAssunto = W.QComboBox()
        self.edBanca = W.QLineEdit()
        self.edBanca.setReadOnly(True)
        self.edAno = W.QLineEdit()
        self.edAno.setReadOnly(True)
        self.edNivel = W.QComboBox()
        self.edNivel.addItems(DEFAULT_LEVELS)
        self.edModalidade = W.QComboBox()
        self.edModalidade.addItems(QUESTION_MODALITIES)
        self.edGabarito = W.QComboBox()
        grid.addRow("QID", self.edQid)
        grid.addRow("Banca", self.edBanca)
        grid.addRow("Ano", self.edAno)
        grid.addRow("Matéria", self.edMateria)
        grid.addRow("Assunto", self.edAssunto)
        grid.addRow("Nível", self.edNivel)
        grid.addRow("Modalidade", self.edModalidade)
        grid.addRow("Gabarito", self.edGabarito)
        form_lay.addLayout(grid)

        self.edTextoAssociado = W.QPlainTextEdit()
        self.edEnunciado = W.QPlainTextEdit()
        self.edAltA = W.QPlainTextEdit()
        self.edAltB = W.QPlainTextEdit()
        self.edAltC = W.QPlainTextEdit()
        self.edAltD = W.QPlainTextEdit()
        self.edAltE = W.QPlainTextEdit()
        for label, widget in [
            ("Texto associado", self.edTextoAssociado),
            ("Enunciado", self.edEnunciado),
            ("Alternativa A", self.edAltA),
            ("Alternativa B", self.edAltB),
            ("Alternativa C", self.edAltC),
            ("Alternativa D", self.edAltD),
            ("Alternativa E", self.edAltE),
        ]:
            form_lay.addWidget(W.QLabel(label))
            form_lay.addWidget(widget, 1 if label == "Enunciado" else 0)

        btns = W.QHBoxLayout()
        self.btnDelete = W.QPushButton("Excluir")
        self.btnSave = W.QPushButton("Salvar")
        self.btnCancel = W.QPushButton("Cancelar")
        self.btnDelete.clicked.connect(self._delete)
        self.btnSave.clicked.connect(self._save)
        self.btnCancel.clicked.connect(self.reject)
        btns.addWidget(self.btnDelete)
        btns.addStretch(1)
        btns.addWidget(self.btnSave)
        btns.addWidget(self.btnCancel)
        form_lay.addLayout(btns)

        split.addWidget(form_box)
        self.preview = QuestionPreviewWidget()
        split.addWidget(self.preview)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)

        self.edMateria.currentTextChanged.connect(self._refresh_subject_options)
        self.edModalidade.currentTextChanged.connect(self._refresh_gabarito_options)
        for widget in [
            self.edQid, self.edMateria, self.edAssunto, self.edBanca, self.edAno, self.edNivel, self.edModalidade, self.edGabarito,
            self.edTextoAssociado, self.edEnunciado, self.edAltA, self.edAltB, self.edAltC, self.edAltD, self.edAltE,
        ]:
            if hasattr(widget, "textChanged"):
                widget.textChanged.connect(self._refresh_preview)
            elif hasattr(widget, "currentTextChanged"):
                widget.currentTextChanged.connect(self._refresh_preview)

    def _load(self):
        q = self.question
        self.edQid.setText(str(q.get("QID") or ""))
        idx = self.edMateria.findText(str(q.get("Materia") or ""))
        if idx >= 0:
            self.edMateria.setCurrentIndex(idx)
        self._refresh_subject_options()
        idx_a = self.edAssunto.findText(str(q.get("Assunto") or ""))
        if idx_a >= 0:
            self.edAssunto.setCurrentIndex(idx_a)
        self.edBanca.setText(str(q.get("Banca") or ""))
        self.edAno.setText(_ano_format(q.get("Ano")))
        idx_n = self.edNivel.findText(str(q.get("Nivel") or ""))
        if idx_n >= 0:
            self.edNivel.setCurrentIndex(idx_n)
        modalidade = str(q.get("Modalidade") or MODALIDADE_MULTIPLA_ESCOLHA)
        idx_m = self.edModalidade.findText(modalidade)
        if idx_m >= 0:
            self.edModalidade.setCurrentIndex(idx_m)
        self._refresh_gabarito_options()
        idx_g = self.edGabarito.findText(str(q.get("Gabarito") or ""))
        if idx_g >= 0:
            self.edGabarito.setCurrentIndex(idx_g)
        self.edTextoAssociado.setPlainText(str(q.get("TextoAssociado") or ""))
        self.edEnunciado.setPlainText(str(q.get("Enunciado") or ""))
        self.edAltA.setPlainText(_clean_alt_value(q.get("AlternativaA"), "A"))
        self.edAltB.setPlainText(_clean_alt_value(q.get("AlternativaB"), "B"))
        self.edAltC.setPlainText(_clean_alt_value(q.get("AlternativaC"), "C"))
        self.edAltD.setPlainText(_clean_alt_value(q.get("AlternativaD"), "D"))
        self.edAltE.setPlainText(_clean_alt_value(q.get("AlternativaE"), "E"))
        self._refresh_preview()

    def _refresh_subject_options(self, *args):
        materia = self.edMateria.currentText().strip()
        assuntos = subject_options_for_material(materia)
        current = self.edAssunto.currentText().strip()
        self.edAssunto.blockSignals(True)
        self.edAssunto.clear()
        self.edAssunto.addItems(assuntos)
        idx = self.edAssunto.findText(current)
        if idx >= 0:
            self.edAssunto.setCurrentIndex(idx)
        elif assuntos:
            self.edAssunto.setCurrentIndex(0)
        self.edAssunto.blockSignals(False)
        self._refresh_preview()

    def _refresh_gabarito_options(self, *args):
        current = self.edGabarito.currentText().strip()
        self.edGabarito.blockSignals(True)
        self.edGabarito.clear()
        self.edGabarito.addItems(_gabarito_options_for_modalidade(self.edModalidade.currentText().strip()))
        idx = self.edGabarito.findText(current)
        if idx >= 0:
            self.edGabarito.setCurrentIndex(idx)
        else:
            self.edGabarito.setCurrentIndex(0)
        self.edGabarito.blockSignals(False)
        self._refresh_preview()

    def _build_record(self) -> dict:
        record = dict(self.question)
        original_texto_associado = str(self.question.get("TextoAssociado") or "").strip()
        original_enunciado = str(self.question.get("Enunciado") or "").strip()
        original_alt_a = _clean_alt_value(self.question.get("AlternativaA"), "A")
        original_alt_b = _clean_alt_value(self.question.get("AlternativaB"), "B")
        original_alt_c = _clean_alt_value(self.question.get("AlternativaC"), "C")
        original_alt_d = _clean_alt_value(self.question.get("AlternativaD"), "D")
        original_alt_e = _clean_alt_value(self.question.get("AlternativaE"), "E")

        texto_associado = self.edTextoAssociado.toPlainText().strip()
        enunciado = self.edEnunciado.toPlainText().strip()
        alt_a = self.edAltA.toPlainText().strip()
        alt_b = self.edAltB.toPlainText().strip()
        alt_c = self.edAltC.toPlainText().strip()
        alt_d = self.edAltD.toPlainText().strip()
        alt_e = self.edAltE.toPlainText().strip()

        record["QID"] = self.edQid.text().strip()
        record["Materia"] = self.edMateria.currentText().strip()
        record["Assunto"] = self.edAssunto.currentText().strip()
        record["Banca"] = self.edBanca.text().strip()
        record["Ano"] = _ano_format(self.question.get("Ano"))
        record["Nivel"] = self.edNivel.currentText().strip()
        record["Modalidade"] = self.edModalidade.currentText().strip() or MODALIDADE_MULTIPLA_ESCOLHA
        record["Gabarito"] = self.edGabarito.currentText().strip()
        record["TextoAssociado"] = texto_associado
        record["Enunciado"] = enunciado
        record["AlternativaA"] = alt_a
        record["AlternativaB"] = alt_b
        record["AlternativaC"] = alt_c
        record["AlternativaD"] = alt_d
        record["AlternativaE"] = alt_e
        record["TextoAssociadoHTML"] = self.question.get("TextoAssociadoHTML", "") if texto_associado == original_texto_associado else ""
        record["EnunciadoHTML"] = self.question.get("EnunciadoHTML", "") if enunciado == original_enunciado else ""
        record["AlternativaAHTML"] = self.question.get("AlternativaAHTML", "") if alt_a == original_alt_a else ""
        record["AlternativaBHTML"] = self.question.get("AlternativaBHTML", "") if alt_b == original_alt_b else ""
        record["AlternativaCHTML"] = self.question.get("AlternativaCHTML", "") if alt_c == original_alt_c else ""
        record["AlternativaDHTML"] = self.question.get("AlternativaDHTML", "") if alt_d == original_alt_d else ""
        record["AlternativaEHTML"] = self.question.get("AlternativaEHTML", "") if alt_e == original_alt_e else ""
        return _normalize_record_modalidade(record)

    def _refresh_preview(self, *args):
        self.preview.show_question(self._build_record())

    def _save(self):
        record = self._build_record()
        if not record["QID"] or not record["Materia"] or not record["Assunto"] or not record["Nivel"]:
            W.QMessageBox.warning(self, "Campos obrigatórios", "Preencha QID, matéria, assunto e nível.")
            return
        self.question = record
        self.accept()

    def _delete(self):
        qid = str(self.question.get("QID") or "")
        if W.QMessageBox.question(self, "Excluir", f"Excluir a questão {qid} do banco?") != W.QMessageBox.Yes:
            return
        self.deleted = True
        self.accept()


class SubjectMappingDialog(W.QDialog):
    def __init__(self, materia: str, assunto_base: str, parent=None):
        super().__init__(parent)
        self.materia = str(materia or "").strip()
        self.assunto_base = str(assunto_base or "").strip()
        self.setWindowTitle(f"Mapear assunto: {self.assunto_base}")
        self.resize(720, 560)
        self._build_ui()
        self._load()

    def _build_ui(self):
        lay = W.QVBoxLayout(self)
        lay.addWidget(W.QLabel(f"Matéria: {self.materia}"))
        lay.addWidget(W.QLabel(f"Assunto grupal: {self.assunto_base}"))
        lay.addWidget(W.QLabel("Selecione os assuntos que devem ser usados quando esse arquivo entrar na apostila:"))

        self.listAssuntos = W.QListWidget()
        self.listAssuntos.setSelectionMode(W.QAbstractItemView.NoSelection)
        lay.addWidget(self.listAssuntos, 1)

        btns = W.QHBoxLayout()
        self.btnLimpar = W.QPushButton("Limpar mapeamento")
        self.btnSalvar = W.QPushButton("Salvar")
        self.btnCancelar = W.QPushButton("Cancelar")
        self.btnLimpar.clicked.connect(self._clear_mapping)
        self.btnSalvar.clicked.connect(self._save)
        self.btnCancelar.clicked.connect(self.reject)
        btns.addWidget(self.btnLimpar)
        btns.addStretch(1)
        btns.addWidget(self.btnSalvar)
        btns.addWidget(self.btnCancelar)
        lay.addLayout(btns)

    def _load(self):
        current = set(get_subject_alias_mapping(self.materia, self.assunto_base))
        self.listAssuntos.clear()
        for assunto in list_subject_choices_for_mapping(self.materia):
            if not assunto or assunto == self.assunto_base:
                continue
            item = W.QListWidgetItem(assunto)
            item.setFlags(item.flags() | Q.Qt.ItemIsUserCheckable)
            item.setCheckState(Q.Qt.Checked if assunto in current else Q.Qt.Unchecked)
            self.listAssuntos.addItem(item)

    def _selected_subjects(self) -> list[str]:
        values: list[str] = []
        for i in range(self.listAssuntos.count()):
            item = self.listAssuntos.item(i)
            if item.checkState() == Q.Qt.Checked:
                values.append(item.text().strip())
        return values

    def _clear_mapping(self):
        upsert_subject_alias_mapping(self.materia, self.assunto_base, [])
        self.accept()

    def _save(self):
        upsert_subject_alias_mapping(self.materia, self.assunto_base, self._selected_subjects())
        self.accept()


class BulkQuestionEditDialog(W.QDialog):
    def __init__(self, materia: str, question_count: int, parent=None):
        super().__init__(parent)
        self.materia = str(materia or "").strip()
        self.question_count = int(question_count or 0)
        self.updates: dict[str, str] = {}
        self.setWindowTitle("Editar questões em lote")
        self.resize(520, 260)
        self._build_ui()

    def _build_ui(self):
        lay = W.QVBoxLayout(self)
        lay.addWidget(W.QLabel(f"Aplicar alterações em {self.question_count} questão(ões) selecionada(s)."))
        lay.addWidget(W.QLabel("Marque apenas os campos que devem ser alterados."))

        form = W.QFormLayout()

        self.chkAssunto = W.QCheckBox("Alterar assunto")
        self.comboAssunto = W.QComboBox()
        self.comboAssunto.addItem("")
        self.comboAssunto.addItems(subject_options_for_material(self.materia))
        self.comboAssunto.setEnabled(False)
        self.chkAssunto.toggled.connect(self.comboAssunto.setEnabled)
        form.addRow(self.chkAssunto, self.comboAssunto)

        self.chkNivel = W.QCheckBox("Alterar nível")
        self.comboNivel = W.QComboBox()
        self.comboNivel.addItem("")
        self.comboNivel.addItems(DEFAULT_LEVELS)
        self.comboNivel.setEnabled(False)
        self.chkNivel.toggled.connect(self.comboNivel.setEnabled)
        form.addRow(self.chkNivel, self.comboNivel)

        self.chkModalidade = W.QCheckBox("Alterar modalidade")
        self.comboModalidade = W.QComboBox()
        self.comboModalidade.addItem("")
        self.comboModalidade.addItems(QUESTION_MODALITIES)
        self.comboModalidade.setEnabled(False)
        self.chkModalidade.toggled.connect(self.comboModalidade.setEnabled)
        form.addRow(self.chkModalidade, self.comboModalidade)

        lay.addLayout(form)

        note = W.QLabel(
            "Observação: ao mudar para Certo ou Errado, o sistema limpa as alternativas C, D e E nas questões afetadas."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #6b7280;")
        lay.addWidget(note)

        btns = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        btns.accepted.connect(self._accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _accept(self):
        updates: dict[str, str] = {}
        if self.chkAssunto.isChecked():
            assunto = self.comboAssunto.currentText().strip()
            if not assunto:
                W.QMessageBox.warning(self, "Assunto", "Selecione o assunto que deve ser aplicado.")
                return
            updates["Assunto"] = assunto
        if self.chkNivel.isChecked():
            nivel = self.comboNivel.currentText().strip()
            if not nivel:
                W.QMessageBox.warning(self, "Nível", "Selecione o nível que deve ser aplicado.")
                return
            updates["Nivel"] = nivel
        if self.chkModalidade.isChecked():
            modalidade = self.comboModalidade.currentText().strip()
            if not modalidade:
                W.QMessageBox.warning(self, "Modalidade", "Selecione a modalidade que deve ser aplicada.")
                return
            updates["Modalidade"] = modalidade
        if not updates:
            W.QMessageBox.warning(self, "Edição em lote", "Marque pelo menos um campo para alterar.")
            return
        self.updates = updates
        self.accept()


class ExplicitOnlyBanksDialog(W.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Bancas com seleção explícita")
        self.resize(520, 520)

        lay = W.QVBoxLayout(self)
        lay.addWidget(W.QLabel("Essas bancas só entram em listas automáticas quando estiverem selecionadas explicitamente no filtro de banca."))

        self.edBusca = W.QLineEdit()
        self.edBusca.setPlaceholderText("Filtrar bancas")
        self.edBusca.textChanged.connect(self._apply_filter)
        lay.addWidget(self.edBusca)

        self.listWidget = W.QListWidget()
        self.listWidget.setSelectionMode(W.QAbstractItemView.NoSelection)
        lay.addWidget(self.listWidget, 1)

        actions = W.QHBoxLayout()
        self.btnMarcarTodos = W.QPushButton("Marcar todos")
        self.btnDesmarcarTodos = W.QPushButton("Desmarcar todos")
        self.btnMarcarTodos.clicked.connect(lambda: self._set_all_visible(True))
        self.btnDesmarcarTodos.clicked.connect(lambda: self._set_all_visible(False))
        actions.addWidget(self.btnMarcarTodos)
        actions.addWidget(self.btnDesmarcarTodos)
        actions.addStretch(1)
        lay.addLayout(actions)

        btns = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        btns.accepted.connect(self._accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

        self._load_items()

    def _load_items(self):
        selected = {value.strip() for value in list_explicit_only_bancas() if str(value or "").strip()}
        banks = list_all_bank_options()
        self.listWidget.clear()
        for bank in banks:
            item = W.QListWidgetItem(self.listWidget)
            widget = W.QCheckBox(bank)
            widget.setChecked(bank in selected)
            item.setSizeHint(widget.sizeHint())
            item.setData(Q.Qt.UserRole, bank)
            self.listWidget.addItem(item)
            self.listWidget.setItemWidget(item, widget)
        self._apply_filter()

    def _iter_widgets(self):
        for row in range(self.listWidget.count()):
            item = self.listWidget.item(row)
            widget = self.listWidget.itemWidget(item)
            if widget is not None:
                yield item, widget

    def _apply_filter(self):
        needle = self.edBusca.text().strip().lower()
        for item, widget in self._iter_widgets():
            visible = not needle or needle in widget.text().lower()
            item.setHidden(not visible)

    def _set_all_visible(self, checked: bool):
        for item, widget in self._iter_widgets():
            if item.isHidden():
                continue
            widget.setChecked(checked)

    def _accept(self):
        values: list[str] = []
        for _item, widget in self._iter_widgets():
            if widget.isChecked():
                values.append(widget.text().strip())
        set_explicit_only_bancas(values)
        self.accept()


class AddQuestionsDialog(W.QDialog):
    def __init__(self, initial_materia: str = "", parent=None, exclude_qids: set[str] | None = None):
        super().__init__(parent)
        self.setWindowTitle("Adicionar questões do banco")
        self.resize(1080, 720)
        self.results: list[dict] = []
        self.selected_questions: list[dict] = []
        self.initial_materia = str(initial_materia or "").strip()
        self.exclude_qids = {str(qid).strip() for qid in (exclude_qids or set()) if str(qid).strip()}
        self._build_ui()
        self._load_materials()

    def _build_ui(self):
        lay = W.QVBoxLayout(self)
        form = W.QFormLayout()
        self.comboMateria = W.QComboBox()
        self.comboMateria.currentTextChanged.connect(self._refresh_filters)
        self.comboBanca = W.QComboBox()
        self.comboNivel = W.QComboBox()
        self.comboModalidade = W.QComboBox()
        self.comboAno = W.QComboBox()
        self.comboAssunto = W.QComboBox()
        form.addRow("Matéria", self.comboMateria)
        form.addRow("Banca", self.comboBanca)
        form.addRow("Nível", self.comboNivel)
        form.addRow("Modalidade", self.comboModalidade)
        form.addRow("Ano", self.comboAno)
        form.addRow("Assunto", self.comboAssunto)
        lay.addLayout(form)

        row = W.QHBoxLayout()
        self.btnBuscar = W.QPushButton("Buscar")
        self.btnBuscar.clicked.connect(self._search)
        row.addWidget(self.btnBuscar)
        row.addStretch(1)
        lay.addLayout(row)

        split = W.QSplitter(Q.Qt.Horizontal)
        lay.addWidget(split, 1)

        self.table = W.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["QID", "Assunto", "Banca", "Ano"])
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(W.QAbstractItemView.ExtendedSelection)
        self.table.itemSelectionChanged.connect(self._sync_preview)
        self.table.horizontalHeader().setSectionResizeMode(0, W.QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, W.QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, W.QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, W.QHeaderView.ResizeToContents)
        split.addWidget(self.table)

        self.preview = QuestionPreviewWidget()
        split.addWidget(self.preview)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)

        btns = W.QHBoxLayout()
        self.btnAdicionar = W.QPushButton("Adicionar")
        self.btnCancelar = W.QPushButton("Cancelar")
        self.btnAdicionar.clicked.connect(self._accept_selected)
        self.btnCancelar.clicked.connect(self.reject)
        btns.addStretch(1)
        btns.addWidget(self.btnAdicionar)
        btns.addWidget(self.btnCancelar)
        lay.addLayout(btns)

    def _load_materials(self):
        self.comboMateria.clear()
        self.comboMateria.addItem("")
        self.comboMateria.addItems(list_materials())
        if self.initial_materia:
            idx = self.comboMateria.findText(self.initial_materia)
            if idx >= 0:
                self.comboMateria.setCurrentIndex(idx)
        self._refresh_filters()

    def _refresh_filters(self):
        materia = self.comboMateria.currentText().strip()
        self.comboBanca.clear()
        self.comboNivel.clear()
        self.comboModalidade.clear()
        self.comboAno.clear()
        self.comboAssunto.clear()
        for combo in [self.comboBanca, self.comboNivel, self.comboModalidade, self.comboAno, self.comboAssunto]:
            combo.addItem("")
        if not materia:
            return
        options = get_filter_options(materia, {})
        self.comboBanca.addItems(options.get("bancas", []))
        self.comboNivel.addItems(options.get("niveis", []))
        self.comboModalidade.addItems(options.get("modalidades", []))
        self.comboAno.addItems([_ano_format(v) for v in options.get("anos", [])])
        self.comboAssunto.addItems(options.get("assuntos", []))

    def _filters(self) -> dict:
        filters = {
            "banca": self.comboBanca.currentText().strip(),
            "nivel": self.comboNivel.currentText().strip(),
            "modalidade": self.comboModalidade.currentText().strip(),
        }
        ano = self.comboAno.currentText().strip()
        assunto = self.comboAssunto.currentText().strip()
        if ano:
            filters["anos"] = [ano]
        if assunto:
            filters["assuntos"] = [assunto]
        return filters

    def _search(self):
        materia = self.comboMateria.currentText().strip()
        if not materia:
            W.QMessageBox.warning(self, "Filtro obrigatório", "Selecione uma matéria.")
            return
        self.results = query_questions(materia, self._filters(), limit=500, exclude_qids=self.exclude_qids)
        self.table.setRowCount(len(self.results))
        for row, q in enumerate(self.results):
            vals = [
                str(q.get("QID") or ""),
                str(q.get("Assunto") or ""),
                str(q.get("Banca") or ""),
                _ano_format(q.get("Ano")),
            ]
            for col, value in enumerate(vals):
                item = W.QTableWidgetItem(value)
                item.setFlags(item.flags() & ~Q.Qt.ItemIsEditable)
                self.table.setItem(row, col, item)
        if self.results:
            self.table.selectRow(0)
        else:
            self.preview.show_question(None)

    def _sync_preview(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            self.preview.show_question(None)
            return
        row = rows[0].row()
        if 0 <= row < len(self.results):
            self.preview.show_question(self.results[row])

    def _accept_selected(self):
        rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        self.selected_questions = [self.results[row] for row in rows if 0 <= row < len(self.results)]
        if not self.selected_questions:
            W.QMessageBox.warning(self, "Seleção", "Selecione pelo menos uma questão.")
            return
        self.accept()


class QuestionManagementDialog(W.QDialog):
    def __init__(self, initial_filters: dict | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Gerenciar banco de questões")
        self.resize(1220, 780)
        self.results: list[dict] = []
        self._full_question_cache: dict[tuple[str, str], dict] = {}
        self._task_thread: TaskThread | None = None
        self._progress_dialog: W.QProgressDialog | None = None
        self._pending_select_qid: str = ""
        self.initial_filters = dict(initial_filters or {})
        self._build_ui()
        self._load_materials()

    def _build_ui(self):
        lay = W.QVBoxLayout(self)
        split = W.QSplitter(Q.Qt.Horizontal)
        lay.addWidget(split, 1)

        left = W.QWidget()
        left_lay = W.QVBoxLayout(left)
        form = W.QFormLayout()
        self.comboMateria = W.QComboBox()
        self.comboMateria.currentTextChanged.connect(self._refresh_filters)
        self.comboBanca = W.QComboBox()
        self.comboNivel = W.QComboBox()
        self.comboModalidade = W.QComboBox()
        self.comboModalidade.currentTextChanged.connect(self._refresh_gabarito_filter)
        self.comboAssunto = W.QComboBox()
        self.comboGabarito = W.QComboBox()
        self.edEnunciadoBusca = W.QLineEdit()
        self.edEnunciadoBusca.setPlaceholderText("Pesquisar por trecho do enunciado")
        form.addRow("Matéria", self.comboMateria)
        form.addRow("Banca", self.comboBanca)
        form.addRow("Nível", self.comboNivel)
        form.addRow("Modalidade", self.comboModalidade)
        form.addRow("Assunto", self.comboAssunto)
        form.addRow("Gabarito", self.comboGabarito)
        form.addRow("Enunciado", self.edEnunciadoBusca)
        left_lay.addLayout(form)

        row = W.QHBoxLayout()
        self.btnBuscar = W.QPushButton("Buscar")
        self.btnBuscar.clicked.connect(self._search)
        self.btnEditarAssunto = W.QPushButton("Editar assunto")
        self.btnEditarAssunto.clicked.connect(self._open_subject_mapping)
        self.btnEditar = W.QPushButton("Editar questão")
        self.btnEditar.clicked.connect(self._open_current)
        self.btnEditarLote = W.QPushButton("Editar em lote")
        self.btnEditarLote.clicked.connect(self._open_bulk_edit)
        self.btnBancasExplicitas = W.QPushButton("Bancas restritas")
        self.btnBancasExplicitas.clicked.connect(self._open_explicit_only_banks)
        self.btnExcluir = W.QPushButton("Excluir")
        self.btnExcluir.clicked.connect(self._delete_selected)
        row.addWidget(self.btnBuscar)
        row.addWidget(self.btnEditarAssunto)
        row.addWidget(self.btnEditar)
        row.addWidget(self.btnEditarLote)
        row.addWidget(self.btnBancasExplicitas)
        row.addWidget(self.btnExcluir)
        left_lay.addLayout(row)

        self.table = W.QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["QID", "Assunto", "Banca", "Ano", "Nível", "Modalidade", "Gabarito"])
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(W.QAbstractItemView.ExtendedSelection)
        self.table.horizontalHeader().setSectionResizeMode(0, W.QHeaderView.Interactive)
        self.table.horizontalHeader().setSectionResizeMode(1, W.QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, W.QHeaderView.Interactive)
        self.table.horizontalHeader().setSectionResizeMode(3, W.QHeaderView.Interactive)
        self.table.horizontalHeader().setSectionResizeMode(4, W.QHeaderView.Interactive)
        self.table.horizontalHeader().setSectionResizeMode(5, W.QHeaderView.Interactive)
        self.table.horizontalHeader().setSectionResizeMode(6, W.QHeaderView.Interactive)
        self.table.setColumnWidth(0, 100)
        self.table.setColumnWidth(2, 140)
        self.table.setColumnWidth(3, 70)
        self.table.setColumnWidth(4, 90)
        self.table.setColumnWidth(5, 130)
        self.table.setColumnWidth(6, 80)
        self.table.itemSelectionChanged.connect(self._sync_preview)
        self.table.itemDoubleClicked.connect(lambda *_: self._open_current())
        left_lay.addWidget(self.table, 1)
        split.addWidget(left)

        self.preview = QuestionPreviewWidget()
        split.addWidget(self.preview)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)

        btns = W.QDialogButtonBox(W.QDialogButtonBox.Close)
        btns.rejected.connect(self.reject)
        btns.accepted.connect(self.accept)
        lay.addWidget(btns)

    def _load_materials(self):
        self.comboMateria.clear()
        self.comboMateria.addItem("")
        self.comboMateria.addItems(list_materials())
        self._refresh_filters()
        materia = str(self.initial_filters.get("materia") or "").strip()
        banca = str(self.initial_filters.get("banca") or "").strip()
        nivel = str(self.initial_filters.get("nivel") or "").strip()
        modalidade = str(self.initial_filters.get("modalidade") or "").strip()
        if materia:
            idx = self.comboMateria.findText(materia)
            if idx >= 0:
                self.comboMateria.setCurrentIndex(idx)
                self._refresh_filters()
        if banca:
            idx = self.comboBanca.findText(banca)
            if idx >= 0:
                self.comboBanca.setCurrentIndex(idx)
        if nivel:
            idx = self.comboNivel.findText(nivel)
            if idx >= 0:
                self.comboNivel.setCurrentIndex(idx)
        if modalidade:
            idx = self.comboModalidade.findText(modalidade)
            if idx >= 0:
                self.comboModalidade.setCurrentIndex(idx)
        if materia:
            self._search()

    def _refresh_filters(self):
        materia = self.comboMateria.currentText().strip()
        banca_keep = self.comboBanca.currentText().strip()
        nivel_keep = self.comboNivel.currentText().strip()
        modalidade_keep = self.comboModalidade.currentText().strip()
        assunto_keep = self.comboAssunto.currentText().strip()
        gabarito_keep = self.comboGabarito.currentText().strip()
        self.comboBanca.clear()
        self.comboNivel.clear()
        self.comboModalidade.clear()
        self.comboAssunto.clear()
        self.comboBanca.addItem("")
        self.comboNivel.addItem("")
        self.comboModalidade.addItem("")
        self.comboAssunto.addItem("")
        self._refresh_gabarito_filter()
        if not materia:
            return
        options = get_filter_options(materia, {})
        self.comboBanca.addItems(options["bancas"])
        self.comboNivel.addItems(options["niveis"] or DEFAULT_LEVELS)
        self.comboModalidade.addItems(options.get("modalidades", []))
        self.comboAssunto.addItems(subject_options_for_material(materia))
        for combo, value in [
            (self.comboBanca, banca_keep),
            (self.comboNivel, nivel_keep),
            (self.comboModalidade, modalidade_keep),
            (self.comboAssunto, assunto_keep),
        ]:
            if value:
                idx = combo.findText(value)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
        if gabarito_keep:
            idx = self.comboGabarito.findText(gabarito_keep)
            if idx >= 0:
                self.comboGabarito.setCurrentIndex(idx)

    def _refresh_gabarito_filter(self, *args):
        current = self.comboGabarito.currentText().strip() if hasattr(self, "comboGabarito") else ""
        modalidade = self.comboModalidade.currentText().strip() if hasattr(self, "comboModalidade") else ""
        options = [""] + (
            ["CERTO", "ERRADO"]
            if modalidade == MODALIDADE_CERTO_ERRADO
            else ["A", "B", "C", "D", "E"]
            if modalidade == MODALIDADE_MULTIPLA_ESCOLHA
            else ["A", "B", "C", "D", "E", "CERTO", "ERRADO"]
        )
        self.comboGabarito.blockSignals(True)
        self.comboGabarito.clear()
        self.comboGabarito.addItems(options)
        if current:
            idx = self.comboGabarito.findText(current)
            if idx >= 0:
                self.comboGabarito.setCurrentIndex(idx)
        self.comboGabarito.blockSignals(False)

    def _filters(self):
        return {
            "banca": self.comboBanca.currentText().strip(),
            "nivel": self.comboNivel.currentText().strip(),
            "modalidade": self.comboModalidade.currentText().strip(),
            "assuntos": [self.comboAssunto.currentText().strip()] if self.comboAssunto.currentText().strip() else [],
            "gabarito": self.comboGabarito.currentText().strip(),
            "enunciado_contains": self.edEnunciadoBusca.text().strip(),
        }

    def _search(self):
        materia = self.comboMateria.currentText().strip()
        if not materia:
            W.QMessageBox.warning(self, "Filtro obrigatório", "Selecione uma matéria.")
            return
        current_summary = self._current_question_summary()
        self._pending_select_qid = str(current_summary.get("QID") or "").strip() if current_summary else ""
        self.preview.show_question(None)
        self.table.clearSelection()
        self._run_management_task(
            "Buscando questões...",
            _search_management_questions_task,
            self._apply_search_results,
            materia,
            self._filters(),
            500,
        )

    def _apply_search_results(self, results: list[dict]):
        started = time.perf_counter()
        current_qid = self._pending_select_qid
        self._pending_select_qid = ""
        self.results = list(results or [])
        self._full_question_cache.clear()
        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        try:
            self.table.clearContents()
            self.table.setRowCount(len(self.results))
            for row, q in enumerate(self.results):
                vals = [
                    str(q.get("QID") or ""),
                    str(q.get("Assunto") or ""),
                    str(q.get("Banca") or ""),
                    _ano_format(q.get("Ano")),
                    str(q.get("Nivel") or ""),
                    str(q.get("Modalidade") or ""),
                    str(q.get("Gabarito") or ""),
                ]
                for col, value in enumerate(vals):
                    item = W.QTableWidgetItem(value)
                    item.setFlags(item.flags() & ~Q.Qt.ItemIsEditable)
                    self.table.setItem(row, col, item)
        finally:
            self.table.setUpdatesEnabled(True)
            self.table.blockSignals(False)

        if self.results and current_qid:
            target_row = -1
            for idx, result in enumerate(self.results):
                if str(result.get("QID") or "").strip() == current_qid:
                    target_row = idx
                    break
            if target_row >= 0:
                self.table.selectRow(target_row)
                self._sync_preview()
            else:
                self.table.clearSelection()
                self.preview.show_question(None)
        else:
            self.table.clearSelection()
            self.preview.show_question(None)
        _log_management_perf(
            f"apply_search_results_end count={len(self.results)} elapsed={time.perf_counter() - started:.4f}s"
        )

    def _current_question_summary(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.results):
            return None
        return self.results[row]

    def _load_full_question(self, summary: dict | None) -> dict | None:
        if not summary:
            return None
        materia = str(summary.get("Materia") or "").strip()
        qid = str(summary.get("QID") or "").strip()
        if not materia or not qid:
            return None
        key = (materia, qid)
        cached = self._full_question_cache.get(key)
        if cached is not None:
            return cached
        full = load_question_by_qid(materia, qid)
        if full is None:
            full = dict(summary)
        self._full_question_cache[key] = full
        return full

    def _current_question(self):
        return self._load_full_question(self._current_question_summary())

    def _selected_questions(self):
        rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        selected: list[dict] = []
        for row in rows:
            if not (0 <= row < len(self.results)):
                continue
            question = self._load_full_question(self.results[row])
            if question:
                selected.append(question)
        return selected

    def _sync_preview(self):
        question = self._current_question()
        self.preview.show_question(question)

    def _row_values_for_summary(self, q: dict) -> list[str]:
        return [
            str(q.get("QID") or ""),
            str(q.get("Assunto") or ""),
            str(q.get("Banca") or ""),
            _ano_format(q.get("Ano")),
            str(q.get("Nivel") or ""),
            str(q.get("Modalidade") or ""),
            str(q.get("Gabarito") or ""),
        ]

    def _summary_matches_current_filters(self, q: dict) -> bool:
        if not q:
            return False
        if self.edEnunciadoBusca.text().strip():
            return False
        banca = self.comboBanca.currentText().strip()
        nivel = self.comboNivel.currentText().strip()
        modalidade = self.comboModalidade.currentText().strip()
        assunto = self.comboAssunto.currentText().strip()
        gabarito = self.comboGabarito.currentText().strip()
        if banca and str(q.get("Banca") or "").strip() != banca:
            return False
        if nivel and str(q.get("Nivel") or "").strip() != nivel:
            return False
        if modalidade and str(q.get("Modalidade") or "").strip() != modalidade:
            return False
        if assunto and str(q.get("Assunto") or "").strip() != assunto:
            return False
        if gabarito and str(q.get("Gabarito") or "").strip() != gabarito:
            return False
        return True

    def _update_summary_row(self, row: int, q: dict):
        values = self._row_values_for_summary(q)
        for col, value in enumerate(values):
            item = self.table.item(row, col)
            if item is None:
                item = W.QTableWidgetItem(value)
                item.setFlags(item.flags() & ~Q.Qt.ItemIsEditable)
                self.table.setItem(row, col, item)
            else:
                item.setText(value)

    def _apply_saved_question(self, original_question: dict, saved_question: dict):
        original_qid = str((original_question or {}).get("QID") or "").strip()
        saved_qid = str((saved_question or {}).get("QID") or "").strip()
        saved_materia = str((saved_question or {}).get("Materia") or "").strip()
        current_materia = self.comboMateria.currentText().strip()
        row = self.table.currentRow()
        if (
            row < 0
            or row >= len(self.results)
            or not saved_qid
            or saved_materia != current_materia
            or original_qid != saved_qid
        ):
            self._search()
            return
        key_old = (str((original_question or {}).get("Materia") or "").strip(), original_qid)
        key_new = (saved_materia, saved_qid)
        self._full_question_cache.pop(key_old, None)
        if not self._summary_matches_current_filters(saved_question):
            self.results.pop(row)
            self.table.removeRow(row)
            self._full_question_cache.pop(key_new, None)
            if self.results:
                self.table.selectRow(min(row, len(self.results) - 1))
                self._sync_preview()
            else:
                self.preview.show_question(None)
            return
        self.results[row] = dict(saved_question)
        self._full_question_cache[key_new] = dict(saved_question)
        self._update_summary_row(row, saved_question)
        self.table.selectRow(row)
        self._sync_preview()

    def _remove_questions_from_view(self, questions: list[dict]):
        qids = {str((question or {}).get("QID") or "").strip() for question in (questions or []) if str((question or {}).get("QID") or "").strip()}
        if not qids:
            self._search()
            return
        rows_to_remove = [idx for idx, result in enumerate(self.results) if str(result.get("QID") or "").strip() in qids]
        if not rows_to_remove:
            self._search()
            return
        current_row = self.table.currentRow()
        for row in sorted(rows_to_remove, reverse=True):
            result = self.results.pop(row)
            key = (str(result.get("Materia") or "").strip(), str(result.get("QID") or "").strip())
            self._full_question_cache.pop(key, None)
            self.table.removeRow(row)
        if self.results:
            next_row = min(current_row, len(self.results) - 1)
            next_row = max(0, next_row)
            self.table.selectRow(next_row)
            self._sync_preview()
        else:
            self.preview.show_question(None)

    def _set_busy(self, busy: bool, label: str = ""):
        for widget in (
            self.comboMateria,
            self.comboBanca,
            self.comboNivel,
            self.comboModalidade,
            self.comboAssunto,
            self.comboGabarito,
            self.edEnunciadoBusca,
            self.btnBuscar,
            self.btnEditarAssunto,
            self.btnEditar,
            self.btnEditarLote,
            self.btnBancasExplicitas,
            self.btnExcluir,
            self.table,
        ):
            widget.setEnabled(not busy)
        if busy:
            dialog = W.QProgressDialog(label or "Processando...", "", 0, 0, self)
            dialog.setWindowTitle("Processando")
            dialog.setCancelButton(None)
            dialog.setWindowModality(Q.Qt.WindowModal)
            dialog.setMinimumDuration(0)
            dialog.setAutoClose(False)
            dialog.setAutoReset(False)
            dialog.show()
            self._progress_dialog = dialog
        else:
            if self._progress_dialog is not None:
                self._progress_dialog.close()
                self._progress_dialog.deleteLater()
                self._progress_dialog = None

    def _run_management_task(self, label: str, fn, on_success, *args):
        if self._task_thread is not None:
            return
        started = time.perf_counter()
        task_name = getattr(fn, "__name__", "task")
        _log_management_perf(f"ui_task_begin label={label} fn={task_name}")
        thread = TaskThread(fn, *args, parent=self)
        self._task_thread = thread
        self._set_busy(True, label)

        def _cleanup():
            self._set_busy(False)
            if self._task_thread is thread:
                self._task_thread = None
            thread.deleteLater()

        def _failed(message: str):
            _log_management_perf(
                f"ui_task_failed label={label} fn={task_name} elapsed={time.perf_counter() - started:.4f}s"
            )
            _cleanup()
            W.QMessageBox.critical(self, "Erro", message)

        def _succeeded(result):
            _log_management_perf(
                f"ui_task_succeeded label={label} fn={task_name} elapsed={time.perf_counter() - started:.4f}s"
            )
            _cleanup()
            on_success(result)

        thread.failed.connect(_failed)
        thread.succeeded.connect(_succeeded)
        thread.start()

    def _after_bulk_update(self, updated: int):
        self._search()
        W.QMessageBox.information(self, "Edição em lote", f"{updated} questão(ões) atualizada(s).")

    def _open_current(self):
        question = self._current_question()
        if not question:
            return
        dlg = QuestionEditorDialog(question, self)
        if dlg.exec() == W.QDialog.Accepted:
            if dlg.deleted:
                self._run_management_task(
                    "Excluindo questão...",
                    _delete_management_questions_task,
                    lambda _count, original=dlg.original_question: self._remove_questions_from_view([original]),
                    [dlg.original_question],
                )
            else:
                self._run_management_task(
                    "Salvando questão...",
                    _save_management_question_task,
                    lambda saved, original=dlg.original_question: self._apply_saved_question(original, dict(saved or {})),
                    dlg.original_question,
                    dlg.question,
                )

    def _open_bulk_edit(self):
        items = self._selected_questions()
        if not items:
            W.QMessageBox.warning(self, "Seleção", "Selecione pelo menos uma questão.")
            return
        materia = self.comboMateria.currentText().strip() or str(items[0].get("Materia") or "").strip()
        dlg = BulkQuestionEditDialog(materia, len(items), self)
        if dlg.exec() != W.QDialog.Accepted:
            return
        self._run_management_task(
            "Salvando alterações em lote...",
            _bulk_update_management_questions_task,
            self._after_bulk_update,
            items,
            dlg.updates,
            materia,
        )

    def _open_subject_mapping(self):
        materia = self.comboMateria.currentText().strip()
        assunto = self.comboAssunto.currentText().strip()
        if not materia:
            W.QMessageBox.warning(self, "Filtro obrigatório", "Selecione uma matéria.")
            return
        if not assunto:
            W.QMessageBox.warning(self, "Assunto", "Selecione um assunto no filtro para editar o mapeamento.")
            return
        dlg = SubjectMappingDialog(materia, assunto, self)
        if dlg.exec() == W.QDialog.Accepted:
            self._refresh_filters()

    def _open_explicit_only_banks(self):
        dlg = ExplicitOnlyBanksDialog(self)
        if dlg.exec() == W.QDialog.Accepted:
            self._refresh_filters()
            self._search()

    def _delete_selected(self):
        items = self._selected_questions()
        if not items:
            return
        if W.QMessageBox.question(self, "Excluir", f"Excluir {len(items)} questão(ões) do banco?") != W.QMessageBox.Yes:
            return
        self._run_management_task(
            "Excluindo questões...",
            _delete_management_questions_task,
            lambda _count, removed=list(items): self._remove_questions_from_view(removed),
            items,
        )


class QuestionsDialog(W.QWidget):
    backRequested = Q.Signal()
    continueRequested = Q.Signal()
    cancelRequested = Q.Signal()

    def __init__(self, all_items: list[dict], content_files: list[str], captador_script_path: Path, assemble_sl: bool = True, assemble_op: bool = False, parent=None):
        super().__init__(parent)
        self.all_items = list(all_items or [])
        self.content_files = [norm_path(p) for p in content_files]
        self.captador_script_path = Path(captador_script_path)
        self.assemble_sl = bool(assemble_sl)
        self.assemble_op = bool(assemble_op)
        self.selected_questions_sl: list[dict] = []
        self.selected_questions_op: list[dict] = []
        self._active_question_target = "sl"
        self._active_thread: TaskThread | None = None
        self._progress_dialog: W.QProgressDialog | None = None
        ensure_bank_root()
        self._build_ui()
        self._load_initial_state()

    def _build_ui(self):
        lay = W.QVBoxLayout(self)
        split = W.QSplitter(Q.Qt.Horizontal)
        lay.addWidget(split, 1)

        filters_box = W.QGroupBox("Filtros")
        filters_lay = W.QVBoxLayout(filters_box)

        form = W.QFormLayout()
        self.comboBanca = W.QComboBox()
        self.comboBanca.setEditable(True)
        self.comboBanca.setInsertPolicy(W.QComboBox.NoInsert)
        self.comboBanca.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        banca_completer = W.QCompleter(self.comboBanca.model(), self.comboBanca)
        banca_completer.setCaseSensitivity(Q.Qt.CaseInsensitive)
        banca_completer.setFilterMode(Q.Qt.MatchContains)
        banca_completer.setCompletionMode(W.QCompleter.PopupCompletion)
        self.comboBanca.setCompleter(banca_completer)
        banca_line = self.comboBanca.lineEdit()
        if banca_line is not None:
            banca_line.editingFinished.connect(self._on_filters_changed)
            try:
                banca_line.returnPressed.connect(self._on_filters_changed)
            except Exception:
                pass
        self.comboBanca.activated.connect(lambda *_: self._on_filters_changed())
        self.comboNivel = W.QComboBox()
        self.comboNivel.currentTextChanged.connect(self._on_filters_changed)
        self.comboModalidade = W.QComboBox()
        self.comboModalidade.currentTextChanged.connect(self._on_filters_changed)
        form.addRow("Banca", self.comboBanca)
        form.addRow("Nível", self.comboNivel)
        form.addRow("Modalidade", self.comboModalidade)
        filters_lay.addLayout(form)

        main_actions = W.QHBoxLayout()
        self.btnGerar = W.QPushButton("Gerar montagem")
        self.btnGerar.clicked.connect(self._generate_all_materials)
        self.btnCompletar = W.QPushButton("Completar")
        self.btnCompletar.clicked.connect(self._complete_question_sets)
        self.btnCompletar.setEnabled(False)
        self.btnRemover = W.QPushButton("Remover")
        self.btnRemover.clicked.connect(self._remove_selected_question)
        main_actions.addWidget(self.btnGerar)
        main_actions.addWidget(self.btnCompletar)
        main_actions.addWidget(self.btnRemover)
        main_actions.addStretch(1)
        filters_lay.addLayout(main_actions)

        summary_box = W.QGroupBox("Resumo")
        summary_lay = W.QVBoxLayout(summary_box)
        self.summaryView = W.QTextBrowser()
        self.summaryView.setReadOnly(True)
        self.summaryView.setOpenExternalLinks(False)
        summary_lay.addWidget(self.summaryView)
        filters_lay.addWidget(summary_box, 1)

        aux_actions = W.QHBoxLayout()
        self.btnCaptador = W.QPushButton("Abrir captador")
        self.btnCaptador.clicked.connect(self._open_captador)
        self.btnGerenciar = W.QPushButton("Gerenciar banco")
        self.btnGerenciar.clicked.connect(self._open_management)
        self.btnAtualizar = W.QPushButton("↻")
        self.btnAtualizar.setToolTip("Atualizar banco")
        self.btnAtualizar.clicked.connect(self._reload_bank_filters)
        self.btnMissingContent = W.QToolButton()
        self.btnMissingContent.setText("!")
        self.btnMissingContent.setAutoRaise(True)
        self.btnMissingContent.setToolTip("")
        self.btnMissingContent.setCursor(Q.Qt.PointingHandCursor)
        self.btnMissingContent.setStyleSheet(
            "QToolButton { color: #b45309; font-weight: bold; border: 1px solid #f59e0b; border-radius: 9px; padding: 0 5px; }"
        )
        self.btnMissingContent.hide()
        aux_actions.addWidget(self.btnCaptador)
        aux_actions.addWidget(self.btnGerenciar)
        aux_actions.addWidget(self.btnAtualizar)
        aux_actions.addWidget(self.btnMissingContent)
        aux_actions.addStretch(1)
        filters_lay.addLayout(aux_actions)

        split.addWidget(filters_box)

        right = W.QWidget()
        right_lay = W.QVBoxLayout(right)

        self.boxMontagemSL = W.QGroupBox("Montagem SL")
        sl_lay = W.QVBoxLayout(self.boxMontagemSL)
        self.tableQuestionsSL = self._build_table()
        self.tableQuestionsSL.itemDoubleClicked.connect(lambda item: self._preview_montagem_question("sl", item.row()))
        self.tableQuestionsSL.itemSelectionChanged.connect(lambda: self._handle_question_table_selection("sl"))
        sl_lay.addWidget(self.tableQuestionsSL, 1)
        self.btnAddSL = W.QPushButton("+")
        self.btnAddSL.clicked.connect(lambda: self._open_add_menu("sl"))
        sl_lay.addWidget(self.btnAddSL)
        right_lay.addWidget(self.boxMontagemSL, 1)

        self.boxMontagemOP = W.QGroupBox("Montagem OP")
        op_lay = W.QVBoxLayout(self.boxMontagemOP)
        self.tableQuestionsOP = self._build_table()
        self.tableQuestionsOP.itemDoubleClicked.connect(lambda item: self._preview_montagem_question("op", item.row()))
        self.tableQuestionsOP.itemSelectionChanged.connect(lambda: self._handle_question_table_selection("op"))
        op_lay.addWidget(self.tableQuestionsOP, 1)
        self.btnAddOP = W.QPushButton("+")
        self.btnAddOP.clicked.connect(lambda: self._open_add_menu("op"))
        op_lay.addWidget(self.btnAddOP)
        right_lay.addWidget(self.boxMontagemOP, 1)

        footer = W.QHBoxLayout()
        footer.addStretch(1)
        self.btnVoltar = W.QPushButton("Voltar")
        self.btnVoltar.clicked.connect(self.backRequested.emit)
        self.btnContinuar = W.QPushButton("Concluir")
        self.btnContinuar.clicked.connect(self._finish)
        self.btnCancelar = W.QPushButton("Cancelar")
        self.btnCancelar.clicked.connect(self.cancelRequested.emit)
        footer.addWidget(self.btnVoltar)
        footer.addWidget(self.btnContinuar)
        footer.addWidget(self.btnCancelar)
        right_lay.addLayout(footer)

        split.addWidget(right)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)

        self.boxMontagemOP.setVisible(self.assemble_sl and self.assemble_op)

    def _build_table(self) -> W.QTableWidget:
        table = W.QTableWidget(0, 4)
        table.setHorizontalHeaderLabels(["QID", "Assunto", "Banca", "Nível"])
        table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        table.setSelectionMode(W.QAbstractItemView.ExtendedSelection)
        table.horizontalHeader().setSectionResizeMode(0, W.QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, W.QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(2, W.QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(3, W.QHeaderView.ResizeToContents)
        return table

    def _load_initial_state(self):
        self._refresh_filters()
        self._refresh_missing_content_indicator()
        self._refresh_summary_panel()

    def _current_filters(self) -> dict:
        return {
            "banca": self.comboBanca.currentText().strip(),
            "nivel": self.comboNivel.currentText().strip(),
            "modalidade": self.comboModalidade.currentText().strip(),
        }

    def _content_materials(self) -> list[str]:
        seen: set[str] = set()
        ordered: list[str] = []
        for file_path in self.content_files:
            materia = infer_materia_from_path(file_path).strip()
            if not materia or materia in seen:
                continue
            seen.add(materia)
            ordered.append(materia)
        return ordered

    def _refresh_filters(self):
        current = self._current_filters()
        materials = self._content_materials()
        aggregated = {"bancas": set(), "niveis": set(), "modalidades": set()}
        for materia in materials:
            options = get_filter_options(materia, current)
            aggregated["bancas"].update(options.get("bancas", []))
            aggregated["niveis"].update(options.get("niveis", []) or DEFAULT_LEVELS)
            aggregated["modalidades"].update(options.get("modalidades", []))

        self.comboBanca.blockSignals(True)
        banca_line = self.comboBanca.lineEdit()
        banca_keep = self.comboBanca.currentText().strip()
        if banca_line is not None:
            banca_line.blockSignals(True)
        self.comboBanca.clear()
        self.comboBanca.addItem("")
        self.comboBanca.addItems(sorted(aggregated["bancas"], key=lambda value: value.lower()))
        self.comboBanca.setEditText(banca_keep)
        if banca_line is not None:
            banca_line.setCursorPosition(len(banca_keep))
            banca_line.blockSignals(False)
        self.comboBanca.blockSignals(False)

        self.comboNivel.blockSignals(True)
        nivel_keep = self.comboNivel.currentText().strip()
        self.comboNivel.clear()
        self.comboNivel.addItem("")
        niveis = sorted(aggregated["niveis"], key=lambda value: value.lower()) if aggregated["niveis"] else list(DEFAULT_LEVELS)
        self.comboNivel.addItems(niveis)
        if nivel_keep:
            idx = self.comboNivel.findText(nivel_keep)
            if idx >= 0:
                self.comboNivel.setCurrentIndex(idx)
        self.comboNivel.blockSignals(False)

        self.comboModalidade.blockSignals(True)
        modalidade_keep = self.comboModalidade.currentText().strip()
        self.comboModalidade.clear()
        self.comboModalidade.addItem("")
        self.comboModalidade.addItems(sorted(aggregated["modalidades"], key=lambda value: value.lower()))
        if modalidade_keep:
            idx = self.comboModalidade.findText(modalidade_keep)
            if idx >= 0:
                self.comboModalidade.setCurrentIndex(idx)
        self.comboModalidade.blockSignals(False)

    def _on_filters_changed(self, *args):
        self._refresh_filters()
        self._refresh_missing_content_indicator()
        self._refresh_summary_panel()

    def _open_captador(self):
        if not self.captador_script_path.exists():
            W.QMessageBox.warning(self, "Erro", f"Captador nao encontrado:\n{self.captador_script_path}")
            return
        args = [str(self.captador_script_path)]
        subject_map = subject_options_map_from_content_files(self.content_files)
        args += ["--assuntos-map-json", json.dumps(subject_map, ensure_ascii=False)]
        filters = self._current_filters()
        counts_by_entry: list[tuple[str, int]] = []
        for entry in content_entries_from_files(self.content_files):
            content_name = str(entry.get("content_name") or "").strip()
            if not content_name:
                continue
            count = _entry_count_for_filters(entry, filters)
            counts_by_entry.append((content_name, count))
        if counts_by_entry:
            ordered_counts = sorted(counts_by_entry, key=lambda item: (item[1] > 0, item[0].lower()))
            missing_payload = {
                "title": "Disponibilidade por assunto",
                "entries": [{"name": name, "count": count} for name, count in ordered_counts],
            }
            args += ["--missing-content-json", json.dumps(missing_payload, ensure_ascii=False)]
        nivel = self.comboNivel.currentText().strip()
        if nivel:
            args += ["--nivel", nivel]
        self._run_task(
            "Executando captura",
            open_captador_task,
            lambda _result: None,
            str(self.captador_script_path),
            args[1:],
        )

    def _set_busy(self, busy: bool, label: str = ""):
        widgets = [
            self.comboBanca,
            self.comboNivel,
            self.comboModalidade,
            self.btnGerar,
            self.btnCompletar,
            self.btnRemover,
            self.btnCaptador,
            self.btnGerenciar,
            self.btnAtualizar,
            self.btnMissingContent,
            self.btnAddSL,
            self.btnAddOP,
            self.btnVoltar,
            self.btnContinuar,
            self.btnCancelar,
        ]
        for widget in widgets:
            widget.setEnabled(not busy)
        if busy:
            dialog = W.QProgressDialog(label or "Processando...", "", 0, 0, self)
            dialog.setWindowTitle("Processando")
            dialog.setCancelButton(None)
            dialog.setWindowModality(Q.Qt.WindowModal)
            dialog.setMinimumDuration(0)
            dialog.setAutoClose(False)
            dialog.setAutoReset(False)
            dialog.show()
            self._progress_dialog = dialog
        elif self._progress_dialog is not None:
            self._progress_dialog.close()
            self._progress_dialog.deleteLater()
            self._progress_dialog = None

    def _run_task(self, label: str, fn, on_success, *args):
        if self._active_thread is not None:
            return
        thread = TaskThread(fn, *args, parent=self)
        self._active_thread = thread
        self._set_busy(True, label)

        def _cleanup():
            self._set_busy(False)
            if self._active_thread is thread:
                self._active_thread = None
            thread.deleteLater()

        def _handle_success(result):
            _cleanup()
            on_success(result)

        def _handle_failure(details: str):
            _cleanup()
            W.QMessageBox.critical(self, "Erro", f"{label} falhou.\n\n{details}")

        thread.succeeded.connect(_handle_success)
        thread.failed.connect(_handle_failure)
        thread.start()

    def _generate_all_materials(self):
        filters = self._current_filters()
        self._run_task(
            "Gerando montagem de questões",
            generate_question_sets_task,
            self._apply_generated_questions,
            "",
            self.content_files,
            filters,
            self.assemble_sl,
            self.assemble_op,
        )

    def _apply_generated_questions(self, result: dict):
        self.selected_questions_sl = list(result.get("sl") or [])
        self.selected_questions_op = list(result.get("op") or [])
        self._populate_tables()
        self._refresh_complete_button()
        self._refresh_summary_panel()
        if not self.selected_questions_sl:
            W.QMessageBox.information(self, "Sem resultados", "Nenhuma questão foi encontrada com os filtros atuais.")
        elif self.tableQuestionsSL.rowCount():
            self.tableQuestionsSL.selectRow(0)

    def _refresh_complete_button(self):
        current_sl = len(self.selected_questions_sl)
        current_op = len(self.selected_questions_op) if (self.assemble_sl and self.assemble_op) else current_sl
        target = _next_question_round(max(current_sl, current_op))
        self.btnCompletar.setEnabled(bool(self.selected_questions_sl) and target > max(current_sl, current_op))

    def _complete_question_sets(self):
        if not self.selected_questions_sl:
            W.QMessageBox.warning(self, "Sem montagem", "Gere a montagem principal antes de completar.")
            return
        minimum_target = _next_question_round(
            max(
                len(self.selected_questions_sl),
                len(self.selected_questions_op) if (self.assemble_sl and self.assemble_op) else len(self.selected_questions_sl),
            )
        )
        if minimum_target <= max(
            len(self.selected_questions_sl),
            len(self.selected_questions_op) if (self.assemble_sl and self.assemble_op) else len(self.selected_questions_sl),
        ):
            self._refresh_complete_button()
            return
        filters = self._current_filters()
        self._run_task(
            "Completando montagem de questões",
            complete_question_sets_task,
            self._apply_completed_questions,
            list(self.selected_questions_sl),
            list(self.selected_questions_op),
            self.content_files,
            filters,
            self.assemble_sl,
            self.assemble_op,
            minimum_target,
        )

    def _apply_completed_questions(self, result: dict):
        self.selected_questions_sl = list(result.get("sl") or [])
        self.selected_questions_op = list(result.get("op") or [])
        self._populate_tables()
        self._refresh_complete_button()
        self._refresh_summary_panel()
        if self.tableQuestionsSL.rowCount():
            self.tableQuestionsSL.selectRow(0)

    def _fill_table(self, table: W.QTableWidget, questions: list[dict]):
        table.setRowCount(len(questions))
        for row, question in enumerate(questions):
            values = [
                str(question.get("QID") or ""),
                str(question.get("Assunto") or ""),
                str(question.get("Banca") or ""),
                str(question.get("Nivel") or ""),
            ]
            for col, value in enumerate(values):
                item = W.QTableWidgetItem(value)
                item.setFlags(item.flags() & ~Q.Qt.ItemIsEditable)
                table.setItem(row, col, item)

    def _populate_tables(self):
        self._fill_table(self.tableQuestionsSL, self.selected_questions_sl)
        self._fill_table(self.tableQuestionsOP, self.selected_questions_op)
        self.boxMontagemOP.setVisible(self.assemble_sl and self.assemble_op)

    def _handle_question_table_selection(self, target_name: str):
        table = self.tableQuestionsSL if target_name == "sl" else self.tableQuestionsOP
        other_table = self.tableQuestionsOP if target_name == "sl" else self.tableQuestionsSL
        if not table.selectionModel().selectedRows():
            return
        self._active_question_target = target_name
        other_table.blockSignals(True)
        try:
            other_table.clearSelection()
        finally:
            other_table.blockSignals(False)

    def _current_target(self):
        if self._active_question_target == "op" and self.tableQuestionsOP.selectionModel().selectedRows():
            return "op", self.tableQuestionsOP, self.selected_questions_op
        if self._active_question_target == "sl" and self.tableQuestionsSL.selectionModel().selectedRows():
            return "sl", self.tableQuestionsSL, self.selected_questions_sl
        if self.tableQuestionsOP.hasFocus() or self.tableQuestionsOP.selectionModel().selectedRows():
            return "op", self.tableQuestionsOP, self.selected_questions_op
        if self.tableQuestionsSL.hasFocus() or self.tableQuestionsSL.selectionModel().selectedRows():
            return "sl", self.tableQuestionsSL, self.selected_questions_sl
        return "sl", self.tableQuestionsSL, self.selected_questions_sl

    def _remove_selected_question(self):
        target_name, table, questions = self._current_target()
        rows = sorted({idx.row() for idx in table.selectionModel().selectedRows()}, reverse=True)
        if not rows:
            return
        remaining = list(questions)
        for row in rows:
            if 0 <= row < len(remaining):
                del remaining[row]
        if target_name == "sl":
            self.selected_questions_sl = remaining
        else:
            self.selected_questions_op = remaining
        self._populate_tables()
        self._refresh_complete_button()
        self._refresh_summary_panel()

    def _append_questions_to_target(self, target_name: str, new_questions: list[dict]):
        if not new_questions:
            self._refresh_missing_content_indicator()
            return
        if target_name == "sl":
            target = list(self.selected_questions_sl)
        else:
            target = list(self.selected_questions_op)
        seen = {str(q.get("QID") or "").strip() for q in target if str(q.get("QID") or "").strip()}
        for item in new_questions:
            qid = str(item.get("QID") or "").strip()
            if qid and qid in seen:
                continue
            target.append(item)
            if qid:
                seen.add(qid)
        if target_name == "sl":
            self.selected_questions_sl = target
        else:
            self.selected_questions_op = target
        self._populate_tables()
        self._refresh_complete_button()
        self._refresh_missing_content_indicator()
        self._refresh_summary_panel()

    def _open_add_menu(self, target_name: str):
        menu = W.QMenu(self)
        act_bank = menu.addAction("Adicionar do banco")
        act_capture = menu.addAction("Captura temporária")
        chosen = menu.exec(QtGui.QCursor.pos())
        if chosen == act_bank:
            self._add_from_bank(target_name)
        elif chosen == act_capture:
            self._add_from_temporary_capture(target_name)

    def _add_from_bank(self, target_name: str):
        target_questions = self.selected_questions_sl if target_name == "sl" else self.selected_questions_op
        existing_qids = {
            str(q.get("QID") or "").strip()
            for q in target_questions
            if str(q.get("QID") or "").strip()
        }
        dlg = AddQuestionsDialog("", self, exclude_qids=existing_qids)
        if dlg.exec() == W.QDialog.Accepted:
            self._append_questions_to_target(target_name, dlg.selected_questions)

    def _preview_montagem_question(self, target_name: str, row: int):
        questions = self.selected_questions_sl if target_name == "sl" else self.selected_questions_op
        if not (0 <= row < len(questions)):
            return
        dlg = QuestionPreviewDialog(questions[row], self)
        dlg.exec()

    def _add_from_temporary_capture(self, target_name: str):
        if not self.captador_script_path.exists():
            W.QMessageBox.warning(self, "Erro", f"Captador nao encontrado:\n{self.captador_script_path}")
            return
        self._run_task(
            "Executando captura temporária",
            temporary_capture_task,
            lambda new_questions: self._append_questions_to_target(target_name, list(new_questions or [])),
            str(self.captador_script_path),
        )

    def _open_management(self):
        materials = self._content_materials()
        dlg = QuestionManagementDialog(
            {
                "materia": materials[0] if len(materials) == 1 else "",
                "banca": self.comboBanca.currentText().strip(),
                "nivel": self.comboNivel.currentText().strip(),
                "modalidade": self.comboModalidade.currentText().strip(),
            },
            self,
        )
        dlg.exec()
        self._reload_bank_filters()

    def _reload_bank_filters(self):
        banca_keep = self.comboBanca.currentText().strip()
        nivel_keep = self.comboNivel.currentText().strip()
        modalidade_keep = self.comboModalidade.currentText().strip()

        self._refresh_filters()

        if banca_keep:
            idx = self.comboBanca.findText(banca_keep)
            if idx >= 0:
                self.comboBanca.setCurrentIndex(idx)
        if nivel_keep:
            idx = self.comboNivel.findText(nivel_keep)
            if idx >= 0:
                self.comboNivel.setCurrentIndex(idx)
        if modalidade_keep:
            idx = self.comboModalidade.findText(modalidade_keep)
            if idx >= 0:
                self.comboModalidade.setCurrentIndex(idx)

        self._refresh_missing_content_indicator()
        self._refresh_summary_panel()

    def _refresh_missing_content_indicator(self):
        self.btnMissingContent.hide()
        self.btnMissingContent.setToolTip("")

    def _refresh_summary_panel(self):
        filters = self._current_filters()
        entries = content_entries_from_files(self.content_files)
        counts_by_entry: list[tuple[str, int]] = []
        for entry in entries:
            content_name = str(entry.get("content_name") or "").strip()
            count = _entry_count_for_filters(entry, filters)
            counts_by_entry.append((content_name, count))
        counts_by_entry.sort(key=lambda item: (item[1] > 0, item[0].lower()))
        target_count = 35 if len(entries) > 30 else 30
        cota_por_assunto = max(1, target_count // len(entries)) if entries else 0

        html_parts = [
            "<style>"
            "body { font-family: 'Segoe UI'; font-size: 11pt; }"
            "h3 { margin: 0 0 8px 0; font-size: 12pt; }"
            "p { margin: 0 0 6px 0; }"
            "ul { margin: 4px 0 8px 18px; }"
            "li { margin: 2px 0; }"
            ".muted { color: #6b7280; }"
            ".section { margin-bottom: 10px; }"
            "</style>"
        ]

        html_parts.append("<div class='section'>")
        html_parts.append(
            "<p>"
            f"Assuntos na apostila: <b>{len(entries)}</b><br>"
            f"Cota por assunto: <b>{cota_por_assunto}</b>"
            "</p>"
        )
        html_parts.append("</div>")

        html_parts.append("<div class='section'>")
        html_parts.append("<h3>Disponibilidade por assunto</h3>")
        if counts_by_entry:
            html_parts.append("<ul>")
            for name, count in counts_by_entry:
                html_parts.append(f"<li>{html.escape(name)}: <b>{count}</b></li>")
            html_parts.append("</ul>")
        else:
            html_parts.append("<p class='muted'>Nenhum assunto da apostila tem questões com os filtros atuais.</p>")
        html_parts.append("</div>")

        if self.selected_questions_sl or self.selected_questions_op:
            html_parts.append("<div class='section'>")
            sl_counts_by_entry = {name: 0 for name, _count in counts_by_entry}
            for question in self.selected_questions_sl:
                key = _find_entry_key_for_question(question, entries)
                if not key:
                    continue
                entry_name = key[1]
                sl_counts_by_entry[entry_name] = sl_counts_by_entry.get(entry_name, 0) + 1
            html_parts.append("<p><b>Montagem SL:</b></p><ul>")
            for name, _count in counts_by_entry:
                html_parts.append(f"<li>{html.escape(name)}: <b>{sl_counts_by_entry.get(name, 0)}</b></li>")
            html_parts.append("</ul>")

            if self.assemble_sl and self.assemble_op:
                op_counts_by_entry = {name: 0 for name, _count in counts_by_entry}
                for question in self.selected_questions_op:
                    key = _find_entry_key_for_question(question, entries)
                    if not key:
                        continue
                    entry_name = key[1]
                    op_counts_by_entry[entry_name] = op_counts_by_entry.get(entry_name, 0) + 1
                html_parts.append("<p><b>Montagem OP:</b></p><ul>")
                for name, _count in counts_by_entry:
                    html_parts.append(f"<li>{html.escape(name)}: <b>{op_counts_by_entry.get(name, 0)}</b></li>")
                html_parts.append("</ul>")
            html_parts.append("</div>")

        self.summaryView.setHtml("".join(html_parts))

    def _finish(self):
        self.continueRequested.emit()

    def get_result(self) -> dict:
        questions_sl = self.selected_questions_sl
        questions_op = self.selected_questions_op or questions_sl
        answer_key = [str(q.get("Gabarito") or "").upper() for q in questions_sl]
        question_flow = [
            {"type": "separator", "title": "QUESTOES"},
            {"type": "questions_block", "count": len(questions_sl)},
            {"type": "separator", "title": "GABARITO"},
            {"type": "answer_key_block", "count": len(answer_key)},
        ]
        return {
            "questions": questions_sl,
            "questions_sl": questions_sl,
            "questions_op": questions_op,
            "answer_key": answer_key,
            "question_flow": question_flow,
        }
