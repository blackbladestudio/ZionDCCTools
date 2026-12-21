# -*- coding: utf-8 -*-
"""Regression coverage for the artist workflow. --maya-smoke runs in a fresh mayapy process only."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from Rigging import ZionClothWorkspace as ws

MAYA = "--maya-smoke" in sys.argv and Path(sys.executable).stem.lower() == "mayapy"


class OfflineWorkspaceTests(unittest.TestCase):
    def test_pinned_scope_is_not_a_path_prefix(self):
        scope = {"root": "|SK_A", "nodes": ["|Sim_Cloth"]}
        self.assertTrue(ws.in_scope("|SK_A|Body", scope))
        self.assertTrue(ws.in_scope("|Sim_Cloth", scope))
        self.assertFalse(ws.in_scope("|SK_Abc|Body", scope))
        self.assertFalse(ws.in_scope("|Sim_Cloth2", scope))

    def test_companion_fbx_change_invalidates_repair(self):
        with tempfile.TemporaryDirectory() as folder:
            fbx = Path(folder) / "Hero.fbx"
            self.assertFalse(ws.signature("a", fbx))
            fbx.write_bytes(b"one")
            original = ws.signature("a", fbx)
            self.assertNotEqual(original, ws.signature("b", fbx))
            fbx.write_bytes(b"two")
            self.assertNotEqual(original, ws.signature("a", fbx))

    @unittest.skipIf(MAYA, "与独立 Maya 测试分进程")
    def test_offscreen_five_pages(self):
        try:
            from Rigging import ZionChaosClothUI as ui, ZionChaosClothUsdExporter as exp
        except ImportError:
            self.skipTest("PySide unavailable")
        app = ui.QtWidgets.QApplication.instance() or ui.QtWidgets.QApplication([])
        w = ui.ZionChaosClothWindow(exp, auto_scan=False)
        self.addCleanup(w.close)
        w.show()
        w._set_mode(True, rescan=False)
        self.assertEqual(w.tabs.count(), 5)
        self.assertEqual(w.tabs.tabText(w.material_tab), "物理材质")
        for width in (460, 1010):
            w.resize(width, 760)
            for i in range(w.tabs.count()):
                w._goto(i)
                app.processEvents()
                self.assertTrue(w.tabs.widget(i).isVisible())
                self.assertEqual(w.btn_drawer.isVisible(), width < 840)
        w._health("err")
        w._set_status("已选中")
        self.assertIn("错误", w.btn_scan_badge.text())
        w._editing = "A"
        w.le_sim_targets.setText("Cape")
        self.assertEqual(w._drafts["A"], "Cape")


@unittest.skipUnless(MAYA, "需要 mayapy --maya-smoke")
class SceneArtistWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global mc, ui, exp
        from Rigging import ZionChaosClothUI as ui, ZionChaosClothUsdExporter as exp
        cls.app = ui.QtWidgets.QApplication.instance() or ui.QtWidgets.QApplication([])
        import maya.standalone
        maya.standalone.initialize(name="python")
        cls.addClassCleanup(maya.standalone.uninitialize)
        from maya import cmds as mc
        mc.loadPlugin("fbxmaya", quiet=True)
        mc.loadPlugin("mayaUsdPlugin", quiet=True)

    def setUp(self):
        mc.file(new=True, force=True)
        mc.undoInfo(state=True)
        for name in ["Coat", "Body"]:
            mc.polyPlane(name=name, sx=2, sy=1, ch=False)
        root = mc.group("Coat", "Body", name="SK_Hero_Upbody_LOD0")
        mc.select(clear=True)
        joint = mc.joint(name="root")
        for name in ("Coat", "Body"):
            mc.skinCluster(joint, name, tsb=True)
        self.w = w = ui.ZionChaosClothWindow(exp)
        self.addCleanup(w.close)
        mc.select(root)
        w._choose_root()
        mc.select("Coat.f[*]", r=True)
        w._proxy_page.name.setText("Front")
        self.click("从选中面创建")
        self.node = w.current_sim()
        self.assertTrue(self.node.endswith("|Sim_Front"), w.lbl_status.text())
        self.assertTrue(w.on_scan(), w.txt_raw_log.toPlainText())
        self.assertEqual(w._report["bindings"]["Cloth_Front"], ["Front"])
        self.assertEqual(w._report["bindings"]["Body"], [])

    def click(self, text):
        next(b for b in self.w.findChildren(ui.QtWidgets.QPushButton) if b.text() == text).click()

    def test_view_restore_and_rename(self):
        w = self.w
        w._show_partitions()
        self.assertTrue(w._view.temporary, w.lbl_status.text())
        self.assertFalse(mc.getAttr("Coat.visibility"))
        self.assertEqual(len(mc.ls("zionClothOverlay*", type="transform")), 1)
        self.assertFalse(mc.polyColorSet("Coat", query=True, allColorSets=True))
        w._restore_view()
        self.assertTrue(mc.getAttr("Coat.visibility"))
        self.assertFalse(mc.ls("zionClothOverlay*"))
        w._ghost()
        self.assertEqual(len(w._view.temporary), 3)
        w._toggle_lock()
        w._before_scene_change()
        self.assertFalse(mc.ls("zionGhost*"))
        self.assertFalse(mc.getAttr("Sim_FrontShape.overrideEnabled"))
        with patch.object(ui.QtWidgets.QInputDialog, "getText", return_value=("Sim_New", True)):
            w._on_rename_selected_to_sim()
        self.assertEqual(mc.getAttr("Cloth_Front.zionSimTargets"), "New", w.lbl_status.text())
        w._select_related()
        self.assertEqual(mc.ls(sl=True, flatten=True), ["Coat.f[0]", "Coat.f[1]"])
        self.assertTrue(mc.undoInfo(q=True, state=True))
        mc.undo()
        mc.undo()
        self.assertTrue(mc.objExists("Sim_Front"))
        self.assertEqual(mc.getAttr("Cloth_Front.zionSimTargets"), "Front")

    def test_binding_draft_conflict_locate_repair(self):
        w = self.w
        w._goto(1)
        w.le_sim_targets.setText("Invalid")
        w.on_scan()
        self.assertEqual(w.le_sim_targets.text(), "Invalid")
        w.on_export()
        self.assertIn("尚未写入", w.lbl_status.text())
        w.btn_discard.click()
        mc.select("Coat.f[1]", r=True)
        self.click("移除选中面")
        self.assertFalse(w.on_scan(), w.txt_raw_log.toPlainText())
        index = next(i for i, r in enumerate(w._report["rows"]) if r["status"] == "ERROR")
        w._locate(index)
        self.assertIn(".vtx[", mc.ls(sl=True)[0])
        w._on_sim_item_clicked(w.lst_sims.item(0))
        self.assertIn("错误", w.btn_scan_badge.text())
        mc.select("Coat.f[1]", r=True)
        self.click("添加选中面")
        self.assertTrue(w.on_scan(), w.lbl_status.text())
        mc.select("Body.f[*]", r=True)
        w.btn_static.click()
        self.assertTrue(w.on_scan(), w.txt_raw_log.toPlainText())
        self.assertEqual(w._report["bindings"]["Cloth_Static"], [])
        w.cmb_face_set.setCurrentText("Cloth_Static")
        with patch.object(ui.QtWidgets.QMessageBox, "question", return_value=ui.QtWidgets.QMessageBox.Yes):
            w.btn_del_faceset.click()
        self.assertFalse(mc.objExists("Cloth_Static"))
        mc.select("Body.f[*]", r=True)
        w.btn_direct.click()
        self.assertTrue(w.on_scan(), w.lbl_status.text())
        self.assertEqual(w._report["bindings"]["Cloth_Front_2"], ["Front"])

    def test_locked_selection_configuration_and_delivery(self):
        w = self.w
        mc.select(["Coat", "Body", self.node], r=True)
        w.chk_only_selected.setChecked(True)
        w._on_sim_item_clicked(w.lst_sims.item(0))
        self.assertTrue(w.on_scan(), w.txt_raw_log.toPlainText())
        self.assertEqual(len(w._scan_cache["render_entries"]), 2)
        w.btn_ensure_maxdist.click()
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "CA_Hero_Upbody.usda"
            w.le_usd_path.setText(str(target))
            w.on_export()
            self.assertTrue(target.exists(), w.lbl_status.text())
            fbx = Path(w._fbx_path())
            self.assertTrue(fbx.exists(), w.lbl_status.text())
            self.assertTrue(w._previous_pair)
            w.close()
            mc.file(rename=str(Path(folder) / "hero.mb"))
            mc.file(save=True, type="mayaBinary", force=True)
            mc.file(new=True, force=True)
            mc.file(str(Path(folder) / "hero.mb"), open=True, force=True, prompt=False)
            reopened = ui.ZionChaosClothWindow(exp)
            self.addCleanup(reopened.close)
            self.assertTrue(reopened._skm_mode)
            self.assertTrue(reopened.chk_only_selected.isChecked())
            self.assertEqual(reopened.le_usd_path.text(), str(target))
            reopened._goto(reopened.material_tab)
            reopened.materials.change("choose", None)
            reopened._recommend_export()
            self.assertFalse(reopened.chk_export_fbx.isChecked(), reopened.txt_raw_log.toPlainText())
            mc.select("Sim_Front.vtx[0]", r=True)
            reopened.btn_fill_zero.click()
            reopened._recommend_export()
            self.assertFalse(reopened.chk_export_fbx.isChecked(), reopened.txt_raw_log.toPlainText())
            before = fbx.read_bytes()
            with patch.object(ui.QtWidgets.QMessageBox, "question", return_value=ui.QtWidgets.QMessageBox.Yes):
                reopened.on_export()
            self.assertIn("已导出", reopened.lbl_status.text())
            self.assertEqual(fbx.read_bytes(), before)
            mc.move(.5, 0, 0, "Body.vtx[0]", relative=True)
            reopened._recommend_export()
            self.assertTrue(reopened.chk_export_fbx.isChecked())


if __name__ == "__main__":
    unittest.main(argv=[arg for arg in sys.argv if arg != "--maya-smoke"])
