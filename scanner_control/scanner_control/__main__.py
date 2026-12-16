import argparse
import sys
from PySide6.QtWidgets import QApplication
from .ui import Window

def main():
    parser = argparse.ArgumentParser(description='Distributed Peleng Scanner Control')
    parser.add_argument('--demo', action='store_true', help='Local UDP node emulator; no hardware')
    parser.add_argument('--port', type=int, default=26531, help='UDP server listen port')
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error('--port must be 1..65535')
    app = QApplication(sys.argv[:1])
    app.setApplicationName('Scanner Control')
    window = Window(demo=args.demo, port=args.port)
    screen = app.primaryScreen().availableGeometry()
    window.resize(min(1450, screen.width() - 40), min(1020, screen.height() - 80))
    window.show()
    return app.exec()

if __name__ == '__main__':
    raise SystemExit(main())
