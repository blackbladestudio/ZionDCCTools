# -*- coding: utf-8 -*-
"""Run with ordinary Python for helpers/Qt, or mayapy -B ZionClothProxyTests.py --maya-smoke."""
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from Rigging import ZionClothProxy as proxy
from Rigging import ZionChaosClothUsdExporter as exp


_SMOKE = "--maya-smoke" in sys.argv and Path(sys.executable).stem.lower() == "mayapy"


def _widgets():
    try:
        from PySide6 import QtWidgets
    except ImportError:
        from PySide2 import QtWidgets
    return QtWidgets


class ProxyPanelTests(unittest.TestCase):
    def test_name_and_component_ranges(self):
        self.assertEqual(proxy._components("M", "vtx", [9, 2, 2, 3, 4, 6]),
                         ["M.vtx[2:4]", "M.vtx[6]", "M.vtx[9]"])
        with patch.object(proxy, "_cmds") as cmds:
            cmds().objExists.return_value = False
            self.assertEqual(proxy._proxy_name("Sim_Cape__Left"), "Sim_Cape__Left")
            self.assertEqual(proxy._proxy_name("Front"), "Sim_Front")
            for name in ("", "Sim_", "|Test", "M:Body", "Upper_Lod1", "1", "Skirt.f[0]", "Bad_Render_A"):
                with self.assertRaises(ValueError):
                    proxy._proxy_name(name)
            cmds().objExists.return_value = True
            with self.assertRaises(ValueError):
                proxy._proxy_name("Front")

    def test_offscreen_panel(self):
        try:
            qt = _widgets()
        except ImportError:
            self.skipTest("PySide 暂不可用")
        app = qt.QApplication.instance() or qt.QApplication([])
        window = qt.QDialog()
        window.current_sim = lambda: ""
        window._set_status = MagicMock()
        widget = proxy.build_page(window)
        qt.QVBoxLayout(window).addWidget(widget)
        window.resize(400, 620)
        window.show()
        app.processEvents()
        page = window._proxy_page
        self.assertTrue(page.skin.isChecked() and page.bind.isChecked())
        self.assertTrue(page.border.isChecked() and page.pins.isChecked())
        self.assertFalse(page.local.isChecked())
        self.assertTrue(widget.findChild(qt.QScrollArea).verticalScrollBar().maximum() > 0)
        labels = {b.text(): b for b in widget.findChildren(qt.QPushButton)}
        self.assertIn("均匀重拓扑", labels)
        self.assertIn("恢复初始代理", labels)
        labels["应用预览"].click()
        self.assertIn("选择", page.feedback.text())
        page.name.setText("Skirt")
        with patch.object(proxy, "create_from_faces", return_value=("|Sim_Skirt", 5, True)) as create:
            labels["从选中面创建"].click()
            create.assert_called_once_with(window, "Skirt", True, True)
        self.assertIn("5 面", page.feedback.text())
        window.close()


