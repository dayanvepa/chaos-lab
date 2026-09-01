"""
service-b: FastAPI — Servicio de inventario
Recibe llamadas de service-a, consulta inventario en PostgreSQL.
Continúa el trace distribuido iniciado por service-a mediante W3C TraceContext.
"""

import logging
import os
import time
import random
from urllib import request
import psycopg2
from psycopg2 import pool
from fastapi import FastAPI, HTTPException, Request
from pythonjsonlogger import jsonlogger
from contextlib import asynccontextmanager

# ── OTel SDK ─────────────────────────────────────────────────────────────────
from opentelemetry import trace, metrics
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.view import View, ExplicitBucketHistogramAggregation
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource, SERVICE_NAME, SERVICE_VERSION
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.psycopg2 import Psycopg2Instrumentor

# ── Config ────────────────────────────────────────────────────────────────────
OTEL_ENDPOINT   = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "otel-collector:4317")
DB_DSN          = os.getenv("DATABASE_URL", "postgresql://app:secret@postgres:5432/appdb")
ENV             = os.getenv("ENVIRONMENT", "production")
APP_VERSION     = os.getenv("APP_VERSION", "1.0.0")

# ── OTel Resource ─────────────────────────────────────────────────────────────
resource = Resource.create({
    SERVICE_NAME:    "service-b",
    SERVICE_VERSION: APP_VERSION,
    "deployment.environment": ENV,
    "cloud.provider": os.getenv("CLOUD_PROVIDER", "gcp"),
})

# ── TracerProvider ────────────────────────────────────────────────────────────
tracer_provider = TracerProvider(resource=resource)
tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=OTEL_ENDPOINT, insecure=True)))
trace.set_tracer_provider(tracer_provider)
tracer = trace.get_tracer("service-b", APP_VERSION)

# ── MeterProvider ─────────────────────────────────────────────────────────────
otlp_metric_reader = PeriodicExportingMetricReader(
    OTLPMetricExporter(endpoint=OTEL_ENDPOINT, insecure=True),
    export_interval_millis=15000,
)

duration_view = View(
    instrument_type=None,
    instrument_name="service_b_http_request_duration_seconds",
    aggregation=ExplicitBucketHistogramAggregation(
        boundaries=[0.005, 0.010, 0.025, 0.050, 0.075,
                    0.1, 0.25, 0.5, 0.75, 1.0,
                    2.5, 5.0, 7.5, 10.0]
    ),
) 

meter_provider = MeterProvider(
    resource=resource,
    metric_readers=[ otlp_metric_reader],
    views=[duration_view],
)
metrics.set_meter_provider(meter_provider)
meter = metrics.get_meter("service-b", APP_VERSION)

# ── Instrumentos de métricas ──────────────────────────────────────────────────
inventory_requests = meter.create_counter(
    "inventory_requests_total",
    description="Total consultas de inventario procesadas",
    unit="1",
)
inventory_query_duration = meter.create_histogram(
    "inventory_query_duration_seconds",
    description="Latencia de consultas de inventario a PostgreSQL",
    unit="s",
)
cache_hits = meter.create_counter(
    "inventory_cache_hits_total",
    description="Cache hits en consultas de inventario (en memoria)",
    unit="1",
)



service_b_http_request_duration = meter.create_histogram(
    "service_b_http_request_duration_seconds",
    description="Distribución de latencia de requests HTTP de service-b",
    unit="s",
    explicit_bucket_boundaries_advisory=[
        0.005, 0.010, 0.025, 0.050, 0.075,
        0.1,   0.25,  0.5,   0.75,  1.0,
        2.5,   5.0,   7.5,   10.0,
    ],
)

service_b_http_requests = meter.create_counter(
    "service_b_http_requests_total",
    description="Total HTTP requests recibidos por service-b",
)

