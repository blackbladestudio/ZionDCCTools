# -*- coding: utf-8 -*-
"""Run with mayapy tests/ZionHairCardSyncTests.py. No panel or third-party plug-ins."""

import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts")))


class TestSceneSync(unittest.TestCase):
	def setUp(self):
		from maya import cmds
		from Modeling import ZionHairCardSync as sync, ZionHairCardCore as core, ZionHairCardMaya as scene
		self.cmds, self.sync, self.core, self.scene = cmds, sync, core, scene
		cmds.file(new=True, force=True)
		cmds.undoInfo(state=True)
		self.service = sync.install()
		self.addCleanup(sync.uninstall)
		self.slots = [core.UVSlot(u_max=.5), core.UVSlot(u_min=.5)]

	def build(self, name="Hair", count=3):
		cfg = self.core.CardLayerConfig(name=name, profile="flat", length_segments=4, root_embed_cm=0)
		strands = [self.core.StrandInput(points=np.array([
			[x, 8., 0.], [x, 6., .5], [x, 4., 1.], [x, 2., 1.],
		])) for x in range(count)]
		mesh, _ = self.scene.build_or_rebuild_layer(cfg, self.slots, strands)
		record = next(l for l in self.scene.list_scene_layers() if l["config"].name == name)
		group = self.scene._get_layer_curves_group(record["group"])
		return mesh, self.cmds.listRelatives(group, children=True, fullPath=True)

	def vertices(self, mesh):
		return np.array(self.cmds.xform(mesh + ".vtx[*]", q=True, ws=True, t=True)).reshape(-1, 3)

	def test_all_layers_coalesce_rename_and_acknowledge(self):
		s, cmds = self.service, self.cmds
		mesh, a = self.build()
		callbacks = list(s._layers["Hair"].callbacks)
		other, b = self.build("Other")
		self.assertIs(s, self.sync.install())
		s.refresh()
		self.assertEqual(s._layers["Hair"].callbacks, callbacks)
		self.assertEqual(s.start("Other"), 3)
		v1, v2 = self.vertices(mesh), self.vertices(other)
		with patch.object(self.scene, "update_cards_inplace", wraps=self.scene.update_cards_inplace) as update:
			for _ in range(10):
				cmds.move(.1, 0, 0, a[1] + ".cv[1]", relative=True)
			cmds.xform(b[2] + ".cv[1]", ws=True, t=(5, 2, 1))
			cmds.rename(b[2], "RenamedGuide")
			self.assertEqual(s.flush(), 2)
			self.assertEqual(update.call_count, 2)
			self.assertTrue(all(not c.kwargs["update_uv0"] for c in update.call_args_list))
			self.assertEqual(s.flush(), 0)
			self.assertFalse(np.allclose(v1, self.vertices(mesh)))
			self.assertFalse(np.allclose(v2, self.vertices(other)))
			np.testing.assert_array_equal(v1[:len(v1)//3], self.vertices(mesh)[:len(v1)//3])
			self.scene.set_curve_card_override(a[1], {"width_scale": 1.4})
			cmds.move(.5, 0., 0., a[2], relative=True)
			self.assertEqual(s.flush(), 2)
			self.assertEqual(
				[(c.args[1], c.kwargs["update_uv0"]) for c in update.call_args_list[-2:]],
				[([1], True), ([2], False)],
			)
			cmds.move(0, 0, .2, a[0], relative=True)
			cfg = s._layers["Hair"].record["config"]
			self.assertEqual(self.scene.update_cards_inplace("Hair", [0], cfg, self.slots), 1)
			self.assertEqual(s.flush(), 0)

	def test_three_level_shared_driver_save_reopen_and_cleanup(self):
		from Modeling import ZionHairCardEdit as edit
		s, cmds = self.service, self.cmds
		mesh, guides = self.build(count=5)
		child = edit.bind_guides(guides[:2])
		mid = edit.bind_guides([child, guides[2]])
		root = edit.bind_guides([mid, guides[3]])
		paths, watches = self.sync.guide_watch_targets(s._layers["Hair"].curves)
		self.assertEqual(paths, guides)
		self.assertEqual(len(watches), len(guides) + 3)
		self.assertEqual(next(ids for fn, ids in watches if fn.name() == root), {0, 1, 2, 3})
		s.flush()
		v = self.vertices(mesh)
		cmds.move(0, 0, 1, root, relative=True)
		with tempfile.TemporaryDirectory() as folder:
			cmds.file(rename=os.path.join(folder, "nested.ma"))
			path = cmds.file(save=True, type="mayaAscii", force=True)
			self.assertEqual(s.flush(), 0)
			after = self.vertices(mesh)
			self.assertFalse(np.allclose(v, after))
			np.testing.assert_array_equal(v[-len(v)//5:], after[-len(v)//5:])
			cmds.move(0, 0, 1, root, relative=True)
			cmds.file(new=True, force=True)
			self.assertFalse(s.active)
			self.assertEqual(s.flush(), 0)
			cmds.file(path, open=True, force=True)
			self.assertTrue(s.active)
			np.testing.assert_allclose(after, self.vertices(mesh), atol=1e-5)
			cmds.move(.5, 0, 0, root + ".cv[1]", relative=True)
			self.assertEqual(s.flush(), 4)
			self.assertFalse(np.allclose(after, self.vertices(mesh)))

	def test_pause_before_creation_reopen_resume(self):
		s, cmds = self.service, self.cmds
		opened = []
		s.scene_opened.connect(lambda: opened.append(s.enabled))
		s.set_enabled(False)
		self.assertTrue(self.sync.is_paused())
		mesh, guides = self.build()
		v = self.vertices(mesh)
		cmds.move(.5, 0, 0, guides[0], relative=True)
		self.assertEqual(s.flush(), 0)
		np.testing.assert_array_equal(v, self.vertices(mesh))
		with tempfile.TemporaryDirectory() as folder:
			cmds.file(rename=os.path.join(folder, "paused.ma"))
			path = cmds.file(save=True, type="mayaAscii", force=True)
			cmds.file(new=True, force=True)
			self.assertTrue(s.enabled)
			self.assertTrue(opened[-1])
			cmds.file(path, open=True, force=True)
			self.assertFalse(s.enabled)
			self.assertFalse(opened[-1])
			self.assertFalse(s.active)
			s.set_enabled(True)
			self.assertEqual(s.flush(), 1)
			self.assertFalse(np.allclose(v, self.vertices(mesh)))
			np.testing.assert_array_equal(v[len(v)//3:], self.vertices(mesh)[len(v)//3:])
			s.set_enabled(False)
			s.set_enabled(True)
			self.assertEqual(s.flush(), 0)

	def test_group_transform_and_mesh_deletion(self):
		s, cmds = self.service, self.cmds
		mesh, guides = self.build()
		group = s._layers["Hair"].curves
		for transform in ("translateY", "rotateX", "scaleZ"):
			cmds.setAttr(group + "." + transform, 1.5)
			self.assertEqual(s.flush(), len(guides))
		cmds.delete(mesh)
		s.flush()
		self.assertFalse(s.active)
		cmds.undo()
		self.assertEqual(s.start("Hair"), len(guides))
		s.set_enabled(False)
		cmds.move(.5, 0, 0, guides[0], relative=True)
		self.assertEqual(s.flush(), 0)
		s.set_enabled(True)
		self.assertEqual(s.flush(), 1)

	def test_reorder_pause_undo_and_preserved_mesh(self):
		s, cmds = self.service, self.cmds
		mesh, guides = self.build()
		enabled = []
		s.enabled_changed.connect(enabled.append)
		s.set_enabled(False)
		cmds.undo()
		self.sync.flush_pending()
		cmds.redo()
		self.sync.flush_pending()
		self.assertEqual(enabled, [False, True, False])
		cmds.reorder(guides[0], back=True)
		cmds.move(.5, 0., 0., guides[0], relative=True)
		s._before_save()
		cmds.undo()
		self.assertAlmostEqual(cmds.getAttr(guides[0] + ".translateX"), 0.)
		cmds.redo()
		s.set_enabled(True)
		self.assertEqual(s._layers["Hair"].guides, guides)
		self.assertEqual(self.sync.flush_pending(), 1)
		meta = self.scene._get_card_meta(mesh)
		meta["preserve_mesh"] = True
		self.scene._set_card_meta(mesh, meta)
		s.refresh()
		self.assertFalse(s.active)
		cmds.move(.5, 0., 0., guides[1], relative=True)
		self.assertEqual(self.sync.flush_pending(), 0)

	def test_undo_redo_and_restore_deleted_guide(self):
		s, cmds = self.service, self.cmds
		mesh, guides = self.build()
		# Use the same evaluator as the live updates to establish the initial sample.
		self.scene.update_cards_inplace("Hair", [0], s._layers["Hair"].record["config"], self.slots)
		initial = self.vertices(mesh)
		cmds.move(1., 0., 0., guides[0] + ".cv[1]", relative=True)
		self.assertEqual(s.flush(), 1)
		moved = self.vertices(mesh)
		self.assertFalse(np.allclose(initial, moved))
		cmds.undo()
		self.assertEqual(s.flush(), 1)
		np.testing.assert_allclose(initial, self.vertices(mesh), atol=1e-5)
		cmds.redo()
		self.assertEqual(s.flush(), 1)
		np.testing.assert_allclose(moved, self.vertices(mesh), atol=1e-5)
		cmds.delete(guides[1])
		self.assertEqual(s.start("Hair"), 0)
		cmds.undo()
		self.assertEqual(s.start("Hair"), 3)
		cmds.move(1., 0., 0., guides[1] + ".cv[1]", relative=True)
		self.assertEqual(s.flush(), 1)

	def test_large_fixed_mesh_write_does_not_collapse_to_tiny_batches(self):
		# A 42 ms full-array write cannot fit the default budget even for one card.
		_, guides = self.build(count=180)
		self.cmds.move(.1, 0, 0, guides, relative=True)
		layer = self.service._layers["Hair"]
		original = layer.batch_size

		def write(name, ids, *args, **kwargs):
			self.sync.record_mesh_write(name, .042)
			return len(ids)

		with patch.object(self.sync, "perf_counter", side_effect=[0., .050]), \
				patch.object(self.scene, "update_cards_inplace", side_effect=write):
			self.service._tick()
		self.assertGreater(layer.batch_size, original)
		self.assertLessEqual(layer.batch_size, 128)

	def test_timer_bounded_batches_and_stop(self):
		s, cmds = self.service, self.cmds
		mesh, guides = self.build(count=160)
		v = self.vertices(mesh)
		with patch.object(self.scene, "update_cards_inplace", wraps=self.scene.update_cards_inplace) as update:
			cmds.move(.5, 0, 0, guides, relative=True)
			deadline = time.monotonic() + 4
			while time.monotonic() < deadline and s._dirty:
				self.sync.QtCore.QCoreApplication.processEvents()
				time.sleep(.005)
			self.assertFalse(s._dirty)
			self.assertGreater(update.call_count, 1)
			counts = [len(c.args[1]) for c in update.call_args_list]
			self.assertEqual(sum(counts), len(guides))
			self.assertLessEqual(max(counts), 128)
		self.assertFalse(np.allclose(v, self.vertices(mesh)))
		self.sync.uninstall()
		cmds.move(0, 0, .5, guides, relative=True)
		self.assertFalse(s.active)
		self.assertFalse(s._callbacks)
		self.assertEqual(s.flush(), 0)


if __name__ == "__main__":
	import maya.standalone

	maya.standalone.initialize(name="python")
	try:
		result = unittest.main(verbosity=2, exit=False)
	finally:
		maya.standalone.uninitialize()
	sys.exit(0 if result.result.wasSuccessful() else 1)
