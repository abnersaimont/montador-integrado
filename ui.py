from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from core import (
    PASTA_INICIAL,
    SEPARADOR_SL_PATH,
    build_payload,
    db_transaction,
    display_name_file,
    ensure_approx_learning_reset,
    ensure_db,
    get_learning_meta,
    looks_like_output_sku,
    norm_path,
    norm_text,
    parse_edital_input,
    record_negative,
    record_positive,
    reset_learning_to_literal,
    sha1,
    short_title,
    strip_accents,
    text_tokens,
    upsert_paragraph,
    write_payload_json,
)
from question_ui import QuestionManagementDialog, QuestionsDialog

Q = QtCore
W = QtWidgets


class OnlyInddFilter(Q.QSortFilterProxyModel):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._search = ""

    def setSearch(self, s: str):
        self._search = strip_accents((s or "").lower())
        self.invalidate()

    def filterAcceptsRow(self, source_row, source_parent):
        model = self.sourceModel()
        idx = model.index(source_row, 0, source_parent)
        if not idx.isValid():
            return False

        is_dir = model.isDir(idx)
        name = model.fileName(idx)

        if not is_dir and not name.lower().endswith(".indd"):
            return False

        if not self._search:
            return True

        test = strip_accents(name.lower())
        if self._search in test:
            return True

        if is_dir:
            for r in range(model.rowCount(idx)):
                if self.filterAcceptsRow(r, idx):
                    return True
        return False


