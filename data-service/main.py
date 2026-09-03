"""
data-service: FastAPI — Tercer microservicio del laboratorio integrador
Accede a GCP Cloud SQL (PostgreSQL) y AWS RDS según el cloud provider.
Instrumentado con OTel SDK completo siguiendo OTel DB Semantic Conventions.
"""

import logging
import os
import time
import random
import psycopg2
from psycopg2 import pool
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Request
from pythonjsonlogger import jsonlogger

# ── OTel SDK ──────────────────────────────────────────────────────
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
from opentelemetry.sdk.metrics._internal.exemplar import TraceBasedExemplarFilter
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

# ── Config ─────────────────────────────────────────────────────────
OTEL_ENDPOINT   = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "otel-collector:4317")
CLOUD_PROVIDER  = os.getenv("CLOUD_PROVIDER", "gcp")
APP_VERSION     = os.getenv("APP_VERSION", "1.0.0")
ENV             = os.getenv("ENVIRONMENT", "production")

DB_DSN = os.getenv("DATABASE_URL", "postgresql://app:secret@postgres-svc:5432/appdb")

# ── OTel Resource ──────────────────────────────────────────────────
resource = Resource.create({
    SERVICE_NAME:    "data-service",
    SERVICE_VERSION: APP_VERSION,
    "deployment.environment": ENV,
    "cloud.provider": os.getenv("CLOUD_PROVIDER", "gcp"),
    "host.name":     os.getenv("HOSTNAME", "local"),
    "db.system": "postgresql",
    "db.provider": "cloud-sql" if CLOUD_PROVIDER == "gcp" else "rds",
})

# ── TracerProvider ─────────────────────────────────────────────────
tracer_provider = TracerProvider(resource=resource)
otlp_span_exporter = OTLPSpanExporter(endpoint=OTEL_ENDPOINT, insecure=True)
tracer_provider.add_span_processor(BatchSpanProcessor(otlp_span_exporter))
trace.set_tracer_provider(tracer_provider)
tracer = trace.get_tracer("data-service", APP_VERSION)

# ── MeterProvider ──────────────────────────────────────────────────
otlp_metric_exporter = OTLPMetricExporter(endpoint=OTEL_ENDPOINT, insecure=True)
otlp_metric_reader   = PeriodicExportingMetricReader(otlp_metric_exporter, export_interval_millis=15000)

duration_view = View(
    instrument_type=None,
    instrument_name="db_query_duration_seconds",
    aggregation=ExplicitBucketHistogramAggregation(
        boundaries=[0.005, 0.010, 0.025, 0.050, 0.075,
                    0.1, 0.25, 0.5, 0.75, 1.0,
                    2.5, 5.0, 7.5, 10.0]
    ),
)

meter_provider = MeterProvider(
        resource=resource,
        metric_readers=[otlp_metric_reader],
        exemplar_filter=TraceBasedExemplarFilter(),
        views=[duration_view],
    )

metrics.set_meter_provider(meter_provider)
meter = metrics.get_meter("data-service", APP_VERSION)

# ── Instrumentos de métricas ───────────────────────────────────────
db_query_duration = meter.create_histogram(
    "db_query_duration_seconds",
    description="Latencia de queries a Cloud SQL / RDS",
    unit="s",
    explicit_bucket_boundaries_advisory=[
            0.005, 0.010, 0.025, 0.050, 0.075,
            0.1,   0.25,  0.5,   0.75,  1.0,
            2.5,   5.0,   7.5,   10.0,
        ],
)
db_connections_active = meter.create_up_down_counter(
    "db_connections_active",
    description="Conexiones activas a la base de datos",
    unit="1",
)
db_errors_total = meter.create_counter(
    "db_errors_total",
    description="Total errores de base de datos",
    unit="1",
)
data_requests_total = meter.create_counter(
    "data_requests_total",
    description="Total requests al data-service",
    unit="1",
)

