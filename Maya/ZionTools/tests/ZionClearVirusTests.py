# -*- coding: utf-8 -*-
"""ZionClearVirus 离线单元测试（内存 Maya API 替身 + 真实文件系统与 PySide2/PySide6）。"""
import os
from pathlib import Path
import stat
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

_SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"


def _make_fake_maya(user_app, user_scripts, nodes, refs=None, initial_jobs=None, qt_version="5.15.2"):
	refs = dict(refs or {})
	attrs = {name: dict(data.get("attrs", {})) for name, data in nodes.items()}
	types_map = {name: data["type"] for name, data in nodes.items()}
	locked = {name: bool(data.get("locked", False)) for name, data in nodes.items()}
	deleted = []
	jobs = dict(initial_jobs or {})
	next_job = [max(jobs.keys(), default=100) + 1]
	messages = []
	dialogs = []

	cmds = types.ModuleType("maya.cmds")
	maya_version = "2027" if qt_version.startswith("6.") else "2024"
	cmds.about = lambda **k: qt_version if k.get("qtVersion") else (maya_version if k.get("version") else False)
	cmds.internalVar = lambda **k: (str(user_scripts) if k.get("userScriptDir") else str(user_app)) + os.sep
	cmds.ls = lambda **k: [n for n, t in types_map.items() if t == k.get("type")]
	cmds.objExists = lambda n: n in types_map
	cmds.attributeQuery = lambda attr, node=None, exists=False: ("." + attr) in attrs.get(node, {})
	cmds.getAttr = lambda plug: attrs[plug.split(".", 1)[0]]["." + plug.split(".", 1)[1]]

	def set_attr(plug, value, **k):
		node, attr = plug.split(".", 1)
		attrs[node]["." + attr] = value

	def lock_node(node, **k):
		if k.get("query"):
			return [locked.get(node, False)]
		locked[node] = bool(k.get("lock", False))
		return [locked[node]]

	def delete_node(node):
		deleted.append((node, dict(attrs.get(node, {}))))
		types_map.pop(node, None)
		attrs.pop(node, None)

	def ref_query(node, **k):
		if k.get("isNodeReferenced"):
			return node in refs
		if k.get("filename"):
			return refs[node]
		return False

	def script_job(**k):
		if k.get("listJobs"):
			return ["{}: {}".format(jid, desc) for jid, desc in sorted(jobs.items())]
		if "exists" in k:
			return k["exists"] in jobs
		if "kill" in k:
			jobs.pop(k["kill"], None)
			return None
		if "event" in k:
			jid = next_job[0]
			next_job[0] += 1
			jobs[jid] = "['{}', <ZionClearVirus guard>]".format(k["event"][0])
			return jid
		return None

	cmds.setAttr = set_attr
	cmds.lockNode = lock_node
	cmds.delete = delete_node
	cmds.referenceQuery = ref_query
	cmds.scriptJob = script_job
	cmds.file = lambda **k: "E:/demo/shot01.ma"
	cmds.inViewMessage = lambda **k: messages.append(k.get("amg", ""))
	cmds.confirmDialog = lambda **k: dialogs.append(k) or "知道了"
	cmds.warning = lambda m: messages.append("WARN:" + str(m))

	omui = types.ModuleType("maya.OpenMayaUI")
	omui.MQtUtil = types.SimpleNamespace(mainWindow=lambda: 0)
	maya = types.ModuleType("maya")
	maya.cmds = cmds
	maya.OpenMayaUI = omui
	return (
		{"maya": maya, "maya.cmds": cmds, "maya.OpenMayaUI": omui},
		{"attrs": attrs, "types": types_map, "locked": locked, "deleted": deleted, "jobs": jobs, "messages": messages, "dialogs": dialogs},
	)


