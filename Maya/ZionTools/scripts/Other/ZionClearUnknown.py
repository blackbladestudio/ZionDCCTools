from importlib import reload
import ScriptPackages.clearUnknown as clear
reload(clear)
def main():
	clear._clearUnknown()