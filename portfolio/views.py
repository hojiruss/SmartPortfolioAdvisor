from decimal import Decimal, InvalidOperation
from rest_framework import generics
from rest_framework.response import Response
from rest_framework.views import APIView
from .models import ActivePortfolio, Holding, Registration
from .serializers import HoldingSerializer, RegistrationInputSerializer
from .services.monitoring import monitor
from .services.activation import (active_payload, confirm_registration, registration_payload,
                                  save_registration)
from .services.proposal import ProposalError, get_current_proposal, proposal_payload, reissue_proposal
from .services.registration import RegistrationError

class ProposalView(APIView):
    def get(self, request):
        try:
            proposal = get_current_proposal(request.user)
        except ProposalError as exc:
            return Response({'error': exc.message}, status=exc.status)

        raw = request.query_params.get('amount')
        try:
            amount = Decimal(raw) if raw else proposal.amount
        except InvalidOperation:
            amount = None
        if amount is None or not amount.is_finite() or amount <= 0:
            return Response({'error': 'مبلغ نامعتبر است'}, status=400)

        return Response(proposal_payload(proposal, amount))


class ProposalReissueView(APIView):
    def post(self, request):
        try:
            proposal = reissue_proposal(request.user)
        except ProposalError as exc:
            return Response({'error': exc.message}, status=exc.status)
        return Response(proposal_payload(proposal), status=201)


def error_response(exc):
    return Response({'error': exc.message, **getattr(exc, 'extra', {})}, status=exc.status)


class RegistrationView(APIView):
    def get(self, request):
        try:
            proposal = get_current_proposal(request.user)
        except ProposalError as exc:
            return error_response(exc)
        registration = Registration.objects.filter(proposal=proposal).first()
        return Response(registration_payload(proposal, registration))

    def put(self, request):
        serializer = RegistrationInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        entries = [(line['symbol'], line['amount']) for line in serializer.validated_data['lines']]
        try:
            proposal, registration = save_registration(request.user, entries)
        except (ProposalError, RegistrationError) as exc:
            return error_response(exc)
        return Response(registration_payload(proposal, registration))


class RegistrationConfirmView(APIView):
    def post(self, request):
        try:
            active = confirm_registration(request.user)
        except (ProposalError, RegistrationError) as exc:
            return error_response(exc)
        return Response(active_payload(active), status=201)


class ActivePortfolioView(APIView):
    def get(self, request):
        active = (ActivePortfolio.objects
                  .select_related('portfolio', 'registration')
                  .filter(user=request.user, status=ActivePortfolio.Status.ACTIVE).first())
        if active is None:
            return Response({'error': 'پرتفوی فعالی ندارید'}, status=404)
        return Response(active_payload(active))

class MonitorView(APIView):
    def get(self, request):
        try:
            proposal = get_current_proposal(request.user)
        except ProposalError as exc:
            return Response({'error': exc.message}, status=exc.status)
        return Response(monitor(request.user, proposal))


class HoldingListCreateView(generics.ListCreateAPIView):
    serializer_class = HoldingSerializer
    pagination_class = None

    def get_queryset(self):
        return Holding.objects.filter(user=self.request.user).select_related('asset').order_by('id')


class HoldingDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = HoldingSerializer

    def get_queryset(self):
        return Holding.objects.filter(user=self.request.user).select_related('asset')