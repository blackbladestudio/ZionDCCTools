# -*- coding: utf-8 -*-
"""
SkirtWeightBalancer - 裙子权重均匀化插件
功能：检测裙子上顶点间距不均匀的位置，通过权重处理使其均匀
容差：0.1cm（可调，绝对下限）+ 20% 相对容差
支持：只平滑当前选中的顶点
"""

import maya.cmds as cmds
import maya.api.OpenMaya as om2
import maya.api.OpenMayaAnim as oma2


class SkirtWeightBalancer(object):
    def __init__(self, skirt_mesh, tolerance_cm=0.1):
        self.mesh = skirt_mesh
        self.tolerance = tolerance_cm * 0.01  # 米
        self.dag_path = None
        self.mesh_fn = None
        self.skin_cluster = None

    def _init_mesh(self):
        sel = om2.MSelectionList()
        sel.add(self.mesh)
        self.dag_path = sel.getDagPath(0)
        self.mesh_fn = om2.MFnMesh(self.dag_path)

        history = cmds.listHistory(self.mesh, pruneDagObjects=True) or []
        skins = cmds.ls(history, type="skinCluster") or []
        if not skins:
            raise RuntimeError("网格 %s 上找不到 skinCluster！" % self.mesh)
        self.skin_cluster = skins[0]

    def _get_world_points(self):
        points = self.mesh_fn.getPoints(om2.MSpace.kWorld)
        return [om2.MVector(p) for p in points]

    def _build_adjacency(self):
        adj = {}
        num_edges = self.mesh_fn.numEdges
        for e in range(num_edges):
            v0, v1 = self.mesh_fn.getEdgeVertices(e)
            adj.setdefault(v0, set()).add(v1)
            adj.setdefault(v1, set()).add(v0)
        return adj

    # ------------------------------------------------------------------
    # 不均匀检测：相对容差 + 绝对下限
    # ------------------------------------------------------------------
    def _find_uneven_vertices(self, points, adjacency):
        uneven = set()
        edge_lengths = {}

        for v, nbrs in adjacency.items():
            for n in nbrs:
                key = (min(v, n), max(v, n))
                if key not in edge_lengths:
                    edge_lengths[key] = (points[v] - points[n]).length()

        rel_tol = 0.20
        abs_min = self.tolerance

        for v, nbrs in adjacency.items():
            if not nbrs:
                continue
            lengths = [edge_lengths[(min(v, n), max(v, n))] for n in nbrs]
            avg_len = sum(lengths) / len(lengths)

            max_dev = max(abs(l - avg_len) for l in lengths)
            if max_dev > abs_min and max_dev > avg_len * rel_tol:
                uneven.add(v)
                continue

            neighbor_avgs = []
            for n in nbrs:
                nnbrs = adjacency[n]
                if len(nnbrs) < 2:
                    continue
                nlens = []
                for nn in nnbrs:
                    if nn == v:
                        continue
                    nlens.append(edge_lengths[(min(n, nn), max(n, nn))])
                if nlens:
                    neighbor_avgs.append(sum(nlens) / len(nlens))

            if neighbor_avgs:
                local_ref = sum(neighbor_avgs) / len(neighbor_avgs)
                diff = abs(avg_len - local_ref)
                if diff > abs_min and diff > local_ref * rel_tol:
                    uneven.add(v)

        return uneven, edge_lengths

    def _get_influence_joints(self):
        infl = cmds.skinCluster(self.skin_cluster, q=True, influence=True) or []
        return infl

    def _read_weights(self):
        infl = self._get_influence_joints()
        num_verts = self.mesh_fn.numVertices

        sel = om2.MSelectionList()
        sel.add(self.skin_cluster)
        skin_fn = oma2.MFnSkinCluster(sel.getDependNode(0))

        comp_fn = om2.MFnSingleIndexedComponent()
        comp_obj = comp_fn.create(om2.MFn.kMeshVertComponent)
        comp_fn.addElements(list(range(num_verts)))

        flat_weights, inf_count = skin_fn.getWeights(self.dag_path, comp_obj)

        weights = []
        for v in range(num_verts):
            start = v * inf_count
            end = start + inf_count
            weights.append(list(flat_weights[start:end]))

        return infl, weights

    def _read_weights_for_verts(self, vidx_list):
        infl = self._get_influence_joints()
        sel = om2.MSelectionList()
        sel.add(self.skin_cluster)
        skin_fn = oma2.MFnSkinCluster(sel.getDependNode(0))

        comp_fn = om2.MFnSingleIndexedComponent()
        comp_obj = comp_fn.create(om2.MFn.kMeshVertComponent)
        comp_fn.addElements(vidx_list)

        flat_weights, inf_count = skin_fn.getWeights(self.dag_path, comp_obj)

        result = {}
        for i, v in enumerate(vidx_list):
            start = i * inf_count
            end = start + inf_count
            result[v] = list(flat_weights[start:end])

        return infl, result

    def _write_weights(self, infl, weights):
        sel = om2.MSelectionList()
        sel.add(self.skin_cluster)
        skin_fn = oma2.MFnSkinCluster(sel.getDependNode(0))

        num_verts = len(weights)
        num_infl = len(infl)

        infl_mobjs = skin_fn.influenceObjects()
        infl_indices = om2.MIntArray()
        for mobj in infl_mobjs:
            infl_indices.append(skin_fn.indexForInfluenceObject(mobj))

        flat_values = om2.MDoubleArray()
        for v in range(num_verts):
            w = weights[v]
            total = sum(w)
            if total <= 1e-8:
                w = [0.0] * num_infl
                w[0] = 1.0
            else:
                w = [x / total for x in w]
            for val in w:
                flat_values.append(val)

        comp_fn = om2.MFnSingleIndexedComponent()
        comp_obj = comp_fn.create(om2.MFn.kMeshVertComponent)
        comp_fn.addElements(list(range(num_verts)))

        skin_fn.setWeights(self.dag_path, comp_obj, infl_indices,
                           flat_values, normalize=True)

    def _write_weights_for_verts(self, infl, weight_map):
        if not weight_map:
            return

        sel = om2.MSelectionList()
        sel.add(self.skin_cluster)
        skin_fn = oma2.MFnSkinCluster(sel.getDependNode(0))

        num_infl = len(infl)
        infl_mobjs = skin_fn.influenceObjects()
        infl_indices = om2.MIntArray()
        for mobj in infl_mobjs:
            infl_indices.append(skin_fn.indexForInfluenceObject(mobj))

        vids = sorted(weight_map.keys())
        flat_values = om2.MDoubleArray()
        for v in vids:
            w = weight_map[v]
            total = sum(w)
            if total <= 1e-8:
                w = [0.0] * num_infl
                w[0] = 1.0
            else:
                w = [x / total for x in w]
            for val in w:
                flat_values.append(val)

        comp_fn = om2.MFnSingleIndexedComponent()
        comp_obj = comp_fn.create(om2.MFn.kMeshVertComponent)
        comp_fn.addElements(vids)

        skin_fn.setWeights(self.dag_path, comp_obj, infl_indices,
                           flat_values, normalize=True)

    def _smooth_weights(self, weights, adjacency, uneven, points):
        num_infl = len(weights[0]) if weights else 0
        if num_infl == 0:
            return weights

        iterations = 3
        new_weights = [list(w) for w in weights]

        process_set = set(uneven)
        for v in uneven:
            process_set.update(adjacency.get(v, ()))

        for _ in range(iterations):
            delta = {}
            for v in process_set:
                nbrs = adjacency.get(v)
                if not nbrs:
                    continue
                avg = [0.0] * num_infl
                cnt = 0
                for n in nbrs:
                    wn = new_weights[n]
                    for i in range(num_infl):
                        avg[i] += wn[i]
                    cnt += 1
                avg = [a / cnt for a in avg]

                blend = 0.8 if v in uneven else 0.3

                delta.setdefault(v, [0.0] * num_infl)
                for i in range(num_infl):
                    delta[v][i] = (avg[i] - new_weights[v][i]) * blend

            for v, d in delta.items():
                w = new_weights[v]
                for i in range(num_infl):
                    w[i] += d[i]
                total = sum(w)
                if total > 1e-8:
                    new_weights[v] = [x / total for x in w]

        return new_weights

    def _smooth_weights_selected(self, infl, target_vids, adjacency):
        num_infl = len(infl)
        if num_infl == 0 or not target_vids:
            return {}

        needed = set(target_vids)
        for v in target_vids:
            needed.update(adjacency.get(v, ()))
        needed = sorted(needed)

        _, weight_map = self._read_weights_for_verts(needed)

        target_set = set(target_vids)
        work = {v: list(weight_map.get(v, [0.0] * num_infl)) for v in needed}

        iterations = 3
        for _ in range(iterations):
            new_target = {}
            for v in target_set:
                nbrs = adjacency.get(v)
                if not nbrs:
                    continue
                avg = [0.0] * num_infl
                cnt = 0
                for n in nbrs:
                    wn = work.get(n)
                    if wn is None:
                        continue
                    for i in range(num_infl):
                        avg[i] += wn[i]
                    cnt += 1
                if cnt == 0:
                    continue
                avg = [a / cnt for a in avg]

                blend = 0.8
                cur = work[v]
                w = [cur[i] + (avg[i] - cur[i]) * blend for i in range(num_infl)]
                total = sum(w)
                if total > 1e-8:
                    w = [x / total for x in w]
                new_target[v] = w

            work.update(new_target)

        return {v: work[v] for v in target_vids}

    def run(self, smooth=True, target_verts=None):
        self._init_mesh()
        points = self._get_world_points()
        adjacency = self._build_adjacency()

        if target_verts:
            if not smooth:
                return sorted(target_verts)
            infl = self._get_influence_joints()
            result = self._smooth_weights_selected(infl, target_verts, adjacency)
            if result:
                self._write_weights_for_verts(infl, result)
            print("选中点平滑完成，处理顶点: %d" % len(result))
            return sorted(result.keys())

        uneven, edge_lengths = self._find_uneven_vertices(points, adjacency)
        print("检测到不均匀顶点数: %d / %d" % (len(uneven), len(points)))

        if not uneven:
            print("裙子顶点分布均匀，无需处理。")
            return []

        if not smooth:
            return sorted(uneven)

        infl, weights = self._read_weights()
        if not weights:
            raise RuntimeError("读取权重失败。")

        new_weights = self._smooth_weights(weights, adjacency, uneven, points)
        self._write_weights(infl, new_weights)

        print("权重平滑完成，处理顶点: %d" % len(uneven))
        return sorted(uneven)


