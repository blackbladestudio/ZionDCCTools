# -*- coding: utf-8 -*-
"""mayapy tests/ZionHairCardRuntimeTests.py — in-process Maya DAG, Qt window and timers."""
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts")))


class TestRuntime(unittest.TestCase):
	def setUp(self):
		cmds.file(new=True, force=True)
		cmds.undoInfo(state=True)
		self.service = sync.install()
		self.addCleanup(sync.uninstall)
		self.slots = [core.UVSlot(u_max=.5), core.UVSlot(u_min=.5)]
		self.cfg = core.CardLayerConfig(name="Base_Dense", length_segments=5, root_embed_cm=0.)
		points = np.array([[0, 0, 0], [1, -1, 2], [1.2, 0, 1.7], [1, -1, 3.5], [1.7, -1, 4.5]])
		strands = [core.StrandInput(points=points+[i * 1.5, 0, 0]) for i in range(5)]
		self.mesh, _ = io.build_or_rebuild_layer(self.cfg, self.slots, strands)
		self.layer, = io.list_scene_layers()
		self.group = io._get_layer_curves_group(self.layer["group"])
		self.guides = io.ordered_layer_guides(self.group, self.mesh)

	def vertices(self, mesh=None):
		return np.asarray(cmds.xform((mesh or self.mesh) + ".vtx[*]", q=True, ws=True, t=True)).reshape(-1, 3)

	def normals(self):
		fn, _ = io._get_mesh_fn(self.mesh)
		self.assertTrue(all(fn.isNormalLocked(i) for i in range(fn.numNormals)))
		return np.array([list(n) for face in range(fn.numPolygons) for n in fn.getFaceVertexNormals(face)])

	def test_actual_window_close_timer_nested_and_reopen(self):
		with patch.dict(sys.modules, {"Modeling.ZionHairCardAdapters": None}):
			win = tool.ZionHairCardWindow()
			try:
				cmds.select(self.guides[:2], replace=True)
				win._run_guide_action("bind")
				child, = cmds.ls(sl=True, long=True)
				cmds.select([child, self.guides[2]], replace=True)
				win._run_guide_action("bind")
				root, = cmds.ls(sl=True, long=True)
				self.assertTrue(cmds.attributeQuery("zionBundleNodes", node=root, exists=True))
				cmds.select(self.mesh + ".f[0]", replace=True)
				win._run_guide_action("top")
				self.assertEqual(cmds.ls(sl=True, long=True), [root])
				win._run_guide_action("leaves")
				self.assertEqual(set(cmds.ls(sl=True, long=True)), set(self.guides[:3]))
			finally:
				win.close()
			app.processEvents()
			self.assertTrue(self.service.active)
			before = self.vertices()
			with patch.object(io, "update_cards_inplace", wraps=io.update_cards_inplace) as update:
				for _ in range(4):
					cmds.move(.25, 0, 0, root, relative=True)
				deadline = time.monotonic() + 3.
				while not update.called and time.monotonic() < deadline:
					app.processEvents()
					time.sleep(.004)
				self.assertEqual(update.call_count, 1)
				self.assertEqual(sorted(update.call_args.args[1]), [0, 1, 2])
			after = self.vertices()
			self.assertGreater(np.max(abs(before - after)), .95)
			np.testing.assert_array_equal(before[3*len(before)//5:], after[3*len(after)//5:])
			win = tool.ZionHairCardWindow()
			try:
				self.assertIs(win._live_sync, self.service)
				win.btn_live_sync.click()
				win._on_native_edit()
				self.assertFalse(win.btn_live_sync.isChecked())
				cmds.move(0, .8, 0, root, relative=True)
			finally:
				win.close()
			np.testing.assert_array_equal(after, self.vertices())
			win = tool.ZionHairCardWindow()
			try:
				self.assertFalse(win.btn_live_sync.isChecked())
				win.btn_live_sync.click()
				self.assertEqual(self.service.flush(), 3)
				self.assertFalse(np.allclose(after, self.vertices()))
				cmds.file(new=True, force=True)
				self.assertTrue(win.btn_live_sync.isChecked())
				self.assertFalse(self.service.active)
			finally:
				win.close()

	def test_locked_normals_match_rebuild_save_and_reopen(self):
		old = self.normals()
		cmds.move(.6, .9, .1, self.guides[2] + ".cv[3]", relative=True)
		self.assertEqual(self.service.flush(), 1)
		changed = self.normals()
		n = len(old) // 5
		# setNormals normalizes the entire float32 buffer, including untouched values.
		np.testing.assert_allclose(old[:2*n], changed[:2*n], atol=3e-7)
		np.testing.assert_allclose(old[3*n:], changed[3*n:], atol=3e-7)
		self.assertFalse(np.allclose(old, changed))
		v = self.vertices()
		with tempfile.TemporaryDirectory() as folder:
			cmds.file(rename=os.path.join(folder, "locks.ma"))
			path = cmds.file(save=True, force=True, type="mayaAscii")
			cmds.file(path, open=True, force=True)
			np.testing.assert_allclose(self.normals(), changed, atol=1e-5)
			self.mesh, _ = io.build_or_rebuild_layer(self.cfg, self.slots)
			np.testing.assert_allclose(self.vertices(), v, atol=1e-5)
			np.testing.assert_allclose(self.normals(), changed, atol=1e-5)

	def test_proxy_and_contact_update_match_full_rebuild(self):
		scalp = cmds.polySphere(radius=4, sx=64, sy=32, ch=False)[0]
		opts = dict(scalp_mesh=scalp, proxy_mesh=scalp, proxy_normal_blend=.64)
		self.cfg.root_contact = .65
		self.cfg.uv1_mode = "per_vertex"
		self.mesh, _ = io.build_or_rebuild_layer(self.cfg, self.slots, **opts)
		cmds.move(.3, -.4, .5, self.guides[3] + ".cv[2]", relative=True)
		self.assertEqual(self.service.flush(), 1)
		n = self.normals()
		v = self.vertices()
		uv = np.array(io._get_mesh_fn(self.mesh)[0].getUVs("rootUV"))
		self.mesh, _ = io.build_or_rebuild_layer(self.cfg, self.slots, **opts)
		np.testing.assert_allclose(self.vertices(), v, atol=1e-5)
		np.testing.assert_allclose(self.normals(), n, atol=1e-5)
		np.testing.assert_allclose(np.array(io._get_mesh_fn(self.mesh)[0].getUVs("rootUV")), uv, atol=1e-5)

	def test_pause_random_uv_and_reorder(self):
		v = self.vertices()
		self.service.set_enabled(False)
		self.service.set_enabled(True)
		self.assertEqual(self.service.flush(), 0)
		self.service.set_enabled(False)
		cmds.move(1, 0, 0, self.guides[0], relative=True)
		io.randomize_cards_uv_slots([self.mesh], self.slots, preserve_density=False, seed=22)
		self.assertEqual(self.service.flush(), 0)
		np.testing.assert_array_equal(self.vertices(), v)
		self.service.set_enabled(True)
		self.service.flush()
		v[:len(v)//5, 0] += 1.
		np.testing.assert_allclose(self.vertices(), v, atol=1e-5)
		cmds.reorder(self.guides[0], back=True)
		result, = io.resolve_selected_cards_and_curves([self.mesh + ".f[0]", self.guides[1] + ".cv[2]"])
		self.assertEqual(result["curves"], self.guides[:2])
		cmds.move(.3, 0, 0, self.guides[1], relative=True)
		self.assertEqual(io.update_cards_inplace(self.cfg.name, [1], self.cfg, self.slots), 1)
		v[len(v)//5:2*len(v)//5, 0] += .3
		np.testing.assert_allclose(self.vertices(), v, atol=1e-5)

	def test_scalp_cache_tracks_deformation_and_nonuniform_transforms(self):
		scalp = cmds.polySphere(radius=5, sx=64, sy=48, ch=False)[0]
		fn, _ = io._get_mesh_fn(scalp)
		first = io._surface_intersector(fn)
		self.assertIsNotNone(first)
		self.assertIs(io._surface_intersector(fn), first)
		p = om.MPoint(8, .2, .5)
		old = first.getClosestPoint(p).point.x
		cmds.move(1., 0, 0, scalp + ".vtx[*]", relative=True)
		second = io._surface_intersector(fn)
		self.assertIsNot(first, second)
		self.assertGreater(second.getClosestPoint(p).point.x - old, .9)
		strands = [core.StrandInput(points=np.array([[8, .2, .5], [9., .6, .1], [7.4, 1.8, .8]]))]
		fast = io.sample_scalp_for_strands(scalp, strands, uv1_mode="per_vertex", root_embed_cm=.1)
		with patch.object(io, "_surface_intersector", return_value=None):
			ref = io.sample_scalp_for_strands(scalp, strands, uv1_mode="per_vertex", root_embed_cm=.1)
		for a, b in zip(fast[1:], ref[1:]):
			np.testing.assert_allclose(a, b, atol=1e-4)
		cmds.setAttr(scalp + ".scaleX", 1.3)
		self.assertIsNone(io._surface_intersector(fn))
		cmds.file(new=True, force=True)
		self.assertFalse(io._SURFACE_TREES)

	def test_color_restore_and_random_rotation_keep_mesh(self):
		from Modeling import ZionHairCardEdit as edit
		cmds.setAttr(self.group + ".overrideEnabled", True)
		cmds.setAttr(self.group + ".overrideRGBColors", False)
		io.set_guide_color(self.cfg.name, [.2, .6, .9])
		np.testing.assert_allclose(cmds.getAttr(self.group + ".overrideColorRGB")[0], [.2, .6, .9], atol=1e-6)
		self.assertTrue(cmds.getAttr(self.group + ".overrideRGBColors"))
		io.set_guide_color(self.cfg.name, None)
		self.assertTrue(cmds.getAttr(self.group + ".overrideEnabled"))
		self.assertFalse(cmds.getAttr(self.group + ".overrideRGBColors"))
		before = edit._points(self.guides[0])
		mesh_id = cmds.ls(self.mesh, uuid=True)
		edit.edit_guides("random", self.slots, nodes=[self.guides[0]], rotation=(0., 0., 45.), arch=.2, seed=42)
		after = edit._points(self.guides[0])
		np.testing.assert_allclose(before[0], after[0])
		np.testing.assert_allclose(before[:, 2], after[:, 2])
		self.assertFalse(np.allclose(before, after))
		self.assertNotEqual(io.get_curve_card_override(self.guides[0])["arch_scale"], 1.)
		self.assertEqual(mesh_id, cmds.ls(self.mesh, uuid=True))
		self.assertEqual(self.service.flush(), 0)

	def test_startup_path_reuses_one_service_without_panel(self):
		import runpy
		import ZionInitMenu
		# Skip menu creation in standalone, exercise the same startup block as userSetup.mel.
		sync.uninstall()
		real_about = cmds.about
		def startup():
			batch_answers = iter([True, False])
			def about(**kwargs):
				return next(batch_answers, False) if kwargs.get("batch") else real_about(**kwargs)
			with patch.object(cmds, "about", about):
				runpy.run_path(ZionInitMenu.__file__, run_name="__main__")
		startup()
		self.assertIsNotNone(sync._service)
		instance = sync._service
		startup()
		self.assertIs(instance, sync._service)
		cmds.move(.3, 0, .1, self.guides[2], relative=True)
		self.assertEqual(instance.flush(), 1)

	def test_lod_export_refreshes_snapshot_without_replacing_original(self):
		win = tool.ZionHairCardWindow()
		try:
			win.cmb_export_mode.setCurrentIndex(win.cmb_export_mode.findData("both"))
			with patch.object(tool.QtWidgets.QMessageBox, "warning") as warning:
				win._on_generate_lods()
				warning.assert_not_called()
			hero = win._lod_meshes["LOD0"]["mesh"]
			original = self.vertices(hero)
			with win._export_lods() as snapshot:
				self.assertIs(snapshot, win._lod_meshes)
			cmds.move(2., 0, 0, self.guides, relative=True)
			with win._export_lods() as snapshot:
				tmp = snapshot["LOD0"]["mesh"]
				self.assertNotEqual(hero, tmp)
				np.testing.assert_allclose(self.vertices(tmp), original + [2, 0, 0], atol=1e-5)
			self.assertFalse(cmds.objExists(tmp))
			np.testing.assert_array_equal(self.vertices(hero), original)
		finally:
			win.close()


if __name__ == "__main__":
	os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
	from PySide6 import QtWidgets
	app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
	import maya.standalone
	maya.standalone.initialize(name="python")
	try:
		import maya.api.OpenMaya as om
		from maya import cmds
		from Modeling import ZionHairCardTool as tool, ZionHairCardMaya as io
		from Modeling import ZionHairCardCore as core, ZionHairCardSync as sync
		result = unittest.main(verbosity=2, exit=False)
	finally:
		maya.standalone.uninitialize()
	sys.exit(0 if result.result.wasSuccessful() else 1)
