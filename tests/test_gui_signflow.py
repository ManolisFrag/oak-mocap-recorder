"""End-to-end sign-list flow in the real MainWindow with a simulated camera worker (offscreen)."""
import json, os, queue, sys, tempfile, time
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from PySide6.QtWidgets import QApplication, QMessageBox
from mocap_recorder.app import CameraTile, MainWindow

PROMPTS = []
def _no_modal(*a, **k):
    raise AssertionError(f"unexpected message box: {a[1:3]}")
QMessageBox.question = staticmethod(_no_modal)
QMessageBox.warning = staticmethod(_no_modal)
QMessageBox.critical = staticmethod(_no_modal)
QMessageBox.exec = lambda self: PROMPTS.append(self.text()) or 0   # resume prompt -> "Not now"
from mocap_recorder.review import TakeReviewDialog
from mocap_recorder.signlist import SignSession
from test_review import make_take
from test_media import make_image
from mocap_recorder.participant import ParticipantWindow

SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else None


class FakeProc:
    exitcode = None
    alive = True
    def is_alive(self): return self.alive
    def join(self, timeout=None): pass
    def terminate(self): self.alive = False
    kill = terminate


def pump(app, secs):
    t = time.time()
    while time.time() - t < secs:
        app.processEvents(); time.sleep(0.02)


def take(app, win, did):
    """Press record, act as the worker, press stop; returns the open review dialog."""
    win.toggle_recording()
    if win._countdown:
        assert win.rec_btn.text().startswith("✕ Cancel") and not win.recording
        if win.participant: assert win.participant.state == "countdown"
        t = time.time()
        while not win.recording and time.time() - t < 3:
            pump(app, 0.05)
    assert win.recording, "recording did not start"
    if win.participant: assert win.participant.state == "recording"
    cmd, arg = win.workers[did]["cmd_q"].get_nowait()
    while cmd != "record":  # skip the previous take's "stop"
        cmd, arg = win.workers[did]["cmd_q"].get_nowait()
    assert cmd == "record" and arg["file_prefix"].endswith("_front_")
    cam_dir = Path(arg["cam_dir"])
    # write a take shaped like the real worker output, with the sign prefix
    tmp = Path(tempfile.mkdtemp()) / "x"
    make_take(tmp)
    cam_dir.mkdir(parents=True)
    for f in tmp.iterdir():
        f.rename(cam_dir / f.name.replace("ΓΕΙΑ_front_", arg["file_prefix"]))
    arg_start = arg["start_us"]
    win._handle_event(did, "recording", {"dir": str(cam_dir), "part": 1})
    win.toggle_recording()  # stop
    win._handle_event(did, "stopped", {"dir": str(cam_dir), "written": {"rgb": 45}, "dropped": {"rgb": 2}})
    pump(app, 0.3)
    if win.participant: assert win.participant.state == "wait"
    dlg = next(w for w in app.topLevelWidgets() if isinstance(w, TakeReviewDialog) and w.isVisible())
    # the take's real start_us is the GUI's; override the video timing for playback only
    dlg.start_us = 0
    return dlg, cam_dir


