import psutil
import logging
import json
from datetime import timedelta
import time
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth import login
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from .models import SystemMetrics, SelfHealingEvent
from .ml_model import predict_scaling
from .context_processors import build_nav_status_payload
from .assistant import get_assistant_response

logger = logging.getLogger(__name__)


OPEN_HEALING_STATES = ['detected', 'in_progress']
_IO_SNAPSHOT = {
    "time": None,
    "net_bytes_total": None,
    "disk_bytes_total": None,
}


def _init_io_snapshot():
    """Seed the IO snapshot at import time so the first API call has a baseline."""
    try:
        net = psutil.net_io_counters()
        _IO_SNAPSHOT["net_bytes_total"] = int(net.bytes_sent + net.bytes_recv)
    except Exception:
        pass
    try:
        disk = psutil.disk_io_counters()
        if disk:
            _IO_SNAPSHOT["disk_bytes_total"] = int(disk.read_bytes + disk.write_bytes)
    except Exception:
        pass
    _IO_SNAPSHOT["time"] = time.time()


_init_io_snapshot()


def _issue_from_metric(metric):
    """Map system metric anomalies to self-healing issue events."""
    cpu = metric.cpu_usage
    memory = metric.memory_usage

    if cpu > 95 and memory > 97:
        return ("Failover", "Detected critical resource saturation. Switching to backup resources.", "critical")
    if cpu > 95:
        return ("Restart", "Detected CPU saturation. Restarting overloaded workers.", "warning")
    if memory > 97:
        return ("Cleanup", "Detected memory pressure. Running automated cleanup.", "warning")
    if metric.anomaly or cpu > 93 or memory > 96:
        return ("Rebalance", "Detected load imbalance. Redistributing traffic.", "info")
    return None


def _auto_progress_healing(user):
    """Automatically move open remediation events toward resolution."""
    open_events = list(
        SelfHealingEvent.objects.filter(user=user, status__in=OPEN_HEALING_STATES).order_by('created_at')[:4]
    )
    for event in open_events:
        if event.status == 'detected':
            event.status = 'in_progress'
            event.detail = f"{event.detail} Auto-remediation started."
            event.save(update_fields=['status', 'detail', 'updated_at'])
        elif event.status == 'in_progress':
            event.status = 'resolved'
            event.resolved_at = timezone.now()
            event.detail = f"{event.detail} Auto-remediation completed."
            event.save(update_fields=['status', 'resolved_at', 'detail', 'updated_at'])


def _run_self_healing(user, metric):
    """Detect new issues from latest metrics and auto-resolve active ones."""
    _auto_progress_healing(user)

    issue = _issue_from_metric(metric)
    if not issue:
        return

    title, detail, severity = issue
    recent_duplicate = SelfHealingEvent.objects.filter(
        user=user,
        title=title,
        status__in=OPEN_HEALING_STATES,
        created_at__gte=timezone.now() - timedelta(minutes=3)
    ).exists()
    if recent_duplicate:
        return

    SelfHealingEvent.objects.create(
        user=user,
        source_metric=metric,
        title=title,
        detail=detail,
        status='detected',
        severity=severity,
    )


def _build_self_healing_context(user, limit=10):
    """Build counters and event rows for the self-healing UI."""
    qs = SelfHealingEvent.objects.filter(user=user).order_by('-created_at')
    total_events = qs.count()
    resolved_events = qs.filter(status='resolved').count()
    in_progress_events = qs.filter(status__in=OPEN_HEALING_STATES).count()
    success_rate = 100 if total_events == 0 else round((resolved_events / total_events) * 100)

    class_map = {
        'resolved': 'is-resolved',
        'in_progress': 'is-in-progress',
        'detected': 'is-detected',
    }
    rows = []
    for event in qs[:limit]:
        rows.append({
            "id": event.id,
            "title": event.title,
            "detail": event.detail,
            "state": event.status.replace('_', ' '),
            "state_class": class_map.get(event.status, 'is-detected'),
            "time": event.updated_at.strftime("%H:%M:%S"),
        })

    return {
        "total_events": total_events,
        "resolved_events": resolved_events,
        "in_progress_events": in_progress_events,
        "success_rate": success_rate,
        "healing_events": rows,
    }


