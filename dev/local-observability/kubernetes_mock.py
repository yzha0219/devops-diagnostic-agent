import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import unquote, urlparse


PAYMENT_POD = {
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
INVENTORY_POD = {
    "apiVersion": "v1", "kind": "Pod",
    "metadata": {"name": "inventory-api-6f8c9d", "namespace": "default"},
    "spec": {"nodeName": "local-test-node", "containers": [{"name": "app", "image": "local/inventory-api:test"}]},
    "status": {
        "phase": "Running",
        "containerStatuses": [{
            "name": "app", "image": "local/inventory-api:test", "imageID": "test-inventory-image-id",
            "ready": False, "restartCount": 5,
            "lastState": {"terminated": {"exitCode": 137, "reason": "OOMKilled"}},
            "state": {"waiting": {"reason": "CrashLoopBackOff"}},
        }],
    },
}
PODS = {PAYMENT_POD["metadata"]["name"]: PAYMENT_POD, INVENTORY_POD["metadata"]["name"]: INVENTORY_POD}
POD_LOGS = {
    "payment-api-7d9c7d": '2026-11-26T00:00:00Z INFO starting payment-api\n2026-11-26T00:00:01Z ERROR FATAL: password authentication failed for user "app_user"\n',
    "inventory-api-6f8c9d": "2026-11-26T00:00:00Z INFO starting inventory-api\n2026-11-26T00:00:01Z WARN memory consumption approaching container limit\n2026-11-26T00:00:02Z WARN large cache allocation detected\n",
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/healthz":
            body = b"ok"
            content_type = "text/plain"
            status = 200
        elif path.endswith("/log"):
            pod_name = unquote(path.removesuffix("/log").rsplit("/", 1)[-1])
            if pod_name not in POD_LOGS:
                body = json.dumps({"apiVersion": "v1", "kind": "Status", "status": "Failure", "reason": "NotFound", "code": 404}).encode()
                content_type = "application/json"
                status = 404
            else:
                body = POD_LOGS[pod_name].encode()
                content_type = "text/plain"
                status = 200
        elif "/pods/" in path:
            pod_name = unquote(path.rsplit("/", 1)[-1])
            if pod_name not in PODS:
                body = json.dumps({"apiVersion": "v1", "kind": "Status", "status": "Failure", "reason": "NotFound", "message": f"pods \"{pod_name}\" not found", "code": 404}).encode()
                content_type = "application/json"
                status = 404
            else:
                body = json.dumps(PODS[pod_name]).encode()
                content_type = "application/json"
                status = 200
        elif "/pods" in path:
            body = json.dumps({"apiVersion": "v1", "kind": "PodList", "items": list(PODS.values())}).encode()
            content_type = "application/json"
            status = 200
        else:
            body = json.dumps({"apiVersion": "v1", "kind": "Status", "status": "Failure", "reason": "NotFound", "code": 404}).encode()
            content_type = "application/json"
            status = 404
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


HTTPServer(("0.0.0.0", 8001), Handler).serve_forever()
