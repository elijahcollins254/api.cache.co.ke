from django.contrib import admin
from api.admin_actions import make_boolean_status_actions
from .models import Subscription

activate_subscriptions, deactivate_subscriptions = make_boolean_status_actions("active", "subscriptions")


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ['user', 'frequency', 'active', 'next_pickup_date', 'created_at']
    list_filter = ['active', 'frequency']
    search_fields = ['user__username', 'user__email']
    date_hierarchy = 'created_at'
    actions = ["delete_selected", activate_subscriptions, deactivate_subscriptions]