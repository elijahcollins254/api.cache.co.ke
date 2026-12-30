from django.core.management.base import BaseCommand
from django.db import DatabaseError

from payments.ai_wallet import (
    enforce_call_duration_limit,
    settle_pending_call_usage,
)
from payments.models import Payment
from payments.views import MpesaIntegrationError, finalize_ai_wallet_topup


class Command(BaseCommand):
    help = 'Enforce AI call limits and retry pending wallet settlements.'

    def handle(self, *args, **options):
        hung_up, hangup_failures = enforce_call_duration_limit()
        settled, settlement_failures = settle_pending_call_usage()
        topups_confirmed = 0
        topup_failures = 0
        pending_topups = Payment.objects.filter(
            status__in=[Payment.STATUS_PENDING, Payment.STATUS_INITIATED],
            raw_payload__is_ai_wallet_topup=True,
            raw_payload__pending_ai_wallet_callback__isnull=False,
        ).order_by('created_at')[:50]
        for payment in pending_topups:
            callback = (payment.raw_payload or {}).get(
                'pending_ai_wallet_callback'
            )
            try:
                result = finalize_ai_wallet_topup(payment, callback)
                topups_confirmed += int(result == 'success')
                topup_failures += int(result == 'pending')
            except MpesaIntegrationError:
                topup_failures += 1
            except DatabaseError:
                topup_failures += 1
        self.stdout.write(
            'Enforced max duration on '
            f'{hung_up} call(s); {hangup_failures} hangup request(s) failed. '
            f'Settled {settled} call(s); '
            f'{settlement_failures} settlement(s) need retry. '
            f'Confirmed {topups_confirmed} wallet top-up(s); '
            f'{topup_failures} top-up(s) need retry.'
        )
