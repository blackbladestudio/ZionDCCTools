# -*- coding: utf-8 -*-
"""Zion Maya 工具集顶部菜单与状态栏图标入口。

统一注册顶部 ZionTools 菜单：
- 提供「打开 ZionTools 面板」入口，并在 Maya 状态栏放置 22x22 快捷图标；
- 原生工具（相机导出 / 布料 USD / Groom）统一收口在面板与「全部工具分类」子菜单中；
- 底部提供刷新清单与工具库切换入口。
"""
from functools import partial
import os
import sys

import maya.cmds as cmds
import maya.mel as mel

_SCRIPTS_DIR = os.path.dirname(os.path.realpath(__file__))
if _SCRIPTS_DIR not in sys.path:
	sys.path.insert(0, _SCRIPTS_DIR)

ZION_MENU_NAME = "ZionTools"
ZION_MENU_LABEL = "ZionTools"
_LEGACY_MENU_NAMES = ("ZeroTool", "ZionTool", "ZionTools", "ZionToolsMenu", "ProjectToolsMenu")


def get_zion_tools_module_path():
	"""返回当前已加载 ZionTools 模块的根目录。"""
	return cmds.getModulePath(moduleName="ZionTools")


def _import_toolbox():
	try:
		import Zion_ToolsMenu
		return Zion_ToolsMenu
	except Exception as exc:
		cmds.warning(u"[ZionTools] 加载工具箱菜单失败: %s" % exc)
		return None


def _build_toolbox_submenus(toolbox, parent_menu):
	toolbox.refresh_tool_index()
	all_menu = cmds.menuItem(
		ZION_MENU_NAME + "AllCategories",
		label=u"全部工具分类",
		parent=parent_menu,
		subMenu=True,
		tearOff=True,
	)
	for folder, section, tools in toolbox.GROUPS:
		category = cmds.menuItem(
			ZION_MENU_NAME + "Cat_" + folder,
			label=u"%s  (%d)" % (section, len(tools)),
			parent=all_menu,
			subMenu=True,
			tearOff=True,
		)
		for key, label in tools:
			cmds.menuItem(
				ZION_MENU_NAME + "_" + key,
				label=label,
				parent=category,
				command=partial(toolbox.run_tool, key),
			)


def init_zion_tool_menu():
	"""重建 Maya 主窗口顶部 ZionTools 菜单与状态栏快捷图标。"""
	if cmds.about(batch=True):
		return None

	for menu_name in _LEGACY_MENU_NAMES:
		if cmds.menu(menu_name, exists=True):
			cmds.deleteUI(menu_name, menu=True)

	maya_main_window = mel.eval("string $tempvar = $gMainWindow")
	menu = cmds.menu(ZION_MENU_NAME, label=ZION_MENU_LABEL, tearOff=True, parent=maya_main_window)

	toolbox = _import_toolbox()
	if toolbox is not None:
		icon_path = toolbox.get_small_icon_path()
		cmds.menuItem(
			"ZionToolsOpenItem",
			label=u"打开 ZionTools 面板",
			parent=menu,
			image=icon_path if os.path.isfile(icon_path) else "",
			command=toolbox.open_hh,
		)
		cmds.menuItem(divider=True, parent=menu)
		_build_toolbox_submenus(toolbox, menu)
		cmds.menuItem(divider=True, parent=menu)
		cmds.menuItem(label=u"刷新工具清单", parent=menu, command=toolbox.refresh_catalog)
		cmds.menuItem(label=u"连接已有工具库…", parent=menu, command=toolbox.connect_hh)
		cmds.menuItem(label=u"恢复内置默认工具库", parent=menu, command=toolbox.reset_hh)
		toolbox.install_status_button()

	cmds.setParent("..")
	try:
		if toolbox is not None and hasattr(toolbox, "zion_import_scope"):
			with toolbox.zion_import_scope():
				from Other import ZionClearVirus
				ZionClearVirus.install_auto_guard(run_now=True)
		else:
			from Other import ZionClearVirus
			ZionClearVirus.install_auto_guard(run_now=True)
	except Exception as exc:
		cmds.warning(u"[ZionTools] 启动病毒自动守护失败: %s" % exc)
	return menu


if __name__ == "__main__":
	init_zion_tool_menu()
	if not cmds.about(batch=True):
		try:
			import Zion_ToolsMenu
			with Zion_ToolsMenu.zion_import_scope():
				from Modeling import ZionHairCardSync
				ZionHairCardSync.install()
		except Exception as exc:
			cmds.warning(u"[ZionTools] 启动发片场景联动失败: %s" % exc)
