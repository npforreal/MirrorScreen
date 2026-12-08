"""App icon asset: present, square and usable by Qt."""

from __future__ import annotations

from importlib import resources

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from mirror_screen.app import _app_icon


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_icon_asset_is_a_large_square_png():
    asset = resources.files("mirror_screen").joinpath("assets/icon.png")
    with resources.as_file(asset) as path:
        image = QImage(str(path))
    assert not image.isNull()
    assert image.width() == image.height()
    assert image.width() >= 512


def test_app_icon_loads_for_qt(qapp):
    icon = _app_icon()
    assert not icon.isNull()
    assert not icon.pixmap(64, 64).isNull()
