# -*- coding: utf-8 -*-
"""UE Tools > Execute Python Script. Keep all three .py files in the same directory."""

def launch_kawaii_bones():
    import importlib.util
    from pathlib import Path
    source = Path(__file__).with_name('maya_kawaii_bones.py')
    spec = importlib.util.spec_from_file_location('kawaii_bones_zion_12', source)
    receiver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(receiver)
    receiver.start(include_latest=True)


launch_kawaii_bones()
