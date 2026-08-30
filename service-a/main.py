"""
service-a: FastAPI — Orquestador principal
Recibe requests HTTP externos, hace llamadas a service-b y accede a PostgreSQL.
Instrumentado con OpenTelemetry (OTel) SDK: trazas, métricas y logs correlacionados.
"""

import logging
import os
import time

import psycopg2
import httpx
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, HTTPException
from pythonjsonlogger import jsonlogger

# ── OTel SDK: imports ────
from opentelemetry import trace, metrics
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource, SERVICE_NAME, SERVICE_VERSION
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.psycopg2 import Psycopg2Instrumentor
from opentelemetry.propagate import inject

# ── Configuración desde variables de entorno ────
OTEL_ENDPOINT   = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "otel-collector:4317")
SERVICE_B_URL   = os.getenv("SERVICE_B_URL", "http://service-b-svc:8001")
DB_DSN          = os.getenv("DATABASE_URL", "postgresql://app:secret@postgres-svc:5432/appdb")
ENV             = os.getenv("ENVIRONMENT", "production")
APP_VERSION     = os.getenv("APP_VERSION", "1.0.0")

# ── 1. Resource: identidad del servicio en toda la telemetría ────
resource = Resource.create({
    SERVICE_NAME:    "service-a",
    SERVICE_VERSION: APP_VERSION,
    "deployment.environment": ENV,
    "cloud.provider": os.getenv("CLOUD_PROVIDER", "gcp"),
    "host.name":     os.getenv("HOSTNAME", "local"),
})

# ── 2. TracerProvider + OTLP exporter (gRPC → OTel Collector) ────
tracer_provider = TracerProvider(resource=resource)
otlp_span_exporter = OTLPSpanExporter(endpoint=OTEL_ENDPOINT, insecure=True)
tracer_provider.add_span_processor(BatchSpanProcessor(otlp_span_exporter))
trace.set_tracer_provider(tracer_provider)
tracer = trace.get_tracer("service-a", APP_VERSION)

# ── 3. MeterProvider + OTLP metric exporter ────
otlp_metric_reader = PeriodicExportingMetricReader(
    OTLPMetricExporter(endpoint=OTEL_ENDPOINT, insecure=True),
    export_interval_millis=15000,
)
meter_provider = MeterProvider(
    resource=resource,
    metric_readers=[otlp_metric_reader]
)
metrics.set_meter_provider(meter_provider)
meter = metrics.get_meter("service-a", APP_VERSION)

# ── 4. Instrumentos de métricas (SLIs) específicos de service-a ────
service_a_http_requests = meter.create_counter(
    "service_a_http_requests",
    description="Total HTTP requests recibidos por service-a",
    unit="1",
)
service_a_http_request_duration = meter.create_histogram(
    "service_a_http_request_duration_seconds",
    description="Distribución de latencia de requests HTTP de service-a (p50/p95/p99)",
    unit="s",
    explicit_bucket_boundaries_advisory=[
            0.005, 0.010, 0.025, 0.050, 0.075,
            0.1,   0.25,  0.5,   0.75,  1.0,
            2.5,   5.0,   7.5,   10.0,
        ],
)
service_a_db_query_duration = meter.create_histogram(
    "service_a_db_query_duration_seconds",
    description="Latencia de queries a PostgreSQL en service-a",
    unit="s",
)
service_a_service_b_calls_total = meter.create_counter(
    "service_a_service_b_calls_total",
    description="Llamadas HTTP de service-a a service-b",
    unit="1",
)
service_a_active_requests = meter.create_up_down_counter(
    "service_a_http_active_requests",
    description="Requests activos en vuelo en service-a",
    unit="1",
)

# ── 5. Logging estructurado JSON con trace_id/span_id ────
class OtelJsonFormatter(jsonlogger.JsonFormatter):
    def add_fields(self, log_record, record, message_dict):
        super().add_fields(log_record, record, message_dict)
        span = trace.get_current_span()
        ctx = span.get_span_context()
        if ctx and ctx.is_valid:
            log_record["trace_id"] = format(ctx.trace_id, "032x")
            log_record["span_id"]  = format(ctx.span_id, "016x")
        log_record["service"]     = "service-a"
        log_record["version"]     = APP_VERSION
        log_record["environment"] = ENV

