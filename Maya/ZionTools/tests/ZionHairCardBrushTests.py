# -*- coding: utf-8 -*-
"""Maya standalone brush queries and strokes with a deterministic viewport projection."""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path[:0] = [os.path.join(ROOT, folder) for folder in ("scripts", "plugins")]


class Screen:
	def __init__(self):
		self.pan = 0
		self.zoom = 1
		self.width = 4096
		self.projections = 0

	def portWidth(self):
		return self.width

	def portHeight(self):
		return 2048

	def modelViewMatrix(self):
		return [self.pan]

	def projectionMatrix(self):
		return [self.zoom]

	def worldToView(self, p):
		self.projections += 1
		x = round(100 * p.x * self.zoom + self.pan)
		return x, round(100 * p.y), 0 <= x < self.width and p.z >= 0


class TestBrush(unittest.TestCase):
	def setUp(self):
		import maya.cmds as cmds
		import ZionHairCardContexts as ctx
		from Modeling import ZionHairCardEdit as edit
		self.ctx, self.edit = ctx, edit
		self.cmds, self.scene = cmds, ctx.mayaio
		self.index, self.screen = ctx._brush_index, Screen()
		self.addCleanup(self.index.clear)
		cmds.file(new=True, force=True)
		cmds.undoInfo(state=True)
		cfg = ctx.core.CardLayerConfig(name="Hair", root_embed_cm=0, profile="flat", length_segments=4)
		slots = [ctx.core.UVSlot()]
		src = [cmds.curve(d=3, p=[(x, y, .5) for y in range(4)]) for x in range(64)]
		result, = self.scene.create_editable_layers(cfg, slots, "nurbsCurve", nodes=src)
		self.group = result["curves_group"]
		self.guides = cmds.listRelatives(self.group, children=True, fullPath=True)
		self.mesh = result["mesh"]
		ctx.configure_ctx_session(layer_name="Hair", uv_slots=slots, sculpt_mode="sculpt", radius_px=30,
								  lock_length=False, backstop=False, freeze_root_count=0, strength=1.)

	def query(self, x=100, y=100):
		return self.index.samples(self.screen, (x, y), 30)

	def test_hover_reads_only_local_overrides_and_reprojects_dirty_curves(self):
		with patch.object(self.scene, "get_curve_card_override", wraps=self.scene.get_curve_card_override) as read:
			for x in range(85, 116):
				self.assertEqual([s[0] for s in self.query(x)], [1])
			read.assert_called_once_with(self.guides[1])
			self.assertEqual(self.screen.projections, 4 * len(self.guides))
			self.cmds.move(.5, 0, 0, self.guides[1] + ".cv[1]", relative=True)
			self.assertFalse(self.query())
			self.assertEqual(self.query(150)[0][0], 1)
			self.assertEqual(self.screen.projections, 4 * (len(self.guides) + 1))
			self.assertEqual(read.call_count, 1)
			self.assertFalse(self.query(190, 129))  # Same grid cell, outside the brush circle.
			self.assertEqual(read.call_count, 1)

	def test_pan_zoom_resize_reuse_world_positions_and_skip_clipped(self):
		self.query()
		with patch.object(self.index, "_read_world", wraps=self.index._read_world) as read:
			self.screen.pan = 50
			self.assertFalse(self.query())
			self.assertEqual(self.query(150)[0][0], 1)
			self.screen.zoom = 2
			self.assertEqual(self.query(250)[0][0], 1)
			self.screen.width = 249
			self.assertFalse(self.query(250))
			read.assert_not_called()

	def test_visibility_lock_freeze_bind_rename_undo(self):
		cmds, g = self.cmds, self.guides[1]
		self.assertTrue(self.query())
		self.scene.set_curve_card_override(g, {"lock_root": True})
		self.assertEqual(self.query()[0][-1], 1)
		self.scene.set_curve_card_override(g, {"frozen": True})
		self.assertFalse(self.query())
		cmds.undo()
		self.assertTrue(self.query())
		cmds.redo()
		self.assertFalse(self.query())
		self.scene.set_curve_card_override(g, {})
		for node in (g, self.group, cmds.listRelatives(g, shapes=True, fullPath=True)[0]):
			cmds.setAttr(node + ".visibility", False)
			self.assertFalse(self.query())
			cmds.setAttr(node + ".visibility", True)
			self.assertTrue(self.query())
		ctrl = self.edit.bind_guides(self.guides[:2])
		self.assertFalse(self.query())
		self.edit.release_bundle(nodes=[ctrl])
		self.assertTrue(self.query())
		cmds.rename(g, "NewName")
		self.assertTrue(self.query()[0][1].endswith("|NewName"))
		self.index.clear()
		self.assertFalse(self.index.callbacks)

	def test_cut_between_cvs_once_and_undo(self):
		ctx = self.ctx
		ctx.configure_ctx_session(sculpt_mode="trim", freeze_tip_count=0, radius_px=15)
		stroke = ctx.ZionHCSculptContext()
		before = self.edit._points(self.guides[1])
		with patch.object(ctx, "_active_view", return_value=self.screen):
			stroke.doPress(SimpleNamespace(position=(100,150)))
			try:
				stroke.doDrag(SimpleNamespace(position=(100,75)))
			finally:
				stroke.doRelease(SimpleNamespace(position=(100,75)))
		after = self.edit._points(self.guides[1])
		np.testing.assert_allclose(after[0],before[0])
		self.assertAlmostEqual(after[-1,1],1.5)
		self.assertEqual(len(after),len(before))
		self.assertAlmostEqual(self.edit._points(self.guides[2])[-1,1],3.)
		self.cmds.undo()
		np.testing.assert_allclose(self.edit._points(self.guides[1]),before)

	def test_reorder_and_select_stroke(self):
		ctx = self.ctx
		self.query()
		self.cmds.reorder(self.guides[1], back=True)
		self.assertEqual(self.query()[0][:2], (1, self.guides[1]))
		ctx.configure_ctx_session(sculpt_mode="select")
		stroke = ctx.ZionHCSculptContext()
		self.cmds.select(clear=True)
		def event(x, ctrl=False):
			return SimpleNamespace(position=(x, 100), mouseButton=lambda: ctx.omui.MEvent.kLeftMouse,
								   isModifierControl=lambda: ctrl)
		with patch.object(ctx, "_active_view", return_value=self.screen):
			stroke.doPress(event(50))
			try:
				stroke.doDrag(event(100))
				stroke.doDrag(event(200))
				stroke.doDrag(event(100, ctrl=True))
			finally:
				stroke.doRelease(event(100))
		self.assertEqual(self.cmds.ls(selection=True, long=True), [self.guides[2]])
		self.cmds.undo()
		self.assertFalse(self.cmds.ls(selection=True))

	def test_stroke_updates_only_touched_cards_and_undoes_in_one_step(self):
		ctx = self.ctx
		service = self.edit.sync.install()
		self.addCleanup(self.edit.sync.uninstall)
		target = self.guides[1]
		before = self.edit._points(target)
		mesh = self.cmds.xform(self.mesh + ".vtx[*]", q=True, ws=True, t=True)
		stroke = ctx.ZionHCSculptContext()
		with patch.object(ctx, "_active_view", return_value=self.screen), patch.object(ctx, "_overlay_mod", return_value=None), \
				patch.object(ctx, "_world_delta_from_screen_drag", return_value=np.array([.1, 0, 0])), \
				patch.object(self.scene, "update_cards_inplace", wraps=self.scene.update_cards_inplace) as update:
			stroke.doPress(SimpleNamespace(position=(100, 100)))
			try:
				stroke.doDrag(SimpleNamespace(position=(110, 100)))
				stroke.doDrag(SimpleNamespace(position=(120, 100)))
			finally:
				stroke.doRelease(SimpleNamespace(position=(120, 100)))
			self.assertEqual([call.args[1] for call in update.call_args_list], [[1], [1]])
		self.assertGreater(self.edit._points(target)[1, 0], before[1, 0] + .125)
		self.assertFalse(np.allclose(mesh, self.cmds.xform(self.mesh + ".vtx[*]", q=True, ws=True, t=True)))
		self.assertEqual(service.flush(), 0)  # Direct updates already acknowledged.
		self.cmds.undo()
		self.assertEqual(service.flush(), 1)
		np.testing.assert_allclose(self.cmds.xform(self.mesh + ".vtx[*]", q=True, ws=True, t=True), mesh, atol=2e-5)
		np.testing.assert_allclose(self.edit._points(target), before)
		np.testing.assert_allclose(self.query()[0][2], before)


if __name__ == "__main__":
	import maya.standalone

	maya.standalone.initialize(name="python")
	try:
		result = unittest.main(verbosity=2, exit=False)
	finally:
		maya.standalone.uninitialize()
	sys.exit(0 if result.result.wasSuccessful() else 1)
