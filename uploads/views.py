import logging
from datetime import timedelta

from django.conf import settings
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from .models import UploadedAsset
from .serializers import PresignUploadSerializer, UploadedAssetSerializer
from .storage import (
    UploadStorageError,
    UploadedObjectNotReady,
    build_object_key,
    create_presigned_download_url,
    create_presigned_post,
    mark_asset_uploaded,
    verify_uploaded_object,
)

logger = logging.getLogger(__name__)


class UploadUserThrottle(UserRateThrottle):
    rate = '30/hour'


class PresignUploadView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [UploadUserThrottle]

    def post(self, request):
        serializer = PresignUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        recent_pending_count = UploadedAsset.objects.filter(
            owner=request.user,
            status=UploadedAsset.Status.PENDING,
            created_at__gte=timezone.now() - timedelta(hours=1),
        ).count()
        if recent_pending_count >= 10:
            return Response(
                {'detail': 'Too many unfinished uploads. Complete an upload or try again later.'},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        asset = UploadedAsset.objects.create(
            owner=request.user,
            purpose=data['purpose'],
            original_filename=data['filename'],
            object_key=build_object_key(request.user.pk, data['purpose'], data['filename']),
            content_type=data['content_type'],
            size_bytes=data['size_bytes'],
        )
        try:
            presigned_post = create_presigned_post(asset)
        except UploadStorageError:
            logger.exception('Could not authorize upload asset %s.', asset.pk)
            asset.delete()
            return Response(
                {'detail': 'File uploads are temporarily unavailable. Please try again later.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        return Response({
            'upload_id': asset.pk,
            'upload_url': presigned_post['url'],
            'fields': presigned_post['fields'],
            'expires_in': settings.UPLOAD_PRESIGN_TTL_SECONDS,
        }, status=status.HTTP_201_CREATED)


class CompleteUploadView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [UploadUserThrottle]

    def post(self, request, upload_id):
        asset = get_object_or_404(
            UploadedAsset,
            pk=upload_id,
            owner=request.user,
        )
        if asset.status == UploadedAsset.Status.UPLOADED:
            return Response(UploadedAssetSerializer(asset).data)
        if asset.status != UploadedAsset.Status.PENDING:
            return Response(
                {'detail': 'This upload cannot be completed.'},
                status=status.HTTP_409_CONFLICT,
            )

        try:
            verify_uploaded_object(asset)
        except UploadedObjectNotReady as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except UploadStorageError:
            logger.exception('Could not verify upload asset %s.', asset.pk)
            return Response(
                {'detail': 'The uploaded file could not be verified. Please try again later.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        mark_asset_uploaded(asset)
        return Response(UploadedAssetSerializer(asset).data)


class DownloadUrlView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [UploadUserThrottle]

    def get(self, request, upload_id):
        asset = get_object_or_404(
            UploadedAsset,
            pk=upload_id,
            owner=request.user,
            status=UploadedAsset.Status.UPLOADED,
        )
        try:
            download_url = create_presigned_download_url(asset)
        except UploadStorageError:
            logger.exception('Could not create a download URL for asset %s.', asset.pk)
            return Response(
                {'detail': 'The file could not be made available. Please try again later.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({
            'url': download_url,
            'expires_in': settings.UPLOAD_PRESIGN_TTL_SECONDS,
        })