def _build_activity_log_context(user, limit=40):
    """Build a merged activity timeline from healing and metrics events."""
    healing_rows = []
    class_map = {
        'resolved': 'is-resolved',
        'in_progress': 'is-in-progress',
        'detected': 'is-detected',
    }
    for event in SelfHealingEvent.objects.filter(user=user).order_by('-updated_at')[:limit]:
        healing_rows.append({
            "kind": "self_healing",
            "time": event.updated_at,
            "time_label": event.updated_at.strftime("%H:%M:%S"),
            "line_class": class_map.get(event.status, 'is-detected'),
            "message": f"[Self-Healing] {event.title}: {event.detail} ({event.status.replace('_', '-')})",
        })

    metric_rows = []
    for metric in SystemMetrics.objects.filter(user=user).order_by('-timestamp')[:limit]:
        if metric.anomaly:
            metric_class = 'is-detected'
            metric_message = (
                f"[Metrics] Anomaly detected. CPU {metric.cpu_usage}%, "
                f"Memory {metric.memory_usage}%, Scaling {metric.get_scaling_decision_display()}."
            )
        else:
            metric_class = 'is-resolved'
            metric_message = (
                f"[Metrics] Stable check. CPU {metric.cpu_usage}%, "
                f"Memory {metric.memory_usage}%, Scaling {metric.get_scaling_decision_display()}."
            )
        metric_rows.append({
            "kind": "metrics",
            "time": metric.timestamp,
            "time_label": metric.timestamp.strftime("%H:%M:%S"),
            "line_class": metric_class,
            "message": metric_message,
        })

    entries = sorted(healing_rows + metric_rows, key=lambda row: row["time"], reverse=True)[:limit]
    return {
        "activity_entries": entries,
        "activity_count": len(entries),
    }


def _decision_confidence(cpu, memory, scaling_label):
    """Estimate confidence from current resource pressure and scaling label."""
    avg = (cpu + memory) / 2
    label = (scaling_label or "").lower()

    if "up" in label:
        raw = 55 + (max(cpu, memory) * 0.4)
        return int(max(45, min(98, round(raw))))
    if "down" in label:
        raw = 55 + ((100 - avg) * 0.4)
        return int(max(45, min(98, round(raw))))

    # Stable confidence is highest when load stays near the middle band.
    raw = 92 - (abs(avg - 50) * 0.9)
    return int(max(45, min(96, round(raw))))


def _system_connection_count():
    """Best-effort connection count from the running host."""
    try:
        return len(psutil.net_connections(kind='inet'))
    except Exception:
        try:
            counters = psutil.net_io_counters()
            return max(0, int((counters.packets_sent + counters.packets_recv) / 500))
        except Exception:
            return 0


def _system_io_rates():
    """Return best-effort network/disk throughput rates in KB/s."""
    now = time.time()
    try:
        net = psutil.net_io_counters()
        net_total = int(net.bytes_sent + net.bytes_recv)
    except Exception:
        net_total = None

    try:
        disk = psutil.disk_io_counters()
        if disk:
            disk_total = int(disk.read_bytes + disk.write_bytes)
        else:
            disk_total = None
    except Exception:
        disk_total = None

    prev_time = _IO_SNAPSHOT["time"]
    prev_net = _IO_SNAPSHOT["net_bytes_total"]
    prev_disk = _IO_SNAPSHOT["disk_bytes_total"]

    _IO_SNAPSHOT["time"] = now
    _IO_SNAPSHOT["net_bytes_total"] = net_total
    _IO_SNAPSHOT["disk_bytes_total"] = disk_total

    if prev_time is None:
        return {"network_kbps": 0.0, "disk_kbps": 0.0}

    elapsed = max(0.001, now - prev_time)
    network_kbps = 0.0
    disk_kbps = 0.0

    if net_total is not None and prev_net is not None:
        network_kbps = max(0.0, (net_total - prev_net) / elapsed / 1024)
    if disk_total is not None and prev_disk is not None:
        disk_kbps = max(0.0, (disk_total - prev_disk) / elapsed / 1024)

    return {
        "network_kbps": round(network_kbps, 1),
        "disk_kbps": round(disk_kbps, 1),
    }


