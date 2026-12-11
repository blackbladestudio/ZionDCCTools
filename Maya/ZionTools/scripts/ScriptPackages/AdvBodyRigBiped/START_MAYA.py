"""Drag this file into a Maya viewport to open the BodyRig export panel."""
import importlib.util
import sys
from pathlib import Path

def launch():
    folder = Path(__file__).resolve().parent
    if str(folder) not in sys.path: sys.path.insert(0, str(folder))
    spec = importlib.util.spec_from_file_location('adv_bodyrig_export_ui', str(folder / 'export_adv_bodyrig.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.show()

def onMayaDroppedPythonFile(*args):
    return launch()

if __name__ == '__main__':
    launch()
