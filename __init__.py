"""Model Directory Headers: show the folders behind file-selection dropdowns.

This package adds no nodes. It registers one read-only HTTP route that reports,
for each node input, which model directories its dropdown lists, and a frontend
extension that shows those directories at the top of the dropdown.
"""

import logging

from aiohttp import web

NODE_CLASS_MAPPINGS = {}
NODE_DISPLAY_NAME_MAPPINGS = {}
WEB_DIRECTORY = "./web"

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]

log = logging.getLogger("model_dir_headers")


def _register_routes():
    try:
        from server import PromptServer
    except Exception:  # imported outside ComfyUI (e.g. by tests)
        return
    if getattr(PromptServer, "instance", None) is None:
        return

    import folder_paths
    import nodes

    from .model_dir_headers.resolver import build_map

    @PromptServer.instance.routes.get("/model_dir_headers/map")
    async def model_dir_headers_map(request):
        try:
            with folder_paths.cache_helper:
                data = build_map(nodes.NODE_CLASS_MAPPINGS,
                                 explain_class=request.query.get("explain"))
        except Exception:
            log.exception("[Model Dir Headers] failed to build the directory map")
            return web.json_response({"version": 1, "folders": {}, "nodes": {}}, status=500)
        return web.json_response(data, headers={"Cache-Control": "no-store"})


_register_routes()
