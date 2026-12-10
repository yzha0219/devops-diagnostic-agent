import json
from http.server import BaseHTTPRequestHandler, HTTPServer


ALERTS = [
    {
        "labels": {
            "alertname": "DatabaseAuthenticationFailure",
            "cluster": "prod-cluster",
            "namespace": "default",
            "pod": "payment-api-7d9c7d",
            "severity": "critical",
        },
        "annotations": {
            "summary": "Payment API database authentication failures",
            "description": "Authentication errors observed for app_user",
        },
        "startsAt": "2026-10-18T10:02:13Z",
        "updatedAt": "2026-10-18T10:05:13Z",
        "generatorURL": "http://prometheus.local/graph?g0.expr=payment_auth_errors",
        "status": {"state": "active"},
    },
    {
        "labels": {
            "alertname": "ContainerMemoryNearLimit",
            "cluster": "prod-cluster",
            "namespace": "default",
            "pod": "inventory-api-6f8c9d",
            "severity": "warning",
        },
        "annotations": {
            "summary": "Inventory API memory usage near container limit",
            "description": "Memory usage reached 97.8%",
        },
        "startsAt": "2026-10-18T11:02:15Z",
        "updatedAt": "2026-10-18T11:05:15Z",
        "generatorURL": "http://prometheus.local/graph?g0.expr=container_memory",
        "status": {"state": "active"},
    },
    {
        "labels": {
            "alertname": "OtherNamespaceTestAlert",
            "cluster": "prod-cluster",
            "namespace": "other",
            "pod": "other-api-123",
            "severity": "critical",
        },
        "annotations": {"summary": "This alert should be filtered out for the requested namespace"},
        "startsAt": "2026-10-18T11:02:15Z",
        "status": {"state": "active"},
    },
]


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/healthz":
            body = b"ok"
            content_type = "text/plain"
        elif self.path.startswith("/api/alertmanager/grafana/api/v2/alerts"):
            body = json.dumps(ALERTS).encode()
            content_type = "application/json"
        else:
            body = json.dumps({"error": "not found"}).encode()
            content_type = "application/json"
        status = 200 if self.path == "/healthz" or self.path.startswith("/api/alertmanager/") else 404
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


HTTPServer(("0.0.0.0", 3000), Handler).serve_forever()
