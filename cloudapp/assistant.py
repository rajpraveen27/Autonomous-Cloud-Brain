import logging
from datetime import timedelta
from django.utils import timezone
from .models import SystemMetrics, SelfHealingEvent
from .context_processors import _format_app_uptime

logger = logging.getLogger(__name__)

# Predefined Knowledge Topics for quick, accurate responses
PROJECT_KNOWLEDGE = {
    "about": (
        "**Autonomous Cloud Brain** is an AI-powered cloud infrastructure management platform. "
        "It performs real-time telemetry monitoring (CPU, RAM, Network I/O), predicts compute scaling needs using "
        "Machine Learning, automatically detects anomalies, and executes self-healing remediation events without human intervention."
    ),
    "overview": (
        "**Dashboard Overview** provides a bird's-eye view of your cloud ecosystem:\n"
        "• **CPU & Memory Usage:** Live hardware load.\n"
        "• **Network I/O:** Throughput rates in KB/s or MB/s.\n"
        "• **Active Instances:** Running cloud compute nodes.\n"
        "• **Avg Response Time & Error Rate:** System latency and health metrics."
    ),
    "metrics": (
        "The **Metrics Page** tracks real-time host performance:\n"
        "• **CPU Usage:** Sampled via `psutil` every 3s.\n"
        "• **Memory Usage:** Percentage of RAM allocated.\n"
        "• **Network & Disk Throughput:** I/O rates calculated per second.\n"
        "• **Historical Records:** Maintained up to 250 log entries per user."
    ),
    "ml_scaling": (
        "**ML Auto-Scaling Engine:**\n"
        "• Uses a **Machine Learning Classifier** trained on CPU and Memory telemetry.\n"
        "• **Scale Up:** Triggered when load exceeds 80% to allocate extra instances.\n"
        "• **Scale Down:** Triggered when load drops below 25% to save costs.\n"
        "• **Stable:** Maintained when load is in the optimal 25%–80% range.\n"
        "• Displays ML confidence percentage for every decision."
    ),
    "instances": (
        "**Instance Fleet Management:**\n"
        "• Monitors 3 virtual server nodes (`i-001`, `i-002`, `i-003`) across Availability Zones (`us-east-1a`, `us-east-1b`, `us-east-1c`).\n"
        "• Shows individual instance CPU, Memory, and Active TCP connection load.\n"
        "• Dynamically transitions instances between **Running**, **Idle**, and **Scaling** states based on AI decisions."
    ),
    "self_healing": (
        "**Self-Healing & Auto-Remediation:**\n"
        "• Automatically detects resource anomalies (CPU > 95% or Memory > 97%).\n"
        "• Executes automated repair actions:\n"
        "  1. **Failover:** Switches to backup resources on critical saturation.\n"
        "  2. **Restart:** Restarts overloaded worker processes.\n"
        "  3. **Cleanup:** Runs automated memory flush.\n"
        "  4. **Rebalance:** Redistributes network traffic across healthy nodes."
    ),
    "activity_log": (
        "**Activity Log:**\n"
        "• Provides a unified audit timeline of all system events, metric checks, anomalies, and self-healing actions.\n"
        "• Color-coded states: Resolved (Green), In Progress (Blue), Anomaly Detected (Red)."
    ),
    "api_explorer": (
        "**API Explorer:**\n"
        "• Allows developers to inspect and test live REST API endpoints (`/api/metrics/`, `/api/health/`, `/api/scaling/`, `/api/self-healing/`)."
    )
}

def get_assistant_response(user, user_message):
    """
    Process user query and return a structured response from the knowledge base or live metrics context.
    """
    msg = (user_message or "").strip().lower()

    if not msg:
        return "Hello! I am **BrainBot**, your AI Cloud Assistant. How can I help you understand this project today?"

    # Check for live system status queries
    if any(k in msg for k in ["live", "status", "health", "uptime", "current", "state"]):
        uptime = _format_app_uptime()
        recent = SystemMetrics.objects.filter(user=user).order_by('-timestamp').first()
        healing_count = SelfHealingEvent.objects.filter(user=user, status__in=['detected', 'in_progress']).count()
        
        cpu_str = f"{recent.cpu_usage}%" if recent else "N/A"
        mem_str = f"{recent.memory_usage}%" if recent else "N/A"
        scaling_str = recent.get_scaling_decision_display() if recent else "Stable"

        health_status = "Healthy 🟢"
        if healing_count >= 3 or (recent and (recent.cpu_usage > 93 or recent.memory_usage > 96)):
            health_status = "Critical 🔴"
        elif healing_count > 0 or (recent and (recent.cpu_usage > 80 or recent.memory_usage > 85)):
            health_status = "Warning 🟡"

        return (
            f"📊 **Current System Status:**\n"
            f"• **Health:** {health_status}\n"
            f"• **Uptime:** {uptime}\n"
            f"• **Latest CPU:** {cpu_str}\n"
            f"• **Latest Memory:** {mem_str}\n"
            f"• **ML Scaling State:** {scaling_str}\n"
            f"• **Active Healing Events:** {healing_count} pending"
        )

    # Topic match logic
    if any(k in msg for k in ["ml", "scale", "scaling", "predict", "model", "decision"]):
        return PROJECT_KNOWLEDGE["ml_scaling"]

    if any(k in msg for k in ["heal", "healing", "repair", "fix", "anomaly", "failover"]):
        return PROJECT_KNOWLEDGE["self_healing"]

    if any(k in msg for k in ["instance", "fleet", "server", "nodes", "zone", "i-001"]):
        return PROJECT_KNOWLEDGE["instances"]

    if any(k in msg for k in ["metric", "cpu", "memory", "ram", "network", "disk", "i/o"]):
        return PROJECT_KNOWLEDGE["metrics"]

    if any(k in msg for k in ["log", "activity", "timeline", "audit", "history"]):
        return PROJECT_KNOWLEDGE["activity_log"]

    if any(k in msg for k in ["api", "explorer", "endpoint", "json"]):
        return PROJECT_KNOWLEDGE["api_explorer"]

    if any(k in msg for k in ["overview", "dashboard", "home", "cards"]):
        return PROJECT_KNOWLEDGE["overview"]

    if any(k in msg for k in ["what is", "about", "project", "how works", "explain", "intro", "help"]):
        return PROJECT_KNOWLEDGE["about"]

    # Default friendly fallback with suggested topics
    return (
        "I'm here to help you navigate and understand **Autonomous Cloud Brain**! You can ask me about:\n\n"
        "• 🚀 **ML Scaling Engine:** How AI predicts compute capacity needs.\n"
        "• 🛡️ **Self-Healing:** How automated anomaly repairs work.\n"
        "• 💻 **Instance Fleet:** How cloud nodes & availability zones are managed.\n"
        "• 📊 **Live System Status:** Ask *'What is the live server status?'*\n"
        "• 🔌 **API Explorer:** How to query live REST APIs."
    )
