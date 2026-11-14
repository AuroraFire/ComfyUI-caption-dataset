from .nodes import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS

# Only the canvas extension lives here. Every *.js under WEB_DIRECTORY is injected into
# the ComfyUI frontend, so the editor's own page (and vendored Bootstrap) must NOT live in
# this folder — it is served by routes.py from editor/ instead.
WEB_DIRECTORY = "./js"

try:
    from .routes import register as _register_routes
    _register_routes()
    print("[caption-dataset] 字幕编辑器已挂载: http://127.0.0.1:8188/caption-editor", flush=True)
except Exception as _e:  # never let the editor take the node pack down
    print(f"[caption-dataset] 字幕编辑器路由注册失败（节点仍可用）: {_e}", flush=True)

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
