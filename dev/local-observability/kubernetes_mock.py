import json
from http.server import BaseHTTPRequestHandler, HTTPServer


POD = {
    "apiVersion": "v1", "kind": "Pod",
    "metadata": {"name": "payment-api-7d9c7d", "namespace": "default"},
    "spec": {"nodeName": "local-test-node", "containers": [{"name": "app", "image": "local/payment-api:test"}]},
    "status": {
        "phase": "Running",
        "containerStatuses": [{
            "name": "app", "image": "local/payment-api:test", "imageID": "test-image-id", "ready": False, "restartCount": 3,
            "lastState": {"terminated": {"exitCode": 1, "reason": "Error"}},
            "state": {"waiting": {"reason": "CrashLoopBackOff"}},
        }],
    },
}
LOGS = "2026-11-26T00:00:00Z INFO starting payment-api\n2026-11-26T00:00:01Z ERROR database connection failed\n"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/healthz":
            body = b"ok"
            content_type = "text/plain"
        elif self.path.endswith("/log"):
            body = LOGS.encode()
            content_type = "text/plain"
        elif self.path.endswith("/payment-api-7d9c7d"):
            body = json.dumps(POD).encode()
            content_type = "application/json"
        else:
            body = json.dumps({"apiVersion": "v1", "kind": "PodList", "items": [POD]}).encode()
            content_type = "application/json"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


HTTPServer(("0.0.0.0", 8001), Handler).serve_forever()
