from django.urls import path
from django.contrib.auth import views as auth_views
from . import views

urlpatterns = [
    path('', views.index, name='home'),
    path('register/', views.register_view, name='register'),
    path('login/', auth_views.LoginView.as_view(template_name='login.html'), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('logout-done/', views.logout_done, name='logout_done'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('metrics/', views.metrics, name='metrics'),
    path('ml-scaling/', views.ml_scaling, name='ml_scaling'),
    path('instances/', views.instances, name='instances'),
    path('self-healing/', views.self_healing, name='self_healing'),
    path('activity-log/', views.activity_log, name='activity_log'),
    path('api-explorer/', views.api_explorer, name='api_explorer'),
    path('api/health/', views.get_health, name='get_health'),
    path('api/self-healing/', views.get_self_healing_status, name='get_self_healing_status'),
    path('api/activity-log/', views.get_activity_log, name='get_activity_log'),
    path('api/scaling/', views.get_scaling, name='get_scaling'),
    path('api/metrics/', views.get_metrics, name='get_metrics'),
    path('api/chat/', views.chat_assistant_api, name='chat_assistant_api'),
]