# ── Logging estructurado con trace_id ─────────────────────────────────────────
class OtelJsonFormatter(jsonlogger.JsonFormatter):
    def add_fields(self, log_record, record, message_dict):
        super().add_fields(log_record, record, message_dict)

        current_span = trace.get_current_span()
        span_context = current_span.get_span_context()

        if span_context.is_valid:
            log_record["trace_id"] = format(
                span_context.trace_id,
                "032x",
            )
            log_record["span_id"] = format(
                span_context.span_id,
                "016x",
            )

        log_record["service"] = "service-b"
        log_record["version"] = APP_VERSION
        log_record["environment"] = ENV


handler = logging.StreamHandler()
handler.setFormatter(
    OtelJsonFormatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s"
    )
)

logging.basicConfig(
    level=logging.INFO,
    handlers=[handler],
)

logger = logging.getLogger("service-b")

# ── Auto-instrumentación ──────────────────────────────────────────────────────
# FastAPIInstrumentor: extrae automáticamente el header traceparent
# y continúa el trace iniciado por service-a — sin ninguna línea extra de código.
Psycopg2Instrumentor().instrument(tracer_provider=tracer_provider)

# ── Cache en memoria (simulación) ─────────────────────────────────────────────
_inventory_cache: dict[str, dict] = {}

# ── Connection Pool PostgreSQL ────────────────────────────────────────────────
db_pool = pool.ThreadedConnectionPool(
    minconn=5,
    maxconn=50,
    dsn=DB_DSN,
)

def get_db_connection():
    return db_pool.getconn()

def release_db_connection(conn):
    if conn is not None:
        db_pool.putconn(conn)


def get_current_trace_id() -> str:
    """
    Obtiene el trace_id del span HTTP activo creado por FastAPIInstrumentor.
    """
    current_span = trace.get_current_span()
    span_context = current_span.get_span_context()

    if not span_context.is_valid:
        return "00000000000000000000000000000000"

    return format(
        span_context.trace_id,
        "032x",
    )


# ── App ───────────────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    #start_http_server(PROMETHEUS_PORT)
    logger.info("Service B started")
    yield
    db_pool.closeall()
    tracer_provider.shutdown()
    meter_provider.shutdown()

app = FastAPI(
    title="Service B",
    description="Microservicio de inventario — OTel end-to-end lab",
    version=APP_VERSION,
    lifespan=lifespan,
)

FastAPIInstrumentor.instrument_app(app, tracer_provider=tracer_provider)

@app.middleware("http")
async def http_metrics_middleware(request: Request, call_next):
    start = time.time()
    response = None

    try:
        response = await call_next(request)
        return response
    finally:
        duration_seconds = time.time() - start

        route = request.scope.get("route")
        endpoint = route.path if route and hasattr(route, "path") else request.url.path
        method = request.method
        status = str(response.status_code) if response else "500"

        service_b_http_requests.add(
            1,
            {
                "endpoint": endpoint,
                "method": method,
                "status": status,
            },
        )

        service_b_http_request_duration.record(
            duration_seconds,
            {
                "endpoint": endpoint,
                "method": method,
                "status": str(status),
            },
        )

@app.get("/health")
async def health():
    return {"status": "ok", "service": "service-b"}


