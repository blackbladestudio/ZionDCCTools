# -*- coding: utf-8 -*-
"""Run with Maya 2027 mayapy. Exercises the real Qt panel in an isolated offscreen host."""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts")))


def setUpModule():
	global app, cmds, tool, sync, QtCore, QtGui, QtWidgets
	os.environ["QT_QPA_PLATFORM"] = "offscreen"
	from PySide6 import QtCore, QtGui, QtWidgets
	app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
	for face in ("msyh.ttc", "msyhbd.ttc"):
		QtGui.QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + face)
	app.setFont(QtGui.QFont("Microsoft YaHei UI", 9))
	import maya.standalone
	maya.standalone.initialize(name="python")
	unittest.addModuleCleanup(maya.standalone.uninitialize)
	from maya import cmds
	from Modeling import ZionHairCardTool as tool, ZionHairCardSync as sync


def settle():
	# A page change can enqueue a second layout request when the scroll bar appears.
	for _ in range(3):
		app.processEvents()


class TestHairCardLayout(unittest.TestCase):
	def show_panel(self, docked):
		cmds.file(new=True, force=True)
		self.addCleanup(sync.uninstall)
		self.win = tool.ZionHairCardWindow()
		if docked:
			# Match the QWidget host in dock_to_maya_workspace without opening Maya's UI.
			self.host = QtWidgets.QWidget()
			self.host.setFixedSize(540, 760)
			layout = QtWidgets.QVBoxLayout(self.host)
			layout.setContentsMargins(0, 0, 0, 0)
			self.win.setWindowFlags(QtCore.Qt.Widget)
			layout.addWidget(self.win)
			self.addCleanup(self.host.close)
		else:
			self.host = self.win
			self.win.resize(980, 850)
		self.addCleanup(self.close_panel)
		self.host.show()
		self.win.show()
		settle()
		self.assertEqual(self.win.tabs.count(), 4)
		self.assertEqual(self.win.sub_tabs_geo.count(), 4)
		self.assert_size(docked)

	def close_panel(self):
		self.win.close()
		settle()

	def assert_size(self, docked):
		bounds = QtCore.QSize(540, 760) if docked else QtCore.QSize(980, 850)
		self.assertEqual(self.host.size(), bounds)
		self.assertEqual(self.win.size(), bounds)

	def reveal(self, widget):
		"""Follow scrollable ancestors from the deepest viewport to the outer page."""
		self.assertTrue(widget.isVisible(), widget.objectName() or str(widget))
		parent = widget.parentWidget()
		while parent:
			if isinstance(parent, QtWidgets.QScrollArea):
				parent.ensureWidgetVisible(widget, 4, 4)
				settle()
			parent = parent.parentWidget()

	def assert_hit(self, widget, pos, name):
		self.assertTrue(widget.visibleRegion().contains(pos), name + " is clipped")
		hit = self.host.childAt(widget.mapTo(self.host, pos))
		self.assertTrue(hit is widget or (hit and widget.isAncestorOf(hit)), name + " is obscured")

	def click(self, widget, pos=None):
		self.reveal(widget)
		pos = widget.rect().center() if pos is None else pos
		self.assert_hit(widget, pos, widget.objectName() or str(widget))
		self.assertTrue(widget.isEnabled(), str(widget))
		# Maya's PySide6 distribution does not include QtTest.
		left = QtCore.Qt.LeftButton
		for kind, held in ((QtCore.QEvent.MouseButtonPress, left),
						   (QtCore.QEvent.MouseButtonRelease, QtCore.Qt.NoButton)):
			event = QtGui.QMouseEvent(kind, QtCore.QPointF(pos), QtCore.QPointF(widget.mapToGlobal(pos)),
									  left, held, QtCore.Qt.NoModifier)
			app.sendEvent(widget, event)
		settle()

	def switch(self, tabs, index):
		bar = tabs.tabBar()
		self.click(bar, bar.tabRect(index).center())
		self.assertEqual(tabs.currentIndex(), index)
		self.assertTrue(tabs.currentWidget().isVisible())

	def check_width(self):
		for scroll in self.win.findChildren(QtWidgets.QScrollArea):
			if scroll.isVisible():
				self.assertEqual(scroll.horizontalScrollBar().maximum(), 0, "Panel must fit the viewport")

	def check_page(self, docked):
		self.assert_size(docked)
		self.check_width()
		for button in self.win.findChildren(QtWidgets.QAbstractButton):
			if not button.isVisible() or not (button.text().strip() or button.accessibleName()):
				continue
			label = button.text().replace("&", "") or button.accessibleName()
			with self.subTest(control=label):
				self.reveal(button)
				self.assert_hit(button, button.rect().center(), label)
				width = button.fontMetrics().horizontalAdvance(button.text().replace("&", ""))
				if not button.icon().isNull():
					width += button.iconSize().width()
				self.assertGreaterEqual(button.width(), width, label)

	def check_uv_selection(self):
		w = self.win
		table, canvas = w.tbl_uv_slots, w.uv_canvas
		guide, = cmds.ls(selection=True, long=True)
		before = tool.mayaio.get_curve_card_override(guide)
		table.scrollToItem(table.item(1, 1))
		settle()
		self.click(table.viewport(), table.visualItemRect(table.item(1, 1)).center())
		self.assertEqual(canvas._selected_idx, 1)
		self.assertEqual(tool.mayaio.get_curve_card_override(guide), before)

		def pick(index):
			slot = w.uv_slots[index]
			point = canvas._uv_to_widget((slot.u_min + slot.u_max) / 2., (slot.v_min + slot.v_max) / 2.)
			self.click(canvas, point.toPoint())
			self.assertEqual(table.currentRow(), index)

		w.cb_click_assign_uv.setChecked(False)
		pick(2)
		self.assertEqual(tool.mayaio.get_curve_card_override(guide), before)
		w.cb_click_assign_uv.setChecked(True)
		pick(3)
		self.assertEqual(tool.mayaio.get_curve_card_override(guide)["uv_slot_index"], 3)

	def check_export(self, docked):
		w = self.win
		fold, = [b for b in w.tabs.currentWidget().findChildren(QtWidgets.QPushButton)
				 if b.property("tone") == "fold"]
		self.assertFalse(w.btn_transfer_norm.isVisible())
		self.click(fold)
		self.assertTrue(w.btn_transfer_norm.isVisible())
		self.check_page(docked)
		self.click(fold)
		self.assertFalse(w.btn_transfer_norm.isVisible())
		w.cmb_export_mode.setCurrentIndex(w.cmb_export_mode.findData("groom_cards"))
		self.assertFalse(w.cb_include_lods.isEnabled())
		w.cmb_export_mode.setCurrentIndex(w.cmb_export_mode.findData("both"))
		self.assertTrue(w.cb_include_lods.isEnabled())
		self.click(w.btn_validate)
		self.assertGreater(w.tbl_report.rowCount(), 0)
		states = [w.tbl_report.item(row, 0).text() for row in range(w.tbl_report.rowCount())]
		for state in ("通过", "警告", "阻断"):
			self.assertIn(f"{state} {states.count(state)}", w.lbl_report_summary.text())
		self.check_page(docked)

	def check_workflow(self, docked):
		self.show_panel(docked)
		w = self.win
		self.assertEqual(w.tabs.currentIndex(), 0)
		self.assertEqual(w.lst_layers.isVisible(), not docked)
		self.assertTrue(w.cmb_layer.isVisible())
		self.assertEqual(w.cmb_layer.count(), len(w.layers))
		self.assertFalse(w.btn_batch.isChecked())
		self.assertFalse(w.btn_legacy_import.isChecked())
		self.check_page(docked)
		for toggle, action in ((w.btn_batch, w.btn_extract_gen), (w.btn_legacy_import, w.btn_ingest_external)):
			self.assertFalse(action.isVisible())
			self.click(toggle)
			self.assertTrue(action.isVisible())
			self.check_page(docked)
			self.click(toggle)
			self.assertFalse(action.isVisible())

		src = cmds.curve(d=1, p=[(0, 0, 0), (0, 4, 0)])
		cmds.select(src, replace=True)
		with patch.object(QtWidgets.QMessageBox, "warning") as warning:
			self.click(w.btn_native_curves)
			warning.assert_not_called()
		self.assertEqual(w.tabs.currentIndex(), 1)
		self.assertEqual(w.sub_tabs_geo.currentIndex(), 0)
		self.assertTrue(w.btn_brush_sculpt.isVisible())
		for index in range(4):
			self.switch(w.sub_tabs_geo, index)
			self.check_page(docked)
		self.switch(w.tabs, 2)
		self.check_page(docked)
		self.click(w.btn_uv_mode_alpha)
		self.assertTrue(w.btn_uv_mode_alpha.isChecked())
		self.click(w.btn_uv_mode_rgb)
		self.assertTrue(w.btn_uv_mode_rgb.isChecked())
		self.check_uv_selection()

		if docked:
			self.click(w.btn_layers)
			self.assertTrue(w.lst_layers.isVisible())
			self.check_page(docked)
			self.click(w.btn_layers)
			self.assertFalse(w.lst_layers.isVisible())
		w.cmb_layer.setCurrentIndex(1)
		settle()
		self.assertEqual(w.current_layer_idx, 1)
		self.assertEqual(w.lst_layers.currentRow(), 1)
		self.assertEqual(w.tabs.currentIndex(), 2)
		self.switch(w.tabs, 3)
		self.check_page(docked)
		self.check_export(docked)
		self.switch(w.tabs, 0)
		self.assertTrue(w.btn_native_curves.isVisible())

	def test_empty_and_edited_layer_actions(self):
		self.show_panel(False)
		w = self.win
		for control in (w.btn_native_edit, w.btn_rebuild_cur, w.btn_rebuild_all, w.btn_apply_geo, w.btn_export_fbx):
			self.assertFalse(control.isEnabled())
		self.click(w.btn_native_place)
		self.assertEqual(w.tabs.currentIndex(), 0)
		self.assertIn("拾取", w.lbl_status.text())
		cmds.select(cmds.curve(d=1, p=[(0, 0, 0), (0, 2, 0)]), replace=True)
		self.click(w.btn_native_curves)
		self.assertTrue(w.btn_apply_geo.isEnabled())
		self.assertTrue(w.btn_native_edit.isEnabled())
		w.cmb_layer.setCurrentIndex(1)
		self.assertFalse(w.btn_apply_geo.isEnabled())
		self.assertTrue(w.btn_rebuild_all.isEnabled())
		self.assertTrue(w.btn_export_fbx.isEnabled())

	def test_report_reflows_and_scene_reset(self):
		self.show_panel(False)
		w = self.win
		cmds.select(cmds.curve(d=1, p=[(0, 0, 0), (0, 2, 0)]), replace=True)
		self.click(w.btn_native_curves)
		self.switch(w.tabs, 3)
		self.click(w.btn_validate)
		table = w.tbl_report
		actual, rule, fix = [table.item(0, i).text() for i in (2, 3, 4)]
		for width in (540, 390, 980):
			w.resize(width, 600)
			settle()
			self.assertEqual(table.horizontalScrollBar().maximum(), 0)
			self.assertEqual(table.isColumnHidden(4), width != 980)
			if width == 980:
				self.assertEqual(table.item(0, 2).text(), actual)
			else:
				for text in (actual, rule, fix):
					self.assertIn(text, table.item(0, 2).text())
			for b in (w.btn_export_fbx, w.btn_validate):
				self.assert_hit(b, b.rect().center(), b.text())
		w.cmb_export_mode.setCurrentIndex(1)
		self.assertEqual(table.rowCount(), 0)
		self.click(w.btn_validate)
		w.le_fbx_out.setText("previous.fbx")
		w.uv_canvas.load_texture("previous.png")
		cmds.file(new=True, force=True)
		settle()
		self.assertFalse(w.uv_canvas.texture_path())
		self.assertFalse(w.le_fbx_out.text())
		self.assertEqual(table.rowCount(), 0)
		self.assertEqual(w.tabs.currentIndex(), 0)

	def test_profile_and_wheel_guard(self):
		self.show_panel(True)
		w = self.win
		self.switch(w.tabs, 1)
		self.switch(w.sub_tabs_geo, 1)

		def wheel(control):
			self.reveal(control)
			pos = control.rect().center()
			event = QtGui.QWheelEvent(QtCore.QPointF(pos), QtCore.QPointF(control.mapToGlobal(pos)),
				QtCore.QPoint(), QtCore.QPoint(0, -120), QtCore.Qt.NoButton, QtCore.Qt.NoModifier,
				QtCore.Qt.NoScrollPhase, False)
			app.sendEvent(control, event)
			settle()

		w.tabs.tabBar().setFocus()
		profile, segments = w.cmb_profile.currentData(), w.sp_len_segs.value()
		self.assertFalse(w.cmb_profile.hasFocus())
		self.assertFalse(w.sp_len_segs.hasFocus())
		wheel(w.cmb_profile)
		wheel(w.sp_len_segs)
		self.assertEqual(profile, w.cmb_profile.currentData())
		self.assertEqual(segments, w.sp_len_segs.value())
		w.sp_len_segs.setFocus()
		settle()
		wheel(w.sp_len_segs)
		self.assertEqual(w.sp_len_segs.value(), segments - w.sp_len_segs.singleStep())
		for mode in ("tube", "braid", "custom", "flat"):
			w.cmb_profile.setCurrentIndex(w.cmb_profile.findData(mode))
			settle()
			self.assertEqual(w.sp_tube_sides.isVisible(), mode in ("tube", "braid"))
			self.assertEqual(w.sp_braid_turns.isVisible(), mode == "braid")
			self.assertEqual(w.btn_edit_custom_profile.isVisible(), mode == "custom")
		self.click(w.cb_dyn_divs, QtCore.QPoint(8, w.cb_dyn_divs.height() // 2))
		self.assertFalse(w.sp_len_segs.isEnabled())
		self.assertTrue(w.sp_target_seg_cm.isEnabled())

	def test_minimum_width(self):
		self.show_panel(False)
		w = self.win
		w.resize(390, 760)
		settle()
		self.assertEqual(w.width(), 390)
		for page in range(w.tabs.count()):
			self.switch(w.tabs, page)
			if page == 1:
				for index in range(w.sub_tabs_geo.count()):
					self.switch(w.sub_tabs_geo, index)
					with self.subTest(subpage=w.sub_tabs_geo.tabText(index)):
						self.check_width()
			else:
				self.check_width()

	def test_resize_keeps_workspace(self):
		self.show_panel(False)
		w = self.win
		self.switch(w.tabs, 1)
		self.switch(w.sub_tabs_geo, 2)
		w.resize(540, 760)
		settle()
		self.assertTrue(w.btn_layers.isVisible())
		self.assertFalse(w.lst_layers.isVisible())
		self.click(w.btn_layers)
		self.assertTrue(w.lst_layers.isVisible())
		w.resize(980, 850)
		settle()
		self.assertTrue(w.lst_layers.isVisible())
		self.assertFalse(w.btn_layers.isVisible())
		self.assertFalse(w.btn_layers.isChecked())
		self.assertTrue(w.tabs.isVisible())
		self.assertEqual(w.tabs.currentIndex(), 1)
		self.assertEqual(w.sub_tabs_geo.currentIndex(), 2)
		self.check_page(False)

	def test_docked_workflow(self):
		self.check_workflow(docked=True)

	def test_floating_workflow(self):
		self.check_workflow(docked=False)


if __name__ == "__main__":
	unittest.main(verbosity=2)
