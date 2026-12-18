# Model Directory Headers for ComfyUI

Shows **which directories a file-selection dropdown is listing** at the top of
that dropdown. When you click a loader's model list (checkpoints, LoRAs, VAE,
CLIP / text encoders, diffusion models, upscale models, and so on), a small,
non-selectable header lists every source directory for that list:

```
Filter list
vae
📁 /mnt/pinokio/api/comfy.git/app/models/vae
   → /mnt/PinokioDownloads/models/VAE
📁 /data/extra/vae_a
📁 /mnt/.../output/vae  (not found)
───────────────────────────
1VAE.safetensors
ae.safetensors
…
```

- Directories come from ComfyUI's backend at runtime: the default `models/`
  folders, everything added through `extra_model_paths.yaml` or
  `--extra-model-paths-config`, and folders registered by third-party nodes
  (for example `ultralytics_bbox`, `unet_gguf`, `clip_gguf`).
- When a list combines several folders, all of them are shown, grouped by
  folder name.
- The header also appears when the folder is empty, and directories that
  don't exist yet are marked *(not found)*.
- Symlinked directories also show the directory they point to (this can be
  turned off).
- If the extension can't work out where a list comes from, the dropdown is
  left exactly as it was.

No more dummy `.safetensors` files named after their folders.

## Installation

The extension adds no nodes and needs no extra Python packages.

1. Copy or clone this folder into `ComfyUI/custom_nodes/`, or symlink it:
   ```bash
   ln -s /path/to/comfyui-model-dir-headers /path/to/ComfyUI/custom_nodes/comfyui-model-dir-headers
   ```
2. Restart ComfyUI and reload the browser tab.

**Disable** it with the setting below, or start ComfyUI with
`--disable-all-custom-nodes` and leave it out of the whitelist. **Remove** it by
deleting (or unlinking) the folder from `custom_nodes/` and restarting. It
doesn't change workflows, model files, folders or ComfyUI itself, so removing
it leaves nothing behind.

## Configuration

Under **Settings → Model Dir Headers**:

| Setting | Default | Effect |
| --- | --- | --- |
| Show source directories at the top of file-selection dropdowns | on | Master switch; off leaves every dropdown untouched |
| Also show where symlinked directories point | on | Adds a `→ real/path` line under symlinked directories |

Nothing needs to be configured for directories. Add model paths the usual way
(`extra_model_paths.yaml`, command-line flags or custom nodes) and they show
up after a restart. Press **R** (Refresh node definitions) to update the
header after you add or remove folders on disk.

## How it works

**Backend** (`model_dir_headers/resolver.py`, route
`GET /model_dir_headers/map`): for every registered node it calls
`INPUT_TYPES()` once while briefly *tracing* calls to
`folder_paths.get_filename_list`, `folder_paths.get_folder_paths` and
`folder_paths.get_input_directory`. The wrappers pass every call straight
through, record only calls made by the resolver's own thread, and are removed
before the request returns. Each combo input is then matched against what was
traced:

1. **Identity.** The option list *is* the list `get_filename_list(folder)`
   returned (possibly appended to). This is exact, and it works for empty
   folders. Core loaders and most third-party loaders resolve this way.
2. **Content.** Options are files of traced folders: several folders joined
   together, `"None"` prepended, a filtered list, or files under a prefix such
   as `bbox/`. Folders are taken largest contribution first, and only while
   they explain something new.
3. **Same directories.** Remaining file entries that exist on disk inside a
   directory matched above (nodes that also scan those directories themselves,
   e.g. for `.gguf`).
4. **Import-time lists.** Options exactly equal to a folder's cached listing.

A match from rules 2–4 is used only if **every** file-like option is accounted
for. Otherwise the input is left unmapped. Entries without an extension or
slash (`None`, `pixel_space`, `taesd`) are treated as placeholders. There are
no hard-coded node-to-folder mappings.

**Frontend** (`web/model_dir_headers.js`): uses the standard extension hooks
(`init`, `setup`, `refreshComboInNodes`, `settings`). There is no frontend API
for adding content to a combo dropdown. So, like ComfyUI's own built-in
dropdown filter, it wraps `LiteGraph.ContextMenu` in a `Proxy`. A menu gets a
header only when all of these hold:

