# -*- coding: utf-8 -*-
"""Run in Maya standalone with mayapy tests/ZionHairCardBundleTests.py."""
import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts")))


class TestBundles(unittest.TestCase):
	def setUp(self):
		import maya.cmds as cmds
		from Modeling import ZionHairCardCore as core, ZionHairCardEdit as edit, ZionHairCardMaya as scene
		self.cmds, self.edit, self.scene = cmds, edit, scene
		cmds.file(new=True, force=True)
		self.cfg = core.CardLayerConfig(name="Hair", root_embed_cm=0, profile="flat", length_segments=4)
		self.slots = [core.UVSlot()]
		self.source = [cmds.curve(d=3, p=[(x, y, .5) for y in (0., 1., 2., 3.)]) for x in range(6)]
		result, = scene.create_editable_layers(self.cfg, self.slots, "nurbsCurve", nodes=self.source)
		self.mesh = result["mesh"]
		self.guides = cmds.listRelatives(result["curves_group"], children=True, fullPath=True)
		self.points = self.positions()

	def positions(self):
		return np.array([self.edit._points(g) for g in self.guides])

	def test_three_levels_unpack_then_restore(self):
		cmds, edit, guides = self.cmds, self.edit, self.guides
		child1 = edit.bind_guides(guides[:2], count=4)
		child2 = edit.bind_guides(guides[2:4], count=5)
		mid = edit.bind_guides([child1, child2], count=6)
		self.assertEqual(edit.bundle_layer_name([mid + ".cv[1]", guides[4]]), "Hair")
		root = edit.bind_guides([mid, guides[4]], count=7)
		cmds.rotate(0., 90., 0., root, absolute=True)
		cmds.scale(2., 2., 2., root, absolute=True)
		expected = self.points.copy()
		expected[:5] = self.points[:5, :, [2, 1, 0]] * [2., 2., -2.]
		np.testing.assert_allclose(self.positions(), expected, atol=2e-5)
		with self.assertRaises(RuntimeError):
			edit.release_bundle(nodes=[mid])
		self.assertEqual(set(edit.release_bundle(nodes=[root])), set(guides[:5]))
		np.testing.assert_allclose(self.positions(), expected, atol=2e-5)
		self.assertEqual(edit._controller(child1), cmds.ls(mid, long=True)[0])
		edit.release_bundle(restore=True, nodes=[mid])
		expected[:4] = self.points[:4]
		np.testing.assert_allclose(self.positions(), expected, atol=2e-5)
		cmds.move(1, 0, 0, child1, relative=True)
		expected[:2] += [1., 0., 0.]
		np.testing.assert_allclose(self.positions(), expected, atol=2e-5)
		edit.release_bundle(restore=True, nodes=[child1, child2])
		self.assertFalse(cmds.ls("zionBundle_*"))

	def test_rename_reopen_bend_and_lock(self):
		cmds, edit, guides = self.cmds, self.edit, self.guides
		self.scene.set_curve_card_override(guides[0], {"lock_root": True})
		child = edit.bind_guides(guides[:2])
		root = edit.bind_guides([child, guides[2]])
		child = cmds.rename(child, "Inner")
		root = cmds.rename(root, "Outer")
		guides[1] = cmds.ls(cmds.rename(guides[1], "LockB"), long=True)[0]
		with tempfile.TemporaryDirectory() as folder:
			cmds.file(rename=os.path.join(folder, "nested.ma"))
			path = cmds.file(save=True, type="mayaAscii", force=True)
			cmds.file(new=True, force=True)
			cmds.file(path, open=True, force=True)
		self.assertEqual(edit.bundle_layer_name([root]), "Hair")
		cmds.move(1, 0, 0, root + ".cv[1]", relative=True)
		after = self.positions()
		for i in range(3):
			self.assertFalse(np.allclose(after[i], self.points[i]))
		np.testing.assert_allclose(after[0, 0], self.points[0, 0], atol=2e-5)
		edit.release_bundle(nodes=[root + ".cv[1]"])
		np.testing.assert_allclose(self.positions(), after, atol=2e-5)
		self.assertEqual(edit._controller(guides[0]), cmds.ls(child, long=True)[0])
		edit.release_bundle(restore=True, nodes=[guides[0]])
		np.testing.assert_allclose(self.positions()[:2], self.points[:2], atol=2e-5)

	def test_reject_overlap_cycle_cross_layer_and_preserve_foreign_nodes(self):
		cmds, edit, guides = self.cmds, self.edit, self.guides
		branch = edit.bind_guides(guides[:2])
		second, = self.scene.create_editable_layers(self.cfg, self.slots, "nurbsCurve", nodes=self.source)
		other = cmds.listRelatives(second["curves_group"], children=True, fullPath=True)[0]
		for invalid in ([branch, branch], [branch, branch, guides[4]], [branch, guides[0]], [guides[0], guides[3]], [branch, other]):
			with self.assertRaises(RuntimeError):
				edit.bind_guides(invalid)
		root = edit.bind_guides([branch, guides[2]])
		self.scene._ensure_message_attr(root, "zionBundleDriver")
		cmds.connectAttr(branch + ".message", root + ".zionBundleDriver")
		with self.assertRaises(RuntimeError):
			edit.bundle_layer_name([root])
		for mode in ("parent", "top", "children", "leaves"):
			with self.assertRaises(RuntimeError):
				edit.select_bundle(mode, [branch])
		cmds.disconnectAttr(branch + ".message", root + ".zionBundleDriver")
		external = cmds.createNode("network", name="OtherRig")
		cmds.connectAttr(external + ".message", root + ".zionBundleNodes[9999]")
		edit.release_bundle(nodes=[root])
		self.assertTrue(cmds.objExists(external))

	def test_navigation_mixed_cards_and_controllers(self):
		cmds, edit, guides = self.cmds, self.edit, self.guides
		first = edit.bind_guides(guides[:2])
		root = edit.bind_guides([first, guides[2]])
		first, root = cmds.ls([first, root], long=True)
		self.assertEqual(edit.select_bundle("parent", [guides[0], guides[1]]), [first])
		self.assertEqual(edit.select_bundle("parent"), [root])
		with self.assertRaises(RuntimeError):
			edit.select_bundle("parent")
		self.assertEqual(edit.select_bundle("top", [self.mesh + ".f[0]", first, root, guides[5]]), [root])
		self.assertEqual(set(edit.select_bundle("children")), {first, guides[2]})
		self.assertEqual(set(edit.select_bundle("leaves", [root, first, first, guides[1]])), set(guides[:3]))
		self.assertEqual(set(cmds.ls(selection=True, long=True)), set(guides[:3]))
		self.assertEqual(set(edit.select_bundle("leaves", [guides[0]])), set(guides[:2]))
		with self.assertRaises(RuntimeError):
			edit.select_bundle("top", [guides[5]])

	def test_external_parent_and_unit_change(self):
		cmds, edit, guides = self.cmds, self.edit, self.guides
		self.addCleanup(cmds.currentUnit, linear=cmds.currentUnit(query=True, linear=True))
		cmds.currentUnit(linear="m")
		child = edit.bind_guides(guides[:2])
		np.testing.assert_allclose(edit._points(child)[0], self.points[:2, 0].mean(axis=0) / 100, atol=1e-6)
		rig = cmds.group(empty=True, name="Artwork")
		cmds.rotate(25., 15., 45., rig)
		cmds.scale(1.1, 1.8, .7, rig)
		cmds.parent(child, rig)
		root = edit.bind_guides([child, guides[2]])
		cmds.currentUnit(linear="cm")
		cmds.rotate(25., 37., 46., root)
		cmds.scale(1., 1.1, .8, root)
		matrix = np.array(cmds.xform(root, q=True, ws=True, matrix=True)).reshape(4, 4)
		np.testing.assert_allclose(self.positions()[:3], self.points[:3] @ matrix[:3, :3], atol=2e-5)
		edit.release_bundle(restore=True, nodes=[root])
		edit.release_bundle(restore=True, nodes=[child])
		np.testing.assert_allclose(self.positions(), self.points, atol=2e-5)

	def test_stop_before_removing_damaged_connections(self):
		cmds, edit, guides = self.cmds, self.edit, self.guides
		root = edit.bind_guides(guides[:2])
		cmds.disconnectAttr(root + ".message", guides[1] + ".zionBundleDriver")
		with self.assertRaises(RuntimeError):
			edit.release_bundle(nodes=[root])
		cmds.move(1, 0, 0, root)
		np.testing.assert_allclose(self.positions()[:2], self.points[:2] + [1., 0., 0.], atol=2e-5)

	def test_sync_follows_nested_messages_after_release(self):
		cmds, edit, guides = self.cmds, self.edit, self.guides
		service = edit.sync.install()
		self.addCleanup(edit.sync.uninstall)
		def vertices():
			return np.asarray(cmds.xform(self.mesh + ".vtx[*]", q=True, ws=True, t=True)).reshape(6, -1, 3)
		before = vertices()
		child = edit.bind_guides(guides[:2])
		root = edit.bind_guides([child, guides[2]])
		service.flush()
		cmds.move(0, 0, 1, root, relative=True)
		self.assertEqual(service.flush(), 3)
		np.testing.assert_allclose(vertices()[:3], before[:3] + [0, 0, 1], atol=2e-5)
		edit.release_bundle(restore=True, nodes=[root])
		service.flush()
		np.testing.assert_allclose(vertices(), before, atol=2e-5)
		cmds.move(0, 0, 1, child, relative=True)
		self.assertEqual(service.flush(), 2)
		np.testing.assert_allclose(vertices()[:2], before[:2] + [0, 0, 1], atol=2e-5)
		np.testing.assert_allclose(vertices()[2:], before[2:], atol=2e-5)

	def test_face_input_and_release_undo_redo(self):
		cmds, edit, guides = self.cmds, self.edit, self.guides
		cmds.undoInfo(state=True)
		first = edit.bind_guides(guides[:2])
		root = edit.bind_guides([first, self.mesh + ".f[8]"])
		cmds.move(0, 0, 1, root, relative=True)
		after = self.positions()
		np.testing.assert_allclose(after[:3], self.points[:3] + [0, 0, 1], atol=2e-5)
		edit.release_bundle(restore=True, nodes=[root])
		np.testing.assert_allclose(self.positions(), self.points, atol=2e-5)
		cmds.undo()
		self.assertEqual(edit._controller(first), cmds.ls(root, long=True)[0])
		np.testing.assert_allclose(self.positions(), after, atol=2e-5)
		cmds.redo()
		np.testing.assert_allclose(self.positions(), self.points, atol=2e-5)


if __name__ == "__main__":
	import maya.standalone

	maya.standalone.initialize(name="python")
	try:
		result = unittest.main(verbosity=2, exit=False)
	finally:
		maya.standalone.uninitialize()
	sys.exit(0 if result.result.wasSuccessful() else 1)
