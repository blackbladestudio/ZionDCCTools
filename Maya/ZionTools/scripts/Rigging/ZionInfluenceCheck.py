from importlib import reload
import ScriptPackages.InfulenceCheck as Rig
reload(Rig)
def main():
	Rig.show_ui()