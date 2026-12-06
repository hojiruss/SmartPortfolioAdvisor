from django.urls import path
from .views import HoldingDetailView, HoldingListCreateView, MonitorView, RecommendationView

urlpatterns = [
    path('recommendation/', RecommendationView.as_view(), name='portfolio_recommendation'),
    path('monitor/', MonitorView.as_view(), name='portfolio_monitor'),
    path('holdings/', HoldingListCreateView.as_view(), name='portfolio_holdings'),
    path('holdings/<int:pk>/', HoldingDetailView.as_view(), name='portfolio_holding_detail'),
]