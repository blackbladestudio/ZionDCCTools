# -*- coding: utf-8 -*-
"""Register ZionTools actions in the native HH_TOOLS V1.61 SQLite catalog."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
import stat
from uuid import NAMESPACE_URL, uuid5

CATALOG = Path('files/deploy/database.db')
MARKER = '# Zion_Tools HH adapter: '
CATEGORY = {
    'Model': ('C2EFF09F-1F34-4152-BF40-0C1CC41416CF', '模型', 'Tools_28.png'),
    'Animation': ('3C3DB993-6C76-4EA9-8DD2-55A23C545F78', '动画', 'Tools_03.png'),
    'Rigging': ('44461F90-7FF9-4DAC-9B41-6A5F22734FA3', '绑定', 'Tools_10.png'),
    'Render': ('A6E449A0-5537-470A-9885-79CC1C200298', '渲染', 'Tools_09.png'),
    'Others': ('BBE5C328-1572-433E-8F9F-96A91AC824DE', '其他', 'Tools_01.png'),
}


def is_framework(path):
    return ((path / 'tools').is_dir() and (path / CATALOG).is_file()
            and ((path / 'prefs/scripts/HAHACreateMenuItem.mel').is_file()
                 or (path / 'prefs/scripts/ZionFrameworkBridge.mel').is_file()))


def _wrapper_filename(key, label):
    return '{} {}.py'.format(key, label.replace(' / ', '－'))


def _uuid(key):
    return str(uuid5(NAMESPACE_URL, 'https://ziontools.local/hh/tool/' + key)).upper()


def _normalize(path):
    return str(path or '').replace('\\', '/').casefold()


def _backup(database, root, backup_dir):
    backup_dir.mkdir(parents=True, exist_ok=True)
    path_id = sha256(root.as_posix().casefold().encode('utf-8')).hexdigest()[:16]
    path = backup_dir / ('HH_database_before_ZionTools_' + path_id + '.db')
    if path.exists():
        return
    tmp = path.with_suffix('.pending')
    try:
        with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=5)) as src:
            with closing(sqlite3.connect(str(tmp))) as dst:
                src.backup(dst)
        tmp.replace(path)
    finally:
        if tmp.exists():
            tmp.unlink()


def _category(connection, folder):
    uuid, label, icon = CATEGORY[folder]
    rows = list(connection.execute('SELECT uuid,objectName FROM ToolBox_Info ORDER BY rowid'))
    for current, name in rows:
        if current and str(current).casefold() == uuid.casefold():
            return current
    for current, name in rows:
        if current and str(name).casefold() in (folder.casefold(), label.casefold()):
            return current
    connection.execute('INSERT INTO ToolBox_Info(uuid,objectName,iconsFile) VALUES (?,?,?)',
                       (uuid, label, 'prefs/icons/' + icon))
    return uuid


def integrate(root, groups, backup_dir, write_text, tool_options=None):
    root = root.resolve()
    tool_options = tool_options or {}
    database = root / CATALOG
    if not is_framework(root) or database.resolve().parent != root / 'files/deploy':
        raise OSError('未找到可写入的 HH_TOOLS V1.61 面板清单：{}'.format(database))
    tools_root = root / 'tools'
    if tools_root.resolve() != tools_root:
        raise OSError('HH_TOOLS 的 tools 目录指向外部位置。')
    plan = []
    for folder, _, tools in groups:
        parent = tools_root / folder
        if parent.resolve() != parent:
            raise OSError('HH_TOOLS 分类目录指向外部位置：{}'.format(parent))
        for key, label in tools:
            marker = MARKER + key
            filename = _wrapper_filename(key, label)
            path = parent / filename
            data = ('# -*- coding: utf-8 -*-\n' + marker + '\n'
                    'from Zion_ToolsMenu import run_tool\nrun_tool({!r})\n').format(key)
            if path.is_symlink() or (path.exists() and marker not in path.read_text(encoding='utf-8-sig').splitlines()[:2]):
                raise OSError('不会覆盖现有工具：{}'.format(path))
            plan.append((folder, key, label, path, data))
    # The original distribution marks database.db read-only. Remove that flag
    # only for this transaction and restore the original file mode afterwards.
    original_mode = database.stat().st_mode
    try:
        database.chmod(original_mode | stat.S_IWRITE)
        with closing(sqlite3.connect(database.as_uri() + '?mode=rw', uri=True, timeout=5)) as connection:
            with connection:
                # Lock only the writer while validating and applying the changes.
                connection.execute('BEGIN IMMEDIATE')
                existing = list(connection.execute('SELECT rowid,uuid,filePath,type FROM PlugIn_Info'))
                _backup(database, root, backup_dir)
                categories = {folder: _category(connection, folder) for folder, _, _ in groups}
                for folder, key, label, path, data in plan:
                    tool_uuid = _uuid(key)
                    relative = path.relative_to(root).as_posix()
                    options = tool_options.get(key, {})
                    icon = ''
                    if options.get('icon'):
                        icon_path = path.parent / ('Zion-' + key + '.png')
                        if icon_path.is_symlink():raise OSError('图标目录存在外部链接。')
                        # Upgrade our original white-on-transparent icon (which
                        # vanishes on the light theme), never a user-edited icon.
                        legacy_icon = (key == 'ZionAssetHive' and icon_path.is_file() and
                            sha256(icon_path.read_bytes()).hexdigest() ==
                            '584849d955a8073aa840769535901c632a26229c5c3412fa46073aee3b20a6ec')
                        if not icon_path.is_file() or legacy_icon:
                            icon_path.parent.mkdir(parents=True,exist_ok=True)
                            icon_path.write_bytes(Path(options['icon']).read_bytes())
                        icon = icon_path.relative_to(root).as_posix()
                    possible = [row for row in existing if (_normalize(row[2]) == _normalize(relative)
                                or str(row[1]).casefold() == tool_uuid.casefold())]
                    if len(possible) > 1:
                        raise OSError('面板里有多条指向同一个工具的记录：{}'.format(label))
                    if possible:
                        rowid, old_uuid, old_path, old_group = possible[0]
                        if _normalize(old_path) != _normalize(relative):
                            raise OSError('不覆盖同标识但来源不同的工具：{}'.format(label))
                        if old_group != categories[folder]:
                            # Preserve the existing name, user icon, color, favorites, and hotkey.
                            connection.execute('UPDATE PlugIn_Info SET type=? WHERE rowid=?', (categories[folder], rowid))
                    else:
                        connection.execute('INSERT INTO PlugIn_Info(uuid,objectName,filePath,iconsFile,colour,favorites,type,help) '
                                           'VALUES(?,?,?,?,?,?,?,?)',
                                           (tool_uuid, 'Zion · ' + label, relative, icon, '', options.get('favorites', 0), categories[folder], 'ZionTools | ' + label))
                for _, _, _, path, data in plan:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    if not path.is_file() or path.read_bytes() != data.encode('utf-8'):
                        write_text(path, data)
    except sqlite3.Error as exc:
        raise OSError('无法更新 工具清单：{}'.format(exc)) from exc
    finally:
        database.chmod(original_mode)
    return len(plan)


def unregister(root, groups, backup_dir):
    """Remove owned additions while keeping post-install HH user edits."""
    root = root.resolve()
    database = root / CATALOG
    if not is_framework(root):
        return 0
    path_id = sha256(root.as_posix().casefold().encode('utf-8')).hexdigest()[:16]
    snapshot = backup_dir / ('HH_database_before_ZionTools_' + path_id + '.db')
    original = {}
    if snapshot.is_file():
        with closing(sqlite3.connect(snapshot.as_uri() + '?mode=ro', uri=True)) as saved:
            original = {_normalize(row[2]): row for row in saved.execute('SELECT rowid,uuid,filePath,type FROM PlugIn_Info')}
    paths_to_delete = []
    mode = database.stat().st_mode
    removed = 0
    try:
        database.chmod(mode | stat.S_IWRITE)
        with closing(sqlite3.connect(database.as_uri() + '?mode=rw', uri=True, timeout=5)) as connection:
            with connection:
                for folder, _, tools in groups:
                    for key, label in tools:
                        filename = _wrapper_filename(key, label)
                        path = root / 'tools' / folder / filename
                        relative = path.relative_to(root).as_posix()
                        rows = list(connection.execute('SELECT rowid,uuid,filePath,type FROM PlugIn_Info WHERE uuid=?', (_uuid(key),)))
                        for rowid, uuid, current_path, group in rows:
                            if _normalize(current_path) != _normalize(relative):
                                continue
                            old = original.get(_normalize(relative))
                            if old:
                                connection.execute('UPDATE PlugIn_Info SET type=? WHERE rowid=?', (old[3], rowid))
                            else:
                                connection.execute('DELETE FROM Hotkey_Info WHERE uuid=?', (uuid,))
                                connection.execute('DELETE FROM PlugIn_Info WHERE rowid=?', (rowid,))
                                removed += 1
                        if (_normalize(relative) not in original and path.is_file() and not path.is_symlink()
                                and MARKER + key in path.read_text(encoding='utf-8-sig').splitlines()[:2]):
                            paths_to_delete.append(path)
                            if key == 'ZionAssetHive':
                                icon = path.parent / ('Zion-' + key + '.png')
                                shipped = Path(__file__).resolve().parents[1] / 'icons/AssetHive.png'
                                if icon.is_file() and not icon.is_symlink() and icon.read_bytes() == shipped.read_bytes():
                                    paths_to_delete.append(icon)
        for path in paths_to_delete:
            path.unlink()
    finally:
        database.chmod(mode)
    return removed


def prune_removed(root, groups):
    """清理本适配器生成但已从当前清单移除的包装脚本与数据库记录，保留个人与外部工具。"""
    root = root.resolve()
    database = root / CATALOG
    tools_root = root / 'tools'
    if not is_framework(root) or not tools_root.is_dir():
        return 0
    expected_paths = {
        key: _normalize((Path('tools') / folder / _wrapper_filename(key, label)).as_posix())
        for folder, _, tools in groups
        for key, label in tools
    }
    stale = []
    for path in tools_root.rglob('*.py'):
        if not path.is_file() or path.is_symlink():
            continue
        try:
            lines = path.read_text(encoding='utf-8-sig').splitlines()[:2]
        except (OSError, UnicodeError):
            continue
        marker_line = next((line for line in lines if line.startswith(MARKER)), None)
        if not marker_line:
            continue
        key = marker_line[len(MARKER):].strip()
        relative = path.relative_to(root).as_posix()
        if key and (key not in expected_paths or _normalize(relative) != expected_paths[key]):
            stale.append((key, relative, path))
    if not stale:
        return 0
    mode = database.stat().st_mode
    removed = 0
    try:
        database.chmod(mode | stat.S_IWRITE)
        with closing(sqlite3.connect(database.as_uri() + '?mode=rw', uri=True, timeout=5)) as connection:
            with connection:
                connection.execute('BEGIN IMMEDIATE')
                rows = list(connection.execute('SELECT rowid,uuid,filePath FROM PlugIn_Info'))
                stale_uuids = {_uuid(key).casefold() for key, _, _ in stale}
                stale_paths = {_normalize(rel) for _, rel, _ in stale}
                for rowid, uuid, file_path in rows:
                    if str(uuid).casefold() in stale_uuids or _normalize(file_path) in stale_paths:
                        connection.execute('DELETE FROM Hotkey_Info WHERE uuid=?', (uuid,))
                        connection.execute('DELETE FROM PlugIn_Info WHERE rowid=?', (rowid,))
                        removed += 1
        for key, _, path in stale:
            if path.is_file():
                path.chmod(path.stat().st_mode | stat.S_IWRITE)
                path.unlink()
            if key in ('Z03_AssetHive', 'ZionAssetHive'):
                stale_icon = path.parent / ('Zion-' + key + '.png')
                if stale_icon.is_file() and not stale_icon.is_symlink():
                    stale_icon.chmod(stale_icon.stat().st_mode | stat.S_IWRITE)
                    stale_icon.unlink()
    except sqlite3.Error as exc:
        raise OSError('无法清理过期工具记录：{}'.format(exc)) from exc
    finally:
        database.chmod(mode)
    return removed

