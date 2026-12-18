"""Offline tests for the resolver. Run: python -m unittest discover -s tests

A stand-in ``folder_paths`` module backed by temporary directories replaces
ComfyUI's, so these tests need neither ComfyUI nor torch.
"""

import importlib
import os
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXTS = {".safetensors", ".ckpt", ".pt", ".pth", ".gguf"}


def make_folder_paths(base):
    fp = types.ModuleType("folder_paths")
    fp.folder_names_and_paths = {}
    fp.filename_list_cache = {}
    legacy = {"unet": "diffusion_models", "clip": "text_encoders"}
    fp.map_legacy = lambda n: legacy.get(n, n)
    fp._input = os.path.join(base, "input")
    os.makedirs(fp._input)

    def get_filename_list(name):
        name = fp.map_legacy(name)
        dirs, exts = fp.folder_names_and_paths[name]
        out = set()
        for d in dirs:
            for root, _sub, files in os.walk(d):
                for f in files:
                    if os.path.splitext(f)[1] in exts:
                        out.add(os.path.relpath(os.path.join(root, f), d).replace(os.sep, "/"))
        result = sorted(out)
        fp.filename_list_cache[name] = (result, {}, 0)
        return list(result)

    fp.get_filename_list = get_filename_list
    fp.get_folder_paths = lambda name: list(fp.folder_names_and_paths[fp.map_legacy(name)][0])
    fp.get_input_directory = lambda: fp._input
    return fp


class ResolverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = self.tmp.name
        self.fp = make_folder_paths(base)
        sys.modules["folder_paths"] = self.fp
        sys.path.insert(0, ROOT)
        import model_dir_headers.resolver as resolver
        self.r = importlib.reload(resolver)

        def folder(name, *dirs, files=()):
            paths = [os.path.join(base, d) for d in dirs]
            self.fp.folder_names_and_paths[name] = (paths, EXTS)
            for rel in files:
                p = os.path.join(base, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                open(p, "w").close()
            for p in paths[:1]:
                os.makedirs(p, exist_ok=True)

        folder("checkpoints", "ckpt", "ckpt2", files=["ckpt/a.safetensors", "ckpt2/b.ckpt"])
        folder("loras", "loras", files=["loras/l1.safetensors", "loras/sub/l2.safetensors"])
        folder("vae", "vae", files=["vae/v.safetensors", "vae/extra.gguf"])
        folder("vae_approx", "vae_approx", files=["vae_approx/taesd_decoder.pth"])
        folder("upscale_models", "upscale", "upscale_missing")  # empty + missing dir
        folder("diffusion_models", "unet", "diffusion_models", files=["unet/u.safetensors"])
        folder("bbox", "ultra/bbox", files=["ultra/bbox/face.pt"])
        folder("other", "other", files=["other/a.safetensors"])  # shares a name with checkpoints
        open(os.path.join(self.fp._input, "img.png"), "w").close()

    def tearDown(self):
        sys.path.remove(ROOT)
        sys.modules.pop("folder_paths", None)
        self.tmp.cleanup()

    def resolve(self, input_types_fn):
        cls = type("N", (), {"INPUT_TYPES": classmethod(lambda c: input_types_fn())})
        return self.r.build_map({"N": cls})

    def test_identity_including_empty_folder_and_legacy_name(self):
        fp = self.fp
        out = self.resolve(lambda: {"required": {
            "ckpt": (fp.get_filename_list("checkpoints"),),
            "up": (fp.get_filename_list("upscale_models"),),   # empty list
            "unet": (fp.get_filename_list("unet"),),           # legacy alias
        }})
        self.assertEqual(out["nodes"]["N"], {"ckpt": ["checkpoints"], "up": ["upscale_models"],
                                             "unet": ["diffusion_models"]})
        up = out["folders"]["upscale_models"]
        self.assertEqual([d["exists"] for d in up], [True, False])
        self.assertEqual(len(out["folders"]["checkpoints"]), 2)

    def test_identity_survives_in_place_append(self):
        fp = self.fp

        def it():
            vaes = fp.get_filename_list("vae")
            fp.get_filename_list("vae_approx")
            vaes += ["taesd", "pixel_space"]
            return {"required": {"vae_name": (vaes,)}}
        self.assertEqual(self.resolve(it)["nodes"]["N"], {"vae_name": ["vae"]})

    def test_concatenation_with_placeholder(self):
        fp = self.fp
        out = self.resolve(lambda: {"required": {
            "lora": (["None"] + fp.get_filename_list("loras"),),
            "both": (fp.get_filename_list("checkpoints") + fp.get_filename_list("diffusion_models"),),
        }})
        self.assertEqual(out["nodes"]["N"]["lora"], ["loras"])
        self.assertEqual(sorted(out["nodes"]["N"]["both"]), ["checkpoints", "diffusion_models"])

    def test_v3_combo_spec(self):
        fp = self.fp
        out = self.resolve(lambda: {"required": {
            "m": ("COMBO", {"options": fp.get_filename_list("checkpoints")})}})
        self.assertEqual(out["nodes"]["N"], {"m": ["checkpoints"]})

    def test_filtered_and_prefixed(self):
        fp = self.fp
        out = self.resolve(lambda: {"required": {
            "only_st": ([x for x in fp.get_filename_list("loras") if "sub" not in x],),
            "det": (["bbox/" + x for x in fp.get_filename_list("bbox")],),
        }})
        self.assertEqual(out["nodes"]["N"], {"only_st": ["loras"], "det": ["bbox"]})

    def test_shared_filename_does_not_add_folder(self):
        fp = self.fp

        def it():
            fp.get_filename_list("other")
            return {"required": {"c": (list(fp.get_filename_list("checkpoints")),)}}
        self.assertEqual(self.resolve(it)["nodes"]["N"], {"c": ["checkpoints"]})

    def test_unexplained_files_leave_input_unmapped(self):
        fp = self.fp
        out = self.resolve(lambda: {"required": {
            "dl": (fp.get_filename_list("vae")[:1] + ["download-me.safetensors"],),
            "fixed": (["rife47.pth", "rife49.pth"],),
            "plain": (["enable", "disable"],),
        }})
        self.assertNotIn("N", out["nodes"])

    def test_files_found_in_matched_folder_dirs(self):
        fp = self.fp

        def it():
            files = [x for x in fp.get_filename_list("vae") if x.endswith(".safetensors")]
            vdir = fp.get_folder_paths("vae")[0]
            files += [f for f in os.listdir(vdir) if f.endswith(".gguf")]
            return {"required": {"v": (files,)}}
        self.assertEqual(self.resolve(it)["nodes"]["N"], {"v": ["vae"]})

    def test_input_directory(self):
        fp = self.fp

        def it():
            d = fp.get_input_directory()
            return {"required": {"image": (sorted(os.listdir(d)), {"image_upload": True})}}
        out = self.resolve(it)
        self.assertEqual(out["nodes"]["N"], {"image": ["input"]})
        self.assertEqual(out["folders"]["input"][0]["path"], fp._input)

    def test_import_time_list_uses_global_fallback(self):
        cached = self.fp.get_filename_list("checkpoints")
        out = self.resolve(lambda: {"required": {"c": (list(cached),)}})
        self.assertEqual(out["nodes"]["N"], {"c": ["checkpoints"]})

    def test_global_fallback_ignores_overlapping_small_folder(self):
        self.fp.get_filename_list("other")          # cached: ["a.safetensors"]
        cached = self.fp.get_filename_list("checkpoints")
        out = self.resolve(lambda: {"required": {"c": (["None"] + cached,)}})
        self.assertEqual(out["nodes"]["N"], {"c": ["checkpoints"]})

    def test_remote_combo_and_broken_nodes_are_skipped(self):
        def broken():
            raise RuntimeError("boom")
        cls_ok = type("Ok", (), {"INPUT_TYPES": classmethod(lambda c: {"required": {
            "r": ("COMBO", {"options": [], "remote": {"route": "/x"}})}})})
        cls_bad = type("Bad", (), {"INPUT_TYPES": classmethod(lambda c: broken())})

        class Weird(str):
            __hash__ = None
        cls_weird = type("W", (), {"INPUT_TYPES": classmethod(lambda c: {"required": {
            "w": ([Weird("x")],)}})})
        out = self.r.build_map({"Ok": cls_ok, "Bad": cls_bad, "W": cls_weird})
        self.assertEqual(out["nodes"], {})

    def test_wrappers_are_restored(self):
        orig = (self.fp.get_filename_list, self.fp.get_folder_paths, self.fp.get_input_directory)
        self.resolve(lambda: {"required": {}})
        self.assertEqual(orig, (self.fp.get_filename_list, self.fp.get_folder_paths,
                                self.fp.get_input_directory))

    def test_explain(self):
        fp = self.fp
        cls = type("N", (), {"INPUT_TYPES": classmethod(lambda c: {"required": {
            "dl": (fp.get_filename_list("vae") + ["x.safetensors"],)}})})
        out = self.r.build_map({"N": cls}, explain_class="N")
        info = out["explain"]["inputs"]["dl"]
        self.assertEqual(info["unexplained_file_like"], ["x.safetensors"])
        self.assertEqual(out["explain"]["traced_calls"][0]["folder"], "vae")


if __name__ == "__main__":
    unittest.main()
