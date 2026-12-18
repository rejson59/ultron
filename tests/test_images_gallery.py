"""The gallery model behind the images panel: listing and safe deletion.

The panel is a viewer over these two functions; what they must never do is
lie about files (an entry for something that is not there) or delete outside
their folder (a gallery that can remove arbitrary files is malware with a
nice icon).
"""

from __future__ import annotations

import os
import time

from ultron import images


def _home(isolated_home):
    root = isolated_home / "artifacts"
    root.mkdir()
    return root


def test_the_gallery_lists_pictures_newest_first(isolated_home):
    root = _home(isolated_home)
    old = root / "20260101-000000-stary.png"
    new = root / "20261217-000000-nowy.jpg"
    old.write_bytes(b"a")
    new.write_bytes(b"b")
    os.utime(old, (time.time() - 500, time.time() - 500))
    os.utime(new, (time.time(), time.time()))

    entries = images.gallery()

    assert [e["name"] for e in entries] == ["20261217-000000-nowy.jpg", "20260101-000000-stary.png"]
    assert entries[0]["path"].endswith("20261217-000000-nowy.jpg")
    assert entries[0]["size"] == 1


def test_files_that_are_not_pictures_stay_out_of_the_gallery(isolated_home):
    root = _home(isolated_home)
    (root / "raport.pdf").write_bytes(b"x")
    (root / "20261217-000000-kot.png").write_bytes(b"x")

    assert [e["name"] for e in images.gallery()] == ["20261217-000000-kot.png"]


def test_a_missing_artifacts_folder_is_an_empty_gallery_not_a_crash(isolated_home):
    assert images.gallery() == []


def test_the_gallery_honours_its_limit(isolated_home):
    root = _home(isolated_home)
    for index in range(5):
        p = root / f"2026121{index}-000000-x.png"
        p.write_bytes(b"x")
        os.utime(p, (time.time() + index, time.time() + index))

    assert len(images.gallery(limit=2)) == 2


def test_deleting_inside_the_artifacts_folder_works(isolated_home):
    root = _home(isolated_home)
    victim = root / "20261217-000000-kot.png"
    victim.write_bytes(b"x")

    assert images.delete_generated(str(victim)) is True
    assert not victim.exists()


def test_deleting_anything_outside_the_artifacts_folder_is_refused(isolated_home):
    root = _home(isolated_home)
    outsider = isolated_home / "notatki.txt"
    outsider.write_bytes(b"x")

    assert images.delete_generated(str(outsider)) is False
    assert outsider.exists(), "a file outside the folder was deleted through the gallery"

    # A crafted path that spells its way out with .. must be refused too.
    sneaky = str(root / ".." / "notatki.txt")
    assert images.delete_generated(sneaky) is False
    assert outsider.exists()


def test_deleting_a_missing_file_says_no(isolated_home):
    root = _home(isolated_home)

    assert images.delete_generated(str(root / "nie-ma.png")) is False
