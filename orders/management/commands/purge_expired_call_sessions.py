from django.core.management.base import BaseCommand

from orders.active_call_context import expire_stale_active_sessions


class Command(BaseCommand):
    help = 'Expire incoming-call contexts while preserving call history.'

    def handle(self, *args, **options):
        expired_count = expire_stale_active_sessions()
        self.stdout.write(
            f'Expired {expired_count} stale active call context(s).'
        )