class OrderList(W.QListWidget):
    filesAdded = Q.Signal(int, list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSelectionMode(W.QAbstractItemView.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDefaultDropAction(Q.Qt.MoveAction)
        self.setDragDropMode(W.QAbstractItemView.InternalMove)
        self.setAlternatingRowColors(True)

    @staticmethod
    def make_sep_item(title: str, paragraph_index: int) -> W.QListWidgetItem:
        txt = short_title(title)
        it = W.QListWidgetItem(txt)
        it.setData(Q.Qt.UserRole, {"type": "sep", "title": title, "paragraph_index": paragraph_index})
        base_font = W.QApplication.font()
        sep_font = QtGui.QFont(base_font)
        sep_font.setBold(True)
        if base_font.pointSize() > 0:
            sep_font.setPointSize(base_font.pointSize() + 2)
        it.setFont(sep_font)
        it.setForeground(QtGui.QBrush(QtGui.QColor(0, 0, 0)))
        it.setBackground(QtGui.QBrush(QtGui.QColor(235, 235, 235)))
        it.setToolTip(title)
        it.setFlags(it.flags() & ~Q.Qt.ItemIsDragEnabled)
        return it

    @staticmethod
    def make_file_item(path: str) -> W.QListWidgetItem:
        npath = norm_path(path)
        it = W.QListWidgetItem(display_name_file(npath))
        it.setData(Q.Qt.UserRole, {"type": "file", "path": npath})
        return it

    def add_file_paths(self, paths: list[str], drop_row: int | None = None) -> list[int]:
        inserted_rows: list[int] = []
        existing = set()
        for i in range(self.count()):
            data = self.item(i).data(Q.Qt.UserRole)
            if isinstance(data, dict) and data.get("type") == "file":
                existing.add(norm_path(data.get("path", "")).lower())

        row = drop_row if drop_row is not None else self.count()
        first_row = None
        clean_paths = []
        for p in paths:
            if p.lower().endswith(".indd"):
                np = norm_path(p).lower()
                if np in existing:
                    continue
                clean_paths.append(p)
                it = self.make_file_item(p)
                if row is None or row >= self.count():
                    self.addItem(it)
                    if first_row is None:
                        first_row = self.count() - 1
                    inserted_rows.append(self.count() - 1)
                else:
                    self.insertItem(row, it)
                    if first_row is None:
                        first_row = row
                    inserted_rows.append(row)
                    row += 1

        if first_row is not None and clean_paths:
            self.filesAdded.emit(first_row, [norm_path(p) for p in clean_paths])
        return inserted_rows

    def dragEnterEvent(self, event: Q.QDragEnterEvent):
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event: Q.QDragMoveEvent):
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event: Q.QDropEvent):
        handled = False
        row = self._row_for_drop(event)
        if event.mimeData().hasUrls():
            paths = []
            for url in event.mimeData().urls():
                p = url.toLocalFile() or url.toString()
                if p and p.lower().endswith(".indd"):
                    paths.append(p)
            if paths:
                ins = self.add_file_paths(paths, drop_row=row)
                if ins:
                    self.clearSelection()
                    self.setCurrentRow(ins[-1])
                handled = True
        elif event.mimeData().hasText():
            lines = [ln.strip() for ln in event.mimeData().text().splitlines() if ln.strip()]
            paths = [ln for ln in lines if ln.lower().endswith(".indd") and Path(ln).exists()]
            if paths:
                ins = self.add_file_paths(paths, drop_row=row)
                if ins:
                    self.clearSelection()
                    self.setCurrentRow(ins[-1])
                handled = True

        if handled:
            event.acceptProposedAction()
            return
        super().dropEvent(event)

    def _row_for_drop(self, event) -> int:
        pos = event.position().toPoint()
        item = self.itemAt(pos)
        return self.row(item) if item else self.count()

    def to_payload(self):
        out = []
        for i in range(self.count()):
            it = self.item(i)
            data = it.data(Q.Qt.UserRole)
            if isinstance(data, dict) and data.get("type") == "file":
                out.append({"path": data.get("path"), "display_name": display_name_file(data.get("path")), "is_separator": False})
            elif isinstance(data, dict) and data.get("type") == "sep":
                out.append(
                    {
                        "path": SEPARADOR_SL_PATH,
                        "display_name": short_title(data.get("title") or ""),
                        "is_separator": True,
                        "sep_title": data.get("title") or "",
                    }
                )
        return out

    def count_separators(self) -> int:
        c = 0
        for i in range(self.count()):
            data = self.item(i).data(Q.Qt.UserRole)
            if isinstance(data, dict) and data.get("type") == "sep":
                c += 1
        return c

    def remove_selected_files_only(self):
        rows = sorted({self.row(it) for it in self.selectedItems()}, reverse=True)
        for r in rows:
            data = self.item(r).data(Q.Qt.UserRole)
            if isinstance(data, dict) and data.get("type") == "file":
                self.takeItem(r)

    def select_first_separator(self):
        for i in range(self.count()):
            data = self.item(i).data(Q.Qt.UserRole)
            if isinstance(data, dict) and data.get("type") == "sep":
                self.clearSelection()
                self.setCurrentRow(i)
                self.scrollToItem(self.item(i), W.QAbstractItemView.PositionAtCenter)
                return

    def select_next_separator(self):
        cur = self.currentRow()
        start = 0 if cur < 0 else cur + 1
        for i in range(start, self.count()):
            data = self.item(i).data(Q.Qt.UserRole)
            if isinstance(data, dict) and data.get("type") == "sep":
                self.setCurrentRow(i)
                self.scrollToItem(self.item(i), W.QAbstractItemView.PositionAtCenter)
                return

    def is_sep_at(self, row: int) -> bool:
        if row < 0 or row >= self.count():
            return False
        data = self.item(row).data(Q.Qt.UserRole)
        return isinstance(data, dict) and data.get("type") == "sep"

    def find_prev_sep_index(self, row: int) -> int:
        i = min(row, self.count() - 1)
        while i >= 0:
            if self.is_sep_at(i):
                return i
            i -= 1
        return -1

    def segment_after_index(self, start_idx: int) -> list[int]:
        acc = []
        for i in range(start_idx + 1, self.count()):
            if self.is_sep_at(i):
                break
            acc.append(i)
        return acc


class EditalDialog(W.QDialog):
    def __init__(self, parent=None, initial_text: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Inserir Edital")
        self.resize(720, 460)

        lay = W.QVBoxLayout(self)
        lay.addWidget(W.QLabel("Cole o edital abaixo:"))

        self.txt = W.QPlainTextEdit(self)
        self.txt.setPlainText(initial_text or "")
        lay.addWidget(self.txt, 1)

        btns = W.QHBoxLayout()
        btns.addStretch(1)
        ok = W.QPushButton("Continuar")
        cancel = W.QPushButton("Cancelar")
        btns.addWidget(ok)
        btns.addWidget(cancel)
        lay.addLayout(btns)

        ok.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)

    def value(self) -> str | None:
        return self.txt.toPlainText()


