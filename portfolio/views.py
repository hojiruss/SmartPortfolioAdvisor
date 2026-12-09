from decimal import Decimal, InvalidOperation
from rest_framework import generics
from rest_framework.response import Response
from rest_framework.views import APIView
from .models import Holding
from .serializers import HoldingSerializer
from .services.monitoring import monitor
from .services.proposal import ProposalError, get_current_proposal, proposal_payload, reissue_proposal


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