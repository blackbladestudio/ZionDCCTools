"""Prepare a Maya child environment without the embedding application's DLL/Python paths."""
import os
from pathlib import Path

def maya_environment(mayapy,session,inherited=None):
    source=os.environ if inherited is None else inherited
    # Keep license, user, network and project variables. Remove host runtime overrides.
    dropped={'PATH','PYTHONHOME','PYTHONPATH','PYTHONSTARTUP','PYTHONUSERBASE','QT_PLUGIN_PATH',
        'QT_QPA_PLATFORM_PLUGIN_PATH','QML2_IMPORT_PATH','QML_IMPORT_PATH','MAYA_LOCATION',
        'MAYA_SCRIPT_PATH','MAYA_PLUG_IN_PATH','MAYA_MODULE_PATH','MAYA_PRESET_PATH',
        'MAYA_PACKAGE_PATH','MAYA_APP_DIR','MAYA_VERSION','MAYA_BIN_PATH','MAYA_RENDER_DESC_PATH',
        'XBMLANGPATH','MAYA_CUSTOM_TEMPLATE_PATH','MAYA_SHELF_PATH'}
    env={k:v for k,v in source.items() if k.upper() not in dropped}
    maya_bin=Path(mayapy).resolve().parent
    windows=Path(env.get('SystemRoot',env.get('WINDIR',r'C:\Windows')))
    env['PATH']=os.pathsep.join(str(p) for p in (maya_bin,windows/'System32',windows,windows/'System32'/'Wbem'))
    env['MAYA_LOCATION']=str(maya_bin.parent)
    env['MAYA_SKIP_USERSETUP_PY']='1'; env['PYTHONNOUSERSITE']='1'
    env['MAYA_APP_DIR']=str(Path(session).resolve()/'maya_app')
    return env
