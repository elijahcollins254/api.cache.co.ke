from django.conf import settings
from django.db import models


class UploadedAsset(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending upload'
        UPLOADED = 'uploaded', 'Uploaded'

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='uploaded_assets',
    )
    purpose = models.CharField(max_length=32)
    original_filename = models.CharField(max_length=255)
    object_key = models.CharField(max_length=512, unique=True)
    content_type = models.CharField(max_length=127)
    size_bytes = models.PositiveBigIntegerField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    uploaded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['owner', 'status', 'created_at'], name='upl_owner_status_created'),
        ]

    def __str__(self):
        return f'{self.purpose}: {self.original_filename}'
