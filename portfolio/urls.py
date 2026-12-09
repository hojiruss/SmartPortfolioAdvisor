from django.urls import path
from .views import (HoldingDetailView, HoldingListCreateView, MonitorView,
                    ProposalReissueView, ProposalView)

urlpatterns = [
    path('proposal/', ProposalView.as_view(), name='portfolio_proposal'),
    path('proposal/reissue/', ProposalReissueView.as_view(), name='portfolio_proposal_reissue'),
    path('monitor/', MonitorView.as_view(), name='portfolio_monitor'),
    path('holdings/', HoldingListCreateView.as_view(), name='portfolio_holdings'),
    path('holdings/<int:pk>/', HoldingDetailView.as_view(), name='portfolio_holding_detail'),
]