handler = logging.StreamHandler()
handler.setFormatter(OtelJsonFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
logging.basicConfig(level=logging.INFO, handlers=[handler])
logger = logging.getLogger("service-a")

# ── 6. Auto-instrumentación de librerías ────
FastAPIInstrumentor().instrument(tracer_provider=tracer_provider)
HTTPXClientInstrumentor().instrument(tracer_provider=tracer_provider)
Psycopg2Instrumentor().instrument(tracer_provider=tracer_provider)

# ── 7. Cliente HTTPX reutilizado ────
service_b_client = httpx.AsyncClient(timeout=5.0)

# ── Conexión DB ────
def get_db_connection():
    return psycopg2.connect(DB_DSN)

# ── FastAPI App ────
@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Service A started")
    yield
    await service_b_client.aclose()
    tracer_provider.shutdown()
    meter_provider.shutdown()

app = FastAPI(
    title="Service A",
    description="Microservicio orquestador — OTel end-to-end lab",
    version=APP_VERSION,
    lifespan=lifespan,
)


@app.middleware("http")
async def http_metrics_middleware(request: Request, call_next):
    start = time.perf_counter()
    response = None

    try:
        response = await call_next(request)
        return response
    finally:
        duration_seconds = time.perf_counter() - start

        route = request.scope.get("route")
        endpoint = (
            route.path
            if route and hasattr(route, "path")
            else request.url.path
        )

        method = request.method
        status = str(response.status_code) if response else "500"

        service_a_http_requests.add(
            1,
            {
                "endpoint": endpoint,
                "method": method,
                "status": status,
            },
        )

        service_a_http_request_duration.record(
            duration_seconds,
            {
                "endpoint": endpoint,
                "method": method,
                "status": status,
            },
        )

# ── Endpoints ────

@app.get("/health")
async def health():
    """Health check."""
    return {"status": "ok", "service": "service-a"}


@app.get("/order/{order_id}")
async def get_order(order_id: str, request: Request):
    """
    Flujo principal:
    1. Consulta la DB para obtener metadatos del pedido.
    2. Llama a service-b para enriquecer con datos de inventario.
    3. Retorna la respuesta consolidada.
    """
    start = time.time()
    labels = {"endpoint": "/order", "method": "GET"}
    service_a_active_requests.add(1, labels)

    try:
        # ── Custom span: lógica de negocio DB ────
        with tracer.start_as_current_span(
            "fetch.order.db",
            kind=trace.SpanKind.CLIENT,
            attributes={
                "db.system":    "postgresql",
                "db.operation": "SELECT",
                "db.name":      "appdb",
                "order.id":     order_id,
            }
        ) as db_span:
            db_start = time.time()
            conn = None
            cur = None
            try:
                conn = get_db_connection()
                cur = conn.cursor()
                cur.execute(
                    "SELECT id, product, quantity, status FROM orders WHERE id = %s",
                    (order_id,)
                )
                row = cur.fetchone()

                db_duration = time.time() - db_start
                service_a_db_query_duration.record(
                    db_duration,
                    {"operation": "SELECT", "table": "orders"}
                )

                if not row:
                    db_span.set_status(trace.StatusCode.ERROR, "Order not found")
                    raise HTTPException(status_code=404, detail=f"Order {order_id} not found")

                order_data = {
                    "id":       row[0],
                    "product":  row[1],
                    "quantity": row[2],
                    "status":   row[3],
                }
                db_span.set_attribute("order.status", order_data["status"])
                logger.info(
                    "Order fetched from DB",
                    extra={"order_id": order_id, "status": order_data["status"]}
                )

            except HTTPException:
                raise
            except Exception as e:
                db_span.record_exception(e)
                db_span.set_status(trace.StatusCode.ERROR, str(e))
                logger.error("DB query failed", extra={"error": str(e), "order_id": order_id})
                raise HTTPException(status_code=500, detail="Database error")

            finally:
                if cur is not None:
                    cur.close()
                if conn is not None:
                    conn.close()

        # ── Llamada a service-b (propagación automática de trace context) ────
        with tracer.start_as_current_span(
            "call.service-b.inventory",
            kind=trace.SpanKind.CLIENT,
            attributes={
                "http.method": "GET",
                "peer.service": "service-b",
                "order.product": order_data["product"],
            }
        ) as sb_span:
            service_a_service_b_calls_total.add(1, {"status": "attempt"})
            try:
                headers = {}
                inject(headers)
                resp = await service_b_client.get(
                    f"{SERVICE_B_URL}/inventory/{order_data['product']}",
                    headers=headers,
                )
                resp.raise_for_status()
                inventory = resp.json()

                service_a_service_b_calls_total.add(1, {"status": "success"})
                sb_span.set_attribute("http.status_code", resp.status_code)
                sb_span.set_attribute(
                    "inventory.available",
                    inventory.get("available", 0)
                )
                logger.info(
                    "Inventory fetched from service-b",
                    extra={
                        "product": order_data["product"],
                        "available": inventory.get("available"),
                    }
                )
                status_labels = {**labels, "status": "2xx"}

            except httpx.HTTPStatusError as e:
                service_a_service_b_calls_total.add(1, {"status": "error"})
                sb_span.record_exception(e)
                sb_span.set_status(trace.StatusCode.ERROR, str(e))
                status_labels = {**labels, "status": f"{e.response.status_code // 100}xx"}
                logger.error("service-b call failed", extra={"error": str(e)})
                inventory = {"available": -1, "error": "service-b unavailable"}

            except (httpx.ConnectError, httpx.TimeoutException) as e:
                service_a_service_b_calls_total.add(1, {"status": "error"})
                sb_span.record_exception(e)
                sb_span.set_status(trace.StatusCode.ERROR, str(e))
                status_labels = {**labels, "status": "5xx"}
                logger.error("service-b unreachable", extra={"error": str(e)})
                inventory = {"available": -1, "error": "service-b unreachable"}

        total_duration = time.time() - start
        service_a_http_requests.add(1, status_labels)
        service_a_http_request_duration.record(total_duration, labels)

        return {
            "order":     order_data,
            "inventory": inventory,
            "trace_id":  format(trace.get_current_span().get_span_context().trace_id, "032x"),
        }

    finally:
        service_a_active_requests.add(-1, labels)


@app.get("/metrics/health")
async def metrics_health():
    """Estado del pipeline de telemetría."""
    return {
        "otel_collector": OTEL_ENDPOINT,
        "service_b_url": SERVICE_B_URL,
    }