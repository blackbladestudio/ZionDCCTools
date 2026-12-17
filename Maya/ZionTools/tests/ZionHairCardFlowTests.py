# -*- coding: utf-8 -*-
"""mayapy tests/ZionHairCardFlowTests.py — Maya 图层、视口工具与操作面板联动。"""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts")))


class TestLayerFlow(unittest.TestCase):
	def setUp(self):
		cmds.file(new=True, force=True)
		cmds.undoInfo(state=True)
		self.addCleanup(sync.uninstall)
		self.head = cmds.ls(cmds.polySphere(ch=False, radius=4)[0], long=True)[0]
		self.proxy = cmds.ls(cmds.polySphere(ch=False, radius=5)[0], long=True)[0]
		points = np.array([[1., 3, 0], [1, 2, 0], [1, 1, 1], [1, 0, 1]])
		strands = [core.StrandInput(points=points + [i, 0, 0]) for i in range(3)]
		self.custom = {"r": "layer_depth", "g": "edge_falloff", "b": "root_to_tip", "a": "mobility"}
		first = core.CardLayerConfig(name="First", vertex_color_map=dict(self.custom))
		presets = core.load_spec()["vertex_color_presets"]
		second = core.CardLayerConfig(name="Second", vertex_color_map=presets["GroomCards_Compatible"])
		self.mesh, _ = io.build_or_rebuild_layer(first, [core.UVSlot()], strands,
			scalp_mesh=self.head, proxy_mesh=self.proxy, proxy_normal_blend=.3)
		io.build_or_rebuild_layer(second, [core.UVSlot()], strands)
		io.set_layer_display_state("First", show_cards=True, show_curves=False, frozen=True)
		io.set_layer_display_state("Second", show_cards=False, show_curves=True, frozen=False)
		self.win = tool.ZionHairCardWindow()
		self.addCleanup(self.win.close)

	@staticmethod
	def _uvs(mesh):
		fn, _ = io._get_mesh_fn(mesh)
		return np.array([list(uv) for uv in fn.getUVs("map1")])

	def _uv_panel(self):
		w = self.win
		w.uv_slots = [core.UVSlot(), core.UVSlot(name="Side", u_min=.25, u_max=.5, v_min=.6, v_max=.8)]
		w._refresh_uv_table_and_canvas()
		w.cb_click_assign_uv.setChecked(True)
		return w

	def test_uv_canvas_ignores_external_mesh_and_button_requires_faces(self):
		w = self._uv_panel()
		before = self._uvs(self.head)
		other = self._uvs(self.proxy)
		cmds.select(self.head, replace=True)
		with patch.object(cmds, "polyListComponentConversion", wraps=cmds.polyListComponentConversion) as convert:
			w._on_canvas_slot_clicked(1)
			self.assertEqual(w.uv_canvas._selected_idx, 1)
			w.btn_reassign_uv.click()
			self.assertIn("外部网格", w.lbl_status.text())
			np.testing.assert_array_equal(self._uvs(self.head), before)
			cmds.select([self.head + ".f[0:1]", self.proxy], replace=True)
			selection = cmds.ls(sl=True, long=True)
			w._on_canvas_slot_clicked(1)
			np.testing.assert_array_equal(self._uvs(self.head), before)
			w.btn_reassign_uv.click()
			convert.assert_not_called()
		self.assertEqual(cmds.ls(sl=True, long=True), selection)
		after = self._uvs(self.head)
		fn, _ = io._get_mesh_fn(self.head)
		counts, ids = fn.getAssignedUVs("map1")
		allowed = set(list(ids)[:counts[0] + counts[1]])
		changed = set(np.flatnonzero(np.any(after != before, axis=0)))
		self.assertTrue(changed)
		self.assertTrue(changed.issubset(allowed))
		np.testing.assert_array_equal(self._uvs(self.proxy), other)

	def test_uv_mixed_cards_preserved_and_unrelated_mesh(self):
		w = self._uv_panel()
		source = cmds.polyPlane(sx=1, sy=4, ch=False)[0]
		preserved, _ = io.ingest_external_card_meshes([source], core.CardLayerConfig(name="Legacy"),
			extract_curves=False, proxy_normal_blend=0.)
		original = self._uvs(source)
		head_uvs = self._uvs(self.head)
		cmds.select([preserved, self.mesh + ".f[0]", self.head + ".f[0]", source], replace=True)
		selection = cmds.ls(sl=True, long=True)
		w._on_canvas_slot_clicked(1)
		self.assertEqual(cmds.ls(sl=True, long=True), selection)
		self.assertIn("已跳过", w.lbl_status.text())
		self.assertEqual(io._get_card_meta(self.mesh)["card_slot_indices"], [1, 0, 0])
		u, v = self._uvs(preserved)
		np.testing.assert_allclose([u.min(), u.max(), v.min(), v.max()], [.25, .5, .6, .8])
		np.testing.assert_array_equal(self._uvs(source), original)
		np.testing.assert_array_equal(self._uvs(self.head), head_uvs)

	def test_switch_reads_scene_without_mutating_it(self):
		w = self.win
		self.assertEqual(w.le_scalp.text(), self.head)
		self.assertEqual(w.le_proxy.text(), self.proxy)
		self.assertAlmostEqual(w.sp_proxy_blend.value(), .3)
		self.assertIsNone(w.cmb_vc_preset.currentData())
		with patch.object(io, "set_layer_display_state", wraps=io.set_layer_display_state) as command:
			w.cmb_layer.setCurrentIndex(1)
			self.assertEqual(w.lst_layers.currentRow(), 1)
			self.assertEqual(w.le_scalp.text(), "")
			self.assertEqual(w.le_proxy.text(), "")
			self.assertAlmostEqual(w.sp_proxy_blend.value(), 0.)
			self.assertEqual(w.cmb_vc_preset.currentData(), "GroomCards_Compatible")
			self.assertFalse(w.btn_vis_freeze.isChecked())
			self.assertTrue(w.btn_vis_crv.isChecked())
			w.lst_layers.setCurrentRow(0)
			self.assertEqual(w.cmb_layer.currentIndex(), 0)
			self.assertTrue(w.btn_vis_freeze.isChecked())
			self.assertTrue(w.btn_vis_geo.isChecked())
			self.assertEqual(w.layers[0].vertex_color_map, self.custom)
			command.assert_not_called()

	def test_add_and_copy_keep_unsaved_controls(self):
		w = self.win
		w.sp_width_cm.setValue(2.7)
		w.le_proxy.clear()
		w._on_add_layer()
		self.assertEqual(w.le_scalp.text(), self.head)
		self.assertFalse(w.btn_vis_freeze.isEnabled())
		w.lst_layers.setCurrentRow(1)
		w.lst_layers.setCurrentRow(0)
		self.assertEqual(w.le_proxy.text(), "")
		self.assertAlmostEqual(w.sp_width_cm.value(), 2.7)
		w.sp_width_cm.setValue(3.2)
		w._on_dup_layer()
		self.assertEqual(w._current_layer().name, "First_Copy")
		self.assertAlmostEqual(w._current_layer().width_cm, 3.2)
		self.assertEqual(w._current_layer().vertex_color_map, self.custom)
		self.assertEqual(w.le_scalp.text(), self.head)
		self.assertEqual(w.le_proxy.text(), "")

	def test_batch_rebuild_uses_each_layers_binding_and_drafts(self):
		w = self.win
		w.sp_proxy_blend.setValue(.6)
		w.lst_layers.setCurrentRow(1)
		w._on_add_layer()
		draft = w._current_layer().name
		w._on_rebuild_all()
		self.assertFalse(cmds.objExists(draft))
		first, second = io.list_scene_layers()
		self.assertEqual(io._resolve_message_link(first["group"], io.MSG_ATTR_SCALP), self.head)
		self.assertEqual(io._resolve_message_link(first["group"], io.MSG_ATTR_PROXY), self.proxy)
		self.assertAlmostEqual(io._get_json_attr(first["group"], "zionProxyBlend"), .6)
		self.assertIsNone(io._resolve_message_link(second["group"], io.MSG_ATTR_SCALP))
		self.assertIsNone(io._resolve_message_link(second["group"], io.MSG_ATTR_PROXY))
		self.assertAlmostEqual(io._get_json_attr(second["group"], "zionProxyBlend"), 0.)

	def test_refresh_colors_preserves_others_and_uses_built_geometry(self):
		w = self.win
		w.cmb_layer.setCurrentIndex(1)
		w.cmb_vc_preset.setCurrentIndex(w.cmb_vc_preset.findData("MetaHuman_Standard"))
		segments = w.sp_len_segs.value()
		w.sp_len_segs.setValue(segments + 1)
		w.cmb_layer.setCurrentIndex(0)
		with patch.object(io, "refresh_vertex_colors", wraps=io.refresh_vertex_colors) as refresh:
			w._on_refresh_vertex_colors()
		self.assertEqual(refresh.call_count, 2)
		self.assertEqual(refresh.call_args.args[1].length_segments, segments)
		first, second = io.list_scene_layers()
		self.assertEqual(first["config"].vertex_color_map, self.custom)
		self.assertEqual(second["config"].vertex_color_map, w.spec_data["vertex_color_presets"]["MetaHuman_Standard"])
		self.assertEqual(second["config"].length_segments, segments)

	def test_reload_drops_stale_draft_and_overlay(self):
		w = self.win
		w.le_scalp.clear()
		w.cmb_layer.setCurrentIndex(1)
		overlay, _ = io.ensure_phase3_plugins_loaded()
		w.btn_xray_toggle.setChecked(True)
		self.assertTrue(overlay.get_overlay_state()["xray_enabled"])
		w._on_scene_opened()
		self.assertEqual(w.le_scalp.text(), self.head)
		self.assertFalse(w.btn_xray_toggle.isChecked())
		self.assertFalse(overlay.get_overlay_state()["xray_enabled"])

	def test_edit_selected_card_keeps_corresponding_guide(self):
		w = self.win
		group = io._get_layer_curves_group(io.list_scene_layers()[0]["group"])
		guides = io.ordered_layer_guides(group, self.mesh)
		face = io._get_card_meta(self.mesh)["card_face_ranges"][1][0]
		cmds.select(f"{self.mesh}.f[{face}]", replace=True)
		w._on_native_edit()
		self.assertEqual(cmds.ls(sl=True, long=True), [guides[1]])
		self.assertTrue(w.btn_vis_all.isChecked())
		self.assertTrue(w.btn_vis_freeze.isChecked())

	def test_retarget_sculpt_xray_and_selection_based_brush(self):
		w = self.win
		overlay, contexts = io.ensure_phase3_plugins_loaded()
		with patch.object(QtWidgets.QMessageBox, "warning") as warning:
			w.btn_brush_sculpt.click()
			self.assertTrue(w.btn_vis_all.isChecked())
			self.assertTrue(w.btn_vis_freeze.isChecked())
			w.btn_xray_toggle.setChecked(True)
			with patch.object(io, "refresh_xray_overlay_for_layer", wraps=io.refresh_xray_overlay_for_layer) as xray:
				w.cmb_layer.setCurrentIndex(1)
				xray.assert_called_with("Second", enabled=True)
			self.assertEqual(contexts.get_ctx_config()["layer_name"], "Second")
			self.assertIsNone(contexts.get_ctx_config()["scalp_mesh"])
			self.assertEqual(len(overlay.get_overlay_state()["xray_curves"]), 3)
			w.btn_brush_twist.click()
			self.assertTrue(w.btn_brush_twist.isChecked())
			w.cmb_layer.setCurrentIndex(0)
			self.assertFalse(w.btn_brush_twist.isChecked())
			w._on_add_layer()
			self.assertFalse(w.btn_xray_toggle.isChecked())
			self.assertFalse(overlay.get_overlay_state()["xray_enabled"])
			warning.assert_not_called()

	def test_placed_stroke_uses_new_layer_and_exits_when_scalp_missing(self):
		w = self.win
		_, contexts = io.ensure_phase3_plugins_loaded()
		with patch.object(QtWidgets.QMessageBox, "warning") as warning:
			w.btn_brush_place.click()
			w._on_add_layer()
			warning.assert_not_called()
		new_layer = w._current_layer().name
		self.assertTrue(w.btn_brush_place.isChecked())
		self.assertEqual(contexts.get_ctx_config()["layer_name"], new_layer)
		contexts.commit_placed_stroke_to_layer([(0., 3., 1.), (0., 2., 1.), (0., 1., 1.), (0., 0., 1.)])
		counts = {layer["config"].name: layer["stats"]["cards"] for layer in io.list_scene_layers()}
		self.assertEqual(counts, {"First": 3, "Second": 3, new_layer: 1})
		w.cmb_layer.setCurrentIndex(1)
		self.assertFalse(w.btn_brush_place.isChecked())

	def test_maya_shortcuts_update_brush_without_resetting_tool(self):
		w = self.win
		contexts = SimpleNamespace(get_ctx_config=lambda: {"radius_px": 112.0})
		with patch.dict(sys.modules, {"ZionHairCardContexts": contexts}), \
				patch.object(io, "activate_interactive_brush", return_value="brush"), \
				patch.object(io, "configure_interactive_brush_session") as configure:
			w._on_activate_brush("sculpt")
			w._check_layer_brush()
			self.assertEqual(w.sp_brush_radius.value(), 112)
			configure.assert_not_called()
			with patch.object(cmds, "about", return_value=False), \
					patch.object(cmds, "currentCtx", return_value="move"), patch.object(cmds, "setToolTo") as switch:
				w._check_layer_brush()
				self.assertFalse(w.btn_brush_sculpt.isChecked())
				self.assertFalse(w._brush_watch.isActive())
				switch.assert_not_called()


if __name__ == "__main__":
	os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
	from PySide6 import QtWidgets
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
