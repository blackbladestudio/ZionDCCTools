# -*- coding: utf-8 -*-
"""Run directly with mayapy in an isolated standalone process. Measures CPU work, not viewport FPS."""
import argparse
import json
import os
import sys
import time
import statistics

import numpy as np


def main():
	parser = argparse.ArgumentParser()
	parser.add_argument("--cards", type=int, default=1200)
	parser.add_argument("--repeat", type=int, default=7)
	parser.add_argument("--scripts", default=os.path.join(os.path.dirname(__file__), "..", "scripts"))
	parser.add_argument("--scalp", action="store_true")
	parser.add_argument("--profile", action="store_true")
	parser.add_argument("--live", action="store_true", help="Also drain all cards via the scene service in CPU slices")
	parser.add_argument("--dense-scalp", action="store_true", help="Use a 512 x 256 sphere, implies --scalp")
	args = parser.parse_args()
	sys.path.insert(0, os.path.abspath(args.scripts))
	import maya.standalone
	maya.standalone.initialize(name="python")
	try:
		import maya.cmds as cmds
		from Modeling import ZionHairCardMaya as io, ZionHairCardCore as core
		for module in (io, core):
			if not os.path.samefile(os.path.dirname(module.__file__), os.path.join(args.scripts, "Modeling")):
				raise RuntimeError("Maya loaded a different script path: " + module.__file__)
		cmds.file(new=True, force=True)
		cfg = core.CardLayerConfig(name="Bench", max_strands=args.cards, length_segments=8)
		slots = [core.UVSlot(u_min=i / 6., u_max=(i + 1) / 6.) for i in range(6)]
		opts = {}
		if args.scalp or args.dense_scalp:
			sx, sy = (512, 256) if args.dense_scalp else (32, 24)
			opts.update(scalp_mesh=cmds.polySphere(radius=10, sx=sx, sy=sy, ch=False)[0], proxy_normal_blend=.85)
		rows = np.linspace(0., 1., 6)
		strands = []
		for i in range(args.cards):
			theta = i * 2.4
			radius = 9.8 + 1.5 * rows + np.sin(rows * 4.) * .35
			pts = np.column_stack([radius * np.cos(theta), 2 + (i % 9) / 5. - rows * 10, radius * np.sin(theta)])
			strands.append(core.StrandInput(points=pts))
		t = time.perf_counter()
		mesh, stats = io.build_or_rebuild_layer(cfg, slots, strands=strands, **opts)
		print(json.dumps(dict(scalp=bool(opts), dense=args.dense_scalp, cards=stats["cards"], build_ms=round((time.perf_counter()-t)*1000,2))), flush=True)
		layer, = io.list_scene_layers()
		guides = cmds.listRelatives(io._get_layer_curves_group(layer["group"]), children=True, fullPath=True)
		def run(ids):
			cmds.move(.001, 0., 0., [guides[i] + ".cv[2]" for i in ids], relative=True)
			t = time.perf_counter()
			count = io.update_cards_inplace(cfg.name, ids, cfg, slots, **opts)
			elapsed = (time.perf_counter() - t) * 1000.
			assert count == len(ids)
			return elapsed

		for n in (1, 16, 64, 256):
			if n > len(guides):
				break
			ids = list(np.linspace(0, len(guides)-1, n, dtype=int))
			run(ids)
			times = [run(ids) for _ in range(args.repeat)]
			print(json.dumps(dict(dirty=n, median_ms=round(statistics.median(times), 3),
				p95_ms=round(float(np.percentile(times, 95)), 3))), flush=True)
			if args.profile and n in (1,64):
				import cProfile, pstats
				p = cProfile.Profile()
				p.runcall(run, ids)
				pstats.Stats(p).strip_dirs().sort_stats("tottime").print_stats(15)
		times = []
		for _ in range(args.repeat):
			t = time.perf_counter()
			result = io.resolve_selected_cards_and_curves([mesh + ".f[0]"])
			times.append((time.perf_counter() - t) * 1000)
			assert result[0]["card_indices"] == [0]
		print(json.dumps(dict(select_face_ms=round(statistics.median(times), 3))), flush=True)
		if args.live:
			from Modeling import ZionHairCardSync as sync
			service = sync.install()
			try:
				cmds.move(.02, 0., 0., guides, relative=True)
				assert len(service._dirty[cfg.name]) == len(guides)
				times = []
				while service._dirty:
					t = time.perf_counter()
					service._tick()
					times.append((time.perf_counter() - t) * 1000.)
					assert len(times) <= len(guides)
				print(json.dumps(dict(slices=len(times), slice_median_ms=round(statistics.median(times), 3),
					slice_max_ms=round(max(times), 3), total_cpu_ms=round(sum(times), 3))), flush=True)
			finally:
				sync.uninstall()
	finally:
		maya.standalone.uninitialize()


if __name__ == "__main__":
	main()
