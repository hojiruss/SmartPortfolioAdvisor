from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path('admin/', admin.site.urls),
    path('',include('pages.urls')),
    path('api/accounts/', include('accounts.urls')),
    path('api/assessment/', include('assessment.urls')),
    path('api/market/', include('market.urls')),
    path('api/portfolio/', include('portfolio.urls')),
]
