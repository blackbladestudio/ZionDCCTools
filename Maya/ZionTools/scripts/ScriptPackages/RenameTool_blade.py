# -*- coding: utf-8 -*-
"""
骨骼批量重命名工具
按选择顺序将选中物体重命名为: <前缀>_<名称>_<后缀字母>_<编号>
例如: upbody_pelvis_A_01, upbody_pelvis_A_02 ...

- 前缀、名称改为下拉选项
- 后缀字母固定（由你自己填写），只递增数字编号
"""

import maya.cmds as cmds


# ---------- 选项配置 ----------
PREFIX_OPTIONS = ["upbody", "head", "arm", "downbody"]
NAME_OPTIONS   = ["pelvis", "chest", "clavicle_R","clavicle_L", "upperarm_R","upperarm_L", "hand_R","hand_L", "head",'calf_R','calf_L']


# ---------- 核心函数 ----------
def rename_selected(prefix="", name="", suffix="A",
                    start_num=1, padding=2):
    """
    按选择顺序批量重命名。
    命名格式: <prefix>_<name>_<suffix>_<Num>
    字母固定，只递增数字。

    :param prefix:   前缀
    :param name:     名称
    :param suffix:   后缀字母（固定，不自动变化）
    :param start_num: 起始编号
    :param padding:  编号补零位数
    """
    selection = cmds.ls(selection=True, long=False)
    if not selection:
        cmds.warning("未选择任何物体！")
        return []

    parts = [p for p in (prefix, name, suffix) if p and p.strip()]
    base = "_".join(parts) if parts else "obj"

    results = []
    num = start_num

    for obj in selection:
        new_name = "{}_{:0{pad}d}".format(base, num, pad=padding)

        if cmds.objExists(new_name) and new_name != obj:
            cmds.warning("名称已存在，跳过: {} -> {}".format(obj, new_name))
            num += 1
            continue

        try:
            renamed = cmds.rename(obj, new_name)
            results.append((obj, renamed))
            print("重命名: {} -> {}".format(obj, renamed))
        except Exception as e:
            cmds.warning("重命名失败 {}: {}".format(obj, e))
        num += 1

    return results


# ---------- UI ----------
def show_ui():
    win = "boneRenameWin"
    if cmds.window(win, exists=True):
        cmds.deleteUI(win)

    cmds.window(win, title="骨骼重命名工具", widthHeight=(360, 290))
    cmds.columnLayout(adjustableColumn=True, rowSpacing=6, columnOffset=("both", 10))

    cmds.text(label="格式: 前缀_名称_后缀字母_编号", align="left")
    cmds.text(label="字母固定，仅按选择顺序递增数字", align="left",
              font="smallObliqueLabelFont")
    cmds.separator(height=6, style="none")

    # 前缀下拉
    prefix_opt = cmds.optionMenuGrp(label="前缀", columnWidth2=(90, 200))
    for p in PREFIX_OPTIONS:
        cmds.menuItem(label=p)
    cmds.optionMenuGrp(prefix_opt, e=True, value=PREFIX_OPTIONS[0])

    # 名称下拉
    name_opt = cmds.optionMenuGrp(label="名称", columnWidth2=(90, 200))
    for n in NAME_OPTIONS:
        cmds.menuItem(label=n)
    cmds.optionMenuGrp(name_opt, e=True, value=NAME_OPTIONS[0])

    cmds.separator(height=6, style="none")

    # 后缀字母（固定，手动填写）
    suffix_fld = cmds.textFieldGrp(label="后缀字母", text="A", columnWidth2=(90, 80))
    start_fld  = cmds.intFieldGrp(label="起始编号", value1=1, columnWidth2=(90, 60))
    pad_fld    = cmds.intFieldGrp(label="补零位数", value1=2, columnWidth2=(90, 60))

    cmds.separator(height=10, style="none")

    def on_apply(*args):
        rename_selected(
            prefix=cmds.optionMenuGrp(prefix_opt, q=True, value=True),
            name=cmds.optionMenuGrp(name_opt, q=True, value=True),
            suffix=cmds.textFieldGrp(suffix_fld, q=True, text=True).strip(),
            start_num=cmds.intFieldGrp(start_fld, q=True, value1=True),
            padding=cmds.intFieldGrp(pad_fld, q=True, value1=True),
        )

    cmds.button(label="按选择顺序重命名", height=32, command=on_apply)
    cmds.showWindow(win)

