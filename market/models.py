from django.db import models


class PriceSnapshot(models.Model):
    symbol = models.CharField(max_length=30)
    price = models.DecimalField(max_digits=24, decimal_places=8)
    observed_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['symbol', 'observed_at'],
                                    name='uniq_snapshot_per_symbol_time'),
        ]
        indexes = [models.Index(fields=['symbol', 'observed_at'])]