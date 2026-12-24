# S3 upload setup

The upload API issues short-lived S3 presigned POST policies. The browser never receives AWS credentials. Uploaded objects are private; application records store the owner, purpose, object key, type, size, and upload status.

## Backend configuration

Set these variables in the backend deployment environment:

```text
AWS_S3_BUCKET=your-private-upload-bucket
AWS_S3_REGION=eu-north-1
UPLOAD_PRESIGN_TTL_SECONDS=600
```

`AWS_S3_ENDPOINT_URL` is optional and is intended for compatible local S3 services. In AWS, prefer an instance/task role with narrowly scoped permissions over long-lived access keys. If keys are unavoidable, keep them in the backend secret manager; never use `NEXT_PUBLIC_*` variables or expose them to the browser.

The backend role needs `s3:PutObject` and `s3:GetObject` on `arn:aws:s3:::BUCKET/uploads/*`. `GetObject` is required for server-side `HeadObject` verification. It does not need `s3:ListBucket`, public ACL, or browser credentials.

Keep S3 Block Public Access enabled, use bucket-owner-enforced object ownership, and enable default server-side encryption. Do not configure this bucket for public reads.

## Bucket CORS

Add the deployed frontend origins you actually use. Example:

```json
[
  {
    "AllowedHeaders": ["*"],
    "AllowedMethods": ["POST"],
    "AllowedOrigins": [
      "https://cache.co.ke",
      "https://www.cache.co.ke",
      "https://martt.cache.co.ke",
      "http://localhost:3000"
    ],
    "ExposeHeaders": ["ETag"],
    "MaxAgeSeconds": 3000
  }
]
```

## API flow

1. An authenticated client requests `POST /uploads/presign/` with `purpose`, `filename`, `content_type`, and `size_bytes`.
2. The browser posts the file and returned form fields directly to S3.
3. The client calls `POST /uploads/{upload_id}/complete/`; the API checks the object size, content type, owner metadata, and upload ID before marking the asset uploaded.
4. The owner can request a short-lived private download URL from `GET /uploads/{upload_id}/download-url/`.

Allowed purposes are `profile_image`, `shop_logo`, `shop_banner`, `product_image`, `audio_distribution`, and `document`. Images allow JPEG, PNG, and WebP; SVG is intentionally excluded. Audio uploads are limited to 250 MB and other limits are enforced by the API policy. The client-side checks are only for usability; server-side policy checks are authoritative.

The completion check validates declared metadata and ownership, not the file's actual binary contents. Keep files private and add malware scanning and media-format validation before making user uploads public or distributing audio. Download URLs are temporary and restricted to the asset owner.

## Reusable component

```tsx
import FileUploader, { type UploadedAsset } from "@/components/FileUploader";

<FileUploader
  purpose="profile_image"
  onUploadComplete={(asset: UploadedAsset) => {
    // Save asset.id in the profile record.
  }}
/>
```

Use `purpose="audio_distribution"` for an audio uploader. Persist the returned asset ID with the owning profile, shop, product, or release rather than storing a temporary S3 form URL.
