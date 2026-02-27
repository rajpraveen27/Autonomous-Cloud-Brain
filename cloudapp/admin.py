from django.contrib import admin
from .models import SystemMetrics

@admin.register(SystemMetrics)
class SystemMetricsAdmin(admin.ModelAdmin):
    list_display = ('cpu_usage', 'memory_usage', 'scaling_decision', 'anomaly', 'timestamp')
    list_filter = ('anomaly', 'scaling_decision')