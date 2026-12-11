# -*- coding: utf-8 -*-
"""Use the Qt/Shiboken pair shipped with the running Maya, never mix bindings."""
from maya import cmds
from importlib import import_module


def _host_qt_major():
    try:
        raw = str(cmds.about(qtVersion=True)).strip()
        if raw.split('.', 1)[0] in ('5', '6'):
            return int(raw.split('.', 1)[0])
    except (RuntimeError, TypeError, ValueError):
        pass
    # Maya 2025 was the first desktop release to ship Qt 6.
    import re
    year = re.search(r'\b20\d{2}\b', str(cmds.about(version=True)))
    if year:
        return 6 if int(year.group()) >= 2025 else 5
    raise RuntimeError('Cannot determine the Qt version shipped with Maya.')


QT_MAJOR = _host_qt_major()
qt_package = 'PySide6' if QT_MAJOR == 6 else 'PySide2'
shiboken_package = 'shiboken6' if QT_MAJOR == 6 else 'shiboken2'
QtCore = import_module(qt_package + '.QtCore')
QtGui = import_module(qt_package + '.QtGui')
QtWidgets = import_module(qt_package + '.QtWidgets')
_shiboken = import_module(shiboken_package)
wrapInstance, isValid = _shiboken.wrapInstance, _shiboken.isValid
QAction = QtGui.QAction if QT_MAJOR == 6 else QtWidgets.QAction
QShortcut = QtGui.QShortcut if QT_MAJOR == 6 else QtWidgets.QShortcut


def menu_exec(menu, position):
    return menu.exec(position) if QT_MAJOR == 6 else menu.exec_(position)


def action_widgets(action):
    items = action.associatedObjects() if QT_MAJOR == 6 else action.associatedWidgets()
    return [item for item in items if isinstance(item, QtWidgets.QWidget)]


def mouse_pos(event):
    return event.position().toPoint() if QT_MAJOR == 6 else event.pos()


def mouse_global_pos(event):
    return event.globalPosition().toPoint() if QT_MAJOR == 6 else event.globalPos()
