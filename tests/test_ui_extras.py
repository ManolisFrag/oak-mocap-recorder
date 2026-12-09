"""Side panel collapses on double-clicking the divider; disk LED colours (red <5 GB, yellow <15 GB)."""
import os, sys, time
from collections import namedtuple
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
import mocap_recorder.app as appmod


def main():
    app = QApplication([])
    w = appmod.MainWindow(); w.resize(1400, 850); w.show(); w.discover_timer.stop()
    for _ in range(20): app.processEvents(); time.sleep(0.01)

    sp = w.side_split
    assert sp.sizes()[0] > 0
    QTest.mouseDClick(sp.handle(1), Qt.LeftButton); app.processEvents()
    assert sp.sizes()[0] == 0 and w.cfg["side_panel_collapsed"] is True, sp.sizes()
    QTest.mouseDClick(sp.handle(1), Qt.LeftButton); app.processEvents()
    assert sp.sizes()[0] > 300 and w.cfg["side_panel_collapsed"] is False, sp.sizes()
    print("side panel collapse ok")

    Usage = namedtuple("Usage", "total used free")
    real = appmod.shutil.disk_usage
    for gb, colour in ((3, "#ff3b30"), (10, "#ffcc00"), (50, "#34c759")):
        appmod.shutil.disk_usage = lambda p, gb=gb: Usage(1e12, 0, gb * 1e9)
        w._update_estimates()
        assert colour in w.disk_led.styleSheet(), (gb, w.disk_led.styleSheet())
    appmod.shutil.disk_usage = real
    print("disk LED ok: red < 5 GB, yellow < 15 GB, green otherwise")

    # collapsed state is restored on the next launch
    QTest.mouseDClick(sp.handle(1), Qt.LeftButton); app.processEvents()
    w.close()
    w2 = appmod.MainWindow(); w2.resize(1400, 850); w2.show(); w2.discover_timer.stop()
    for _ in range(20): app.processEvents(); time.sleep(0.01)
    assert w2.side_split.sizes()[0] == 0
    w2.close()
    print("ALL OK")


if __name__ == "__main__":
    main()
