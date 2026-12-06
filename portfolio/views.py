from decimal import Decimal, InvalidOperation
from rest_framework import generics
from rest_framework.response import Response
from rest_framework.views import APIView
from .models import Holding
from .serializers import HoldingSerializer
from .services.monitoring import monitor
from .services.recommendation import RecommendationError,build_allocation,get_or_create_recommendation


class RecommendationView(APIView):
    def get(self, request):
        try:
            recommendation = get_or_create_recommendation(request.user)
        except RecommendationError as exc:
            return Response({'error': exc.message}, status=exc.status)

        assessment = recommendation.assessment
        raw = request.query_params.get('amount')
        try:
            amount = Decimal(raw) if raw else assessment.investment_amount
        except InvalidOperation:
            amount = None
        if amount is None or not amount.is_finite() or amount <= 0:
            return Response({'error': 'مبلغ نامعتبر است'}, status=400)

        return Response(build_allocation(recommendation, amount, assessment.currency))


class MonitorView(APIView):
    def get(self, request):
        try:
            recommendation = get_or_create_recommendation(request.user)
        except RecommendationError as exc:
            return Response({'error': exc.message}, status=exc.status)
        return Response(monitor(request.user, recommendation))


class HoldingListCreateView(generics.ListCreateAPIView):
    serializer_class = HoldingSerializer
    pagination_class = None

    def get_queryset(self):
        return Holding.objects.filter(user=self.request.user).select_related('asset').order_by('id')


class HoldingDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = HoldingSerializer

    def get_queryset(self):
        return Holding.objects.filter(user=self.request.user).select_related('asset')