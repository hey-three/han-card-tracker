import sys
import multiprocessing
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFont
from PySide6.QtCore import qInstallMessageHandler
from ui.theme.styles import load_qss
from ui.windows.launcher_window import LauncherWindow
from ui.windows.tracker_window import CardUI
import config.settings as settings
from config.settings import QSS_PATH


def _qt_message_handler(msg_type: object, context: object, message: object) -> None:
    """过滤已知无害字体警告，并在无控制台环境下安全忽略空标准错误流。

    Args:
        msg_type: Qt 消息级别。
        context: Qt 日志上下文。
        message: 日志文本。
    """
    try:
        msg = str(message)
        if 'QFont::setPointSize' in msg:
            return
    except Exception:
        msg = ""
    stream = getattr(sys, "__stderr__", None) or getattr(sys, "stderr", None)
    if stream is not None:
        try:
            stream.write((msg or str(message)) + "\n")
        except Exception:
            pass


def main() -> None:
    """创建Qt应用并启动记牌界面，图片证据由完整诊断独立管理。"""
    try:
        qInstallMessageHandler(_qt_message_handler)
    except Exception:
        pass

    app = QApplication(sys.argv)

    # 设置一个明确的应用程序字体，避免 Qt 在内部使用无效的 pointSize (-1)
    try:
        default_font = QFont("Microsoft YaHei", 9)
        default_font.setPixelSize(14)
        app.setFont(default_font)
    except Exception:
        try:
            app.setFont(QFont())
        except Exception:
            pass

    # 读取并应用 QSS（如果存在）
    load_qss(app, QSS_PATH)

    store = settings.get_store()
    w = CardUI(auto_start_detect=False, config_store=store)
    launcher = LauncherWindow(w, config_store=store)
    w.attach_launcher(launcher)
    if store.should_skip_launcher():
        w.enter_tracking_mode()
    else:
        launcher.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
