from decimal import Decimal
from rest_framework import serializers
from rest_framework.validators import UniqueTogetherValidator as UTV
from core.models import AcceptedAssets
from .models import Holding
from .services.monitoring import ASSET_PRICE_SYMBOL


class HoldingSerializer(serializers.ModelSerializer):
    user = serializers.HiddenField(default=serializers.CurrentUserDefault())
    asset = serializers.PrimaryKeyRelatedField(
        queryset=AcceptedAssets.objects.filter(deleted=False, symbol__in=list(ASSET_PRICE_SYMBOL))
    )
    asset_name = serializers.CharField(source='asset.asset_name', read_only=True)
    quantity = serializers.DecimalField(max_digits=24, decimal_places=8,
                                        min_value=Decimal('0.00000001'))

    class Meta:
        model = Holding
        fields = ['id', 'user', 'asset', 'asset_name', 'quantity', 'updated_at']
        read_only_fields = ['updated_at']
        validators = [
            UTV(
                queryset=Holding.objects.all(),
                fields=['user', 'asset'],
                message='این دارایی قبلاً ثبت شده؛ آن را ویرایش کنید',
            )
        ]

class RegistrationLineInputSerializer(serializers.Serializer):
    symbol = serializers.CharField(max_length=20)
    amount = serializers.DecimalField(max_digits=20, decimal_places=0, min_value=Decimal('1'))


class RegistrationInputSerializer(serializers.Serializer):
    lines = RegistrationLineInputSerializer(many=True, allow_empty=False)