# ======================================================================
# 获取当前选中的顶点索引
# ======================================================================
def get_selected_vertex_indices(mesh):
    sel = cmds.ls(selection=True, flatten=True) or []
    result = []
    mesh_short = mesh.split("|")[-1]
    for s in sel:
        if ".vtx[" not in s:
            continue
        obj_part, comp_part = s.split(".")
        if obj_part != mesh and obj_part.split("|")[-1] != mesh_short:
            continue
        idx_str = comp_part[comp_part.find("[") + 1:comp_part.find("]")]
        try:
            result.append(int(idx_str))
        except ValueError:
            continue
    return sorted(set(result))


# ======================================================================
# UI
# ======================================================================
def show_ui():
    win_name = "SkirtWeightBalancerUI"
    if cmds.window(win_name, exists=True):
        cmds.deleteUI(win_name)

    cmds.window(win_name, title="裙子权重均匀化", widthHeight=(340, 240))
    cmds.columnLayout(adjustableColumn=True, rowSpacing=6,
                      columnOffset=("both", 10))

    cmds.text(label="选择裙子网格，点击计算", align="left")
    cmds.textFieldButtonGrp(
        "skirtMeshField", label="裙子网格", text="", buttonLabel="<<选取",
        buttonCommand=lambda: _pick_mesh()
    )
    cmds.floatFieldGrp("tolField", label="容差(cm)", value1=0.1, precision=3)

    cmds.separator(h=6)
    cmds.text(label="平滑模式：", align="left")
    cmds.radioCollection("smoothModeRC")
    cmds.radioButton("modeAllRB", label="全部不均匀点", select=True,
                     onCommand=lambda x: _on_mode_change())
    cmds.radioButton("modeSelRB", label="仅选中顶点（只改选中点）",
                     onCommand=lambda x: _on_mode_change())
    cmds.separator(h=6)

    cmds.button(label="① 检测不均匀点", height=30,
                command=lambda x: _do_detect())
    cmds.button(label="② 计算并平滑权重", height=30,
                command=lambda x: _do_smooth())

    cmds.separator(h=8)
    cmds.text("hintText",
              label="提示：先检测->再平滑；\n"
                    "仅选中模式需先选好顶点再点②。",
              align="left", font="smallObliqueLabelFont")

    cmds.showWindow(win_name)


