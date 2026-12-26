from django.contrib import admin

from api.admin_actions import make_boolean_status_actions
from .models import BNPLAccount

activate_bnpl_accounts, deactivate_bnpl_accounts = make_boolean_status_actions("is_active", "BNPL accounts")


@admin.register(BNPLAccount)
class BNPLAccountAdmin(admin.ModelAdmin):
    list_display = ('user', 'is_active', 'phone_number', 'credit_limit', 'current_balance', 'created_at')
    list_filter = ('is_active',)
    search_fields = ('user__username', 'phone_number')
    readonly_fields = ('created_at', 'updated_at')
    ordering = ('-created_at',)
    actions = ["delete_selected", activate_bnpl_accounts, deactivate_bnpl_accounts]
