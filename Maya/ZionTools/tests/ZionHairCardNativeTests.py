# -*- coding: utf-8 -*-
"""mayapy tests/ZionHairCardNativeTests.py — native operations, no reference plug-ins."""
import os
import sys
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts")))
from Modeling import ZionHairCardCore as core


class TestNativeSweep(unittest.TestCase):
	def setUp(self):
		self.st = core.StrandInput(points=np.array([[0., 0., 0.], [0., 2., 0.], [0., 4., 0.]]))
		self.slots = [core.UVSlot(u_max=.5), core.UVSlot(u_min=.5, rotation=90, udim=1012)]

	def build(self, cfg):
		return core.build_cards_mesh_data([self.st], cfg, self.slots)

	def test_ramp_modes_and_round_trip(self):
		pts = [[0., 0., "smooth"], [.25, .4, "step"], [.5, .55, "spline"], [.75, .85], [1., 1.]]
		curve = core.evaluate_ramp(pts, np.linspace(0., 1., 101))
		self.assertTrue(np.all(np.diff(curve) >= 0.))
		self.assertAlmostEqual(curve[10], .1408)
		self.assertEqual(curve[49], .4)
		self.assertEqual(curve[50], .55)
		self.assertNotAlmostEqual(curve[60], .67)
		cfg = core.CardLayerConfig(twist_ramp=pts, arch_ramp=pts, width_subdivisions=3, root_twist_deg=23.,
			taper=.4, tube_scale_x=1.2, tube_scale_z=.7, cross_tube=True, cross_tube_size=.4,
			braid_mode="rope", braid_scale=1.2, braid_reverse=True)
		self.assertEqual(core.CardLayerConfig.from_dict(cfg.to_dict()).to_dict(), cfg.to_dict())
		legacy = core.CardLayerConfig.from_dict({"profile":"v_arc","length_segments":4})
		self.assertEqual(self.build(legacy).stats["vertices"], 15)

	def test_cross_tube_uses_independent_shell_and_taper(self):
		cfg = core.CardLayerConfig(profile="cross", cross_tube=True, length_segments=4, width_subdivisions=2,
			taper=.5, width_ramp=[[0.,1.],[1.,1.]], tube_sides=6, tube_scale_x=2., tube_scale_z=.75,
			width_random=0., shell_slots=[0,0,1], twist_random_deg=0.)
		mesh = self.build(cfg)
		self.assertEqual(mesh.stats["vertices"], (3+3+7)*5)
		self.assertEqual(mesh.stats["faces"], (2+2+6)*4)
		ring = mesh.vertices[30:].reshape(5,7,3)
		self.assertAlmostEqual(np.linalg.norm(ring[0,0]-ring[0,3]), cfg.width_cm)
		self.assertAlmostEqual(np.linalg.norm(ring[-1,0]-ring[-1,3]), .5*cfg.width_cm)
		np.testing.assert_allclose(np.linalg.norm(mesh.normals,axis=1),1.)
		self.assertTrue(np.all(mesh.uv0[30:,0] >= 1.5))
		self.assertTrue(np.all(mesh.uv0[:30,0] <= .5))
		lod, = core.generate_lod_layer_configs([cfg], {"profile":"flat"})
		self.assertEqual(self.build(lod).stats["vertices"],10)

	def test_rope_reverse_and_local_rebuild(self):
		cfg = core.CardLayerConfig(profile="braid", braid_mode="rope", braid_strands=8, braid_turns=4.,
			tube_sides=5, braid_scale=.8, width_random=0., twist_random_deg=0.)
		mesh = self.build(cfg)
		self.assertEqual(mesh.stats["vertices"], 8*6*33)
		cfg.braid_reverse = True
		reverse = self.build(cfg)
		self.assertFalse(np.allclose(mesh.vertices, reverse.vertices))
		np.testing.assert_allclose(mesh.vertices[:6], reverse.vertices[:6])
		self.assertTrue(np.isfinite(reverse.normals).all())
		local = core.build_single_card_geometry(self.st, 0, cfg, self.slots, fixed_length_segments=32)
		np.testing.assert_allclose(local["vertices"], reverse.vertices)

	def test_custom_end_blend_and_uv(self):
		cfg = core.CardLayerConfig(profile="custom", length_segments=4, width_subdivisions=2,
			custom_profile_elements=[[[-.5,0.,0.],[0.,.2,.4],[.5,0.,1.]]],
			width_random=0., twist_random_deg=0., width_ramp=[[0.,1.],[1.,1.]])
		base = self.build(cfg)
		cfg.custom_end_elements = [[[-.25,0.,0.],[.25,0.,1.]]]
		cfg.profile_blend = [[0.,0.,"step"],[.75,1.],[1.,1.]]
		mixed = self.build(core.CardLayerConfig.from_dict(cfg.to_dict()))
		np.testing.assert_allclose(base.vertices[:15], mixed.vertices[:15])
		np.testing.assert_allclose(base.uv0, mixed.uv0)
		self.assertAlmostEqual(np.linalg.norm(mixed.vertices[-5]-mixed.vertices[-1]), cfg.width_cm*.5)
		local = core.build_single_card_geometry(self.st,0,cfg,self.slots,fixed_length_segments=4)
		np.testing.assert_allclose(local["vertices"], mixed.vertices)
		cfg.custom_end_elements *= 2
		with self.assertRaises(ValueError):
			self.build(cfg)

	def test_shell_seams_uv_and_topology(self):
		from collections import Counter
		for profile in ("tube","cross","braid"):
			for caps in ("root","tip","both"):
				with self.subTest(profile=profile,caps=caps):
					cfg = core.CardLayerConfig(profile=profile, tube_caps=caps, tube_sides=5,
						cross_tube=True, braid_mode="rope", thickness_cm=.05, wall_segments=3,
						wall_uv=True, wall_hard=True, width_subdivisions=2)
					mesh = core.build_cards_mesh_data([self.st]*3,core.CardLayerConfig.from_dict(cfg.to_dict()),
						self.slots, fixed_length_segments=[3,6,3])
					self.assertEqual(mesh.stats["triangles"],int(sum(mesh.poly_counts-2)))
					self.assertEqual(len(mesh.poly_connects),len(mesh.uv0_connects))
					self.assertEqual(set(mesh.poly_connects),set(range(len(mesh.vertices))))
					self.assertEqual(set(mesh.uv0_connects),set(range(len(mesh.uv0))))
					edges = Counter()
					for face in np.split(mesh.poly_connects, np.cumsum(mesh.poly_counts)[:-1]):
						edges.update(zip(face,np.roll(face,-1)))
					self.assertTrue(all(v == 1 for v in edges.values()))
					open_count = sum((b,a) not in edges for a,b in edges)
					self.assertEqual(open_count,0 if caps=="both" else 15*(3 if profile=="braid" else 1))
					for i,(a,b) in enumerate(mesh.card_uv_ranges):
						local = core.build_single_card_geometry(self.st,i,cfg,self.slots,fixed_length_segments=[3,6,3][i])
						np.testing.assert_allclose(local["uv0"],mesh.uv0[a:b])

	def test_contact_limit(self):
		cfg = core.CardLayerConfig(profile="flat",root_contact=1.,contact_limit=.25,root_embed_cm=0.)
		orig = self.build(cfg).vertices
		mesh = core.build_cards_mesh_data([self.st],cfg,self.slots,project_root=lambda p,d: np.zeros(3))
		self.assertAlmostEqual(np.linalg.norm(mesh.vertices[0]-mesh.vertices[1]), .75*np.linalg.norm(orig[0]-orig[1]))

	def test_root_twist_and_arch_curve(self):
		cfg = core.CardLayerConfig(twist_random_deg=0.,width_random=0.,length_segments=6,
			arch_ramp=[[0.,0.],[1.,1.]])
		mesh = self.build(cfg)
		np.testing.assert_allclose(mesh.vertices[1],(mesh.vertices[0]+mesh.vertices[2])*.5)
		cfg.root_twist_deg = 90.
		twisted = self.build(cfg)
		np.testing.assert_allclose(mesh.vertices[-3:],twisted.vertices[-3:])
		self.assertFalse(np.allclose(mesh.vertices[0],twisted.vertices[0]))


