# -*- coding: utf-8 -*-
"""Zion_Tools > Rigging > ADV BodyRig -> Biped exporter."""
import importlib.util
import sys
from pathlib import Path

def main():
    folder=Path(__file__).resolve().parents[1]/'ScriptPackages/AdvBodyRigBiped'
    spec=importlib.util.spec_from_file_location('wyk_adv_bodyrig_launcher',str(folder/'START_MAYA.py'))
    module=importlib.util.module_from_spec(spec)
    sys.modules[spec.name]=module
    spec.loader.exec_module(module)
    return module.launch()
