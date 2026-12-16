import json
import time

import pandas as pd
import pytest

tk = pytest.importorskip("tkinter")

from pamtanal import clips_gui  # noqa: E402


@pytest.fixture(scope="session")
def tk_root():
    # one Tk for the session: creating and destroying several in a process can fail on Windows
    try:
        root = tk.Tk()
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def app(tk_root, monkeypatch):
    window = tk.Toplevel(tk_root)
    window.withdraw()
    errors = []
    monkeypatch.setattr(clips_gui.messagebox, "showerror", lambda title, msg, **kw: errors.append(msg))
    a = clips_gui.App(window)
    a.errors = errors
    yield a
    if window.winfo_exists():
        window.destroy()


def wait(app, timeout=60):
    t0 = time.time()
    while app.worker.is_alive() and time.time() - t0 < timeout:
        app.root.update()
        time.sleep(0.02)
    app.worker.join(1)
    app._poll()


def test_window_generates_clips(app, package_dir, tmp_path):
    assert "No datapackage.json" not in app.package_info.get()
    app.package.set(str(package_dir))
    assert "3 recordings" in app.package_info.get()
    assert app.out.get().endswith("pkg-clips")  # suggested next to the package
    app.out.set(str(tmp_path / "out"))
    app.start()
    wait(app)
    assert app.errors == []
    assert app.result["counts"]["clips"] == 25
    assert str(app.open["state"]) == "normal"
    t = pd.read_csv(tmp_path / "out" / "clips.csv")
    assert len(t) == 25 and t.audio_path.notna().all()
    s = json.loads((tmp_path / "out" / "settings.json").read_text(encoding="utf-8"))
    assert s["rule"]["length"] == 3.0


def test_window_options_and_errors(app, package_dir, tmp_path):
    app.package.set(str(package_dir))
    app.out.set(str(tmp_path / "o"))
    app.length.set("1,5")  # decimal comma accepted
    app.hop.set("")
    app.audio.set(False)
    for g in ("mammals", "reptiles", "domestic"):
        app.groups[g].set(False)
    o = app.options()
    assert o.spec.length == 1.5 and o.spec.step == 1.5 and o.groups == ("birds", "anurans") and not o.audio
    assert o.kinds == ("species", "domestic", "unidentified")
    app.unidentified.set(False)
    assert app.options().kinds == ("species", "domestic")
    app.unidentified.set(True)
    app.start()
    wait(app)
    assert app.result["counts"]["clips"] == 40 + 6 + 5  # 1.5-s clips in 60.0, 10.0 and 7.5 s
    app.length.set("abc")
    app.start()
    app.out.set(str(package_dir / "inside"))
    app.length.set("3")
    app.start()
    app.package.set(str(tmp_path))
    app.start()
    assert len(app.errors) == 3
    assert "not a number" in app.errors[0] and "outside the package" in app.errors[1]
    assert "datapackage.json" in app.errors[2]


def test_window_cancel(app, package_dir, tmp_path):
    app.package.set(str(package_dir))
    app.out.set(str(tmp_path / "c"))
    app.cancel.set()  # as if Cancel were pressed at once
    app._work(str(package_dir), str(tmp_path / "c"), app.options())
    app.cancel.clear()
    app._poll()
    assert app.status.get() == "Cancelled"
    assert not (tmp_path / "c" / "clips.csv").exists()
