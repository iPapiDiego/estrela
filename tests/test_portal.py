"""Captures on GNOME and other desktops: the Screenshot portal (system/portal.py).

The fake stands in for `portal.request(interactive) -> (response, uri)`, the only part that talks D-Bus.
"""

import asyncio
from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QImage

from claude_panel import config
from claude_panel.system import capture
from claude_panel.system.active_window import WindowInfo
from conftest import settle, wait_for
from linux_app_fakes import FakeBus


@pytest.fixture(autouse=True)
def gnome(monkeypatch):
    monkeypatch.setattr(config, "PLATFORM", "linux")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")


def saved_shot(tmp_path, name="Captura de pantalla 1.png") -> Path:
    """What the portal leaves in Pictures: left half red, right half blue."""
    folder = tmp_path / "Imágenes"
    folder.mkdir(exist_ok=True)
    image = QImage(40, 20, QImage.Format_RGB32)
    image.fill(QColor("red"))
    for x in range(20, 40):
        for y in range(20):
            image.setPixelColor(x, y, QColor("blue"))
    path = folder / name
    assert image.save(str(path), "PNG")
    return path


@pytest.fixture
def portal_says(monkeypatch):
    """`say(response, uri)`: what the portal answers; returns the list of `interactive` it was asked with."""
    from claude_panel.system import portal

    def say(response=0, uri="", error=None):
        asked = []

        async def request(interactive):
            asked.append(interactive)
            if error:
                raise error
            return response, uri

        monkeypatch.setattr(portal, "request", request)
        return asked

    return say


def screenshot(interactive=False):
    from claude_panel.system import portal

    return asyncio.run(portal.screenshot(interactive))


def test_the_picture_of_the_portal(tmp_path, portal_says):
    asked = portal_says(0, saved_shot(tmp_path).as_uri())  # the name has a space and an accent: percent-encoded
    path = screenshot(False)
    assert path is not None and QImage(str(path)).width() == 40 and asked == [False]


@pytest.mark.parametrize("response", [1, 2, 7])
def test_denied_or_cancelled_gives_nothing_and_touches_nothing(tmp_path, portal_says, response):
    shot = saved_shot(tmp_path)
    portal_says(response, shot.as_uri())
    assert screenshot() is None and shot.exists()


@pytest.mark.parametrize(
    "uri",
    [
        "",
        "http://example.com/a.png",
        "file://otro-equipo/tmp/a.png",
        "data:image/png;base64,AAAA",
        "/etc/passwd",
        "file:///no/existe.png",
        "file:///",
        "file:///tmp/%00.png",
        None,
        42,
    ],
)
def test_only_a_local_file_is_read(portal_says, uri):
    portal_says(0, uri)
    assert screenshot() is None


def test_a_portal_that_is_not_there(portal_says):
    portal_says(error=OSError("no portal"))
    assert screenshot() is None


def test_the_screen_is_taken_and_the_file_of_the_portal_is_deleted(qapp, tmp_path, portal_says):
    shot = saved_shot(tmp_path)
    asked = portal_says(0, shot.as_uri())
    image = asyncio.run(capture.grab("screen"))
    assert image is not None and (image.width(), image.height()) == (40, 20)
    assert asked == [False] and not shot.exists()
    assert list(shot.parent.iterdir()) == []


def test_the_window_is_cut_out_of_the_picture(qapp, tmp_path, portal_says):
    shot = saved_shot(tmp_path)
    portal_says(0, shot.as_uri())
    info = WindowInfo("gedit", "x", 4000, geometry=(20, 0, 20, 20), screen=(0, 0, 40, 20))
    image = asyncio.run(capture.grab("window", info))
    assert (image.width(), image.height()) == (20, 20) and image.pixelColor(1, 1) == QColor("blue")
    assert not shot.exists()


def test_without_the_geometry_of_the_window_nothing_is_even_asked(qapp, tmp_path, portal_says):
    asked = portal_says(0, saved_shot(tmp_path).as_uri())
    assert asyncio.run(capture.grab("window", WindowInfo("gedit", "x", 4000))) is None
    assert asked == []  # the whole screen never stands in for a window


def test_a_window_outside_the_picture_is_not_replaced_by_the_screen(qapp, tmp_path, portal_says):
    shot = saved_shot(tmp_path)
    portal_says(0, shot.as_uri())
    info = WindowInfo("gedit", "x", 4000, geometry=(500, 500, 20, 20), screen=(0, 0, 40, 20))
    assert asyncio.run(capture.grab("window", info)) is None
    assert not shot.exists()  # taken, so removed all the same


def test_a_denied_capture_gives_the_assistant_nothing(qapp, portal_says):
    portal_says(2, "")
    assert asyncio.run(capture.grab("screen")) is None


