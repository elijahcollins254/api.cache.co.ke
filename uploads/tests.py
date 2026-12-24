from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APITestCase

from .models import UploadedAsset
from .storage import UploadedObjectNotReady


class UploadApiTests(APITestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(username='upload-owner', password='test-password')
        self.client.force_authenticate(self.user)

    def test_presign_requires_authentication(self):
        self.client.force_authenticate(user=None)

        response = self.client.post('/uploads/presign/', {
            'purpose': 'profile_image',
            'filename': 'avatar.png',
            'content_type': 'image/png',
            'size_bytes': 1234,
        }, format='json')

        self.assertEqual(response.status_code, 401)

    @patch('uploads.views.create_presigned_post')
    def test_presign_creates_private_user_scoped_asset(self, create_presigned_post):
        create_presigned_post.return_value = {
            'url': 'https://bucket.s3.amazonaws.com',
            'fields': {'key': 'uploads/test'},
        }

        response = self.client.post('/uploads/presign/', {
            'purpose': 'profile_image',
            'filename': 'avatar.png',
            'content_type': 'image/png',
            'size_bytes': 1234,
        }, format='json')

        self.assertEqual(response.status_code, 201)
        asset = UploadedAsset.objects.get(pk=response.data['upload_id'])
        self.assertEqual(asset.owner, self.user)
        self.assertEqual(asset.status, UploadedAsset.Status.PENDING)
        self.assertTrue(asset.object_key.startswith(f'uploads/{self.user.pk}/profile_image/'))
        self.assertNotIn('public', asset.object_key)

    def test_presign_rejects_mime_extension_mismatch(self):
        response = self.client.post('/uploads/presign/', {
            'purpose': 'profile_image',
            'filename': 'avatar.svg',
            'content_type': 'image/svg+xml',
            'size_bytes': 1234,
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertFalse(UploadedAsset.objects.exists())

    def test_presign_rejects_oversized_file(self):
        response = self.client.post('/uploads/presign/', {
            'purpose': 'profile_image',
            'filename': 'avatar.png',
            'content_type': 'image/png',
            'size_bytes': 5 * 1024 * 1024 + 1,
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertFalse(UploadedAsset.objects.exists())

    def test_user_cannot_complete_another_users_asset(self):
        other_user = get_user_model().objects.create_user(username='other-owner', password='test-password')
        asset = UploadedAsset.objects.create(
            owner=other_user,
            purpose='profile_image',
            original_filename='avatar.png',
            object_key=f'uploads/{other_user.pk}/profile_image/private.png',
            content_type='image/png',
            size_bytes=1234,
        )

        response = self.client.post(f'/uploads/{asset.pk}/complete/', {}, format='json')

        self.assertEqual(response.status_code, 404)

    @patch('uploads.views.verify_uploaded_object')
    def test_complete_marks_verified_owned_asset_uploaded(self, verify_uploaded_object):
        asset = UploadedAsset.objects.create(
            owner=self.user,
            purpose='profile_image',
            original_filename='avatar.png',
            object_key=f'uploads/{self.user.pk}/profile_image/private.png',
            content_type='image/png',
            size_bytes=1234,
        )

        response = self.client.post(f'/uploads/{asset.pk}/complete/', {}, format='json')

        self.assertEqual(response.status_code, 200)
        verify_uploaded_object.assert_called_once()
        asset.refresh_from_db()
        self.assertEqual(asset.status, UploadedAsset.Status.UPLOADED)
        self.assertIsNotNone(asset.uploaded_at)

    @patch('uploads.views.verify_uploaded_object', side_effect=UploadedObjectNotReady('File not in S3.'))
    def test_complete_does_not_mark_missing_object_uploaded(self, verify_uploaded_object):
        asset = UploadedAsset.objects.create(
            owner=self.user,
            purpose='profile_image',
            original_filename='avatar.png',
            object_key=f'uploads/{self.user.pk}/profile_image/private.png',
            content_type='image/png',
            size_bytes=1234,
        )

        response = self.client.post(f'/uploads/{asset.pk}/complete/', {}, format='json')

        self.assertEqual(response.status_code, 409)
        verify_uploaded_object.assert_called_once()
        asset.refresh_from_db()
        self.assertEqual(asset.status, UploadedAsset.Status.PENDING)

    @patch('uploads.views.create_presigned_download_url')
    def test_only_asset_owner_can_get_temporary_download_url(self, create_presigned_download_url):
        asset = UploadedAsset.objects.create(
            owner=self.user,
            purpose='profile_image',
            original_filename='avatar.png',
            object_key=f'uploads/{self.user.pk}/profile_image/private.png',
            content_type='image/png',
            size_bytes=1234,
            status=UploadedAsset.Status.UPLOADED,
            uploaded_at=timezone.now(),
        )
        create_presigned_download_url.return_value = 'https://private.example/download'

        response = self.client.get(f'/uploads/{asset.pk}/download-url/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['url'], create_presigned_download_url.return_value)
        create_presigned_download_url.assert_called_once_with(asset)

    @patch('uploads.views.create_presigned_download_url')
    def test_pending_asset_has_no_download_url(self, create_presigned_download_url):
        asset = UploadedAsset.objects.create(
            owner=self.user,
            purpose='profile_image',
            original_filename='avatar.png',
            object_key=f'uploads/{self.user.pk}/profile_image/private.png',
            content_type='image/png',
            size_bytes=1234,
        )

        response = self.client.get(f'/uploads/{asset.pk}/download-url/')

        self.assertEqual(response.status_code, 404)
        create_presigned_download_url.assert_not_called()