class TestNativeScene(unittest.TestCase):
	def setUp(self):
		cmds.file(new=True, force=True)
		cmds.undoInfo(state=True)
		self.service = sync.install()
		self.addCleanup(sync.uninstall)
		self.cfg = core.CardLayerConfig(name="LayerA",length_segments=5,root_embed_cm=0.)
		self.dest = core.CardLayerConfig(name="LayerB",profile="cross",cross_tube=True,root_embed_cm=0.)
		self.slots = [core.UVSlot(u_max=.5),core.UVSlot(u_min=.5,rotation=90,udim=1012)]
		points = np.array([[0.,1.,0.],[0.,2.,1.],[.4,3.,1.5],[.8,4.,2.]])
		self.mesh,_ = io.build_or_rebuild_layer(self.cfg,self.slots,[core.StrandInput(points=points+[i*2.,0.,0.]) for i in range(3)])
		self.group = io._get_layer_curves_group(io.list_scene_layers()[0]["group"])
		self.guides = io.ordered_layer_guides(self.group,self.mesh)

	def vertices(self, mesh):
		return np.asarray(cmds.xform(mesh+".vtx[*]",q=True,ws=True,t=True)).reshape(-1,3)

	def counts(self):
		return {l["config"].name:l["stats"]["cards"] for l in io.list_scene_layers()}

	def test_face_roundtrip_and_scale(self):
		guide = self.guides[1]
		edit.select_card_parts("faces", [guide+".cv[0]"])
		self.assertEqual(io.resolve_selected_cards_and_curves()[0]["card_indices"],[1])
		self.assertEqual(len(cmds.ls(sl=True,fl=True)),10)
		before = edit._points(guide)
		edit.scale_guides(self.slots,1.5)
		np.testing.assert_allclose(edit._points(guide),before[0]+1.5*(before-before[0]))
		self.assertEqual(io.get_curve_card_override(guide)["width_scale"],1.5)
		edit.scale_guides(self.slots,1./1.5)
		np.testing.assert_allclose(edit._points(guide),before)
		edit.scale_guides(self.slots,2.,"custom",[1.,1.,1.])
		np.testing.assert_allclose(edit._points(guide),2.*before-1.)

	def test_scale_bounds_respects_freeze_and_root_lock(self):
		first,second,third = self.guides
		io.set_curve_card_override(first,{"lock_root":True})
		io.set_curve_card_override(third,{"frozen":True})
		a,b,c = map(edit._points,self.guides)
		ab = np.concatenate((a,b))
		center = (ab.min(0)+ab.max(0))*.5
		self.assertEqual(edit.scale_guides(self.slots,2.,"bounds",nodes=self.guides),2)
		np.testing.assert_allclose(edit._points(first),a[0]+2.*(a-a[0]))
		np.testing.assert_allclose(edit._points(second),center+2.*(b-center))
		np.testing.assert_allclose(edit._points(third),c)

	def test_mirror_preserves_cv_and_overrides(self):
		guide = self.guides[1]
		io.set_curve_card_override(guide,{"width_scale":1.4,"twist_offset_deg":9.,"flip_u":True})
		for i,axis in enumerate("XYZ"):
			baseline = edit._points(guide)
			copy, = io.mirror_selected_curves_in_layer(self.slots,nodes=[guide],axis=axis,plane=2.)
			baseline[:,i] = 4.-baseline[:,i]
			np.testing.assert_allclose(edit._points(copy),baseline)
			ov = io.get_curve_card_override(copy)
			self.assertEqual((ov["width_scale"],ov["twist_offset_deg"],ov["flip_u"],ov["random_index"]),(1.4,-9.,False,1))

	def test_transfer_copy_move_append_and_undo(self):
		src = self.guides[1]
		snapshot = self.vertices(self.mesh).reshape(3,-1,3)
		uid = cmds.ls(src,uuid=True)[0]
		copy, = edit.transfer_cards(self.dest,self.slots,nodes=[src])
		self.assertNotEqual(cmds.ls(copy,uuid=True)[0],uid)
		self.assertEqual(self.counts(),{"LayerA":3,"LayerB":1})
		move, = edit.transfer_cards(self.dest,self.slots,True,nodes=[src])
		self.assertEqual(cmds.ls(move,uuid=True)[0],uid)
		self.assertEqual(self.counts(),{"LayerA":2,"LayerB":2})
		np.testing.assert_allclose(self.vertices(self.mesh).reshape(2,-1,3),snapshot[[0,2]],atol=1.e-6)
		cmds.undo()
		self.assertEqual(self.counts(),{"LayerA":3,"LayerB":1})
		self.assertTrue(cmds.objExists(src))
		np.testing.assert_allclose(self.vertices(self.mesh).reshape(3,-1,3),snapshot)

	def test_closed_shell_maya(self):
		cfg = self.dest
		cfg.tube_caps = "both"
		cfg.tube_sides = 7
		cfg.thickness_cm = .05
		cfg.wall_segments = 3
		cfg.wall_uv = cfg.wall_hard = True
		copies = edit.transfer_cards(cfg,self.slots,nodes=self.guides)
		mesh = io._lookup_card_layer(cfg.name,io.ROOT_GROUP_NAME)["mesh"]
		fn, dag = io._get_mesh_fn(mesh)
		edges = io.om2.MItMeshEdge(dag)
		while not edges.isDone():
			self.assertFalse(edges.onBoundary())
			edges.next()
		meta = io._get_card_meta(mesh)
		self.assertEqual(fn.numUVs("map1"),meta["card_uv_ranges"][-1][1])
		self.assertEqual(fn.numUVs("rootUV"),fn.numVertices)
		self.assertEqual(cmds.polyEvaluate(mesh,triangle=True),meta["stats"]["triangles"])
		io.refresh_vertex_colors(mesh,cfg)
		self.assertEqual(len(io.select_card_roots_or_tips([mesh],"roots")),3*(2*2*4+7))
		ov = io.get_curve_card_override(copies[1])
		ov.update(uv_slot_index=1,flip_u=True)
		io.set_curve_card_override(copies[1],ov)
		cmds.move(1.,0.,0.,copies[1]+".cv[2]",relative=True)
		self.assertEqual(io.update_cards_inplace(cfg.name,[1],cfg,self.slots),1)
		uv = np.asarray(fn.getUVs("map1"))
		a,b = meta["card_uv_ranges"][1]
		self.assertTrue(np.all(uv[0,a:b] >= 1.5))
		face = meta["card_face_ranges"][1][1]-1
		n = fn.getPolygonNormal(face)
		self.assertGreater(n*fn.getFaceVertexNormal(face,fn.getPolygonVertices(face)[0]),.999)
		before = self.vertices(mesh)
		io.build_or_rebuild_layer(cfg,self.slots)
		np.testing.assert_allclose(before,self.vertices(mesh),atol=1.e-5)
		np.testing.assert_allclose(uv,np.asarray(io._get_mesh_fn(mesh)[0].getUVs("map1")),atol=1.e-6)
		io.apply_proxy_normal_transfer([mesh],blend_weight=.5)
		fn = io._get_mesh_fn(mesh)[0]
		self.assertGreater(n*fn.getFaceVertexNormal(face,fn.getPolygonVertices(face)[0]),.999)
		lod = io.generate_lod_meshes(lod_presets={"LOD0":{"length_segments":5}},uv_slots=self.slots)["LOD0"]
		fn = io._get_mesh_fn(lod["mesh"])[0]
		last = fn.numPolygons-1
		self.assertGreater(fn.getPolygonNormal(last)*fn.getFaceVertexNormal(last,fn.getPolygonVertices(last)[0]),.999)

	def test_offline_guide_navigation_and_images(self):
		w = tool.ZionHairCardWindow()
		self.addCleanup(w.close)
		w.resize(980, 850)
		w.show()
		w.btn_guide.click()
		app.processEvents()
		d = w._guide
		self.assertTrue(d.isVisible())
		self.assertEqual(len(d.chapters), 12)
		self.assertIn("第一次", d.reader.toPlainText())
		pictures = set()
		for key, (title, _) in d.chapters.items():
			d.open_chapter(key)
			doc = d.reader.document()
			self.assertIn(title, d.reader.toPlainText())
			block = doc.begin()
			while block.isValid():
				it = block.begin()
				while not it.atEnd():
					fmt = it.fragment().charFormat()
					if fmt.isImageFormat():
						image = fmt.toImageFormat()
						url = doc.baseUrl().resolved(tool.QtCore.QUrl(image.name()))
						self.assertEqual(image.anchorHref(), url.toString())
						self.assertTrue(tool.QtGui.QImageReader(url.toLocalFile()).canRead())
						self.assertGreater(image.width(), 0)
						self.assertLessEqual(image.width(), d.reader.viewport().width())
						pictures.add(image.name())
					it += 1
				block = block.next()
		self.assertEqual(len(pictures), 16)
		d.search.setText("落笔剪发")
		self.assertTrue(d.toc.currentItem().text().startswith("04"))
		self.assertEqual(d.reader.textCursor().selectedText(), "落笔剪发")
		d.search.setText("ZZZunknown")
		self.assertEqual(d.toc.count(), 0)
		w.tabs.setCurrentIndex(2)
		w.help_shortcut.activated.emit()
		self.assertIs(w._guide, d)
		self.assertEqual(d.search.text(), "")
		self.assertTrue(d.toc.currentItem().text().startswith("09"))

	def test_template_gallery_and_order(self):
		w = tool.ZionHairCardWindow()
		self.addCleanup(w.close)
		for key, profile in (("卷发","braid"),("轮廓","cross"),("底层","v_arc")):
			w.cmb_templates.setEditText(key)
			w.cmb_profile.setCurrentIndex(w.cmb_profile.findData(profile))
			w._shape_template(True)
		def choose(dlg):
			self.assertFalse(dlg.items.item(0).icon().isNull())
			dlg.items.setCurrentRow(1)
			dlg.shift(-1)
			dlg.choose()
			return dlg.result()
		with patch.object(tool.library.TemplateDialog,"exec",choose):
			w._template_library()
		self.assertEqual(w._current_layer().profile,"cross")
		self.assertEqual(list(io._get_json_attr(io.ROOT_GROUP_NAME,"zionShapeTemplates")),["轮廓","卷发","底层"])

	def test_udim_tiles_and_angle(self):
		import tempfile
		w = tool.ZionHairCardWindow()
		self.addCleanup(w.close)
		w.uv_slots = [core.UVSlot(udim=1001),core.UVSlot(udim=1012)]
		w._refresh_uv_table_and_canvas(reset_merge=True)
		canvas = w.uv_canvas
		self.assertEqual(canvas._slot_at_uv(.25,.25),0)
		with tempfile.TemporaryDirectory() as folder:
			for tile,color in ((1001,"red"),(1012,"green")):
				img = tool.QtGui.QImage(48,48,tool.QtGui.QImage.Format_RGBA8888)
				img.fill(tool.QtGui.QColor(color))
				img.save(os.path.join(folder,"hair.%d.png"%tile))
			canvas.load_texture(os.path.join(folder,"hair.1001.png"))
			w.tbl_uv_slots.setCurrentCell(1,8)
			w.tbl_uv_slots.item(1,8).setText("-28.5")
			self.assertEqual(canvas.active_tile(),1012)
			self.assertEqual(canvas._slot_at_uv(.25,.25),1)
			self.assertEqual(canvas._edit_box("draw",2,(.2,.3),(.4,.5)).udim,1012)
			self.assertTrue(canvas._shown_texture.endswith("1012.png"))
			dialog = tool.TileOverview(canvas)
			self.assertLess(dialog.rects[1001].left(),dialog.rects[1012].left())
			self.assertGreater(dialog.rects[1001].top(),dialog.rects[1012].top())
			dialog.grab()
			self.assertEqual(len(dialog.cache),2)
			s = core.UVSlot.from_dict(w.uv_slots[1].to_dict())
			self.assertEqual(s.rotation,331.5)
			self.assertTrue(np.allclose(s.map_uv(.5,.5),(1.5,1.5)))
			data = core.build_cards_mesh_data([core.StrandInput(points=np.array([[0.,0.,0.],[0.,2.,0.]]))],
				core.CardLayerConfig(profile="tube",tube_caps="both"),[s])
			self.assertTrue(np.all(data.uv0>=1.) and np.all(data.uv0<=2.))
			w._on_quick_split_uv(4)
			self.assertEqual([sl.udim for sl in w.uv_slots],[1001,1012,1012,1012,1012])

	def test_collection_tree_and_reparent(self):
		model = tool.library.Collections()
		a = model.add("头发")
		b = model.add("眉毛")
		c = model.add("刘海",a)
		d = model.add("碎发",c)
		model.assign(["a"],d)
		model.assign(["b"],c)
		self.assertEqual(model.path(d),"头发 / 刘海 / 碎发")
		self.assertEqual(model.filter(["a","b","c"],a),["a","b"])
		with self.assertRaises(ValueError):
			model.change(a,"循环",d)
		model.reorder(b,-1)
		self.assertEqual(list(model.tree()),[b,a,c,d])
		model.change(c,"发束",b)
		model.remove(c)
		self.assertEqual(model.path(d),"眉毛 / 碎发")
		self.assertEqual(model.members["b"],b)
		self.assertEqual(model.filter(["a","b","c"],""),["c"])

	def test_collection_filter_save_and_reopen(self):
		import tempfile
		edit.transfer_cards(self.dest,self.slots,nodes=self.guides[:1])
		w = tool.ZionHairCardWindow()
		self.addCleanup(w.close)
		dlg = tool.library.CollectionDialog({},["LayerA","LayerB"],"LayerA","*",w)
		model = dlg.model
		a = model.add("长发")
		b = model.add("前额",a)
		dlg.refresh(b,["LayerA"])
		dlg.run("assign")
		self.assertEqual(model.members,{"LayerA":b})
		w._save_collections(model)
		w._refresh_collections(a)
		cmds.undo()
		app.processEvents()
		self.assertEqual(w.cmb_sets.findData(a),-1)
		cmds.redo()
		app.processEvents()
		w.cmb_sets.setCurrentIndex(w.cmb_sets.findData(a))
		self.assertFalse(w.lst_layers.isRowHidden(0))
		self.assertTrue(w.lst_layers.isRowHidden(1))
		w._collection_action("solo")
		self.assertFalse(cmds.getAttr(io.list_scene_layers()[1]["group"]+".visibility"))
		cmds.undo()
		self.assertTrue(cmds.getAttr(io.list_scene_layers()[1]["group"]+".visibility"))
		w._collection_action("select")
		self.assertEqual(set(cmds.ls(sl=True,long=True)),set(self.guides))
		with tempfile.TemporaryDirectory() as folder:
			path = os.path.join(folder,"sets.ma")
			cmds.file(rename=path)
			cmds.file(save=True,type="mayaAscii",force=True)
			cmds.file(new=True,force=True)
			self.assertFalse(w._collections().groups)
			cmds.file(path,open=True,force=True)
			self.assertEqual(w._collections().data(),model.data())
			self.assertTrue(cmds.objExists(self.guides[0]))
			cmds.file(new=True,force=True)

	def test_random_preview_matches_commit_without_mutation(self):
		w = tool.ZionHairCardWindow()
		self.addCleanup(w.close)
		w.sp_edit_rotation[1].setValue(45)
		w.sp_edit_arch.setValue(15)
		options = w._random_options(.65)
		guides = self.guides[:2]
		batches = edit._guides(guides)
		before = self.vertices(self.mesh)
		points = edit._points(guides[0])
		ov = io.get_curve_card_override(guides[0])
		undo = cmds.undoInfo(q=True,undoName=True)
		edit.preview_random(batches,self.slots,**options)
		preview = self.vertices(self.mesh)
		self.assertFalse(np.allclose(before,preview))
		np.testing.assert_allclose(points,edit._points(guides[0]))
		self.assertEqual(ov,io.get_curve_card_override(guides[0]))
		self.assertEqual(undo,cmds.undoInfo(q=True,undoName=True))
		edit.preview_random(batches,self.slots,restore=True,**options)
		np.testing.assert_allclose(before,self.vertices(self.mesh),atol=1.e-6)
		edit.edit_guides("random",self.slots,nodes=guides,**options)
		np.testing.assert_allclose(preview,self.vertices(self.mesh),atol=1.e-6)

	def test_bundle_fill_with_colliders(self):
		w = tool.ZionHairCardWindow()
		self.addCleanup(w.close)
		ctrl = edit.bind_guides(self.guides[:2])
		spheres = [cmds.polySphere(radius=.25)[0] for _ in range(2)]
		cmds.move(1.,2.,1.,spheres[0])
		cmds.move(2.,3.,1.,spheres[1])
		cmds.select(spheres,replace=True)
		w._pick_colliders()
		self.assertEqual(len(w._colliders),2)
		cmds.select([ctrl,self.guides[-1]],replace=True)
		batch = edit.selected_fill_drivers()
		self.assertEqual(len(batch["curves"]),2)
		w.sp_fill_count.setValue(1)
		with patch.object(io,"_apply_scalp_collision_to_points",wraps=io._apply_scalp_collision_to_points) as project:
			w._on_open_fill_popup()
			self.assertGreaterEqual(project.call_count,2)
		self.assertEqual(self.counts(),{"LayerA":4})
		w._close_fill_popup()
		self.assertEqual(self.counts(),{"LayerA":3})
		self.assertTrue(edit._controller(self.guides[0]))

	def test_radial_commands(self):
		from PySide6 import QtGui, QtCore
		def click(x,y):
			pos = QtCore.QPointF(x,y)
			for kind in (QtCore.QEvent.MouseButtonPress,QtCore.QEvent.MouseButtonRelease):
				app.sendEvent(menu,QtGui.QMouseEvent(kind,pos,pos,QtCore.Qt.LeftButton,QtCore.Qt.LeftButton,QtCore.Qt.NoModifier))
		w = tool.ZionHairCardWindow()
		self.addCleanup(w.close)
		w.btn_radial.click()
		menu = w._radial
		self.assertTrue(menu.isVisible())
		self.assertEqual(menu._hit(QtCore.QPoint(182,62)),0)
		self.assertEqual(menu._hit(QtCore.QPoint(302,182)),2)
		self.assertEqual(menu._hit(QtCore.QPoint(182,182)),-1)
		for _, actions in tool._RADIAL_PAGES:
			self.assertTrue(all(label in tool._HOTKEYS for desc,label in actions))
		cmds.select(self.guides[0],replace=True)
		click(182,182)
		self.assertEqual(menu.page,1)
		click(302,182)
		self.assertFalse(menu.isVisible())
		self.assertIn(".f[",cmds.ls(sl=True)[0])
		w._dispatch_command("Radial")
		app.sendEvent(menu,QtGui.QKeyEvent(QtCore.QEvent.KeyPress,QtCore.Qt.Key_Escape,QtCore.Qt.NoModifier))
		self.assertFalse(menu.isVisible())

	def test_panel_copy_to_new_layer(self):
		w = tool.ZionHairCardWindow()
		self.addCleanup(w.close)
		cmds.select(self.guides[0], replace=True)
		w._on_add_layer()
		dest = w._current_layer().name
		w.cmb_profile.setCurrentIndex(w.cmb_profile.findData("custom"))
		with patch.object(tool.CustomProfileDialog, "exec", return_value=tool.QtWidgets.QDialog.Accepted):
			w.btn_edit_end_profile.click()
		self.assertFalse(w.profile_edit.isHidden())
		w.ramp_profile.set_points([[0.,0.,"smooth"],[1.,1.]])
		w._run_guide_action("copy_into")
		self.assertEqual(self.counts(), {"LayerA":3,dest:1}, w.lbl_status.text())
		cfg = next(l["config"] for l in io.list_scene_layers() if l["config"].name == dest)
		self.assertEqual(cfg.profile_blend[0][2], "smooth")
		self.assertEqual(cfg.custom_end_elements, cfg.custom_profile_elements)
		w.btn_clear_end_profile.click()
		self.assertTrue(w.profile_edit.isHidden())

	def test_transfer_guards_child_objects(self):
		extra = cmds.group(empty=True, name="keepThis", parent=self.mesh)
		with self.assertRaises(RuntimeError):
			edit.transfer_cards(self.dest, self.slots, True, nodes=self.guides)
		self.assertTrue(cmds.objExists(extra))
		self.assertEqual(self.counts(), {"LayerA":3})

	def test_layer_shortcuts(self):
		w = tool.ZionHairCardWindow()
		self.addCleanup(w.close)
		qt = tool.QtCore.Qt
		cmds.select(self.mesh, replace=True)
		w._layer_shortcut(self.cfg.name, qt.ShiftModifier)
		self.assertEqual(len(cmds.ls(sl=True)), 4)
		w._layer_shortcut(self.cfg.name, qt.ControlModifier)
		self.assertEqual(set(cmds.ls(sl=True, long=True)), set(self.guides))
		for mods,node in ((qt.ControlModifier | qt.AltModifier,self.mesh),
				(qt.ControlModifier | qt.ShiftModifier,self.group),
				(qt.AltModifier,io.list_scene_layers()[0]["group"])):
			old = cmds.getAttr(node+".visibility")
			w._layer_shortcut(self.cfg.name,mods)
			self.assertNotEqual(cmds.getAttr(node+".visibility"),old)

	def test_move_all_and_scene_link(self):
		moved = edit.transfer_cards(self.dest,self.slots,True,nodes=self.guides)
		self.assertEqual(self.counts(),{"LayerA":0,"LayerB":3})
		layer = next(l for l in io.list_scene_layers() if l["config"].name == "LayerB")
		before = self.vertices(layer["mesh"])
		cmds.move(0.,2.,0.,moved[1],relative=True)
		self.service.flush()
		self.assertFalse(np.allclose(before,self.vertices(layer["mesh"])))
		lods = io.generate_lod_meshes(uv_slots=self.slots, proxy_normal_blend=0.,
			lod_presets={"LOD1":{"length_segments":3,"profile":"flat"}})
		self.assertEqual(lods["LOD1"]["triangles"], 18)

	def test_bound_move_and_rollback(self):
		cmds.select(self.guides[:2], replace=True)
		edit.bind_guides()
		with self.assertRaises(RuntimeError):
			edit.transfer_cards(self.dest,self.slots,True,nodes=[self.guides[1]])
		self.assertEqual(self.counts(),{"LayerA":3})
		with patch.object(io,"build_or_rebuild_layer",side_effect=RuntimeError("simulated")):
			with self.assertRaises(RuntimeError):
				edit.transfer_cards(self.dest,self.slots,True,nodes=[self.guides[2]])
		self.assertTrue(cmds.objExists(self.guides[2]))
		self.assertFalse(cmds.objExists("LayerB"))

	def test_dynamic_sections_selection_color_and_live(self):
		cfg = self.dest
		cfg.width_subdivisions = 3
		cfg.thickness_cm = .02
		cfg.dynamic_divisions = True
		cfg.shell_slots = [0,1,1]
		cfg.vertex_color_map["r"] = "root_to_tip"
		copied = edit.transfer_cards(cfg,self.slots,nodes=self.guides)
		layer = next(l for l in io.list_scene_layers() if l["config"].name == "LayerB")
		mesh = layer["mesh"]
		io.refresh_vertex_colors(mesh,cfg)
		roots = io.select_card_roots_or_tips([mesh],"roots")
		tips = io.select_card_roots_or_tips([mesh],"tips")
		self.assertEqual(len(roots),3*(4*4+5))
		self.assertEqual(len(tips),len(roots))
		self.assertFalse(set(roots) & set(tips))
		self.assertTrue(all(abs(v)<1e-5 for v in cmds.polyColorPerVertex(roots,q=True,r=True)))
		self.assertTrue(all(abs(v-1.)<1e-5 for v in cmds.polyColorPerVertex(tips,q=True,r=True)))
		cmds.move(.2,0.,0.,copied[1]+".cv[1]",relative=True)
		self.service.flush()
		after = self.vertices(mesh)
		io.build_or_rebuild_layer(cfg,self.slots)
		np.testing.assert_allclose(after,self.vertices(mesh),atol=1e-6)

	def test_dialog_uv_undo_and_profile_persistence(self):
		w = tool.ZionHairCardWindow()
		self.addCleanup(w.close)
		w.cmb_profile.setCurrentIndex(w.cmb_profile.findData("braid"))
		w.cmb_braid.setCurrentIndex(1)
		w.sp_braid_count.setValue(7)
		w.sp_taper.setValue(.7)
		dialog = tool.RampDialog(w.ramp_twist,w)
		dialog.mode.setCurrentIndex(dialog.mode.findData("smooth"))
		self.assertEqual(dialog.preview.points()[0][2],"smooth")
		self.assertEqual(len(w.ramp_twist.points()[0]),2)
		w.ramp_twist.set_points(dialog.preview.points())
		w._save_ui_to_current_layer()
		cfg = w._current_layer()
		self.assertEqual((cfg.braid_mode,cfg.braid_strands,cfg.taper),("rope",7,.7))
		w._transform_slot(-1)
		self.assertEqual(w.uv_slots[0].udim,1001)
		w._transform_slot(10)
		w._transform_slot(0)
		self.assertEqual((w.uv_slots[0].udim,w.uv_slots[0].rotation),(1011,90))
		w.uv_canvas.restore_edit()
		self.assertEqual((w.uv_slots[0].udim,w.uv_slots[0].rotation),(1011,0))
		w.uv_canvas.restore_edit(True)
		self.assertEqual(io.load_scene_atlas()[0].rotation,90)


if __name__ == "__main__":
	os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
	from PySide6 import QtWidgets
	app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
	import maya.standalone
	maya.standalone.initialize(name="python")
	try:
		from maya import cmds
		from Modeling import ZionHairCardEdit as edit, ZionHairCardTool as tool
		from Modeling import ZionHairCardSync as sync, ZionHairCardMaya as io
		result = unittest.main(verbosity=2,exit=False)
	finally:
		maya.standalone.uninitialize()
	sys.exit(0 if result.result.wasSuccessful() else 1)
