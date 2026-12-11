"""OpenTelemetry tracing exported over OTLP. The backend is selected by OTEL_* env vars."""

import hashlib
import os
import re

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.requests import RequestsInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

_URL_ATTRIBUTES = ("http.url", "http.target", "url.full", "url.path")
_QUERY = re.compile(r"\?[^#]*")
_USER_PATH = re.compile(r"(/(?:timeline|settings|user/pins)/)[^/?#]+")

_initialized = False


def _scrub_url(value: str) -> str:
    return _USER_PATH.sub(r"\1{redacted}", _QUERY.sub("", value))


class _ScrubbedSpan:
    """Export view of a span; scrubbing happens here because Flask sets URL attributes after span start."""

    def __init__(self, span):
        self._span = span
        self.attributes = {
            key: _scrub_url(value) if key in _URL_ATTRIBUTES and isinstance(value, str) else value
            for key, value in span.attributes.items()
        }

    def __getattr__(self, name):
        return getattr(self._span, name)


class _ScrubbingOTLPSpanExporter(OTLPSpanExporter):
    def export(self, spans):
        return super().export([_ScrubbedSpan(span) for span in spans])


def _token_hash(user_token) -> str:
    return hashlib.sha256(str(user_token).encode()).hexdigest()


def user_attributes(user) -> dict:
    return {
        "user.id": str(user.id),
        "user.hash": _token_hash(user.user_token),
    }


def set_user(user) -> None:
    trace.get_current_span().set_attributes(user_attributes(user))


def set_user_token(user_token) -> None:
    trace.get_current_span().set_attribute("user.hash", _token_hash(user_token))


def _endpoint_configured() -> bool:
    return bool(
        os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
        or os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
    )


def init_tracing() -> None:
    global _initialized
    if _initialized or not _endpoint_configured():
        return

    service_name = os.environ.get("OTEL_SERVICE_NAME", "pebble-qibla-www")
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    # Gunicorn workers must not use --preload: the batch exporter thread does not survive fork.
    provider.add_span_processor(BatchSpanProcessor(_ScrubbingOTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    RequestsInstrumentor().instrument()
    _initialized = True