def _build_metrics_context(user):
    """Generate one metrics sample, persist it, and return render context."""
    cpu = round(psutil.cpu_percent(interval=0.3), 2)
    memory = round(psutil.virtual_memory().percent, 2)
    scaling_decision = predict_scaling(cpu, memory)
    is_anomaly = cpu > 93 or memory > 97
    io_rates = _system_io_rates()

    # Periodic cleanup: keep only the last 200 records per user
    total_count = SystemMetrics.objects.filter(user=user).count()
    if total_count > 250:
        cutoff = SystemMetrics.objects.filter(user=user).order_by('-timestamp')[200:201]
        if cutoff:
            SystemMetrics.objects.filter(user=user, timestamp__lt=cutoff[0].timestamp).delete()

    with transaction.atomic():
        metric = SystemMetrics.objects.create(
            user=user,
            cpu_usage=cpu,
            memory_usage=memory,
            scaling_decision=scaling_decision.lower().replace(' ', '_'),
            anomaly=is_anomaly
        )
    _run_self_healing(user, metric)

    last_records = SystemMetrics.objects.filter(
        user=user
    ).order_by('-timestamp')[:10]

    scaling_class = 'scaling-stable'
    if 'Up' in scaling_decision:
        scaling_class = 'scaling-up'
    elif 'Down' in scaling_decision:
        scaling_class = 'scaling-down'

    return {
        'cpu': cpu,
        'memory': memory,
        'scaling': scaling_decision,
        'scaling_class': scaling_class,
        'anomaly': is_anomaly,
        'records': last_records,
        'system_connections': _system_connection_count(),
        'network_kbps': io_rates["network_kbps"],
        'disk_kbps': io_rates["disk_kbps"],
    }

def register_view(request):
    """Handle user registration."""
    form = UserCreationForm(request.POST or None)
    if form.is_valid():
        try:
            user = form.save()
            login(request, user)
            logger.info(f"New user registered: {user.username}")
            return redirect('dashboard')
        except Exception as e:
            logger.error(f"Registration error: {str(e)}")
            form.add_error(None, "Registration failed. Please try again.")
    
    return render(request, 'register.html', {'form': form})


def index(request):
    """Root view: redirect authenticated users to dashboard, others to login."""
    if request.user.is_authenticated:
        return redirect('dashboard')
    return redirect('login')

def logout_done(request):
    """View for displaying logout confirmation page."""
    return render(request, 'logout.html')

@login_required
def dashboard(request):
    """Overview page showing cloud metrics and AI decisions."""
    try:
        context = _build_metrics_context(request.user)
        logger.info(
            "Overview accessed by %s - CPU: %s%%, Memory: %s%%",
            request.user.username,
            context['cpu'],
            context['memory']
        )
        return render(request, 'dashboard.html', context)
    
    except Exception as e:
        logger.error(f"Dashboard error for user {request.user.username}: {str(e)}")
        return render(request, 'error.html', {
            'error': "Failed to load dashboard. Please try again."
        }, status=500)


@login_required
def metrics(request):
    """Detailed metrics page."""
    try:
        context = _build_metrics_context(request.user)
        return render(request, 'metrics.html', context)
    except Exception as e:
        logger.error(f"Metrics page error for user {request.user.username}: {str(e)}")
        return render(request, 'error.html', {
            'error': "Failed to load metrics page. Please try again."
        }, status=500)


