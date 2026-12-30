import django.conf
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0031_store_delivery_code'),
        migrations.swappable_dependency(django.conf.settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='IncomingCallSession',
            fields=[
                (
                    'id',
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name='ID',
                    ),
                ),
                ('sautikit_session_id', models.CharField(max_length=100, unique=True)),
                ('original_caller_number', models.CharField(blank=True, max_length=40)),
                (
                    'caller_number_e164',
                    models.CharField(blank=True, db_index=True, max_length=16),
                ),
                ('caller_number_local', models.CharField(blank=True, max_length=16)),
                ('called_number', models.CharField(blank=True, max_length=40)),
                ('client_dialed_number', models.CharField(blank=True, max_length=40)),
                ('direction', models.CharField(default='inbound', max_length=12)),
                ('call_state', models.CharField(blank=True, max_length=40)),
                ('call_status', models.CharField(default='ringing', max_length=20)),
                ('is_active', models.BooleanField(blank=True, null=True)),
                ('call_started_at', models.DateTimeField(blank=True, null=True)),
                ('call_ended_at', models.DateTimeField(blank=True, null=True)),
                (
                    'customer_lookup_status',
                    models.CharField(
                        choices=[
                            ('pending', 'Pending lookup'),
                            ('complete', 'Lookup complete'),
                            ('not_found', 'Customer not found'),
                            ('invalid', 'Invalid caller number'),
                            ('failed', 'Lookup failed'),
                        ],
                        default='pending',
                        max_length=16,
                    ),
                ),
                ('provider_verified_at', models.DateTimeField(blank=True, null=True)),
                ('billed_duration_seconds', models.PositiveIntegerField(blank=True, null=True)),
                (
                    'usage_cost',
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        max_digits=10,
                        null=True,
                    ),
                ),
                ('usage_settled_at', models.DateTimeField(blank=True, null=True)),
                ('context_expires_at', models.DateTimeField(db_index=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                (
                    'customer',
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='incoming_call_sessions',
                        to=django.conf.settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    'orders',
                    models.ManyToManyField(
                        blank=True,
                        related_name='incoming_call_sessions',
                        to='orders.order',
                    ),
                ),
            ],
            options={
                'indexes': [
                    models.Index(
                        fields=['customer_lookup_status', 'context_expires_at'],
                        name='cache_call_lookup_exp_idx',
                    ),
                    models.Index(
                        fields=['direction', 'is_active', 'context_expires_at'],
                        name='cache_call_active_idx',
                    ),
                ],
            },
        ),
    ]