@app.get("/inventory/{product_id}")
async def get_inventory(product_id: str):
    """
    Retorna disponibilidad de inventario para un producto.
    El trace_id es el MISMO que el de service-a — propagado vía W3C TraceContext.
    El flame graph en Jaeger mostrará este span como hijo del span de service-a.
    """
    
    trace_id = get_current_trace_id()
    inventory_requests.add(1, {"product": product_id})

    logger.info("Inventory request received",
        extra={
            "product_id": product_id,
            "trace_id": trace_id,
        },
    )

    # ── Verificar cache en memoria ────────────────────────────────────────────
    if product_id in _inventory_cache:
        with tracer.start_as_current_span(
            "inventory.cache.hit",
            attributes={"cache.type": "in-memory", "product.id": product_id}
        ) as cache_span:
            cache_hits.add(1, {"product": product_id})
            cache_span.set_attribute("inventory.cache_hit", True,)
            logger.info("Cache hit", extra={"product_id": product_id,  "trace_id": trace_id,})
            return { **_inventory_cache[product_id],  "trace_id": trace_id,}

    # ── Custom span: consulta DB de inventario ────────────────────────────────
    with tracer.start_as_current_span(
        "inventory.db.fetch",
        kind=trace.SpanKind.CLIENT,
        attributes={
            "db.system":    "postgresql",
            "db.operation": "SELECT",
            "db.name":      "appdb",
            "product.id":   product_id,
        }
    ) as span:
        try:
            db_start = time.time()

            conn = get_db_connection()
            cur = conn.cursor()

            # Simular latencia variable de DB (p50=10ms, p99=150ms)
            time.sleep(random.uniform(0.01, 0.15))

            cur.execute(
                "SELECT product_id, available, warehouse, last_updated "
                "FROM inventory WHERE product_id = %s",
                (product_id,)
            )
            row = cur.fetchone()
            duration = time.time() - db_start
            inventory_query_duration.record(duration, {"operation": "SELECT"})

            if not row:
                span.set_status(trace.StatusCode.ERROR, "Product not found")
                raise HTTPException(status_code=404, detail=f"Product {product_id} not found")

            result = {
                "product_id":   row[0],
                "available":    row[1],
                "warehouse":    row[2],
                "last_updated": str(row[3]),
            }

            span.set_attribute("inventory.available", result["available"])
            span.set_attribute("inventory.warehouse", result["warehouse"])
            span.set_status(trace.StatusCode.OK)

            # Actualizar cache
            _inventory_cache[product_id] = result

            logger.info(
                "Inventory fetched from DB",
                extra={
                    "product_id": product_id,
                    "available":  result["available"],
                    "duration_s": round(duration, 4),
                     "trace_id": trace_id,
                }
            )
            return {  **result,  "trace_id": trace_id,   }

        except HTTPException:
            raise
        except Exception as e:
            span.record_exception(e)
            span.set_status(trace.StatusCode.ERROR, str(e))
            logger.error("Inventory DB query failed", extra={"error": str(e), "product_id": product_id, "trace_id": trace_id,},)
            raise HTTPException(status_code=500, detail="Inventory service error")

        finally:
            if cur is not None:
                cur.close()

            if conn is not None:
                 release_db_connection(conn)


@app.post("/inventory/{product_id}/reserve")
async def reserve_inventory(product_id: str, quantity: int = 1):
    """
    Custom span de lógica de negocio: reservar unidades de inventario.
    Demuestra spans anidados en el mismo servicio.
    """
    with tracer.start_as_current_span(
        "inventory.business.reserve",
        attributes={
            "product.id":        product_id,
            "reservation.units": quantity,
        }
    ) as span:
        trace_id = get_current_trace_id()
        logger.info("Reserving inventory", extra={"product_id": product_id, "quantity": quantity})

        # Simular validación de negocio
        with tracer.start_as_current_span("inventory.validate.stock") as val_span:
            time.sleep(random.uniform(0.005, 0.02))
            available = random.randint(0, 100)
            val_span.set_attribute("stock.available", available)

            if available < quantity:
                val_span.set_status(trace.StatusCode.ERROR, "Insufficient stock")
                span.set_status(trace.StatusCode.ERROR, "Reservation failed")
                raise HTTPException(status_code=409, detail="Insufficient stock")

        span.set_attribute("reservation.approved", True)
        span.set_status(trace.StatusCode.OK)

        # Invalidar cache
        _inventory_cache.pop(product_id, None)

        return {"reserved": quantity, "product_id": product_id, "status": "confirmed", "trace_id": trace_id,}

@app.get("/telemetry/health")
async def telemetry_health():
    """Estado del pipeline de telemetría."""
    return {
        "otel_collector": OTEL_ENDPOINT,
    }