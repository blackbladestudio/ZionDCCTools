from importlib import reload
from ScriptPackages import load_weapon
reload(load_weapon)
def main():
    weapon = load_weapon.loadWeapon_dialog()
    weapon.show()
