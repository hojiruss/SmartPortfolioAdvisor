from django.urls import path
from .views import (ActivePortfolioView, HoldingDetailView, HoldingListCreateView, MonitorView,
                    ProposalReissueView, ProposalView, RegistrationConfirmView, RegistrationView)

urlpatterns = [
    path('proposal/', ProposalView.as_view(), name='portfolio_proposal'),
    path('proposal/reissue/', ProposalReissueView.as_view(), name='portfolio_proposal_reissue'),
    path('registration/', RegistrationView.as_view(), name='portfolio_registration'),
    path('registration/confirm/', RegistrationConfirmView.as_view(), name='portfolio_registration_confirm'),
    path('active/', ActivePortfolioView.as_view(), name='portfolio_active'),
    path('monitor/', MonitorView.as_view(), name='portfolio_monitor'),
    path('holdings/', HoldingListCreateView.as_view(), name='portfolio_holdings'),
    path('holdings/<int:pk>/', HoldingDetailView.as_view(), name='portfolio_holding_detail'),
]