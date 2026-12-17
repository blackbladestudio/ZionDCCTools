# -*- coding: utf-8 -*-
"""Run with mayapy tests/ZionHairCardFillFlowTests.py. Exercises the real Qt and Maya scene lifecycle."""
import os
import sys
import unittest
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts")))


def escape(dialog):
	event = QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier)
	app.sendEvent(dialog, event)


class TestFillDialog(unittest.TestCase):
	def test_cancel_once_from_button_escape_or_titlebar(self):
		for dismiss in (lambda p: p.btn_cancel.click(), escape, lambda p: p.close()):
			with self.subTest(dismiss=dismiss):
				cancel = Mock()
				popup = tool.FillCountPopup(4, "chain", False, .1, None, cancel)
				popup.show()
				dismiss(popup)
				popup.reject()
				cancel.assert_called_once_with()
				app.processEvents()

	def test_full_count_range_and_accept(self):
		cancel, apply = Mock(), Mock(return_value="Preview")
		popup = tool.FillCountPopup(30, "chain", False, .1, apply, cancel)
		popup.show()
		self.assertEqual(popup.sld_count.value(), 30)
		popup.sp_count.setValue(32)
		self.assertEqual(popup.sld_count.value(), 32)
		popup.sld_count.setValue(27)
		self.assertEqual(popup.sp_count.value(), 27)
		self.assertEqual(apply.call_count, 2)
		self.assertFalse(popup.sp_offset.isEnabled())
		popup.cb_collide.click()
		self.assertTrue(popup.sp_offset.isEnabled())
		popup.btn_ok.click()
		self.assertTrue(popup._confirmed)
		cancel.assert_not_called()
		app.processEvents()


class TestFillSession(unittest.TestCase):
	def setUp(self):
		cmds.file(new=True, force=True)
		cmds.undoInfo(state=True)
		self.addCleanup(sync.uninstall)
		self.addCleanup(app.processEvents)
		source = [cmds.curve(d=1, p=[(x, 0., 0.), (x, 2., 0.)]) for x in (0., 1., 2.)]
		layer, = io.create_editable_layers(core.CardLayerConfig(name="Fill"), [core.UVSlot()], "nurbsCurve", nodes=source)
		self.mesh = layer["mesh"]
		self.group = layer["curves_group"]
		self.guides = io.ordered_layer_guides(self.group, self.mesh)
		self.win = tool.ZionHairCardWindow()
		self.addCleanup(self.close_window)
		self.win.show()
		self.win.sp_fill_count.setValue(2)
		cmds.select(self.guides[:2], replace=True)
		app.processEvents()

	def close_window(self):
		if tool.isValid(self.win) and self.win.isVisible():
			self.win.close()

	def preview(self):
		with patch.object(QtWidgets.QMessageBox, "warning") as warning:
			self.win.btn_fill_cards.click()
			warning.assert_not_called()
		self.assertEqual(io.list_scene_layers()[0]["stats"]["cards"], 5)
		self.assertIsNotNone(self.win._fill_popup)
		return self.win._fill_popup

	def test_reopen_then_escape_restores_guides_mesh_and_selection(self):
		before = cmds.xform(self.mesh + ".vtx[*]", q=True, ws=True, t=True)
		popup = self.preview()
		popup.sld_count.setValue(4)
		self.assertEqual(io.list_scene_layers()[0]["stats"]["cards"], 7)
		self.assertEqual(cmds.ls(sl=True, long=True), self.guides[:2])
		new_popup = self.preview()
		self.assertIsNot(popup, new_popup)
		escape(new_popup)
		self.assertIsNone(self.win._fill_popup)
		self.assertIsNone(self.win._fill_session)
		self.assertEqual(io.ordered_layer_guides(self.group, self.mesh), self.guides)
		self.assertEqual(cmds.ls(sl=True, long=True), self.guides[:2])
		np.testing.assert_allclose(cmds.xform(self.mesh + ".vtx[*]", q=True, ws=True, t=True), before, atol=1e-5)

	def test_cancel_after_rename_preserves_same_named_independent_curve(self):
		popup = self.preview()
		original = io.ordered_layer_guides(self.group, self.mesh)[-1]
		renamed = cmds.rename(original, "RenamedPreview")
		extra = cmds.duplicate(self.guides[0], name=original.split("|")[-1])[0]
		popup.close()
		self.assertFalse(cmds.objExists(renamed))
		self.assertTrue(cmds.objExists(extra))
		self.assertEqual(io.list_scene_layers()[0]["stats"]["cards"], 4)

	def test_cancel_after_undo_of_count_change(self):
		popup = self.preview()
		popup.sld_count.setValue(4)
		cmds.undo()
		self.assertEqual(io.list_scene_layers()[0]["stats"]["cards"], 5)
		popup.btn_cancel.click()
		self.assertEqual(io.ordered_layer_guides(self.group, self.mesh), self.guides)

	def test_main_window_close_rolls_back(self):
		self.preview()
		self.win.close()
		self.assertEqual(io.ordered_layer_guides(self.group, self.mesh), self.guides)

	def test_main_window_escape_rolls_back(self):
		self.preview()
		escape(self.win)
		self.assertEqual(io.ordered_layer_guides(self.group, self.mesh), self.guides)

	def test_selected_faces_survive_replacing_a_preview(self):
		starts = [a for a, _ in io._get_card_meta(self.mesh)["card_face_ranges"]]
		faces = [f"{self.mesh}.f[{index}]" for index in starts[:2]]
		cmds.select(faces, replace=True)
		self.preview()
		self.assertEqual(cmds.ls(sl=True, long=True, flatten=True), faces)
		popup = self.preview()
		popup.reject()
		self.assertEqual(cmds.ls(sl=True, long=True, flatten=True), faces)

	def test_accept_survives_main_window_close(self):
		popup = self.preview()
		popup.sp_count.setValue(3)
		popup.btn_ok.click()
		self.assertIsNone(self.win._fill_session)
		self.win.close()
		self.assertEqual(io.list_scene_layers()[0]["stats"]["cards"], 6)

	def test_scene_switch_discards_stale_preview(self):
		self.preview()
		with patch.object(io, "build_or_rebuild_layer", wraps=io.build_or_rebuild_layer) as rebuild:
			cmds.file(new=True, force=True)
			app.processEvents()
			self.assertIsNone(self.win._fill_popup)
			self.assertIsNone(self.win._fill_session)
			rebuild.assert_not_called()


if __name__ == "__main__":
	os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
	from PySide6 import QtCore, QtGui, QtWidgets
	app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
	import maya.standalone
	maya.standalone.initialize(name="python")
	try:
		from maya import cmds
		from Modeling import ZionHairCardTool as tool, ZionHairCardMaya as io
		from Modeling import ZionHairCardCore as core, ZionHairCardSync as sync
		result = unittest.main(verbosity=2, exit=False)
	finally:
		maya.standalone.uninitialize()
	sys.exit(0 if result.result.wasSuccessful() else 1)