@unittest.skipUnless(_SMOKE, "mayapy --maya-smoke")
class ProxySceneTests(unittest.TestCase):
    def setUp(self):
        from maya import cmds
        self.mc = cmds
        cmds.file(new=True, force=True)
        cmds.currentUnit(linear="cm")
        cmds.undoInfo(state=True)
        self.scene = SimpleNamespace(exp=exp, bind_created_proxy=MagicMock())

    def _create(self, skin=True):
        mc = self.mc
        self.source = mc.polyPlane(name="Coat", sx=16, sy=16, w=16, h=16, ch=False)[0]
        group = mc.group(self.source, name="SK_Upbody_LOD0")
        mc.move(4, 2, -3, group)
        if skin:
            mc.select(clear=True)
            root = mc.joint(name="root")
            mc.skinCluster(root, self.source, toSelectedBones=True)
        mc.select(self.source + ".f[0:239]", replace=True)
        self.assertIn("240 面", proxy._selection_summary())
        node, count, copied = proxy.create_from_faces(self.scene, "Coat")
        self.assertEqual(copied, skin)
        self.assertEqual(count, 240)
        self.assertEqual(mc.polyEvaluate(self.source, face=True), 256)
        self.assertEqual(mc.polyEvaluate(node, face=True), 240)
        self.assertEqual(node, "|SK_Upbody_LOD0|Sim_Coat")
        self.assertEqual(proxy._linked(node, proxy._SOURCE), "|SK_Upbody_LOD0|Coat")
        self.assertEqual(bool(proxy._skin(node)), skin)
        self.assertAlmostEqual(mc.exactWorldBoundingBox(node)[1], 2)
        return node

    def test_create_adopt_and_rollback(self):
        mc = self.mc
        node = self._create()
        self.scene.bind_created_proxy.assert_called_once()
        mc.undo()
        self.assertFalse(mc.objExists(node))
        mc.redo()
        self.assertEqual(mc.polyEvaluate(node, face=True), 240)
        mc.select("Coat.f[240:255]")
        self.scene.bind_created_proxy.side_effect = ValueError("outside scope")
        with self.assertRaisesRegex(ValueError, "outside scope"):
            proxy.create_from_faces(self.scene, "Bad")
        self.assertFalse(mc.objExists("Sim_Bad"))
        self.assertEqual(mc.ls(selection=True), ["Coat.f[240:255]"])
        self.scene.bind_created_proxy.side_effect = None
        mesh = mc.polyPlane(ch=False)[0]
        mc.select(mesh)
        self.assertEqual(proxy.adopt(self.scene, "Manual"), "|Sim_Manual")
        self.scene.bind_created_proxy.assert_called_with("|Sim_Manual", [], bind=False)

    def test_protected_topology_with_skin_and_restore(self):
        mc = self.mc
        node = self._create()
        mc.sets(node + ".vtx[158:161]", name="Pin_Mid")
        mc.sets(node + ".f[88]", name="Sel_Test")
        mc.select(node + ".e[108]")
        marked = proxy.mark_features(node)
        self.assertTrue(mc.objExists(marked))
        self.assertTrue(158 in proxy._protected(node, False, True, True))
        protected = proxy._vertex_ids(node, [node + ".e[108]"])
        self.assertTrue(protected.issubset(proxy._protected(node, False, False, True)))
        originals = self._positions("Pin_Mid")
        for op in ("reduce", "remesh"):
            proxy.preview(self.scene, node, op, target=320, length=2.0, features=True)
            count = mc.polyEvaluate(proxy._preview_node(self.scene), triangle=True)
            self.assertEqual(mc.polyEvaluate(node, triangle=True), 480)
            self.assertLess(count, 480)
            proxy.accept(self.scene, node)
            self.assertEqual(mc.polyEvaluate(node, triangle=True), count)
            self.assertEqual(self._positions("Pin_Mid"), originals)
            self.assertTrue(mc.sets("Sel_Test", query=True))
            self.assertTrue(proxy._skin(node))
            self.assertTrue(mc.getAttr(node + ".visibility"))
            self.assertFalse(mc.ls("|ZionClothAux|zionProxyPreview*"))
            proxy.restore_initial(node)
            self.assertEqual(mc.polyEvaluate(node, triangle=True), 480)
            self.assertEqual(self._positions("Pin_Mid"), originals)
            self.assertTrue(proxy._skin(node))

    def _positions(self, name):
        mc = self.mc
        return sorted(tuple(round(v, 3) for v in mc.pointPosition(item, world=True))
                      for item in mc.ls(mc.sets(name, query=True), flatten=True))

    def test_preview_undo_redo_and_stale_guard(self):
        mc = self.mc
        node = self._create(skin=False)
        proxy.preview(self.scene, node, "reduce", target=260)
        proxy.accept(self.scene, node)
        n = mc.polyEvaluate(node, triangle=True)
        self.assertLess(n, 480)
        mc.undo()
        self.assertTrue(mc.getAttr(node + ".visibility"))
        self.assertFalse(mc.ls("|ZionClothAux|zionProxyPreview*"))
        self.assertEqual(mc.polyEvaluate(node, triangle=True), 480)
        mc.redo()
        self.assertEqual(mc.polyEvaluate(node, triangle=True), n)
        proxy.restore_initial(node)
        mc.undo()
        self.assertEqual(mc.polyEvaluate(node, triangle=True), n)
        mc.redo()
        self.assertEqual(mc.polyEvaluate(node, triangle=True), 480)
        proxy.preview(self.scene, node, "reduce", target=260)
        mc.move(0, 1, 0, node + ".vtx[53]", relative=True)
        with self.assertRaisesRegex(ValueError, "改变"):
            proxy.accept(self.scene, node)
        proxy.clear_preview(self.scene)
        self.assertTrue(mc.getAttr(node + ".visibility"))
        with self.assertRaises(ValueError):
            proxy.preview(self.scene, node, "reduce", target=10000)
        self.assertFalse(mc.ls("|ZionClothAux|zionProxyPreview*"))
        self.assertTrue(mc.undoInfo(query=True, state=True))

    def test_local_fit_smooth_and_distance(self):
        mc = self.mc
        node = self._create(skin=False)
        mc.select(node + ".vtx[55]")
        proxy.preview(self.scene, node, "offset", offset=2.0, local=True)
        proxy.accept(self.scene, node)
        height = lambda idx: mc.pointPosition("%s.vtx[%d]" % (node, idx), world=True)[1]
        self.assertAlmostEqual(height(55), 4.0)
        self.assertAlmostEqual(height(56), 2.0)
        text = proxy.preview(self.scene, node, "distance", limit=1.0)
        self.assertIn("2.000", text)
        self.assertIn("ZionProxyDistance", proxy._fn(proxy._preview_node(self.scene)).getColorSetNames())
        self.assertNotIn("ZionProxyDistance", proxy._fn(node).getColorSetNames())
        proxy.clear_preview(self.scene)
        proxy.preview(self.scene, node, "smooth", smooth=1)
        proxy.accept(self.scene, node)
        self.assertAlmostEqual(height(55), 3.0)
        proxy.preview(self.scene, node, "fit", offset=0.25)
        proxy.accept(self.scene, node)
        self.assertAlmostEqual(height(55), 2.25)
        self.assertAlmostEqual(height(0), 2.0)

    def test_uv_reports_projection_and_recovery(self):
        mc = self.mc
        node = mc.polyPlane(name="Sim_Test", sx=4, sy=4, cuv=0, ch=False)[0]
        self.assertEqual(len(proxy.inspect_uv(node)["missing"]), 16)
        proxy.preview(self.scene, node, "uv")
        self.assertFalse(proxy.inspect_uv(proxy._preview_node(self.scene))["missing"])
        proxy.accept(self.scene, "|" + node)
        self.assertFalse(proxy.inspect_uv(node)["missing"])
        self.assertEqual(len(proxy.inspect_uv(node)["boundary"]), 16)
        cube = mc.polyCube(ch=False)[0]
        self.assertTrue(proxy.inspect_uv(cube)["seam"])
        plane2 = mc.polyPlane(sx=4, sy=4, ch=False)[0]
        both = mc.polyUnite(node, plane2, ch=False, mergeUVSets=1)[0]
        report = proxy.inspect_uv(both)
        self.assertTrue(report["overlap"])
        self.assertTrue(report["crack"])

    def test_actual_panel_creates_bound_region(self):
        from Rigging import ZionChaosClothUI as ui
        mc = self.mc
        qt = _widgets()
        window = ui.ZionChaosClothWindow(exp, auto_scan=False)
        self.addCleanup(window.close)
        window.resize(400, 640)
        window.show()
        qt.QApplication.processEvents()
        page = window._proxy_page
        labels = {b.text(): b for b in window.tabs.widget(0).findChildren(qt.QPushButton)}
        mesh = mc.polyPlane(name="Coat", sx=16, sy=16, ch=False)[0]
        mc.group(mesh, name="SK_Upbody_LOD0")
        mc.select(mesh + ".f[*]")
        page.name.setText("Front")
        labels["从选中面创建"].click()
        self.assertTrue(window._skm_mode, page.feedback.text())
        self.assertEqual(mc.getAttr("Cloth_Front.zionSimTargets"), "Front")
        self.assertEqual(window.current_sim(), "|SK_Upbody_LOD0|Sim_Front")
        page.target.setValue(320)
        labels["预览减面"].click()
        self.assertTrue(proxy._preview_node(window), page.feedback.text())
        labels["应用预览"].click()
        self.assertLess(mc.polyEvaluate(window.current_sim(), triangle=True), 512)
        labels["预览距离"].click()
        labels["退出预览"].click()
        self.assertTrue(mc.getAttr(window.current_sim() + ".visibility"))


if __name__ == "__main__":
    if _SMOKE:
        # The QApplication must predate standalone's QGuiApplication.
        qt = _widgets()
        app = qt.QApplication.instance() or qt.QApplication([])
        from maya import standalone
        standalone.initialize(name="python")
        try:
            unittest.main(argv=[sys.argv[0]])
        finally:
            standalone.uninitialize()
    else:
        unittest.main()
