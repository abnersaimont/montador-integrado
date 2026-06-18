from __future__ import annotations

import sys

from PySide6 import QtWidgets

from ui import MainWin


def main():
    app = QtWidgets.QApplication(sys.argv)
    win = MainWin("")
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
