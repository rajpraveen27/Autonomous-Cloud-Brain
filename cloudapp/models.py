from django.db import models
from django.contrib.auth.models import User

class SystemMetrics(models.Model):
    """Cloud system metrics for monitoring and scaling decisions."""
    
    SCALING_CHOICES = [
        ('down', 'Scale Down'),
        ('stable', 'Stable'),
        ('up', 'Scale Up'),
    ]
    
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True)
    cpu_usage = models.FloatField(help_text="CPU usage percentage (0-100)")
    memory_usage = models.FloatField(help_text="Memory usage percentage (0-100)")
    scaling_decision = models.CharField(max_length=20, choices=SCALING_CHOICES)
    anomaly = models.BooleanField(default=False)
    timestamp = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        ordering = ['-timestamp']
        verbose_name_plural = "System Metrics"
        indexes = [models.Index(fields=['-timestamp'])]

    def __str__(self):
        return f"CPU: {self.cpu_usage}% | Memory: {self.memory_usage}% | {self.timestamp}"
    
    @property
    def is_critical(self):
        """Check if metrics are in critical range."""
        return self.cpu_usage > 90 or self.memory_usage > 95


class SelfHealingEvent(models.Model):
    """Represents issue detection and automated remediation lifecycle."""

    STATUS_CHOICES = [
        ('detected', 'Detected'),
        ('in_progress', 'In Progress'),
        ('resolved', 'Resolved'),
    ]

    SEVERITY_CHOICES = [
        ('info', 'Info'),
        ('warning', 'Warning'),
        ('critical', 'Critical'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='healing_events')
    source_metric = models.ForeignKey(
        SystemMetrics,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='healing_events'
    )
    title = models.CharField(max_length=80)
    detail = models.CharField(max_length=255)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='detected')
    severity = models.CharField(max_length=20, choices=SEVERITY_CHOICES, default='info')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'status', '-created_at']),
        ]

    def __str__(self):
        return f"{self.title} ({self.status})"
