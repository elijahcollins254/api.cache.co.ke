from django.urls import path

from .views import CompleteUploadView, DownloadUrlView, MarketplaceImageView, PresignUploadView

urlpatterns = [
    path('presign/', PresignUploadView.as_view(), name='upload-presign'),
    path('<int:upload_id>/complete/', CompleteUploadView.as_view(), name='upload-complete'),
    path('<int:upload_id>/download-url/', DownloadUrlView.as_view(), name='upload-download-url'),
    path('<int:upload_id>/marketplace-image/', MarketplaceImageView.as_view(), name='marketplace-image'),
]
