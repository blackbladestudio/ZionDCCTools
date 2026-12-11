# -*- coding: utf-8 -*-
"""
Maya蒙皮权重影响数检查工具
功能：检查选中模型所有顶点的蒙皮影响数量，并列出超出设定范围的顶点
"""

import maya.cmds as cmds
from maya import OpenMayaUI as omui
from Zion_Qt import QtWidgets, QtCore, wrapInstance

def get_maya_main_window():
    """获取Maya主窗口句柄"""
    main_window_ptr = omui.MQtUtil.mainWindow()
    return wrapInstance(int(main_window_ptr), QtWidgets.QWidget) if main_window_ptr else None

def get_skin_cluster(mesh):
    """获取模型关联的蒙皮节点"""
    # 方法1：通过连接查找
    skin_clusters = cmds.ls(cmds.listHistory(mesh), type='skinCluster')
    if skin_clusters:
        return skin_clusters[0]
    
    # 方法2：通过变形器查找
    deformers = cmds.ls(cmds.listHistory(mesh), type='geometryFilter')
    for deformer in deformers:
        if cmds.nodeType(deformer) == 'skinCluster':
            return deformer
    
    return None

class SkinInfluenceCheckerUI(QtWidgets.QDialog):
    """蒙皮影响数检查工具界面"""
    
    WINDOW_NAME = "SkinInfluenceChecker"
    
    def __init__(self, parent=None):
        super(SkinInfluenceCheckerUI, self).__init__(parent or get_maya_main_window())
        self.setWindowTitle("蒙皮权重影响数检查工具")
        self.setMinimumWidth(500)
        self.setMinimumHeight(550)
        self.setObjectName(self.WINDOW_NAME)
        
        # 存储检查结果
        self.problem_vertices = []
        self.current_mesh = None
        self.skin_cluster = None
        
        self._create_ui()
        self._create_connections()
        
    def _create_ui(self):
        """创建UI界面"""
        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setSpacing(10)
        
        # ---- 说明区域 ----
        info_label = QtWidgets.QLabel("检查选中模型所有顶点的蒙皮影响数量")
        info_label.setStyleSheet("font-weight: bold; font-size: 12px; color: #333;")
        main_layout.addWidget(info_label)
        
        # ---- 模型信息区域 ----
        model_group = QtWidgets.QGroupBox("模型信息")
        model_layout = QtWidgets.QHBoxLayout(model_group)
        
        self.model_name_label = QtWidgets.QLabel("未选择模型")
        self.model_name_label.setStyleSheet("color: gray;")
        self.vertex_count_label = QtWidgets.QLabel("顶点数: 0")
        
        model_layout.addWidget(self.model_name_label)
        model_layout.addStretch()
        model_layout.addWidget(self.vertex_count_label)
        
        main_layout.addWidget(model_group)
        
        # ---- 阈值设置区域 ----
        threshold_group = QtWidgets.QGroupBox("影响数量阈值设置")
        threshold_layout = QtWidgets.QVBoxLayout(threshold_group)
        
        # 滑块和数值显示
        slider_layout = QtWidgets.QHBoxLayout()
        slider_layout.addWidget(QtWidgets.QLabel("最大影响数:"))
        
        self.max_influences_spinbox = QtWidgets.QSpinBox()
        self.max_influences_spinbox.setRange(1, 8)
        self.max_influences_spinbox.setValue(4)
        self.max_influences_spinbox.setFixedWidth(60)
        slider_layout.addWidget(self.max_influences_spinbox)
        
        self.max_influences_slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.max_influences_slider.setRange(1, 8)
        self.max_influences_slider.setValue(4)
        self.max_influences_slider.setTickPosition(QtWidgets.QSlider.TicksBelow)
        self.max_influences_slider.setTickInterval(1)
        slider_layout.addWidget(self.max_influences_slider)
        
        threshold_layout.addLayout(slider_layout)
        
        # 阈值说明
        desc_label = QtWidgets.QLabel("提示：影响数超过此值的顶点将被标记为问题顶点")
        desc_label.setStyleSheet("color: #666; font-size: 10px;")
        threshold_layout.addWidget(desc_label)
        
        main_layout.addWidget(threshold_group)
        
        # ---- 操作按钮 ----
        button_layout = QtWidgets.QHBoxLayout()
        
        self.check_btn = QtWidgets.QPushButton("🔍 检查当前模型")
        self.check_btn.setMinimumHeight(35)
        self.check_btn.setStyleSheet("""
            QPushButton {
                background-color: #4CAF50;
                color: white;
                font-weight: bold;
                border-radius: 4px;
                padding: 5px;
            }
            QPushButton:hover {
                background-color: #45a049;
            }
            QPushButton:pressed {
                background-color: #3d8b40;
            }
        """)
        button_layout.addWidget(self.check_btn)
        
        self.select_btn = QtWidgets.QPushButton("选择问题顶点")
        self.select_btn.setEnabled(False)
        self.select_btn.setMinimumHeight(35)
        button_layout.addWidget(self.select_btn)
        
        self.clear_btn = QtWidgets.QPushButton("清除高亮")
        self.clear_btn.setEnabled(False)
        self.clear_btn.setMinimumHeight(35)
        button_layout.addWidget(self.clear_btn)
        
        main_layout.addLayout(button_layout)
        
        # ---- 结果显示区域 ----
        result_group = QtWidgets.QGroupBox("检查结果")
        result_layout = QtWidgets.QVBoxLayout(result_group)
        
        # 统计信息
        stats_layout = QtWidgets.QHBoxLayout()
        self.total_vertices_label = QtWidgets.QLabel("总顶点数: -")
        self.problem_count_label = QtWidgets.QLabel("问题顶点: -")
        self.problem_count_label.setStyleSheet("color: #d32f2f; font-weight: bold;")
        stats_layout.addWidget(self.total_vertices_label)
        stats_layout.addStretch()
        stats_layout.addWidget(self.problem_count_label)
        result_layout.addLayout(stats_layout)
        
        # 分隔线
        line = QtWidgets.QFrame()
        line.setFrameShape(QtWidgets.QFrame.HLine)
        line.setFrameShadow(QtWidgets.QFrame.Sunken)
        result_layout.addWidget(line)
        
        # 顶点列表
        self.result_list = QtWidgets.QListWidget()
        self.result_list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.result_list.setStyleSheet("""
            QListWidget::item:selected {
                background-color: #3daee9;
                color: white;
            }
            QListWidget::item:hover {
                background-color: #e3f2fd;
            }
        """)
        result_layout.addWidget(self.result_list)
        
        # 列表操作按钮
        list_btn_layout = QtWidgets.QHBoxLayout()
        
        self.select_list_btn = QtWidgets.QPushButton("选择列表顶点")
        self.select_list_btn.setEnabled(False)
        list_btn_layout.addWidget(self.select_list_btn)
        
        self.select_invert_btn = QtWidgets.QPushButton("反选列表")
        self.select_invert_btn.setEnabled(False)
        list_btn_layout.addWidget(self.select_invert_btn)
        
        self.export_btn = QtWidgets.QPushButton("导出报告")
        self.export_btn.setEnabled(False)
        list_btn_layout.addWidget(self.export_btn)
        
        result_layout.addLayout(list_btn_layout)
        
        main_layout.addWidget(result_group)
        
        # ---- 底部提示 ----
        tip_label = QtWidgets.QLabel("💡 双击列表项可在视口中选中该顶点")
        tip_label.setStyleSheet("color: #666; font-size: 9px; font-style: italic;")
        main_layout.addWidget(tip_label)
        
    def _create_connections(self):
        """创建信号连接"""
        self.check_btn.clicked.connect(self.check_influences)
        self.select_btn.clicked.connect(self.select_problem_vertices)
        self.clear_btn.clicked.connect(self.clear_selection)
        self.select_list_btn.clicked.connect(self.select_list_items)
        self.select_invert_btn.clicked.connect(self.invert_list_selection)
        self.export_btn.clicked.connect(self.export_result)
        self.max_influences_slider.valueChanged.connect(self.max_influences_spinbox.setValue)
        self.max_influences_spinbox.valueChanged.connect(self.max_influences_slider.setValue)
        self.result_list.itemDoubleClicked.connect(self.select_vertex_in_viewport)
        
    def check_influences(self):
        """执行检查"""
        # 清空之前的结果
        self.result_list.clear()
        self.problem_vertices = []
        self.select_btn.setEnabled(False)
        self.clear_btn.setEnabled(False)
        self.select_list_btn.setEnabled(False)
        self.select_invert_btn.setEnabled(False)
        self.export_btn.setEnabled(False)
        self.problem_count_label.setText("问题顶点: -")
        
        # 获取选中对象
        sel = cmds.ls(sl=True, type='transform')
        if not sel:
            cmds.warning("请先选中一个模型！")
            return
        
        mesh = sel[0]
        self.current_mesh = mesh
        
        # 更新模型信息
        self.model_name_label.setText(mesh)
        self.model_name_label.setStyleSheet("color: #1976D2; font-weight: bold;")
        
        # 检查是否有蒙皮
        self.skin_cluster = get_skin_cluster(mesh)
        if not self.skin_cluster:
            cmds.warning(f"模型 '{mesh}' 没有绑定蒙皮！")
            self.vertex_count_label.setText("顶点数: 0 (无蒙皮)")
            self.total_vertices_label.setText("总顶点数: -")
            return
        
        # 获取最大影响数
        max_influences = self.max_influences_spinbox.value()
        
        # 获取顶点数
        vert_count = cmds.polyEvaluate(mesh, vertex=True)
        self.vertex_count_label.setText(f"顶点数: {vert_count}")
        self.total_vertices_label.setText(f"总顶点数: {vert_count}")
        
        # 检查每个顶点
        cmds.select(clear=True)
        problem_list = []
        
        # 显示进度
        cmds.progressWindow(
            title='检查蒙皮权重', 
            progress=0, 
            status='正在检查顶点...', 
            isInterruptable=True
        )
        
        try:
            for i in range(vert_count):
                # 检查是否取消
                if cmds.progressWindow(query=True, isCancelled=True):
                    break
                    
                vertex = f"{mesh}.vtx[{i}]"
                
                try:
                    # 查询权重
                    weights = cmds.skinPercent(
                        self.skin_cluster, 
                        vertex, 
                        query=True, 
                        value=True
                    )
                    
                    # 统计非零影响数
                    influence_count = sum(1 for w in weights if w > 0.0001)
                    
                    if influence_count > max_influences:
                        problem_list.append({
                            'vertex': vertex,
                            'index': i,
                            'count': influence_count
                        })
                        cmds.select(vertex, add=True)
                except:
                    # 跳过可能有问题的顶点
                    pass
                
                # 更新进度
                if i % 50 == 0 or i == vert_count - 1:
                    progress_val = int((i / float(vert_count)) * 100) if vert_count > 0 else 0
                    cmds.progressWindow(
                        edit=True, 
                        progress=progress_val, 
                        status=f'检查顶点 {i+1}/{vert_count}'
                    )
                    
        finally:
            cmds.progressWindow(endProgress=True)
        
        self.problem_vertices = problem_list
        
        # 更新结果显示
        problem_count = len(problem_list)
        self.problem_count_label.setText(f"问题顶点: {problem_count}")
        
        if problem_count > 0:
            self.problem_count_label.setStyleSheet("color: #d32f2f; font-weight: bold;")
            self.select_btn.setEnabled(True)
            self.clear_btn.setEnabled(True)
            self.select_list_btn.setEnabled(True)
            self.select_invert_btn.setEnabled(True)
            self.export_btn.setEnabled(True)
            
            # 填充列表
            for item in problem_list:
                list_item = QtWidgets.QListWidgetItem(
                    f"{item['vertex']}  [影响数: {item['count']}]"
                )
                list_item.setData(QtCore.Qt.UserRole, item['vertex'])
                self.result_list.addItem(list_item)
            
            cmds.warning(f"发现 {problem_count} 个顶点的影响数超过 {max_influences}！")
        else:
            self.problem_count_label.setStyleSheet("color: #4CAF50; font-weight: bold;")
            cmds.confirmDialog(
                title='检查完成',
                message=f'所有顶点的影响数均未超过 {max_influences}！',
                button=['确定']
            )
    
    def select_problem_vertices(self):
        """在视口中选中所有问题顶点"""
        if self.problem_vertices:
            cmds.select(clear=True)
            for item in self.problem_vertices:
                cmds.select(item['vertex'], add=True)
            cmds.warning(f"已选中 {len(self.problem_vertices)} 个问题顶点")
    
    def select_vertex_in_viewport(self, item):
        """双击列表项在视口中选中该顶点"""
        vertex = item.data(QtCore.Qt.UserRole)
        if vertex and cmds.objExists(vertex):
            cmds.select(vertex, replace=True)
            # 在视口中聚焦
            cmds.viewFit(vertex)
    
    def select_list_items(self):
        """选中列表中选中的顶点"""
        selected_items = self.result_list.selectedItems()
        if selected_items:
            cmds.select(clear=True)
            for item in selected_items:
                vertex = item.data(QtCore.Qt.UserRole)
                if vertex and cmds.objExists(vertex):
                    cmds.select(vertex, add=True)
            cmds.warning(f"已选中 {len(selected_items)} 个顶点")
    
    def invert_list_selection(self):
        """反选列表选择"""
        total = self.result_list.count()
        for i in range(total):
            item = self.result_list.item(i)
            item.setSelected(not item.isSelected())
    
    def clear_selection(self):
        """清除所有选择"""
        cmds.select(clear=True)
        self.result_list.clearSelection()
        cmds.warning("已清除所有选择")
    
    def export_result(self):
        """导出结果到文本文件"""
        if not self.problem_vertices:
            return
        
        file_path = cmds.fileDialog2(
            dialogStyle=2,
            fileMode=0,
            caption='保存检查结果',
            fileFilter='文本文件 (*.txt)'
        )
        
        if file_path:
            try:
                with open(file_path[0], 'w', encoding='utf-8') as f:
                    f.write("="*60 + "\n")
                    f.write("蒙皮权重影响数检查报告\n")
                    f.write("="*60 + "\n")
                    f.write(f"检查时间: {cmds.date()}\n")
                    f.write(f"模型名称: {self.current_mesh}\n")
                    f.write(f"蒙皮节点: {self.skin_cluster}\n")
                    f.write(f"最大影响数阈值: {self.max_influences_spinbox.value()}\n")
                    f.write(f"问题顶点总数: {len(self.problem_vertices)}\n")
                    f.write("-"*60 + "\n\n")
                    
                    f.write("顶点列表:\n")
                    f.write("-"*60 + "\n")
                    for i, item in enumerate(self.problem_vertices, 1):
                        f.write(f"{i:4d}. {item['vertex']}  [影响数: {item['count']}]\n")
                    
                    f.write("\n" + "="*60 + "\n")
                    f.write("报告结束\n")
                
                cmds.confirmDialog(
                    title='导出成功',
                    message=f'结果已保存到:\n{file_path[0]}',
                    button=['确定']
                )
            except Exception as e:
                cmds.error(f"导出失败: {str(e)}")

def show_ui():
    """显示UI"""
    # 关闭已存在的窗口
    for widget in QtWidgets.QApplication.topLevelWidgets():
        if widget.objectName() == SkinInfluenceCheckerUI.WINDOW_NAME:
            widget.close()
            widget.deleteLater()
    
    # 创建新窗口
    ui = SkinInfluenceCheckerUI()
    ui.show()
    return ui

