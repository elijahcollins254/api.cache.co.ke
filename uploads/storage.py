import logging
from uuid import uuid4

from django.conf import settings
from django.utils import timezone

from .models import UploadedAsset
from .policies import UPLOAD_POLICIES, filename_extension

logger = logging.getLogger(__name__)


class UploadStorageError(Exception):
    pass


class UploadedObjectNotReady(Exception):
    pass


def _s3_client():
    bucket = getattr(settings, 'AWS_S3_BUCKET', '')
    region = getattr(settings, 'AWS_S3_REGION', '')
    if not bucket or not region:
        raise UploadStorageError('S3 uploads are not configured.')

    try:
        import boto3
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError as exc:
        raise UploadStorageError('The S3 upload dependency is not installed.') from exc

    try:
        client = boto3.client(
            's3',
            region_name=region,
            endpoint_url=getattr(settings, 'AWS_S3_ENDPOINT_URL', None),
        )
    except (BotoCoreError, ClientError) as exc:
        logger.exception('Could not initialize the S3 upload client.')
        raise UploadStorageError('Could not initialize S3 storage.') from exc
    return client


def create_presigned_post(asset):
    client = _s3_client()
    from botocore.exceptions import BotoCoreError, ClientError

    policy = UPLOAD_POLICIES[asset.purpose]
    fields = {
        'Content-Type': asset.content_type,
        'x-amz-meta-upload-id': str(asset.pk),
        'x-amz-meta-owner-id': str(asset.owner_id),
    }
    conditions = [
        {'key': asset.object_key},
        {'Content-Type': asset.content_type},
        {'x-amz-meta-upload-id': str(asset.pk)},
        {'x-amz-meta-owner-id': str(asset.owner_id)},
        ['content-length-range', 1, policy['max_bytes']],
    ]
    try:
        return client.generate_presigned_post(
            Bucket=settings.AWS_S3_BUCKET,
            Key=asset.object_key,
            Fields=fields,
            Conditions=conditions,
            ExpiresIn=settings.UPLOAD_PRESIGN_TTL_SECONDS,
        )
    except (BotoCoreError, ClientError) as exc:
        logger.exception('Could not create an S3 upload policy for asset %s.', asset.pk)
        raise UploadStorageError('Could not create an S3 upload policy.') from exc


def verify_uploaded_object(asset):
    client = _s3_client()
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        head = client.head_object(Bucket=settings.AWS_S3_BUCKET, Key=asset.object_key)
    except ClientError as exc:
        code = str(exc.response.get('Error', {}).get('Code', ''))
        if code in {'404', 'NoSuchKey', 'NotFound'}:
            raise UploadedObjectNotReady('The file has not reached storage yet.') from exc
        logger.exception('Could not verify uploaded S3 object %s.', asset.pk)
        raise UploadStorageError('Could not verify the uploaded file.') from exc
    except BotoCoreError as exc:
        logger.exception('Could not verify uploaded S3 object %s.', asset.pk)
        raise UploadStorageError('Could not verify the uploaded file.') from exc

    metadata = head.get('Metadata', {})
    if head.get('ContentLength') != asset.size_bytes:
        raise UploadedObjectNotReady('The uploaded file size did not match the authorized size.')
    if head.get('ContentType') != asset.content_type:
        raise UploadedObjectNotReady('The uploaded file type did not match the authorized type.')
    if metadata.get('upload-id') != str(asset.pk) or metadata.get('owner-id') != str(asset.owner_id):
        raise UploadedObjectNotReady('The uploaded file could not be verified against this request.')


def create_presigned_download_url(asset):
    client = _s3_client()
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        return client.generate_presigned_url(
            'get_object',
            Params={
                'Bucket': settings.AWS_S3_BUCKET,
                'Key': asset.object_key,
            },
            ExpiresIn=settings.UPLOAD_PRESIGN_TTL_SECONDS,
        )
    except (BotoCoreError, ClientError) as exc:
        logger.exception('Could not create a download URL for asset %s.', asset.pk)
        raise UploadStorageError('Could not create a download URL.') from exc


def build_object_key(owner_id, purpose, filename):
    extension = filename_extension(filename)
    return f'uploads/{owner_id}/{purpose}/{uuid4().hex}{extension}'


def mark_asset_uploaded(asset):
    asset.status = UploadedAsset.Status.UPLOADED
    asset.uploaded_at = timezone.now()
    asset.save(update_fields=['status', 'uploaded_at'])