- the canvas is processing a click on a **combo widget**
  (`app.canvas.node_widget`),
- the menu's values are that widget's values,
- the backend resolved that node class and input.

The header is inserted after the filter box. It is not a `.litemenu-entry`, so
the built-in filter, arrow-key navigation, Enter-to-select and click-to-select
ignore it, and clicking it does nothing.

### Diagnostics

To see why a node did or didn't map, open:

```
http://127.0.0.1:8188/api/model_dir_headers/map?explain=<NodeClassName>
```

The `explain` section lists the traced folder lookups and, for each combo
input, the result and any file entries that couldn't be accounted for.

## Compatibility

Tested with ComfyUI **0.47.0** (backend) and **comfyui-frontend-package
1.61.13**, classic (LiteGraph) node rendering, on Linux / Pinokio.

Verified in a headless browser with real clicks:

| Node | Input | Directories shown |
| --- | --- | --- |
| Load Checkpoint | `ckpt_name` | `checkpoints` (default + extra YAML path) |
| Load Diffusion Model | `unet_name` | `diffusion_models` (`models/unet`, `models/diffusion_models`, extra path) |
| Load LoRA | `lora_name` | `loras` (default + two extra YAML paths, incl. subfolders) |
| Load VAE | `vae_name` | `vae` |
| Load CLIP / DualCLIPLoader | `clip_name*` | `text_encoders` (`models/text_encoders`, legacy `models/clip`, extra path) |
| Load Upscale Model | `model_name` | `upscale_models` (incl. an empty extra dir and a missing one) |
| Load Style Model | `style_model_name` | `style_models` (empty folder) |
| UltralyticsDetectorProvider (Impact Subpack) | `model_name` | `ultralytics_bbox` + `ultralytics_segm` |
| KSampler | `sampler_name` | none (not a file list: left unchanged) |

Also checked: filtering keeps the header and still selects correctly,
arrow keys + Enter select the right entry, clicking the header doesn't change
the value or close the menu, the off switch removes headers, and **R**
reloads the directory data.

With 100+ custom node packs installed, 1,094 of 5,552 combo inputs resolve,
including GGUF loaders (`unet_gguf`, `clip_gguf`), UmeAiRT, MiniMax, Easy-Use,
Efficiency, Impact and rgthree loaders that use standard folders, and the
`input` folder for image/video loaders.

## Known limitations

- **Nodes 2.0 (Vue node rendering) isn't supported.** Its dropdowns are Vue
  components without an extension hook. With Nodes 2.0 on, dropdowns are
  unchanged.
- **Lists that don't come from a model folder stay unchanged**, which is
  intended. Examples: fixed lists of downloadable models (frame interpolation,
  controlnet_aux preprocessors, SAM2), lists mixing local files with names from
  an online catalogue, and names with the extension stripped (rgthree Power
  Prompt's `insert_lora`).
- **Nodes that read a folder without `folder_paths`** (their own hard-coded
  path) can't be resolved unless their list exactly matches a known folder.
- **An empty folder that is only reachable through a wrapped list** (for
  example `["None"] + get_filename_list("loras")` while `loras` is empty) can't
  be told apart from other `["None"]` lists, so it is left unchanged. Plain
  loaders resolve empty folders fine.
- **Dropdowns with dynamic option functions** (deprecated in LiteGraph) and
  remote (`remote:`) combos are skipped.
- **Subgraphs:** widgets promoted to a subgraph node are traced back to their
  source node on a best-effort basis. This path hasn't been tested.
- Paths are shown as the server sees them. With a remote server, they are
  paths on the server machine.
- The directory map is built when the page loads and on **R**. Folders added
  through `extra_model_paths.yaml` need a ComfyUI restart, as usual.
- If a future frontend stops using `LiteGraph.ContextMenu` for combo
  dropdowns, the extension does nothing. It doesn't break the dropdown.

## Development

```bash
python -m unittest discover -s tests   # resolver tests, no ComfyUI needed
```