@login_required
def ml_scaling(request):
    """ML scaling decisions page."""
    try:
        context = _build_metrics_context(request.user)
        records = list(context['records'])

        scaling = context['scaling']
        if 'Up' in scaling:
            decision = "Scale Up"
            decision_class = "is-up"
            decision_symbol = "UP"
            active_instances = 12
            summary = (
                f"High load detected: CPU {context['cpu']}%, Memory {context['memory']}%. "
                "Additional resources recommended."
            )
        elif 'Down' in scaling:
            decision = "Scale Down"
            decision_class = "is-down"
            decision_symbol = "DN"
            active_instances = 6
            summary = (
                f"Low utilization: CPU {context['cpu']}%, Memory {context['memory']}%. "
                "Resources can be reclaimed."
            )
        else:
            decision = "Stable"
            decision_class = "is-stable"
            decision_symbol = "--"
            active_instances = 10
            summary = (
                f"Optimal range: CPU {context['cpu']}%, Memory {context['memory']}%. "
                "No scaling needed."
            )

        confidence = _decision_confidence(context['cpu'], context['memory'], scaling)
        history = []
        for record in records:
            label = record.get_scaling_decision_display()
            lower = label.lower()
            if "up" in lower:
                state = "Scale Up"
                state_class = "is-up"
                symbol = "UP"
                detail = (
                    f"High load detected: CPU {record.cpu_usage}%, "
                    f"Memory {record.memory_usage}%."
                )
            elif "down" in lower:
                state = "Scale Down"
                state_class = "is-down"
                symbol = "DN"
                detail = (
                    f"Low utilization: CPU {record.cpu_usage}%, "
                    f"Memory {record.memory_usage}%."
                )
            else:
                state = "Stable"
                state_class = "is-stable"
                symbol = "--"
                detail = (
                    f"Optimal range: CPU {record.cpu_usage}%, "
                    f"Memory {record.memory_usage}%. No scaling needed."
                )
            history.append({
                "state": state,
                "state_class": state_class,
                "symbol": symbol,
                "confidence": _decision_confidence(record.cpu_usage, record.memory_usage, label),
                "detail": detail,
                "timestamp": record.timestamp.strftime("%H:%M:%S"),
            })

        context.update({
            "decision": decision,
            "decision_class": decision_class,
            "decision_symbol": decision_symbol,
            "decision_summary": summary,
            "confidence": confidence,
            "active_instances": active_instances,
            "history": history,
        })
        return render(request, 'ml_scaling.html', context)
    except Exception as e:
        logger.error(f"ML scaling page error for user {request.user.username}: {str(e)}")
        return render(request, 'error.html', {
            'error': "Failed to load ML scaling page. Please try again."
        }, status=500)


@login_required
def instances(request):
    """Instances fleet page."""
    try:
        context = _build_metrics_context(request.user)

        scaling_lower = context["scaling"].lower()
        second_status = "scaling" if "up" in scaling_lower else "idle"
        third_status = "idle" if "up" in scaling_lower else "running"

        total_connections = max(30, context.get("system_connections", 0))
        first_connections = max(80, int(total_connections * 0.5))
        second_connections = max(50, int(total_connections * 0.3))
        third_connections = max(30, total_connections - first_connections - second_connections)

        fleet = [
            {
                "id": "i-001",
                "zone": "us-east-1a",
                "cpu": round(max(2, context["cpu"] / 6), 1),
                "memory": round(max(8, context["memory"] / 2.4), 1),
                "connections": first_connections,
                "status": "running",
            },
            {
                "id": "i-002",
                "zone": "us-east-1b",
                "cpu": round(max(1.5, context["cpu"] / 7.5), 1),
                "memory": round(max(6, context["memory"] / 3), 1),
                "connections": second_connections,
                "status": second_status,
            },
            {
                "id": "i-003",
                "zone": "us-east-1c",
                "cpu": round(max(1.0, context["cpu"] / 9), 1),
                "memory": round(max(5, context["memory"] / 3.4), 1),
                "connections": third_connections,
                "status": third_status,
            }
        ]

        running = sum(1 for item in fleet if item["status"] == "running")
        idle = sum(1 for item in fleet if item["status"] == "idle")
        scaling_count = sum(1 for item in fleet if item["status"] == "scaling")

        context.update({
            "running_count": running,
            "idle_count": idle,
            "scaling_count": scaling_count,
            "fleet": fleet,
        })
        return render(request, "instances.html", context)
    except Exception as e:
        logger.error(f"Instances page error for user {request.user.username}: {str(e)}")
        return render(request, "error.html", {
            "error": "Failed to load instances page. Please try again."
        }, status=500)