# ── Logging estructurado ───────────────────────────────────────────
class OtelJsonFormatter(jsonlogger.JsonFormatter):
    def add_fields(self, log_record, record, message_dict):
        super().add_fields(log_record, record, message_dict)
        span = trace.get_current_span()
        ctx  = span.get_span_context()
        if ctx and ctx.is_valid:
            log_record["trace_id"] = format(ctx.trace_id, "032x")
            log_record["span_id"]  = format(ctx.span_id, "016x")
        log_record["service"]       = "data-service"
        log_record["cloud_provider"] = CLOUD_PROVIDER

handler = logging.StreamHandler()
handler.setFormatter(OtelJsonFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
logging.basicConfig(level=logging.INFO, handlers=[handler])
logger = logging.getLogger("data-service")

# ── Auto-instrumentación ───────────────────────────────────────────
HTTPXClientInstrumentor().instrument(tracer_provider=tracer_provider)
Psycopg2Instrumentor().instrument(tracer_provider=tracer_provider)

# ── DB helpers ─────────────────────────────────────────────────────
# ✅ FIX: pool más pequeño para no agotar max_connections de Postgres
# con múltiples réplicas + otros servicios compartiendo la misma instancia
db_pool = None

def get_connection():
    return db_pool.getconn()

def release_connection(conn):
    if conn is not None:
        db_pool.putconn(conn)

# ── App ────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    global db_pool

    # ✅ FIX: crear el pool con retry/backoff dentro del lifespan
    # en vez de a nivel de módulo, para no matar el proceso completo
    # si Postgres rechaza la conexión inicial (too many clients)
    retries = 5
    last_error = None
    for attempt in range(1, retries + 1):
        try:
            db_pool = pool.ThreadedConnectionPool(
                minconn=5,
                maxconn=30,
                dsn=DB_DSN,
            )
            logger.info("Pool de conexiones a DB creado exitosamente", extra={
                "attempt": attempt,
                "cloud_provider": CLOUD_PROVIDER,
            })
            break
        except psycopg2.OperationalError as e:
            last_error = e
            wait = 2 ** attempt
            logger.warning("Fallo al crear pool de DB, reintentando", extra={
                "attempt": attempt,
                "max_retries": retries,
                "wait_seconds": wait,
                "error": str(e),
            })
            time.sleep(wait)
    else:
        logger.error("No se pudo crear el pool de DB tras reintentos", extra={
            "error": str(last_error),
        })
        raise RuntimeError(f"No se pudo conectar a la base de datos tras {retries} intentos: {last_error}")

    logger.info("data-service iniciando", extra={
        "cloud_provider": CLOUD_PROVIDER,
        "db_dsn_host": DB_DSN.split("@")[-1].split("/")[0],
    })
    yield
    db_pool.closeall()
    tracer_provider.shutdown()
    meter_provider.shutdown()

app = FastAPI(
    title="Data Service",
    description="Tercer microservicio — acceso a Cloud SQL / RDS con OTel DB Semantic Conventions",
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
        endpoint = (
            route.path
            if route and hasattr(route, "path")
            else request.url.path
        )

        method = request.method
        status = str(response.status_code) if response else "500"

        labels = {
            "endpoint": endpoint,
            "method": method,
            "status": status,
        }
        
        data_requests_total.add(1,labels)
       
      
# ── Endpoints ────


@app.get("/health")
async def health():
    return {"status": "ok", "service": "data-service", "cloud": CLOUD_PROVIDER}


@app.get("/data/products")
async def get_products(category: str = "all"):
    """
    Consulta catálogo de productos desde Cloud SQL (GCP) o RDS (AWS).
    Implementa OTel DB Semantic Conventions:
    - db.system: postgresql
    - db.operation: SELECT
    - db.sql.table: products
    - db.statement: (query completa)
    """
    
    start = time.time()
    db_connections_active.add(1)
    conn = None
    cur = None

    with tracer.start_as_current_span(
        "db.query.products",
        kind=trace.SpanKind.CLIENT,
        attributes={
            "db.system":      "postgresql",
            "db.name":        "appdb",
            "db.operation":   "SELECT",
            "db.sql.table":   "products",
            "db.user":        "app",
            "db.connection_string": f"{CLOUD_PROVIDER}-db",
            "query.category": category,
            "query.cloud":    CLOUD_PROVIDER,
        }
    ) as span:
        try:
            conn = get_connection()
            cur  = conn.cursor()

            query = "SELECT id, name, category, price, stock FROM products"
            params = []
            if category != "all":
                query += " WHERE category = %s"
                params.append(category)
            query += " LIMIT 50"

            span.set_attribute("db.statement", query)

            cur.execute(query, params)
            rows = cur.fetchall()

            duration = time.time() - start
            db_query_duration.record(duration, {
                "operation":  "SELECT",
                "table":      "products",
                "cloud":      CLOUD_PROVIDER,
                "db.provider": "cloud-sql" if CLOUD_PROVIDER == "gcp" else "rds",
            })

            span.set_attribute("db.rows_returned", len(rows))
            span.set_attribute("db.query_duration_ms", round(duration * 1000, 2))
            span.set_status(trace.StatusCode.OK)

            logger.info("Products query completada", extra={
                "rows":     len(rows),
                "category": category,
                "duration": round(duration, 4),
                "cloud":    CLOUD_PROVIDER,
            })

            return {
                "products":      [{"id": r[0], "name": r[1], "category": r[2],
                                   "price": float(r[3]), "stock": r[4]} for r in rows],
                "count":         len(rows),
                "cloud_provider": CLOUD_PROVIDER,
                "db_provider":   "Cloud SQL" if CLOUD_PROVIDER == "gcp" else "RDS",
                "trace_id":      format(trace.get_current_span().get_span_context().trace_id, "032x"),
            }

        except HTTPException:
            raise
        except Exception as e:
            db_errors_total.add(1, {"operation": "SELECT", "cloud": CLOUD_PROVIDER})
            span.record_exception(e)
            span.set_status(trace.StatusCode.ERROR, str(e))
            logger.error("DB query fallida", extra={"error": str(e), "cloud": CLOUD_PROVIDER})
            raise HTTPException(status_code=500, detail=f"DB error: {str(e)}")
        finally:
            db_connections_active.add(-1)
            if cur is not None:
                cur.close()

            if conn is not None:
                release_connection(conn)


@app.get("/data/analytics/{product_id}")
async def get_product_analytics(product_id: str):
    """
    Query analítica más costosa — para demostrar latencia en el flame graph.
    Simula un JOIN con tabla de ventas y cálculo de métricas agregadas.
    """
    with tracer.start_as_current_span(
        "db.query.analytics",
        kind=trace.SpanKind.CLIENT,
        attributes={
            "db.system":     "postgresql",
            "db.operation":  "SELECT",
            "db.sql.table":  "sales",
            "db.statement":  "SELECT AVG(quantity), SUM(revenue) FROM sales WHERE product_id = ?",
            "product.id":    product_id,
            "query.type":    "analytics",
        }
    ) as span:
        try:
            simulated_latency = random.uniform(0.05, 0.3)
            time.sleep(simulated_latency)

            db_query_duration.record(simulated_latency, {
                "operation":   "SELECT",
                "table":       "sales",
                "cloud":       CLOUD_PROVIDER,
                "db.provider": "cloud-sql" if CLOUD_PROVIDER == "gcp" else "rds",
            })

            span.set_attribute("db.query_duration_ms", round(simulated_latency * 1000, 2))
            span.set_attribute("analytics.simulated", True)
            span.set_status(trace.StatusCode.OK)

            result = {
                "product_id":     product_id,
                "avg_quantity":   round(random.uniform(1, 10), 2),
                "total_revenue":  round(random.uniform(1000, 50000), 2),
                "query_duration": round(simulated_latency * 1000, 2),
                "trace_id":       format(trace.get_current_span().get_span_context().trace_id, "032x"),
            }
            return result

        except Exception as e:
            db_errors_total.add(1, {"operation": "SELECT", "cloud": CLOUD_PROVIDER})
            span.record_exception(e)
            span.set_status(trace.StatusCode.ERROR, str(e))
            logger.error("Analytics query fallida", extra={"error": str(e), "cloud": CLOUD_PROVIDER})
            raise HTTPException(status_code=500, detail=f"Analytics error: {str(e)}")