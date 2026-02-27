import time
from datetime import timedelta

import psutil

from .models import SystemMetrics, SelfHealingEvent


def _format_system_uptime():
    """Return host uptime as a short human-readable string."""
    try:
        uptime_seconds = max(0, int(time.time() - psutil.boot_time()))
    except Exception:
        return "Unavailable"

    delta = timedelta(seconds=uptime_seconds)
    days = delta.days
    hours, remainder = divmod(delta.seconds, 3600)
    minutes, _ = divmod(remainder, 60)
    return f"{days}d {hours:02}h {minutes:02}m"


def nav_system_status(request):
    """
    Provide dynamic navbar health/uptime values for authenticated users.

    Uptime shows actual host system uptime.
    Health is based on active self-healing events and anomaly ratio.
    """
    uptime_label = _format_system_uptime()
    default_payload = {
        "nav_health_label": "Healthy",
        "nav_health_class": "is-healthy",
        "nav_uptime_percent": uptime_label,
    }

    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return default_payload

    recent_metrics = list(
        SystemMetrics.objects.filter(user=user).order_by("-timestamp")[:120]
    )
    if not recent_metrics:
        return default_payload

    total = len(recent_metrics)
    anomaly_count = sum(1 for item in recent_metrics if item.anomaly)
    anomaly_ratio = anomaly_count / total

    open_healing = SelfHealingEvent.objects.filter(
        user=user, status__in=["detected", "in_progress"]
    ).count()

    if open_healing >= 3 or anomaly_ratio > 0.22:
        health_label = "Critical"
        health_class = "is-critical"
    elif open_healing > 0 or anomaly_ratio > 0.08:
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