@login_required
def self_healing(request):
    """Self-healing status and remediation events page."""
    try:
        context = _build_metrics_context(request.user)
        context.update(_build_self_healing_context(request.user))
        return render(request, "self_healing.html", context)
    except Exception as e:
        logger.error(f"Self-healing page error for user {request.user.username}: {str(e)}")
        return render(request, "error.html", {
            "error": "Failed to load self-healing page. Please try again."
        }, status=500)


@login_required
def get_self_healing_status(request):
    """API endpoint for live self-healing status and event feed."""
    try:
        _auto_progress_healing(request.user)
        payload = _build_self_healing_context(request.user, limit=12)
        payload["nav_status"] = build_nav_status_payload(request.user)
        return JsonResponse(payload)
    except Exception as e:
        logger.error(f"Self-healing API error for user {request.user.username}: {str(e)}")
        return JsonResponse({'error': 'Failed to fetch self-healing status'}, status=500)


@login_required
def activity_log(request):
    """Activity timeline page."""
    try:
        context = _build_metrics_context(request.user)
        context.update(_build_activity_log_context(request.user, limit=50))
        return render(request, "activity_log.html", context)
    except Exception as e:
        logger.error(f"Activity log page error for user {request.user.username}: {str(e)}")
        return render(request, "error.html", {
            "error": "Failed to load activity log. Please try again."
        }, status=500)


@login_required
def get_activity_log(request):
    """API endpoint for live activity timeline entries."""
    try:
        _build_metrics_context(request.user)
        return JsonResponse(_build_activity_log_context(request.user, limit=60))
    except Exception as e:
        logger.error(f"Activity log API error for user {request.user.username}: {str(e)}")
        return JsonResponse({'error': 'Failed to fetch activity log'}, status=500)


@login_required
def api_explorer(request):
    """Interactive API testing page."""
    try:
        return render(request, "api_explorer.html")
    except Exception as e:
        logger.error(f"API explorer page error for user {request.user.username}: {str(e)}")
        return render(request, "error.html", {
            "error": "Failed to load API explorer. Please try again."
        }, status=500)


@login_required
def get_health(request):
    """Health check endpoint with service status."""
    try:
        _auto_progress_healing(request.user)
        open_healing = SelfHealingEvent.objects.filter(
            user=request.user,
            status__in=OPEN_HEALING_STATES
        ).count()
        nav_status = build_nav_status_payload(request.user)
        return JsonResponse({
            "status": "healthy" if nav_status["nav_health_label"] == "Healthy" else "degraded",
            "service": "cloud-brain",
            "version": "1.0",
            "open_self_healing_events": open_healing,
            "nav_status": nav_status,
            "timestamp": timezone.now().isoformat(),
        })
    except Exception as e:
        logger.error(f"Health API error for user {request.user.username}: {str(e)}")
        return JsonResponse({'error': 'Failed to fetch health status'}, status=500)


