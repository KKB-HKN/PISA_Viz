"""
WSGI entry for gunicorn / Azure App Service.
"""
import sys
import traceback

try:
    from vizdash.app import app

    server = app.server
except Exception as e:
    _tb = traceback.format_exc()
    _err_msg = str(e)
    print("WSGI import failed:", _err_msg, file=sys.stderr)
    print(_tb, file=sys.stderr)
    sys.stderr.flush()

    from flask import Flask

    _fallback = Flask(__name__)

    @_fallback.route("/")
    @_fallback.route("/<path:path>")
    def _error_page(path=""):
        return (
            "<!DOCTYPE html><html><head><meta charset='utf-8'><title>Startup Error</title></head><body>"
            "<h1>Application failed to start</h1><p>Check App Service logs for the full traceback.</p>"
            "<pre style='background:#1e1e1e;color:#d4d4d4;padding:16px;overflow:auto;font-size:12px;'>"
            + _err_msg.replace("<", "&lt;") + "\n\n" + _tb.replace("<", "&lt;")
            + "</pre></body></html>"
        ), 200

    @_fallback.route("/health")
    def _health():
        return "OK", 200

    server = _fallback
