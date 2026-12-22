# -*- coding: utf-8 -*-
"""普通 Python 执行算法测试，mayapy 本文件 --maya-smoke 另行验证独立 Maya 场景。"""
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from Rigging import ZionClothWeights as weights

_SMOKE = "--maya-smoke" in sys.argv and Path(sys.executable).stem.lower() == "mayapy"


class ClothWeightTests(unittest.TestCase):
    def test_topological_distance(self):
        # 两条等长路径汇合，另一片网格不受影响。
        graph = [[1, 2], [0, 3], [0, 3], [1, 2, 4], [3], [6], [5]]
        self.assertEqual(weights._gradient(graph, [0], 2, (0, 0.2, 1)), {0: 0, 1: 0.2, 2: 0.2, 3: 1})
        self.assertEqual(weights._gradient(graph, [0, 4], 0, (0, 1)), {0: 0, 4: 0})
        self.assertEqual(weights._gradient(graph, [0, 4], 4, (0, 1))[3], 0.25)

    def test_smoothing_scope(self):
        graph = [[1], [0, 2], [1], []]
        source = [1, 0, 1, 0.1]
        result = weights._smooth(graph, source, [1, 3], 2, 0.5)
        self.assertEqual(result, {1: 0.75, 3: 0.1})
        self.assertEqual(source, [1, 0, 1, 0.1])

    def test_map_validation(self):
        self.assertEqual(weights._layer_name("BackstopDistance"), "BackstopDistance")
        for invalid in ("", "user.setting", "bad name", "1_bad"):
            with self.assertRaises(ValueError):
                weights._layer_name(invalid)
        with self.assertRaises(ValueError):
            weights._clamp(float("nan"))

    def test_occlusion_pin_package_import(self):
        from Rigging import ZionClothOcclusionPin as occ_pin
        for fn_name in ("apply_occlusion_pin", "detect_occluded_vertices", "collect_static_occluders"):
            self.assertTrue(callable(getattr(occ_pin, fn_name)), fn_name)

    @unittest.skipIf(_SMOKE, "Qt 使用单独的进程")
    def test_qt_offscreen(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            _, _, qt = weights._qt()
        except ImportError:
            self.skipTest("没有 PySide")
        app = qt.QApplication.instance() or qt.QApplication([])
        window = qt.QDialog()
        sim = "|Sim_Front"
        window.current_sim = lambda: sim
        window.invalidate_checks = MagicMock()
        window._set_status = MagicMock()
        page = weights.build_page(window)
        qt.QVBoxLayout(window).addWidget(page)
        window.show()
        mc = MagicMock()
        mc.polyColorSet.return_value = ["SimMask"]
        mc.attributeQuery.return_value = False
        mc.sets.return_value = [sim+".vtx[0]"]
        mc.ls.return_value = [sim+".vtx[0]"]
        maya = ModuleType("maya")
        maya.cmds = mc
        with patch.dict(sys.modules, {"maya": maya, "maya.cmds": mc}):
            weights.refresh(window, {"sim_entries": [("Front", sim)], "selection_sets": ["Pin_Collar"]})
            editor = window.weight_editor
            self.assertTrue(editor.tools.isEnabled())
            self.assertIn("将继承", editor.info.text())
            self.assertEqual(window.lst_selections.count(), 1)
            with patch.object(weights, "fill_selected_vertices_weight", return_value=1) as fill:
                window.btn_fill_zero.click()
                fill.assert_called_once_with(0, "MaxDistance", sim)
                window.invalidate_checks.assert_called_once()
            window.current_sim = lambda: "|Sim_Another"
            window.btn_fill_one.click()
            self.assertIn("变化", window._set_status.call_args[0][0])
            editor.curve.preset("线性")
            self.assertEqual(editor.curve.values[1], 0.25)
            heat = weights._heat_map(window, "Test", [(0, 0, 0), (1, 0, 0), (1, 1, 0)],
                                     [(0, 1, 2)], [0, 0.3, 1], {0})
            app.processEvents()
            self.assertFalse(heat.grab().isNull())
            heat.close()
            # 校验新按钮存在且「按外层遮挡自动生成固定与渐变」正确调用 apply_occlusion_pin
            window.current_sim = lambda: sim
            all_buttons = {b.text(): b for b in editor.page.findChildren(qt.QPushButton)}
            self.assertIn("全部代理热力图", all_buttons)
            self.assertIn("按外层遮挡自动生成固定与渐变", all_buttons)
            from Rigging import ZionClothOcclusionPin as occ_pin
            fake_summary = {"set_name": "Pin_Front", "pinned_count": 2, "transition_count": 1, "free_count": 3}
            with patch.object(occ_pin, "apply_occlusion_pin", return_value=fake_summary) as occ_mock:
                all_buttons["按外层遮挡自动生成固定与渐变"].click()
                occ_mock.assert_called_once()
                self.assertEqual(occ_mock.call_args[0][0], sim)
                self.assertIn("Pin_Front", window._set_status.call_args[0][0])
                self.assertEqual(editor.layer.currentText(), "MaxDistance")
        window.close()


@unittest.skipUnless(_SMOKE, "使用 mayapy --maya-smoke 运行场景测试")
class MayaWeightTests(unittest.TestCase):
    def setUp(self):
        import maya.cmds as mc
        self.mc = mc
        mc.file(new=True, force=True)
        mc.undoInfo(state=True)
        self.sim = mc.polyPlane(name="Sim_Front", sx=4, sy=1, ch=False)[0]
        self.body = mc.polyPlane(name="Body", sx=4, sy=1, ch=False)[0]
        self.target = mc.polyPlane(name="Sim_Target", sx=4, sy=1, ch=False)[0]

    def read(self, node, name="MaxDistance"):
        return weights._read(weights._fn(weights._mesh(node)[1]), name, required=True)

    def test_rejects_mixed_wrong_or_implicit_selection(self):
        mc = self.mc
        for wrong in (self.body, self.sim, self.body+".vtx[0]", [self.sim+".vtx[0]", self.target+".vtx[0]"],
                      self.target+".vtx[0]"):
            mc.select(wrong, replace=True)
            with self.assertRaises(ValueError):
                weights.fill_selected_vertices_weight(0, node=self.sim)
        with self.assertRaises(ValueError):
            weights.ensure_weight_color_set([self.sim, self.body])
        self.assertFalse(weights._layers(self.sim))
        self.assertFalse(weights._layers(self.body))
        self.assertFalse(weights._layers(self.target))

    def test_legacy_inheritance_undo_skin(self):
        mc, sim = self.mc, self.sim
        mc.select(clear=True)
        joint = mc.joint(name="root")
        mc.skinCluster(joint, sim, tsb=True)
        mc.polyColorSet(sim, create=True, colorSet="SimMask", representation="RGB")
        mc.polyColorSet(sim, currentColorSet=True, colorSet="SimMask")
        mc.polyColorPerVertex(sim+".vtx[*]", rgb=(0.3, 0.3, 0.3))
        mc.select(sim+".vtx[0]", replace=True)
        self.assertEqual(weights.fill_selected_vertices_weight(0), 1)
        self.assertEqual(self.read(sim)[0], 0)
        self.assertAlmostEqual(self.read(sim)[1], 0.3)
        self.assertAlmostEqual(self.read(sim, "SimMask")[0], 0.3)
        mc.undo()
        self.assertEqual(weights._layers(sim), ["SimMask"])
        mc.redo()
        self.assertEqual(self.read(sim)[0], 0)
        weights.fill_selected_vertices_weight(0.75)
        self.assertEqual(self.read(sim)[0], 0.75)
        mc.undo()
        self.assertEqual(self.read(sim)[0], 0)
        weights.restore_weight(sim, "MaxDistance", legacy=True)
        self.assertAlmostEqual(self.read(sim)[0], 0.3)
        self.assertEqual(len(mc.ls(type="skinCluster")), 1)

    def test_pin_backup_lock_and_undo(self):
        mc, sim = self.mc, self.sim
        mc.select(sim+".vtx[0]", replace=True)
        name, count = weights.create_pin(sim, "Pin_Waist", rings=4, curve=(0, 1))
        self.assertGreater(count, 5)
        self.assertEqual(self.read(sim)[:5], [0, 0.25, 0.5, 0.75, 1])
        mc.undo()
        self.assertFalse(mc.objExists(name))
        self.assertEqual(weights._layers(sim), [])
        mc.redo()
        self.assertTrue(mc.objExists(name))
        weights.backup_weight(sim, "MaxDistance")
        self.assertEqual(weights.lock_selected(sim, "MaxDistance", "lock"), 1)
        self.assertEqual(weights.change_selection(sim), 3)
        self.assertEqual(weights.change_selection(sim, False), 1)
        weights.change_selection(sim)
        self.assertEqual(weights.modify_weight(sim, "MaxDistance", "invert"), 2)
        self.assertEqual(self.read(sim)[:2], [0, 0.75])
        weights.restore_weight(sim, "MaxDistance")
        self.assertEqual(self.read(sim)[:2], [0, 0.25])
        weights.modify_weight(sim, "MaxDistance", "smooth")
        self.assertEqual(self.read(sim)[0], 0)
        mc.polyTriangulate(sim)
        with self.assertRaises(ValueError):
            weights.restore_weight(sim, "MaxDistance")
        weights.lock_selected(sim, "MaxDistance", "clear")

    def test_mirror_transfer_and_preserve_other_layers(self):
        mc, sim, target = self.mc, self.sim, self.target
        mc.select(sim+".vtx[0]", replace=True)
        weights.fill_selected_vertices_weight(0.125)
        weights.fill_selected_vertices_weight(0.75, "Density")
        weights.transfer_weight(sim, sim, "MaxDistance", mirror=1, selected_only=False)
        self.assertAlmostEqual(self.read(sim)[4], 0.125)
        self.assertAlmostEqual(self.read(sim, "Density")[0], 0.75)
        mc.move(3, 0, 1, sim)
        mc.move(3, 0, 1, target)
        weights.transfer_weight(target, sim, "MaxDistance", selected_only=False)
        self.assertEqual(self.read(sim), self.read(target))
        mc.undo()
        self.assertNotIn("MaxDistance", weights._layers(target))

    def test_saved_scene_metadata_and_restore(self):
        mc, sim, layer = self.mc, self.sim, "MaxDistance"
        mc.select(sim+".vtx[0]", replace=True)
        weights.fill_selected_vertices_weight(0.25)
        weights.backup_weight(sim, layer)
        mc.select(sim+".vtx[0:1]", replace=True)
        weights.fill_selected_vertices_weight(0.5)
        mc.select(sim+".vtx[1]", replace=True)
        weights.lock_selected(sim, layer, "lock")
        with tempfile.TemporaryDirectory() as folder:
            path = (Path(folder) / "weight.mb").as_posix()
            mc.file(rename=path)
            mc.file(save=True, type="mayaBinary")
            mc.file(new=True, force=True)
            mc.file(path, open=True, force=True, prompt=False)
            weights.restore_weight(sim, layer)
            self.assertEqual(self.read(sim)[:2], [0.25, 0.5])
            mc.undo()
            self.assertEqual(self.read(sim)[:2], [0.5, 0.5])
            mc.file(new=True, force=True)

    def test_real_window_actions(self):
        """真实窗口、真实场景，模拟交互 Maya 的 Undo/Redo 回调。"""
        from Rigging import ZionChaosClothUI as ui, ZionChaosClothUsdExporter as exp
        _, _, qt = weights._qt()
        app = qt.QApplication.instance()
        mc, sim, target = self.mc, self.sim, self.target
        mc.polyPlane(name="Render_Front", sx=4, sy=1, ch=False)
        window = ui.ZionChaosClothWindow(exp)
        self.addCleanup(window.close)
        window.show()
        window.tabs.setCurrentIndex(2)
        app.processEvents()
        editor = window.weight_editor

        def click(text):
            buttons = [b for b in editor.page.findChildren(qt.QPushButton) if b.text() == text]
            self.assertEqual(len(buttons), 1, text)
            buttons[0].click()
            app.processEvents()

        def choose(name):
            idx = [n for _, n in window._scan_cache["sim_entries"]].index("|"+name)
            window.lst_sims.setCurrentRow(idx)
            self.assertEqual(window.current_sim(), "|"+name)

        choose(sim)
        self.assertTrue(editor.tools.isEnabled(), editor.owner.text())
        mc.select(sim+".vtx[0]", replace=True)
        window.btn_fill_zero.click()
        self.assertEqual(self.read(sim)[0], 0)
        self.assertIn("待复检", window.btn_scan_badge.text())
        mc.undo()
        window._deferred_refresh()
        app.processEvents()
        self.assertEqual(window.lst_color_sets.count(), 0)
        mc.redo()
        window._deferred_refresh()
        app.processEvents()
        self.assertEqual(window.lst_color_sets.count(), 1)
        self.assertEqual(self.read(sim)[0], 0)

        mc.select(sim+".vtx[0:1]", replace=True)
        with patch.object(qt.QInputDialog, "getText", return_value=("Pin_FromPanel", True)):
            window.btn_new_pin.click()
        self.assertTrue(mc.objExists("Pin_FromPanel"), window.lbl_status.text())
        self.assertEqual(window.lst_selections.count(), 1)
        source_values = self.read(sim)
        choose(target)
        self.assertEqual(window.lst_selections.count(), 0)
        window.btn_fill_one.click()  # Maya 视口仍在来源代理上，禁止跨区块误改。
        self.assertFalse(weights._layers(target))
        self.assertEqual(self.read(sim), source_values)
        mc.select(target+".vtx[0]", replace=True)
        click("锁定")
        mc.select(target+".vtx[*]", replace=True)
        editor.source.setCurrentIndex(editor.source.findData("|"+sim))
        click("传递到当前代理")
        self.assertEqual(self.read(target)[0], 1)
        self.assertAlmostEqual(self.read(target)[1], 0)
        self.assertEqual(self.read(sim), source_values)
        click("权重热力图")
        self.assertFalse(editor.heat.grab().isNull())
        editor.heat.close()
        click("全部代理热力图")
        self.assertFalse(editor.heat_all.grab().isNull())
        editor.heat_all.close()
        choose(sim)
        self.assertIn("锁定 0 点", editor.info.text())
        self.assertEqual(window.lst_selections.count(), 1)
        window.lst_selections.setCurrentRow(0)
        with patch.object(editor, "_confirm", return_value=False):
            window.btn_del_pin.click()
        self.assertTrue(mc.objExists("Pin_FromPanel"))
        with patch.object(editor, "_confirm", return_value=True):
            window.btn_del_pin.click()
        self.assertFalse(mc.objExists("Pin_FromPanel"))
        mc.undo()
        self.assertTrue(mc.objExists("Pin_FromPanel"))

    def test_occlusion_pin_pins_covered_region_and_cleans_temp(self):
        import maya.api.OpenMaya as om
        from Rigging import ZionClothOcclusionPin as occ_pin
        mc = self.mc
        mc.file(new=True, force=True)
        mc.undoInfo(state=True)
        root = mc.group(empty=True, name="SK_Hero_Upbody_LOD0")
        # 内侧躯干对称放置在 Z=0，使径向中心位于 (0, y, 0)，布片外法线指向 +Z
        body = mc.polyCube(name="Torso_Core", width=12, height=20, depth=4, ch=False)[0]
        mc.move(0, 10, 0, body, r=True)
        mc.parent(body, root)
        # 竖直布片 Y in [0, 20], 位于躯干外侧 Z = 3
        cloth = mc.polyPlane(name="Sim_Skirt", width=10, height=20, sx=4, sy=8, ax=(0, 0, 1), ch=False)[0]
        mc.move(0, 10, 3, cloth, r=True)
        cloth = mc.parent(cloth, root)[0]
        # 外侧腰带仅覆盖布片上半部 Y in [11, 21], Z in [4, 6]
        occ = mc.polyCube(name="Belt_Armor", width=14, height=10, depth=2, ch=False)[0]
        mc.move(0, 16, 5, occ, r=True)
        mc.parent(occ, root)

        summary = occ_pin.apply_occlusion_pin(
            cloth,
            occluder_meshes=None,
            transition_rings=2,
            smooth_iterations=2,
            close_rings=0,
            margin_rings=0,
        )
        self.assertTrue(mc.objExists("Pin_Skirt"))
        self.assertIn("MaxDistance", weights._layers(cloth))
        self.assertFalse(mc.ls("tmp_zion_occ_*"))

        _, shape = weights._mesh(cloth)
        fn = weights._fn(shape)
        pts = fn.getPoints(om.MSpace.kWorld)
        vals = weights._read(fn, "MaxDistance", required=True)
        upper_vals = [vals[i] for i, p in enumerate(pts) if p.y >= 15.0]
        hem_vals = [vals[i] for i, p in enumerate(pts) if p.y <= 1.0]
        self.assertTrue(upper_vals and all(v <= 1e-6 for v in upper_vals), upper_vals)
        self.assertTrue(hem_vals and all(v >= 0.9 for v in hem_vals), hem_vals)
        self.assertGreater(summary["pinned_count"], 0)
        self.assertGreater(summary["free_count"], 0)


if __name__ == "__main__":
    if _SMOKE:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        _, _, qt = weights._qt()
        app = qt.QApplication.instance() or qt.QApplication([])
        from maya import standalone
        standalone.initialize(name="python")
        try:
            unittest.main(argv=[sys.argv[0], "MayaWeightTests"])
        finally:
            standalone.uninitialize()
    else:
        unittest.main()
