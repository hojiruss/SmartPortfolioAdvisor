from django.db import models
from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from django.core.exceptions import ValidationError


def ensure_editable(portfolio_set):
    if portfolio_set.published_at is not None:
        raise ValidationError('این نسخه منتشر شده و قابل ویرایش نیست؛ نسخه جدید بسازید')

class PortfolioSet(models.Model):
    version = models.PositiveIntegerField(unique=True)
    is_active = models.BooleanField(default=False)
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['is_active'],
                condition=Q(is_active=True),
                name='uniq_single_active_portfolio_set'
            ),
        ]

    def __str__(self):
        return f"v{self.version}"



class Portfolio(models.Model):
    class Profile(models.TextChoices):
        LOW = "LOW"
        MEDIUM = "MEDIUM"
        HIGH = "HIGH"

    portfolio_set = models.ForeignKey(PortfolioSet, on_delete=models.PROTECT, related_name="portfolios")
    code = models.CharField(max_length=2)
    profile = models.CharField(max_length=6, choices=Profile.choices)
    risk_score = models.PositiveSmallIntegerField()
    description = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["portfolio_set", "code"], name="uniq_portfolio_code_per_set"),
        ]

    def save(self, *args, **kwargs):
        ensure_editable(self.portfolio_set)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        ensure_editable(self.portfolio_set)
        return super().delete(*args, **kwargs)


class PortfolioWeight(models.Model):
    portfolio = models.ForeignKey(Portfolio, on_delete=models.CASCADE, related_name="weights")
    asset = models.ForeignKey("core.AcceptedAssets", on_delete=models.PROTECT)
    weight = models.DecimalField(max_digits=5, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["portfolio", "asset"], name="uniq_weight_per_asset"),
        ]

    def save(self, *args, **kwargs):
        ensure_editable(self.portfolio.portfolio_set)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        ensure_editable(self.portfolio.portfolio_set)
        return super().delete(*args, **kwargs)

class Proposal(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE"          # معتبر و قابل استفاده
        EXPIRED = "EXPIRED"        # ۴۸ ساعت گذشته؛ فقط با صدور مجدد قابل ادامه است
        SUPERSEDED = "SUPERSEDED"  # با ارزیابی جدید جایگزین شده
        USED = "USED"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="proposals")
    assessment = models.ForeignKey("assessment.RiskAssessment", on_delete=models.PROTECT,
                                   related_name="proposals")
    portfolio = models.ForeignKey(Portfolio, on_delete=models.PROTECT, related_name="proposals")
    previous = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True,
                                 related_name="reissued_as")
    amount = models.DecimalField(max_digits=20, decimal_places=2)
    currency = models.CharField(max_length=10, default="IRT")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE)
    issued_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ["-issued_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user"],
                condition=Q(status="ACTIVE"),
                name="uniq_active_proposal_per_user",
            ),
        ]
        indexes = [models.Index(fields=["user", "-issued_at"])]

    def __str__(self):
        return f"proposal {self.pk} ({self.status})"

class Registration(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT"          # پیش‌نویس موقت؛ هنوز تأیید نشده
        CONFIRMED = "CONFIRMED"  # تأیید نهایی شده
        EXPIRED = "EXPIRED"      # پیشنهاد منقضی شده؛ از جریان فعال خارج است

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="registrations")
    proposal = models.OneToOneField(Proposal, on_delete=models.PROTECT, related_name="registration")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)


class RegistrationLine(models.Model):
    registration = models.ForeignKey(Registration, on_delete=models.CASCADE, related_name="lines")
    asset = models.ForeignKey("core.AcceptedAssets", on_delete=models.PROTECT)
    amount = models.DecimalField(max_digits=20, decimal_places=0)  # تومان اختصاص‌داده‌شده
    avg_price = models.DecimalField(max_digits=24, decimal_places=8, null=True, blank=True)
    quantity = models.DecimalField(max_digits=24, decimal_places=8, null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["registration", "asset"], name="uniq_line_per_asset"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="registration_line_amount_positive"),
        ]


class ActivePortfolio(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="active_portfolios")
    proposal = models.OneToOneField(Proposal, on_delete=models.PROTECT, related_name="activation")
    registration = models.OneToOneField(Registration, on_delete=models.PROTECT, related_name="activation")
    portfolio = models.ForeignKey(Portfolio, on_delete=models.PROTECT, related_name="activations")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    activated_at = models.DateTimeField()
    free_until = models.DateTimeField()
    holdings_resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user"],
                condition=Q(status="ACTIVE"),
                name="uniq_active_portfolio_per_user",
            ),
        ]

class Holding(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="holdings")
    asset = models.ForeignKey("core.AcceptedAssets", on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=24, decimal_places=8)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "asset"], name="uniq_holding_per_user_asset"),
            models.CheckConstraint(condition=Q(quantity__gt=0), name="holding_quantity_positive"),
        ]