def test_a_link_given_as_the_picture_does_not_take_its_target_with_it(qapp, tmp_path, portal_says):
    target = saved_shot(tmp_path, "foto del usuario.png")
    link = tmp_path / "link.png"
    link.symlink_to(target)
    portal_says(0, link.as_uri())
    asyncio.run(capture.grab("screen"))
    assert target.exists()


def choose_a_region():
    region = capture.RegionCapture()
    got = []
    region.done.connect(got.append)
    region.start()
    assert wait_for(lambda: got, 20)
    settle()
    assert len(got) == 1
    return got[0]


@pytest.mark.parametrize("desktop", ["GNOME", "X-Cinnamon"])
def test_a_zone_is_chosen_in_the_window_of_the_portal(qapp, tmp_path, monkeypatch, portal_says, desktop):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", desktop)
    shot = saved_shot(tmp_path)
    asked = portal_says(0, shot.as_uri())
    image = choose_a_region()
    assert (image.width(), image.height()) == (40, 20) and asked == [True] and not shot.exists()


def test_cancelling_the_window_of_the_portal_gives_no_image(qapp, portal_says):
    portal_says(1, "")
    assert choose_a_region().isNull()


# ------------------------------------------------------------ an answer that nobody is waiting for any more (G7)
class ListeningBus(FakeBus):
    """Who is subscribed to `Response`, which is who the portal can still reach."""

    def __init__(self, monkeypatch):
        super().__init__(monkeypatch)
        self.listeners: list = []

    def connect(self, _service, path, _interface, name, receiver, slot):
        if name == "Response":
            self.listeners.append((path, receiver, str(slot)))
        return True

    def disconnect(self, _service, path, _interface, _name, receiver, _slot):
        self.listeners = [item for item in self.listeners if item[:2] != (path, receiver)]
        return True

    def answer(self, code: int, uri: str) -> None:
        for _path, receiver, slot in list(self.listeners):
            getattr(receiver, slot.lstrip("1").split("(")[0])(code, {"uri": uri})


@pytest.fixture
def bus(qapp, monkeypatch):
    """The real `portal.request`, over a session bus that answers when the test says."""
    from claude_panel.system import portal

    monkeypatch.setattr(portal, "_portal", None)
    return ListeningBus(monkeypatch)


def test_an_answer_in_time_gives_the_file_to_whoever_asked(tmp_path, bus):
    from claude_panel.system import portal

    shot = saved_shot(tmp_path)

    async def go():
        task = asyncio.ensure_future(portal.screenshot(False))
        await asyncio.sleep(0)
        bus.answer(0, shot.as_uri())
        return await task

    assert asyncio.run(go()) == shot and shot.exists()  # the caller reads it, and removes it


@pytest.mark.parametrize("how", ["stopped", "timed out", "loop gone"])
def test_a_capture_that_arrives_late_is_not_left_in_pictures(tmp_path, bus, monkeypatch, how):
    """«Detener» (or 180 s) with the question of the portal still open, and then the user accepts it."""
    from claude_panel.system import portal

    if how == "timed out":
        monkeypatch.setattr(portal, "ANSWER_TIMEOUT_S", 0.02)
    shot = saved_shot(tmp_path)

    async def go():
        task = asyncio.ensure_future(portal.screenshot(False))
        await asyncio.sleep(0)
        if how == "timed out":
            assert await task is None
        else:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if how != "loop gone":
            bus.answer(0, shot.as_uri())
            await asyncio.sleep(0.05)

    asyncio.run(go())
    if how == "loop gone":  # the thread that asked has ended with its loop
        bus.answer(0, shot.as_uri())
    settle()
    assert not shot.exists()


@pytest.mark.parametrize("what", ["denied", "a link"])
def test_a_late_answer_removes_nothing_that_is_not_its_capture(tmp_path, bus, what):
    from claude_panel.system import portal

    photo = saved_shot(tmp_path, "foto del usuario.png")
    link = tmp_path / "link.png"
    link.symlink_to(photo)

    async def go():
        task = asyncio.ensure_future(portal.screenshot(False))
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        bus.answer(2 if what == "denied" else 0, (photo if what == "denied" else link).as_uri())
        await asyncio.sleep(0.05)

    asyncio.run(go())
    settle()
    assert photo.exists()


def test_kde_still_uses_spectacle(monkeypatch):
    path = Path("/t/a.png")
    zone = ("spectacle", ["-b", "-n", "-r", "-o", "/t/a.png"])
    whole = ("spectacle", ["-b", "-n", "-f", "-o", "/t/a.png"])
    assert capture.capture_command("linux", path, "kde") == zone
    assert capture.window_capture_command("linux", path, None, "screen", "kde") == whole
    assert capture.capture_command("linux", path) == zone  # as the callers of before
