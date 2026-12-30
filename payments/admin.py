from django.contrib import admin
from .models import AIWallet, AIWalletTransaction, Payment, MpesaSTKRequest

class MpesaSTKInline(admin.TabularInline):
    model = MpesaSTKRequest
    extra = 0
    readonly_fields = ("checkout_request_id", "merchant_request_id", "result_code", "created_at")

@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "order_id", "provider", "amount", "currency", "status", "created_at")
    list_filter = ("provider", "status", "currency")
    search_fields = ("provider_reference", "user__username", "phone_number")
    readonly_fields = ("created_at", "updated_at", "initiated_at", "completed_at")
    inlines = [MpesaSTKInline]
    ordering = ("-created_at",)

@admin.register(MpesaSTKRequest)
class MpesaSTKRequestAdmin(admin.ModelAdmin):
    list_display = ("id", "payment", "checkout_request_id", "merchant_request_id", "result_code", "created_at")
    search_fields = ("checkout_request_id", "merchant_request_id", "payment__provider_reference")
    readonly_fields = ("created_at", "updated_at")

@admin.register(AIWallet)
class AIWalletAdmin(admin.ModelAdmin):
    list_display = ('user', 'balance', 'updated_at')
    search_fields = ('user__username', 'user__phone')
    readonly_fields = ('created_at', 'updated_at')

@admin.register(AIWalletTransaction)
class AIWalletTransactionAdmin(admin.ModelAdmin):
    list_display = (
        'wallet',
        'transaction_type',
        'amount',
        'balance_after',
        'payment',
        'call_session',
        'created_at',
    )
    list_filter = ('transaction_type', 'created_at')
    search_fields = (
        'wallet__user__username',
        'wallet__user__phone',
        'payment__provider_reference',
        'call_session__sautikit_session_id',
    )
    readonly_fields = ('created_at',)
