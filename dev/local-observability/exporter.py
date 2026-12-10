from http.server import BaseHTTPRequestHandler, HTTPServer


METRICS = """# TYPE container_cpu_usage_seconds_total counter
container_cpu_usage_seconds_total{namespace="default",pod="payment-api-7d9c7d",container="app"} 55
# TYPE container_memory_working_set_bytes gauge
container_memory_working_set_bytes{namespace="default",pod="payment-api-7d9c7d",container="app"} 125829120
container_cpu_usage_seconds_total{namespace="default",pod="inventory-api-6f8c9d",container="app"} 80
container_memory_working_set_bytes{namespace="default",pod="inventory-api-6f8c9d",container="app"} 102550323
# TYPE http_requests_total counter
http_requests_total{namespace="default",pod="payment-api-7d9c7d",status="500"} 30
http_requests_total{namespace="default",pod="payment-api-7d9c7d",status="200"} 900
http_requests_total{namespace="default",pod="inventory-api-6f8c9d",status="500"} 45
http_requests_total{namespace="default",pod="inventory-api-6f8c9d",status="200"} 400
"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = METRICS.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


HTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