def main():
    app = QApplication([])
    root = Path(tempfile.mkdtemp())
    lst = root / "signs.txt"
    lst.write_text("ΓΕΙΑ ΣΟΥ\nΝΕΡΟ\nΨΩΜΙ\n", encoding="utf-8")
    (root / "media").mkdir()
    make_image(root / "media" / "ΓΕΙΑ ΣΟΥ.png"); make_image(root / "media" / "ΝΕΡΟ.png")

    win = MainWindow(); win.show(); win.resize(1400, 850)
    win.folder_edit.setText(str(root / "rec"))
    did = "1844FAKE"
    tile = CameraTile(did, "front")
    win.workers[did] = {"proc": FakeProc(), "cmd_q": queue.Queue(), "evt_q": queue.Queue(),
                        "preview_q": queue.Queue(), "tile": tile, "name": "front", "online": True, "stats": {}}
    win._relayout()
    win.discover_timer.stop()

    sess, _ = SignSession.create(root / "rec", "P01", lst)
    assert sess.media_dir == root / "media" and sess.n_with_media == 2       # found next to the list
    win._update_screens = lambda: None     # no real second display offscreen: attach the window directly
    win.participant = ParticipantWindow(); win.participant.resize(1280, 720); win.participant.show()
    win.countdown_spin.setValue(1)
    win._set_sign_session(sess)
    pump(app, 0.2)
    assert win.sign_list.item(0).text().endswith("🖼") and not win.sign_list.item(2).text().endswith("🖼")
    assert win.participant.state == "sign" and win.participant.media_path.name == "ΓΕΙΑ ΣΟΥ.png"
    assert win.flash.isVisible() and "ΓΕΙΑ ΣΟΥ" in win.flash.text() and not win.rec_btn.isEnabled()
    if SHOTS: win.grab().save(str(SHOTS / "1_flash.png"))
    pump(app, 2.1)
    assert not win.flash.isVisible() and win.rec_btn.isEnabled() and win.banner.isVisible()
    if SHOTS: win.grab().save(str(SHOTS / "2_banner.png"))

    # sign 1: record -> accept
    dlg, cam_dir = take(app, win, did)
    assert "_pending" in str(cam_dir)
    pump(app, 1.0)
    if SHOTS: dlg.grab().save(str(SHOTS / "3_review.png"))
    dlg.camera_chosen.emit("front")
    assert win.cfg["review_camera"] == "front"   # remembered as primary for the next reviews
    dlg._decide(TakeReviewDialog.ACCEPT); pump(app, 0.3)
    final = sess.dir / "001_ΓΕΙΑ_ΣΟΥ"
    files = sorted(p.name for p in (final / f"front_{did}").iterdir())
    assert "ΓΕΙΑ_ΣΟΥ_front_rgb.mp4" in files, files
    tj = json.loads((final / "take.json").read_text(encoding="utf-8"))
    assert tj["sign"] == "ΓΕΙΑ ΣΟΥ" and "_pending" not in json.dumps(tj, ensure_ascii=False), tj
    assert tj["reference_media"].endswith("ΓΕΙΑ ΣΟΥ.png"), tj.get("reference_media")
    assert win.participant.state == "sign" and win.participant.media_path.name == "ΝΕΡΟ.png"
    assert win.signs.current == 1 and win.flash.isVisible() and "ΝΕΡΟ" in win.flash.text()
    print("accept ok:", files)

    # countdown can be cancelled with a second press
    pump(app, 2.1)
    win.countdown_spin.setValue(2)
    win.toggle_recording(); assert win._countdown == 2 and not win.recording
    win.toggle_recording(); assert win._countdown == 0 and not win.recording
    assert win.participant.state == "sign" and not win.flash.isVisible()
    win.countdown_spin.setValue(0)
    print("countdown + participant screen ok")

    # sign 2: record -> discard -> same sign flashed again
    dlg, _ = take(app, win, did)
    dlg._decide(TakeReviewDialog.DISCARD); pump(app, 0.3)
    assert win.signs.current == 1 and "ΝΕΡΟ" in win.flash.text()
    assert len(list((sess.dir / "_discarded").iterdir())) == 1
    print("discard ok")

    # clock resets once a take is finished
    win._update_clock()
    assert win.clock_lbl.text() == "00:00:00", win.clock_lbl.text()

    # filter (case and accent insensitive)
    win.filter_edit.setText("ψωμί")
    visible = [win.sign_list.item(r).text() for r in range(win.sign_list.count())
               if not win.sign_list.item(r).isHidden()]
    assert len(visible) == 1 and "ΨΩΜΙ" in visible[0], visible
    win.filter_edit.clear()

    # add a gloss: goes right after the most recently recorded sign (ΓΕΙΑ ΣΟΥ) -> becomes current
    pump(app, 2.1)
    win.add_edit.setText("ΝΕΡΟ_2"); win._add_gloss()
    assert win.signs.signs == ["ΓΕΙΑ ΣΟΥ", "ΝΕΡΟ_2", "ΝΕΡΟ", "ΨΩΜΙ"] and win.signs.current == 1
    assert win.flash.isVisible() and "ΝΕΡΟ_2" in win.flash.text() and win.add_edit.text() == ""
    assert win.sign_list.item(1).text().startswith("▶")

    # delete a gloss (ΨΩΜΙ) from the list; it was never recorded
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
    win._delete_gloss(3)
    assert win.signs.signs == ["ΓΕΙΑ ΣΟΥ", "ΝΕΡΟ_2", "ΝΕΡΟ"] and win.signs.current == 1
    assert "ΨΩΜΙ" not in (sess.dir / "signs.txt").read_text(encoding="utf-8")
    QMessageBox.question = staticmethod(_no_modal)
    print("filter / add ok")
    if SHOTS:
        win.filter_edit.setText("νερ"); app.processEvents()
        win.grab().save(str(SHOTS / "5_panel.png")); win.filter_edit.clear()

    # refresh after deleting the accepted take folder by hand
    import shutil
    shutil.rmtree(final)
    win._refresh_from_disk()
    assert win.signs.status(0) == "pending" and win.sign_list.item(0).text().startswith("·")
    assert win.signs.current == 1   # current sign unchanged
    print("refresh ok")
    pump(app, 2.1)

    # interrupt: close window -> session log written; reopen and resume
    win.workers.clear(); win.close()
    log = sess.dir / "P01_session_log.txt"
    text = log.read_text(encoding="utf-8")
    assert "Participant : P01" in text and "(app closed)" in text and "Events:" in text, text[:400]
    assert "ΓΕΙΑ ΣΟΥ" in text and "Accepted 'ΓΕΙΑ ΣΟΥ'" in text and "Deleted gloss 'ΨΩΜΙ'" in text
    assert "Deleted glosses:" in text and "ΝΕΡΟ_2 (+)" in text
    win2 = MainWindow(); win2.discover_timer.stop()
    pump(app, 0.6)
    assert len(PROMPTS) == 1 and "sign 2 / 3" in PROMPTS[0] and "ΝΕΡΟ_2" in PROMPTS[0], PROMPTS
    assert win2.signs is None  # "Not now" keeps free mode
    win2._open_sign_session(str(sess.dir))
    assert win2.signs.current == 1 and win2.signs.n_accepted == 0
    items = [win2.sign_list.item(i).text() for i in range(win2.sign_list.count())]
    assert items[1].startswith("▶") and "ΝΕΡΟ_2" in items[1], items
    if SHOTS:
        pump(app, 2.1); win2.grab().save(str(SHOTS / "4_resumed.png"))
    print("resume ok:", items)
    win2.close()
    text = log.read_text(encoding="utf-8")
    assert text.count("OAK Mocap Recorder") == 2, "resumed session must append a second section"
    print("session log ok:", log.name)
    print("ALL OK")


if __name__ == "__main__":
    main()
