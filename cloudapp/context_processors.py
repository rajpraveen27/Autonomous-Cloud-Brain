import time
from datetime import timedelta

import psutil
from django.utils import timezone

from .models import SystemMetrics, SelfHealingEvent


APP_START_TIME = time.time()


def _format_app_uptime():
    """Return current Django process uptime as a short human-readable string."""
    uptime_seconds = max(0, int(time.time() - APP_START_TIME))

    delta = timedelta(seconds=uptime_seconds)
    days = delta.days
    hours, remainder = divmod(delta.seconds, 3600)
    minutes, _ = divmod(remainder, 60)
    return f"{days}d {hours:02}h {minutes:02}m"


def build_nav_status_payload(user):
    """Return the current topbar health and uptime labels for a user."""
    uptime_label = _format_app_uptime()
    default_payload = {
        "nav_health_label": "Healthy",
        "nav_health_class": "is-healthy",
        "nav_uptime_percent": uptime_label,
    }

    if not user or not user.is_authenticated:
        return default_payload

    # Auto-resolve stale open healing events older than 10 minutes
    stale_cutoff = timezone.now() - timedelta(minutes=10)
    stale_events = SelfHealingEvent.objects.filter(
        user=user,
        status__in=["detected", "in_progress"],
        updated_at__lt=stale_cutoff,
    )
    stale_events.update(status="resolved", resolved_at=timezone.now())

    recent_metrics = list(
        SystemMetrics.objects.filter(user=user).order_by("-timestamp")[:30]
    )
    if not recent_metrics:
        return default_payload

    total = len(recent_metrics)
    anomaly_count = sum(1 for item in recent_metrics if item.anomaly)
    anomaly_ratio = anomaly_count / total

    open_healing = SelfHealingEvent.objects.filter(
        user=user, status__in=["detected", "in_progress"]
    ).count()

    if open_healing >= 3 or anomaly_ratio > 0.30:
        health_label = "Critical"
        health_class = "is-critical"
    elif open_healing > 0 or anomaly_ratio > 0.15:
        health_label = "Warning"
        health_class = "is-warning"
    else:
        health_label = "Healthy"
        health_class = "is-healthy"

    return {
        "nav_health_label": health_label,
        "nav_health_class": health_class,
        "nav_uptime_percent": uptime_label,
    }


def nav_system_status(request):
    """
    Provide dynamic navbar health/uptime values for authenticated users.

    Uptime shows how long this Django app process has been running.
    Health is based on active self-healing events and anomaly ratio.
    """
    return build_nav_status_payload(getattr(request, "user", None))
