# -*- coding: utf-8 -*-
"""Launch the local Asset Hive application; its assets are not bundled."""
import json
import os
from pathlib import Path
import subprocess
from maya import cmds

def _config_path():
    # 配置写入用户可写数据目录，避免向 P4 只读工作区写入 .asset_hive.json
    from Zion_ToolsMenu import get_user_data_dir
    return get_user_data_dir()/'.asset_hive.json'


def find_executable():
    config=_config_path()
    candidates=[os.environ.get('ASSET_HIVE_EXE','')]
    if config.is_file():
        try:candidates.append(json.loads(config.read_text(encoding='utf-8')).get('executable',''))
        except (ValueError,OSError):pass
    candidates.extend((
        str(Path(os.environ.get('ProgramFiles','C:/Program Files'))/'AssetHive/AssetHive.exe'),
        str(Path(os.environ.get('LOCALAPPDATA',''))/'Programs/AssetHive/AssetHive.exe'),
        str(Path(os.environ.get('ProgramFiles(x86)','C:/Program Files (x86)'))/'AssetHive/AssetHive.exe')))
    return next((Path(p).resolve() for p in candidates if p and Path(p).is_file()),None)


def main():
    executable=find_executable()
    if executable is None:
        if cmds.about(batch=True):
            raise OSError('本机未安装 Asset Hive；请安装后选择 AssetHive.exe。')
        selected=cmds.fileDialog2(fileMode=1,dialogStyle=2,caption='选择本机 AssetHive.exe',fileFilter='Asset Hive (AssetHive.exe)') or []
        if not selected:return None
        executable=Path(selected[0]).resolve()
        if executable.name.casefold()!='assethive.exe' or not executable.is_file():
            raise ValueError('请选择 AssetHive.exe。')
        from Zion_ToolsMenu import _write_text
        _write_text(_config_path(),json.dumps({'executable':str(executable)},ensure_ascii=False))
    return subprocess.Popen([str(executable)],cwd=str(executable.parent),shell=False)
