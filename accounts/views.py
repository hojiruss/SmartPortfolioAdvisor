from rest_framework.permissions import AllowAny
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from django.db import transaction
from django.contrib.auth import get_user_model
from rest_framework_simplejwt.tokens import RefreshToken
from . import services
from .serializers import VerifyOTPSerializer as VOS, RequestOTPSerializer as ROS
from .models import UserInformation
from rest_framework.throttling import AnonRateThrottle
from rest_framework_simplejwt.exceptions import TokenError





User = get_user_model()

class OTPRateThrottle(AnonRateThrottle):
    scope = 'otp'

class RequestOTPView(APIView):
    throttle_classes = [OTPRateThrottle]
    permission_classes = [AllowAny]
    def post(self, request):
        serializer = ROS(data = request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data['email']

        if not services.can_resend(email):
            return Response(
                {'error': 'لطفاً کمی صبر کنید و دوباره تلاش کنید'},
                status=status.HTTP_429_TOO_MANY_REQUESTS
            )
        if services.resend_limit_reached(email):
            return Response(
                {'error': 'تعداد درخواست‌های شما در این ساعت بیش از حد مجاز است'},
                status=status.HTTP_429_TOO_MANY_REQUESTS
            )
        try:
            services.generate_and_send_otp(email)
        except services.OTPDeliveryError:
            return Response(
                {'error': 'ارسال کد با خطا مواجه شد. لطفاً دوباره تلاش کنید'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({'message':'کد ورود ارسال شد'}, status=status.HTTP_200_OK)

class VerifyOTPView(APIView):
    throttle_classes = [OTPRateThrottle]
    permission_classes = [AllowAny]
    def post(self, request):
        serializer = VOS(data = request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data['email']
        code = serializer.validated_data['code']

        result = services.verify_otp(email, code)

        if result=='expired':
            return Response({'error': 'کد منقضی شده است', 'state': 'expired'},
                            status=status.HTTP_400_BAD_REQUEST)

        if result=='wrong':
            return Response({'error': 'کد وارد شده اشتباه است', 'state': 'wrong'},
                            status=status.HTTP_400_BAD_REQUEST)

        if result=='max_attempts':
            return Response(
                {'error': 'تعداد تلاش‌های مجاز تمام شد', 'state': 'max_attempts'},
                status=status.HTTP_400_BAD_REQUEST
            )
        with transaction.atomic():
            user, created = User.objects.get_or_create(
                email=email,
                defaults={
                    'username':email,
                })
            if created:
                UserInformation.objects.create(user=user)

        refresh = RefreshToken.for_user(user)

        return Response({
            'access': str(refresh.access_token),
            'refresh': str(refresh),
            'is_new_user': created,
        }, status=status.HTTP_200_OK)

class LogoutView(APIView):
    permission_classes = [AllowAny]
    def post(self,request):
        try:
            token = RefreshToken(request.data['refresh'])  # type: ignore[call-arg]
            token.blacklist()
            return Response({'detail': 'خروج انجام شد'}, status=status.HTTP_200_OK)
        except (KeyError, TypeError, TokenError):
            return Response({'error': 'توکن نامعتبر است'},
                            status=status.HTTP_400_BAD_REQUEST)