class MainWin(W.QMainWindow):
    def __init__(self, edital_raw: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edital")
        self.resize(1080, 640)

        self.edital_raw = edital_raw or ""
        self.edital_norm, self.edital_paragraphs, self.output_name_base = parse_edital_input(self.edital_raw)

        self.conn = ensure_db()
        reset_learning_to_literal(self.conn)
        ensure_approx_learning_reset(self.conn)
        self.session_added_by_pid = {}
        self.session_suggested_by_pid = {}
        self.session_visible_by_pid = {}
        self._suspend_session_restore_tracking = False
        self.current_root_dir = ""

        self._build_ui()
        self._init_models()
        self._wire()

        self._set_root_folder(Path(PASTA_INICIAL) if Path(PASTA_INICIAL).exists() else Path.home())
        if self.edital_paragraphs:
            self._populate_separators_from_paragraphs()
            self._apply_learned()
            self.lstOrder.select_first_separator()
            self.stack.setCurrentWidget(self.pageContent)
            self.setWindowTitle("Montagem dos conteúdos")
        else:
            self.stack.setCurrentWidget(self.pageEdital)
            self.setWindowTitle("Edital")

    def _build_ui(self):
        cw = W.QWidget()
        self.setCentralWidget(cw)
        root = W.QVBoxLayout(cw)

        self.stack = W.QStackedWidget()
        root.addWidget(self.stack, 1)

        self.pageEdital = W.QWidget()
        edital_lay = W.QVBoxLayout(self.pageEdital)
        edital_lay.addWidget(W.QLabel("Cole o edital abaixo:"))
        self.edEdital = W.QPlainTextEdit()
        self.edEdital.setPlainText(self.edital_raw)
        edital_lay.addWidget(self.edEdital, 1)
        edital_btns = W.QHBoxLayout()
        self.btnManageBankShortcut = W.QToolButton()
        self.btnManageBankShortcut.setText("...")
        self.btnManageBankShortcut.setAutoRaise(True)
        self.btnManageBankShortcut.setToolTip("Abrir gerenciamento do banco de questões")
        edital_btns.addWidget(self.btnManageBankShortcut)
        edital_btns.addStretch(1)
        self.btnEditalContinue = W.QPushButton("Continuar")
        self.btnEditalCancel = W.QPushButton("Cancelar")
        edital_btns.addWidget(self.btnEditalContinue)
        edital_btns.addWidget(self.btnEditalCancel)
        edital_lay.addLayout(edital_btns)
        self.stack.addWidget(self.pageEdital)

        self.pageContent = W.QWidget()
        main = W.QVBoxLayout(self.pageContent)

        split = W.QSplitter()
        split.setOrientation(Q.Qt.Horizontal)
        main.addWidget(split, 1)

        left = W.QGroupBox("Explorar")
        ex_lay = W.QVBoxLayout(left)

        nav_row = W.QHBoxLayout()
        self.btnChoose = W.QPushButton("Escolher pasta...")
        self.btnUp = W.QPushButton("Subir")
        nav_row.addWidget(self.btnChoose)
        nav_row.addWidget(self.btnUp)
        nav_row.addStretch(1)
        ex_lay.addLayout(nav_row)

        search_row = W.QHBoxLayout()
        search_row.addWidget(W.QLabel("Pesquisar:"))
        self.edSearch = W.QLineEdit()
        self.btnClear = W.QPushButton("Limpar")
        self.btnNextSep = W.QPushButton("Proxima")
        search_row.addWidget(self.edSearch, 1)
        search_row.addWidget(self.btnClear)
        search_row.addWidget(self.btnNextSep)
        ex_lay.addLayout(search_row)

        self.tree = W.QTreeView()
        self.tree.setHeaderHidden(True)
        self.tree.setSelectionMode(W.QAbstractItemView.ExtendedSelection)
        self.tree.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.tree.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.tree.setUniformRowHeights(True)
        self.tree.setDragEnabled(True)
        self.tree.setDragDropMode(W.QAbstractItemView.DragOnly)
        self.tree.setAutoScroll(False)
        ex_lay.addWidget(self.tree, 1)

        split.addWidget(left)

        right = W.QGroupBox("Ordem dos conteúdos")
        r_lay = W.QVBoxLayout(right)

        act_row = W.QHBoxLayout()
        self.cbSL = W.QCheckBox("SL")
        self.cbOP = W.QCheckBox("OP")
        self.cbSL.setChecked(True)
        act_row.addWidget(self.cbSL)
        act_row.addWidget(self.cbOP)
        act_row.addStretch(1)
        self.btnRemove = W.QPushButton("Remover arquivo")
        self.btnUpOrder = W.QPushButton("Mover ^")
        self.btnDownOrder = W.QPushButton("Mover v")
        act_row.addWidget(self.btnRemove)
        act_row.addWidget(self.btnUpOrder)
        act_row.addWidget(self.btnDownOrder)
        r_lay.addLayout(act_row)

        self.lstOrder = OrderList()
        r_lay.addWidget(self.lstOrder, 1)

        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 4)

        foot = W.QHBoxLayout()
        foot.addStretch(1)
        self.btnBackEdital = W.QPushButton("Voltar")
        self.btnFinish = W.QPushButton("Continuar")
        self.btnCancel = W.QPushButton("Cancelar")
        foot.addWidget(self.btnBackEdital)
        foot.addWidget(self.btnFinish)
        foot.addWidget(self.btnCancel)
        main.addLayout(foot)

        self.stack.addWidget(self.pageContent)

        self.pageQuestions = W.QWidget()
        self.pageQuestionsLayout = W.QVBoxLayout(self.pageQuestions)
        self.pageQuestionsLayout.setContentsMargins(0, 0, 0, 0)
        self.stack.addWidget(self.pageQuestions)

    def _init_models(self):
        self.fs = W.QFileSystemModel(self)
        self.fs.setFilter(Q.QDir.AllDirs | Q.QDir.NoDotAndDotDot | Q.QDir.Files)
        self.fs.setNameFilters(["*.indd"])
        self.fs.setNameFilterDisables(False)

        self.proxy = OnlyInddFilter(self)
        self.proxy.setSourceModel(self.fs)

        self.tree.setModel(self.proxy)
        for col in (1, 2, 3):
            self.tree.hideColumn(col)

    def _set_root_folder(self, folder: Path):
        folder = folder.resolve()
        self.current_root_dir = str(folder)
        idx = self.fs.setRootPath(self.current_root_dir)
        pidx = self.proxy.mapFromSource(idx)
        if not pidx.isValid():
            pidx = self.proxy.index(0, 0, Q.QModelIndex())
        self._set_tree_root_index(pidx)

    def _set_tree_root_index(self, proxy_idx: Q.QModelIndex):
        if proxy_idx.isValid():
            src_idx = self.proxy.mapToSource(proxy_idx)
            path = self.fs.filePath(src_idx)
            if path:
                self.current_root_dir = path
        self.tree.setRootIndex(proxy_idx)
        self.tree.scrollToTop()

    def _restore_tree_root(self):
        if not self.current_root_dir:
            return
        src_idx = self.fs.index(self.current_root_dir)
        if not src_idx.isValid():
            return
        proxy_idx = self.proxy.mapFromSource(src_idx)
        if proxy_idx.isValid():
            self._set_tree_root_index(proxy_idx)

    def _wire(self):
        self.btnEditalContinue.clicked.connect(self._on_edital_continue)
        self.btnEditalCancel.clicked.connect(self.close)
        self.btnManageBankShortcut.clicked.connect(self._open_question_management_from_edital)
        self.btnChoose.clicked.connect(self._on_choose_folder)
        self.btnUp.clicked.connect(self._on_up_one)
        self.edSearch.textChanged.connect(self._on_search_changed)
        self.btnClear.clicked.connect(self._on_clear_search)
        self.btnNextSep.clicked.connect(self.lstOrder.select_next_separator)
        self.tree.doubleClicked.connect(self._on_tree_double_clicked)
        self.btnRemove.clicked.connect(lambda: self.lstOrder.remove_selected_files_only())
        self.btnUpOrder.clicked.connect(lambda: self._move_order(-1))
        self.btnDownOrder.clicked.connect(lambda: self._move_order(+1))
        self.btnBackEdital.clicked.connect(self._on_back_to_edital)
        self.btnFinish.clicked.connect(self._on_proceed)
        self.btnCancel.clicked.connect(self.close)
        self.lstOrder.filesAdded.connect(self._on_files_added_to_list)
        self.lstOrder.model().rowsMoved.connect(self._schedule_assignment_snapshot)
        self.lstOrder.model().rowsInserted.connect(self._schedule_assignment_snapshot)
        self.lstOrder.model().rowsRemoved.connect(self._schedule_assignment_snapshot)

    def _pid_from_sep_item(self, item: W.QListWidgetItem) -> str | None:
        if not item:
            return None
        data = item.data(Q.Qt.UserRole)
        if not (isinstance(data, dict) and data.get("type") == "sep"):
            return None
        raw_par = data.get("title") or ""
        return sha1(norm_text(raw_par))

    def _find_sep_row_by_pid(self, pid: str) -> int:
        for i in range(self.lstOrder.count()):
            it = self.lstOrder.item(i)
            cur_pid = self._pid_from_sep_item(it)
            if cur_pid == pid:
                return i
        return -1

    def _pid_for_caixinha_row(self, sep_row: int) -> str | None:
        if sep_row < 0 or sep_row >= self.lstOrder.count():
            return None
        it = self.lstOrder.item(sep_row)
        return self._pid_from_sep_item(it)

    def _nearest_sep_above_row(self, row: int) -> int:
        return self.lstOrder.find_prev_sep_index(row)

    def _snapshot_files_by_pid(self) -> dict[str, set[str]]:
        snapshot: dict[str, set[str]] = {}
        current_pid = None
        for i in range(self.lstOrder.count()):
            item = self.lstOrder.item(i)
            data = item.data(Q.Qt.UserRole)
            if not isinstance(data, dict):
                continue
            if data.get("type") == "sep":
                current_pid = self._pid_from_sep_item(item)
                if current_pid:
                    snapshot.setdefault(current_pid, set())
                continue
            if data.get("type") != "file" or not current_pid:
                continue
            path = data.get("path")
            if path:
                snapshot.setdefault(current_pid, set()).add(norm_path(path))
        return snapshot

    def _snapshot_ordered_files_by_pid(self) -> dict[str, list[str]]:
        snapshot: dict[str, list[str]] = {}
        current_pid = None
        for i in range(self.lstOrder.count()):
            item = self.lstOrder.item(i)
            data = item.data(Q.Qt.UserRole)
            if not isinstance(data, dict):
                continue
            if data.get("type") == "sep":
                current_pid = self._pid_from_sep_item(item)
                if current_pid:
                    snapshot.setdefault(current_pid, [])
                continue
            if data.get("type") != "file" or not current_pid:
                continue
            path = data.get("path")
            if not path:
                continue
            npath = norm_path(path)
            bag = snapshot.setdefault(current_pid, [])
            if npath not in bag:
                bag.append(npath)
        return snapshot

    def _remember_current_assignments(self):
        self.session_visible_by_pid = self._snapshot_ordered_files_by_pid()

    @Q.Slot()
    def _schedule_assignment_snapshot(self, *args):
        if self._suspend_session_restore_tracking:
            return
        Q.QTimer.singleShot(0, self._remember_current_assignments)

    def _restore_session_visible_assignments(self, preserved_assignments: dict[str, list[str]]):
        if not preserved_assignments:
            return
        self._suspend_session_restore_tracking = True
        try:
            for pid, paths in preserved_assignments.items():
                row = self._find_sep_row_by_pid(pid)
                if row < 0:
                    continue
                valid_paths = [path for path in paths if path and Path(path).exists()]
                if not valid_paths:
                    continue
                self.lstOrder.add_file_paths(valid_paths, drop_row=row + 1)
        finally:
            self._suspend_session_restore_tracking = False
        self._remember_current_assignments()

    def _separators_match_original_order(self) -> bool:
        seen_titles = []
        seen_indexes = []
        for i in range(self.lstOrder.count()):
            data = self.lstOrder.item(i).data(Q.Qt.UserRole)
            if not (isinstance(data, dict) and data.get("type") == "sep"):
                continue
            seen_titles.append(data.get("title") or "")
            seen_indexes.append(data.get("paragraph_index"))
        return seen_titles == self.edital_paragraphs and seen_indexes == list(range(len(self.edital_paragraphs)))

    @Q.Slot(int, list)
    def _on_files_added_to_list(self, first_row: int, paths: list):
        if self._suspend_session_restore_tracking:
            return
        sep_row = self._nearest_sep_above_row(first_row)
        pid = self._pid_for_caixinha_row(sep_row)
        if not pid:
            return
        bag = self.session_added_by_pid.get(pid)
        if bag is None:
            bag = set()
            self.session_added_by_pid[pid] = bag
        for p in paths:
            bag.add(norm_path(p))

    def _on_choose_folder(self):
        d = W.QFileDialog.getExistingDirectory(self, "Escolher pasta", self._current_root_dir())
        if d:
            self._set_root_folder(Path(d))

    def _on_up_one(self):
        cur_dir = Path(self._current_root_dir())
        parent_dir = cur_dir.parent
        if not parent_dir or str(parent_dir) == str(cur_dir):
            return
        self._set_root_folder(parent_dir)

    def _current_root_dir(self) -> str:
        if self.current_root_dir:
            return self.current_root_dir
        return self.fs.rootPath()

    def _on_search_changed(self, text: str):
        self.proxy.setSearch(text)
        self._restore_tree_root()

    def _on_clear_search(self):
        self.edSearch.clear()
        self.proxy.setSearch("")
        self._restore_tree_root()
        self.tree.clearSelection()
        vsb = self.tree.verticalScrollBar()
        if vsb is not None:
            vsb.setValue(vsb.minimum())
        self.tree.scrollToTop()
        self.tree.setFocus()

    def _after_current_row(self):
        sel = self.lstOrder.selectedIndexes()
        if not sel:
            return None
        return max(i.row() for i in sel) + 1

    def _append_paths_and_select_last(self, paths: list[str]):
        drop_row = self._after_current_row()
        inserted_rows = self.lstOrder.add_file_paths(paths, drop_row=drop_row)
        if inserted_rows:
            self.lstOrder.clearSelection()
            self.lstOrder.setCurrentRow(inserted_rows[-1])

    def _on_tree_double_clicked(self, proxy_idx: Q.QModelIndex):
        if not proxy_idx.isValid():
            return
        src_idx = self.proxy.mapToSource(proxy_idx)
        if self.fs.isDir(src_idx):
            self._set_tree_root_index(proxy_idx)
            return
        path = self.fs.filePath(src_idx)
        if path.lower().endswith(".indd"):
            self._append_paths_and_select_last([path])

    def _move_order(self, delta: int):
        rows = sorted({it.row() for it in self.lstOrder.selectedIndexes()})
        if not rows:
            return
        if any(self.lstOrder.is_sep_at(r) for r in rows):
            W.QMessageBox.warning(self, "Atenção", "As caixinhas do edital não podem ser movidas. Mova apenas os arquivos dentro de cada bloco.")
            return
        it_range = rows if delta < 0 else list(reversed(rows))

        for r in it_range:
            j = r + delta
            if j < 0 or j >= self.lstOrder.count():
                continue
            it = self.lstOrder.takeItem(r)
            self.lstOrder.insertItem(j, it)

        self.lstOrder.clearSelection()
        for r in rows:
            j = r + delta
            if 0 <= j < self.lstOrder.count():
                self.lstOrder.item(j).setSelected(True)

    def _populate_separators_from_paragraphs(self):
        self.lstOrder.clear()
        for idx, p in enumerate(self.edital_paragraphs):
            self.lstOrder.addItem(OrderList.make_sep_item(p, idx))

    def _on_edital_continue(self):
        texto = self.edEdital.toPlainText()
        self._reload_edital(texto)
        if not self.output_name_base:
            self.output_name_base = "SL-SKU-PENDENTE"
            W.QMessageBox.warning(
                self,
                "Aviso de SKU",
                "O último parágrafo do edital não foi identificado como nome final da apostila. O programa vai continuar usando um nome temporário.",
            )
        elif not looks_like_output_sku(self.output_name_base):
            W.QMessageBox.warning(
                self,
                "Aviso de SKU",
                "O último parágrafo do edital não parece estar no padrão do SKU da apostila, como SL-053MR-26-Nome da apostila.",
            )
        self.stack.setCurrentWidget(self.pageContent)
        self.setWindowTitle("Montagem dos conteúdos")

    def _reload_edital(self, novo_texto: str):
        preserved_visible = dict(self.session_visible_by_pid)
        preserved_manual = {pid: set(paths) for pid, paths in self.session_added_by_pid.items()}
        self.edital_raw = novo_texto or ""
        self.edital_norm, self.edital_paragraphs, self.output_name_base = parse_edital_input(self.edital_raw)
        self._populate_separators_from_paragraphs()
        current_pids = {self._pid_from_sep_item(self.lstOrder.item(i)) for i in range(self.lstOrder.count()) if self._pid_from_sep_item(self.lstOrder.item(i))}
        self.session_added_by_pid = {pid: paths for pid, paths in preserved_manual.items() if pid in current_pids}
        self.session_suggested_by_pid = {}
        preserved_visible = {pid: paths for pid, paths in preserved_visible.items() if pid in current_pids}
        self._restore_session_visible_assignments(preserved_visible)
        self._apply_learned()
        self.lstOrder.select_first_separator()

    def _open_question_management_from_edital(self):
        dlg = QuestionManagementDialog(parent=self)
        dlg.exec()

    def _on_back_to_edital(self):
        self._remember_current_assignments()
        self.edEdital.setPlainText(self.edital_raw)
        self.stack.setCurrentWidget(self.pageEdital)
        self.setWindowTitle("Edital")

    def _clear_questions_page(self):
        while self.pageQuestionsLayout.count():
            item = self.pageQuestionsLayout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _show_questions_page(self, all_items: list[dict], assemble_sl: bool, assemble_op: bool):
        self._clear_questions_page()
        self.questionsStep = QuestionsDialog(
            all_items,
            self._ordered_content_files(),
            Path(__file__).resolve().parent / "captador_qcon_integrado.py",
            assemble_sl,
            assemble_op,
            self,
        )
        self.questionsStep.backRequested.connect(self._on_back_to_content)
        self.questionsStep.cancelRequested.connect(self.close)
        self.questionsStep.continueRequested.connect(self._on_questions_continue)
        self.pageQuestionsLayout.addWidget(self.questionsStep)
        self.stack.setCurrentWidget(self.pageQuestions)
        self.setWindowTitle("Montagem de questões")

    def _on_back_to_content(self):
        self.stack.setCurrentWidget(self.pageContent)
        self.setWindowTitle("Montagem dos conteúdos")

    def _apply_learned(self):
        self.session_suggested_by_pid = {}
        self._suspend_session_restore_tracking = True
        cur = self.conn.cursor()
        try:
            pids_in_order = []
            for i in range(self.lstOrder.count()):
                it = self.lstOrder.item(i)
                data = it.data(Q.Qt.UserRole)
                if isinstance(data, dict) and data.get("type") == "sep":
                    raw_par = data.get("title") or ""
                    pid = self._pid_from_sep_item(it)
                    if pid:
                        pids_in_order.append((pid, norm_text(raw_par)))

            existing_global = set()
            for k in range(self.lstOrder.count()):
                d = self.lstOrder.item(k).data(Q.Qt.UserRole)
                if isinstance(d, dict) and d.get("type") == "file":
                    existing_global.add(norm_path(d.get("path", "")).lower())

            for pid_main, norm_cur in pids_in_order:
                row = self._find_sep_row_by_pid(pid_main)
                if row < 0:
                    continue

                if not norm_cur:
                    continue

                cur.execute("SELECT file_path FROM bans WHERE pid = ?", (pid_main,))
                banned_main = {norm_path(r[0]).lower() for r in cur.fetchall()}

                ranked_paths: dict[str, dict] = {}
                cur.execute(
                    """
                    SELECT file_path, position, use_count
                    FROM mappings
                    WHERE pid = ?
                    ORDER BY position ASC
                    """,
                    (pid_main,),
                )
                rows = cur.fetchall()
                if not rows:
                    continue

                cur.execute("SELECT file_path, ban_count FROM bans WHERE pid = ?", (pid_main,))
                ban_counts = {norm_path(file_path).lower(): int(ban_count or 0) for file_path, ban_count in cur.fetchall()}

                for file_path, position, use_count in rows:
                    normalized_path = norm_path(file_path)
                    lp = normalized_path.lower()
                    if lp in banned_main or lp in existing_global or not Path(normalized_path).exists():
                        continue
                    positive = int(use_count or 0)
                    negative = int(ban_counts.get(lp, 0))
                    score = positive * 3.0 - negative * 5.0 - max(0, int(position or 1) - 1) * 0.15
                    if negative > positive:
                        score -= 8.0
                    if score <= 0:
                        continue
                    current = ranked_paths.get(lp)
                    if current is None or score > current["score"]:
                        ranked_paths[lp] = {
                            "path": normalized_path,
                            "score": score,
                        }

                to_insert = []
                for item in sorted(ranked_paths.values(), key=lambda item: (-item["score"], item["path"].lower())):
                    path = item["path"]
                    lp = path.lower()
                    if lp in existing_global:
                        continue
                    to_insert.append(path)
                    existing_global.add(lp)

                if to_insert:
                    self.lstOrder.add_file_paths(to_insert, drop_row=row + 1)
                    bag = self.session_suggested_by_pid.get(pid_main)
                    if bag is None:
                        bag = set()
                        self.session_suggested_by_pid[pid_main] = bag
                    for path in to_insert:
                        bag.add(norm_path(path))
        finally:
            self._suspend_session_restore_tracking = False
        self._remember_current_assignments()

    def _validate_content_state(self) -> bool:
        seps = self.lstOrder.count_separators()
        if seps != len(self.edital_paragraphs):
            W.QMessageBox.warning(
                self,
                "Atenção",
                f"A lista deve conter {len(self.edital_paragraphs)} caixinhas (uma por parágrafo).\nAtualmente há {seps}.",
            )
            return False
        if not self._separators_match_original_order():
            W.QMessageBox.warning(
                self,
                "Atenção",
                "A ordem das caixinhas do edital foi alterada. Recoloque-as na ordem original antes de continuar.",
            )
            return False
        return True

    def _persist_content_learning(self):
        with db_transaction(self.conn) as cur:
            for i in range(self.lstOrder.count()):
                it = self.lstOrder.item(i)
                data = it.data(Q.Qt.UserRole)
                if not (isinstance(data, dict) and data.get("type") == "sep"):
                    continue

                raw_par = data.get("title") or ""
                pid = upsert_paragraph(self.conn, raw_par, commit=False, cursor=cur)

                seg_idxs = self.lstOrder.segment_after_index(i)
                final_files = []
                for pos, idx in enumerate(seg_idxs, start=1):
                    fit = self.lstOrder.item(idx)
                    fdata = fit.data(Q.Qt.UserRole)
                    if isinstance(fdata, dict) and fdata.get("type") == "file":
                        fpath = fdata.get("path")
                        if fpath:
                            final_files.append((norm_path(fpath), pos))

                cur.execute("DELETE FROM mappings WHERE pid = ?", (pid,))
                for fpath, pos in final_files:
                    cur.execute("DELETE FROM bans WHERE pid = ? AND file_path = ?", (pid, fpath))
                    record_positive(self.conn, pid, fpath, pos, commit=False, cursor=cur)

                added_set = set(self.session_added_by_pid.get(pid, set()))
                suggested_set = set(self.session_suggested_by_pid.get(pid, set()))
                final_set = {fp for fp, _ in final_files}
                removed_set = (added_set | suggested_set) - final_set
                for fpath in removed_set:
                    record_negative(self.conn, pid, fpath, commit=False, cursor=cur)

    def _build_content_payload(self) -> tuple[list[dict], bool, bool] | None:
        all_items = self.lstOrder.to_payload()
        assemble_sl = bool(self.cbSL.isChecked() or (not self.cbSL.isChecked() and not self.cbOP.isChecked()))
        assemble_op = bool(self.cbOP.isChecked())
        return all_items, assemble_sl, assemble_op

    def _ordered_content_files(self) -> list[str]:
        payload = self.lstOrder.to_payload()
        files = []
        for item in payload:
            if not item.get("is_separator") and item.get("path"):
                files.append(norm_path(item["path"]))
        return files

    def _on_proceed(self):
        if not self._validate_content_state():
            return
        self._persist_content_learning()
        content_payload = self._build_content_payload()
        if not content_payload:
            return

        all_items, assemble_sl, assemble_op = content_payload
        self._pending_content_payload = (all_items, assemble_sl, assemble_op)
        self._show_questions_page(all_items, assemble_sl, assemble_op)
    def _on_questions_continue(self):
        pending = getattr(self, "_pending_content_payload", None)
        step = getattr(self, "questionsStep", None)
        if not pending or step is None:
            return
        all_items, assemble_sl, assemble_op = pending
        payload = build_payload(
            self.edital_raw,
            self.edital_paragraphs,
            self.output_name_base,
            all_items,
            assemble_sl,
            assemble_op,
            question_result=step.get_result(),
        )
        write_payload_json(payload)
        sku_txt = str(self.output_name_base or "SKU").strip() or "SKU"
        W.QMessageBox.information(self, "Pronto", f"Apostila {sku_txt} montada!")
        self.close()

    def closeEvent(self, event: QtGui.QCloseEvent):
        try:
            if getattr(self, "conn", None) is not None:
                self.conn.close()
        finally:
            super().closeEvent(event)


def solicitar_texto_personalizado(parent=None, initial_text: str = "") -> str | None:
    dlg = EditalDialog(parent, initial_text)
    if dlg.exec() == W.QDialog.Accepted:
        return dlg.value()
    return None