@login_required
def get_scaling(request):
    """Return current scaling summary based on recent metrics."""
    try:
        recent = list(SystemMetrics.objects.filter(user=request.user).order_by('-timestamp')[:20])
        if not recent:
            return JsonResponse({
                "decision": "Stable",
                "confidence": 50,
                "reason": "No recent metrics available.",
                "timestamp": timezone.now().isoformat(),
            })

        up_count = sum(1 for m in recent if m.scaling_decision == 'up')
        down_count = sum(1 for m in recent if m.scaling_decision == 'down')
        stable_count = sum(1 for m in recent if m.scaling_decision == 'stable')
        total = len(recent)

        if up_count >= max(down_count, stable_count):
            decision = "Scale Up"
            confidence = round((up_count / total) * 100)
            reason = "High sustained load in recent metrics."
        elif down_count >= max(up_count, stable_count):
            decision = "Scale Down"
            confidence = round((down_count / total) * 100)
            reason = "Low sustained load in recent metrics."
        else:
            decision = "Stable"
            confidence = round((stable_count / total) * 100)
            reason = "Recent load remains within target range."

        return JsonResponse({
            "decision": decision,
            "confidence": confidence,
            "samples": total,
            "reason": reason,
            "timestamp": timezone.now().isoformat(),
        })
    except Exception as e:
        logger.error(f"Scaling API error for user {request.user.username}: {str(e)}")
        return JsonResponse({'error': 'Failed to fetch scaling summary'}, status=500)


@login_required
def get_metrics(request):
    """API endpoint to get live metrics as JSON."""
    try:
        # Generate simulated metrics
        cpu = round(psutil.cpu_percent(interval=0.3), 2)
        memory = round(psutil.virtual_memory().percent, 2)
        
        # Get ML prediction
        scaling_decision = predict_scaling(cpu, memory)
        
        # Check for anomalies
        is_anomaly = cpu > 93 or memory > 97
        io_rates = _system_io_rates()
        
        # Save metrics to database
        with transaction.atomic():
            metric = SystemMetrics.objects.create(
                user=request.user,
                cpu_usage=cpu,
                memory_usage=memory,
                scaling_decision=scaling_decision.lower().replace(' ', '_'),
                anomaly=is_anomaly
            )
        _run_self_healing(request.user, metric)
        
        # Get recent records
        last_records = SystemMetrics.objects.filter(
            user=request.user
        ).order_by('-timestamp')[:10]
        
        # Prepare response
        response_data = {
            'cpu': cpu,
            'memory': memory,
            'scaling': scaling_decision,
            'anomaly': is_anomaly,
            'system_connections': _system_connection_count(),
            'network_kbps': io_rates["network_kbps"],
            'disk_kbps': io_rates["disk_kbps"],
            'cpu_status': 'Critical' if cpu > 85 else ('Warning' if cpu > 70 else 'Healthy'),
            'memory_status': 'Critical' if memory > 90 else ('Warning' if memory > 75 else 'Healthy'),
            'records': [
                {
                    'cpu_usage': record.cpu_usage,
                    'memory_usage': record.memory_usage,
                    'scaling_decision': record.get_scaling_decision_display(),
                    'anomaly': record.anomaly,
                    'timestamp': record.timestamp.strftime("%b %d, %H:%M")
                }
                for record in last_records
            ],
            'self_healing': _build_self_healing_context(request.user, limit=8),
            'nav_status': build_nav_status_payload(request.user),
        }
        
        return JsonResponse(response_data)
    
    except Exception as e:
        logger.error(f"Metrics API error for user {request.user.username}: {str(e)}")
        return JsonResponse({'error': 'Failed to fetch metrics'}, status=500)


@login_required
def chat_assistant_api(request):
    """API endpoint for the BrainBot AI Assistant chatbot."""
    if request.method != 'POST':
        return JsonResponse({'error': 'Only POST method is allowed'}, status=405)
    
    try:
        body = json.loads(request.body.decode('utf-8'))
        message = body.get('message', '')
        reply = get_assistant_response(request.user, message)
        return JsonResponse({
            'reply': reply,
            'timestamp': timezone.now().strftime("%H:%M:%S")
        })
    except Exception as e:
        logger.error(f"Chat Assistant API error for user {request.user.username}: {str(e)}")
        return JsonResponse({'reply': "Sorry, I ran into an error processing your request. Please try again."}, status=500)
