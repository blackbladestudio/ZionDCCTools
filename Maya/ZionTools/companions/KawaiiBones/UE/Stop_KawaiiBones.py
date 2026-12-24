# -*- coding: utf-8 -*-
import builtins
import unreal


def stop_kawaii_bones():
    key = '_kawaii_bones_zion_receiver_12'
    old = getattr(builtins, key, None)
    if old and old.callback is not None:
        unreal.unregister_slate_post_tick_callback(old.callback)
        old.callback = None
        delattr(builtins, key)
    unreal.log('[KawaiiBones] 已停止接收')


stop_kawaii_bones()