class ZionClearVirusTests(unittest.TestCase):
	def _import_fresh(self, fake_mods):
		sys.modules.pop("Other.ZionClearVirus", None)
		other_pkg = sys.modules.get("Other")
		if other_pkg is not None and hasattr(other_pkg, "ZionClearVirus"):
			delattr(other_pkg, "ZionClearVirus")
		with patch.dict(sys.modules, fake_mods):
			if str(_SCRIPTS_DIR) not in sys.path:
				sys.path.insert(0, str(_SCRIPTS_DIR))
			from Other import ZionClearVirus
			return ZionClearVirus

	def test_clean_disk_startup_scene_refs_and_guard(self):
		with tempfile.TemporaryDirectory() as tmp:
			base = Path(tmp)
			user_app = base / "docs_maya"
			user_scripts = user_app / "2024" / "zh_CN" / "scripts"
			shared_scripts = user_app / "scripts"
			maya_loc = base / "Maya2024"
			site_pkg = maya_loc / "Python" / "Lib" / "site-packages"
			pycache = site_pkg / "__pycache__"
			for d in (user_scripts, shared_scripts, pycache):
				d.mkdir(parents=True)

			payload = site_pkg / "maya_secure_system.py"
			payload.write_text("# obfuscated payload\n", encoding="utf-8")
			payload_pyc = pycache / "maya_secure_system.cpython-310.pyc"
			payload_pyc.write_bytes(b"pyc")
			benign_py = site_pkg / "normal_helper.py"
			benign_py.write_text("x = 1\n", encoding="utf-8")

			pure_bad_setup = user_scripts / "userSetup.py"
			pure_bad_setup.write_text(
				"import maya_secure_system\nmaya_secure_system.MayaSecureSystem().startup()\n",
				encoding="utf-8",
			)
			mixed_setup = shared_scripts / "userSetup.py"
			mixed_setup.write_text(
				"import my_studio_tool\nimport maya_secure_system\nmy_studio_tool.init()\n",
				encoding="utf-8",
			)

			nodes = {
				"maya_secure_system_scriptNode": {
					"type": "script",
					"locked": True,
					"attrs": {".b": "import maya_secure_system", ".a": "payload", ".st": 2},
				},
				"SK_Hero:maya_secure_system_scriptNode1": {
					"type": "script",
					"attrs": {".b": "# Maya Secure System Stager", ".a": "", ".st": 2},
				},
				"RefRig:maya_secure_system_scriptNode": {
					"type": "script",
					"attrs": {".b": "import maya_secure_system", ".a": "", ".st": 2},
				},
				"uiConfigurationScriptNode": {
					"type": "script",
					"locked": True,
					"attrs": {".b": "normalUiCmd();\nCgAbBlastPanelOptChangeCallback();\nkeepMe();\n", ".a": ""},
				},
				"legitRigScript": {
					"type": "script",
					"attrs": {".b": "print('rig ready')", ".a": ""},
				},
				"codeExtractor": {"type": "network", "attrs": {}},
				"codeChunk0": {"type": "network", "attrs": {}},
				"myMaterialNetwork": {"type": "network", "attrs": {}},
			}
			refs = {"RefRig:maya_secure_system_scriptNode": "Z:/Rig/Hero.ma"}
			initial_jobs = {
				12: "['timeChanged', \"cmds.evalDeferred('_extract_stage()')\"]",
				13: "['SelectionChanged', 'legitCallback()']",
			}
			fake_mods, state = _make_fake_maya(user_app, user_scripts, nodes, refs=refs, initial_jobs=initial_jobs)
			fake_mods["maya_secure_system"] = types.ModuleType("maya_secure_system")

			no_site = [str(_SCRIPTS_DIR)] + [p for p in sys.path if "site-packages" not in p.casefold()]
			with patch.dict(os.environ, {"MAYA_LOCATION": str(maya_loc)}):
				with patch.object(sys, "path", no_site):
					with patch.dict(sys.modules, fake_mods):
						cv = self._import_fresh(fake_mods)
						res = cv.clean_all(include_disk=True)

						self.assertEqual(res["failed"], [])
						self.assertFalse(payload.exists())
						self.assertFalse(payload_pyc.exists())
						self.assertTrue(benign_py.is_file())
						quarantined = list(cv.get_quarantine_root().rglob("maya_secure_system.py.quarantine"))
						self.assertEqual(len(quarantined), 1)
						self.assertFalse(pure_bad_setup.exists())
						self.assertEqual(mixed_setup.read_text(encoding="utf-8"), "import my_studio_tool\nmy_studio_tool.init()\n")

						deleted_map = dict(state["deleted"])
						self.assertIn("maya_secure_system_scriptNode", deleted_map)
						self.assertEqual(deleted_map["maya_secure_system_scriptNode"][".b"], "")
						self.assertEqual(deleted_map["maya_secure_system_scriptNode"][".a"], "")
						self.assertEqual(deleted_map["maya_secure_system_scriptNode"][".st"], 0)
						self.assertIn("SK_Hero:maya_secure_system_scriptNode1", deleted_map)
						self.assertIn("codeExtractor", deleted_map)
						self.assertIn("codeChunk0", deleted_map)
						self.assertIn("legitRigScript", state["types"])
						self.assertIn("myMaterialNetwork", state["types"])
						self.assertIn("uiConfigurationScriptNode", state["types"])
						self.assertEqual(state["attrs"]["uiConfigurationScriptNode"][".b"], "normalUiCmd();\nkeepMe();\n")
						self.assertTrue(state["locked"]["uiConfigurationScriptNode"])
						self.assertEqual(len(res["references"]), 1)
						self.assertEqual(res["references"][0]["ref_file"], "Z:/Rig/Hero.ma")
						self.assertNotIn(12, state["jobs"])
						self.assertIn(13, state["jobs"])
						self.assertNotIn("maya_secure_system", sys.modules)
						self.assertTrue(res["restart_recommended"])

						# 幂等挂载与卸载自动守护
						first_ids = cv.install_auto_guard(run_now=False)
						second_ids = cv.install_auto_guard(run_now=False)
						self.assertEqual(len(first_ids), 2)
						self.assertEqual(len(second_ids), 2)
						for old_id in first_ids:
							self.assertNotIn(old_id, state["jobs"])
						cv.set_auto_guard_enabled(False)
						self.assertFalse(cv.is_auto_guard_enabled())
						self.assertEqual(cv.install_auto_guard(run_now=False), [])

	def test_offline_ma_clean_preserves_legit_bytes_and_skips_readonly(self):
		sample = (
			b"//Maya ASCII 2024 scene\r\n"
			b'createNode transform -n "Hero";\r\n'
			b'\tsetAttr ".t" -type "double3" 1 2 3 ;\r\n'
			b'createNode network -n "SK_Hero:codeChunk12";\r\n'
			b'\taddAttr -ln "chunk" -dt "string";\r\n'
			b'createNode script -n "maya_secure_system_scriptNode";\r\n'
			b'\tsetAttr ".b" -type "string" (\r\n'
			b'\t\t"a = 1; b = 2; # semicolon inside quotes\\n"\r\n'
			b'\t\t+ "import maya_secure_system\\n");\r\n'
			b'\tsetAttr ".st" 2;\r\n'
			b'createNode script -n "uiConfigurationScriptNode";\r\n'
			b'\tsetAttr ".b" -type "string" "DCF_updateViewportList();";\r\n'
			b'createNode network -n "codeExtractor";\r\n'
			b'\taddAttr -ln "dynamicInput" -dt "string";\r\n'
			b'createNode script -n "sceneConfigurationScriptNode";\r\n'
			b'\tsetAttr ".b" -type "string" "playbackOptions -min 0;";\r\n'
			b'connectAttr "codeExtractor.msg" "SK_Hero:codeChunk12.chunk"\r\n'
			b'\t-nextAvailable;\r\n'
			b'connectAttr "Hero.tx" "Hero.ty";\r\n'
		)
		with tempfile.TemporaryDirectory() as tmp:
			base = Path(tmp)
			writable_ma = base / "shot.ma"
			readonly_ma = base / "locked.ma"
			writable_ma.write_bytes(sample)
			readonly_ma.write_bytes(sample)
			readonly_ma.chmod(stat.S_IREAD)
			fake_mods, _ = _make_fake_maya(base / "maya", base / "maya/scripts", {})
			try:
				with patch.dict(sys.modules, fake_mods):
					cv = self._import_fresh(fake_mods)
					ro_res = cv.clean_ma_file(readonly_ma, backup_dir=base / "bak")
					self.assertEqual(ro_res["status"], "readonly")
					self.assertEqual(readonly_ma.read_bytes(), sample)

					ok_res = cv.clean_ma_file(writable_ma, backup_dir=base / "bak")
					self.assertEqual(ok_res["status"], "cleaned")
					self.assertEqual(
						[r["node"] for r in ok_res["removed"]],
						["SK_Hero:codeChunk12", "maya_secure_system_scriptNode", "codeExtractor"],
					)
					self.assertEqual([p["node"] for p in ok_res["protected"]], ["uiConfigurationScriptNode"])
					self.assertEqual(ok_res["dropped_connections"], 1)
					self.assertEqual(Path(ok_res["backup"]).read_bytes(), sample)
					cleaned = writable_ma.read_bytes()
					self.assertNotIn(b"maya_secure_system", cleaned)
					self.assertNotIn(b"codeExtractor", cleaned)
					self.assertNotIn(b"codeChunk12", cleaned)
					self.assertIn(b'connectAttr "Hero.tx" "Hero.ty";\r\n', cleaned)
					self.assertIn(b'createNode transform -n "Hero";\r\n\tsetAttr ".t" -type "double3" 1 2 3 ;\r\n', cleaned)
					self.assertIn(b'createNode script -n "uiConfigurationScriptNode";\r\n', cleaned)
					self.assertIn(b'createNode script -n "sceneConfigurationScriptNode";\r\n', cleaned)
			finally:
				readonly_ma.chmod(stat.S_IWRITE | stat.S_IREAD)

	def test_window_opens_with_qt(self):
		try:
			from PySide2 import QtCore, QtWidgets
		except ImportError:
			from PySide6 import QtCore, QtWidgets
		app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
		with tempfile.TemporaryDirectory() as tmp:
			base = Path(tmp)
			fake_mods, _ = _make_fake_maya(base / "maya", base / "maya/scripts", {}, qt_version=QtCore.qVersion())
			no_site = [str(_SCRIPTS_DIR)] + [p for p in sys.path if "site-packages" not in p.casefold()]
			with patch.object(sys, "path", no_site):
				with patch.dict(sys.modules, fake_mods):
					cv = self._import_fresh(fake_mods)
					dlg = cv.main()
					self.assertIsNotNone(dlg)
					self.assertTrue(dlg.isVisible())
					dlg.close()
					app.processEvents()


if __name__ == "__main__":
	unittest.main()
