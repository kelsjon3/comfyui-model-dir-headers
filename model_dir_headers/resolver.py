"""Work out which model directories feed each combo (dropdown) input.

No node names or folder names are hard-coded. For every registered node the
resolver calls ``INPUT_TYPES()`` once while tracing the ``folder_paths``
lookups the node makes, then matches each combo's option list against what
those lookups returned:

1. Identity: the option list *is* the list object that
   ``folder_paths.get_filename_list(<folder>)`` returned (possibly appended
   to in place). This is exact and works for empty folders.
2. Content: option entries are files of traced folders (several folders
   concatenated, "None" prepended, a filtered list, or files under a
   one-segment prefix such as "bbox/"). Folders are taken greedily, largest
   contribution first, and only while they explain entries not yet explained,
   so a folder that merely shares a few filenames is not added.
3. Same directories: remaining file entries that exist on disk inside a
   directory of a folder matched above (the node scanned it itself, e.g. for
   extra extensions).
4. Fallback for nodes that build their list at import time: the options are
   exactly the cached contents of one or more known folders.

Content matches (2-4) are kept only if no file-like option is left
unexplained; otherwise the input is left unmapped and the frontend leaves
its dropdown unchanged. Entries without an extension or a slash ("None",
"pixel_space", "taesd") are treated as non-file placeholders.

Tracing temporarily swaps three ``folder_paths`` functions for pass-through
wrappers that only record calls made on the resolving thread. Return values
are never altered, and the originals are restored before returning.
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass, field

import folder_paths

log = logging.getLogger("model_dir_headers")

INPUT_KEY = "input"  # pseudo folder key for the input directory

_tls = threading.local()
_lock = threading.Lock()


@dataclass
class _Call:
    kind: str              # "list" | "paths" | "input"
    key: str               # folder key (legacy names already mapped)
    obj: object = None     # list returned by get_filename_list
    files: frozenset = frozenset()
    dirs: tuple = ()


@dataclass
class _Trace:
    calls: list = field(default_factory=list)

    def add(self, call: _Call) -> None:
        self.calls.append(call)


def _recording() -> _Trace | None:
    return getattr(_tls, "trace", None)


def _map_legacy(name):
    try:
        return folder_paths.map_legacy(name)
    except Exception:
        return name


def _make_wrappers(orig_list, orig_paths, orig_input):
    def get_filename_list(folder_name, *a, **kw):
        result = orig_list(folder_name, *a, **kw)
        trace = _recording()
        if trace is not None and isinstance(result, list):
            trace.add(_Call("list", _map_legacy(folder_name), result,
                            frozenset(x for x in result if type(x) is str)))
        return result

    def get_folder_paths(folder_name, *a, **kw):
        result = orig_paths(folder_name, *a, **kw)
        trace = _recording()
        if trace is not None:
            trace.add(_Call("paths", _map_legacy(folder_name), dirs=tuple(result)))
        return result

    def get_input_directory(*a, **kw):
        result = orig_input(*a, **kw)
        trace = _recording()
        if trace is not None and isinstance(result, str):
            trace.add(_Call("input", INPUT_KEY, dirs=(result,)))
        return result

    get_filename_list.__wrapped__ = orig_list
    get_folder_paths.__wrapped__ = orig_paths
    get_input_directory.__wrapped__ = orig_input
    return get_filename_list, get_folder_paths, get_input_directory


# --------------------------------------------------------------------------
# option list helpers

def _combo_options(spec):
    """Return the option list of a combo input spec, or None."""
    if not isinstance(spec, (list, tuple)) or not spec:
        return None
    head = spec[0]
    opts = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
    if opts.get("remote"):
        return None  # options are fetched by the frontend later
    if isinstance(head, list):
        return head
    if head == "COMBO" and isinstance(opts.get("options"), list):
        return opts["options"]
    return None


def _is_file_like(s: str) -> bool:
    return "/" in s or "\\" in s or os.path.splitext(s)[1] != ""


def _existing(strs, dirs) -> frozenset:
    found = set()
    for s in strs:
        if not s or os.path.isabs(s) or ".." in s.replace("\\", "/").split("/"):
            continue
        for d in dirs:
            if os.path.exists(os.path.join(d, s)):
                found.add(s)
                break
    return frozenset(found)


def _resolve(options, calls, explain: dict | None = None) -> list[str]:
    strs = {s for s in options if type(s) is str}
    sources: list[str] = []
    certain: set[str] = set()
    explained: set[str] = set()

    def add(key):
        if key not in sources:
            sources.append(key)

    # 1. identity
    for c in calls:
        if c.kind == "list" and c.obj is options:
            add(c.key)
            certain.add(c.key)
            explained |= c.files

    # Candidate file sets for content matching.
    cands = []
    for c in calls:
        if c.key in certain:
            continue
        if c.kind == "list":
            cands.append((c.key, c.files))
        else:  # directory lookups: only files that really exist there count
            cands.append((c.key, _existing(strs - explained, c.dirs)))

    content: list[str] = []
    # 2. entries that are files of a traced folder, either as-is or under a
    #    one-segment prefix the node adds (e.g. "bbox/<file>").
    #    Greedy: the folder explaining the most entries goes first, so a folder
    #    that merely shares a few filenames is not added.
    remaining = strs - explained
    while remaining:
        best_key, best_hit = None, set()
        for key, files in cands:
            if not files or key in content:
                continue
            hit = remaining & files
            hit |= {s for s in remaining - hit
                    if "/" in s and s.split("/", 1)[1] in files}
            if len(hit) > len(best_hit):
                best_key, best_hit = key, hit
        if not best_hit:
            break
        content.append(best_key)
        explained |= best_hit
        remaining -= best_hit

    # 3. files the node found by scanning the same directories itself
    #    (e.g. extra extensions): they must exist in a matched folder's dirs.
    leftover = {s for s in strs - explained if _is_file_like(s)}
    if leftover and (sources or content):
        dirs = []
        for key in sources + content:
            dirs.extend(d["path"] for d in _folder_info(key))
        explained |= _existing(leftover, dirs)

    unexplained = sorted(s for s in strs - explained if _is_file_like(s))
    if not unexplained:
        for key in content:
            add(key)
    if explain is not None:
        explain["content_candidates"] = content
        explain["unexplained_file_like"] = unexplained[:20]
    return sources


def _global_match(options) -> list[str]:
    """Folders whose cached listing is exactly the options' file entries.

    Each folder must account for every file-like entry on its own, so only
    folders with identical listings can match together.
    """
    strs = {s for s in options if type(s) is str}
    if not any(_is_file_like(s) for s in strs):
        return []
    found = []
    cache = getattr(folder_paths, "filename_list_cache", {}) or {}
    for key, entry in list(cache.items()):
        try:
            files = frozenset(x for x in entry[0] if type(x) is str)
        except Exception:
            continue
        if files and files <= strs and not any(_is_file_like(s) for s in strs - files):
            found.append(key)
    return found


# --------------------------------------------------------------------------

def _iter_combo_inputs(input_types):
    if not isinstance(input_types, dict):
        return
    for section in ("required", "optional"):
        group = input_types.get(section)
        if not isinstance(group, dict):
            continue
        for name, spec in group.items():
            opts = _combo_options(spec)
            if opts is not None:
                yield name, opts


def _folder_info(key: str) -> list[dict]:
    if key == INPUT_KEY:
        dirs = [folder_paths.get_input_directory()]
    else:
        try:
            dirs = folder_paths.get_folder_paths(key)
        except Exception:
            return []
    out = []
    for d in dirs:
        real = os.path.realpath(d)
        out.append({"path": d, "real": real, "exists": os.path.isdir(d)})
    return out


def build_map(node_class_mappings, explain_class: str | None = None) -> dict:
    """Return {"folders": {key: [dir info]}, "nodes": {class: {input: [keys]}}}.

    With explain_class, only that node is resolved and an "explain" entry
    describes the traced lookups and why each combo input did or did not map.
    """
    nodes_out: dict[str, dict[str, list[str]]] = {}
    explain_out: dict | None = None
    if explain_class is not None:
        cls = node_class_mappings.get(explain_class)
        node_class_mappings = {explain_class: cls} if cls is not None else {}
        explain_out = {"node": explain_class, "found": cls is not None, "inputs": {}}
    with _lock:
        orig = (folder_paths.get_filename_list,
                folder_paths.get_folder_paths,
                folder_paths.get_input_directory)
        wrappers = _make_wrappers(*orig)
        (folder_paths.get_filename_list,
         folder_paths.get_folder_paths,
         folder_paths.get_input_directory) = wrappers
        try:
            for class_name, cls in list(node_class_mappings.items()):
                trace = _Trace()
                _tls.trace = trace
                try:
                    input_types = cls.INPUT_TYPES()
                except Exception as e:  # the node's own problem; skip it
                    log.debug("INPUT_TYPES failed for %s: %s", class_name, e)
                    continue
                finally:
                    _tls.trace = None
                mapped = {}
                try:
                    for name, opts in _iter_combo_inputs(input_types):
                        info = {} if explain_out is not None else None
                        keys = _resolve(opts, trace.calls, info) if trace.calls else []
                        if not keys:
                            keys = _global_match(opts)
                            if info is not None and keys:
                                info["global_match"] = keys
                        if keys:
                            mapped[name] = keys
                        if info is not None:
                            info["options"] = len(opts)
                            info["result"] = keys
                            explain_out["inputs"][name] = info
                except Exception as e:  # unusual option values; leave node unmapped
                    log.debug("could not resolve inputs of %s: %s", class_name, e)
                    continue
                if explain_out is not None:
                    explain_out["traced_calls"] = [
                        {"kind": c.kind, "folder": c.key, "files": len(c.files),
                         "dirs": list(c.dirs)} for c in trace.calls]
                if mapped:
                    nodes_out[class_name] = mapped
        finally:
            _tls.trace = None
            # Restore only if nobody replaced our wrappers in the meantime.
            names = ("get_filename_list", "get_folder_paths", "get_input_directory")
            for name, wrapper, original in zip(names, wrappers, orig):
                if getattr(folder_paths, name) is wrapper:
                    setattr(folder_paths, name, original)
                else:
                    log.warning("folder_paths.%s was replaced during resolution; "
                                "leaving the new value in place", name)

    keys = sorted({k for m in nodes_out.values() for ks in m.values() for k in ks})
    folders = {k: _folder_info(k) for k in keys}
    out = {"version": 1, "folders": folders, "nodes": nodes_out}
    if explain_out is not None:
        out["explain"] = explain_out
    return out