def _on_mode_change():
    mode = cmds.radioCollection("smoothModeRC", q=True, select=True)
    if mode == "modeSelRB":
        cmds.text("hintText", e=True,
                  label="提示：先在视口选好顶点，再点②只平滑选中点。")
    else:
        cmds.text("hintText", e=True,
                  label="提示：先检测->再平滑；\n"
                        "仅选中模式需先选好顶点再点②。")


def _pick_mesh():
    sel = cmds.ls(selection=True, type="transform")
    if sel:
        cmds.textFieldButtonGrp("skirtMeshField", e=True, text=sel[0])


def _get_params():
    mesh = cmds.textFieldButtonGrp("skirtMeshField", q=True, text=True)
    tol = cmds.floatFieldGrp("tolField", q=True, value1=True)
    if not mesh or not cmds.objExists(mesh):
        cmds.error("请先选择裙子网格！")
    return mesh, tol


def _get_mode():
    return cmds.radioCollection("smoothModeRC", q=True, select=True)


def _do_detect():
    mesh, tol = _get_params()
    bal = SkirtWeightBalancer(mesh, tol)
    uneven = bal.run(smooth=False)
    cmds.inViewMessage(
        amg="检测到 <hl>%d</hl> 个不均匀顶点" % len(uneven),
        pos="topCenter", fade=True
    )


def _do_smooth():
    mesh, tol = _get_params()
    bal = SkirtWeightBalancer(mesh, tol)

    if _get_mode() == "modeSelRB":
        vids = get_selected_vertex_indices(mesh)
        if not vids:
            cmds.warning("当前没有选中 %s 的顶点，请先选择要平滑的顶点。" % mesh)
            return
        result = bal.run(smooth=True, target_verts=vids)
        cmds.inViewMessage(
            amg="选中点平滑完成，处理 <hl>%d</hl> 个顶点" % len(result),
            pos="topCenter", fade=True
        )
    else:
        uneven = bal.run(smooth=True)
        cmds.inViewMessage(
            amg="权重平滑完成，处理 <hl>%d</hl> 个顶点" % len(uneven),
            pos="topCenter", fade=True
        )


def main():
    return show_ui()


if __name__ == "__main__":
    main()
